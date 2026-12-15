import re
import hashlib
from io import BytesIO
from threading import Lock
from uuid import uuid4
from collections import defaultdict
from PIL import Image
from sqlalchemy import select
import pymupdf as fitz
from langdetect import detect, DetectorFactory, LangDetectException
import os
from functools import lru_cache
from pathlib import Path
import logging
from .db import (
    add,
    ads,
    articles,
    assets,
    blocks,
    change,
    companies,
    contacts,
    evidence,
    links,
    matches,
    one,
    pages,
    papers,
    performance_metrics,
    paragraphs,
    reviews,
    rows,
    runs,
)
from . import (
    ad_candidates,
    ad_decision,
    ad_intelligence,
    ad_master,
    ad_ocr,
    article_segmenter,
    intelligence,
    scan_ocr,
    storage,
    topic_store,
)
from .performance import current, measure

DetectorFactory.seed = 0
_ocr_init_lock = Lock()
_ocr_inference_lock = Lock()
logger = logging.getLogger(__name__)


# PDF text streams are sometimes decoded with a legacy font map instead of
# Unicode.  That produces strings such as ``à¤®à¥‚à¤²`` or short glyph-map
# garbage like ``WXÛ``.  Passing those strings to the classifier gives clear
# looking records with unusable text, so detect and repair them before OCR.
MOJIBAKE_MARKERS = set("ÃÂâðï¤�ÛƒŸ�")


def repair_text(text):
    """Return the best Unicode representation of text extracted from a PDF."""
    value = (text or "").replace("\x00", "").replace("\r\n", "\n")
    candidates = [value]
    for encoding in ("latin1", "cp1252"):
        try:
            candidates.append(value.encode(encoding).decode("utf-8"))
        except (UnicodeEncodeError, UnicodeDecodeError):
            pass

    def score(candidate):
        devanagari = sum("\u0900" <= ch <= "\u097f" for ch in candidate)
        mojibake = sum(ch in MOJIBAKE_MARKERS or 0x80 <= ord(ch) <= 0x9F for ch in candidate)
        replacement = candidate.count("�")
        readable = sum(ch.isalnum() or ch.isspace() or ch in ".,;:!?-()/%₹" for ch in candidate)
        return devanagari * 8 + readable - mojibake * 12 - replacement * 30

    return max(candidates, key=score).strip()


def corrupted_text(text):
    """Identify native PDF output that should be replaced by OCR."""
    value = text or ""
    repaired = repair_text(value)
    if repaired != value and sum("\u0900" <= ch <= "\u097f" for ch in repaired) >= 2:
        return False
    weird = sum(ch in MOJIBAKE_MARKERS or 0x80 <= ord(ch) <= 0x9F for ch in value)
    devanagari = sum("\u0900" <= ch <= "\u097f" for ch in value)
    return value.count("�") or devanagari == 0 and weird >= 2


def usable_text(text):
    """Reject PDF font-mapping garbage and force OCR for those pages."""
    if not text:
        return False
    if corrupted_text(text):
        return False
    bad = sum(
        ch in "�□■" or 0xE000 <= ord(ch) <= 0xF8FF or ord(ch) < 32 and ch not in "\n\t"
        for ch in text
    )
    return sum(ch.isalnum() for ch in text) >= int(os.getenv("NATIVE_MIN_CHARS", "24")) and bad <= max(2, len(text) * 0.02)


@lru_cache(maxsize=4096)
def language(text):
    # Language detection is relatively expensive.  A bounded prefix is
    # sufficient for routing and keeps large newspaper jobs fast.
    text = (text or "")[:800]
    if len(text.strip()) < 8:
        return "und"
    try:
        return detect(text)
    except LangDetectException:
        return "und"


def _layout_blocks(page, textpage=None):
    # Convert unrotated PDF text boxes into the displayed page coordinate system.
    native = []
    for block in page.get_text("dict", textpage=textpage, flags=fitz.TEXTFLAGS_DICT & ~fitz.TEXT_PRESERVE_IMAGES)["blocks"]:
        groups = []
        for line in block.get("lines", []):
            text = repair_text("".join(span["text"] for span in line["spans"]))
            rect = fitz.Rect(line["bbox"])
            if not text or rect.is_empty:
                continue
            # PDF creators often put several columns on the same baseline
            # in one block. Continue only a vertically adjacent column.
            for group in reversed(groups):
                last = group[-1][0]
                overlap = min(last.x1, rect.x1) - max(last.x0, rect.x0)
                if (overlap >= .45 * min(last.width, rect.width)
                        and last.y0 + .35 * last.height <= rect.y0 <= last.y1 + .65 * last.height
                        and rect.height <= 1.28 * last.height):
                    group.append((rect, text))
                    break
            else:
                groups.append([(rect, text)])
        for group in groups:
            box = fitz.Rect()
            for rect, _ in group:
                box |= rect
            box = (box * page.rotation_matrix) & page.rect
            if not box.is_empty:
                native.append((list(box), "\n".join(t for _, t in group), None))
    return native


def _dense_ocr(page, source_length):
    """Read dense legacy Hindi pages at print resolution on the CPU."""
    tessdata = Path(os.getenv("OCR_TESSDATA_DIR") or Path(__file__).resolve().parents[1] / "data" / "tessdata")
    if os.getenv("DENSE_OCR_ENGINE", "auto") == "paddle" or not all(
        (tessdata / f"{lang}.traineddata").is_file() for lang in ("hin", "eng")
    ):
        return []
    try:
        with measure("dense_ocr_seconds"):
            dpi = max(1, round(72 * int(os.getenv("DENSE_OCR_PX", "2800")) / max(page.rect.width, page.rect.height)))
            tp = page.get_textpage_ocr(language="hin+eng", full=True, dpi=dpi, tessdata=str(tessdata))
            items = _layout_blocks(page, tp)
        text = "".join(t for _, t, _ in items)
        if len(text) >= source_length * .45 and sum("\u0900" <= ch <= "\u097f" for ch in text) > len(text) * .35:
            return items
    except (RuntimeError, ValueError, OSError, AttributeError):
        logger.warning("Dense OCR unavailable, using PaddleOCR", exc_info=True)
    return []


