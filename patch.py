import re
with open('esp32_dual_camera_capture.py', 'r') as f:\n    content = f.read()\n\n# Add global recorder after LOGGER\ncontent = content.replace(\n    'LOGGER = logging.getLogger("ubuntu-esp32-camera")',
    'LOGGER = logging.getLogger("ubuntu-esp32-camera")\n\n# Global recorder for capacity data (set in main)\n_global_recorder = None'
)

with open('esp32_dual_camera_capture.py', 'w') as f:\n    f.write(content)\nprint("Step 1 done")
