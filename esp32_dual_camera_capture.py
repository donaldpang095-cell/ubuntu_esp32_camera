#!/usr/bin/env python3
"""Ubuntu worker triggered by an ESP32 over USB serial.

The worker automatically discovers one or two Logitech USB cameras, captures
both independently, checks a detection crop, and repeats with more zoom until
the detection position is stable or the configured iteration limit is reached.
All operator settings live in config.py; this file intentionally has no CLI.
"""

from __future__ import annotations

import json
import logging
import re
import shutil
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import cv2
import numpy as np
import serial
from serial.tools import list_ports
from ultralytics import YOLO

import config
from bin_capacity import BinCapacityMonitor
from mysql_recorder import MySQLRecorder
from tta_inference import Detection, predict_fused


LOGGER = logging.getLogger("ubuntu-esp32-camera")



@dataclass
class CameraResult:
    camera: str
    device: str
    status: str
    stable: bool
    iterations: int
    zoom_mode: str
    final_detection: dict[str, Any] | None
    files: list[str]
    error: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def run_command(command: list[str]) -> str:
    try:
        completed = subprocess.run(command, capture_output=True, text=True, check=False)
    except (FileNotFoundError, OSError):
        return ""
    return completed.stdout + completed.stderr


def udev_properties(device: Path) -> dict[str, str]:
    output = run_command(["udevadm", "info", "--query=property", "--name", str(device)])
    properties: dict[str, str] = {}
    for line in output.splitlines():
        if "=" in line:
            key, value = line.split("=", 1)
            properties[key] = value
    return properties


def camera_identity(device: Path, properties: dict[str, str]) -> str:
    serial_number = properties.get("ID_SERIAL") or properties.get("ID_SERIAL_SHORT")
    if serial_number:
        return serial_number
    path = properties.get("ID_PATH", str(device))
    return re.sub(r"-video-index\d+$", "", path)


def is_logitech(properties: dict[str, str], device: Path) -> bool:
    vendor_id = properties.get("ID_VENDOR_ID", "").lower()
    text = " ".join(
        properties.get(key, "")
        for key in ("ID_VENDOR", "ID_VENDOR_FROM_DATABASE", "ID_MODEL", "ID_MODEL_FROM_DATABASE")
    ).lower()
    if vendor_id == config.LOGITECH_VENDOR_ID.lower() or "logitech" in text:
        return True
    device_name = Path(config.UDEV_VIDEO_ROOT) / device.name / "name"
    try:
        return "logitech" in device_name.read_text(errors="ignore").lower()
    except OSError:
        return False


def can_read_video(device: Path) -> bool:
    camera = cv2.VideoCapture(str(device), cv2.CAP_V4L2)
    if not camera.isOpened():
        camera.release()
        return False
    camera.set(cv2.CAP_PROP_FRAME_WIDTH, config.CAMERA_WIDTH)
    camera.set(cv2.CAP_PROP_FRAME_HEIGHT, config.CAMERA_HEIGHT)
    ok = False
    for _ in range(config.CAMERA_WARMUP_FRAMES):
        ok, frame = camera.read()
    camera.release()
    return bool(ok and frame is not None and frame.size > 0)


def discover_logitech_cameras() -> list[Path]:
    candidates: list[tuple[str, Path]] = []
    for device in sorted(Path(config.VIDEO_DEVICE_GLOB).parent.glob(Path(config.VIDEO_DEVICE_GLOB).name)):
        properties = udev_properties(device)
        capabilities = properties.get("ID_V4L_CAPABILITIES", "").lower()
        if capabilities and "capture" not in capabilities:
            LOGGER.info("Skipping non-capture node %s (capabilities=%s)", device, capabilities)
            continue
        if not is_logitech(properties, device):
            continue
        if not can_read_video(device):
            LOGGER.info("Ignoring Logitech node that cannot capture: %s", device)
            continue
        identity = camera_identity(device, properties)
        candidates.append((identity, device))

    unique: dict[str, Path] = {}
    for identity, device in candidates:
        unique.setdefault(identity, device)
    selected = list(unique.values())[: config.MAX_CAMERAS]
    if len(selected) > 0:
        LOGGER.info("Detected Logitech cameras: %s", ", ".join(map(str, selected)))
    else:
        LOGGER.warning("No usable Logitech capture device detected after filtering")
    return selected


def discover_serial_port() -> str:
    if config.SERIAL_PORT:
        return config.SERIAL_PORT
    ports = list(list_ports.comports())
    candidates = [
        port.device
        for port in ports
        if any(token in port.device.lower() for token in ("ttyusb", "ttyacm"))
    ]
    if len(candidates) == 1:
        return candidates[0]
    if not candidates:
        raise RuntimeError("No ESP32 serial port found")
    raise RuntimeError(f"Multiple serial ports found: {candidates}; set SERIAL_PORT in config.py")


_MODEL_CACHE: dict[str, str] = {}


