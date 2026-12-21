# ESP32 Waste Sorter Controller

Arduino sketch for an ESP32 connected by USB to an NVIDIA Jetson Nano running
`esp32_dual_camera_capture.py`.

## Responsibilities

The ESP32 controls:

1. Infrared object-entry detection.
2. A step/dir motor for the rotating waste-bin carousel.
3. An MG996R servo on GPIO18 for the 90-degree bottom platform.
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

If Ubuntu is not READY, recognition times out, or the result has no valid class, the firmware defaults to class 1 (Other) with confidence 0 and completes the normal sort cycle.
Motion or homing timeouts stop pulses and lock further cycles until restart.

## Production mode (currently enabled)

Firmware `waste-sorter-production-v1` sets `FIXED_CLASS_TEST_MODE = false`.
On startup the platform closes and the carousel homes to GPIO33. After
`ESP32_READY`, IR entry turns on the inspection LED and requests actual Ubuntu
recognition over USB Serial. The returned class determines the carousel angle;
the LED turns off before movement. The servo opens, holds for 2 seconds, closes,
and the carousel reverses to the home sensor before `CYCLE_DONE`.

Run `python esp32_dual_camera_capture.py` on Ubuntu. It must own the serial port;
do not leave an Arduino serial monitor open on the same port. Ultrasonic
measurements remain console logs only; capacity/database integration is deferred.

## Temporary wiring test (disabled)

`FIXED_CLASS_TEST_MODE = true` skips the inspection LED and Ubuntu handshake /
recognition. IR entry (distance <= 25 cm) triggers fixed class `TEST_CLASS_ID = 2`
(Paper, 180 degrees). No Python worker is needed; USB serial is still used for logs.
There is no mechanical movement at boot in this mode. On the first IR trigger,
the servo closes and the bin homes to establish zero, then the normal 180-degree
rotation, servo opening, 2-second drop, servo closing and sensor homing runs.
Subsequent cycles start from the home established by the preceding cycle.
Remove the object until distance >= 32 cm is observed before triggering again.
Set `FIXED_CLASS_TEST_MODE = false` and recompile/upload to restore recognition
and startup homing. Test mode retains motion/homing timeouts and fault locking.

## Motion sequence

```text
IR detects object
  -> turn inspection LED on, wait for Jetson READY
  -> send TRIGGER, receive DONE JSON, turn LED off
  -> validate final_class_id
  -> rotate carousel to 0/90/180/270 degrees for Metal/Other/Paper/Plastic
  -> hold carousel position (TB6600 must remain enabled)
  -> command MG996R to 90 degrees, allow 800 ms for travel
  -> wait 2 seconds with platform open
  -> command MG996R to 0 degrees, allow 800 ms for travel
  -> reverse carousel until GPIO33 home input is LOW and stable for 20 ms
  -> stop pulses, set position zero, emit CYCLE_DONE
```

In recognition mode, on startup the servo closes and the carousel homes before ESP32_READY is emitted.
Homing uses a fixed 200 steps/s speed and a 30-second timeout; motion faults
require a restart. The home sensor is required. Test empty before adding waste.
The class positions assume 1600 pulses per carousel revolution (output-shaft calibration, firmware `BIN_STEPS_PER_REV`), including any
gearing; match BIN_STEPS_PER_REV to the driver DIP switches and mechanism.
Servo angles, pulse endpoints and 800 ms travel allowance need physical calibration.

## Wiring notes

| Connection | ESP32 GPIO / requirement |
| --- | --- |
| TB6600 PUL+ | GPIO25 |
| TB6600 PUL- | Signal GND |
| TB6600 DIR+ | GPIO17, inverted in firmware |
| TB6600 DIR- | Signal GND (compatible interface) |
| Home sensor signal | GPIO33, INPUT_PULLUP, LOW means home |
| MG996R signal | GPIO18 |
| Inspection LED MOSFET | GPIO5, active HIGH |
| Analog IR signal | GPIO34 |

- The specified PUL+ and DIR- wiring uses opposite signal polarities. Firmware
  sets BIN_DIR_INVERTED=true. Use BIN_CLOCKWISE_POSITIVE to change physical travel direction.
- TB6600 modules vary: verify input current and 3.3 V compatibility. Use a suitable
  transistor/buffer interface for a module requiring 5 V; never expose an ESP32
  GPIO to 5 V, including through DIR+ and the driver's optocoupler circuit.
- TB6600 must remain enabled to provide holding torque. ENA is not controlled by
  this sketch; configure the driver accordingly. Holding also continues at home.
- Power MG996R from an external regulated 5–6 V supply sized for stall current,
  and join its GND to ESP32 GND. Do not power the servo from ESP32 3.3 V.
- Use separate appropriate motor power and a 3.3 V-safe home sensor output.
  For a normally open dry contact, connect GPIO33 to GND when home is reached.
- Connect the ESP32 data USB port to the Ubuntu/Jetson host.



