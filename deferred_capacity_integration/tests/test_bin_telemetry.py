"""Run with: python -m unittest discover -s tests -v (no hardware/DB/ML)."""
from __future__ import annotations

import copy
import importlib
import json
from pathlib import Path
import queue
import subprocess
import sys
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from bin_telemetry import (MAX_LINE_BYTES, SerialMonitor, TelemetryWriter,
                           calculate_fill_percent, parse_bins_line)
from mysql_recorder import MySQLRecorder, SCHEMA


def settings(**changes):
    values = dict(SAVE_DATABASE=False, SAVE_FILES=False, MACHINE_ID=7,
                  BIN_EMPTY_DISTANCE_CM=[None] * 4, BIN_FULL_DISTANCE_CM=[None] * 4,
                  TRIGGER_TOKENS={"TRIGGER", "CAPTURE", "START", "1"},
                  SERIAL_READY_INTERVAL_SECONDS=0.05,
                  DB_HOST="localhost", DB_PORT=3306, DB_USER="test", DB_PASSWORD="test",
                  DB_NAME="new_database", OUTPUT_DIR=ROOT / "unused-test-output")
    values.update(changes)
    return SimpleNamespace(**values)


def frame(uptime=123):
    return {"uptime_ms": uptime, "bins": [
        {"class_id": i, "distance_cm": 12.3 + i, "status": "ok"} for i in range(4)]}


def encoded(data=None):
    return "BINS " + json.dumps(frame() if data is None else data)


def until(predicate, timeout=2.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.005)
    raise AssertionError("Timed out waiting for fake worker state")


class FakeSerial:
    def __init__(self):
        self.incoming = queue.Queue()
        self.writes = []
        self.readers = set()
        self._lock = threading.Lock()
        self.error = None

    def feed(self, data):
        self.incoming.put(data.encode() if isinstance(data, str) else data)

    def read_until(self, expected=b"\n", size=None):
        self.readers.add(threading.get_ident())
        if self.error is not None:
            raise self.error
        try:
            chunk = self.incoming.get(timeout=0.01)
        except queue.Empty:
            return b""
        if size is not None and len(chunk) > size:
            # Tests provide individual chunks up to the bounded transport size.
            raise AssertionError("Fake serial input chunk too large")
        return chunk

    def write(self, data):
        with self._lock:
            self.writes.append(data)
        return len(data)

    def flush(self):
        pass

    def cancel_read(self):
        self.incoming.put(b"")

    def lines(self):
        with self._lock:
            return b"".join(self.writes).decode().splitlines()


class FakeRecorder:
    def __init__(self, failures=0, release=None):
        self.snapshots = []
        self.failures = failures
        self.release = release
        self.entered = threading.Event()
        self.initialized = 0
        self.closed = False
        self.threads = set()

    def initialize(self):
        self.initialized += 1

    def record_bin_capacity(self, snapshot):
        self.threads.add(threading.get_ident())
        self.entered.set()
        if self.release is not None and not self.release.wait(3):
            raise RuntimeError("Fake database block not released")
        if self.failures:
            self.failures -= 1
            raise RuntimeError("Simulated DB outage")
        self.snapshots.append(snapshot)

    def close(self):
        self.closed = True


