"""Deterministic advertisement enrichment: client, category, color, dimensions."""

from __future__ import annotations

import re
from io import BytesIO

from PIL import Image, ImageStat

# PDF user space: 1 point = 1/72 inch; 1 inch = 2.54 cm.
PT_TO_CM = 2.54 / 72

PRIMARY_CATEGORIES = [
    "Education",
    "Government / PSU",
    "Banking & Finance",
    "Corporate / Conglomerate",
    "Real Estate",
    "Healthcare",
    "Automotive",
    "Retail",
    "Consumer Goods",
    "Technology",
    "Spiritual / CSR & Tribute",
    "Legal / Insolvency",
    "Recruitment",
    "Entertainment",
    "Public Awareness",
    "Other",
]

MASTHEAD_NOISE = re.compile(
    r"\b(?:financial express|times of india|hindustan times|the hindu|"
    r"indian express|economic times|dainik|navbharat|amar ujala|"
    r"page\s*\d+|epaper|www\.|http)\b",
    re.I,
)

ORG_SUFFIX = (
    r"(?:limited|ltd\.?|llp|pvt\.?\s*ltd\.?|private\s+limited|inc\.?|corp\.?|"
    r"corporation|authority|bank|finance|university|institute|college|"
    r"hospital|foundation|ministry|department|commission|board)"
)

COMPANY_LINE = re.compile(
    rf"^\s*([A-Z][A-Za-z0-9&.,'’\-\s]{{2,80}}?(?:\s+{ORG_SUFFIX})?)\s*$",
    re.M,
)

BOOKING_SIZE = re.compile(
    r"\b(\d{1,3}(?:\.\d+)?)\s*[x×X]\s*(\d{1,3}(?:\.\d+)?)\b"
)

CATEGORY_RULES = [
    (
        "Education",
        "Higher Education / Management Admissions",
        "education",
        re.compile(
            r"\b(?:admission|admissions?|university|institute|mba|b\.?tech|college|"
            r"campus|semester|enrol(?:l)?ment|scholarship)\b|प्रवेश|विश्वविद्यालय|कॉलेज",
            re.I,
        ),
    ),
    (
        "Recruitment",
        "Recruitment / Internship",
        "recruitment",
        re.compile(
            r"\b(?:recruitment|vacanc(?:y|ies)|walk[\s-]?in|hiring|internship|"
            r"job opening|cadre officer|apply online)\b|भर्ती|रिक्ति",
            re.I,
        ),
    ),
    (
        "Legal / Insolvency",
        "Personal Guarantor",
        "public_notice",
        re.compile(
            r"\b(?:insolvency|nclat|nclt|ibc|liquidator|personal guarantor|"
            r"resolution professional)\b",
            re.I,
        ),
    ),
    (
        "Banking & Finance",
        "SARFAESI Demand / NPA Notice",
        "public_notice",
        re.compile(
            r"\b(?:sarfaesi|npa|demand notice|secured creditor|auction notice|"
            r"pledged gold|immovable property auction)\b",
            re.I,
        ),
    ),
    (
        "Banking & Finance",
        "Banking & Finance",
        "display",
        re.compile(
            r"\b(?:bank|finance|loan|emi|interest rate|mutual fund|insurance|"
            r"hdfc|sbi|icici|axis)\b|बैंक|ऋण|बीमा",
            re.I,
        ),
    ),
    (
        "Government / PSU",
        "Tender Notice",
        "tender",
        re.compile(
            r"\b(?:tender|e[\s-]?tender|rfp|expression of interest|psu|"
            r"government of|ministry of|municipal)\b|निविदा|सरकार",
            re.I,
        ),
    ),
    (
        "Government / PSU",
        "Public Announcement",
        "government_notification",
        re.compile(
            r"\b(?:public notice|public announcement|gazette|notification)\b|"
            r"सार्वजनिक\s*सूचना",
            re.I,
        ),
    ),
    (
        "Real Estate",
        "Product Launch",
        "real_estate",
        re.compile(
            r"\b(?:flat|apartment|villa|sq\.?\s*ft|real estate|property|"
            r"housing|plot|builder)\b|फ्लैट|अपार्टमेंट|प्रॉपर्टी",
            re.I,
        ),
    ),
    (
        "Healthcare",
        "Product Launch",
        "display",
        re.compile(
            r"\b(?:hospital|clinic|doctor|surgery|pharma|medical|health)\b|"
            r"अस्पताल|चिकित्सा",
            re.I,
        ),
    ),
    (
        "Automotive",
        "Product Launch",
        "display",
        re.compile(
            r"\b(?:car|bike|vehicle|automobile|dealer|showroom|mileage|ev)\b|"
            r"गाड़ी|वाहन|शोरूम",
            re.I,
        ),
    ),
    (
        "Retail",
        "Product Launch",
        "retail",
        re.compile(
            r"\b(?:sale|discount|offer|mall|store|shop now|buy now|festival offer)\b|"
            r"छूट|ऑफर|बिक्री",
            re.I,
        ),
    ),
    (
        "Technology",
        "Product Launch",
        "display",
        re.compile(
            r"\b(?:software|app|cloud|ai|smartphone|laptop|tech|digital)\b",
            re.I,
        ),
    ),
    (
        "Spiritual / CSR & Tribute",
        "Centenary Celebration",
        "other",
        re.compile(
            r"\b(?:tribute|obituary|condolence|csr|temple|ashram|centenary)\b|"
            r"श्रद्धांजलि|दिवंगत",
            re.I,
        ),
    ),
    (
        "Entertainment",
        "Product Launch",
        "display",
        re.compile(
            r"\b(?:movie|film|cinema|concert|festival|streaming|ott)\b|फिल्म|सिनेमा",
            re.I,
        ),
    ),
]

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
    lines = [line.strip(" .-–—|") for line in text.splitlines() if line.strip()]
    candidates = []
    for line in lines[:8]:
        if len(line) < 3 or len(line) > 90:
            continue
        if MASTHEAD_NOISE.search(line):
            continue
        if re.fullmatch(r"[\d\s.,/:%\-]+", line):
            continue
        if BOOKING_SIZE.fullmatch(line.replace(" ", "")):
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
        # Fall back to first non-noise headline-like token sequence.
        for line in lines[:3]:
            if not MASTHEAD_NOISE.search(line) and 3 <= len(line) <= 80:
                return normalize_client_name(line), 0.45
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
    for primary, sub, ad_type, pattern in CATEGORY_RULES:
        if pattern.search(body):
            return {
                "primary_category": primary,
                "sub_category": sub,
                "ad_type": ad_type,
                "notice_label": AD_TYPE_LABELS.get(ad_type, "Other"),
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
