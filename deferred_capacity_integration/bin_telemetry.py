"""Bounded, dependency-light ESP32 bin telemetry and serial supervision.

Only the receiver reads the UART. Database work is isolated on a bounded queue,
so recognition and a slow/unavailable database cannot stop draining telemetry.
"""
from __future__ import annotations

import json
import logging
import math
import queue
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

LOGGER = logging.getLogger("ubuntu-esp32-camera.bins")
MAX_LINE_BYTES = 4096
CLASS_NAMES = ("Metal", "Other", "Paper", "Plastic")


@dataclass(frozen=True)
class BinReading:
    class_id: int
    class_name: str
    distance_cm: float | None
    fill_percent: float | None
    status: str


@dataclass(frozen=True)
class BinTelemetry:
    esp_uptime_ms: int
    bins: tuple[BinReading, ...]
    recorded_at: datetime


def _finite_number(value: Any) -> bool:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    try:
        return math.isfinite(value)
    except (ValueError, OverflowError):
        return False


def calculate_fill_percent(distance_cm, class_id, config=None):
    """Return calibrated percent, or None rather than inventing calibration."""
    if not _finite_number(distance_cm) or type(class_id) is not int or class_id not in range(4):
        return None
    empty = getattr(config, "BIN_EMPTY_DISTANCE_CM", (None,) * 4)
    full = getattr(config, "BIN_FULL_DISTANCE_CM", (None,) * 4)
    if not all(isinstance(values, (list, tuple)) and len(values) == 4 for values in (empty, full)):
        return None
    empty, full = empty[class_id], full[class_id]
    if not _finite_number(empty) or not _finite_number(full) or empty <= full:
        return None
    span = empty - full
    if not _finite_number(span):
        return None
    percent = (empty - distance_cm) / span * 100.0
    return max(0.0, min(100.0, percent)) if math.isfinite(percent) else None


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON key")
        result[key] = value
    return result


def parse_bins_line(line: str | bytes, config=None, recorded_at=None) -> BinTelemetry:
    """Validate an entire BINS frame; malformed/partial snapshots raise ValueError."""
    if not isinstance(line, (str, bytes)):
        raise ValueError("BINS input must be text or bytes")
    if isinstance(line, bytes):
        if len(line) > MAX_LINE_BYTES:
            raise ValueError("oversized BINS frame")
        try:
            line = line.decode("utf-8", errors="strict")
        except UnicodeDecodeError as exc:
            raise ValueError("invalid UTF-8") from exc
    if len(line) > MAX_LINE_BYTES or len(line.encode("utf-8")) > MAX_LINE_BYTES:
        raise ValueError("oversized BINS frame")
    line = line.strip()
    if not line.startswith("BINS "):
        raise ValueError("missing BINS prefix")
    try:
        data = json.loads(line[5:], object_pairs_hook=_unique_object)
    except (ValueError, RecursionError) as exc:
        raise ValueError("invalid BINS JSON") from exc
    if not isinstance(data, dict):
        raise ValueError("BINS payload must be an object")
    uptime = data.get("uptime_ms")
    if type(uptime) is not int or not 0 <= uptime <= 0xFFFFFFFF:
        raise ValueError("uptime_ms must be an unsigned 32-bit integer")
    bins = data.get("bins")
    if not isinstance(bins, list) or len(bins) != 4:
        raise ValueError("BINS requires exactly four readings")
    names = getattr(config, "BIN_CLASS_NAMES", CLASS_NAMES)
    if not isinstance(names, (tuple, list)) or len(names) != 4 or not all(isinstance(n, str) and n for n in names):
        names = CLASS_NAMES
    readings = {}
    for item in bins:
        if not isinstance(item, dict):
            raise ValueError("bin reading must be an object")
        class_id = item.get("class_id")
        if type(class_id) is not int or class_id not in range(4) or class_id in readings:
            raise ValueError("bin IDs must be unique integers 0..3")
        status = item.get("status")
        if status not in ("ok", "timeout", "out_of_range"):
            raise ValueError("invalid bin status")
        if "distance_cm" not in item:
            raise ValueError("missing distance_cm")
        distance = item["distance_cm"]
        if status == "ok":
            if not _finite_number(distance) or not 2.0 <= distance <= 400.0:
                raise ValueError("ok distance must be finite and within 2..400 cm")
            distance = float(distance)
        elif distance is not None:
            raise ValueError("failed measurements must have null distance_cm")
        readings[class_id] = BinReading(class_id, names[class_id], distance,
                                       calculate_fill_percent(distance, class_id, config), status)
    timestamp = recorded_at or datetime.now(timezone.utc).replace(tzinfo=None)
    return BinTelemetry(uptime, tuple(readings[i] for i in range(4)), timestamp)


