"""Deterministic advertisement enrichment: client, category, color, dimensions."""

from __future__ import annotations

import re
from io import BytesIO

from PIL import Image, ImageStat

from . import ad_master

# PDF user space: 1 point = 1/72 inch; 1 inch = 2.54 cm.
PT_TO_CM = 2.54 / 72

PRIMARY_CATEGORIES = ad_master.PRIMARY_CATEGORIES

MASTHEAD_NOISE = re.compile(
    r"\b(?:financial express|times of india|hindustan times|the hindu|"
    r"indian express|economic times|dainik|navbharat|amar ujala|"
    r"page\s*\d+|epaper|www\.|http)\b",
    re.I,
)

ORG_SUFFIX = (
    r"(?:limited|ltd\.?|llp|pvt\.?\s*ltd\.?|private\s+limited|inc\.?|corp\.?|"
    r"corporation|authority|bank|finance|university|institute|college|"
    r"school|academy|jewellers|jewelry|motors|salon|restaurant|electronics|travels|clinic|hospital|foundation|ministry|department|commission|board|diagnostic(?:s)?\s+cent(?:re|er)|"
    r"हॉस्पिटल|अस्पताल|डायग्नोस्टिक|क्लिनिक|विद्यालय|महाविद्यालय|ज्वेलर्स|स्कूल|एकेडमी|मोटर्स|ट्रैवल्स|इलेक्ट्रॉनिक्स)"
)

COMPANY_LINE = re.compile(
    rf"^\s*([A-Z][A-Za-z0-9&.,'’\-\s]{{2,80}}?(?:\s+{ORG_SUFFIX})?)\s*$",
    re.M,
)

BOOKING_SIZE = re.compile(
    r"\b(\d{1,3}(?:\.\d+)?)\s*[x×X]\s*(\d{1,3}(?:\.\d+)?)\b"
)

AD_TYPE_LABELS = {
    "display": "Display Ad",
    "classified": "Classified Ad",
    "recruitment": "Recruitment Notice",
    "education": "Display Ad",
    "real_estate": "Display Ad",
    "retail": "Display Ad",
    "public_notice": "Public Notice",
    "tender": "Tender Notice",
    "sale_notice": "Sale Notice",
    "advertorial": "Advertorial",
    "obituary": "Obituary",
    "legal_notice": "Legal Notice",
    "government_notification": "Government Notification",
    "political": "Political Ad",
    "greeting": "Greeting Ad",
    "tribute": "Tribute",
    "matrimonial": "Matrimonial Ad",
    "auction": "Auction Notice",
    "financial_notice": "Financial Notice",
    "lost_found": "Lost & Found Ad",
    "promotional": "Promotional Ad",
    "corporate": "Corporate Ad",
    "other": "Other",
}


def normalize_client_name(name):
    value = re.sub(r"\s+", " ", (name or "").strip(" .-–—|"))
    return value


def client_key(name):
    return " ".join(normalize_client_name(name).casefold().split())


def extract_client_name(text):
    """Best-effort advertiser from OCR/native text without inventing a name."""
    if not text or not text.strip():
        return None, 0.0
    renamed = re.search(r"बदलकर\s+([\u0900-\u0963 ]+(?:\s+[\u0900-\u0963]+){0,3})\s+[A-Z]{2,}", text)
    if renamed and "नाम" in text:
        return normalize_client_name(renamed[1]), .7
    signed = re.search(
        r"^\s*(?:निवेदक|सौजन्य(?: से)?|प्रेषक|आयोजक|जारीकर्ता|issued by|sponsored by|organised by|organized by)"
        r"[ \t:–—-]+([^\n,।|:]{3,70})", text, re.I | re.M,
    )
    if signed and not re.search(r"\d{5}|@|https?://", signed[1]) and sum(c.isalpha() for c in signed[1]) >= 3:
        return normalize_client_name(signed[1]), .85
    lines = [line.strip(" .-–—|") for line in text.splitlines() if line.strip()]
    # A standalone logo matching the printed website is stronger evidence
    # than the names of financing partners or local dealers in the footer.
    for domain in re.findall(r"www\.([a-z0-9-]{4,})\.", text, re.I):
        for line in lines:
            if line.casefold() == domain.casefold():
                return line, .9
    candidates = []
    for line in lines[:16]:
        if len(line) < 3 or len(line) > 90:
            continue
        if MASTHEAD_NOISE.search(line):
            continue
        # Names of landmarks in an address are not the advertiser.
        if re.search(r"\b(?:near|opposite|behind|address|beside)\b|निकट|के पास|के सामने|पता\s*[:.]", line, re.I):
            continue
        if re.fullmatch(r"[\d\s.,/:%\-]+", line):
            continue
        if BOOKING_SIZE.fullmatch(line.replace(" ", "")):
            continue
        if re.fullmatch(r"emergency|public notice|legal notice|tender notice|notice|"
                        r"admissions? open|special offer|call now|apply now|contact us", line, re.I):
            continue
        if re.search(r"\b(?:MBBS|DMRD|MD|BDS|DNB|MDS|Consultant|Radiologist)\b", line, re.I):
            continue
        if sum(c.isalpha() for c in line) < 3:
            continue
        score = 0.55
        if re.search(ORG_SUFFIX, line, re.I):
            score = 0.88
        elif COMPANY_LINE.match(line) and sum(ch.isupper() for ch in line) >= 2:
            score = 0.72
        elif line == line.title() and len(line.split()) <= 8:
            score = 0.62
        if score >= 0.62:
            candidates.append((score, line))
    if not candidates:
        # Never assign a phone, qualification or random OCR fragment as a company.
        return None, 0.0
    candidates.sort(key=lambda item: (-item[0], len(item[1])))
    score, name = candidates[0]
    return normalize_client_name(name), score