def regions(page, pix):
    native = _layout_blocks(page)
    chars = "".join(t for _, t, _ in native)
    if usable_text(chars) and not any(corrupted_text(t) for _, t, _ in native):
        return native, "native"
    # A single scanned sheet has no glyphs for pdfplumber to recover.
    if not native and page.get_images() and scan_ocr.enabled():
        return ocr_regions(page, pix, fast=True), "ocr"
    # A second parser cannot fix a shared legacy glyph mapping.
    if len(chars) > 1000 and sum(bool(corrupted_text(t)) for _, t, _ in native) >= 5:
        return _dense_ocr(page, len(chars)) or ocr_regions(page, pix), "ocr"
    # Try a second native parser before paying the cost of OCR.
    import pdfplumber

    with fitz.open() as single:
        single.insert_pdf(page.parent, from_page=page.number, to_page=page.number)
        with pdfplumber.open(BytesIO(single.tobytes())) as alternate:
            p = alternate.pages[0]
            lines = p.extract_text_lines(return_chars=False)
            for line in lines:
                line["text"] = repair_text(line["text"])
            if usable_text("\n".join(line["text"] for line in lines)):
                return [
                    (
                        [
                            line["x0"] - p.bbox[0],
                            line["top"] - p.bbox[1],
                            line["x1"] - p.bbox[0],
                            line["bottom"] - p.bbox[1],
                        ],
                        line["text"],
                        None,
                    )
                    for line in lines
                ], "native"
    return ocr_regions(page, pix), "ocr"


def ocr_regions(page, pix, *, fast=False):
    import numpy as np

    # PyMuPDF renders RGB when alpha=False. Feed those pixels directly to
    # PaddleOCR instead of encoding PNG, decoding it with PIL, then converting
    # it to RGB and NumPy for every scanned page.
    rgb = pix if pix.n == 3 else fitz.Pixmap(fitz.csRGB, pix)
    image = np.frombuffer(rgb.samples_mv, dtype=np.uint8).reshape(
        (rgb.height, rgb.width, rgb.n)
    )
    metrics = current()
    if fast:
        try:
            with measure("ocr_model_init_seconds"):
                reader = scan_ocr.reader()
            with measure("ocr_inference_seconds"), _ocr_inference_lock:
                result = reader(image)
            if result.txts and result.boxes is not None and len(result.boxes) == len(result.txts) == len(result.scores):
                if metrics is not None:
                    metrics["ocr_engine"] = "rapidocr-ppocrv5"
                return _display_regions(page, rgb, result.boxes, result.txts, result.scores)
        except Exception:
            logger.warning("Local scan OCR unavailable, falling back to PaddleOCR", exc_info=True)
        if metrics is not None:
            metrics.pop("scan_profile", None)
    if metrics is not None:
        metrics["ocr_engine"] = "paddle"
    with measure("ocr_model_init_seconds"):
        engine = get_paddle_ocr()
    if hasattr(engine, "predict"):
        with measure("ocr_inference_seconds"):
            with _ocr_inference_lock:
                result = next(iter(engine.predict(image)), None)
        if result is None:
            return []
        payload = getattr(result, "json", result)
        payload = payload() if callable(payload) else payload
        data = payload.get("res", payload)
        texts = data.get("rec_texts", [])
        scores = data.get("rec_scores", [])
        boxes = data.get("rec_polys", data.get("dt_polys", []))
    else:
        with measure("ocr_inference_seconds"):
            with _ocr_inference_lock:
                result = engine.ocr(image, cls=False)
        lines = result[0] if result else []
        boxes = [line[0] for line in lines]
        texts = [line[1][0] for line in lines]
        scores = [line[1][1] for line in lines]

    return _display_regions(page, rgb, boxes, texts, scores)


def _display_regions(page, rgb, boxes, texts, scores):
    items = []
    sx, sy = page.rect.width / rgb.width, page.rect.height / rgb.height
    for polygon, text, confidence in zip(boxes, texts, scores):
        if not str(text).strip():
            continue
        xs = [float(point[0]) for point in polygon]
        ys = [float(point[1]) for point in polygon]
        items.append((
            [min(xs) * sx, min(ys) * sy, max(xs) * sx, max(ys) * sy],
            str(text).strip(),
            float(confidence),
        ))
    return dedupe_regions(items)


def dedupe_regions(items):
    """Remove overlapping OCR boxes produced repeatedly by page OCR."""
    kept = []
    for item in sorted(
        items,
        key=lambda value: (value[0][2] - value[0][0]) * (value[0][3] - value[0][1]),
        reverse=True,
    ):
        left, top, right, bottom = item[0]
        area = max(1.0, (right - left) * (bottom - top))
        duplicate = False
        for previous in kept:
            pleft, ptop, pright, pbottom = previous[0]
            overlap_width = max(0.0, min(right, pright) - max(left, pleft))
            overlap_height = max(0.0, min(bottom, pbottom) - max(top, ptop))
            if overlap_width * overlap_height / area >= 0.60:
                duplicate = True
                break
        if not duplicate:
            kept.append(item)
    return sorted(kept, key=lambda value: (value[0][1], value[0][0]))


@lru_cache(maxsize=1)
def get_yolo_model():
    """Load the optional trained newspaper-layout model once per worker."""
    model_path = os.getenv("YOLO_MODEL", "").strip()
    if not model_path:
        return None
    from ultralytics import YOLO

    model = YOLO(model_path)
    logger.info("Loaded newspaper layout model: %s", model_path)
    return model