class ParserTests(unittest.TestCase):
    def test_four_sorted_readings_with_unknown_calibration(self):
        data = frame()
        data["bins"].reverse()
        result = parse_bins_line((encoded(data) + "\r\n").encode())
        self.assertEqual(result.esp_uptime_ms, 123)
        self.assertEqual([r.class_id for r in result.bins], [0, 1, 2, 3])
        self.assertEqual([r.class_name for r in result.bins], ["Metal", "Other", "Paper", "Plastic"])
        self.assertTrue(all(r.fill_percent is None for r in result.bins))
        self.assertIsNone(result.recorded_at.tzinfo)  # UTC, MySQL DATETIME-compatible

    def test_calibration_formula_clamps_and_is_independent_for_each_bin(self):
        cfg = settings(BIN_EMPTY_DISTANCE_CM=[30, 40, None, 5],
                       BIN_FULL_DISTANCE_CM=[10, 10, None, 5])
        self.assertEqual(calculate_fill_percent(20, 0, cfg), 50)
        self.assertEqual(calculate_fill_percent(2, 0, cfg), 100)
        self.assertEqual(calculate_fill_percent(100, 0, cfg), 0)
        self.assertEqual(calculate_fill_percent(25, 1, cfg), 50)
        self.assertIsNone(calculate_fill_percent(10, 2, cfg))
        self.assertIsNone(calculate_fill_percent(4, 3, cfg))
        self.assertIsNone(calculate_fill_percent(None, 0, cfg))
        cfg.BIN_EMPTY_DISTANCE_CM = [None] * 3
        self.assertIsNone(calculate_fill_percent(20, 0, cfg))
        for value in (float("nan"), float("inf"), True, "30", 10 ** 400):
            cfg.BIN_EMPTY_DISTANCE_CM = [value] * 4
            self.assertIsNone(calculate_fill_percent(20, 0, cfg))
        cfg.BIN_EMPTY_DISTANCE_CM = [5] * 4
        cfg.BIN_FULL_DISTANCE_CM = [10] * 4
        self.assertIsNone(calculate_fill_percent(8, 0, cfg))

    def test_valid_failed_readings_stay_null_even_when_calibrated(self):
        data = frame()
        data["bins"][0].update(status="timeout", distance_cm=None)
        data["bins"][1].update(status="out_of_range", distance_cm=None)
        result = parse_bins_line(encoded(data), settings(BIN_EMPTY_DISTANCE_CM=[30] * 4,
                                                      BIN_FULL_DISTANCE_CM=[10] * 4))
        self.assertIsNone(result.bins[0].distance_cm)
        self.assertIsNone(result.bins[0].fill_percent)
        self.assertIsNone(result.bins[1].distance_cm)
        self.assertAlmostEqual(result.bins[2].fill_percent, 78.5)

    def test_exact_four_unique_integer_ids(self):
        bad = []
        for ids in ([0, 1, 2], [0, 1, 2, 3, 0], [0, 1, 2, 2],
                    [True, 1, 2, 3], [0.0, 1, 2, 3], [0, 1, 2, 4], [0, 1, 2, -1]):
            data = frame()
            data["bins"] = [{"class_id": i, "status": "ok", "distance_cm": 5} for i in ids]
            bad.append(data)
        for data in bad:
            with self.subTest(data=data), self.assertRaises(ValueError):
                parse_bins_line(encoded(data))

    def test_distance_status_and_uptime_validation(self):
        for distance in (True, False, None, "12", 1.99, 400.01,
                         float("nan"), float("inf"), -float("inf"), 10 ** 400):
            data = frame()
            data["bins"][0]["distance_cm"] = distance
            with self.subTest(distance=repr(distance)), self.assertRaises(ValueError):
                parse_bins_line(encoded(data))
        for uptime in (True, False, None, "1", -1, 1.5, 2 ** 32):
            with self.subTest(uptime=uptime), self.assertRaises(ValueError):
                parse_bins_line(encoded(frame(uptime)))
        for status in (None, "bad", "OK", 3, []):
            data = frame()
            data["bins"][0]["status"] = status
            with self.subTest(status=status), self.assertRaises(ValueError):
                parse_bins_line(encoded(data))
        for status in ("timeout", "out_of_range"):
            data = frame()
            data["bins"][0]["status"] = status
            with self.assertRaises(ValueError):
                parse_bins_line(encoded(data))
        for distance in (2, 400):
            data = frame(2 ** 32 - 1)
            data["bins"][0]["distance_cm"] = distance
            self.assertEqual(parse_bins_line(encoded(data)).bins[0].distance_cm, distance)

    def test_malformed_bounded_and_duplicate_key_json(self):
        for line in ("PING", "BINS {}", "BINS []", "BINS null", "BINS {",
                     b"BINS \xff", "BINS " + "x" * MAX_LINE_BYTES,
                     'BINS {"uptime_ms":1,"uptime_ms":2,"bins":[]}',
                     "BINS " + "[" * 1000 + "]" * 1000):
            with self.subTest(line=repr(line)[:80]), self.assertRaises(ValueError):
                parse_bins_line(line)
        data = frame()
        del data["bins"][0]["distance_cm"]
        with self.assertRaises(ValueError):
            parse_bins_line(encoded(data))
        data["bins"][0] = None
        with self.assertRaises(ValueError):
            parse_bins_line(encoded(data))


