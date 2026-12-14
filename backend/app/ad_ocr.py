"""Crop-scoped OCR for advertisements: preprocess, recognize, order, clean."""

from __future__ import annotations

import re
import os
from pathlib import Path
import shutil
import subprocess
from io import BytesIO

from PIL import Image, ImageEnhance, ImageOps

from .ad_decision import MASTHEAD

# Publication chrome that must not appear in advertisement OCR.
NOISE_LINE = re.compile(
    r"(?:"
    r"\bRNI\s*NO\.?\b|\bUPHIN/\d+/\d+\b|\bREGD\.?\s*NO\b|"
    r"\bvol\.?\s*\d+\b|\bepaper\b|"
    r"editor|publisher|printed and published|"
    r"financial express|times of india|hindustan times|the hindu|"
    r"indian express|economic times|आज तक|दैनिक"
    r")",
    re.I,
)

DEVANAGARI = re.compile(r"[\u0900-\u097F]")


def _to_rgb(image):
    if image.mode == "RGB":
        return image
    return image.convert("RGB")


def prepare_ocr_variants(crop):
    """Return mild preprocessing variants; avoid aggressive thresholding on Devanagari."""
    base = _to_rgb(crop)
    # Upscale small crops for PaddleOCR without inventing detail from tiny screenshots.
    min_side = min(base.width, base.height)
    if min_side < 420:
        scale = min(2.5, 420 / max(1, min_side))
        base = base.resize(
            (max(1, int(base.width * scale)), max(1, int(base.height * scale))),
            Image.Resampling.LANCZOS,
        )
    variants = [("color", base)]
    gray = ImageOps.exif_transpose(base).convert("L")
    contrast = ImageEnhance.Contrast(gray).enhance(1.35)
    variants.append(("contrast_gray", contrast.convert("RGB")))
    # Soft autocontrast helps faded newsprint; keep color path first for colored ads.
    auto = ImageOps.autocontrast(gray, cutoff=1)
    variants.append(("autocontrast", auto.convert("RGB")))
    return variants


def _run_paddle_on_image(image):
    import numpy as np
    from .extract import get_paddle_ocr, _ocr_inference_lock

    rgb = _to_rgb(image)
    array = np.asarray(rgb)
    engine = get_paddle_ocr()
    items = []
    with _ocr_inference_lock:
        if hasattr(engine, "predict"):
            result = next(iter(engine.predict(array)), None)
            if result is None:
                return []
            payload = getattr(result, "json", result)
            payload = payload() if callable(payload) else payload
            data = payload.get("res", payload)
            texts = data.get("rec_texts", []) or []
            scores = data.get("rec_scores", []) or []
            boxes = data.get("rec_polys", data.get("dt_polys", [])) or []
            for polygon, text, score in zip(boxes, texts, scores):
                if not str(text).strip():
                    continue
                xs = [float(p[0]) for p in polygon]
                ys = [float(p[1]) for p in polygon]
                items.append(
                    {
                        "text": str(text).strip(),
                        "confidence": float(score) if score is not None else None,
                        "bbox": [min(xs), min(ys), max(xs), max(ys)],
                    }
                )
        else:
            result = engine.ocr(array, cls=False)
            lines = result[0] if result else []
            for line in lines or []:
                polygon, (text, score) = line[0], line[1]
                if not str(text).strip():
                    continue
                xs = [float(p[0]) for p in polygon]
                ys = [float(p[1]) for p in polygon]
                items.append(
                    {
                        "text": str(text).strip(),
                        "confidence": float(score) if score is not None else None,
                        "bbox": [min(xs), min(ys), max(xs), max(ys)],
                    }
                )
    return items


def reading_order_lines(items, width):
    """Column-aware reading order for advertisement OCR lines."""
    if len(items) <= 1:
        return items
    # Split into columns on large horizontal gutters.
    ordered = sorted(items, key=lambda r: r["bbox"][0])
    gap = max(18.0, width * 0.08)
    columns = []
    current = [ordered[0]]
    end = ordered[0]["bbox"][2]
    for row in ordered[1:]:
        if row["bbox"][0] - end > gap:
            columns.append(current)
            current = [row]
            end = row["bbox"][2]
        else:
            current.append(row)
            end = max(end, row["bbox"][2])
    columns.append(current)
    # Left-to-right columns, top-to-bottom within each.
    result = []
    for column in columns:
        result.extend(sorted(column, key=lambda r: (r["bbox"][1], r["bbox"][0])))
    return result


