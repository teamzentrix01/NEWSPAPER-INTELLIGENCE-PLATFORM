"""Conservative multi-signal advertisement vs editorial decision layer."""

from __future__ import annotations

import re

# Explicit paid / promotional cues (strong alone when layout is plausible).
EXPLICIT_AD = re.compile(
    r"(?:"
    r"^\s*(?:advertisement|advertorial|sponsored(?:\s+content)?|विज्ञापन)\b"
    r"|\b(?:buy now|book now|shop now|order now|apply now|apply online|"
    r"call now|whatsapp(?:\s+us)?|free trial|limited period offer|"
    r"special offer|festival offer|hurry(?:\s+up)?|"
    r"admissions?\s+open|enrol(?:l)?ments?\s+open|"
    r"walk[\s-]?in\s+interview|vacancies?\s+(?:available|open)|"
    r"tender\s+notice|e[\s-]?tender|expression of interest|"
    r"public notice|sale notice|auction notice|"
    r"sarfaesi|demand notice|npa|immovable property auction|"
    r"pledged gold auction|personal guarantor|"
    r"for sale|to let|wanted)\b"
    r"|अभी\s*(?:खरीदें|बुक\s*करें)|विशेष\s*ऑफर|प्रवेश\s*प्रारंभ|"
    r"बिक्री\s*के\s*लिए|निविदा|सार्वजनिक\s*सूचना"
    r")",
    re.I,
)

PROMOTION = re.compile(
    r"\b(?:discount|offer|emi|loan|insurance|showroom|dealer|launch|"
    r"inauguration|brochure|prospectus|internship|"
    r"recruitment|vacanc(?:y|ies)|admission|mba|b\.?tech|"
    r"flat|apartment|villa|sq\.?\s*ft|plot|"
    r"clinic|hospital|dental|medical|healthcare|doctor)\b|"
    r"छूट|ऑफर|शोरूम|भर्ती|रिक्ति|प्रवेश|फ्लैट|अस्पताल|हॉ?स्पिटल|क्लिनिक|"
    r"ट्रॉ?मा\s*सेंटर|डॉ\.",
    re.I,
)

CONTACT_CTA = re.compile(
    r"(?:"
    r"\b(?:call(?:\s+us)?|contact(?:\s+us)?|whatsapp|sms|email(?:\s+us)?|"
    r"visit(?:\s+us)?|www\.|http|apply|register|send\s+(?:cv|resume))\b"
    r"|संपर्क\s*करें|सम्पर्क\s*करें"
    r"|(?<!\d)(?:\+?91[\s-]*)?[6-9]\d{9}(?!\d)"
    r"|[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}"
    r")",
    re.I,
)

PAID_NOTICE = re.compile(
    r"\b(?:tender|rfp|eoi|sarfaesi|ibc|nclat|nclt|liquidator|"
    r"resolution professional|secured creditor|public announcement|"
    r"gazette|notification|auction)\b|निविदा|नीलामी",
    re.I,
)

BRANDISH = re.compile(
    r"\b(?:limited|ltd\.?|pvt\.?\s*ltd\.?|llp|bank|university|institute|"
    r"college|hospital|authority|corporation|corp\.?)\b",
    re.I,
)

# Editorial / news body that should rarely be ads even with phones/offers.
EDITORIAL_NEGATIVE = re.compile(
    r"(?:"
    r"\b(?:said|according to|reported|reports|sources said|"
    r"minister|spokesperson|police said|court observed|"
    r"in an interview|the government|parliament|"
    r"stock market|sensex|nifty|rupee|crude|"
    r"by our correspondent|op[\s-]?ed|editorial|"
    r"continued on page|see page)\b"
    r"|^\s*(?:new delhi|mumbai|delhi|chennai|kolkata|bengaluru)\s*[—:,-]"
    r")",
    re.I | re.M,
)

MASTHEAD = re.compile(
    r"\b(?:financial express|times of india|hindustan times|the hindu|"
    r"indian express|economic times|epaper|vol\.?\s*\d+|regd\.?\s*no|"
    r"rni\s*no)\b",
    re.I,
)

# Full publication imprint / RNI box (often a paid house notice with phones).
IMPRINT_PANEL = re.compile(
    r"(?:"
    r"\bRNI\s*NO\.?\b|\bUPHIN/\d+/\d+\b|"
    r"printed\s+and\s+published|publisher|printer|"
    r"प्रकाशक|मुद्रक"
    r")",
    re.I,
)

BYLINE = re.compile(
    r"(?:"
    r"^\s*(?:by|written by)\s+[A-Z][a-z]+(?:\s+[A-Z][a-z]+){0,3}\s*$"
    r"|\b(?:staff reporter|special correspondent)\b"
    r")",
    re.I | re.M,
)


def _words(text):
    return [w for w in re.split(r"\s+", (text or "").strip()) if w]


