#!/bin/bash
CONDA_ENV="$1"
SCRIPT_DIR="$2"
PORT="$3"
HOST="$4"

# 加载 conda
eval "$(conda shell.bash hook)"
conda activate "$CONDA_ENV"

echo "=== 垃圾分类识别系统 - 仪表板 ==="
echo "Conda 环境: $CONDA_ENV"
echo "启动地址: http://$HOST:$PORT"
echo "按 Ctrl+C 停止"
echo ""

cd "$SCRIPT_DIR/dashboard"
python manage.py runserver "$HOST:$PORT"
