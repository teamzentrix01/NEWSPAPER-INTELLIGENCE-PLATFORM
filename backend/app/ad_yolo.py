"""Two-stage YOLO advertisement detection (layout segment → crop classify).

Uses Institutional Newspapers model *weights* via Ultralytics when configured.
This module is original integration code for this project; it does not copy
the AGPL Institutional Newspapers pipeline source.

Stage A: institutional-newspapers-segmenter-yolo26x (layout segments)
Stage B: institutional-newspapers-crop-classifier-image-yolo26m-cls
         → keep only class "Advertisement" above confidence threshold.

Models are gated and carry non-commercial Terms of Use — see docs/AD_YOLO.md.
"""

from __future__ import annotations

import logging
import os
import threading
from functools import lru_cache
from pathlib import Path

from PIL import Image

log = logging.getLogger(__name__)

DEFAULT_SEGMENTER_REPO = "institutional/institutional-newspapers-segmenter-yolo26x"
DEFAULT_CLASSIFIER_REPO = "institutional/institutional-newspapers-crop-classifier-image-yolo26m-cls"
ADVERTISEMENT_CLASS_NAMES = {
    "advertisement",
    "ad",
    "ads",
}

_lock = threading.Lock()
_segmenter = None
_classifier = None
_load_error: str | None = None


class AdYoloError(RuntimeError):
    """Raised when YOLO ad detection cannot run (missing deps/models/inference)."""


def is_enabled() -> bool:
    """Feature flag. Default off so installs without weights keep working."""
    raw = (os.getenv("AD_YOLO_ENABLED") or "0").strip().lower()
    return raw in {"1", "true", "yes", "on"}


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, str(default)))
    except (TypeError, ValueError):
        return default


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, str(default)))
    except (TypeError, ValueError):
        return default


@lru_cache(maxsize=1)
def detect_device() -> str:
    """Prefer CUDA only when torch reports it available; otherwise CPU."""
    forced = (os.getenv("AD_YOLO_DEVICE") or "").strip().lower()
    if forced in {"cpu", "cuda", "0"} or forced.startswith("cuda:"):
        return "cpu" if forced == "cpu" else forced
    try:
        import torch

        if torch.cuda.is_available():
            return "0"
    except Exception:
        pass
    return "cpu"


def use_half_precision(device: str | None = None) -> bool:
    device = device or detect_device()
    if device == "cpu" or str(device).startswith("cpu"):
        return False
    return (os.getenv("AD_YOLO_HALF") or "0").strip().lower() in {"1", "true", "yes", "on"}


def _weights_filename(directory: Path) -> Path:
    preferred = directory / "best.pt"
    if preferred.is_file():
        return preferred
    pts = sorted(directory.glob("*.pt"))
    if not pts:
        raise AdYoloError(f"No .pt weights found under {directory}")
    return pts[0]


def _resolve_model_dir(env_path: str, env_repo: str, default_repo: str) -> Path:
    local = (os.getenv(env_path) or "").strip()
    if local:
        path = Path(local).expanduser()
        if path.is_file() and path.suffix == ".pt":
            return path.parent
        if path.is_dir():
            return path
        raise AdYoloError(f"{env_path} does not point to a model directory or .pt file: {local}")

    repo = (os.getenv(env_repo) or default_repo).strip()
    cache_root = Path(os.getenv("AD_YOLO_CACHE_DIR") or (Path.cwd() / "data" / "yolo_models"))
    cache_root.mkdir(parents=True, exist_ok=True)
    try:
        from huggingface_hub import snapshot_download
    except ImportError as exc:
        raise AdYoloError(
            "huggingface_hub is required to download YOLO weights. "
            "Install backend extras or set AD_YOLO_SEGMENTER_PATH / AD_YOLO_CLASSIFIER_PATH."
        ) from exc
    try:
        downloaded = snapshot_download(
            repo_id=repo,
            local_dir=str(cache_root / repo.replace("/", "__")),
            local_dir_use_symlinks=False,
        )
    except Exception as exc:
        raise AdYoloError(
            f"Unable to download gated model '{repo}'. "
            "Accept the model Terms of Use on Hugging Face, set HF_TOKEN if required, "
            f"or place best.pt under a local path. Original error: {exc}"
        ) from exc
    return Path(downloaded)


def _load_yolo(weights: Path):
    try:
        from ultralytics import YOLO
    except ImportError as exc:
        raise AdYoloError(
            "ultralytics is required for YOLO advertisement detection. "
            "Install with: pip install ultralytics huggingface_hub"
        ) from exc
    return YOLO(str(weights))


