"""Configuration for the Ubuntu ESP32 dual Logitech camera worker."""

from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent

# Runtime and system paths.
LOG_LEVEL = "INFO"
VIDEO_DEVICE_GLOB = "/dev/video*"
VIDEO_CAPTURE_BACKEND = "v4l2"
UDEV_VIDEO_ROOT = "/sys/class/video4linux"
SERIAL_TIMEOUT_SECONDS = 1
TRIGGER_ID_FORMAT = "%Y%m%d_%H%M%S_%f"

# Persistence controls.
SAVE_FILES = True
SAVE_DATABASE = True
MACHINE_ID = 1
DB_HOST = "localhost"
DB_PORT = 3306
DB_USER = "root"
DB_PASSWORD = "password"
DB_NAME = "yolo_recognition"


# ESP32 USB serial device on Jetson.
SERIAL_PORT = "/dev/ttyUSB0"
SERIAL_BAUDRATE = 115200
SERIAL_READY_INTERVAL_SECONDS = 0.5
SERIAL_DISABLED = False
LOCAL_LOOP_MODE = False
LOCAL_LOOP_INTERVAL_SECONDS = 1.0
TRIGGER_TOKENS = {"TRIGGER", "CAPTURE", "START", "1"}

# Camera discovery. Logitech USB vendor ID is 046d.
LOGITECH_VENDOR_ID = "046d"
MAX_CAMERAS = 2
CAMERA_WIDTH = 1280
CAMERA_HEIGHT = 720
CAMERA_WARMUP_FRAMES = 3
CAMERA_BUFFER_SIZE = 1
NO_DETECTION_RETRY_BASE_SECONDS = 1.0
NO_DETECTION_MAX_RETRIES = 3
MAX_ZOOM_ROUNDS = 8
CAMERA_REOPEN_DELAY_SECONDS = 0.5

# YOLO inference.
WEIGHTS_PATH = BASE_DIR / "weights" / "yolo26s_1024_v1" / "weights" / "best.pt"
OUTPUT_DIR = BASE_DIR / "output"
CONFIDENCE = 0.25
FRAME_WIDTH = 640
IMAGE_SIZE = 640
DEVICE = "cpu"  # Force CPU inference on Jetson/local test box.

# TTA inference, aligned with app.py defaults.
TTA_VARIANTS = ["original", "grayscale", "clahe", "bright"]
MAX_TTA_VARIANTS = 4
TTA_IOU_THRESHOLD = 0.55
TTA_MIN_SUPPORT = 2
TTA_CONSENSUS_TARGET = 3
TTA_CONSENSUS_PENALTY = 0.30
TTA_COVERAGE_TARGET_RATIO = 0.20
TTA_COVERAGE_PENALTY = 0.15
TTA_FINAL_CONFIDENCE = 0.45
TTA_VARIANT_WEIGHTS = {
    "original": 1.00, "grayscale": 0.95, "clahe": 0.95,
    "bright": 0.90, "dark": 0.90, "gamma_light": 0.90,
    "gamma_dark": 0.90, "sharpen": 0.85, "denoise": 0.85,
    "edge_preserving": 0.85, "background_removed": 0.80, "no_red": 0.75, "no_green": 0.75,
    "no_blue": 0.75, "black_white": 0.70, "negative": 0.65,
}

# Iterative crop and zoom inspection.
MAX_ITERATIONS = 12  # safety bound; no-object and zoom counters are separate
ZOOM_START = 100
ZOOM_STEP = 100
ZOOM_MAX = 400
CROP_PADDING = 0.20
POSITION_IOU_THRESHOLD = 0.35
CENTER_DISTANCE_THRESHOLD = 0.12
ZOOM_SETTLE_SECONDS = 0.25

# OpenCV/UVC zoom is camera-specific. v4l2-ctl is used when available.
V4L2_ZOOM_CONTROL = "zoom_absolute"

# Set True to save every full/crop intermediate image. Final images are always saved.
SAVE_INTERMEDIATE_IMAGES = False
JPEG_QUALITY = 95
ANNOTATION_COLOR = (32, 211, 145)
ANNOTATION_THICKNESS = 3
ANNOTATION_FONT_SCALE = 0.75
ANNOTATION_TEXT_THICKNESS = 2

