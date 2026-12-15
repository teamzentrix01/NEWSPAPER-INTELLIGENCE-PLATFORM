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


def _embedded_crop(image, crop, data, language="eng+hin"):
    """Use PyMuPDF's Tesseract without spawning a CLI or loading Paddle."""
    import pymupdf as fitz

    rgb = image.convert("RGB")
    pix = fitz.Pixmap(fitz.csRGB, rgb.width, rgb.height, rgb.tobytes(), False)
    try:
        pdf = pix.pdfocr_tobytes(language=language, tessdata=str(data))
        with fitz.open(stream=pdf, filetype="pdf") as doc:
            page = doc[0]
            sx, sy = crop.width / page.rect.width, crop.height / page.rect.height
            items = []
            for block in page.get_text("dict", flags=0)["blocks"]:
                for line in block.get("lines", []):
                    text = " ".join(" ".join(s["text"] for s in line["spans"]).split())
                    if text:
                        x, y, r, b = line["bbox"]
                        # The searchable PDF has no word confidence scores.
                        items.append(dict(text=text, confidence=None,
                                          bbox=[x*sx, y*sy, r*sx, b*sy]))
            return items
    except (RuntimeError, ValueError, OSError, AttributeError, TypeError):
        return None


def colored_title(image):
    """Read a saturated headline separately from adjacent logos and fine print."""
    import numpy as np
    data = Path(os.getenv("OCR_TESSDATA_DIR") or Path(__file__).resolve().parents[1] / "data" / "tessdata")
    if not (data / "hin.traineddata").is_file():
        return ""
    header = image.crop((0, 0, image.width, image.height//3)).convert("RGB")
    pixels = np.asarray(header, dtype=np.int16)
    # Isolate red type on pale backgrounds. Ignore solid banner backgrounds.
    ink = pixels[:,:,0] - pixels[:,:,1] > 120
    density = ink.mean(axis=1)
    edges = np.flatnonzero(np.diff(np.r_[False, density > .10, False]))
    for top, bottom in zip(edges[::2], edges[1::2]):
        height = int(bottom-top)
        if height < 12 or density[top:bottom].mean() > .65:
            continue
        columns = np.flatnonzero(ink[top:bottom].mean(axis=0) > .03)
        runs = np.split(columns, np.flatnonzero(np.diff(columns) > height)+1)
        title = max(runs, key=len)
        if title[-1]-title[0] < image.width*.45:
            continue
        pad = height//2
        mask = ink[max(0, top-pad):bottom+pad, max(0, title[0]-pad):title[-1]+1+pad]
        strip = Image.fromarray((~mask).astype("uint8")*255)
        lines = _embedded_crop(strip, strip, data, "hin") or []
        return " ".join(line["text"] for line in lines)
    return ""


def panel_text(crop):
    """Recognize a complete embedded graphic before it is split into smaller panels."""
    data = Path(os.getenv("OCR_TESSDATA_DIR") or Path(__file__).resolve().parents[1] / "data" / "tessdata")
    if not all((data / f"{lang}.traineddata").is_file() for lang in ("hin", "eng")):
        return ""
    scale = min(3, 1500 / max(crop.size))
    large = crop.resize(tuple(max(1, round(n*scale)) for n in crop.size), Image.Resampling.LANCZOS)
    lines = _embedded_crop(large, crop, data, "hin+eng") or []
    return clean_hindi_spacing("\n".join(r["text"] for r in lines))


def refine_manual_ad(crop, lines):
    """Recover small English type and reversed Hindi banners in selected ads."""
    data = Path(os.getenv("OCR_TESSDATA_DIR") or Path(__file__).resolve().parents[1] / "data" / "tessdata")
    if not (data / "eng.traineddata").is_file() or min(crop.size) < 40:
        return lines
    import cv2
    import numpy as np

    w, h = crop.size
    def scan(box, language, zoom):
        x, y, right, bottom = box
        part = crop.crop(box)
        scale = min(zoom, 2100 / max(part.size))
        large = part.resize(tuple(max(1, round(n*scale)) for n in part.size), Image.Resampling.LANCZOS)
        for row in _embedded_crop(large, part, data, language) or []:
            a, b, c, d = row["bbox"]
            row["bbox"] = [a+x, b+y, c+x, d+y]
            yield row

    refined = list(lines)
    english = list(scan((0, 0, w, h), "eng", 4))
    # Isolate small opening hours above the contact/footer area.
    english.extend(scan((0, int(h*.57), w, round(h*.84)), "eng", 3))
    for row in english:
        value = row["text"]
        if re.search(r"\d[:.]\d{2}\s*[AP]M", value, re.I):
            row["text"] = re.sub(r"^.*?(?=(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun)\b)", "", value)
        elif not re.search(r"\b(?:Dr\.|MBBS|DMRD|MD|MS|BDS|DNB|MDS|Consultant|Radiologist|Surgeon|Specialist|Physician|Professor|Director|Manager|Engineer|Advocate)\b", value, re.I):
            continue
        refined.append(row)

    rgb = np.asarray(crop.convert("RGB"))
    mask = (np.ptp(rgb, axis=2) > 45).astype("uint8")
    bands = cv2.connectedComponentsWithStats(mask)[2][1:]
    for x, y, width, height, area in sorted(bands, key=lambda r: -int(r[4]))[:6]:
        x, y, width, height = map(int, (x, y, width, height))
        if width < w*.28 or width < 2*height or area < width*height*.45:
            continue
        pad = 7 if width < w*.8 else 0
        box = max(0,x-pad), max(0,y-pad), min(w,x+width+pad), min(h,y+height+pad)
        for row in scan(box, "hin+eng", 3):
            if len(DEVANAGARI.findall(row["text"])) < 5 or re.search(r"[०-९]", row["text"]):
                continue
            refined.append(row)
    return refined


def news_layout(crop, lines):
    """Separate a Hindi headline from column text before reading across a photo."""
    from statistics import median
    from itertools import groupby

    rows = sorted(lines, key=lambda row: (row["bbox"][1], row["bbox"][0]))
    text = " ".join(row["text"] for row in rows)
    if len(DEVANAGARI.findall(text)) < 100 or text.count("।") < 2:
        return None
    width, height = crop.size
    typical = median(r["bbox"][3] - r["bbox"][1] for r in rows)
    headings = []
    for row in rows:
        left, top, right, bottom = row["bbox"]
        if top > height * .3 or bottom-top < typical * 1.32 or right-left < width * .42:
            break
        headings.append(row)
    body = rows[len(headings):]
    if not body:
        return None
    byline = ""
    if headings and "/" in body[0]["text"] and len(body[0]["text"]) < 70 and len(body)>1:
        credit = body.pop(0)
        byline = credit["text"]
    start = round(headings[-1]["bbox"][3])+2 if headings else 0
    if byline:
        start = round(credit["bbox"][3])
    # Find continuous white gutters below the spanning title.
    gray = crop.convert("L").crop((0, start, width, height)).point(lambda v: 255 if v > 185 else 0)
    projection = gray.resize((width, 1), Image.Resampling.BOX)
    cuts = [0]
    for blank, xs in groupby(range(width), key=lambda x: projection.getpixel((x, 0)) >= 251):
        if not blank:
            continue
        gap = list(xs)
        mid = (gap[0] + gap[-1]) // 2
        if len(gap) >= max(5, width*.012) and min(mid-cuts[-1], width-mid) > width*.18:
            cuts.append(mid)
    cuts.append(width)
    data = Path(os.getenv("OCR_TESSDATA_DIR") or Path(__file__).resolve().parents[1] / "data" / "tessdata")
    if len(cuts) > 2 and (data / "hin.traineddata").is_file():
        columns = []
        original_length = len(text)
        scale = min(2.5, 2400 / max(crop.size))
        scaled = crop.resize(tuple(round(n*scale) for n in crop.size), Image.Resampling.LANCZOS)
        for left, right in zip(cuts, cuts[1:]):
            part = crop.crop((left, start, right, height))
            large = scaled.crop((round(left*scale), round(start*scale), round(right*scale), scaled.height))
            found = _embedded_crop(large, part, data, language="hin")
            if found is None:
                return None
            # Confirm word breaks on dense lines without substituting different words.
            if scale == 2.5 and any(re.search(r"[\u0900-\u0963]{12,}", r["text"]) for r in found):
                zoom = part.resize((part.width*3, part.height*3), Image.Resampling.LANCZOS)
                alternate = _embedded_crop(zoom, part, data, language="hin") or []
                text += " " + " ".join(r["text"] for r in alternate)
            columns.extend(sorted(found, key=lambda r: (r["bbox"][1], r["bbox"][0])))
        if sum(len(r["text"]) for r in columns) >= original_length*.55:
            body = columns
    parts = [r["text"].strip() for r in body if re.search(r"[\w\u0904-\u0939]", r["text"])]
    if not byline and parts and "/" in parts[0] and len(parts[0]) < 70:
        byline = parts.pop(0)
    # Restore boundaries corroborated by another reading of this same crop.
    words = set(re.findall(r"[\u0900-\u0963]+", text + " " + " ".join(parts)))
    def split_word(match):
        token = match.group()
        for i in range(2, len(token)-1):
            if (
                (token[i:] in words and token[:i] in {"की", "को", "के", "ने", "से", "पर", "लिए"}) or
                (token[:i] in words and token[i:] in words and token[:i]+" "+token[i:] in text)
            ):
                return token[:i]+" "+token[i:]
        return token
    content = re.sub(r"\s+([।,?!])", r"\1", " ".join(parts))
    content = re.sub(r"[\u0900-\u0963]{4,}", split_word, content)
    content = re.sub(r"([।,])(?=[\u0900-\u097f])", r"\1 ", content)
    return {"headlines": [r["text"] for r in headings], "byline": byline,
            "paragraphs": re.split(r"(?<=।) (?=उन्होंने |इसके अलावा |वहीं |इस दौरान )", content)}


def _fast_crop(crop, psm=6):
    """Read a local Hindi/English crop and retain line-level TSV evidence."""
    binary = os.getenv("TESSERACT_CMD") or shutil.which("tesseract")
    if not binary and os.name == "nt":
        binary = r"C:\Program Files\Tesseract-OCR\tesseract.exe"
    data = Path(os.getenv("OCR_TESSDATA_DIR") or Path(__file__).resolve().parents[1] / "data" / "tessdata")
    if not all((data / f"{lang}.traineddata").is_file() for lang in ("hin", "eng")):
        return None
    embedded = not binary or not shutil.which(binary)
    if embedded and psm != 6:
        # The embedded engine only supports automatic page segmentation.
        return None
    scale = max(1, min(2, 1300 / max(crop.size)))
    image = crop.resize(tuple(round(side * scale) for side in crop.size), Image.Resampling.LANCZOS)
    if embedded:
        return _embedded_crop(image, crop, data)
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
            scores = [line["confidence"] for line in lines if line["confidence"] is not None]
            return dict(ocr_raw=raw, ocr_clean=clean_hindi_spacing(raw), ocr_lines=lines,
                        ocr_confidence=sum(scores) / len(scores) if scores else None,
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
