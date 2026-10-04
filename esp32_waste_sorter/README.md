# ESP32 Waste Sorter Controller

Arduino sketch for an ESP32 connected by USB to an NVIDIA Jetson Nano running
`esp32_dual_camera_capture.py`.

## Responsibilities

The ESP32 controls:

1. Infrared object-entry detection.
2. A step/dir motor for the rotating waste-bin carousel.
3. A step/dir motor for the 90-degree bottom platform.
4. USB Serial communication with the Jetson Nano.

The Jetson controls:

1. Logitech camera discovery and capture.
2. YOLO inference and retry/zoom inspection.
3. MySQL/image persistence.
4. Final class JSON returned to the ESP32.

The ESP32 does not run Python or YOLO. USB Serial is the control link.

## Files

```text
ubuntu_esp32_camera/
├── esp32_waste_sorter/
│   ├── esp32_waste_sorter.ino
│   └── README.md
├── esp32_dual_camera_capture.py
└── config.py
```

## Arduino IDE

Install board support for `ESP32 Dev Module`, then install these libraries from
Arduino Library Manager:

- `ArduinoJson` 7.x
- `AccelStepper`

Open `esp32_waste_sorter.ino`, select the actual ESP32 board and USB port, then
upload it. Set the GPIOs, motor steps, direction signs, home-switch usage and
class-to-bin angles at the top of the sketch before uploading.

## Jetson Nano setup

On Jetson, from the deployment folder:

```bash
cd ubuntu_esp32_camera
python3 -m venv .venv
. .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
sudo apt install -y v4l-utils
sudo usermod -aG dialout,video "$USER"
```

Log out and back in after changing groups. Copy the trained checkpoint to:

```text
ubuntu_esp32_camera/weights/best.pt
```

Set the operational values in `config.py`, especially `SERIAL_PORT` if more
than one serial device exists. With one `/dev/ttyUSB*` or `/dev/ttyACM*`, the
worker auto-detects it.

Start the worker:

```bash
. .venv/bin/activate
python esp32_dual_camera_capture.py
```

The worker sends `READY` after opening the serial device and waits for a trigger.

## Jetson Nano diagnostics

Before connecting the platform, run this on Jetson:

```bash
. .venv/bin/activate
python jetson_diagnostics.py
```

Record these values:

- `camera_probe`: both Logitech nodes must open and return frames.
- `inference_ms`: measured model inference time on the actual Nano.
- `cuda_build` and the model/device log: verify whether the installed Torch build actually uses CUDA.
- `v4l2_devices`: confirm the two cameras are distinct physical devices.

For USB stability, run the diagnostic several times with both cameras connected,
and watch `tegrastats` in another terminal:

```bash
watch -n 1 tegrastats
```

There is no Windows substitute for this test. USB bandwidth, power, JetPack,
Torch/CUDA compatibility and camera exposure behavior must be measured on the
actual Nano.

Both sides use newline-terminated UTF-8 at 115200 baud:

```text
ESP32 -> Jetson: TRIGGER\n
Jetson -> ESP32: BUSY\n
Jetson -> ESP32: DONE {json}\n
Jetson -> ESP32: READY\n
```

The JSON includes these top-level fields for the ESP32:

```json
{
  "final_class": "Metal",
  "final_class_id": 0,
  "final_confidence": 0.82,
  "camera_count": 2,
  "results": []
}
```

Class mapping is fixed:

```text
0 Metal
1 Other
2 Paper
3 Plastic
```

The ESP32 ignores a result with an invalid class ID and performs a fail-safe
reset instead. It also times out if Jetson does not return `DONE`.

## Motion sequence

```text
IR detects object
  -> wait for Jetson READY
  -> send TRIGGER
  -> parse final_class_id
  -> rotate bin carousel to configured class angle
  -> rotate bottom platform 90 degrees
  -> wait for the object to fall
  -> return platform to home
  -> return bin carousel to home
```

Home switches are strongly recommended. If a home pin is set to `-1`, the sketch
uses software position zero and assumes the mechanism was manually aligned at
startup. Test with no object and low motor speed before connecting the platform.

## Wiring notes

- Use external motor drivers and a separate motor power supply.
- Connect ESP32 GND to driver signal GND and sensor GND.
- Do not power stepper motors from the ESP32 3.3 V pin.
- Ensure the IR sensor output is 3.3 V safe. Use level shifting if needed.
- Add physical end stops or home switches for both axes.
- A USB cable must connect the ESP32 data port to a Jetson USB host port.

The exact GPIO and motor driver wiring depends on the ESP32 board and drivers;
verify pin assignments before powering motors.
