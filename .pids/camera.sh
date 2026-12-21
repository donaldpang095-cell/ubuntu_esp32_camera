#!/bin/bash
CONDA_ENV="$1"
SCRIPT_DIR="$2"

# 加载 conda
eval "$(conda shell.bash hook)"
conda activate "$CONDA_ENV"

echo "=== 垃圾分类识别系统 - 摄像头采集 ==="
echo "Conda 环境: $CONDA_ENV"
echo "按 Ctrl+C 停止"
echo ""

cd "$SCRIPT_DIR"
python esp32_dual_camera_capture.py
