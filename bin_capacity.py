"""Bin Capacity Monitor persistence for the ESP32 worker.

ESP32 prints one ``BINS {...}`` line after every four-sensor scan. This module
validates it, derives fill percentage from the calibration stored in MySQL
(seeded from config.py), writes history rows at a bounded rate and maintains
bin_state_event (normal/empty/full) with hysteresis. Sensor failures count as full.

All database work runs on a single background thread so a slow or unavailable
database can never block the serial loop or the sorting cycle.
"""
from __future__ import annotations

import json
import logging
import math
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

LOGGER = logging.getLogger("ubuntu-esp32-camera.bins")
MAX_LINE_BYTES = 4096
VALID_STATUS = ("ok", "timeout", "out_of_range")


def parse_bins_line(line: str, class_names):
    """Return [(class_id, distance_cm|None, status)] x4, or raise ValueError."""
    if len(line) > MAX_LINE_BYTES or not line.startswith("BINS "):
        raise ValueError("not a BINS frame")
    try:
        data = json.loads(line[5:])
    except ValueError as exc:
        raise ValueError(f"invalid JSON: {exc}") from exc
    bins = data.get("bins") if isinstance(data, dict) else None
    if not isinstance(bins, list) or len(bins) != 4:
        raise ValueError("BINS needs exactly four readings")
    readings = {}
    for item in bins:
        class_id = item.get("class_id") if isinstance(item, dict) else None
        if type(class_id) is not int or class_id not in range(4) or class_id in readings:
            raise ValueError("class_id must be unique 0..3")
        status = item.get("status")
        if status not in VALID_STATUS:
            raise ValueError("invalid status")
        distance = item.get("distance_cm")
        if status == "ok":
            if isinstance(distance, bool) or not isinstance(distance, (int, float)) or not math.isfinite(distance):
                raise ValueError("ok reading needs a finite distance")
            distance = float(distance)
        else:
            distance = None
        readings[class_id] = (class_id, distance, status)
    return [readings[i] for i in range(4)]


def fill_percent(distance, empty, full):
    if distance is None or empty is None or full is None or empty <= full:
        return None
    return max(0.0, min(100.0, (empty - distance) / (empty - full) * 100.0))


