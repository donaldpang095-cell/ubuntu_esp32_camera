#!/bin/bash
#
# 垃圾分类识别系统启动脚本 (Conda 优化版)
# 支持分离终端运行
#
# 推荐用法:
#   ./start.sh terminal     # 在两个新终端启动 (仪表板 + 摄像头采集)
#   ./start.sh background   # 后台启动
#   ./start.sh status       # 查看状态
#   ./start.sh stop         # 停止
#

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
LOG_DIR="${SCRIPT_DIR}/logs"
PID_DIR="${SCRIPT_DIR}/.pids"
DASHBOARD_PORT="${DASHBOARD_PORT:-8000}"
DASHBOARD_HOST="${DASHBOARD_HOST:-0.0.0.0}"
CONDA_ENV="${CONDA_ENV:-yolo_cv}"

mkdir -p "$LOG_DIR" "$PID_DIR"

DASHBOARD_LOG="${LOG_DIR}/dashboard.log"
CAMERA_LOG="${LOG_DIR}/camera.log"
DASHBOARD_PID="${PID_DIR}/dashboard.pid"
CAMERA_PID="${PID_DIR}/camera.pid"

GREEN='\033[0;32m'
RED='\033[0;31m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
NC='\033[0m'

log_info() { echo -e "${BLUE}[INFO]${NC} $1"; }
log_ok() { echo -e "${GREEN}[OK]${NC} $1"; }
log_err() { echo -e "${RED}[ERROR]${NC} $1"; }
log_warn() { echo -e "${YELLOW}[WARN]${NC} $1"; }

is_running() { [ -f "$1" ] && kill -0 $(cat "$1") 2>/dev/null; }

# 在新终端启动仪表板
start_dashboard_terminal() {
    log_info "在新终端启动仪表板 (conda: $CONDA_ENV)..."
    
    cat > "${PID_DIR}/dashboard.sh" << 'TERM_EOF'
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
TERM_EOF
    
    chmod +x "${PID_DIR}/dashboard.sh"
    
    if command -v gnome-terminal &> /dev/null; then
        gnome-terminal --title="垃圾分类系统 - 仪表板" -- "${PID_DIR}/dashboard.sh" "$CONDA_ENV" "$SCRIPT_DIR" "$DASHBOARD_PORT" "$DASHBOARD_HOST" &
    elif command -v xterm &> /dev/null; then
        xterm -title "垃圾分类系统 - 仪表板" -hold -e "${PID_DIR}/dashboard.sh" "$CONDA_ENV" "$SCRIPT_DIR" "$DASHBOARD_PORT" "$DASHBOARD_HOST" &
    elif command -v konsole &> /dev/null; then
        konsole --title "垃圾分类系统 - 仪表板" --hold -e "${PID_DIR}/dashboard.sh" "$CONDA_ENV" "$SCRIPT_DIR" "$DASHBOARD_PORT" "$DASHBOARD_HOST" &
    elif [[ "$OSTYPE" == "darwin"* ]]; then
        open -a Terminal "${PID_DIR}/dashboard.sh"
    else
        log_err "找不到终端应用，请手动运行:"
        echo "  conda activate $CONDA_ENV"
        echo "  cd $SCRIPT_DIR/dashboard"
        echo "  python manage.py runserver $DASHBOARD_HOST:$DASHBOARD_PORT"
        return 1
    fi
    
    log_ok "仪表板已启动"
    log_info "访问地址: http://$DASHBOARD_HOST:$DASHBOARD_PORT"
}

# 在新终端启动摄像头采集
start_camera_terminal() {
    log_info "在新终端启动摄像头采集 (conda: $CONDA_ENV)..."
    
    cat > "${PID_DIR}/camera.sh" << 'TERM_EOF'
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
TERM_EOF
    
    chmod +x "${PID_DIR}/camera.sh"
    
    if command -v gnome-terminal &> /dev/null; then
        gnome-terminal --title="垃圾分类系统 - 摄像头采集" -- "${PID_DIR}/camera.sh" "$CONDA_ENV" "$SCRIPT_DIR" &
    elif command -v xterm &> /dev/null; then
        xterm -title "垃圾分类系统 - 摄像头采集" -hold -e "${PID_DIR}/camera.sh" "$CONDA_ENV" "$SCRIPT_DIR" &
    elif command -v konsole &> /dev/null; then
        konsole --title "垃圾分类系统 - 摄像头采集" --hold -e "${PID_DIR}/camera.sh" "$CONDA_ENV" "$SCRIPT_DIR" &
    elif [[ "$OSTYPE" == "darwin"* ]]; then
        open -a Terminal "${PID_DIR}/camera.sh"
    else
        log_err "找不到终端应用，请手动运行:"
        echo "  conda activate $CONDA_ENV"
        echo "  cd $SCRIPT_DIR"
        echo "  python esp32_dual_camera_capture.py"
        return 1
    fi
    
    log_ok "摄像头采集已启动"
}

# 后台启动仪表板
start_dashboard_background() {
    if is_running "$DASHBOARD_PID"; then
        log_warn "仪表板已在运行 (PID: $(cat $DASHBOARD_PID))"
        return 0
    fi
    
    log_info "后台启动仪表板..."
    
    cat > "${PID_DIR}/dashboard_bg.sh" << 'TERM_EOF'
#!/bin/bash
eval "$(conda shell.bash hook)"
conda activate "$1"
cd "$2/dashboard"
python manage.py runserver "$3:$4"
TERM_EOF
    chmod +x "${PID_DIR}/dashboard_bg.sh"
    
    nohup "${PID_DIR}/dashboard_bg.sh" "$CONDA_ENV" "$SCRIPT_DIR" "$DASHBOARD_HOST" "$DASHBOARD_PORT" > "$DASHBOARD_LOG" 2>&1 &
    echo $! > "$DASHBOARD_PID"
    
    sleep 2
    if is_running "$DASHBOARD_PID"; then
        log_ok "仪表板已启动 (PID: $(cat $DASHBOARD_PID))"
        log_info "访问地址: http://$DASHBOARD_HOST:$DASHBOARD_PORT"
    else
        log_err "仪表板启动失败，查看日志: $DASHBOARD_LOG"
        return 1
    fi
}