class DatabaseTests(unittest.TestCase):
    def recorder(self, db=None):
        connector = MagicMock()
        if db is not None:
            connector.connect.return_value = db
        patcher = patch("mysql_recorder.mysql", connector)
        patcher.start()
        self.addCleanup(patcher.stop)
        recorder = MySQLRecorder(settings(SAVE_DATABASE=True))
        self.addCleanup(recorder.close)
        return recorder, connector

    def test_server_connection_omits_database_but_default_selects_it(self):
        recorder, connector = self.recorder()
        recorder.connect(None)
        self.assertNotIn("database", connector.connect.call_args.kwargs)
        recorder.connect()
        self.assertEqual(connector.connect.call_args.kwargs["database"], "new_database")
        recorder.connect("override")
        self.assertEqual(connector.connect.call_args.kwargs["database"], "override")

    def test_initialize_additive_schema_and_closes_both_connections(self):
        recorder, connector = self.recorder()
        server, db = MagicMock(), MagicMock()
        connector.connect.side_effect = [server, db]
        recorder.initialize()
        self.assertNotIn("database", connector.connect.call_args_list[0].kwargs)
        self.assertEqual(connector.connect.call_args_list[1].kwargs["database"], "new_database")
        statements = [call.args[0] for call in db.cursor().execute.call_args_list]
        self.assertEqual(len(statements), 4)
        self.assertIn("bin_capacity_reading", statements[0])
        for connection in (server, db):
            connection.cursor().close.assert_called_once()
            connection.close.assert_called_once()
        self.assertIn("distance_cm DOUBLE NULL", SCHEMA)
        self.assertIn("fill_percent DOUBLE NULL", SCHEMA)

    def test_initialize_failure_still_closes_server_and_cursor(self):
        server = MagicMock()
        recorder, _ = self.recorder(server)
        server.cursor().execute.side_effect = RuntimeError("CREATE denied")
        with self.assertRaises(RuntimeError):
            recorder.initialize()
        server.cursor().close.assert_called_once()
        server.close.assert_called_once()

    def test_atomic_four_row_parameterized_insert_common_timestamp(self):
        db = MagicMock()
        recorder, _ = self.recorder(db)
        snapshot = parse_bins_line(encoded())
        recorder.record_bin_capacity(snapshot)
        db.start_transaction.assert_called_once()
        sql, rows = db.cursor().executemany.call_args.args
        self.assertEqual(sql.count("%s"), 8)
        self.assertEqual(len(rows), 4)
        self.assertEqual([row[1] for row in rows], [0, 1, 2, 3])
        self.assertTrue(all(row[0] == 7 and row[6] == 123 for row in rows))
        self.assertTrue(all(row[7] is snapshot.recorded_at for row in rows))
        self.assertTrue(all(row[4] is None for row in rows))
        db.commit.assert_called_once()
        db.rollback.assert_not_called()
        db.cursor().close.assert_called_once()
        db.close.assert_called_once()

    def test_write_failure_rolls_back_and_closes(self):
        db = MagicMock()
        recorder, _ = self.recorder(db)
        db.cursor().executemany.side_effect = RuntimeError("insertion failure")
        with self.assertRaises(RuntimeError):
            recorder.record_bin_capacity(parse_bins_line(encoded()))
        db.rollback.assert_called_once()
        db.commit.assert_not_called()
        db.cursor().close.assert_called_once()
        db.close.assert_called_once()

    def test_cursor_failure_rolls_back_and_closes_connection(self):
        db = MagicMock()
        recorder, _ = self.recorder(db)
        db.cursor.side_effect = RuntimeError("cursor failure")
        with self.assertRaises(RuntimeError):
            recorder.record_bin_capacity(parse_bins_line(encoded()))
        db.rollback.assert_called_once()
        db.close.assert_called_once()

    def test_disabled_database_never_connects(self):
        with patch("mysql_recorder.mysql", None):
            recorder = MySQLRecorder(settings())
        with patch.object(recorder, "connect") as connect:
            recorder.initialize()
            recorder.record_bin_capacity(parse_bins_line(encoded()))
            recorder.close()
            connect.assert_not_called()


