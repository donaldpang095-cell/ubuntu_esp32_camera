# 安装指南

## 系统要求

- Ubuntu 20.04+ 或其他 Linux 发行版
- Python 3.9+
- MySQL 8.0+
- Jetson Nano/Xavier (可选，用于加速)

## 依赖安装

### 1. 系统包

```bash
sudo apt-get update
sudo apt-get install -y python3-pip python3-dev libopencv-dev python3-opencv mysql-server libmysqlclient-dev
```

### 2. Python 包

```bash
cd /var/python_project/yolo_test/ubuntu_esp32_camera
pip install --user -r requirements.txt
pip install --user --break-system-packages django==5.2.* pymysql
```

### 3. 数据库设置

```bash
sudo systemctl start mysql
sudo systemctl enable mysql
```

在 `config.py` 中配置:
```python
DB_HOST = "localhost"
DB_USER = "root"
DB_PASSWORD = "password"  # 改为你的密码
DB_NAME = "yolo_recognition"
SAVE_DATABASE = True
```

### 4. ESP32 驱动

Linux 通常已内置 USB 串口驱动。检查:
```bash
ls -la /dev/ttyUSB* /dev/ttyACM*
```

### 5. 权限设置

```bash
sudo usermod -aG video $USER      # 摄像头权限
sudo usermod -aG dialout $USER    # 串口权限
newgrp video
```

## 验证安装

```bash
./check.sh
```

## 首次运行

```bash
./start.sh start
```

访问: http://localhost:8000

## GPU 加速 (可选)

编辑 `config.py`:
```python
DEVICE = "0"  # 或 "cuda" (Jetson)
```

更多信息参考 [QUICKSTART.md](QUICKSTART.md)