def is_noise_line(text):
    value = (text or "").strip()
    if not value:
        return True
    if MASTHEAD.search(value) or NOISE_LINE.search(value):
        return True
    # Extremely short glyph garbage.
    if len(value) <= 1:
        return True
    return False


def clean_hindi_spacing(text):
    """Conservative cleanup: normalize whitespace, keep Devanagari intact."""
    if not text:
        return ""
    value = text.replace("\u00a0", " ").replace("\u200c", "").replace("\u200d", "")
    value = value.replace("\r\n", "\n").replace("\r", "\n")
    # Collapse spaces/tabs but keep newlines between OCR lines.
    lines = []
    for line in value.split("\n"):
        line = re.sub(r"[ \t\f\v]+", " ", line).strip(" |")
        # Fix glued Latin tokens next to Devanagari only at script boundaries.
        line = re.sub(r"([\u0900-\u097F])([A-Za-z0-9])", r"\1 \2", line)
        line = re.sub(r"([A-Za-z0-9])([\u0900-\u097F])", r"\1 \2", line)
        # Do not insert spaces inside Devanagari runs.
        if line and not is_noise_line(line):
            lines.append(line)
    return "\n".join(lines).strip()


def filter_lines_inside_crop(items, margin=0.02):
    """Drop OCR lines that sit on the extreme outer frame (often bleed from neighbors)."""
    if not items:
        return items
    xs0 = min(i["bbox"][0] for i in items)
    ys0 = min(i["bbox"][1] for i in items)
    xs1 = max(i["bbox"][2] for i in items)
    ys1 = max(i["bbox"][3] for i in items)
    w, h = max(1.0, xs1 - xs0), max(1.0, ys1 - ys0)
    kept = []
    for item in items:
        if is_noise_line(item["text"]):
            continue
        cx = (item["bbox"][0] + item["bbox"][2]) / 2
        cy = (item["bbox"][1] + item["bbox"][3]) / 2
        # Keep everything inside the OCR extent; noise filter handles chrome.
        if xs0 - w * margin <= cx <= xs1 + w * margin and ys0 - h * margin <= cy <= ys1 + h * margin:
            kept.append(item)
    return kept


def score_ocr_result(items):
    if not items:
        return -1.0
    confs = [i["confidence"] for i in items if i.get("confidence") is not None]
    avg = sum(confs) / len(confs) if confs else 0.5
    text = " ".join(i["text"] for i in items)
    dev = len(DEVANAGARI.findall(text))
    noise = sum(1 for i in items if is_noise_line(i["text"]))
    return avg * 2 + min(20, dev) * 0.05 + len(items) * 0.1 - noise * 0.8


def _fast_crop(crop, psm=6):
    """Read a local Hindi/English crop and retain line-level TSV evidence."""
    binary = os.getenv("TESSERACT_CMD") or shutil.which("tesseract")
    if not binary and os.name == "nt":
        binary = r"C:\Program Files\Tesseract-OCR\tesseract.exe"
    data = Path(os.getenv("OCR_TESSDATA_DIR") or Path(__file__).resolve().parents[1] / "data" / "tessdata")
    if not binary or not all((data / f"{lang}.traineddata").is_file() for lang in ("hin", "eng")):
        return None
    scale = max(1, min(2, 1300 / max(crop.size)))
    image = crop.resize(tuple(round(side * scale) for side in crop.size), Image.Resampling.LANCZOS)
    buffer = BytesIO()
    image.save(buffer, format="PNG")
    try:
        result = subprocess.run(
            [binary, "stdin", "stdout", "--tessdata-dir", str(data), "-l", "hin+eng",
             "--psm", str(psm), "-c", "tessedit_create_tsv=1"],
            input=buffer.getvalue(), capture_output=True, check=True, timeout=15,
            env=dict(os.environ, OMP_THREAD_LIMIT="1"),
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.CalledProcessError):
        return None
    except subprocess.TimeoutExpired:
        return []
    lines = {}
    for row in result.stdout.decode("utf8", "replace").splitlines():
        fields = row.split("\t", 11)
        if len(fields) != 12 or fields[0] != "5" or not fields[11].strip():
            continue
        x, y, w, h, conf = map(float, fields[6:11])
        lines.setdefault(tuple(fields[1:5]), []).append((x, y, x+w, y+h, conf, fields[11]))
    items = []
    for words in lines.values():
        confidence = sum(w[4] for w in words) / (100 * len(words))
        if confidence < .35:
            continue
        bounds = [min(w[0] for w in words), min(w[1] for w in words),
                  max(w[2] for w in words), max(w[3] for w in words)]
        items.append(dict(text=" ".join(w[5] for w in words), confidence=confidence,
                          bbox=[v / scale for v in bounds]))
    return items