现在脚本做到 就是识别完物件得出结果后 关闭led 灯，
接着， 需要控制 TB6600, 连接步进马达， 根据识别物件的结果 旋转指定角度，物件会有四种 种类， 详情在/var/python_project/yolo_test/ubuntu_esp32_camera/esp32_dual_camera_capture.py， 步进马达旋转完指定角度， hold 住， 接下来 发出信号给MG996R 舵机，旋转90度， 移开底部平台， 等待2s，然后复位， 步进马达复位， 步进马达持续复位直至收到homing sensor 的讯号， 停止工作
*homing sensor 在ESP32 IO33
*舵机 在ESP32 IO18
*步进马达的TB6600
方向 - 在 ESP32 3V3
脉冲 + 在 ESP32 IO25
PUL− 在 ESP32 3V3
DIR+ 在 ESP32 IO17
ENA+、ENA− 空
TB6600 电源 VCC、GND 额外电源 12V 5A



可不可以先跳过开灯调用ubuntu_esp32_camera/esp32_dual_camera_capture.py识别的过程, 直接给定结果为2, 先测试线路是否正常,IR distance sensor 侦测保留,他是一切开始信号, IR 检测到就开始调用 舵机, 步进


舵机 和 步进马达 已经成功运作， 接下来要 需要加多四只 HC-SR04 超声波sensor，HC-SR04 超声波sensor 经过等电平转换模块连接ESP32, 用来检测 四个种类的垃圾桶 容量情况， 可以把信号传送给 ubuntu_esp32_camera/esp32_dual_camera_capture.py 然后在 esp32_dual_camera_capture.py 保存进数据库， 所以 
第一只超声波sensor RX 直接连接 在ESP32 IO13， TX 经电平模块  在ESP32 IO14
第二只超声波sensor RX 直接连接 在ESP32 IO27， TX 经电平模块  在ESP32 IO19
第三只超声波sensor RX 直接连接 在ESP32 IO21， TX 经电平模块  在ESP32 IO22
第四只超声波sensor RX 直接连接 在ESP32 IO23， TX 经电平模块 在ESP32 IO16




修改了 ubuntu_esp32_camera/esp32_uart_ir_monitor_test/esp32_uart_ir_monitor_test.ino 吗 


再改成简单的 数字 1, 2, 传送， 不要发送太长的字符串给 esp32, 看看能不能接收到
esp32的 RX TX 可以通过 ST-Link v2 连接nano吗

没有下一步动作， 需要修改代码吗
识别结束后， 步进马达旋转指定角度， 然后舵机运作， 然后步进马达似乎往同一方向继续旋转， 没有返回复原

转去IO15 可以吗

2026-10-29 23:01:14,519 INFO ubuntu-esp32-camera: ESP32 -> [INFO] Parsing JSON: {"trigger_id":"20261029_230021_988592","timestamp":"2026-10-29T15:01:14.304534+00:00","camera_count":2,"final_class":"Plastic","final_class_id":3,"final_confidence":0.688,"results":[{"camera":"camera_1","device":"/dev/video0","status":"ok","stable":true,"iterations":3,"zoom_mode":"hardware","final_detection":{"class_id":3,"class":"Plastic","confidence":0.6884,"bbox":[512,249,814,624],"support":1,"tested_variants":1,"support_ratio":1.0,"variants":["original"]},"files":["/var/python_project/yolo_test/ubuntu_esp32_camera/output/20261029_230021_988592/camera_1_final.jpg"],"error":null},{"camera":"camera_2","device":"/dev/video2","status":"no_detection","stable":false,"iterations":4,"zoom_mode":"hardware","final_detection":null,"files":[],"error":null}]}
现在步进马达面对这个result旋转了一圈半

返程靠撞到 HOME_PIN sensor 停止


1 README 是错的， 代码为准， 代码是经过测试了
2 识别失败可不可以默认为 other



I want to change  /var/python_project/yolo_test/ubuntu_esp32_camera/esp32_waste_sorter/esp32_waste_sorter.ino

constexpr float METAL_BIN_DEGREES = 0.0f;
constexpr float PLASTIC_BIN_DEGREES = 90.0f;
constexpr float PAPER_BIN_DEGREES = 180.0f;
constexpr float OTHER_BIN_DEGREES = 270.0f;

and update 
/var/python_project/yolo_test/ubuntu_esp32_camera/esp32_dual_camera_capture.py file

学习一下项目， 路径在/var/python_project/yolo_test/ubuntu_esp32_camera, 主要是 /var/python_project/yolo_test/ubuntu_esp32_camera/esp32_dual_camera_capture.py 和 /var/python_project/yolo_test/ubuntu_esp32_camera/esp32_waste_sorter/esp32_waste_sorter.ino


camera_2 拍原始图片两边灰色太多， 右边的镜头也被拍到， 会导致误识别， 我想在 camera_2 拍完照片之后主动截取中间的画面再去识别， 但是识别失败再逐步放大镜头， 也就是截取少一点

帮我检查一下 /var/python_project/yolo_test/ubuntu_esp32_camera/esp32_dual_camera_capture.py 和 /var/python_project/yolo_test/ubuntu_esp32_camera/esp32_waste_sorter/esp32_waste_sorter.ino 保存 Bin Capacity Monitor的数据

现在的Bin Capacity Monitor 是清空状态的， 需要重新设定初始值 