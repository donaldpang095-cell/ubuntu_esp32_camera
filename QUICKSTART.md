# 垃圾分类识别系统 - 快速开始指南

## 📁 项目结构

```
/var/python_project/yolo_test/ubuntu_esp32_camera/
├── start.sh                          # 🚀 启动脚本 (启动仪表板 + 摄像头采集)
├── check.sh                          # ✓ 环境检查脚本
├── esp32_dual_camera_capture.py      # 摄像头采集主程序
├── config.py                         # 配置文件
├── mysql_recorder.py                 # 数据库记录模块
├── tta_inference.py                  # TTA 推理模块
├── esp32_waste_sorter/
│   └── esp32_waste_sorter.ino        # ESP32 固件 (300秒超时)
├── dashboard/                        # 🌐 Django 仪表板
│   ├── manage.py
│   ├── recognition_dashboard/
│   ├── records/
│   ├── templates/
│   └── README.md
├── output/                           # 识别结果输出目录
├── weights/                          # YOLO 模型权重
└── logs/                             # 日志文件 (自动创建)
```

## 🚀 快速启动

### 1. 环境检查
```bash
cd /var/python_project/yolo_test/ubuntu_esp32_camera
bash check.sh
```

检查清单:
- ✓ Python 依赖 (Django, OpenCV, Ultralytics 等)
- ✓ MySQL 数据库连接
- ✓ 关键文件完整性
- ✓ 视频设备
- ✓ 串口设备 (ESP32)

### 2. 启动系统
```bash
# 启动仪表板 + 摄像头采集
./start.sh start

# 仅启动仪表板 (端口 8000)
./start.sh dashboard

# 仅启动摄像头采集
./start.sh camera

# 查看状态
./start.sh status

# 停止所有服务
./start.sh stop

# 重启所有服务
./start.sh restart
```

### 3. 自定义端口
```bash
# 启动仪表板在 8080 端口
DASHBOARD_PORT=8080 ./start.sh start

# 启动仪表板监听所有地址 (默认 0.0.0.0) 或特定地址
DASHBOARD_HOST=127.0.0.1 DASHBOARD_PORT=8000 ./start.sh start
```

## 🌐 访问仪表板

启动后访问:

| 页面 | URL | 功能 |
|------|-----|------|
| 主仪表板 | http://localhost:8000 | 概览、统计数据、垃圾桶状态 |
| 识别记录 | http://localhost:8000/sessions/ | 识别会话列表、过滤、分页 |
| 会话详情 | http://localhost:8000/sessions/<id>/ | 详细信息、投票结果、图像列表 |
| 容量监控 | http://localhost:8000/bins/ | 垃圾桶容量、标定参数、事件历史 |
| 管理后台 | http://localhost:8000/admin/ | 数据库管理、用户管理 |

**默认管理员账号:**
- 用户名: `admin`
- 密码: `admin123`

## 📊 API 端点

获取 JSON 格式的数据:

```bash
# 获取识别记录
curl http://localhost:8000/api/sessions/?limit=100&offset=0

# 获取垃圾桶容量数据
curl http://localhost:8000/api/bins/
```

## 📝 日志文件

日志文件存放在 `logs/` 目录:

```bash
# 查看仪表板日志
tail -f logs/dashboard.log

# 查看摄像头采集日志
tail -f logs/camera.log

# 实时查看两个日志
./start.sh logs
```

## ⚙️ 配置说明

### config.py 主要配置

**数据库**
```python
DB_HOST = "localhost"
DB_PORT = 3306
DB_USER = "root"
DB_PASSWORD = "password"  # 改为你的密码
DB_NAME = "yolo_recognition"
SAVE_DATABASE = True      # 启用数据库存储
```

**摄像头**
```python
MAX_CAMERAS = 2           # 最多使用 2 个摄像头
CAMERA_WIDTH = 1280
CAMERA_HEIGHT = 720
```

**ES32 串口**
```python
SERIAL_PORT = "/dev/ttyUSB0"  # ESP32 串口地址
SERIAL_BAUDRATE = 115200
```

**YOLO 模型**
```python
WEIGHTS_PATH = BASE_DIR / "weights" / "yolo26s_1024_v1" / "weights" / "best.pt"
IMAGE_SIZE = 640
DEVICE = "cpu"            # 使用 CPU (改为 "0" 使用 GPU)
```