def camera_model(device: Path) -> str:
    key = str(device)
    if key not in _MODEL_CACHE:
        _MODEL_CACHE[key] = udev_properties(device).get("ID_MODEL", "")
    return _MODEL_CACHE[key]


def fixed_focus_for(device: Path) -> int | None:
    """Manual focus value for this camera model, or None to keep autofocus."""
    table = getattr(config, "CAMERA_FIXED_FOCUS", {}) or {}
    model = camera_model(device)
    for name, value in table.items():
        if name.lower() in model.lower():
            return int(value)
    return None


def enable_camera_autofocus(device: Path) -> None:
    """Best-effort autofocus enable through v4l2-ctl (optional tool)."""
    if not shutil.which("v4l2-ctl"):
        return
    subprocess.run(["v4l2-ctl", "--device", str(device), "--set-ctrl", "focus_automatic_continuous=1"], capture_output=True, check=False)
    subprocess.run(["v4l2-ctl", "--device", str(device), "--set-ctrl", "focus_auto=1"], capture_output=True, check=False)


def apply_focus(camera: cv2.VideoCapture, device: Path) -> int | None:
    """Apply fixed focus (autofocus off) or autofocus; returns the fixed value if used."""
    fixed = fixed_focus_for(device)
    if fixed is None:
        camera.set(cv2.CAP_PROP_AUTOFOCUS, 1)
        enable_camera_autofocus(device)
        return None
    camera.set(cv2.CAP_PROP_AUTOFOCUS, 0)
    camera.set(cv2.CAP_PROP_FOCUS, fixed)
    actual = camera.get(cv2.CAP_PROP_FOCUS)
    if abs(actual - fixed) > 1:
        # some drivers need the value set again after autofocus is released
        time.sleep(0.2)
        camera.set(cv2.CAP_PROP_FOCUS, fixed)
        actual = camera.get(cv2.CAP_PROP_FOCUS)
    LOGGER.info("%s (%s): fixed focus=%s (readback %.0f)", device, camera_model(device), fixed, actual)
    return fixed


def sharpness(frame: np.ndarray) -> float:
    """Variance of the Laplacian: higher means sharper."""
    return float(cv2.Laplacian(cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY), cv2.CV_64F).var())


def open_camera(device: Path) -> cv2.VideoCapture:
    camera = cv2.VideoCapture(str(device), cv2.CAP_V4L2)
    if not camera.isOpened():
        camera.release()
        raise RuntimeError(f"Cannot open camera {device}")
    camera.set(cv2.CAP_PROP_FRAME_WIDTH, config.CAMERA_WIDTH)
    camera.set(cv2.CAP_PROP_FRAME_HEIGHT, config.CAMERA_HEIGHT)
    camera.set(cv2.CAP_PROP_BUFFERSIZE, config.CAMERA_BUFFER_SIZE)
    apply_focus(camera, device)
    for _ in range(config.CAMERA_WARMUP_FRAMES):
        camera.read()
    return camera


def read_frame(camera: cv2.VideoCapture, device: Path) -> np.ndarray:
    """Capture the sharpest of several frames, retrying while the image is blurry."""
    fixed = apply_focus(camera, device)
    settle = float(getattr(config, "FOCUS_SETTLE_FIXED_SECONDS", 0.8) if fixed is not None else getattr(config, "FOCUS_SETTLE_AUTO_SECONDS", 3.0))
    time.sleep(settle)
    for _ in range(int(getattr(config, "FOCUS_FLUSH_FRAMES", 3))):  # drop stale buffered frames
        camera.read()

    burst = max(1, int(getattr(config, "FOCUS_BURST_FRAMES", 5)))
    attempts = max(1, int(getattr(config, "FOCUS_MAX_ATTEMPTS", 3)))
    min_sharp = float(getattr(config, "FOCUS_MIN_SHARPNESS", 25.0))
    best: np.ndarray | None = None
    best_score = -1.0
    for attempt in range(1, attempts + 1):
        for _ in range(burst):
            ok, frame = camera.read()
            if not ok or frame is None:
                continue
            score = sharpness(frame)
            if score > best_score:
                best, best_score = frame, score
        if best is not None and best_score >= min_sharp:
            break
        LOGGER.info("%s: sharpness %.1f < %.1f (attempt %d/%d), refocusing", device, best_score, min_sharp, attempt, attempts)
        if fixed is None:
            camera.set(cv2.CAP_PROP_AUTOFOCUS, 0)  # toggle to restart the autofocus search
            time.sleep(0.2)
            camera.set(cv2.CAP_PROP_AUTOFOCUS, 1)
        time.sleep(float(getattr(config, "FOCUS_RETRY_WAIT_SECONDS", 1.5)))
    if best is None:
        raise RuntimeError(f"Failed to read frame from {device}")
    LOGGER.info("%s: frame sharpness %.1f (%s)", device, best_score, f"fixed focus {fixed}" if fixed is not None else "autofocus")
    return best