def yolo_block_regions(page, pix, items):
    """Use individual YOLO boxes as boundaries and attach OCR text to them."""
    model = get_yolo_model()
    if model is None:
        return items

    import numpy as np

    image = np.asarray(Image.open(BytesIO(pix.tobytes("png"))).convert("RGB"))
    result = next(iter(model.predict(
        source=image,
        conf=float(os.getenv("YOLO_CONFIDENCE", "0.25")),
        iou=float(os.getenv("YOLO_IOU", "0.45")),
        verbose=False,
    )), None)
    if result is None or result.boxes is None or len(result.boxes) == 0:
        logger.warning("YOLO returned no layout blocks; keeping OCR regions")
        return items

    names = getattr(result, "names", {}) or getattr(model, "names", {}) or {}
    wanted = {v.strip().lower() for v in os.getenv("YOLO_CLASSES", "").split(",") if v.strip()}
    sx, sy = page.rect.width / max(1, pix.width), page.rect.height / max(1, pix.height)
    detected = []
    for box, score, class_id in zip(
        result.boxes.xyxy.cpu().tolist(),
        result.boxes.conf.cpu().tolist(),
        result.boxes.cls.cpu().tolist(),
    ):
        label = str(names.get(int(class_id), int(class_id)))
        if wanted and label.lower() not in wanted:
            continue
        x0, y0, x1, y1 = box
        rect = fitz.Rect(x0 * sx, y0 * sy, x1 * sx, y1 * sy) & page.rect
        if rect.width >= 4 and rect.height >= 4:
            detected.append((list(rect), [], float(score)))
    if not detected:
        return items

    # Assign each text line to the smallest YOLO box containing its centre.
    for item in items:
        rect, text, confidence = item
        cx, cy = (rect[0] + rect[2]) / 2, (rect[1] + rect[3]) / 2
        candidates = [
            (index, (block[0][2] - block[0][0]) * (block[0][3] - block[0][1]))
            for index, block in enumerate(detected)
            if block[0][0] <= cx <= block[0][2] and block[0][1] <= cy <= block[0][3]
        ]
        if candidates:
            detected[min(candidates, key=lambda value: value[1])[0]][1].append(item)

    output = []
    for rect, assigned, score in detected:
        assigned.sort(key=lambda value: (value[0][1], value[0][0]))
        text = "\n".join(value[1] for value in assigned if value[1].strip()).strip()
        confidence = min([value[2] for value in assigned if value[2] is not None] + [score])
        output.append((rect, text, confidence))
    return sorted(output, key=lambda value: (value[0][1], value[0][0]))


@lru_cache(maxsize=1)
def get_paddle_ocr():
    from inspect import signature
    from paddleocr import PaddleOCR

    options = {
        "lang": os.getenv("PADDLEOCR_LANG", "hi"),
        "use_doc_orientation_classify": False,
        "use_doc_unwarping": False,
        "use_textline_orientation": False,
        "use_angle_cls": False,
        "text_recognition_batch_size": int(os.getenv("OCR_BATCH_SIZE", "16")),
        "text_det_limit_type": "max",
        "text_det_limit_side_len": int(os.getenv("OCR_DET_MAX_PX", "2048")),
    }
    supported = signature(PaddleOCR).parameters
    kwargs = {key: value for key, value in options.items() if key in supported}
    # PaddleOCR 3 exposes these common options via **kwargs. The default of
    # ten threads per child oversubscribes laptop CPUs even with OMP_NUM_THREADS.
    if "text_recognition_batch_size" in supported:
        kwargs["cpu_threads"] = max(1, int(os.getenv("OCR_CPU_THREADS", "2")))
        kwargs["mkldnn_cache_capacity"] = 4
    return PaddleOCR(**kwargs)


def reading_order(items, width):
    # Split on whitespace gutters. Wide headings delimit vertical bands.
    import unicodedata

    directions = [unicodedata.bidirectional(ch) for _, text, _ in items for ch in text if ch.isalpha()]
    rtl = sum(d in ("R", "AL") for d in directions) > len(directions) / 2

    def arrange(part):
        if len(part) < 2:
            return part
        for axis, gap in ((0, width * 0.018), (1, 2)):
            sorted_part = sorted(part, key=lambda r: r[0][axis])
            end = sorted_part[0][0][axis + 2]
            cuts = []
            for i, row in enumerate(sorted_part[1:], 1):
                if row[0][axis] - end > gap:
                    cuts.append(i)
                end = max(end, row[0][axis + 2])
            if cuts:
                split = min(cuts, key=lambda i: abs(i - len(part) / 2))
                left, right = sorted_part[:split], sorted_part[split:]
                if axis == 0 and rtl:
                    left, right = right, left
                return arrange(left) + arrange(right)
        return sorted(part, key=lambda r: (r[0][1], r[0][0]))

    return arrange(items)


def _scan_source(c, paper, pg, page, png):
    """Reuse only source lines for identical scans, never findings or edits."""
    if os.getenv("YOLO_MODEL") or os.getenv("OCR_REUSE", "1") != "1" or page.get_text().strip():
        return None
    metrics = current()
    if metrics is None:
        return None
    profile = ["scan-v1", os.getenv("PADDLEOCR_LANG", "hi"), os.getenv("OCR_DET_MAX_PX", "2048"),
               os.getenv("OCR_BATCH_SIZE"), "rapidocr-ppocrv5" if scan_ocr.enabled() else "paddle"]
    metrics["scan_profile"] = profile
    oid = paper["org_id"]
    digest = hashlib.sha256(png).hexdigest()
    prior = c.execute(
        select(pages.c.id, pages.c.text, performance_metrics.c.data)
        .join(assets, pages.c.image_id == assets.c.id)
        .join(papers, pages.c.paper_id == papers.c.id)
        .join(performance_metrics, performance_metrics.c.page_id == pages.c.id)
        .where(assets.c.object_key == f"{oid}/{digest[:2]}/{digest}",
               pages.c.org_id == oid, papers.c.uploaded_by == paper.get("uploaded_by"),
               pages.c.id != pg["id"], pages.c.status == "completed", pages.c.method == "ocr",
               pages.c.width == page.rect.width, pages.c.height == page.rect.height,
               pages.c.rotation == page.rotation, performance_metrics.c.kind == "page")
        .order_by(performance_metrics.c.created_at.desc()).limit(1)
    ).first()
    if not prior or not prior.text or prior.data.get("scan_profile") != profile:
        return None
    count = prior.data.get("block_count", 0)
    # Synthetic ad crops use reading orders starting at 1000.
    if not 0 < count <= 1000 or prior.data.get("failed"):
        return None
    source = c.execute(
        select(blocks.c.bbox, blocks.c.text, blocks.c.confidence)
        .where(blocks.c.page_id == prior.id, blocks.c.reading_order < count)
        .order_by(blocks.c.reading_order)
    ).all()
    if len(source) != count or "\n".join(row.text or "" for row in source) != prior.text:
        return None
    metrics["ocr_reused"] = True
    metrics["ocr_engine"] = profile[-1]
    return source