def ensure_models_loaded():
    """Lazy-load segmenter + classifier once. Thread-safe."""
    global _segmenter, _classifier, _load_error
    if _segmenter is not None and _classifier is not None:
        return _segmenter, _classifier
    with _lock:
        if _segmenter is not None and _classifier is not None:
            return _segmenter, _classifier
        try:
            seg_dir = _resolve_model_dir(
                "AD_YOLO_SEGMENTER_PATH",
                "AD_YOLO_SEGMENTER_REPO",
                DEFAULT_SEGMENTER_REPO,
            )
            cls_dir = _resolve_model_dir(
                "AD_YOLO_CLASSIFIER_PATH",
                "AD_YOLO_CLASSIFIER_REPO",
                DEFAULT_CLASSIFIER_REPO,
            )
            _segmenter = _load_yolo(_weights_filename(seg_dir))
            _classifier = _load_yolo(_weights_filename(cls_dir))
            _load_error = None
            log.info(
                "YOLO ad models loaded (device=%s half=%s)",
                detect_device(),
                use_half_precision(),
            )
        except Exception as exc:
            _segmenter = None
            _classifier = None
            _load_error = str(exc)
            raise
    return _segmenter, _classifier


def model_status() -> dict:
    """Introspection for API/diagnostics — never claims success if load failed."""
    enabled = is_enabled()
    status = {
        "enabled": enabled,
        "device": detect_device() if enabled else None,
        "half": use_half_precision() if enabled else False,
        "segmenter_repo": os.getenv("AD_YOLO_SEGMENTER_REPO") or DEFAULT_SEGMENTER_REPO,
        "classifier_repo": os.getenv("AD_YOLO_CLASSIFIER_REPO") or DEFAULT_CLASSIFIER_REPO,
        "loaded": False,
        "error": _load_error,
    }
    if not enabled:
        status["error"] = status["error"] or "AD_YOLO_ENABLED is off"
        return status
    try:
        ensure_models_loaded()
        status["loaded"] = True
        status["error"] = None
    except Exception as exc:
        status["loaded"] = False
        status["error"] = str(exc)
    return status


def _clip_box(x1, y1, x2, y2, width, height):
    x1 = max(0, min(int(x1), width - 1))
    y1 = max(0, min(int(y1), height - 1))
    x2 = max(x1 + 1, min(int(x2), width))
    y2 = max(y1 + 1, min(int(y2), height))
    return [x1, y1, x2, y2]


