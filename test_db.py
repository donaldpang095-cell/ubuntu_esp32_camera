import mysql.connector as m
import sys
sys.path.insert(0, '/var/python_project/yolo_test/ubuntu_esp32_camera')
import config

try:
    conn = m.connect(
        host=config.DB_HOST,
        port=config.DB_PORT,
        user=config.DB_USER,
        password=config.DB_PASSWORD,
    )\n    cursor = conn.cursor()
    cursor.execute("SELECT VERSION()")
    version = cursor.fetchone()[0]
    print(f"  ✓ MySQL {version}")
    
    cursor.execute(f"SELECT COUNT(*) FROM information_schema.TABLES WHERE TABLE_SCHEMA = '{config.DB_NAME}'")
    count = cursor.fetchone()[0]
    print(f"  ✓ 数据库 '{config.DB_NAME}' ({count} 张表)")
    conn.close()
except Exception as e:\n    print(f"  ✗ 数据库连接失败: {e}")
