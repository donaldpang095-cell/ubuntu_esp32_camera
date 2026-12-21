import re

with open('esp32_dual_camera_capture.py', 'r') as f:\n    content = f.read()\n\n# Add global recorder after LOGGER definition\ncontent = content.replace(\n    'LOGGER = logging.getLogger("ubuntu-esp32-camera")',
    'LOGGER = logging.getLogger("ubuntu-esp32-camera")\n\n# Global recorder for capacity data (set in main)\n_global_recorder = None'
)

# Modify wait_for_trigger to process BIN_CAPACITY_JSON
old_pattern = '''            if line:
                LOGGER.info("ESP32 -> %s", line)
            if line.upper() == "PING":'''

new_pattern = '''            if line:
                LOGGER.info("ESP32 -> %s", line)
            
            if "BIN_CAPACITY_JSON" in line and _global_recorder is not None and _global_recorder.enabled:
                try:
                    json_str = line.split("BIN_CAPACITY_JSON", 1)[1].strip()
                    data = json.loads(json_str)
                    class_id = data.get("class_id", -1)
                    class_name = data.get("class_name", "Unknown")
                    distance_cm = data.get("distance_cm")
                    status = data.get("status", "unknown")
                    
                    if 0 <= class_id <= 3:
                        fill_percent = None
                        if distance_cm is not None:
                            empty_distance = getattr(config, 'BIN_EMPTY_DISTANCE_CM', [50.0] * 4)[class_id] if hasattr(config, 'BIN_EMPTY_DISTANCE_CM') else 50.0
                            full_distance = getattr(config, 'BIN_FULL_DISTANCE_CM', [10.0] * 4)[class_id] if hasattr(config, 'BIN_FULL_DISTANCE_CM') else 10.0
                            if full_distance < distance_cm < empty_distance:
                                fill_percent = ((empty_distance - distance_cm) / (empty_distance - full_distance)) * 100
                                fill_percent = max(0.0, min(100.0, fill_percent))
                        
                        db = _global_recorder.connect()
                        cur = db.cursor()
                        now = datetime.utcnow()
                        cur.execute(
                            "INSERT INTO bin_capacity_reading (machine_id, class_id, class_name, distance_cm, fill_percent, status, recorded_at) VALUES (%s, %s, %s, %s, %s, %s, %s)",
                            (config.MACHINE_ID, class_id, class_name, distance_cm, fill_percent, status, now)
                        )
                        db.commit()
                        db.close()
                        LOGGER.info("Recorded bin capacity: %s distance=%.1fcm fill=%.1f%% status=%s", 
                                   class_name, distance_cm or 0, fill_percent or 0, status)
                except Exception as e:\n                    LOGGER.error("Failed to record bin capacity: %s", e)
            
            if line.upper() == "PING":'''

content = content.replace(old_pattern, new_pattern)

# Modify main() to initialize global recorder
old_main = '''    # USB CDC can disappear briefly when the ESP32 resets or loses power.
    # Reopen the port instead of terminating the camera worker permanently.
    while True:'''

new_main = '''    # USB CDC can disappear briefly when the ESP32 resets or loses power.
    # Reopen the port instead of terminating the camera worker permanently.
    global _global_recorder
    _global_recorder = MySQLRecorder(config)
    try:
        _global_recorder.initialize()
    except Exception:
        LOGGER.exception("Database unavailable; continuing without database recording")
        _global_recorder.enabled = False

    while True:'''

content = content.replace(old_main, new_main)

with open('esp32_dual_camera_capture.py', 'w') as f:\n    f.write(content)\n\nprint("Done")