class BinCapacityMonitor:
    def __init__(self, config, recorder):
        self.config = config
        self.recorder = recorder
        self.enabled = bool(getattr(config, "SAVE_DATABASE", False))
        self.names = tuple(getattr(config, "BIN_CLASS_NAMES", ("Metal", "Other", "Paper", "Plastic")))
        self.interval = float(getattr(config, "BIN_RECORD_INTERVAL_SECONDS", 30))
        self.confirm = int(getattr(config, "BIN_STATE_CONFIRM_COUNT", 3))
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="bin-capacity")
        self._lock = threading.Lock()
        self._pending = 0
        self._force = True           # first snapshot after start is always stored
        self._last_record = 0.0
        self._state = [None] * 4     # confirmed state per bin
        self._candidate = [None] * 4
        self._candidate_count = [0] * 4
        self._ready = False

    # ---- called from the serial loop (must stay cheap) ----
    def force_next(self):
        """Store the next snapshot regardless of the sampling interval."""
        self._force = True

    def handle_line(self, line: str) -> bool:
        if not self.enabled or not line.startswith("BINS "):
            return False
        try:
            readings = parse_bins_line(line, self.names)
        except ValueError as exc:
            LOGGER.warning("Rejected BINS frame: %s", exc)
            return True
        with self._lock:
            if self._pending >= 8:  # database stalled: drop whole snapshots only
                LOGGER.warning("Bin capacity queue full; dropping snapshot")
                return True
            self._pending += 1
        self._executor.submit(self._process, readings, datetime.utcnow())
        return True

    def close(self):
        self._executor.shutdown(wait=True)

    # ---- everything below runs on the worker thread ----
    def _process(self, readings, now):
        try:
            self._process_inner(readings, now)
        except Exception:
            LOGGER.exception("Failed to persist bin capacity snapshot")
        finally:
            with self._lock:
                self._pending -= 1

    def _init_db(self, db):
        """Create tables once and seed calibration rows that do not exist yet."""
        self.recorder.initialize()
        cur = db.cursor()
        now = datetime.utcnow()
        empty = self.config.BIN_EMPTY_DISTANCE_CM
        full = self.config.BIN_FULL_DISTANCE_CM
        for i in range(4):
            cur.execute(
                "INSERT IGNORE INTO bin_calibration (machine_id,class_id,class_name,empty_distance_cm,full_distance_cm,updated_at) VALUES (%s,%s,%s,%s,%s,%s)",
                (self.config.MACHINE_ID, i, self.names[i], empty[i], full[i], now),
            )
        # Resume the state of any event left open by a previous run.
        cur.execute("SELECT class_id,state FROM bin_state_event WHERE machine_id=%s AND ended_at IS NULL", (self.config.MACHINE_ID,))
        for class_id, state in cur.fetchall():
            if 0 <= class_id < 4:
                self._state[class_id] = state
        db.commit()
        self._ready = True

    def _calibration(self, cur):
        cur.execute("SELECT class_id,empty_distance_cm,full_distance_cm FROM bin_calibration WHERE machine_id=%s", (self.config.MACHINE_ID,))
        cal = {row[0]: (row[1], row[2]) for row in cur.fetchall()}
        return [cal.get(i, (self.config.BIN_EMPTY_DISTANCE_CM[i], self.config.BIN_FULL_DISTANCE_CM[i])) for i in range(4)]

    def _next_state(self, class_id, status, percent):
        current = self._state[class_id] or "normal"
        # A sensor that times out / reads out of range is treated as full: the
        # usual cause is the contents sitting too close to the transducer.
        if status != "ok" or percent is None:
            return "full"
        empty_in, empty_out = self.config.BIN_EMPTY_PERCENT, self.config.BIN_EMPTY_EXIT_PERCENT
        full_in, full_out = self.config.BIN_FULL_PERCENT, self.config.BIN_FULL_EXIT_PERCENT
        if current == "empty":
            return "empty" if percent <= empty_out else ("full" if percent >= full_in else "normal")
        if current == "full":
            return "full" if percent >= full_out else ("empty" if percent <= empty_in else "normal")
        if percent <= empty_in:
            return "empty"
        if percent >= full_in:
            return "full"
        return "normal"

    def _process_inner(self, readings, now):
        db = self.recorder.connect()
        try:
            if not self._ready:
                self._init_db(db)
            cur = db.cursor()
            calibration = self._calibration(cur)
            rows, changed = [], False
            for class_id, distance, status in readings:
                # Abnormal reading (timeout / out_of_range) counts as 100% full.
                percent = fill_percent(distance, *calibration[class_id]) if status == "ok" else 100.0
                rows.append((class_id, distance, percent, status))
                wanted = self._next_state(class_id, status, percent)
                if self._state[class_id] is None:
                    confirmed = True  # first ever observation: record it right away
                elif wanted == self._state[class_id]:
                    self._candidate[class_id], self._candidate_count[class_id] = None, 0
                    continue
                else:
                    if self._candidate[class_id] == wanted:
                        self._candidate_count[class_id] += 1
                    else:
                        self._candidate[class_id], self._candidate_count[class_id] = wanted, 1
                    confirmed = self._candidate_count[class_id] >= self.confirm
                if confirmed:
                    cur.execute("UPDATE bin_state_event SET ended_at=%s WHERE machine_id=%s AND class_id=%s AND ended_at IS NULL",
                                (now, self.config.MACHINE_ID, class_id))
                    cur.execute(
                        "INSERT INTO bin_state_event (machine_id,class_id,class_name,state,started_at,ended_at,start_distance_cm,start_fill_percent) VALUES (%s,%s,%s,%s,%s,NULL,%s,%s)",
                        (self.config.MACHINE_ID, class_id, self.names[class_id], wanted, now, distance, percent),
                    )
                    LOGGER.info("Bin %s state %s -> %s", self.names[class_id], self._state[class_id], wanted)
                    self._state[class_id] = wanted
                    self._candidate[class_id], self._candidate_count[class_id] = None, 0
                    changed = True

            due = time.monotonic() - self._last_record >= self.interval
            if self._force or changed or due:
                for class_id, distance, percent, status in rows:
                    cur.execute(
                        "INSERT INTO bin_capacity_reading (machine_id,class_id,class_name,distance_cm,fill_percent,status,recorded_at) VALUES (%s,%s,%s,%s,%s,%s,%s)",
                        (self.config.MACHINE_ID, class_id, self.names[class_id], distance, percent, status, now),
                    )
                self._last_record = time.monotonic()
                self._force = False
                LOGGER.info("Stored bin capacity: %s", [(self.names[c], d, None if p is None else round(p, 1), s) for c, d, p, s in rows])
            db.commit()
        finally:
            db.close()