def _page_regions(page, pix):
    data, method = regions(page, pix)
    for info in page.get_image_info():
        region = (fitz.Rect(info["bbox"]) * page.rotation_matrix) & page.rect
        if region.width < 24 or region.height < 24:
            continue
        if data and region.get_area() > page.rect.get_area() * 0.85:
            continue
        data.append((list(region), "", None))
    with measure("reading_order_seconds"):
        ordered = yolo_block_regions(page, pix, data)
        if not os.getenv("YOLO_MODEL", "").strip():
            ordered = reading_order(ordered, page.rect.width)
    meta = {"width": page.rect.width, "height": page.rect.height}
    sources = [{"bbox": box, "text": text, "confidence": conf}
               for box, text, conf in ordered]
    ordered = [(part["bbox"], part["text"], part["confidence"])
               for source in article_segmenter.split_blocks(sources, page=meta)
               for part in ad_candidates.split_large_text_block(source, meta)]
    return ordered, method


def extract_page(c, paper, pg, page):
    oid = paper["org_id"]
    # Keep renders/OCR bounded; very large scans otherwise make Tesseract
    # spend most of the job time without improving block classification.
    render_max = int(os.getenv("RENDER_MAX_PX", "2600"))
    scale = min(2.0, render_max / max(page.rect.width, page.rect.height))
    with measure("render_seconds"):
        pix = page.get_pixmap(matrix=fitz.Matrix(scale, scale), alpha=False)
    png = pix.tobytes("png")
    ordered = _scan_source(c, paper, pg, page, png)
    if ordered is None:
        ordered, method = _page_regions(page, pix)
    else:
        method = "ocr"
    metrics = current()
    if metrics is not None:
        metrics["method"] = method
        metrics["block_count"] = len(ordered)
    txt = "\n".join(t for _, t, _ in ordered)
    page_language = language(txt)
    image = storage.put(c, oid, png, "image/png")
    change(
        c,
        pages,
        pg["id"],
        text=txt,
        width=page.rect.width,
        height=page.rect.height,
        rotation=page.rotation,
        render_width=pix.width,
        render_height=pix.height,
        image_id=image,
        method=method,
        language=page_language,
        status="extracted",
    )
    records = [
        dict(id=str(uuid4()), org_id=oid, page_id=pg["id"],
             kind="text" if text else "image", bbox=box, reading_order=i,
             text=text, language=page_language, confidence=confidence)
        for i, (box, text, confidence) in enumerate(ordered)
    ]
    if records:
        c.execute(blocks.insert(), records)


class PageBatch:
    """One transaction per page, with dependent rows inserted in FK order."""

    def __init__(self):
        self.records = defaultdict(list)
        self.kinds = defaultdict(list)
        self.pending = {}
        self.identities = []
        self.crops = {}

    def insert(self, c, table, **values):
        key = str(uuid4())
        row = dict(id=key, **values)
        self.records[table].append(row)
        self.pending[key] = row
        return key

    def update(self, c, table, key, **values):
        self.pending[key].update(values)

    def flush(self, c):
        # Write independent rows before serializing company matching.
        for table in (blocks, runs, articles, paragraphs, links):
            if self.records[table]:
                c.execute(table.insert(), self.records[table])
        if self.crops:
            ids = storage.put_crops(c, self.records[ads][0]["org_id"], self.crops)
            for row in self.records[ads]:
                row["crop_id"] = ids[row["crop_id"]]
        if self.identities:
            from .ingest import lock_org
            oid = self.records[ads][0]["org_id"]
            names = {name for name, _ in self.identities if name}
            by_name = defaultdict(list)
            if names:
                lock_org(c, oid)
                for company in rows(c, companies, companies.c.org_id == oid,
                                    companies.c.status != "merged", companies.c.normalized_name.in_(names)):
                    by_name[company["normalized_name"]].append(company)
            for name, resolve in self.identities:
                previous = len(self.records[companies])
                resolve(by_name[name])
                if len(self.records[companies]) > previous:
                    by_name[name].append(self.records[companies][-1])
        for table in (companies, ads, matches, contacts, evidence, reviews):
            # Optional profile fields vary across rows. SQLAlchemy executemany
            # uses the keys of the first row, so group identical shapes.
            shapes = defaultdict(list)
            for row in self.records[table]:
                shapes[tuple(row)].append(row)
            for group in shapes.values():
                c.execute(table.insert(), group)
        for kind, ids in self.kinds.items():
            c.execute(blocks.update().where(blocks.c.id.in_(ids)).values(kind=kind))


