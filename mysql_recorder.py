"""MySQL persistence for Ubuntu ESP32 camera results."""
from __future__ import annotations

import json
import logging
import secrets
from concurrent.futures import Future, ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from typing import Any

LOGGER = logging.getLogger("ubuntu-esp32-camera.db")

try:
    import mysql.connector
except ImportError:  # pragma: no cover
    mysql = None
else:
    mysql = mysql.connector

SCHEMA = """
CREATE TABLE IF NOT EXISTS recognition_session (id VARCHAR(96) PRIMARY KEY, machine_id INT NOT NULL, folder_name VARCHAR(160) NOT NULL UNIQUE, final_class VARCHAR(128), final_class_id INT, final_confidence DOUBLE, image_count INT DEFAULT 0, started_at DATETIME(6) NOT NULL, completed_at DATETIME(6), processing_ms DOUBLE, vote_result_json JSON, status VARCHAR(32) NOT NULL, created_at DATETIME(6) NOT NULL, updated_at DATETIME(6) NOT NULL) ENGINE=InnoDB;
CREATE TABLE IF NOT EXISTS recognition_image (id BIGINT PRIMARY KEY AUTO_INCREMENT, session_id VARCHAR(96) NOT NULL, camera_index INT NOT NULL, position VARCHAR(64) NOT NULL, attempt_no INT NOT NULL, image_kind VARCHAR(32) NOT NULL, image_path TEXT, object_count INT NOT NULL, recognized TINYINT(1) NOT NULL, created_at DATETIME(6) NOT NULL, updated_at DATETIME(6) NOT NULL, INDEX(session_id)) ENGINE=InnoDB;
CREATE TABLE IF NOT EXISTS recognition_object (id BIGINT PRIMARY KEY AUTO_INCREMENT, image_id BIGINT NOT NULL, class_id INT NOT NULL, class_name VARCHAR(128) NOT NULL, confidence DOUBLE NOT NULL, bbox_x1 DOUBLE NOT NULL, bbox_y1 DOUBLE NOT NULL, bbox_x2 DOUBLE NOT NULL, bbox_y2 DOUBLE NOT NULL, created_at DATETIME(6) NOT NULL, updated_at DATETIME(6) NOT NULL, INDEX(image_id)) ENGINE=InnoDB;
CREATE TABLE IF NOT EXISTS bin_calibration (machine_id INT NOT NULL, class_id INT NOT NULL, class_name VARCHAR(64) NOT NULL, empty_distance_cm DOUBLE NOT NULL, full_distance_cm DOUBLE NOT NULL, updated_at DATETIME(6) NOT NULL, PRIMARY KEY(machine_id,class_id)) ENGINE=InnoDB;
CREATE TABLE IF NOT EXISTS bin_capacity_reading (id BIGINT PRIMARY KEY AUTO_INCREMENT, machine_id INT NOT NULL, class_id INT NOT NULL, class_name VARCHAR(64) NOT NULL, distance_cm DOUBLE NULL, fill_percent DOUBLE NULL, status VARCHAR(32) NOT NULL, recorded_at DATETIME(6) NOT NULL, INDEX(machine_id,class_id,recorded_at)) ENGINE=InnoDB;
CREATE TABLE IF NOT EXISTS bin_state_event (id BIGINT PRIMARY KEY AUTO_INCREMENT, machine_id INT NOT NULL, class_id INT NOT NULL, class_name VARCHAR(64) NOT NULL, state VARCHAR(16) NOT NULL, started_at DATETIME(6) NOT NULL, ended_at DATETIME(6) NULL, start_distance_cm DOUBLE NULL, start_fill_percent DOUBLE NULL, INDEX(machine_id,class_id,ended_at), INDEX(started_at)) ENGINE=InnoDB;
"""

_DEFAULT_DB = object()