def parse_booking_size(text):
    match = BOOKING_SIZE.search(text or "")
    if not match:
        return None
    return f"{match.group(1)} × {match.group(2)}"


def classify_ad_content(text):
    body = text or ""
    topic = ad_master.match(body)
    if topic:
        return {
            "primary_category": topic.primary,
            "sub_category": topic.subcategory,
            "ad_type": topic.ad_type,
            "notice_label": AD_TYPE_LABELS[topic.ad_type],
            "confidence": 0.78,
        }
    words = len(body.split())
    if words and words <= 25:
        return {
            "primary_category": "Other",
            "sub_category": "Classified",
            "ad_type": "classified",
            "notice_label": "Classified Ad",
            "confidence": 0.55,
        }
    return {
        "primary_category": "Other",
        "sub_category": "Unclassified",
        "ad_type": "display",
        "notice_label": "Display Ad",
        "confidence": 0.5,
    }


def classify_color(image_or_bytes):
    try:
        if isinstance(image_or_bytes, (bytes, bytearray)):
            image = Image.open(BytesIO(image_or_bytes)).convert("RGB")
        else:
            image = image_or_bytes.convert("RGB")
        sample = image.copy()
        sample.thumbnail((160, 160))
        hsv = sample.convert("HSV")
        saturation = ImageStat.Stat(hsv).mean[1]
        raw = hsv.get_flattened_data() if hasattr(hsv, "get_flattened_data") else hsv.getdata()
        saturations = [pixel[1] for pixel in raw]
        colorful = sum(1 for value in saturations if value > 55) / max(1, len(saturations))
        if saturation > 30 and colorful > 0.08:
            return "Color", 0.85
        return "Black and White", 0.8
    except (OSError, TypeError, ValueError):
        return None, 0.0


def physical_dimensions(width_pt, height_pt, page=None):
    """Convert PDF-point bbox size to centimeters.

    Uses the standard PDF point (1/72\") conversion. When page MediaBox
    dimensions are present this remains a geometric estimate of printed size,
    not a booking card size.
    """
    width_pt = float(width_pt or 0)
    height_pt = float(height_pt or 0)
    width_cm = round(width_pt * PT_TO_CM, 1)
    height_cm = round(height_pt * PT_TO_CM, 1)
    area = round(width_cm * height_cm, 1)
    source = "pdf_points_estimate"
    confidence = 0.7
    if page and page.get("width") and page.get("height"):
        confidence = 0.78
    display = f"{width_cm:g} × {height_cm:g} / {area:g} sq. cm"
    return {
        "width_cm": width_cm,
        "height_cm": height_cm,
        "area_sq_cm": area,
        "ad_size_display": display,
        "dimension_source": source,
        "dimension_confidence": confidence,
        "unit": "PDF pt",
    }


def enrich_advertisement(text, width_pt, height_pt, crop_image=None, page=None, finding=None):
    client, client_confidence = extract_client_name(text)
    if finding and getattr(finding, "advertiser", None):
        client = normalize_client_name(finding.advertiser)
        client_confidence = max(client_confidence, float(finding.confidence or 0.7))
    taxonomy = classify_ad_content(text)
    if finding and getattr(finding, "ad_type", None):
        taxonomy["ad_type"] = finding.ad_type
        taxonomy["notice_label"] = AD_TYPE_LABELS.get(finding.ad_type, taxonomy["notice_label"])
    if finding and getattr(finding, "industry", None):
        taxonomy["primary_category"] = finding.industry
        taxonomy["confidence"] = max(taxonomy["confidence"], 0.8)
    if finding and getattr(finding, "subcategory", None):
        taxonomy["sub_category"] = finding.subcategory
    dims = physical_dimensions(width_pt, height_pt, page=page)
    color_mode, color_confidence = (None, 0.0)
    if crop_image is not None:
        color_mode, color_confidence = classify_color(crop_image)
    actual = parse_booking_size(text) or f"{dims['width_cm']:g} × {dims['height_cm']:g}"
    return {
        "advertiser": client,
        "advertiser_raw": client,
        "client_name_normalized": client_key(client) if client else None,
        "primary_category": taxonomy["primary_category"],
        "sub_category": taxonomy["sub_category"],
        "ad_type": taxonomy["ad_type"],
        "notice_label": taxonomy["notice_label"],
        "color_mode": color_mode,
        "classification_confidence": round(
            (taxonomy["confidence"] + color_confidence) / (2 if color_confidence else 1), 3
        ),
        "company_match_confidence": round(client_confidence, 3),
        "actual_ad_size": actual,
        **dims,
    }


def notice_label(ad_type, stored=None):
    if stored:
        return stored
    return AD_TYPE_LABELS.get(ad_type or "", "Other" if ad_type else "")