class PersistenceWorkerTests(unittest.TestCase):
    def test_disabled_writer_does_not_initialize_or_spawn_worker(self):
        factory = MagicMock()
        writer = TelemetryWriter(settings(), recorder_factory=factory).start()
        self.assertFalse(writer.submit(parse_bins_line(encoded())))
        self.assertTrue(writer.close())
        self.assertIsNone(writer._thread)
        factory.assert_not_called()

    def test_worker_recovers_after_failed_snapshot_and_flushes_on_close(self):
        recorder = FakeRecorder(failures=1)
        writer = TelemetryWriter(settings(SAVE_DATABASE=True), recorder=recorder)
        with self.assertLogs("ubuntu-esp32-camera.bins", level="ERROR"):
            writer.submit(parse_bins_line(encoded(frame(1))))
            writer.submit(parse_bins_line(encoded(frame(2))))
            self.assertTrue(writer.close())
        self.assertEqual([s.esp_uptime_ms for s in recorder.snapshots], [2])
        self.assertEqual(recorder.initialized, 1)
        self.assertTrue(recorder.closed)
        self.assertEqual(writer.queue.unfinished_tasks, 0)
        self.assertNotIn(threading.get_ident(), recorder.threads)

    def test_bounded_queue_drops_whole_snapshot_without_blocking(self):
        release = threading.Event()
        recorder = FakeRecorder(release=release)
        writer = TelemetryWriter(settings(SAVE_DATABASE=True), recorder=recorder, queue_size=1)
        self.addCleanup(release.set)
        self.addCleanup(writer.close)
        self.assertTrue(writer.submit(parse_bins_line(encoded(frame(1)))))
        self.assertTrue(recorder.entered.wait(1))
        self.assertTrue(writer.submit(parse_bins_line(encoded(frame(2)))))
        with self.assertLogs("ubuntu-esp32-camera.bins", level="WARNING"):
            started = time.monotonic()
            self.assertFalse(writer.submit(parse_bins_line(encoded(frame(3)))))
            self.assertLess(time.monotonic() - started, 0.2)
        release.set()
        self.assertTrue(writer.close())
        self.assertEqual([s.esp_uptime_ms for s in recorder.snapshots], [1, 2])


class SerialMonitorTests(unittest.TestCase):
    def monitor(self, cfg=None, recorder=None, **kwargs):
        cfg = cfg or settings()
        port = FakeSerial()
        writer = TelemetryWriter(cfg, recorder=recorder)
        monitor = SerialMonitor(port, cfg, telemetry_writer=writer, **kwargs).start()
        self.addCleanup(monitor.close)
        return port, monitor

    def test_bins_and_ping_interleave_while_busy_and_database_is_blocked(self):
        release = threading.Event()
        recorder = FakeRecorder(release=release)
        cfg = settings(SAVE_DATABASE=True)
        port, monitor = self.monitor(cfg, recorder)
        self.addCleanup(release.set)
        monitor.set_busy(True)
        baseline = len(port.lines())
        payload = (encoded(frame(10)) + "\n").encode()
        port.feed(payload[:80])
        port.feed(payload[80:])
        self.assertTrue(recorder.entered.wait(1))
        port.feed("PING\n" + encoded(frame(20)) + "\nPONG\n")
        until(lambda: "PONG" in port.lines()[baseline:])
        until(lambda: monitor.telemetry_writer.queue.qsize() == 1)
        self.assertNotIn("READY", port.lines()[baseline:])
        self.assertEqual(len(port.readers), 1)
        self.assertNotIn(threading.get_ident(), port.readers)
        release.set()
        monitor.close()
        self.assertEqual([s.esp_uptime_ms for s in recorder.snapshots], [10, 20])
        self.assertTrue(recorder.closed)
        self.assertFalse(monitor._thread.is_alive())

    def test_ping_ready_only_when_idle_and_triggers_bounded(self):
        port, monitor = self.monitor()
        port.feed("PING\n")
        until(lambda: "PONG" in port.lines())
        self.assertIn("READY", port.lines())
        port.feed("TRIGGER\nCAPTURE\nSTART\n")
        until(lambda: monitor.triggers.qsize() == 1)
        trigger = monitor.get_trigger(timeout=1)
        self.assertEqual(trigger, "TRIGGER")
        self.assertTrue(monitor.busy)
        baseline = len(port.lines())
        port.feed("PING\n")
        until(lambda: "PONG" in port.lines()[baseline:])
        self.assertNotIn("READY", port.lines()[baseline:])
        monitor.set_busy(False)
        self.assertEqual(port.lines()[-1], "READY")

    def test_malformed_and_oversized_lines_resynchronize(self):
        recorder = FakeRecorder()
        port, monitor = self.monitor(settings(SAVE_DATABASE=True), recorder)
        with self.assertLogs("ubuntu-esp32-camera.bins", level="WARNING"):
            port.feed("BINS {\n")
            port.feed(b"x" * (MAX_LINE_BYTES + 1))
            port.feed("TRIGGER\n")  # oversized frame tail must not become a trigger
            port.feed(b"BINS \xff\n")
            port.feed(encoded(frame(42)) + "\n")
            until(lambda: bool(recorder.snapshots))
        self.assertEqual([s.esp_uptime_ms for s in recorder.snapshots], [42])
        self.assertTrue(monitor.triggers.empty())
        monitor.raise_if_failed()

    def test_telemetry_only_ignores_trigger_with_warning(self):
        port, monitor = self.monitor(accept_triggers=False)
        with self.assertLogs("ubuntu-esp32-camera.bins", level="WARNING") as logs:
            port.feed("TRIGGER\nPING\n")
            until(lambda: "PONG" in port.lines())
        self.assertIn("telemetry-only", " ".join(logs.output))
        self.assertTrue(monitor.triggers.empty())
        self.assertFalse(monitor.busy)

    def test_receiver_failure_is_logged_and_propagated(self):
        port, monitor = self.monitor()
        with self.assertLogs("ubuntu-esp32-camera.bins", level="ERROR"):
            port.error = OSError("Disconnected fake UART")
            until(lambda: not monitor._thread.is_alive())
        with self.assertRaisesRegex(RuntimeError, "receiver failed"):
            monitor.get_trigger(timeout=0.01)

    def test_ready_not_sent_for_reserved_trigger(self):
        port, monitor = self.monitor()
        port.feed("TRIGGER\n")
        until(lambda: monitor.triggers.qsize() == 1)
        baseline = len(port.lines())
        port.feed("PING\n")
        until(lambda: "PONG" in port.lines()[baseline:])
        self.assertNotIn("READY", port.lines()[baseline:])
        self.assertEqual(monitor.get_trigger(), "TRIGGER")
        self.assertTrue(monitor.busy)