class MySQLRecorder:
    def __init__(self, config):
        self.config = config
        self.enabled = bool(config.SAVE_DATABASE)
        self.save_files = bool(config.SAVE_FILES)
        if self.enabled and mysql is None:
            raise RuntimeError("mysql-connector-python is required when SAVE_DATABASE is enabled")
        self._executor = ThreadPoolExecutor(max_workers=4, thread_name_prefix="mysql-recorder")
        self._pending: list[Future] = []
    def connect(self, database=_DEFAULT_DB):
        kwargs = dict(host=config_value(self.config, 'DB_HOST'), port=config_value(self.config, 'DB_PORT'), user=config_value(self.config, 'DB_USER'), password=config_value(self.config, 'DB_PASSWORD'), connection_timeout=10)
        # database=None connects to the server only (needed before CREATE DATABASE).
        name = config_value(self.config, 'DB_NAME') if database is _DEFAULT_DB else database
        if name:
            kwargs['database'] = name
        return mysql.connect(**kwargs)

    def initialize(self):
        if not self.enabled: return
        server = self.connect(None); cur = server.cursor(); name = config_value(self.config, 'DB_NAME'); cur.execute(f"CREATE DATABASE IF NOT EXISTS `{name}` CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci"); server.commit(); server.close()
        db = self.connect(); cur = db.cursor()
        for statement in SCHEMA.split(';'):
            if statement.strip(): cur.execute(statement)
        db.commit(); db.close()

    def create_session(self, requested=None):
        root = self.config.OUTPUT_DIR
        if self.save_files:
            root.mkdir(parents=True, exist_ok=True)
        if requested:
            session_id = requested
            folder = root / session_id
            if self.save_files:
                folder.mkdir(parents=True, exist_ok=True)
            return session_id, folder
        folder_name = f"{datetime.now().strftime('%Y%m%d_%H%M%S')}_{secrets.randbelow(1000000):06d}"
        session_id = folder_name
        folder = root / folder_name
        if self.save_files:
            folder.mkdir(parents=True, exist_ok=True)
        if self.enabled:
            now = datetime.utcnow()
            db = self.connect()
            cur = db.cursor()
            cur.execute("INSERT IGNORE INTO recognition_session (id,machine_id,folder_name,started_at,status,created_at,updated_at) VALUES (%s,%s,%s,%s,%s,%s,%s)", (session_id,self.config.MACHINE_ID,folder_name,now,'running',now,now))
            db.commit()
            db.close()
        return session_id, folder

    def record(self, session_id, camera_index, attempt, kind, image, detections):
        session_id, folder = self.create_session(session_id) if not session_id else (session_id, self.config.OUTPUT_DIR / session_id)
        if self.save_files:
            folder.mkdir(parents=True, exist_ok=True)
        path = None
        if self.save_files and image is not None:
            path = folder / f"camera_{camera_index + 1}_{kind}_attempt_{attempt}_{secrets.token_hex(3)}.jpg"; path.write_bytes(image)
        if self.enabled:
            now = datetime.utcnow(); db = self.connect(); cur = db.cursor(); cur.execute("INSERT INTO recognition_image (session_id,camera_index,position,attempt_no,image_kind,image_path,object_count,recognized,created_at,updated_at) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)", (session_id,camera_index,f'camera_{camera_index + 1}',attempt,kind,str(path) if path else None,len(detections),int(bool(detections)),now,now)); image_id = cur.lastrowid
            for item in detections:
                box = item.bbox if hasattr(item, "bbox") else (item.get("bbox") or [0, 0, 0, 0])
                class_id = item.class_id if hasattr(item, "class_id") else item.get("class_id", -1)
                class_name = item.class_name if hasattr(item, "class_name") else item.get("class", "unknown")
                confidence = item.confidence if hasattr(item, "confidence") else item.get("confidence", 0.0)
                cur.execute("INSERT INTO recognition_object (image_id,class_id,class_name,confidence,bbox_x1,bbox_y1,bbox_x2,bbox_y2,created_at,updated_at) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)", (image_id,class_id,class_name,confidence,*box,now,now))
            cur.execute("UPDATE recognition_session SET image_count=image_count+1,updated_at=%s WHERE id=%s", (now,session_id)); db.commit(); db.close()
        return session_id

    def record_async(self, session_id, camera_index, attempt, kind, image, detections):
        if not self.enabled and not self.save_files:
            return session_id
        future = self._executor.submit(self.record, session_id, camera_index, attempt, kind, image, detections)
        self._pending.append(future)
        return session_id

    def flush(self):
        pending, self._pending = self._pending, []
        errors = []
        for future in pending:
            try:
                future.result()
            except Exception as exc:  # keep draining so every error is reported once
                errors.append(exc)
        if errors:
            raise RuntimeError(f"{len(errors)} database write(s) failed; first error: {errors[0]}")

    def close(self):
        self._executor.shutdown(wait=True)

    def complete(self, session_id, summary, started_at=None, status='completed'):
        if not self.enabled:
            return
        now = datetime.utcnow()
        processing_ms = None
        if started_at is not None:
            import time
            processing_ms = round((time.perf_counter() - started_at) * 1000, 1)
        db = self.connect()
        cur = db.cursor()
        cur.execute(
            "UPDATE recognition_session SET final_class=%s, final_class_id=%s, final_confidence=%s, completed_at=%s, processing_ms=%s, vote_result_json=%s, status=%s, updated_at=%s WHERE id=%s",
            (summary.get('class'), summary.get('class_id'), summary.get('confidence'), now, processing_ms, json.dumps(summary), status, now, session_id),
        )
        db.commit()
        db.close()


    def record_bin_capacity(self, snapshot):
        """Commit all four measurements together, using their common UTC receipt time."""
        if not self.enabled:
            return
        try:
            now = datetime.utcnow()
            db = self.connect()
            cur = db.cursor()
            for reading in snapshot.bins:
                cur.execute(
                    "INSERT INTO bin_capacity_reading (machine_id, class_id, class_name, distance_cm, fill_percent, status, recorded_at) VALUES (%s, %s, %s, %s, %s, %s, %s)",
                    (self.config.MACHINE_ID, reading.class_id, reading.class_name, reading.distance_cm, reading.fill_percent, reading.status, now)
                )
            db.commit()
            db.close()
        except Exception:
            LOGGER.exception("Failed to record bin capacity snapshot")

    def update_bin_calibration(self, class_id, class_name, empty_cm, full_cm):
        """Update or insert bin calibration parameters."""
        if not self.enabled:
            return
        try:
            now = datetime.utcnow()
            db = self.connect()
            cur = db.cursor()
            cur.execute(
                "INSERT INTO bin_calibration (machine_id, class_id, class_name, empty_distance_cm, full_distance_cm, updated_at) VALUES (%s, %s, %s, %s, %s, %s) ON DUPLICATE KEY UPDATE empty_distance_cm=%s, full_distance_cm=%s, updated_at=%s",
                (self.config.MACHINE_ID, class_id, class_name, empty_cm, full_cm, now, empty_cm, full_cm, now)
            )
            db.commit()
            db.close()
        except Exception:
            LOGGER.exception("Failed to update bin calibration")


def config_value(config, name):
    return getattr(config, name)
