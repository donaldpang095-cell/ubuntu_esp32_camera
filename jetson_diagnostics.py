#!/usr/bin/env python3
"""Jetson Nano diagnostics for the dual USB camera YOLO worker."""
from __future__ import annotations

import platform
import subprocess
import time
from pathlib import Path

import cv2
import numpy as np
from ultralytics import YOLO

import config


def command(args: list[str]) -> str:
    try:
        return subprocess.run(args, capture_output=True, text=True, check=False).stdout.strip()
    except OSError as exc:
        return f"unavailable: {exc}"


def main() -> int:
    print("system", platform.platform())
    print("python", platform.python_version())
    print("opencv", cv2.__version__)
    print("cuda_build", cv2.cuda.getCudaEnabledDeviceCount() if hasattr(cv2, "cuda") else 0)
    print("tegrastats", command(["which", "tegrastats"]))
    print("v4l2_devices", command(["v4l2-ctl", "--list-devices"]))
    devices = sorted(Path(config.VIDEO_DEVICE_GLOB).parent.glob(Path(config.VIDEO_DEVICE_GLOB).name))
    cameras = []
    for device in devices:
        cap = cv2.VideoCapture(str(device), cv2.CAP_V4L2)
        if not cap.isOpened():
            continue
        cap.set(cv2.CAP_PROP_FRAME_WIDTH, config.CAMERA_WIDTH)
        cap.set(cv2.CAP_PROP_FRAME_HEIGHT, config.CAMERA_HEIGHT)
        ok, frame = cap.read()
        cameras.append((device, ok, None if frame is None else frame.shape))
        cap.release()
    print("camera_probe", cameras)
    if not config.WEIGHTS_PATH.is_file():
        print("weights_missing", config.WEIGHTS_PATH)
        return 2
    model = YOLO(str(config.WEIGHTS_PATH))
    probe = np.zeros((config.CAMERA_HEIGHT, config.CAMERA_WIDTH, 3), dtype=np.uint8)
    started = time.perf_counter()
    result = model.predict(probe, imgsz=config.IMAGE_SIZE, device=config.DEVICE, verbose=False)
    elapsed = (time.perf_counter() - started) * 1000
    print("inference_ms", round(elapsed, 1))
    print("inference_device", config.DEVICE or "auto")
    print("detections", len(result[0].boxes) if result and result[0].boxes is not None else 0)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
