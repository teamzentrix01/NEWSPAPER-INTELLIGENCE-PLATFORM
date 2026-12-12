import re
from io import BytesIO
from threading import Lock
from PIL import Image
import pymupdf as fitz
from langdetect import detect, DetectorFactory, LangDetectException
import os
from functools import lru_cache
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
    paragraphs,
    reviews,
    rows,
    runs,
)
from . import ad_candidates, ad_decision, ad_intelligence, ad_ocr, intelligence, storage
from .performance import current, measure

DetectorFactory.seed = 0
_ocr_init_lock = Lock()
_ocr_inference_lock = Lock()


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


def regions(page, pix):
    # Convert unrotated PDF text boxes into the displayed page coordinate system.
    native = []
    for x0, y0, x1, y1, txt, *tail in page.get_text("blocks"):
        if tail[-1] != 0 or not txt.strip():
            continue
        box = (fitz.Rect(x0, y0, x1, y1) * page.rotation_matrix) & page.rect
        if not box.is_empty:
            native.append((list(box), txt.strip(), None))
    chars = "".join(t for _, t, _ in native)
    if usable_text(chars) and not any(corrupted_text(t) for _, t, _ in native):
        return native, "native"
    # Try a second native parser before paying the cost of OCR.
    import pdfplumber

    with fitz.open() as single:
        single.insert_pdf(page.parent, from_page=page.number, to_page=page.number)
        with pdfplumber.open(BytesIO(single.tobytes())) as alternate:
            p = alternate.pages[0]
            lines = p.extract_text_lines(return_chars=False)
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


def ocr_regions(page, pix):
    import numpy as np

    # PyMuPDF renders RGB when alpha=False. Feed those pixels directly to
    # PaddleOCR instead of encoding PNG, decoding it with PIL, then converting
    # it to RGB and NumPy for every scanned page.
    rgb = pix if pix.n == 3 else fitz.Pixmap(fitz.csRGB, pix)
    image = np.frombuffer(rgb.samples_mv, dtype=np.uint8).reshape(
        (rgb.height, rgb.width, rgb.n)
    )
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
def get_paddle_ocr():
    from inspect import signature
    from paddleocr import PaddleOCR

    options = {
        "lang": os.getenv("PADDLEOCR_LANG", "hi"),
        "use_doc_orientation_classify": False,
        "use_doc_unwarping": False,
        "use_textline_orientation": False,
        "use_angle_cls": False,
    }
    supported = signature(PaddleOCR).parameters
    return PaddleOCR(**{key: value for key, value in options.items() if key in supported})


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


def extract_page(c, paper, pg, page):
    oid = paper["org_id"]
    # Keep renders/OCR bounded; very large scans otherwise make Tesseract
    # spend most of the job time without improving block classification.
    render_max = int(os.getenv("RENDER_MAX_PX", "2600"))
    scale = min(2.0, render_max / max(page.rect.width, page.rect.height))
    with measure("render_seconds"):
        pix = page.get_pixmap(matrix=fitz.Matrix(scale, scale), alpha=False)
    data, method = regions(page, pix)
    for info in page.get_image_info():
        region = (fitz.Rect(info["bbox"]) * page.rotation_matrix) & page.rect
        if region.width < 24 or region.height < 24:
            continue
        if data and region.get_area() > page.rect.get_area() * 0.85:
            continue
        data.append((list(region), "", None))
    with measure("reading_order_seconds"):
        ordered = reading_order(data, page.rect.width)
    metrics = current()
    if metrics is not None:
        metrics["method"] = method
        metrics["block_count"] = len(ordered)
    txt = "\n".join(t for _, t, _ in ordered)
    page_language = language(txt)
    image = storage.put(c, oid, pix.tobytes("png"), "image/png")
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
    for i, (box, text, confidence) in enumerate(ordered):
        add(
            c,
            blocks,
            org_id=oid,
            page_id=pg["id"],
            kind="text" if text else "image",
            bbox=box,
            reading_order=i,
            text=text,
            language=page_language,
            confidence=confidence,
        )