def ocr_advertisement_crop(crop, engine=None):
    """OCR a single advertisement crop; return raw, cleaned, lines, confidence."""
    if crop is None:
        return {
            "ocr_raw": "",
            "ocr_clean": "",
            "ocr_lines": [],
            "ocr_confidence": None,
            "method": "none",
        }
    selected_engine = engine or os.getenv("AD_OCR_ENGINE", "auto")
    if selected_engine != "paddle":
        candidates = [_fast_crop(crop, psm) for psm in (6, 4)]
        candidates = [items for items in candidates if items is not None]
        if candidates:
            fast = max(candidates, key=score_ocr_result)
            lines = reading_order_lines(filter_lines_inside_crop(fast), crop.width)
            raw = "\n".join(line["text"] for line in lines)
            return dict(ocr_raw=raw, ocr_clean=clean_hindi_spacing(raw), ocr_lines=lines,
                        ocr_confidence=sum(line["confidence"] for line in lines) / len(lines) if lines else None,
                        method="tesseract")
    best_items = []
    best_score = -1.0
    best_method = "color"
    for name, variant in prepare_ocr_variants(crop):
        try:
            items = _run_paddle_on_image(variant)
        except Exception:
            continue
        # Variants may be enlarged. Restore original crop coordinates before
        # comparing line spacing or returning evidence to the viewer.
        for item in items:
            item["bbox"] = [value * (crop.width / variant.width if i % 2 == 0 else crop.height / variant.height)
                            for i, value in enumerate(item["bbox"])]
        items = filter_lines_inside_crop(items)
        score = score_ocr_result(items)
        if score > best_score:
            best_score = score
            best_items = items
            best_method = name
        # Keep contrast retries for difficult crops only.
        if len(items) >= 3 and all((i.get("confidence") or 0) >= .92
                                   and not is_noise_line(i["text"]) for i in items):
            break
    ordered = reading_order_lines(best_items, width=max(1, crop.width))
    raw_lines = [i["text"] for i in ordered if not is_noise_line(i["text"])]
    raw = "\n".join(raw_lines).strip()
    cleaned = clean_hindi_spacing(raw)
    confs = [i["confidence"] for i in ordered if i.get("confidence") is not None]
    return {
        "ocr_raw": raw,
        "ocr_clean": cleaned,
        "ocr_lines": [
            {
                "text": i["text"],
                "bbox": i["bbox"],
                "confidence": i.get("confidence"),
            }
            for i in ordered
            if not is_noise_line(i["text"])
        ],
        "ocr_confidence": (sum(confs) / len(confs)) if confs else None,
        "method": best_method,
    }


def text_from_blocks_inside_bbox(blocks, bbox, min_containment=0.55):
    """Fallback: keep only page-block text whose box mostly lies inside the ad."""
    if not bbox:
        return ""
    ax0, ay0, ax1, ay1 = map(float, bbox)
    parts = []
    for block in blocks:
        box = block.get("bbox")
        text = (block.get("text") or "").strip()
        if not box or not text:
            continue
        bx0, by0, bx1, by1 = map(float, box)
        iw = max(0.0, min(ax1, bx1) - max(ax0, bx0))
        ih = max(0.0, min(ay1, by1) - max(ay0, by0))
        inter = iw * ih
        area = max(1e-6, (bx1 - bx0) * (by1 - by0))
        if inter / area < min_containment:
            continue
        if is_noise_line(text) or MASTHEAD.search(text):
            continue
        parts.append(text)
    return clean_hindi_spacing("\n".join(parts))