def save_finding(c, paper, pg, rs, f, run, bbox_override=None, page_image=None, page_batch=None):
    oid = pg["org_id"]
    rs = sorted(rs, key=lambda r: r.get("reading_order", 0))
    txt = "\n".join((r.get("text") or "") for r in rs)
    common = dict(
        org_id=oid,
        paper_id=paper["id"],
        page_id=pg["id"],
        headline=f.headline,
        language=rs[0].get("language") or language(txt),
        confidence=f.confidence,
        status="needs_review" if f.confidence < 0.85 else "extracted",
    )
    insert = page_batch.insert if page_batch else add
    if f.category == "advertisement":
        from .ingest import lock_org

        if not page_batch:
            lock_org(c, oid)
        primary = rs[0] if rs else {}
        detection_source = primary.get("candidate_source") or (
            "yolo_ad"
            if "yolo_advertisement" in (primary.get("visual_signals") or [])
            else "heuristic"
        )
        primary_cls_conf = primary.get("classification_confidence")
        if primary_cls_conf is None and primary.get("visual_score") and detection_source == "yolo_ad":
            primary_cls_conf = primary.get("visual_score")
        if bbox_override and len(bbox_override) == 4:
            x, y, right, bottom = map(float, bbox_override)
        else:
            boxes = [r["bbox"] for r in rs]
            x, y = min(b[0] for b in boxes), min(b[1] for b in boxes)
            right, bottom = max(b[2] for b in boxes), max(b[3] for b in boxes)
        w, h = right - x, bottom - y
        img = page_image or Image.open(
            BytesIO(storage.read(one(c, assets, assets.c.id == pg["image_id"])))
        )
        # Keep crops tight to the advertisement panel, not surrounding columns.
        refined = bbox_override if primary.get("panel_text") else ad_candidates.refine_bbox_to_content(
            img,
            {"width": pg["width"], "height": pg["height"]},
            [x, y, right, bottom],
        )
        x, y, right, bottom = map(float, refined)
        w, h = right - x, bottom - y
        sx, sy = img.width / pg["width"], img.height / pg["height"]
        crop = img.crop(
            (
                int(x * sx),
                int(y * sy),
                max(int(right * sx), int(x * sx) + 1),
                max(int(bottom * sy), int(y * sy) + 1),
            )
        )
        out = BytesIO()
        crop.save(out, format="PNG")
        crop_bytes = out.getvalue()
        # Re-OCR the advertisement crop so page masthead / neighbor columns
        # are not copied from overlapping page-level text blocks.
        scoped_fallback = ad_ocr.text_from_blocks_inside_bbox(rs, [x, y, right, bottom])
        # Only use evidence from this upload and this exact crop.
        if primary.get("panel_text"):
            scoped_fallback = primary["text"]
        elif page_batch:
            inside = ad_candidates.collect_text_for_box([x, y, right, bottom], page_batch.sources, min_overlap=.90)
            if inside:
                scoped_fallback = inside
        native_text = primary.get("panel_text") or usable_text(scoped_fallback) and (
            pg.get("method") == "native" or (page_batch and pg.get("method") == "ocr"
            and (primary.get("kind") == "text" or len(scoped_fallback.splitlines()) >= 2)))
        if native_text and current() is not None:
            current()["crop_ocr_avoided"] = current().get("crop_ocr_avoided", 0) + 1
        with measure("ad_crop_ocr_seconds"):
            ocr = ad_ocr.ocr_advertisement_crop(None if native_text else crop)
        # Imprint / RNI panels are mostly "noise" lines by design — keep block text.
        imprint_text = ""
        if any(r.get("candidate_source") == "imprint_box" for r in rs):
            imprint_text = "\n".join((r.get("text") or "").strip() for r in rs).strip()
        ocr_raw = ocr["ocr_raw"] or scoped_fallback or imprint_text
        ocr_clean = (
            ocr["ocr_clean"]
            or ad_ocr.clean_hindi_spacing(scoped_fallback)
            or imprint_text
        )
        if pg.get("method") == "native" and scoped_fallback and primary.get("kind") == "text":
            ocr_clean = scoped_fallback
        txt = ocr_clean or ocr_raw or scoped_fallback or imprint_text
        enriched = ad_intelligence.enrich_advertisement(
            txt, w, h, crop_image=crop, page=pg, finding=f
        )
        pos = lambda v, names: names[min(2, max(0, int(v * 3)))]
        placement = (
            pos((y + h / 2) / pg["height"], ["top", "middle", "bottom"])
            + "-"
            + pos((x + w / 2) / pg["width"], ["left", "center", "right"])
        )
        advertiser = enriched["advertiser"] or f.advertiser
        common = dict(
            common,
            language=language(txt),
            headline=(txt.splitlines()[0] if txt.strip() else f.headline)[:180],
        )
        if page_batch:
            crop_id = str(uuid4())
            page_batch.crops[crop_id] = crop_bytes
        else:
            crop_id = storage.put(c, oid, crop_bytes, "image/png")
        eid = insert(
            c,
            ads,
            **common,
            advertiser=advertiser,
            advertiser_raw=enriched["advertiser_raw"] or advertiser,
            client_name_normalized=enriched["client_name_normalized"],
            ad_type=enriched["ad_type"] or f.ad_type,
            brand=f.brand,
            product=f.product,
            offer=f.offer,
            call_to_action=f.call_to_action,
            section=f.section,
            primary_category=enriched["primary_category"],
            sub_category=enriched["sub_category"],
            color_mode=enriched["color_mode"],
            text=txt,
            ocr_raw=ocr_raw,
            ocr_clean=ocr_clean,
            ocr_lines=ocr.get("ocr_lines") or [],
            ocr_confidence=ocr.get("ocr_confidence"),
            placement=placement,
            bbox=[x, y, right, bottom],
            width=w,
            height=h,
            area=w * h,
            width_cm=enriched["width_cm"],
            height_cm=enriched["height_cm"],
            area_sq_cm=enriched["area_sq_cm"],
            ad_size_display=enriched["ad_size_display"],
            actual_ad_size=enriched["actual_ad_size"],
            dimension_source=enriched["dimension_source"],
            dimension_confidence=enriched["dimension_confidence"],
            unit=enriched["unit"],
            page_share=100 * w * h / (pg["width"] * pg["height"]),
            classification_confidence=(
                primary_cls_conf
                if primary_cls_conf is not None
                else enriched["classification_confidence"]
            ),
            company_match_confidence=enriched["company_match_confidence"],
            detection_source=detection_source,
            crop_id=crop_id,
        )
        norm = enriched["client_name_normalized"] or " ".join(
            (advertiser or "").casefold().split()
        )
        update = page_batch.update if page_batch else change

        def resolve(candidates):
            cid = None
            plausible = []
            for candidate in candidates:
                known = {
                    (v["kind"], v["value"].casefold())
                    for v in rows(c, contacts, contacts.c.company_id == candidate["id"])
                    if v["kind"] in ("phone", "email", "website")
                } if f.contacts else set()
                if page_batch and f.contacts:
                    known.update((v["kind"], v["value"].casefold()) for v in page_batch.records[contacts]
                                 if v["company_id"] == candidate["id"])
                matched = sorted({v.kind for v in f.contacts if (v.kind, v.value.casefold()) in known})
                match_id = insert(
                    c,
                    matches,
                    org_id=oid,
                    ad_id=eid,
                    company_id=candidate["id"],
                    score=1 if matched else 0.5,
                    signals=["name", *matched],
                    status="candidate",
                )
                if matched:
                    plausible.append({"id": match_id, "company_id": candidate["id"]})
            if len(plausible) == 1:
                cid = plausible[0]["company_id"]
                update(c, matches, plausible[0]["id"], status="linked")
            elif norm and advertiser and enriched["company_match_confidence"] >= 0.62:
                profile = {
                    v.kind: v.value for v in f.contacts if v.kind in ("website", "city", "state", "country")
                }
                cid = insert(
                    c,
                    companies,
                    org_id=oid,
                    name=advertiser,
                    normalized_name=norm,
                    industry=f.industry or enriched["primary_category"],
                    status="extracted",
                    **profile
                )
            if cid:
                update(
                    c,
                    ads,
                    eid,
                    company_id=cid,
                    company_match_confidence=max(
                        enriched["company_match_confidence"], 0.85 if plausible else 0.7
                    ),
                )
            else:
                insert(
                    c,
                    reviews,
                    org_id=oid,
                    entity_type="advertisement",
                    entity_id=eid,
                    reason="Confirm advertiser identity",
                    status="needs_review",
                )
            if cid and advertiser:
                for r in rs:
                    if advertiser in r["text"]:
                        insert(
                            c,
                            evidence,
                            org_id=oid,
                            entity_id=cid,
                            field="name",
                            quote=advertiser,
                            block_id=r["id"],
                            run_id=run,
                        )
            for v in f.contacts:
                contact = insert(
                    c,
                    contacts,
                    org_id=oid,
                    company_id=cid,
                    ad_id=eid,
                    kind=v.kind,
                    value=v.value,
                    status="extracted",
                )
                for r in rs:
                    if v.value in r["text"]:
                        insert(
                            c,
                            evidence,
                            org_id=oid,
                            entity_id=contact,
                            field=v.kind,
                            quote=v.value,
                            block_id=r["id"],
                            run_id=run,
                        )

        if page_batch:
            page_batch.identities.append((norm, resolve))
        else:
            resolve(rows(c, companies, companies.c.org_id == oid, companies.c.status != "merged",
                         companies.c.normalized_name == norm) if norm else [])
        kind = "advertisement"
    else:
        eid = insert(
            c,
            articles,
            **common,
            category=f.category,
            subcategory=f.subcategory,
            section=f.section,
            summary=f.summary,
            score=f.score,
            reason=f.reason
        )
        for i, r in enumerate(rs, 1):
            para = insert(c, paragraphs, org_id=oid, article_id=eid, number=i, text=r["text"])
            insert(c, links, org_id=oid, paragraph_id=para, block_id=r["id"])
        kind = "article"
    for r in rs:
        if page_batch:
            page_batch.kinds[f.category].append(r["id"])
        else:
            change(c, blocks, r["id"], kind=f.category)
        insert(
            c,
            evidence,
            org_id=oid,
            entity_id=eid,
            field="source",
            quote=r["text"],
            block_id=r["id"],
            run_id=run,
        )
    if common["status"] == "needs_review":
        insert(
            c,
            reviews,
            org_id=oid,
            entity_type=kind,
            entity_id=eid,
            reason="Low confidence",
            status="needs_review",
        )
    return eid