def capture_initial_frames(cameras: list[Path]) -> dict[str, np.ndarray]:
    """Open all cameras and grab their first frames concurrently."""
    opened: list[tuple[Path, cv2.VideoCapture]] = []
    try:
        for device in cameras:
            opened.append((device, open_camera(device)))

        def capture(item: tuple[Path, cv2.VideoCapture]) -> tuple[str, np.ndarray]:
            device, camera = item
            return str(device), read_frame(camera, device)

        with ThreadPoolExecutor(max_workers=len(opened)) as executor:
            captured = list(executor.map(capture, opened))
        return {device: frame for device, frame in captured}
    finally:
        for _, camera in opened:
            camera.release()


def detect_all(model: YOLO, image: np.ndarray) -> list[Detection]:
    return predict_fused(model, image, config)


OTHER_CLASS_ID = 1


def _directional_variants(source: np.ndarray) -> list[tuple[str, np.ndarray]]:
    """Orientation/lighting variants used only by the second-pass Other check."""
    names = list(getattr(config, "DIRECTIONAL_OTHER_VARIANTS", ("rotate90", "rotate180", "rotate270", "gamma_dark", "highlight_compress")))
    variants: list[tuple[str, np.ndarray]] = []
    for name in names:
        if name == "rotate90":
            image = cv2.rotate(source, cv2.ROTATE_90_CLOCKWISE)
        elif name == "rotate180":
            image = cv2.rotate(source, cv2.ROTATE_180)
        elif name == "rotate270":
            image = cv2.rotate(source, cv2.ROTATE_90_COUNTERCLOCKWISE)
        elif name == "gamma_dark":
            lookup = np.clip(np.round((np.arange(256) / 255.0) ** 1.35 * 255), 0, 255).astype(np.uint8)
            image = cv2.LUT(source, lookup)
        elif name == "highlight_compress":
            image = np.clip(source.astype(np.float32) * 0.80, 0, 255).astype(np.uint8)
        elif name == "clahe_mild":
            lab = cv2.cvtColor(source, cv2.COLOR_BGR2LAB)
            l, a, b = cv2.split(lab)
            l = cv2.createCLAHE(clipLimit=1.3, tileGridSize=(8, 8)).apply(l)
            image = cv2.cvtColor(cv2.merge((l, a, b)), cv2.COLOR_LAB2BGR)
        else:
            continue
        variants.append((name, image))
    return variants


def _unrotate_box(name: str, box: list[float], width: int, height: int) -> list[float]:
    """Map a box predicted on a rotated variant back to the unrotated image."""
    x1, y1, x2, y2 = box
    if name == "rotate90":      # variant point (x', y') = (H - y, x)
        points = [(y1, height - x1), (y2, height - x2)]
    elif name == "rotate180":
        points = [(width - x1, height - y1), (width - x2, height - y2)]
    elif name == "rotate270":   # variant point (x', y') = (y, W - x)
        points = [(width - y1, x1), (width - y2, x2)]
    else:
        return [x1, y1, x2, y2]
    xs, ys = [p[0] for p in points], [p[1] for p in points]
    return [min(xs), min(ys), max(xs), max(ys)]


