import re
from io import BytesIO
from PIL import Image
import pymupdf as fitz
from langdetect import detect, DetectorFactory, LangDetectException
import os
from functools import lru_cache
from pathlib import Path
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
from . import intelligence, storage

DetectorFactory.seed = 0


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
            native.append((list(box), repair_text(txt), None))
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
            if usable_text("\n".join(line["text"] for line in lines)) and not any(
                corrupted_text(repair_text(line["text"])) for line in lines
            ):
                return [
                    (
                        [
                            line["x0"] - p.bbox[0],
                            line["top"] - p.bbox[1],
                            line["x1"] - p.bbox[0],
                            line["bottom"] - p.bbox[1],
                        ],
                        repair_text(line["text"]),
                        None,
                    )
                    for line in lines
                ], "native"
    # Local bilingual models allow recovery even when Paddle model downloads
    # are unavailable. Full OCR ignores the broken embedded font mapping.
    langs = os.getenv("OCR_LANGS", "eng+hin")
    tessdata = Path(__file__).resolve().parents[1] / "data" / "tessdata"
    if native and not os.getenv("PADDLEOCR_LANG") and all(
        (tessdata / (lang + ".traineddata")).is_file() for lang in langs.split("+")
    ):
        tp = page.get_textpage_ocr(language=langs, tessdata=str(tessdata), full=True,
                                   dpi=max(72, round(72 * pix.width / page.rect.width)))
        recognized = []
        for x, y, r, b, value, _, kind in page.get_text("blocks", textpage=tp):
            if kind == 0 and value.strip():
                box = (fitz.Rect(x, y, r, b) * page.rotation_matrix) & page.rect
                if not box.is_empty:
                    recognized.append((list(box), value.strip(), None))
        if recognized:
            return dedupe_regions(recognized), "ocr"
    return ocr_regions(page, pix), "ocr"


def ocr_regions(page, pix):
    import numpy as np

    img = Image.open(BytesIO(pix.tobytes("png")))
    image = np.asarray(img.convert("RGB"))
    engine = get_paddle_ocr()
    if hasattr(engine, "predict"):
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
        result = engine.ocr(image, cls=False)
        lines = result[0] if result else []
        boxes = [line[0] for line in lines]
        texts = [line[1][0] for line in lines]
        scores = [line[1][1] for line in lines]

    items = []
    sx, sy = page.rect.width / img.width, page.rect.height / img.height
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

    # PaddleOCR's Hindi model also recognizes Latin/English glyphs.  Keep
    # `hi` as the default for mixed Hindi-English newspapers; OCR_LANGS is a
    # compatibility setting used by older deployments (eng+hin -> hi).
    configured = os.getenv("PADDLEOCR_LANG", "").strip().lower()
    if not configured:
        configured = "hi" if "hin" in os.getenv("OCR_LANGS", "eng+hin").lower() else "en"
    options = {
        "lang": configured,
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
    pix = page.get_pixmap(matrix=fitz.Matrix(scale, scale), alpha=False)
    data, method = regions(page, pix)
    for info in page.get_image_info():
        region = (fitz.Rect(info["bbox"]) * page.rotation_matrix) & page.rect
        if region.width < 24 or region.height < 24:
            continue
        if data and region.get_area() > page.rect.get_area() * 0.85:
            continue
        data.append((list(region), "", None))
    ordered = reading_order(data, page.rect.width)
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


def save_finding(c, paper, pg, rs, f, run):
    oid = pg["org_id"]
    rs = sorted(rs, key=lambda r: r["reading_order"])
    txt = "\n".join(r["text"] for r in rs)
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
        boxes = [r["bbox"] for r in rs]
        x, y = min(b[0] for b in boxes), min(b[1] for b in boxes)
        right, bottom = max(b[2] for b in boxes), max(b[3] for b in boxes)
        w, h = right - x, bottom - y
        img = Image.open(BytesIO(storage.read(one(c, assets, assets.c.id == pg["image_id"]))))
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
        pos = lambda v, names: names[min(2, max(0, int(v * 3)))]
        placement = (
            pos((y + h / 2) / pg["height"], ["top", "middle", "bottom"])
            + "-"
            + pos((x + w / 2) / pg["width"], ["left", "center", "right"])
        )
        eid = add(
            c,
            ads,
            **common,
            advertiser=f.advertiser,
            ad_type=f.ad_type,
            brand=f.brand,
            product=f.product,
            offer=f.offer,
            call_to_action=f.call_to_action,
            section=f.section,
            text=txt,
            placement=placement,
            bbox=[x, y, right, bottom],
            width=w,
            height=h,
            area=w * h,
            unit="PDF pt",
            page_share=100 * w * h / (pg["width"] * pg["height"]),
            crop_id=storage.put(c, oid, out.getvalue(), "image/png")
        )
        norm = " ".join((f.advertiser or "").casefold().split())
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
        elif norm and not candidates:
            profile = {
                v.kind: v.value for v in f.contacts if v.kind in ("website", "city", "state", "country")
            }
            cid = add(
                c,
                companies,
                org_id=oid,
                name=f.advertiser,
                normalized_name=norm,
                industry=f.industry,
                status="extracted",
                **profile
            )
        if cid:
            change(c, ads, eid, company_id=cid)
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
        if cid and f.advertiser:
            for r in rs:
                if f.advertiser in r["text"]:
                    add(
                        c,
                        evidence,
                        org_id=oid,
                        entity_id=cid,
                        field="name",
                        quote=f.advertiser,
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


def analyze_page(c, paper, pg):
    ordered = sorted(rows(c, blocks, blocks.c.page_id == pg["id"]), key=lambda b: b["reading_order"])
    for start in range(0, max(1, len(ordered)), 20):
        batch = ordered[start : start + 20]
        payload = [
            {
                "text": b["text"],
                "bbox": b["bbox"],
                "kind": b["kind"],
                "confidence": b["confidence"],
            }
            for b in batch
        ]
        if os.getenv("AI_BASE_URL") and any(b["kind"] == "image" for b in batch):
            import base64

            im = Image.open(BytesIO(storage.read(one(c, assets, assets.c.id == pg["image_id"]))))
            for b, item in zip(batch, payload):
                if b["kind"] == "image":
                    x, y, r, bot = b["bbox"]
                    crop = im.crop(
                        (
                            int(x * im.width / pg["width"]),
                            int(y * im.height / pg["height"]),
                            int(r * im.width / pg["width"]),
                            int(bot * im.height / pg["height"]),
                        )
                    )
                    crop.thumbnail((768, 768))
                    stream = BytesIO()
                    crop.convert("RGB").save(stream, format="JPEG", quality=70)
                    item["image"] = (
                        "data:image/jpeg;base64," + base64.b64encode(stream.getvalue()).decode()
                    )
        findings, provider, model, raw = intelligence.classify(payload)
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
        for index, b in enumerate(batch or [None]):
            if index not in classified:
                add(c, reviews, org_id=pg["org_id"], entity_type="block" if b else "page",
                    entity_id=b["id"] if b else pg["id"],
                    reason="Classification required" if b else "No readable text", status="needs_review")
        for f in findings:
            save_finding(c, paper, pg, [batch[n] for n in f.blocks], f, run)
    change(c, pages, pg["id"], status="completed")
