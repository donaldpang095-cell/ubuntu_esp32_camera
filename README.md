# Ubuntu ESP32 Camera Worker

This folder is a self-contained deployment unit for an Ubuntu host connected
to an ESP32 over USB serial and to one or two Logitech USB cameras.

Four HC-SR04 sensors are currently tested locally in the ESP32 serial console.
Python/database capacity integration is deferred. See [四路超声波串口测试](BIN_CAPACITY.md).

```text
ubuntu_esp32_camera/
├── config.py                         # Edit parameters here
├── esp32_dual_camera_capture.py     # Worker entry point
├── requirements.txt                  # Python dependencies
├── weights/
│   └── best.pt                       # Copy the trained checkpoint here
└── capture_results/                   # Created automatically
```

## Install on Ubuntu

Copy this folder to Ubuntu, then install the system tools and Python packages:

```bash
cd ubuntu_esp32_camera
python3 -m venv .venv
. .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
sudo apt install v4l-utils
```

For NVIDIA inference, install the matching PyTorch CUDA build before or after
`requirements.txt` according to the target Ubuntu/CUDA version.

The worker requires the checkpoint at:

```text
ubuntu_esp32_camera/weights/best.pt
```

Change all operational values in `config.py`. No command-line arguments are
required.

## Automatic Logitech camera detection

At startup the worker scans `/dev/video*` and checks Linux udev properties for:

- Logitech vendor ID `046d`
- Logitech vendor/model text
- A real `video-capture` capability
- A frame that OpenCV can actually read

It removes duplicate nodes belonging to the same physical device. Therefore:

- One usable Logitech camera found: process one camera.
- Two usable Logitech cameras found: process both cameras.
- No usable Logitech camera found: exit with an error.
- More than two found: use the first two stable capture nodes and log the list.

Inspect devices when diagnosing Linux permissions or camera names:

```bash
v4l2-ctl --list-devices
ls -l /dev/video*
```

The user running the worker normally needs to be in the `video` group:

```bash
sudo usermod -aG video "$USER"
```

Log out and back in after changing the group.

## ESP32 serial protocol

The serial port is also auto-detected when exactly one `/dev/ttyUSB*` or
`/dev/ttyACM*` device is present. To pin it, edit `SERIAL_PORT` in `config.py`.

The worker sends:

```text
READY
BUSY
DONE {json-result}
READY
```

The ESP32 triggers a cycle by sending one configured token followed by a newline:

```text
TRIGGER
```

`CAPTURE`, `START`, and `1` are also accepted by default. The accepted set is
editable through `TRIGGER_TOKENS`.

## Inspection sequence

Each available camera is processed independently. Each YOLO pass uses the
Ubuntu TTA implementation in `tta_inference.py`, aligned with the web service:

1. Capture a full frame.
2. Run the configured TTA variants and fuse overlapping evidence.
3. If no object is found, close and reopen that camera after 1, 2, and 3 seconds.
4. If multiple objects remain, select the smallest fused box, crop/zoom, capture a new frame, and repeat.
5. Stop only when one object remains or the crop has no detection.
6. After both cameras finish, use confidence/support-weighted cross-camera voting.

The final serial JSON exposes `final_class_id`, `final_class`, and
`final_confidence` for the ESP32. All intermediate images and detections remain
recorded when persistence is enabled.

## Legacy position stability

Each available camera is processed independently:

1. Capture a full frame.
2. Detect the highest-confidence object.
3. Crop that detection with `CROP_PADDING`.
4. Detect the crop again.
5. Map the crop box back to the full-frame coordinate system.
6. Stop when class, IoU, and center position are stable.
7. Otherwise increase zoom and capture another frame, up to `MAX_ITERATIONS`.

Position stability uses:

```text
same class
IoU >= POSITION_IOU_THRESHOLD
center movement <= CENTER_DISTANCE_THRESHOLD of image diagonal
```

The worker first tries OpenCV/UVC zoom and then `v4l2-ctl` using
`V4L2_ZOOM_CONTROL`. Cameras without a zoom control use digital crop-and-resize
and report `digital_fallback` in their JSON result. Optical zoom cannot be
forced when the Logitech model does not expose a motorized zoom control.

Results are written under `capture_results/<trigger_id>/`, including the final
annotated image and, when enabled, intermediate full/crop images.