def _existing_ad_boxes(c, page_id):
    return [row["bbox"] for row in rows(c, ads, ads.c.page_id == page_id,
                                       ads.c.status != "deleted") if row.get("bbox")]


def _synthetic_block(candidate, reading_order):
    return {
        "id": None,
        "text": candidate.get("text") or "",
        "bbox": candidate["bbox"],
        "kind": candidate.get("kind") or "image",
        "confidence": candidate.get("visual_score"),
        "reading_order": reading_order,
        "visual_score": candidate.get("visual_score", 0),
        "visual_signals": candidate.get("visual_signals") or [],
        "candidate_source": candidate.get("candidate_source"),
        "panel_text": candidate.get("panel_text", False),
    }


def _original_title(c, paper, pg, box):
    if not paper.get("asset_id"):
        return ""
    asset = one(c, assets, assets.c.id == paper["asset_id"])
    try:
        with fitz.open(stream=storage.read(asset), filetype="pdf") as pdf:
            page = pdf[pg["number"]-1]
            for info in page.get_image_info(xrefs=True):
                rect = (fitz.Rect(info["bbox"]) * page.rotation_matrix) & page.rect
                if not info["xref"] or ad_candidates._iou(box, list(rect)) < .98:
                    continue
                if info["width"] * info["height"] > 16000000:
                    continue
                with Image.open(BytesIO(pdf.extract_image(info["xref"])["image"])) as original:
                    return ad_ocr.colored_title(original)
    except (OSError, RuntimeError, ValueError):
        logger.warning("Could not read original ad title", exc_info=True)
    return ""


def _panel_ads(c, paper, pg, image, blocks_on_page, meta):
    """Prefer PDF image boundaries and printed frames over overlapping grid crops."""
    images = [b["bbox"] for b in blocks_on_page if b["kind"] == "image" and b.get("bbox")]
    proposals = [(box, "visual_image") for box in images]
    if pg.get("method") == "ocr" and any(b.get("confidence") is not None for b in blocks_on_page):
        # Newspaper reading order follows columns. Display typography instead
        # puts the number, percent sign and offer on adjacent visual lines.
        lines = sorted((b for b in blocks_on_page if b.get("text") and b.get("bbox")),
                       key=lambda b: (b["bbox"][1], b["bbox"][0]))
        def display_copy(box):
            text = ad_candidates.collect_text_for_box(box, lines)
            # Superscript % signs can sort before the large digits, including
            # inside a merged OCR block. Only repair explicit discount copy.
            return re.sub(r"(?im)^%[ \t]*\n(\d{1,3})(?=\s*(?:तक|छूट|off\b))", r"\1%", text)

        for box, cover in ad_candidates.scan_display_boxes(image, meta):
            text = display_copy(box)
            if not ad_decision.OFFER.search(text) or not ad_master.match(text):
                continue
            if not cover and not ad_decision.DIRECT_CONTACT.search(text):
                # Include a flush dealer strip only if it supplies the missing
                # contact details. Never take the next column or article.
                bottom = box[3] + min(.022 * meta["height"], .18 * (box[3] - box[1]))
                footer = [b for b in lines if box[3] <= b["bbox"][3] <= bottom
                          and box[0] <= b["bbox"][0] and b["bbox"][2] <= box[2]]
                if footer and ad_decision.DIRECT_CONTACT.search("\n".join(b["text"] for b in footer)):
                    box = [*box[:3], max(b["bbox"][3] for b in footer)]
                    text = display_copy(box)
            if not ad_decision.DIRECT_CONTACT.search(text):
                continue
            signals = ["printed_frame", "display_offer"]
            if not ad_decision.commercial_evidence(text, visual_score=.8, visual_signals=signals):
                continue
            if cover:
                # Keep faint contact lines even when the paper threshold
                # trims them off the bottom of the artwork.
                bottom = max((b["bbox"][3] for b in blocks_on_page if b.get("bbox")
                              and b.get("text") and ad_candidates._containment(b["bbox"], box) >= .85),
                             default=0)
                box = list(ad_candidates.refine_bbox_to_content(image, meta, box))
                box[3] = min(meta["height"], max(box[3], bottom))
            images.append(box)
            yield dict(bbox=box, text=text, kind="image", visual_score=.8, visual_signals=signals,
                       candidate_source="printed_frame", panel_text=True)
    for box in ad_candidates.framed_panels(image, meta):
        if not any(ad_candidates._iou(box, other) > .75 for other in images):
            proposals.append((box, "printed_frame"))
    for box, source in proposals:
        area = (box[2]-box[0]) * (box[3]-box[1])
        if not .004 <= area / (meta["width"] * meta["height"]) <= .85:
            continue
        if source == "printed_frame":
            inside = ad_candidates.collect_text_for_box(box, blocks_on_page)
            if len(inside) > 450 and not ad_decision.commercial_evidence(inside):
                continue
        sx, sy = image.width/meta["width"], image.height/meta["height"]
        bounds = [round(v*s) for v, s in zip(box, (sx, sy, sx, sy))]
        crop = image.crop(bounds)
        # Ordinary news photographs rarely contain substantial white paper.
        sample = crop.resize((64, 64)).convert("L")
        if sum(sample.histogram()[225:]) < 64*64*.12:
            continue
        with measure("ad_crop_ocr_seconds"):
            text = ad_ocr.panel_text(crop)
        if not ad_decision.commercial_evidence(text, visual_score=.8, visual_signals=[source]):
            continue
        if source == "visual_image" and ad_intelligence.extract_client_name(text)[1] < .8:
            title = _original_title(c, paper, pg, box)
            if title and ad_intelligence.extract_client_name(title)[1] >= .8:
                text = title + "\n" + text
        yield dict(bbox=box, text=text, kind="image", visual_score=.8,
                   visual_signals=[source], candidate_source=source, panel_text=True)