# Bin capacity (four HC-SR04 sensors -> four bins). Values seed the bin_calibration
# table on first run; afterwards edit them in the dashboard admin. CALIBRATE THESE:
# empty = sensor-to-contents distance with an empty bin, full = distance when full.
BIN_CLASS_NAMES = ("Metal", "Other", "Paper", "Plastic")
BIN_EMPTY_DISTANCE_CM = (30.1, 31.1, 29.7, 30.6)  # calibrated 2026-12-21 with empty bins
BIN_FULL_DISTANCE_CM = (4.0, 4.0, 4.0, 4.0)  # 4.0 cm = 100% full (confirmed 2026-12-21)
BIN_EMPTY_PERCENT = 5.0        # fill <= this  -> bin counted as empty
BIN_EMPTY_EXIT_PERCENT = 10.0  # fill >  this  -> no longer empty (hysteresis)
BIN_FULL_PERCENT = 90.0        # fill >= this  -> bin counted as full
BIN_FULL_EXIT_PERCENT = 85.0   # fill <  this  -> no longer full (hysteresis)
BIN_STATE_CONFIRM_COUNT = 3    # consecutive readings required to change state
BIN_RECORD_INTERVAL_SECONDS = 30  # history sampling period (state events are always exact)

# Camera-1 预裁剪配置：先识别中间黑色区域，避免四周泡沫/灰色边框干扰
CAMERA1_PRECROP_ENABLED = True
CAMERA1_INITIAL_CROP_RATIO = 0.50  # 起始：中间50%的图片
CAMERA1_CROP_EXPAND_RATIO = 0.25   # 每次失败时扩展25%：0.50 → 0.75 → 1.00，共3次
CAMERA1_CROP_MAX_RATIO = 1.0       # 最大裁剪范围：整个图片

# Camera-2 预裁剪配置：先贴近中间黑色工作区，再逐步扩大
CAMERA2_PRECROP_ENABLED = True
CAMERA2_CROP_LEFT_RATIO = 0.30     # 初始从宽度30%开始
CAMERA2_CROP_TOP_RATIO = 0.12      # 初始从高度12%开始，略避开上边泡沫反光
CAMERA2_CROP_WIDTH_RATIO = 0.46    # 初始覆盖中间黑区主体
CAMERA2_CROP_HEIGHT_RATIO = 0.76   # 初始保留主要工作区高度
CAMERA2_CROP_EXPAND_RATIO = 0.18   # 每轮向四周扩18%，约3轮到全图
CAMERA2_CROP_MAX_RATIO = 1.0       # 最大裁剪范围：整个图片

# ESP32 固件配置 (必须与固件中的值一致)
RECOGNITION_TIMEOUT_MS = 300000  # 300 秒超时后默认投入 Other

# 二次定向增强（在原有 TTA 之后）：对裁剪后的单个非 Other 目标，用旋转/压暗等变体再测一次。
# 只有至少 MIN_SUPPORT 个变体在同一物体位置给出 Other 才改判为 Other；否则保留原结果。
DIRECTIONAL_OTHER_ENABLED = True
DIRECTIONAL_OTHER_VARIANTS = ("rotate90", "rotate180", "rotate270", "gamma_dark", "highlight_compress")
DIRECTIONAL_OTHER_PREDICT_CONFIDENCE = 0.10  # 预测候选下限
DIRECTIONAL_OTHER_MIN_CONFIDENCE = 0.30      # 单个变体判 Other 的最低分
DIRECTIONAL_OTHER_MIN_SUPPORT = 2            # 至少几个变体支持
DIRECTIONAL_OTHER_MIN_IOU = 0.50             # 与原检测框的位置重合度

# 双摄像头投票时 Other 的权重倍数（>1 表示分数接近时倾向 Other；1.0 为不偏向）。
OTHER_VOTE_BONUS = 1.25

# 对焦：型号包含下列名称的摄像头使用固定手动对焦（关闭自动对焦）；未列出的保持自动对焦。
# 取值 0-255，实测 C930e 在约 30 附近最清晰；请在真实投料位置微调（建议 ±5）。
CAMERA_FIXED_FOCUS = {"C930e": 30}
FOCUS_SETTLE_FIXED_SECONDS = 0.8   # 固定对焦：设置后等待镜头到位
FOCUS_SETTLE_AUTO_SECONDS = 3.0    # 自动对焦：等待对焦锁定（原为 1.5 秒）
FOCUS_FLUSH_FRAMES = 3             # 丢弃的旧缓冲帧
FOCUS_BURST_FRAMES = 5             # 连拍帧数，取最清晰的一帧
FOCUS_MAX_ATTEMPTS = 3             # 清晰度不足时最多重拍轮数
FOCUS_MIN_SHARPNESS = 25.0         # 拉普拉斯方差下限（C930e 失焦约 5，对焦后约 40-80）
FOCUS_RETRY_WAIT_SECONDS = 1.5
