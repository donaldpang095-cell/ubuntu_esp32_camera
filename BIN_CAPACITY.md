# 四路 HC-SR04 串口测距测试

当前阶段仅由 ESP32 在 USB 串口 console 打印距离，不发送 BINS 协议，不接入 Python 或数据库。
IR 触发和 Ubuntu 实际识别分类已恢复生产模式（`FIXED_CLASS_TEST_MODE = false`）。
测距可在空闲时独立运行，无需触发 IR。上电时平台关闭、转盘先回零，随后等待 IR。
生产运行时由 Python 占用串口，超声波日志仍只打印距离，不写入容量数据库。

## 接线

HC-SR04 使用 TRIG/ECHO 脉冲接口，不是 UART。按最新接线说明，RX/TX 指传感器方向：
传感器 RX 对应 TRIG 输入，传感器 TX 对应 ECHO 输出。如果实际模块使用 UART RX/TX，
须先确认型号和协议，本固件的脉冲测距方式不适用。

| 传感器 | 默认对应桶 | 传感器 RX/TRIG，直接连接 | 传感器 TX/ECHO，经电平转换 |
| --- | --- | --- | --- |
| 1 | Metal 金属 | IO13 | IO14 |
| 2 | Other 其他 | IO27 | IO19 |
| 3 | Paper 纸类 | IO21 | IO22 |
| 4 | Plastic 塑料 | IO23 | IO16 |

HC-SR04 使用 5V 电源，TRIG 由 ESP32 3.3V 直接驱动；ECHO 经电平转换后输入 ESP32。
若具体模块不接受 3.3V 触发，TRIG 也需合适的电平转换。
模块低压侧参考 3.3V，高压侧参考 5V，各设备共地，ECHO 的 5V 不得直接进入 GPIO。
IO16 已用于第四路 ECHO，上位机原备用 UART2 RX16 不再可用，USB 串口不受影响。

## 观察方式

1. 编译、烧录 `esp32_waste_sorter/esp32_waste_sorter.ino`。
2. 仅观察距离时打开 Arduino 串口监视器，选择 115200 波特率；生产分类请关闭监视器，
   运行 `python esp32_dual_camera_capture.py`，由 Python 读取串口并显示日志。
3. 启动后会先测一组；空闲时每组完成后等待 2 秒再开始下一组。
4. 各路依次触发，至少间隔 65ms，避免同时发射造成串扰。
5. 每路读取 3 次，至少 2 次有效；3 次有效取中位数，2 次有效取平均。
   一组测量约需 1.2 秒（取决于 IR 主循环和回波等待）。
6. 电机动作、回零和识别等待期间暂停测距。投放并回零后，重新开始一组测量。

示例输出，数值仅为演示：

```text
[INFO] Firmware: waste-sorter-production-v1
[ULTRASONIC] ----- Four-bin distance readings -----
[ULTRASONIC] Sensor 1 Metal ECHO=14 TRIG=13 distance=35.2 cm status=ok
[ULTRASONIC] Sensor 2 Other ECHO=19 TRIG=27 distance=20.1 cm status=ok
[ULTRASONIC] Sensor 3 Paper ECHO=22 TRIG=21 distance=INVALID status=timeout
[ULTRASONIC] Sensor 4 Plastic ECHO=16 TRIG=23 distance=10.4 cm status=ok
```

- `ok`：有效距离，接受范围 2–400cm。
- `timeout`：有效回波不足，单次等待最多 25ms；检查供电、接线、TRIG/ECHO 和目标物。
- `out_of_range`：有效采样不足，且收到过超出范围的回波。
- `INVALID` 不代表空桶，不会假装显示为 0cm。

当前不计算容量百分比。待距离稳定后，再标定各桶空桶、满桶距离并接入 Python / 数据库。
如果探头安装在固定机架、桶随转盘转动，后续需要按实际桶位置映射类别。