def save_finding(c, paper, pg, rs, f, run, bbox_override=None, page_image=None):
    oid = pg["org_id"]
    rs = sorted(rs, key=lambda r: r.get("reading_order", 0))
    txt = "\n".join((r.get("text") or "") for r in rs)
    common = dict(
        org_id=oid,
        paper_id=paper["id"],
        page_id=pg["id"],
        headline=f.headline,
        language=language(txt),
        confidence=f.confidence,
        status="needs_review" if f.confidence < 0.85 else "extracted",
    )
    if f.category == "advertisement":
        from .ingest import lock_org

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
        refined = ad_candidates.refine_bbox_to_content(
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
        with measure("ad_crop_ocr_seconds"):
            ocr = ad_ocr.ocr_advertisement_crop(crop)
        scoped_fallback = ad_ocr.text_from_blocks_inside_bbox(rs, [x, y, right, bottom])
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
        eid = add(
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
            crop_id=storage.put(c, oid, crop_bytes, "image/png"),
        )
        norm = enriched["client_name_normalized"] or " ".join(
            (advertiser or "").casefold().split()
        )
        candidates = (
            rows(
                c,
                companies,
                companies.c.org_id == oid,
                companies.c.status != "merged",
                companies.c.normalized_name == norm,
            )
            if norm
            else []
        )
        cid = None
        for candidate in candidates:
            known = {
                (v["kind"], v["value"].casefold())
                for v in rows(c, contacts, contacts.c.company_id == candidate["id"])
                if v["kind"] in ("phone", "email", "website")
            }
            matched = sorted({v.kind for v in f.contacts if (v.kind, v.value.casefold()) in known})
            add(
                c,
                matches,
                org_id=oid,
                ad_id=eid,
                company_id=candidate["id"],
                score=1 if matched else 0.5,
                signals=["name", *matched],
                status="candidate",
            )
        plausible = rows(c, matches, matches.c.ad_id == eid, matches.c.score == 1)
        if len(plausible) == 1:
            cid = plausible[0]["company_id"]
            change(c, matches, plausible[0]["id"], status="linked")
        elif norm and advertiser and enriched["company_match_confidence"] >= 0.62:
            profile = {
                v.kind: v.value for v in f.contacts if v.kind in ("website", "city", "state", "country")
            }
            cid = add(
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
            change(
                c,
                ads,
                eid,
                company_id=cid,
                company_match_confidence=max(
                    enriched["company_match_confidence"], 0.85 if plausible else 0.7
                ),
            )
        else:
            add(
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
                    add(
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
            contact = add(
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
                    add(
                        c,
                        evidence,
                        org_id=oid,
                        entity_id=contact,
                        field=v.kind,
                        quote=v.value,
                        block_id=r["id"],
                        run_id=run,
                    )
        kind = "advertisement"
    else:
        eid = add(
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
            para = add(c, paragraphs, org_id=oid, article_id=eid, number=i, text=r["text"])
            add(c, links, org_id=oid, paragraph_id=para, block_id=r["id"])
        kind = "article"
    for r in rs:
        change(c, blocks, r["id"], kind=f.category)
        add(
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
        add(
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
    return [row["bbox"] for row in rows(c, ads, ads.c.page_id == page_id) if row.get("bbox")]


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
    }


def analyze_page(c, paper, pg):
    metrics = current()
    if metrics is not None:
        metrics["advertisement_count"] = 0
        metrics["news_count"] = 0
        metrics["visual_candidates"] = 0
    ordered = sorted(rows(c, blocks, blocks.c.page_id == pg["id"]), key=lambda b: b["reading_order"])
    page_meta = {"width": pg.get("width"), "height": pg.get("height")}
    known_ad_boxes = _existing_ad_boxes(c, pg["id"])
    page_image = None
    if pg.get("image_id"):
        page_image = Image.open(BytesIO(storage.read(one(c, assets, assets.c.id == pg["image_id"]))))

    # Stage A: split mixed columns, then add high-recall visual candidates.
    # Prefer Institutional YOLO segment→classify when enabled; else heuristics.
    from . import ad_yolo

    work_blocks = []
    for block in ordered:
        work_blocks.extend(ad_candidates.split_large_text_block(block, page_meta))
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
    if metrics is not None:
        metrics["visual_candidates"] = len(visual)
        metrics["ad_detection_backend"] = "yolo" if yolo_used else "heuristic"

    # Prefer visual boxes for ads; text blocks still classified for notices/classifieds.
    regions = []
    for cand in visual:
        regions.append(_synthetic_block(cand, len(regions)))
    covered = list(known_ad_boxes)
    for block in work_blocks:
        bbox = block.get("bbox")
        # Skip text/image blocks already covered by a stronger visual candidate.
        if bbox and any(
            ad_candidates._iou(bbox, cand["bbox"]) >= 0.45
            or ad_candidates._containment(bbox, cand["bbox"]) >= 0.6
            for cand in visual
        ):
            continue
        if page_image is not None and bbox:
            px = ad_candidates._page_to_px(bbox, page_meta, page_image)
            score, signals = ad_candidates.visual_region_score(page_image, px)
        else:
            score, signals = 0.0, []
        item = dict(block)
        item["visual_score"] = score
        item["visual_signals"] = signals
        item["reading_order"] = len(regions)
        regions.append(item)

    run = None
    for start in range(0, max(1, len(regions)), 20):
        batch = regions[start : start + 20]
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
        if os.getenv("AI_BASE_URL") and page_image is not None:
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
            findings, provider, model, raw = intelligence.classify(payload, page=page_meta)
        metrics = current()
        if metrics is not None:
            metrics["classification_batches"] = metrics.get("classification_batches", 0) + 1
            if provider == "cloud":
                metrics["ai_classification_requests"] = metrics.get("ai_classification_requests", 0) + 1
        run = add(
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
            if index in classified:
                continue
            if b.get("id") and not (b.get("text") or "").strip() and b.get("visual_score", 0) < 0.28:
                change(c, blocks, b["id"], kind="other")
            elif b.get("id"):
                add(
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
                if primary.get("id") and not region["text"].strip():
                    change(c, blocks, primary["id"], kind="other")
                elif primary.get("id") and f.category in ("regular_news", "important_news", "editorial"):
                    # Persist non-ad findings only for real content blocks.
                    save_finding(c, paper, pg, [primary], f, run, page_image=page_image)
                    if metrics is not None:
                        metrics["news_count"] += 1
                continue

            if any(ad_decision.boxes_nearly_duplicate(bbox, box) for box in covered):
                if primary.get("id"):
                    change(c, blocks, primary["id"], kind="advertisement")
                continue

            # Fragment gate: only for thin OCR lines without visual support.
            if (
                ad_decision.looks_like_ocr_line_fragment(region["text"], bbox=bbox, page=page_meta)
                and not ad_decision.looks_like_classified_block(region["text"])
                and region.get("visual_score", 0) < 0.4
            ):
                decision = ad_decision.is_advertisement_candidate(
                    region["text"],
                    bbox=bbox,
                    page=page_meta,
                    kind=region["kind"],
                    visual_score=region.get("visual_score", 0),
                    visual_signals=region.get("visual_signals"),
                )
                if not decision["is_advertisement"]:
                    continue

            # Persist a dedicated content block for visual-only ads so the viewer can highlight them.
            source_rows = region_rows
            if not primary.get("id"):
                block_id = add(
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
            else:
                change(c, blocks, primary["id"], kind="advertisement", bbox=bbox)

            ad_id = save_finding(
                c,
                paper,
                pg,
                source_rows,
                f,
                run,
                bbox_override=bbox,
                page_image=page_image,
            )
            covered.append(bbox)
            if metrics is not None:
                metrics["advertisement_count"] += 1

            if f.confidence < 0.7 or "uncertain" in (f.reason or "").casefold() or "needs review" in (
                f.reason or ""
            ).casefold():
                add(
                    c,
                    reviews,
                    org_id=pg["org_id"],
                    entity_type="advertisement",
                    entity_id=ad_id,
                    reason="Uncertain advertisement candidate",
                    status="needs_review",
                )
    change(c, pages, pg["id"], status="completed")