def directional_other_pass(model: YOLO, image: np.ndarray, detections: list[Detection]) -> list[Detection]:
    """Second, Other-oriented pass after the normal TTA detection.

    It never removes the normal result unless several independent directional
    variants agree on Other for the same object (same position as the normal box).
    The normal result is kept in the variants tag for traceability.
    """
    if not getattr(config, "DIRECTIONAL_OTHER_ENABLED", False) or len(detections) != 1:
        return detections
    primary = detections[0]
    if primary.class_id == OTHER_CLASS_ID:
        return detections

    height, width = image.shape[:2]
    scale = min(1.0, config.FRAME_WIDTH / width)
    source = cv2.resize(image, (round(width * scale), round(height * scale))) if scale < 1 else image
    variants = _directional_variants(source)
    if not variants:
        return detections
    min_conf = float(getattr(config, "DIRECTIONAL_OTHER_MIN_CONFIDENCE", 0.30))
    min_support = int(getattr(config, "DIRECTIONAL_OTHER_MIN_SUPPORT", 2))
    min_iou = float(getattr(config, "DIRECTIONAL_OTHER_MIN_IOU", 0.50))
    try:
        results = model.predict(
            source=[item[1] for item in variants],
            conf=float(getattr(config, "DIRECTIONAL_OTHER_PREDICT_CONFIDENCE", 0.10)),
            imgsz=config.IMAGE_SIZE, device=config.DEVICE, verbose=False,
        )
    except Exception:
        LOGGER.exception("Directional Other pass failed; keeping normal result")
        return detections

    source_height, source_width = source.shape[:2]
    supporters: list[tuple[str, float, list[int]]] = []
    for (name, _), result in zip(variants, results):
        best: tuple[float, list[int]] | None = None
        for box in result.boxes:
            if int(box.cls[0]) != OTHER_CLASS_ID or float(box.conf[0]) < min_conf:
                continue
            mapped = _unrotate_box(name, box.xyxy[0].tolist(), source_width, source_height)
            mapped = [max(0, min(round(v / scale), limit)) for v, limit in zip(mapped, (width, height, width, height))]
            if box_iou(mapped, primary.bbox) < min_iou:
                continue
            confidence = float(box.conf[0])
            if best is None or confidence > best[0]:
                best = (confidence, mapped)
        if best:
            supporters.append((name, best[0], best[1]))

    if len(supporters) < min_support:
        LOGGER.info("Directional Other pass: %d/%d variants support Other (need %d); keeping %s %.3f",
                    len(supporters), len(variants), min_support, primary.class_name, primary.confidence)
        return detections

    confidence = float(np.mean([item[1] for item in supporters]))
    boxes = np.array([item[2] for item in supporters], dtype=float)
    bbox = boxes.mean(axis=0).round().astype(int).tolist()
    LOGGER.warning("Directional Other pass overrides %s %.3f -> Other %.3f (%d/%d variants: %s)",
                   primary.class_name, primary.confidence, confidence, len(supporters), len(variants),
                   ",".join(item[0] for item in supporters))
    return [replace(
        primary, class_id=OTHER_CLASS_ID, class_name="Other", confidence=confidence, bbox=bbox,
        support=len(supporters), tested_variants=len(variants), support_ratio=len(supporters) / len(variants),
        variants=[f"directional_other:{item[0]}" for item in supporters] + [f"overrode:{primary.class_name}:{primary.confidence:.4f}"],
    )]


def detect_best(model: YOLO, image: np.ndarray) -> Detection | None:
    detections = detect_all(model, image)
    return max(detections, key=lambda item: item.confidence) if detections else None


def smallest_detection(detections: list[Detection]) -> Detection | None:
    if not detections:
        return None
    return min(
        detections,
        key=lambda item: max(1, item.bbox[2] - item.bbox[0]) * max(1, item.bbox[3] - item.bbox[1]),
    )


def crop_detection(image: np.ndarray, detection: Detection) -> tuple[np.ndarray, tuple[int, int, int, int]]:
    height, width = image.shape[:2]
    x1, y1, x2, y2 = detection.bbox
    box_width = max(1, x2 - x1)
    box_height = max(1, y2 - y1)
    pad_x = int(box_width * config.CROP_PADDING)
    pad_y = int(box_height * config.CROP_PADDING)
    left = max(0, x1 - pad_x)
    top = max(0, y1 - pad_y)
    right = min(width, x2 + pad_x)
    bottom = min(height, y2 + pad_y)
    if right <= left or bottom <= top:
        raise RuntimeError("Invalid detection crop")
    return image[top:bottom, left:right].copy(), (left, top, right, bottom)


def map_crop_detection(detection: Detection, origin: tuple[int, int, int, int]) -> Detection:
    left, top, _, _ = origin
    x1, y1, x2, y2 = detection.bbox
    return Detection(
        detection.class_id,
        detection.class_name,
        detection.confidence,
        [x1 + left, y1 + top, x2 + left, y2 + top],
    )


def box_iou(left: list[int], right: list[int]) -> float:
    x1, y1 = max(left[0], right[0]), max(left[1], right[1])
    x2, y2 = min(left[2], right[2]), min(left[3], right[3])
    intersection = max(0, x2 - x1) * max(0, y2 - y1)
    left_area = max(0, left[2] - left[0]) * max(0, left[3] - left[1])
    right_area = max(0, right[2] - right[0]) * max(0, right[3] - right[1])
    union = left_area + right_area - intersection
    return intersection / union if union else 0.0


def position_is_stable(previous: Detection, current: Detection, frame_shape: tuple[int, ...]) -> bool:
    if previous.class_id != current.class_id:
        return False
    height, width = frame_shape[:2]
    previous_center = ((previous.bbox[0] + previous.bbox[2]) / 2, (previous.bbox[1] + previous.bbox[3]) / 2)
    current_center = ((current.bbox[0] + current.bbox[2]) / 2, (current.bbox[1] + current.bbox[3]) / 2)
    distance = ((previous_center[0] - current_center[0]) ** 2 + (previous_center[1] - current_center[1]) ** 2) ** 0.5
    normalized_distance = distance / max((width**2 + height**2) ** 0.5, 1.0)
    return (
        box_iou(previous.bbox, current.bbox) >= config.POSITION_IOU_THRESHOLD
        and normalized_distance <= config.CENTER_DISTANCE_THRESHOLD
    )