# 后台启动摄像头采集
start_camera_background() {
    if is_running "$CAMERA_PID"; then
        log_warn "摄像头采集已在运行 (PID: $(cat $CAMERA_PID))"
        return 0
    fi
    
    log_info "后台启动摄像头采集..."
    
    cat > "${PID_DIR}/camera_bg.sh" << 'TERM_EOF'
#!/bin/bash
eval "$(conda shell.bash hook)"
conda activate "$1"
cd "$2"
python esp32_dual_camera_capture.py
TERM_EOF
    chmod +x "${PID_DIR}/camera_bg.sh"
    
    nohup "${PID_DIR}/camera_bg.sh" "$CONDA_ENV" "$SCRIPT_DIR" > "$CAMERA_LOG" 2>&1 &
    echo $! > "$CAMERA_PID"
    
    sleep 2
    if is_running "$CAMERA_PID"; then
        log_ok "摄像头采集已启动 (PID: $(cat $CAMERA_PID))"
    else
        log_err "摄像头采集启动失败，查看日志: $CAMERA_LOG"
        return 1
    fi
}

# 停止服务
stop_all() {
    if is_running "$DASHBOARD_PID"; then
        log_info "停止仪表板..."
        kill $(cat "$DASHBOARD_PID") 2>/dev/null || true
        rm -f "$DASHBOARD_PID"
        log_ok "仪表板已停止"
    fi
    
    if is_running "$CAMERA_PID"; then
        log_info "停止摄像头采集..."
        kill $(cat "$CAMERA_PID") 2>/dev/null || true
        rm -f "$CAMERA_PID"
        log_ok "摄像头采集已停止"
    fi
}

# 显示状态
show_status() {
    echo ""
    echo "=========================================="
    echo "垃圾分类识别系统 - 状态"
    echo "=========================================="
    echo "Conda 环境: $CONDA_ENV"
    echo ""
    
    if is_running "$DASHBOARD_PID"; then
        echo -e "仪表板:      ${GREEN}✓ 运行中${NC} (PID: $(cat $DASHBOARD_PID))"
        echo "             http://$DASHBOARD_HOST:$DASHBOARD_PORT"
    else
        echo -e "仪表板:      ${RED}✗ 已停止${NC}"
    fi
    
    if is_running "$CAMERA_PID"; then
        echo -e "摄像头采集:  ${GREEN}✓ 运行中${NC} (PID: $(cat $CAMERA_PID))"
    else
        echo -e "摄像头采集:  ${RED}✗ 已停止${NC}"
    fi
    
    echo ""
    echo "日志位置: $LOG_DIR"
    echo "=========================================="
    echo ""
}

# 显示帮助
show_help() {
    cat << EOF
垃圾分类识别系统启动脚本

用法: $0 [命令] [选项]

命令:
    terminal        在两个新终端启动 (推荐) ⭐
    background      后台启动所有服务
    stop            停止所有服务
    status          显示服务状态
    clean           清理旧的 PID 文件
    help            显示此帮助

环境变量:
    CONDA_ENV           Conda 环境名称 (默认: yolo_cv)
    DASHBOARD_HOST      仪表板监听地址 (默认: 0.0.0.0)
    DASHBOARD_PORT      仪表板监听端口 (默认: 8000)

示例:
    # 推荐: 两个独立终端
    $0 terminal
    
    # 后台运行
    $0 background
    
    # 自定义端口
    DASHBOARD_PORT=8080 $0 terminal
    
    # 自定义 conda 环境
    CONDA_ENV=myenv $0 terminal
    
    # 查看状态
    $0 status
    
    # 停止
    $0 stop

说明:
    - terminal  模式: 会打开两个独立的终端窗口，分别运行仪表板和摄像头采集
    - background 模式: 后台运行，输出到日志文件
    - 在 terminal 模式下，按 Ctrl+C 可停止相应的进程
    - 日志文件位置: $LOG_DIR

EOF
}

# 主函数
main() {
    case "${1:-terminal}" in
        terminal)
            log_info "启动系统 (分离终端模式)"
            log_info "Conda 环境: $CONDA_ENV"
            start_dashboard_terminal
            sleep 1
            start_camera_terminal
            echo ""
            log_ok "所有服务已在新终端中启动"
            echo ""
            log_info "访问仪表板: http://$DASHBOARD_HOST:$DASHBOARD_PORT"
            log_info "查看状态: $0 status"
            log_info "停止服务: $0 stop"
            ;;
        
        background)
            log_info "启动系统 (后台模式)"
            log_info "Conda 环境: $CONDA_ENV"
            start_dashboard_background || true
            start_camera_background || true
            show_status
            ;;
        
        stop)
            log_info "停止系统..."
            stop_all
            log_ok "所有服务已停止"
            ;;
        
        status)
            show_status
            ;;
        
        clean)
            log_info "清理 PID 文件..."
            rm -f "$DASHBOARD_PID" "$CAMERA_PID"
            log_ok "清理完成"
            ;;
        
        help)
            show_help
            ;;
        
        *)
            log_err "未知命令: $1"
            echo ""
            show_help
            exit 1
            ;;
    esac
}

main "$@"
