#!/bin/bash
#
# 快速测试启动脚本
# 用来测试仪表板和摄像头采集脚本是否可以独立启动
#

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

echo "========== 环境检查 =========="
echo ""

# 检查Python
echo "Python 版本:"
python3 --version

# 检查依赖
echo ""
echo "检查依赖:"
python3 << 'PYEOF'
try:
    import django; print(f"  ✓ Django {django.__version__}")
except: print("  ✗ Django 未安装")
try:
    import cv2; print(f"  ✓ OpenCV")
except: print("  ✗ OpenCV 未安装")
try:
    import ultralytics; print(f"  ✓ Ultralytics")
except: print("  ✗ Ultralytics 未安装")
try:
    import mysql.connector; print(f"  ✓ MySQL Connector")
except: print("  ✗ MySQL Connector 未安装")
try:
    import serial; print(f"  ✓ PySerial")
except: print("  ✗ PySerial 未安装")
PYEOF

# 检查数据库
echo ""
echo "检查数据库连接:"
python3 << 'PYEOF'
try:
    import mysql.connector as m
    from pathlib import Path
    import sys
    sys.path.insert(0, "/var/python_project/yolo_test/ubuntu_esp32_camera")
    import config
    conn = m.connect(
        host=config.DB_HOST,
        port=config.DB_PORT,
        user=config.DB_USER,
        password=config.DB_PASSWORD,
    )
    cursor = conn.cursor()
    cursor.execute("SELECT VERSION()")
    version = cursor.fetchone()[0]
    print(f"  ✓ MySQL {version}")
    
    cursor.execute(f"SELECT COUNT(*) FROM information_schema.TABLES WHERE TABLE_SCHEMA = '{config.DB_NAME}'")
    count = cursor.fetchone()[0]
    print(f"  ✓ 数据库 '{config.DB_NAME}' ({count} 张表)")
    conn.close()
except Exception as e:\n    print(f"  ✗ 数据库连接失败: {e}")
PYEOF

# 检查文件
echo ""
echo "检查关键文件:"
for file in "esp32_dual_camera_capture.py" "config.py" "mysql_recorder.py" "dashboard/manage.py" "start.sh"; do
    if [ -f "$SCRIPT_DIR/$file" ]; then
        echo "  ✓ $file"
    else
        echo "  ✗ $file (缺失)"
    fi
done

# 检查摄像头
echo ""
echo "检查摄像头:"
if ls /dev/video* 1> /dev/null 2>&1; then
    count=$(ls /dev/video* 2>/dev/null | wc -l)
    echo "  ✓ 发现 $count 个视频设备"
    ls -la /dev/video* 2>/dev/null | head -3
else
    echo "  ✗ 未检测到视频设备"
fi

# 检查串口
echo ""
echo "检查串口设备:"
if [ -e /dev/ttyUSB0 ] || [ -e /dev/ttyACM0 ]; then
    ls -la /dev/ttyUSB* /dev/ttyACM* 2>/dev/null | head -3
    echo "  ✓ 串口设备就绪"
else
    echo "  ✗ 未检测到串口设备 (ESP32 未连接或驱动未安装)"
fi

echo ""
echo "========== 快速启动 =========="
echo ""
echo "执行: cd $SCRIPT_DIR && ./start.sh start"
echo ""