def annotate(image: np.ndarray, detection: Detection | None, label: str) -> np.ndarray:
    output = image.copy()
    if detection:
        x1, y1, x2, y2 = detection.bbox
        cv2.rectangle(output, (x1, y1), (x2, y2), config.ANNOTATION_COLOR, config.ANNOTATION_THICKNESS)
        text = f"{detection.class_name} {detection.confidence:.2f} | {label}"
        cv2.putText(output, text, (x1, max(28, y1 - 10)), cv2.FONT_HERSHEY_SIMPLEX, config.ANNOTATION_FONT_SCALE, config.ANNOTATION_COLOR, config.ANNOTATION_TEXT_THICKNESS, cv2.LINE_AA)
    return output


def set_zoom(camera: cv2.VideoCapture, device: Path, value: int) -> bool:
    changed = bool(camera.set(cv2.CAP_PROP_ZOOM, value))
    if shutil.which("v4l2-ctl"):
        command = [
            "v4l2-ctl",
            "--device",
            str(device),
            "--set-ctrl",
            f"{config.V4L2_ZOOM_CONTROL}={value}",
        ]
        completed = subprocess.run(command, capture_output=True, text=True, check=False)
        changed = changed or completed.returncode == 0
    return changed


def digital_zoom(image: np.ndarray, detection: Detection) -> np.ndarray:
    crop, _ = crop_detection(image, detection)
    return cv2.resize(crop, (image.shape[1], image.shape[0]), interpolation=cv2.INTER_LINEAR)


def center_crop(image: np.ndarray, ratio: float) -> tuple[np.ndarray, tuple[int, int, int, int]]:
    """Crop the centred region covering `ratio` of width and height."""
    height, width = image.shape[:2]
    if ratio >= 1.0:
        return image, (0, 0, width, height)
    crop_w, crop_h = int(width * ratio), int(height * ratio)
    left, top = (width - crop_w) // 2, (height - crop_h) // 2
    return image[top:top + crop_h, left:left + crop_w].copy(), (left, top, left + crop_w, top + crop_h)


def rect_crop(image: np.ndarray, left_ratio: float, top_ratio: float, width_ratio: float, height_ratio: float) -> tuple[np.ndarray, tuple[int, int, int, int]]:
    """Crop a ratio-defined rectangle, clamped inside the frame."""
    height, width = image.shape[:2]
    left = max(0, min(width - 1, int(round(width * left_ratio))))
    top = max(0, min(height - 1, int(round(height * top_ratio))))
    crop_w = max(1, int(round(width * width_ratio)))
    crop_h = max(1, int(round(height * height_ratio)))
    right = min(width, left + crop_w)
    bottom = min(height, top + crop_h)
    return image[top:bottom, left:right].copy(), (left, top, right, bottom)


def expand_rect(origin: tuple[int, int, int, int], image_shape: tuple[int, int, int], expand_ratio: float) -> tuple[int, int, int, int]:
    """Expand a crop rectangle towards full frame by a percentage of frame size."""
    left, top, right, bottom = origin
    height, width = image_shape[:2]
    pad_x = int(round(width * expand_ratio))
    pad_y = int(round(height * expand_ratio))
    return (
        max(0, left - pad_x),
        max(0, top - pad_y),
        min(width, right + pad_x),
        min(height, bottom + pad_y),
    )


def detect_with_precrop(model: YOLO, image: np.ndarray, camera_name: str) -> list[Detection]:
    """Detect in the centre first; only widen the window when nothing is found.

    Removes grey side bands / the neighbouring lens from the first attempt.
    Detections are returned in full-frame coordinates.
    """
    is_camera1 = camera_name.endswith("_1") or camera_name == "camera_1"
    prefix = "CAMERA1" if is_camera1 else "CAMERA2"
    expand = float(getattr(config, f"{prefix}_CROP_EXPAND_RATIO", config.CAMERA2_CROP_EXPAND_RATIO))

    if not is_camera1 and hasattr(config, "CAMERA2_CROP_LEFT_RATIO"):
        origin = None
        crop, origin = rect_crop(
            image,
            float(getattr(config, "CAMERA2_CROP_LEFT_RATIO", 0.30)),
            float(getattr(config, "CAMERA2_CROP_TOP_RATIO", 0.12)),
            float(getattr(config, "CAMERA2_CROP_WIDTH_RATIO", 0.46)),
            float(getattr(config, "CAMERA2_CROP_HEIGHT_RATIO", 0.76)),
        )
        while True:
            detections = detect_all(model, crop)
            if detections:
                LOGGER.info("%s: precrop rect=%s found %d object(s)", camera_name, origin, len(detections))
                return [map_crop_detection(item, origin) for item in detections]
            if origin == (0, 0, image.shape[1], image.shape[0]):
                return []
            LOGGER.info("%s: precrop rect=%s found nothing, widening", camera_name, origin)
            origin = expand_rect(origin, image.shape, expand)
            left, top, right, bottom = origin
            crop = image[top:bottom, left:right].copy()
    else:
        default_initial = getattr(config, "CAMERA1_INITIAL_CROP_RATIO", 0.5)
        default_max = getattr(config, "CAMERA1_CROP_MAX_RATIO", 1.0)
        ratio = float(getattr(config, f"{prefix}_INITIAL_CROP_RATIO", default_initial))
        max_ratio = float(getattr(config, f"{prefix}_CROP_MAX_RATIO", default_max))
        while True:
            crop, origin = center_crop(image, ratio)
            detections = detect_all(model, crop)
            if detections:
                LOGGER.info("%s: precrop ratio=%.2f found %d object(s)", camera_name, ratio, len(detections))
                return [map_crop_detection(item, origin) for item in detections]
            if ratio >= max_ratio - 1e-6:  # tolerance: avoid float drift causing an extra pass
                return []
            LOGGER.info("%s: precrop ratio=%.2f found nothing, widening", camera_name, ratio)
            ratio = min(max_ratio, round(ratio + expand, 4))