def _split_wide_segment(image: Image.Image, box: list[int]) -> list[list[int]]:
    """Split a YOLO segment at genuine white column gutters.

    The layout model can return one segment around an ad, a news column, and
    another ad. Classifying that union makes the entire union an ad. Only
    split unusually wide segments and only at sustained low-ink vertical
    gutters; ordinary ad boxes are returned unchanged.
    """
    x0, y0, x1, y1 = box
    width = x1 - x0
    height = y1 - y0
    if width < image.width * 0.45 or width < 120 or height < 24:
        return [box]

    gray = image.convert("L").crop((x0, y0, x1, y1))
    # Average a narrow vertical strip so a one-pixel border cannot create a cut.
    strip = max(3, min(12, width // 80))
    densities = []
    for x in range(0, width):
        left = max(0, x - strip // 2)
        right = min(width, x + strip // 2 + 1)
        pixels = gray.crop((left, 0, right, height)).resize((1, 1)).getpixel((0, 0))
        densities.append(1.0 - float(pixels) / 255.0)

    # A gutter must be low ink for at least 1.5% of the segment width and not
    # be too close to an edge. Newspaper columns usually have 2-4% gutters.
    threshold = 0.055
    min_run = max(5, int(width * 0.015))
    edge = max(12, int(width * 0.08))
    cuts = []
    start = None
    for index, density in enumerate(densities + [1.0]):
        if density <= threshold and start is None:
            start = index
        elif density > threshold and start is not None:
            if index - start >= min_run:
                cut = (start + index) // 2
                if edge <= cut <= width - edge:
                    cuts.append(cut)
            start = None
    if not cuts:
        return [box]

    points = [0] + cuts + [width]
    parts = []
    for left, right in zip(points, points[1:]):
        if right - left < max(24, int(width * 0.12)):
            continue
        parts.append([x0 + left, y0, x0 + right, y1])
    return parts or [box]


def _is_advertisement_label(name: str) -> bool:
    value = (name or "").strip().lower()
    if value in ADVERTISEMENT_CLASS_NAMES:
        return True
    return value.startswith("advertisement")


def _classify_crop(classifier, crop: Image.Image, device: str, conf_min: float) -> tuple[bool, float, str]:
    imgsz = _env_int("AD_YOLO_CLS_IMGSZ", 768)
    half = use_half_precision(device)
    results = classifier.predict(
        source=crop,
        imgsz=imgsz,
        device=device,
        half=half,
        verbose=False,
    )
    if not results:
        return False, 0.0, ""
    result = results[0]
    names = result.names or {}
    probs = getattr(result, "probs", None)
    if probs is None:
        return False, 0.0, ""
    top1 = int(probs.top1)
    conf = float(probs.top1conf)
    label = names.get(top1, str(top1))
    return _is_advertisement_label(label) and conf >= conf_min, conf, label


def segment_page(image: Image.Image) -> list[dict]:
    """Stage A: layout segments as pixel boxes on the original image."""
    if image is None:
        return []
    segmenter, _ = ensure_models_loaded()
    device = detect_device()
    rgb = image.convert("RGB")
    results = segmenter.predict(
        source=rgb,
        imgsz=_env_int("AD_YOLO_IMGSZ", 960),
        iou=_env_float("AD_YOLO_IOU", 0.15),
        conf=_env_float("AD_YOLO_CONF", 0.6),
        device=device,
        half=use_half_precision(device),
        verbose=False,
    )
    if not results:
        return []
    boxes = getattr(results[0], "boxes", None)
    if boxes is None or boxes.xyxy is None:
        return []
    out = []
    xyxy = boxes.xyxy.cpu().tolist()
    confs = boxes.conf.cpu().tolist() if boxes.conf is not None else [1.0] * len(xyxy)
    for box, conf in zip(xyxy, confs):
        clipped = _clip_box(box[0], box[1], box[2], box[3], rgb.width, rgb.height)
        area = (clipped[2] - clipped[0]) * (clipped[3] - clipped[1])
        if area < 64:
            continue
        out.append({"bbox_px": clipped, "segment_confidence": float(conf)})
    return out


def detect_advertisements(image: Image.Image, page: dict | None = None) -> list[dict]:
    """Full Stage A+B. Returns page-space candidates ready for analyze_page.

    Raises AdYoloError on hard failures so callers do not silently invent ads.
    """
    if image is None:
        return []
    segmenter, classifier = ensure_models_loaded()
    del segmenter  # loaded for side effect / future reuse
    device = detect_device()
    cls_min = _env_float("AD_YOLO_CLS_CONF", 0.45)
    segments = segment_page(image)
    rgb = image.convert("RGB")
    page = page or {}
    page_w = float(page.get("width") or rgb.width)
    page_h = float(page.get("height") or rgb.height)
    sx = page_w / float(rgb.width)
    sy = page_h / float(rgb.height)

    ads = []
    for seg in segments:
        segment_boxes = _split_wide_segment(rgb, seg["bbox_px"])
        for segment_box in segment_boxes:
            x0, y0, x1, y1 = segment_box
            crop = rgb.crop((x0, y0, x1, y1))
            if crop.width < 8 or crop.height < 8:
                continue
            is_ad, cls_conf, label = _classify_crop(classifier, crop, device, cls_min)
            if not is_ad:
                continue
            page_box = [x0 * sx, y0 * sy, x1 * sx, y1 * sy]
            ads.append(
                {
                    "bbox": page_box,
                    "bbox_px": [x0, y0, x1, y1],
                    "text": "",
                    "kind": "image",
                    "visual_score": max(0.72, min(0.98, cls_conf)),
                    "visual_signals": [
                        "yolo_segmenter",
                        "yolo_classifier",
                        "yolo_advertisement",
                        *(["yolo_gutter_split"] if len(segment_boxes) > 1 else []),
                        f"cls:{label}",
                    ],
                    "source_block_ids": [],
                    "candidate_source": "yolo_ad",
                    "segment_confidence": seg["segment_confidence"],
                    "classification_confidence": cls_conf,
                    "classification_label": label,
                    "detection_model": "institutional-yolo26-segment+cls",
                }
            )
    return ads


def reset_models_for_tests():
    """Clear cached models (unit tests only)."""
    global _segmenter, _classifier, _load_error
    with _lock:
        _segmenter = None
        _classifier = None
        _load_error = None
    detect_device.cache_clear()