class MainModeTests(unittest.TestCase):
    def test_real_telemetry_only_main_runs_without_any_ml_imports(self):
        script = r'''
import builtins, sys, types
real_import = builtins.__import__
def guarded(name, *args, **kwargs):
    if name.split('.')[0] in {'cv2', 'numpy', 'ultralytics', 'tta_inference'}:
        raise AssertionError('ML dependency imported: ' + name)
    return real_import(name, *args, **kwargs)
builtins.__import__ = guarded
import esp32_dual_camera_capture as worker
class Port:
    def __init__(self, *a, **kw): pass
    def __enter__(self): return self
    def __exit__(self, *a): pass
class Monitor:
    def __init__(self, port, config, **kw):
        assert kw['accept_triggers'] is False
    def __enter__(self): return self
    def __exit__(self, *a): pass
    def raise_if_failed(self): raise KeyboardInterrupt
sys.modules['serial'] = types.SimpleNamespace(Serial=Port)
worker.config.BIN_TELEMETRY_ONLY = True
worker.config.SERIAL_DISABLED = False
worker.config.SAVE_DATABASE = False
worker.config.SERIAL_PORT = 'fake-serial'
worker.SerialMonitor = Monitor
worker.discover_serial_port = lambda: 'fake-serial'
assert worker.main() == 0
assert all(name not in sys.modules for name in ('cv2', 'numpy', 'ultralytics', 'tta_inference'))
'''
        completed = subprocess.run([sys.executable, "-c", script], cwd=ROOT,
                                   capture_output=True, text=True, timeout=15)
        self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)

    def test_normal_local_mode_preserves_recognition_flow(self):
        worker = importlib.import_module("esp32_dual_camera_capture")
        cfg = settings(BIN_TELEMETRY_ONLY=False, LOG_LEVEL="INFO", MAX_CAMERAS=2,
                       WEIGHTS_PATH=ROOT / "fake-weights", SERIAL_DISABLED=True,
                       LOCAL_LOOP_MODE=False, TRIGGER_ID_FORMAT="%Y%m%d_%H%M%S_%f")
        yolo = MagicMock()
        modules = {"cv2": SimpleNamespace(), "numpy": SimpleNamespace(),
                   "ultralytics": SimpleNamespace(YOLO=yolo),
                   "tta_inference": SimpleNamespace(Detection=object, predict_fused=MagicMock())}
        with patch.object(worker, "config", cfg), patch.dict(sys.modules, modules), \
             patch.object(Path, "is_file", return_value=True), \
             patch.object(worker, "discover_logitech_cameras", return_value=[Path("/dev/video0")]), \
             patch.object(worker, "capture_trigger", return_value={"final_class_id": 0}) as capture, \
             patch("builtins.print"):
            self.assertEqual(worker.main(), 0)
        yolo.assert_called_once_with(str(cfg.WEIGHTS_PATH))
        self.assertEqual(capture.call_args.args[1], [Path("/dev/video0")])


if __name__ == "__main__":
    unittest.main()