def save_image(path: Path, image: np.ndarray) -> str:
    if not config.SAVE_FILES:
        return ""
    path.parent.mkdir(parents=True, exist_ok=True)
    ok = cv2.imwrite(str(path), image, [cv2.IMWRITE_JPEG_QUALITY, config.JPEG_QUALITY])
    if not ok:
        raise RuntimeError(f"Failed to save image {path}")
    return str(path)


def process_camera(
    model: YOLO,
    device: Path,
    camera_name: str,
    trigger_dir: Path,
    initial_frame: np.ndarray | None = None,
    recorder: MySQLRecorder | None = None,
    session_id: str | None = None,
    enable_precrop: bool = False,
) -> CameraResult:
    camera = None
    files: list[str] = []
    zoom_mode = "hardware"
    previous_detection: Detection | None = None
    no_detection_retries = 0
    zoom_rounds = 0
    try:
        camera = open_camera(device)
        zoom_value = config.ZOOM_START
        frame_for_iteration = initial_frame.copy() if initial_frame is not None else read_frame(camera, device)

        for iteration in range(1, config.MAX_ITERATIONS + 1):
            detections = (
                detect_with_precrop(model, frame_for_iteration, camera_name)
                if enable_precrop
                else detect_all(model, frame_for_iteration)
            )
            if recorder:
                ok, encoded = cv2.imencode(".jpg", frame_for_iteration, [cv2.IMWRITE_JPEG_QUALITY, config.JPEG_QUALITY])
                if ok:
                    session_id = recorder.record_async(session_id, int(camera_name[-1]) - 1, iteration, "full", encoded.tobytes(), detections)
            detection = max(detections, key=lambda item: item.confidence) if detections else None
            if detection is None:
                if no_detection_retries < config.NO_DETECTION_MAX_RETRIES:
                    no_detection_retries += 1
                    retry_wait = no_detection_retries * config.NO_DETECTION_RETRY_BASE_SECONDS
                    LOGGER.info("%s: no object, retry %d/%d after %.1fs", camera_name, no_detection_retries, config.NO_DETECTION_MAX_RETRIES, retry_wait)
                    camera.release()
                    time.sleep(retry_wait)
                    camera = open_camera(device)
                    frame_for_iteration = read_frame(camera, device)
                    continue
                return CameraResult(camera_name, str(device), "no_detection", False, iteration, zoom_mode, None, files)

            target_detection = smallest_detection(detections) if len(detections) >= 2 else detection

            full_path = trigger_dir / f"{camera_name}_iteration_{iteration}_full.jpg"
            if config.SAVE_INTERMEDIATE_IMAGES or iteration == config.MAX_ITERATIONS:
                files.append(save_image(full_path, annotate(frame_for_iteration, detection, "full")))

            crop, origin = crop_detection(frame_for_iteration, target_detection)
            crop_detections = directional_other_pass(model, crop, detect_all(model, crop))
            crop_result = max(crop_detections, key=lambda item: item.confidence) if crop_detections else None
            if recorder:
                ok, encoded = cv2.imencode(".jpg", crop, [cv2.IMWRITE_JPEG_QUALITY, config.JPEG_QUALITY])
                if ok:
                    session_id = recorder.record_async(session_id, int(camera_name[-1]) - 1, iteration, "crop", encoded.tobytes(), [item.as_dict() for item in crop_detections])
            crop_path = trigger_dir / f"{camera_name}_iteration_{iteration}_crop.jpg"
            if config.SAVE_INTERMEDIATE_IMAGES or iteration == config.MAX_ITERATIONS:
                files.append(save_image(crop_path, annotate(crop, crop_result, "crop")))

            if crop_result is not None and len(crop_detections) == 1:
                mapped = map_crop_detection(crop_result, origin)
                final_path = trigger_dir / f"{camera_name}_final.jpg"
                files.append(save_image(final_path, annotate(frame_for_iteration, mapped, "single_object")))
                return CameraResult(camera_name, str(device), "ok", True, iteration, zoom_mode, mapped.as_dict(), files)
            if not crop_detections:
                return CameraResult(camera_name, str(device), "zoom_no_detection", False, iteration, zoom_mode, None, files)
            smallest = smallest_detection(crop_detections)
            previous_detection = map_crop_detection(smallest, origin) if smallest else target_detection
            zoom_rounds += 1
            if zoom_rounds >= config.MAX_ZOOM_ROUNDS:
                return CameraResult(camera_name, str(device), "max_zoom_rounds", False, iteration, zoom_mode, previous_detection.as_dict(), files)
            zoom_value = min(config.ZOOM_MAX, zoom_value + config.ZOOM_STEP)
            if not set_zoom(camera, device, zoom_value):
                zoom_mode = "digital_fallback"
            time.sleep(config.ZOOM_SETTLE_SECONDS)
            next_frame = read_frame(camera, device)
            frame_for_iteration = digital_zoom(next_frame, previous_detection) if zoom_mode == "digital_fallback" and previous_detection else next_frame

        raise RuntimeError("Inspection loop ended unexpectedly")
    except Exception as exc:
        LOGGER.exception("Camera %s failed", camera_name)
        return CameraResult(camera_name, str(device), "error", False, len(files), zoom_mode, None, files, str(exc))
    finally:
        if camera is not None:
            camera.release()