def looks_like_ocr_line_fragment(text, bbox=None, page=None):
    """Single thin OCR lines should not become ads without strong multi-signal proof."""
    words = _words(text)
    if len(words) > 18:
        return False
    if bbox and page and page.get("height"):
        height = max(0.0, float(bbox[3]) - float(bbox[1]))
        if height / float(page["height"]) <= 0.035 and len(words) <= 14:
            return True
    if len(words) <= 8 and text.count("\n") == 0:
        return True
    return False


def looks_like_classified_block(text):
    words = _words(text)
    if not (3 <= len(words) <= 40):
        return False
    return bool(
        CONTACT_CTA.search(text)
        and (
            PROMOTION.search(text)
            or PAID_NOTICE.search(text)
            or re.search(r"\b(?:rs\.?|₹)\s*\d", text, re.I)
            or EXPLICIT_AD.search(text)
        )
    )


def score_advertisement(text, *, bbox=None, page=None, kind=None, visual_score=0.0, visual_signals=None):
    """Return (label, confidence, reason, signals).

    label is one of: advertisement | editorial | uncertain
    """
    body = (text or "").strip()
    signals = list(visual_signals or [])
    visual_score = float(visual_score or 0.0)
    if visual_score >= 0.35:
        signals.append("visual_panel")

    # YOLO Stage-B Advertisement class is authoritative when present.
    if "yolo_advertisement" in signals and visual_score >= 0.45:
        return (
            "advertisement",
            min(0.95, max(0.75, visual_score)),
            "YOLO crop classifier labeled Advertisement",
            signals,
        )

    # Image-heavy / low-OCR creatives: visual evidence can stand alone.
    if not body:
        if visual_score >= 0.42 or (kind == "image" and visual_score >= 0.28):
            return (
                "advertisement",
                min(0.84, 0.55 + visual_score * 0.4),
                "Visual advertisement panel with little/no OCR text",
                signals + ["image_heavy"],
            )
        if kind == "image" and visual_score >= 0.18:
            return (
                "uncertain",
                0.55,
                "Possible visual ad; needs review",
                signals + ["uncertain_image"],
            )
        return "editorial", 0.9, "Empty region without visual ad cues", signals + ["empty"]

    # Short masthead chrome only — full RNI imprint panels are handled below.
    if MASTHEAD.search(body) and len(_words(body)) <= 20 and not CONTACT_CTA.search(body):
        return "editorial", 0.9, "Masthead / publication chrome", signals + ["masthead"]
    if BYLINE.search(body) and len(_words(body)) <= 12:
        return "editorial", 0.85, "Byline", signals + ["byline"]

    editorial = bool(EDITORIAL_NEGATIVE.search(body))
    if editorial:
        signals.append("editorial_language")

    explicit = bool(EXPLICIT_AD.search(body))
    promotion = bool(PROMOTION.search(body))
    contact = bool(CONTACT_CTA.search(body))
    notice = bool(PAID_NOTICE.search(body))
    brand = bool(BRANDISH.search(body))
    imprint = bool(IMPRINT_PANEL.search(body))
    if explicit:
        signals.append("explicit_ad_language")
    if promotion:
        signals.append("promotional_language")
    if contact:
        signals.append("contact_or_cta")
    if notice:
        signals.append("paid_notice")
    if brand:
        signals.append("org_branding")
    if imprint:
        signals.append("imprint_panel")

    fragment = looks_like_ocr_line_fragment(body, bbox=bbox, page=page)
    classified = looks_like_classified_block(body)
    if classified:
        signals.append("classified_pattern")

    # Compact RNI / publisher imprint with contact is its own notice panel.
    if imprint and contact and not editorial and len(_words(body)) <= 120:
        if visual_score >= 0.35 or len(_words(body)) >= 18:
            return (
                "advertisement",
                0.78,
                "Publication imprint / RNI notice panel",
                signals,
            )

    # Hard negatives: journalistic prose that only happens to mention hospitals/phones.
    if editorial and not explicit and not notice and visual_score < 0.5:
        return (
            "editorial",
            0.8,
            "Editorial/news language with incidental commercial tokens",
            signals,
        )

    # Phone / offer / company alone is never enough — unless strong visual panel.
    if contact and not (explicit or notice or (promotion and brand) or classified):
        if visual_score >= 0.45:
            return (
                "advertisement",
                0.72,
                "Contact details on a strong visual advertisement panel",
                signals,
            )
        if not (promotion and contact and len(_words(body)) <= 45 and not editorial):
            return (
                "editorial",
                0.75,
                "Contact details without paid-ad supporting evidence",
                signals,
            )

    if promotion and not (explicit or notice or contact or classified) and visual_score < 0.4:
        return (
            "editorial",
            0.72,
            "Promotional word without call-to-action or paid-notice evidence",
            signals,
        )

    if fragment and not (
        explicit or notice or classified or (promotion and contact and brand) or visual_score >= 0.45
    ):
        return (
            "editorial",
            0.7,
            "OCR line fragment lacks multi-signal advertisement evidence",
            signals + ["ocr_line_fragment"],
        )

    # Positive paths.
    if explicit and not editorial:
        return "advertisement", 0.9, "Explicit advertisement / paid-notice language", signals
    if explicit and editorial and (contact or notice):
        return "advertisement", 0.78, "Explicit ad cue outweighs weak editorial tokens", signals
    if notice and (contact or brand or explicit or "section" in body.casefold()):
        return "advertisement", 0.86, "Paid public/tender/auction notice", signals
    if notice and len(_words(body)) >= 12:
        return "advertisement", 0.8, "Structured paid notice", signals
    if classified:
        return "advertisement", 0.82, "Compact classified advertisement pattern", signals
    if promotion and contact and brand and not editorial:
        return "advertisement", 0.8, "Promotion + contact + organization branding", signals
    if promotion and contact and not editorial and len(_words(body)) <= 60:
        return "advertisement", 0.74, "Promotion with commercial call-to-action", signals
    if visual_score >= 0.5 and (promotion or brand or contact or len(_words(body)) <= 40):
        return (
            "advertisement",
            min(0.82, 0.55 + visual_score * 0.35),
            "Visual creative with supporting branding/promo text",
            signals,
        )
    if visual_score >= 0.55 and not editorial:
        return (
            "uncertain",
            0.6,
            "Strong visual panel with ambiguous text; needs review",
            signals,
        )

    return "editorial", 0.65, "Insufficient advertisement evidence", signals