def analyze_page(c, paper, pg):
    batch = prepare_page(c, paper, pg, _existing_ad_boxes(c, pg["id"]))
    batch.flush(c)
    change(c, pages, pg["id"], status="completed")


def prepare_page(c, paper, pg, known_ad_boxes, *, ads_only=False):
    """Build the page batch without writes. Rechecks use the stored source regions."""
    with ad_master.using_topics(topic_store.catalog(c, pg["org_id"])):
        return _prepare_page(c, paper, pg, known_ad_boxes, ads_only=ads_only)


def _prepare_page(c, paper, pg, known_ad_boxes, *, ads_only):
    metrics = current()
    if metrics is not None:
        metrics["ad_detection_policy"] = "master-topics-v1"
        metrics["advertisement_count"] = 0
        metrics["news_count"] = 0
        metrics["visual_candidates"] = 0
    ordered = sorted(rows(c, blocks, blocks.c.page_id == pg["id"]), key=lambda b: b["reading_order"])
    page_meta = {"width": pg.get("width"), "height": pg.get("height")}
    if ads_only:
        # The first pass relabels source blocks and adds synthetic ad crops.
        # Neither those crops nor hand-drawn regions are new page evidence.
        ordered = [dict(b, kind="text" if b["text"] else "image") for b in ordered
                   if b["reading_order"] != 9000 and not (
                       b["kind"] in {"advertisement", "other"} and b["reading_order"] >= 1000)]
    page_image = None
    if pg.get("image_id"):
        page_image = Image.open(BytesIO(storage.read(one(c, assets, assets.c.id == pg["image_id"]))))

    # Stage A: split mixed columns, then add high-recall visual candidates.
    # Prefer Institutional YOLO segment→classify when enabled; else heuristics.
    from . import ad_yolo

    # Each region already owns its persisted source ID.
    work_blocks = [dict(block) for block in ordered]
    if metrics is not None:
        metrics["article_segmentation_input_blocks"] = len(ordered)
        metrics["article_segmentation_output_blocks"] = len(work_blocks)
        metrics["article_segmentation_diagnostics"] = article_segmenter.validate_no_transitive_merge(
            work_blocks
        )
    logger.info(
        "Page %s article segmentation: %d source blocks -> %d regions",
        pg.get("number"),
        len(ordered),
        len(work_blocks),
    )
    visual = []
    yolo_used = False
    if page_image is not None and ad_yolo.is_enabled():
        try:
            with measure("yolo_ad_detection_seconds"):
                visual = ad_yolo.detect_advertisements(page_image, page_meta)
            yolo_used = True
            if metrics is not None:
                metrics["yolo_ad_candidates"] = len(visual)
                metrics["yolo_device"] = ad_yolo.detect_device()
        except Exception as exc:
            if metrics is not None:
                metrics["yolo_error"] = str(exc)[:500]
            # Do not invent detections; fall back to heuristic Stage A.
            visual = []
            yolo_used = False
    if page_image is not None and not yolo_used:
        with measure("visual_candidate_seconds"):
            visual = ad_candidates.generate_visual_candidates(page_image, work_blocks, page_meta)
    elif (
        page_image is not None
        and yolo_used
        and (os.getenv("AD_YOLO_MERGE_HEURISTICS") or "0").strip().lower()
        in {"1", "true", "yes", "on"}
    ):
        with measure("visual_candidate_seconds"):
            heuristic = ad_candidates.generate_visual_candidates(page_image, work_blocks, page_meta)
        visual = ad_candidates.dedupe_candidates(list(visual) + list(heuristic))
    if yolo_used:
        visual = ad_candidates.isolate_panels(page_image, visual, work_blocks, page_meta)
        # The detector supplies geometry, not text. Use only words inside the
        # predicted crop, never the neighboring caption or the whole page.
        for cand in visual:
            if not cand.get("text"):
                cand["text"] = ad_candidates.collect_text_for_box(cand["bbox"], work_blocks)
    if metrics is not None:
        metrics["visual_candidates"] = len(visual)
        metrics["ad_detection_backend"] = "yolo" if yolo_used else "heuristic"

    # Prefer visual boxes for ads; text blocks still classified for notices/classifieds.
    if page_image is not None:
        visual = list(_panel_ads(c, paper, pg, page_image, work_blocks, page_meta)) + visual
    regions = []
    for cand in visual:
        item = _synthetic_block(cand, len(regions))
        item["visual_signals"] = [*item["visual_signals"], "page_layout"]
        regions.append(item)
    covered = list(known_ad_boxes)
    for block in work_blocks:
        bbox = block.get("bbox")
        # Keep text available for independent news classification even when
        # an overlapping visual proposal later fails the advertisement gate.
        if bbox and not block.get("text") and any(
            ad_candidates._iou(bbox, cand["bbox"]) >= 0.45
            or ad_candidates._containment(bbox, cand["bbox"]) >= 0.6
            for cand in visual
        ):
            continue
        if page_image is not None and bbox:
            px = ad_candidates._page_to_px(bbox, page_meta, page_image)
            if not block.get("text") and ad_candidates.panel_boxes(page_image, px) != [px]:
                continue  # Never reintroduce the unsplit parent as an ad.
            score, signals = ad_candidates.visual_region_score(page_image, px)
        else:
            score, signals = 0.0, []
        item = dict(block)
        item["visual_score"] = score
        item["visual_signals"] = [*signals, "page_layout"]
        item["reading_order"] = len(regions)
        regions.append(item)

    page_batch = PageBatch()
    page_batch.sources = work_blocks
    run = None
    use_cloud = not ads_only and bool(os.getenv("AI_BASE_URL"))
    batch_size = 20 if use_cloud else 120
    for start in range(0, max(1, len(regions)), batch_size):
        batch = regions[start : start + batch_size]
        payload = [
            {
                "text": b.get("text") or "",
                "bbox": b.get("bbox"),
                "kind": b.get("kind"),
                "confidence": b.get("confidence"),
                "visual_score": b.get("visual_score", 0),
                "visual_signals": b.get("visual_signals") or [],
            }
            for b in batch
        ]
        if use_cloud and page_image is not None:
            import base64

            for b, item in zip(batch, payload):
                # Attach crops for image/visual candidates (including low-OCR creatives).
                if (b.get("kind") == "image" or b.get("visual_score", 0) >= 0.4) and b.get("bbox"):
                    x, y, r, bot = b["bbox"]
                    crop = page_image.crop(
                        (
                            int(x * page_image.width / pg["width"]),
                            int(y * page_image.height / pg["height"]),
                            int(r * page_image.width / pg["width"]),
                            int(bot * page_image.height / pg["height"]),
                        )
                    )
                    crop.thumbnail((768, 768))
                    stream = BytesIO()
                    crop.convert("RGB").save(stream, format="JPEG", quality=70)
                    item["image"] = (
                        "data:image/jpeg;base64," + base64.b64encode(stream.getvalue()).decode()
                    )
        with measure("ai_classification_seconds"):
            classify = intelligence.local_classify if ads_only else intelligence.classify
            findings, provider, model, raw = classify(payload, page=page_meta)
        metrics = current()
        if metrics is not None:
            metrics["classification_batches"] = metrics.get("classification_batches", 0) + 1
            if provider == "cloud":
                metrics["ai_classification_requests"] = metrics.get("ai_classification_requests", 0) + 1
        run = page_batch.insert(
            c,
            runs,
            org_id=pg["org_id"],
            page_id=pg["id"],
            provider=provider,
            model=model,
            schema_version="1",
            raw=raw,
        )
        classified = {index for finding in findings for index in finding.blocks}
        for index, b in enumerate(batch):
            if ads_only or index in classified:
                continue
            if b.get("id") and not (b.get("text") or "").strip() and b.get("visual_score", 0) < 0.28:
                page_batch.kinds["other"].append(b["id"])
            elif b.get("id"):
                page_batch.insert(
                    c,
                    reviews,
                    org_id=pg["org_id"],
                    entity_type="block",
                    entity_id=b["id"],
                    reason="Classification required",
                    status="needs_review",
                )

        for f in findings:
            region_rows = [batch[n] for n in f.blocks]
            primary = region_rows[0]
            # Critical: do not union large editorial text boxes into the ad crop.
            # Use the candidate/visual bbox as the advertisement boundary.
            bbox = primary.get("bbox")
            region = {
                "text": "\n".join((r.get("text") or "") for r in region_rows),
                "bbox": bbox,
                "kind": primary.get("kind"),
                "visual_score": primary.get("visual_score", 0),
                "visual_signals": primary.get("visual_signals") or [],
            }
            f = intelligence.enforce_advertisement_gate(f, region, page=page_meta)

            if f.category != "advertisement":
                if ads_only:
                    continue
                if primary.get("id") and not region["text"].strip():
                    page_batch.kinds["other"].append(primary["id"])
                elif primary.get("id") and f.category in ("regular_news", "important_news", "editorial"):
                    # Persist non-ad findings only for real content blocks.
                    save_finding(c, paper, pg, [primary], f, run, page_image=page_image, page_batch=page_batch)
                    if metrics is not None:
                        metrics["news_count"] += 1
                continue

            # A grid spanning a verified ad and a news photo can inherit the
            # ad's copy. Prefer the tight panel in either direction of overlap.
            if any(ad_decision.boxes_nearly_duplicate(bbox, box) for box in covered):
                continue


            # Persist a dedicated content block for visual-only ads so the viewer can highlight them.
            source_rows = region_rows
            if not primary.get("id"):
                block_id = page_batch.insert(
                    c,
                    blocks,
                    org_id=pg["org_id"],
                    page_id=pg["id"],
                    kind="advertisement",
                    bbox=bbox,
                    reading_order=1000 + len(covered),
                    text=region["text"],
                    language=language(region["text"]),
                    confidence=f.confidence,
                )
                source_rows = [
                    {
                        **primary,
                        "id": block_id,
                        "reading_order": 1000 + len(covered),
                    }
                ]


            ad_id = save_finding(
                c,
                paper,
                pg,
                source_rows,
                f,
                run,
                bbox_override=bbox,
                page_image=page_image,
                page_batch=page_batch,
            )
            covered.append(bbox)
            if metrics is not None:
                metrics["advertisement_count"] += 1

            if f.confidence < 0.7 or "uncertain" in (f.reason or "").casefold() or "needs review" in (
                f.reason or ""
            ).casefold():
                page_batch.insert(
                    c,
                    reviews,
                    org_id=pg["org_id"],
                    entity_type="advertisement",
                    entity_id=ad_id,
                    reason="Uncertain advertisement candidate",
                    status="needs_review",
                )
    return page_batch
