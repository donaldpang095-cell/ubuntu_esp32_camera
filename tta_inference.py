"""TTA inference used by the Jetson Ubuntu worker."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import cv2
import numpy as np
from ultralytics import YOLO


@dataclass
class Detection:
    class_id: int
    class_name: str
    confidence: float
    bbox: list[int]
    support: int = 1
    tested_variants: int = 1
    support_ratio: float = 1.0
    variants: list[str] | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "class_id": self.class_id,
            "class": self.class_name,
            "confidence": round(self.confidence, 4),
            "bbox": self.bbox,
            "support": self.support,
            "tested_variants": self.tested_variants,
            "support_ratio": round(self.support_ratio, 4),
            "variants": self.variants or ["original"],
        }


def _variants(source: np.ndarray, config) -> list[tuple[str, np.ndarray]]:
    result: list[tuple[str, np.ndarray]] = []
    for raw_name in config.TTA_VARIANTS[: config.MAX_TTA_VARIANTS]:
        name = raw_name.lower()
        image = source
        if name == "original":
            image = source
        elif name == "negative":
            image = cv2.bitwise_not(source)
        elif name == "grayscale":
            image = cv2.cvtColor(cv2.cvtColor(source, cv2.COLOR_BGR2GRAY), cv2.COLOR_GRAY2BGR)
        elif name in {"black_white", "binary"}:
            gray = cv2.cvtColor(source, cv2.COLOR_BGR2GRAY)
            _, binary = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
            image = cv2.cvtColor(binary, cv2.COLOR_GRAY2BGR)
        elif name == "clahe":
            lab = cv2.cvtColor(source, cv2.COLOR_BGR2LAB)
            l, a, b = cv2.split(lab)
            l = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8)).apply(l)
            image = cv2.cvtColor(cv2.merge((l, a, b)), cv2.COLOR_LAB2BGR)
        elif name in {"background_removed", "remove_background"}:
            mask = np.zeros(source.shape[:2], np.uint8)
            margin = max(1, min(source.shape[:2]) // 50)
            rect = (margin, margin, max(1, source.shape[1] - 2 * margin), max(1, source.shape[0] - 2 * margin))
            try:
                cv2.grabCut(source, mask, rect, None, None, 1, cv2.GC_INIT_WITH_RECT)
                foreground = np.where((mask == cv2.GC_FGD) | (mask == cv2.GC_PR_FGD), 255, 0).astype("uint8")
                image = cv2.bitwise_and(source, source, mask=foreground)
            except cv2.error:
                continue
            name = "background_removed"
        elif name in {"bright", "brightness_up"}:
            image = cv2.convertScaleAbs(source, alpha=1.0, beta=35)
            name = "bright"
        elif name in {"dark", "brightness_down"}:
            image = cv2.convertScaleAbs(source, alpha=1.0, beta=-35)
            name = "dark"
        elif name in {"gamma_light", "gamma_up"}:
            lookup = np.array([((x / 255.0) ** (1 / 1.35)) * 255 for x in range(256)], dtype=np.uint8)
            image = cv2.LUT(source, lookup)
            name = "gamma_light"
        elif name in {"gamma_dark", "gamma_down"}:
            lookup = np.array([((x / 255.0) ** 1.35) * 255 for x in range(256)], dtype=np.uint8)
            image = cv2.LUT(source, lookup)
            name = "gamma_dark"
        elif name in {"sharpen", "unsharp"}:
            blurred = cv2.GaussianBlur(source, (0, 0), 2.0)
            image = cv2.addWeighted(source, 1.6, blurred, -0.6, 0)
            name = "sharpen"
        elif name in {"denoise", "noise_reduction"}:
            image = cv2.fastNlMeansDenoisingColored(source, None, 5, 5, 7, 21)
            name = "denoise"
        elif name in {"edge_preserving", "edge"}:
            image = cv2.bilateralFilter(source, 7, 50, 50)
            name = "edge_preserving"
        elif name in {"no_red", "remove_red"}:
            image = source.copy(); image[:, :, 2] = 0; name = "no_red"
        elif name in {"no_green", "remove_green"}:
            image = source.copy(); image[:, :, 1] = 0; name = "no_green"
        elif name in {"no_blue", "remove_blue"}:
            image = source.copy(); image[:, :, 0] = 0; name = "no_blue"
        else:
            continue
        result.append((name, image))
    return result or [("original", source)]


def _iou(left: list[float], right: list[float]) -> float:
    x1, y1 = max(left[0], right[0]), max(left[1], right[1])
    x2, y2 = min(left[2], right[2]), min(left[3], right[3])
    inter = max(0.0, x2 - x1) * max(0.0, y2 - y1)
    la = max(0.0, left[2] - left[0]) * max(0.0, left[3] - left[1])
    ra = max(0.0, right[2] - right[0]) * max(0.0, right[3] - right[1])
    union = la + ra - inter
    return inter / union if union else 0.0


def predict_fused(model: YOLO, image: np.ndarray, config) -> list[Detection]:
    height, width = image.shape[:2]
    scale = min(1.0, config.FRAME_WIDTH / width)
    source = cv2.resize(image, (round(width * scale), round(height * scale))) if scale < 1 else image
    variants = _variants(source, config)
    raw: list[dict[str, Any]] = []
    results = model.predict(
        source=[item[1] for item in variants], conf=config.CONFIDENCE,
        imgsz=config.IMAGE_SIZE, device=config.DEVICE, verbose=False,
    )
    for (variant, _), result in zip(variants, results):
        names = result.names
        for box in result.boxes:
            coords = [max(0, min(round(float(v) / scale), limit)) for v, limit in zip(box.xyxy[0].tolist(), (width, height, width, height))]
            class_id = int(box.cls[0])
            name = names[class_id] if isinstance(names, (list, tuple)) else names.get(class_id, str(class_id))
            raw.append({"bbox": coords, "class_id": class_id, "class": str(name), "confidence": float(box.conf[0]), "variant": variant})

    clusters: list[list[dict[str, Any]]] = []
    for item in sorted(raw, key=lambda x: x["confidence"], reverse=True):
        for cluster in clusters:
            if cluster[0]["class_id"] == item["class_id"] and _iou(cluster[0]["bbox"], item["bbox"]) >= config.TTA_IOU_THRESHOLD:
                cluster.append(item); break
        else:
            clusters.append([item])

    fused: list[Detection] = []
    for cluster in clusters:
        evidence: dict[str, dict[str, Any]] = {}
        for item in cluster:
            if item["variant"] not in evidence or item["confidence"] > evidence[item["variant"]]["confidence"]:
                evidence[item["variant"]] = item
        if len(evidence) < config.TTA_MIN_SUPPORT:
            continue
        entries = list(evidence.values())
        weights = np.array([config.TTA_VARIANT_WEIGHTS.get(x["variant"], 0.75) for x in entries], dtype=float)
        confidence = float(np.average([x["confidence"] for x in entries], weights=weights))
        support = len(entries)
        ratio = support / max(1, len(variants))
        consensus = (1 - config.TTA_CONSENSUS_PENALTY) + config.TTA_CONSENSUS_PENALTY * min(1.0, support / config.TTA_CONSENSUS_TARGET)
        coverage = min(1.0, ratio / max(config.TTA_COVERAGE_TARGET_RATIO, 1e-9))
        confidence *= consensus * ((1 - config.TTA_COVERAGE_PENALTY) + config.TTA_COVERAGE_PENALTY * coverage)
        if confidence < config.TTA_FINAL_CONFIDENCE:
            continue
        boxes = np.array([x["bbox"] for x in entries], dtype=float)
        bbox = np.average(boxes, axis=0, weights=weights).round().astype(int).tolist()
        best = max(entries, key=lambda x: x["confidence"])
        fused.append(Detection(best["class_id"], best["class"], confidence, bbox, support, len(variants), ratio, sorted(evidence)))
    return sorted(fused, key=lambda x: x.confidence, reverse=True)