class TelemetryWriter:
    """One bounded persistence worker. Overflow drops whole snapshots, never rows."""
    def __init__(self, config, recorder=None, recorder_factory=None, queue_size=64):
        self.config = config
        self.enabled = bool(getattr(config, "SAVE_DATABASE", False))
        self.queue = queue.Queue(maxsize=max(1, queue_size))
        self._recorder = recorder
        self._recorder_factory = recorder_factory
        self._initialized = False
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._thread = None
        self._ready_event = threading.Event()
        self._failure = None

    def start(self, wait_ready=False, ready_timeout=10.0):
        with self._lock:
            if self.enabled and self._thread is None and not self._stop.is_set():
                self._thread = threading.Thread(target=self._run, name="bin-persistence", daemon=True)
                self._thread.start()
            if wait_ready and self.enabled and not self._ready_event.is_set() and not self._stop.is_set():
                try:
                    self.queue.put_nowait(None)
                except queue.Full:
                    pass  # An already queued snapshot also initializes the recorder.
        if wait_ready and self.enabled and not self._ready_event.wait(max(0.0, ready_timeout)):
            raise RuntimeError("Timed out initializing bin telemetry database")
        if self._failure is not None:
            raise RuntimeError(f"Could not initialize bin telemetry database: {self._failure}") from self._failure
        return self

    def submit(self, snapshot):
        if not self.enabled:
            return False
        self.start()
        if self._failure is not None:
            LOGGER.error("Dropping telemetry because database persistence failed during startup: %s", self._failure)
            return False
        with self._lock:
            if self._stop.is_set():
                LOGGER.warning("Dropping telemetry after persistence shutdown")
                return False
            try:
                self.queue.put_nowait(snapshot)
                return True
            except queue.Full:
                LOGGER.warning("Bin persistence queue full; dropping snapshot uptime_ms=%s", snapshot.esp_uptime_ms)
                return False

    def _run(self):
        try:
            while not self._stop.is_set() or not self.queue.empty():
                try:
                    snapshot = self.queue.get(timeout=0.1)
                except queue.Empty:
                    continue
                try:
                    if self._recorder is None:
                        factory = self._recorder_factory
                        if factory is None:
                            from mysql_recorder import MySQLRecorder
                            factory = MySQLRecorder
                        self._recorder = factory(self.config)
                    if not self._initialized:
                        self._recorder.initialize()
                        self._initialized = True
                    self._ready_event.set()
                    if snapshot is not None:
                        self._recorder.record_bin_capacity(snapshot)
                except Exception as exc:
                    if not self._initialized:
                        self._failure = exc
                        self._ready_event.set()
                        LOGGER.critical("Bin telemetry database startup failed; capacity snapshots will be rejected: %s", exc, exc_info=True)
                    else:
                        LOGGER.exception("Failed to persist bin snapshot uptime_ms=%s; receiver remains active", snapshot.esp_uptime_ms)
                finally:
                    self.queue.task_done()
        except Exception:
            LOGGER.exception("Bin persistence worker failed unexpectedly")
        finally:
            if self._recorder is not None:
                try:
                    self._recorder.close()
                except Exception:
                    LOGGER.exception("Failed closing bin persistence recorder")

    def close(self, timeout=30.0):
        with self._lock:
            self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout)
            if self._thread.is_alive():
                LOGGER.error("Bin persistence shutdown timed out; pending writes may not be flushed")
                return False
        return True