def is_advertisement_candidate(text, *, bbox=None, page=None, kind=None, visual_score=0.0, visual_signals=None):
    label, confidence, reason, signals = score_advertisement(
        text,
        bbox=bbox,
        page=page,
        kind=kind,
        visual_score=visual_score,
        visual_signals=visual_signals,
    )
    return {
        "label": label,
        "is_advertisement": label == "advertisement",
        "uncertain": label == "uncertain",
        "confidence": confidence,
        "reason": reason,
        "signals": signals,
    }


def looks_like_merged_editorial_region(text, bbox=None, page=None, visual_signals=None):
    """Detect a wide prose region that likely swallowed adjacent articles.

    This is a final safety gate, after candidate generation. It deliberately
    does not reject YOLO-confirmed crops or compact paid notices; it targets
    broad visual panels whose OCR contains several ordinary news lines.
    """
    body = (text or "").strip()
    if not body or not bbox or not page or not page.get("width"):
        return False
    signals = set(visual_signals or [])
    if "yolo_advertisement" in signals:
        return False
    words = [word for word in re.split(r"\s+", body) if word]
    width_fraction = (float(bbox[2]) - float(bbox[0])) / max(1.0, float(page["width"]))
    if width_fraction < 0.70 or len(words) < 30 or body.count("\n") < 3:
        return False
    # Explicit paid notices remain eligible for the normal classifier.
    if re.search(r"\b(?:advertisement|classified|tender|auction|sale notice|public notice)\b", body, re.I):
        return False
    return True


def boxes_nearly_duplicate(a, b, iou_threshold=0.7):
    if not a or not b or len(a) != 4 or len(b) != 4:
        return False
    ax0, ay0, ax1, ay1 = map(float, a)
    bx0, by0, bx1, by1 = map(float, b)
    inter_w = max(0.0, min(ax1, bx1) - max(ax0, bx0))
    inter_h = max(0.0, min(ay1, by1) - max(ay0, by0))
    inter = inter_w * inter_h
    if inter <= 0:
        return False
    area_a = max(1.0, (ax1 - ax0) * (ay1 - ay0))
    area_b = max(1.0, (bx1 - bx0) * (by1 - by0))
    return inter / min(area_a, area_b) >= iou_threshold


def filter_duplicate_ad_findings(findings, regions):
    """Drop later advertisement findings that duplicate an earlier ad box."""
    kept = []
    ad_boxes = []
    for finding in findings:
        if finding.category != "advertisement":
            kept.append(finding)
            continue
        boxes = [regions[i].get("bbox") for i in finding.blocks if i < len(regions)]
        if not boxes:
            kept.append(finding)
            continue
        xs0 = min(b[0] for b in boxes)
        ys0 = min(b[1] for b in boxes)
        xs1 = max(b[2] for b in boxes)
        ys1 = max(b[3] for b in boxes)
        box = [xs0, ys0, xs1, ys1]
        if any(boxes_nearly_duplicate(box, previous) for previous in ad_boxes):
            # Downgrade duplicate ad proposal to news to avoid duplicate records.
            kept.append(
                finding.model_copy(
                    update={
                        "category": "regular_news",
                        "reason": "Duplicate advertisement region suppressed",
                        "advertiser": None,
                        "ad_type": None,
                        "confidence": min(finding.confidence, 0.55),
                    }
                )
            )
            continue
        ad_boxes.append(box)
        kept.append(finding)
    return kept