def capture_trigger(model: YOLO, cameras: list[Path], trigger_id: str) -> dict[str, Any]:
    trigger_dir = config.OUTPUT_DIR / trigger_id
    if config.SAVE_FILES:
        trigger_dir.mkdir(parents=True, exist_ok=True)
    started = time.perf_counter()
    initial_frames = capture_initial_frames(cameras)
    recorder = MySQLRecorder(config)
    session_id: str | None = None
    try:
        recorder.initialize()
        session_id, _ = recorder.create_session()
    except Exception:
        # Database trouble must never stop the mechanical sorting cycle.
        LOGGER.exception("Database unavailable; continuing without database recording")
        recorder.enabled = False
        session_id = trigger_id
    results = [
        process_camera(
            model,
            device,
            f"camera_{index + 1}",
            trigger_dir,
            initial_frame=initial_frames[str(device)],
            recorder=recorder,
            session_id=session_id,
            enable_precrop=bool(
                getattr(config, f"CAMERA{index + 1}_PRECROP_ENABLED", False)
            ),
        )
        for index, device in enumerate(cameras)
    ]
    votes: dict[int, dict[str, Any]] = {}
    for item in results:
        detection = item.final_detection
        if not detection:
            continue
        class_id = int(detection["class_id"])
        support_ratio = float(detection.get("support_ratio", 1.0))
        weight = float(detection.get("confidence", 0.0)) * (0.5 + 0.5 * support_ratio)
        if class_id == OTHER_CLASS_ID:
            # Other is the safe fallback bin (glass, mixed waste): favour it in close votes.
            weight *= float(getattr(config, "OTHER_VOTE_BONUS", 1.0))
        bucket = votes.setdefault(class_id, {"class": detection["class"], "weight": 0.0, "confidences": []})
        bucket["weight"] += weight
        bucket["confidences"].append(float(detection.get("confidence", 0.0)))
    if votes:
        winner_id, winner = max(votes.items(), key=lambda item: item[1]["weight"])
        total_weight = sum(item["weight"] for item in votes.values())
        final_class = winner["class"]
        final_confidence = sum(winner["confidences"]) / len(winner["confidences"]) * winner["weight"] / total_weight
        vote_share = winner["weight"] / total_weight
        views_supporting = len(winner["confidences"])
    else:
        # A trigger with no usable detection is still routed to the generic
        # "Other" bin so the ESP32 can complete the mechanical cycle.
        winner_id, final_class, final_confidence, vote_share, views_supporting = 1, "Other", 0.0, 0.0, 0
        LOGGER.warning("No object detected by any camera; defaulting classification to Other (class_id=1)")
    summary = {
        "class": final_class,
        "class_id": winner_id,
        "confidence": round(final_confidence, 3),
        "vote_share": round(vote_share, 3),
        "views_tested": len(results),
        "views_supporting": views_supporting,
        "votes": [{"class": item["class"], "class_id": class_id, "weight": round(item["weight"], 3)} for class_id, item in votes.items()],
    }
    try:
        recorder.flush()
        if recorder.enabled and session_id:
            recorder.complete(session_id, summary, started)
    except Exception:
        LOGGER.exception("Failed to persist recognition result to database")
    finally:
        recorder.close()
    return {
        "trigger_id": trigger_id,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "camera_count": len(cameras),
        "final_class": summary["class"],
        "final_class_id": summary["class_id"],
        "final_confidence": summary["confidence"],
        "results": [result.as_dict() for result in results],
    }