class SerialMonitor:
    """Single UART reader with idle-only READY and serialized outbound writes."""
    def __init__(self, port, config, telemetry_writer=None, trigger_queue_size=1, accept_triggers=True):
        self.port = port
        self.config = config
        self.telemetry_writer = telemetry_writer if telemetry_writer is not None else TelemetryWriter(config)
        self.triggers = queue.Queue(maxsize=max(1, trigger_queue_size))
        self.accept_triggers = accept_triggers
        self._write_lock = threading.Lock()
        self._state_lock = threading.RLock()
        self._stop = threading.Event()
        self._busy = False
        self._trigger_reserved = False
        self._failure = None
        self._thread = None
        self._pending = bytearray()
        self._discard_line = False
        self._next_ready_at = 0.0
        self._trigger_tokens = {str(token).upper() for token in getattr(config, "TRIGGER_TOKENS", ("TRIGGER",))}

    @property
    def busy(self):
        with self._state_lock:
            return self._busy

    def start(self):
        if self._thread is not None:
            raise RuntimeError("SerialMonitor already started")
        try:
            self.telemetry_writer.start(
                wait_ready=bool(getattr(self.config, "SAVE_DATABASE", False)),
                ready_timeout=float(getattr(self.config, "BIN_TELEMETRY_STARTUP_TIMEOUT_SECONDS", 10.0)),
            )
        except Exception:
            self.telemetry_writer.close()
            raise
        self._thread = threading.Thread(target=self._run, name="esp32-receiver", daemon=True)
        self._thread.start()
        return self

    def send_line(self, line):
        payload = (line.rstrip("\r\n") + "\n").encode("utf-8")
        with self._write_lock:
            written = self.port.write(payload)
            if written is not None and written != len(payload):
                raise OSError("Incomplete ESP32 serial write")
            self.port.flush()

    def _ready(self):
        with self._state_lock:
            if not self._busy and not self._trigger_reserved and self.triggers.empty():
                self.send_line("READY")
                self._next_ready_at = time.monotonic() + max(0.05, float(getattr(self.config, "SERIAL_READY_INTERVAL_SECONDS", 0.5)))

    def set_busy(self, busy):
        with self._state_lock:
            self._busy = bool(busy)
            if busy:
                self.send_line("BUSY")
            else:
                self._ready()

    def get_trigger(self, timeout=0.5):
        self.raise_if_failed()
        try:
            trigger = self.triggers.get(timeout=timeout)
        except queue.Empty:
            self.raise_if_failed()
            return None
        with self._state_lock:
            self.set_busy(True)
            self._trigger_reserved = False
        self.triggers.task_done()
        return trigger

    def raise_if_failed(self):
        if self._failure is not None:
            raise RuntimeError("ESP32 serial receiver failed") from self._failure
        if self._thread is not None and not self._thread.is_alive() and not self._stop.is_set():
            raise RuntimeError("ESP32 serial receiver stopped unexpectedly")

    def _handle_line(self, raw):
        try:
            line = raw.decode("utf-8", errors="strict").strip()
        except UnicodeDecodeError:
            LOGGER.warning("Discarding invalid UTF-8 serial line")
            return
        if not line:
            return
        if line.startswith("BINS"):
            try:
                snapshot = parse_bins_line(line, self.config)
            except ValueError as exc:
                LOGGER.warning("Rejected BINS telemetry: %s", exc)
                return
            LOGGER.info("Bins uptime_ms=%s: %s", snapshot.esp_uptime_ms,
                        [(item.class_id, item.distance_cm, item.fill_percent, item.status) for item in snapshot.bins])
            self.telemetry_writer.submit(snapshot)
        elif line.upper() == "PING":
            with self._state_lock:
                self.send_line("PONG")
                self._ready()
        elif line.upper() == "PONG":
            LOGGER.debug("Received ESP32 PONG")
        elif line.upper() in self._trigger_tokens:
            with self._state_lock:
                if not self.accept_triggers:
                    LOGGER.warning("Ignoring capture trigger in bin telemetry-only mode")
                    return
                try:
                    self.triggers.put_nowait(line)
                    self._trigger_reserved = True
                    LOGGER.info("Queued ESP32 capture trigger: %s", line)
                except queue.Full:
                    LOGGER.warning("Capture trigger queue full; ignoring trigger")
        else:
            LOGGER.debug("ESP32 -> %s", line)

    def _feed(self, chunk):
        # Discard an overlong frame through its newline, never reinterpret a tail
        # (such as TRIGGER) as an independent command.
        pieces = chunk.split(b"\n")
        for index, piece in enumerate(pieces):
            if not self._discard_line:
                if len(self._pending) + len(piece) > MAX_LINE_BYTES:
                    self._pending.clear()
                    self._discard_line = True
                    LOGGER.warning("Discarding oversized ESP32 serial line")
                else:
                    self._pending.extend(piece)
            if index < len(pieces) - 1:
                if not self._discard_line:
                    self._handle_line(bytes(self._pending))
                self._pending.clear()
                self._discard_line = False

    def _run(self):
        try:
            while not self._stop.is_set():
                if time.monotonic() >= self._next_ready_at:
                    self._ready()
                chunk = self.port.read_until(b"\n", MAX_LINE_BYTES + 1)
                if chunk:
                    self._feed(chunk)
        except Exception as exc:
            self._failure = exc
            LOGGER.exception("ESP32 serial receiver failed")
        finally:
            self._stop.set()

    def close(self, timeout=30.0):
        self._stop.set()
        if self._thread is not None:
            cancel = getattr(self.port, "cancel_read", None)
            if cancel is not None:
                try:
                    cancel()
                except Exception:
                    LOGGER.exception("Failed to cancel ESP32 serial read")
            self._thread.join(timeout)
            if self._thread.is_alive():
                LOGGER.error("ESP32 receiver did not stop before shutdown timeout")
        return self.telemetry_writer.close(timeout=timeout)

    def __enter__(self):
        return self.start()

    def __exit__(self, exc_type, exc_value, traceback):
        self.close()