**垃圾桶容量标定**
```python
BIN_CLASS_NAMES = ("Metal", "Other", "Paper", "Plastic")
BIN_EMPTY_DISTANCE_CM = (50.0, 50.0, 50.0, 50.0)   # 空桶时距离 (cm)
BIN_FULL_DISTANCE_CM = (10.0, 10.0, 10.0, 10.0)    # 满桶时距离 (cm)
```

## 🗄️ 数据库表

系统自动创建以下表:

| 表名 | 用途 |
|------|------|
| `recognition_session` | 识别会话 |
| `recognition_image` | 识别图像 |
| `recognition_object` | 识别对象 |
| `bin_capacity_reading` | 容量读数历史 |
| `bin_state_event` | 容量状态事件 |
| `bin_calibration` | 垃圾桶标定参数 |

## 🔧 故障排查

### 仪表板无法连接
```bash
# 检查端口是否被占用
lsof -i :8000

# 查看仪表板日志
tail -50 logs/dashboard.log

# 重启仪表板
./start.sh dashboard
```

### 摄像头采集无法启动
```bash
# 检查摄像头设备
ls -la /dev/video*

# 查看采集日志
tail -50 logs/camera.log

# 检查权限
sudo usermod -aG video $USER
```

### 数据库连接失败
```bash
# 检查 MySQL 是否运行
systemctl status mysql

# 测试数据库连接
mysql -h localhost -u root -ppassword yolo_recognition
```

### 串口设备未检测到
```bash
# 检查 ESP32 是否连接
ls -la /dev/ttyUSB* /dev/ttyACM*

# 查看 dmesg 日志
dmesg | grep -i usb

# 安装 CH340 驱动 (如果使用廉价 ESP32 模块)
# 对于 Linux 通常已内置支持
```

## 📦 文件备份

修改前的版本会保存为 `.bak` 文件:

```bash
esp32_waste_sorter.ino.before-default-other.bak
esp32_waste_sorter.ino.before-1600-calibration.bak
esp32_dual_camera_capture.py.bak
mysql_recorder.py.bak
```

恢复备份:
```bash
cp esp32_waste_sorter.ino.before-default-other.bak esp32_waste_sorter.ino
```

## 🎯 下一步

1. **标定垃圾桶容量** - 在仪表板管理后台编辑 `bin_calibration` 表
2. **配置 ESP32 固件** - 上传 `esp32_waste_sorter/esp32_waste_sorter.ino`
3. **连接物理设备** - 连接摄像头、IR 传感器、超声波传感器、电机
4. **生产部署** - 参考下面的部署指南

## 🚢 生产部署

使用 systemd service 或 supervisor 管理进程:

### 使用 systemd (推荐)

创建 `/etc/systemd/system/waste-sorter.service`:

```ini
[Unit]
Description=Waste Sorter Recognition System
After=network.target mysql.service

[Service]
Type=simple
User=ubuntu
WorkingDirectory=/var/python_project/yolo_test/ubuntu_esp32_camera
ExecStart=/var/python_project/yolo_test/ubuntu_esp32_camera/start.sh start
Restart=on-failure
RestartSec=10

[Install]
WantedBy=multi-user.target
```

启用服务:
```bash
sudo systemctl daemon-reload
sudo systemctl enable waste-sorter
sudo systemctl start waste-sorter
sudo systemctl status waste-sorter
```

### 使用 Docker (待实现)

## 📚 相关文档

- [ESP32 固件说明](esp32_waste_sorter/README.md)
- [仪表板详细说明](dashboard/README.md)
- [识别算法说明](README.md)

## 📞 常见问题

**Q: 为什么识别这么慢?**
A: CPU 模式每次约 3-4 秒。改用 GPU 可加快 10 倍。编辑 `config.py` 将 `DEVICE="cpu"` 改为 `DEVICE="0"` 或其他 GPU 编号。

**Q: 可以同时使用多个摄像头吗?**
A: 可以。改 `MAX_CAMERAS=4` 即可，系统会自动发现并使用。

**Q: 如何修改垃圾分类标准?**
A: 编辑 YOLO 模型的标签或在仪表板后台修改类别名称。

**Q: 数据会一直保存吗?**
A: 是的，所有识别记录都存在 MySQL。可在管理后台导出或编写脚本定期清理。

---

**最后更新:** 2026-11-08  
**系统状态:** ✅ 准备就绪