def wait_for_trigger(port: serial.Serial, bins: BinCapacityMonitor | None = None) -> None:
    ready_interval = float(getattr(config, "SERIAL_READY_INTERVAL_SECONDS", 0.5))
    next_ready_at = 0.0
    pending = bytearray()
    trigger_tokens = {token.upper() for token in config.TRIGGER_TOKENS}
    while True:
        now = time.monotonic()
        if now >= next_ready_at:
            port.write(b"READY\n")
            port.flush()
            LOGGER.info("Sent READY to ESP32")
            next_ready_at = now + ready_interval

        chunk = port.read_until(b"\n")
        pending.extend(chunk)
        if len(pending) > 8192:
            LOGGER.warning("Discarding oversized serial input without a valid trigger")
            pending.clear()
        while b"\n" in pending:
            raw_line, _, remainder = pending.partition(b"\n")
            pending = bytearray(remainder)
            line = raw_line.decode("utf-8", errors="replace").strip()
            if bins is not None and bins.handle_line(line):
                continue  # BINS telemetry is persisted on a worker thread
            if line == "CYCLE_DONE" and bins is not None:
                bins.force_next()  # the scan after a drop is always stored
            if line:
                LOGGER.info("ESP32 -> %s", line)
            if line.upper() == "PING":
                port.write(b"PONG\nREADY\n")
                port.flush()
                LOGGER.info("Received UART PING; sent PONG/READY (ESP32 receipt not yet confirmed)")
            elif line.upper() in trigger_tokens:
                LOGGER.info("Received capture trigger: %s", line)
                return


def main() -> int:
    logging.basicConfig(level=getattr(logging, config.LOG_LEVEL.upper(), logging.INFO), format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    if not config.WEIGHTS_PATH.is_file():
        raise SystemExit(f"Weights file not found: {config.WEIGHTS_PATH}")
    if config.SAVE_FILES:
        config.OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

    cameras = discover_logitech_cameras()
    if not cameras:
        raise SystemExit("No usable Logitech camera found")
    if len(cameras) > config.MAX_CAMERAS:
        cameras = cameras[: config.MAX_CAMERAS]
    LOGGER.info("Using %d Logitech camera(s)", len(cameras))

    model = YOLO(str(config.WEIGHTS_PATH))

    if getattr(config, "SERIAL_DISABLED", False):
        if getattr(config, "LOCAL_LOOP_MODE", False):
            interval = float(getattr(config, "LOCAL_LOOP_INTERVAL_SECONDS", 1.0))
            LOGGER.warning("SERIAL_DISABLED=True, running continuous local recognition loop without ESP32 serial")
            while True:
                trigger_id = datetime.now().strftime(config.TRIGGER_ID_FORMAT)
                payload = capture_trigger(model, cameras, trigger_id)
                encoded = json.dumps(payload, ensure_ascii=True, separators=(",", ":"))
                print(encoded, flush=True)
                LOGGER.info("Local loop sleeping %.1fs before next recognition cycle", interval)
                time.sleep(interval)
        LOGGER.warning("SERIAL_DISABLED=True, running one local recognition cycle without ESP32 serial")
        trigger_id = datetime.now().strftime(config.TRIGGER_ID_FORMAT)
        payload = capture_trigger(model, cameras, trigger_id)
        encoded = json.dumps(payload, ensure_ascii=True, separators=(",", ":"))
        print(encoded, flush=True)
        return 0

    # Bin Capacity Monitor: persists the ESP32 "BINS {...}" telemetry. Database
    # trouble is logged by the worker and never blocks the serial/sorting loop.
    bins = BinCapacityMonitor(config, MySQLRecorder(config))

    # USB CDC can disappear briefly when the ESP32 resets or loses power.
    # Reopen the port instead of terminating the camera worker permanently.
    while True:
        try:
            serial_device = discover_serial_port()
            with serial.Serial(serial_device, config.SERIAL_BAUDRATE, timeout=config.SERIAL_TIMEOUT_SECONDS) as port:
                LOGGER.info("ESP32 serial ready: %s", serial_device)
                while True:
                    wait_for_trigger(port, bins)
                    port.write(b"BUSY\n")
                    port.flush()
                    trigger_id = datetime.now().strftime(config.TRIGGER_ID_FORMAT)
                    LOGGER.info("Starting camera recognition: trigger=%s cameras=%s", trigger_id, cameras)
                    payload = capture_trigger(model, cameras, trigger_id)
                    encoded = json.dumps(payload, ensure_ascii=True, separators=(",", ":"))
                    print(encoded, flush=True)
                    port.write(("DONE " + encoded + "\nREADY\n").encode("utf-8"))
                    port.flush()
                    LOGGER.info("Sent recognition result to ESP32: trigger=%s", trigger_id)
        except serial.SerialException as exc:
            LOGGER.error("ESP32 serial connection lost: %s; retrying in 2 seconds", exc)
            time.sleep(2.0)


if __name__ == "__main__":
    raise SystemExit(main())
