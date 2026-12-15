"""Conservative multi-signal advertisement vs editorial decision layer."""

from __future__ import annotations

import re

from . import ad_master

# Editorial / news body that should rarely be ads even with phones/offers.
EDITORIAL_NEGATIVE = re.compile(
    r"(?:"
    r"\b(?:said|according to|reported|reports|sources said|"
    r"spokesperson|police said|court observed|"
    r"in an interview|parliament|"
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

# Reject publication imprints even when they include contact details.
IMPRINT_PANEL = re.compile(
    r"(?:"
    r"\bRNI\s*NO\.?\b|\bUPHIN/\d+/\d+\b|"
    r"printed\s+and\s+published|publisher and printer|"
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


# These are independent signals. A topic match, a phone number or a
# photograph by itself is never enough to create an automatic outline.
DIRECT_CONTACT = re.compile(
    r"(?<!\d)(?:\+?91[ -]?)?[6-9]\d{4}[ -]?\d{5}(?!\d)|"
    r"(?<!\d)(?:0\d{2,4}[- ]?\d{6,8}|1800[- ]?\d{3}[- ]?\d{4})(?!\d)|"
    r"\b(?:www\.|https?://)|[\w.+-]+@[\w.-]+\.\w{2,}|"
    r"(?:संपर्क|सम्पर्क|फोन|मोबाइल)\s*[:\-]?\s*\d{6,}", re.I,
)
NEWS_CONTEXT = re.compile(
    r"उन्होंने\s*(?:कहा|बताया)|कहा\s*कि|बताया\s*कि|संवाददाता|सम्पादकीय|पत्रकारों|पुलिस\s*ने|"
    r"रिपोर्टर|सम्पादक|संपादक|प्रदर्शनकारियों|ज्ञापन\s*सौंपा|"
    r"बधाई\s*दी|शुभकामना[एऐ][ंँ]?\s*दी|जायजा\s*लिया|बैठक\s*हुई|आयोजित\s*(?:किया|हुआ)|"
    r"भर्ती\s*(?:करा|किया)|घायल|की\s*मौत|ने\s*(?:दौरा|निरीक्षण|उद्घाटन|आरोप|मांग|दावा)|"
    r"(?:निविदा|नीलामी|भर्ती|चुनाव)\s*(?:में\s*(?:घोटाला|धांधली)|को\s*लेकर)|"
    r"संबोधित\s*करते|सभा\s*को\s*संबोधित|अपील\s*की|खुशी\s*जताई|जताई\s*खुशी|"
    r"\b(?:correspondent|news desk|bureau report|reporter|editor in chief|press conference|press meeting|"
    r"announced|visited|inaugurated|was admitted|was arrested|accused|addressed the|urged voters|"
    r"alleged|congratulated|according to|died|injured)\b", re.I,
)
NOTICE_HEADING = re.compile(
    r"(?:^|\n)\s*(?:आवश्यक\s*सूचना|सार्वजनिक\s*सूचना|आम\s*सूचना|नाम\s*परिवर्तन|"
    r"निविदा\s*सूचना|नीलामी\s*सूचना|शुद्धि\s*पत्र|बेदखली|न्यायालय|गुमशुदगी|"
    r"(?:public|sale|auction|tender|legal|demand|possession|cancellation)\s+notice\b|"
    r"notice inviting|corrigendum|(?:un)?audited financial results|in the court of)", re.I
)
NOTICE_TERMS = re.compile(
    r"\b(?:hereby|undersigned|last date|deadline|invites?|invited|due date|bid submission|"
    r"bids?|emd|tender (?:no|id)|authori[sz]ed officer|secured creditor|notice is given|reserve price|"
    r"quarter ended|year ended|pursuant to|vide affidavit|henceforth|objections? within|"
    r"changed my name|formerly known|hereinafter|shall be known|no longer responsible)\b|"
    r"सूचित\s*(?:किया|करना)|एतद्द्वारा|सर्वसाधारण|अंतिम\s*(?:तिथि|तारीख|दिनांक)|"
    r"आमंत्रित|धरोहर\s*राशि|निविदा\s*(?:संख्या|क्रमांक)|हस्ताक्षरकर्ता|आपत्ति\s*(?:हो|दर्ज)|"
    r"नाम[\s\S]{1,100}?बदलकर|नाम\s*से\s*जाना|शपथ\s*पत्र|की\s*जाती\s*है|समाप्त\s*तिमाही", re.I
)
ACTION = re.compile(
    r"\b(?:(?:buy|book|shop|order|apply|call|register|enrol[l]?|visit|subscribe|donate|join)"
    r"\s+(?:now|online|today|us)|book (?:your |an )?(?:appointment|test drive)|"
    r"contact us|send (?:your )?(?:cv|resume)|admissions? open|"
    r"walk[ -]in interview|we are hiring|whatsapp us|call for (?:details|appointments?))\b|"
    r"(?:संपर्क|सम्पर्क|कॉल|फोन|बुक|आवेदन|पंजीकरण|रजिस्ट्रेशन|दान)\s*करें|"
    r"अभी\s*(?:खरीदें|आएं|पाएं|जुड़ें)|लाभ\s*उठा[एय]|प्रवेश\s*(?:प्रारंभ|शुरू|खुले)|"
    r"दाखिल[ेा]\s*(?:शुरू|जारी)|आज\s*ही\s*(?:आएं|खरीदें|मिलें)|ऑर्डर\s*करें", re.I
)
OFFER = re.compile(
    r"\b(?:special offer|limited time|festival offer|flat \d+|free trial|free consultation|"
    r"starting (?:from|at)|mega sale|clearance sale|discount|buy one get one|cashback|"
    r"no cost emi|zero down payment|free delivery|limited seats|grand opening)\b|"
    r"\d+\s*%\s*(?:off\b|तक|छूट|डिस्काउंट)|(?:₹|Rs\.?)\s*\d+|"
    r"विशेष\s*ऑफर|बंपर\s*छूट|मुफ्त\s*(?:जांच|परामर्श|डिलीवरी)|नि[ः:]?शुल्क|"
    r"फ्री\s*(?:जांच|होम डिलीवरी)|सीमित\s*सीट|आकर्षक\s*(?:छूट|ऑफर)|मात्र\s*₹", re.I
)
BRAND = re.compile(
    r"\b(?:limited|ltd|pvt|llp|inc|authori[sz]ed dealer|showroom|branch|exclusive store|"
    r"distributor|established|since \d{4}|iso certified|our services)\b|"
    r"प्रा\.?\s*लि|लिमिटेड|अधिकृत\s*(?:विक्रेता|डीलर)|हमारी\s*सेवाएं|शाखा|शोरूम", re.I
)
SERVICE_DETAIL = re.compile(
    r"\b(?:mbbs|dmrd|radiologist|consultant|surgeon|advanced dental care|24x7|"
    r"opening hours|appointments?|emergency services|registration open|services available)\b|"
    r"विशेषज्ञ|सर्जन|अपॉइंटमेंट|परामर्श|उपलब्ध|सुविधाएं|इलाज|खुलने\s*का\s*समय|"
    r"\d{1,2}[:.]\d\d\s*[ap]m|24\s*[/×x]\s*7", re.I
)
SIGNED = re.compile(
    r"(?:निवेदक|सौजन्य|शुभेच्छु|प्रेषक|प्रार्थी|आयोजक|प्रायोजक|शोकाकुल|शोक संतप्त|"
    r"समस्त परिवार|सपरिवार|की ओर से|दर्शनाभिलाषी|विनीत|सादर आमंत्रित|सादर निमंत्रण|"
    r"जारीकर्ता|जनहित में जारी|प्रकाशित द्वारा)|"
    r"\b(?:issued by|sponsored by|with best wishes|best compliments|warm regards|"
    r"organised by|organized by|bereaved family|grieving family|published by|cordially invited)\b", re.I
)
GREETING = re.compile(
    r"शुभकामना|हार्दिक\s*बधाई|बहुत\s*बहुत\s*बधाई|हार्दिक\s*स्वागत|अभिनंदन|मुबारक|"
    r"श्रद्धांजलि|सादर नमन|हार्दिक धन्यवाद|आभार|"
    r"\b(?:happy|greetings|congratulations|warm welcome|best wishes|heartfelt tribute)\b", re.I
)
ELECTION_APPEAL = re.compile(
    r"वोट\s*(?:दें|दीजिए|देकर)|मत\s*देकर|विजयी\s*बना|बटन\s*दबाकर|"
    r"\b(?:vote for|cast your vote for|elect your|join our party)\b", re.I
)
CLASSIFIED_INTENT = re.compile(
    r"\b(?:for sale|to let|for rent|for lease|wanted|required|seeking|vacancies|vacancy|"
    r"lost my|missing since|looking for|staff needed|walk[ -]in|send biodata)\b|"
    r"चाहिए|आवश्यकता है|किरा[यए]े?\s*पर|बिकाऊ|बिक्री हेतु|योग्य वर|योग्य वधू|"
    r"खो ग[यई]|गुम हो|मिलने पर|सूचना दें|रिक्त पद|आवेदन आमंत्रित", re.I
)
PAID_LABEL = re.compile(
    r"^\s*(?:advertisement|advertorial|paid feature|sponsored (?:content|feature|article)|"
    r"प्रायोजित (?:लेख|सामग्री)|विज्ञापन आलेख)(?:\s|$|[:|])", re.I)
SCHEDULE = re.compile(
    r"\d{1,2}[-/.]\d{1,2}[-/.]\d{2,4}|दिनांक|स्थान\s*[:\-]|समय\s*[:\-]|"
    r"(?:प्रातः|सायं|बजे)|\b(?:venue|date|time)\s*[:\-]|\d\s*(?:am|pm)\b", re.I)


def _commercial_score(text, visual_score, signals):
    """Return a score and evidence for one bounded region, including text-only classifieds."""
    body = (text or "").strip()
    # Product logos may include "by <brand>". Only allow that form inside
    # a verified display offer, keeping reporter credits and news exclusions.
    if (not body or IMPRINT_PANEL.search(body)
            or (BYLINE.search(body) and ("display_offer" not in signals
                or re.search(r"\b(?:written by|reporter|correspondent)\b", body, re.I)))):
        return 0, "No usable advertising copy"
    topic = ad_master.match(body)
    key = topic.topic_id if topic else None
    ids = topic.topics if topic else frozenset()
    ad_type = topic.ad_type if topic else None
    political = key in ad_master.POLITICAL or ad_type == "political"
    notice = bool(ids & ad_master.NOTICES) or ad_type in {
        "legal_notice", "public_notice", "financial_notice", "auction", "sale_notice", "tender",
    }
    if MASTHEAD.search(body) and 133 not in ids:
        return 0, "Publication masthead"
    if NEWS_CONTEXT.search(body) or EDITORIAL_NEGATIVE.search(body):
        return 0, "News or reported speech"
    if topic and topic.keyword_only:
        return 0, "Only a topic keyword, without supporting copy"
    if len(re.findall(r"[a-zA-Z\u0904-\u0939]", body)) < 6:
        return 0, "OCR fragment"

    words = len(body.split())
    compact = words <= 70
    layout = visual_score >= .45 or bool({"printed_frame", "yolo_advertisement"} & set(signals))
    contact = bool(DIRECT_CONTACT.search(body))
    action = bool(ACTION.search(body))
    offer = bool(OFFER.search(body))
    brand = bool(BRAND.search(body))
    service = bool(SERVICE_DETAIL.search(body))
    signed = bool(SIGNED.search(body))
    heading = bool(NOTICE_HEADING.search(body))
    formal = bool(NOTICE_TERMS.search(body))
    schedule = bool(SCHEDULE.search(body))
    if topic:
        signals.append(f"topic:{key}")
    for present, label in ((layout, "layout"), (contact, "direct_contact"), (action, "call_to_action"),
                           (offer, "promotion"), (brand, "branding"), (service, "service_detail"),
                           (signed, "signature"), (heading, "notice_heading"), (formal, "formal_terms")):
        if present:
            signals.append(label)

    if PAID_LABEL.search(body) and words >= 4:
        return .95, "Explicit paid placement"
    if (heading or notice) and (
        formal or (heading and (contact or schedule or words >= 12))
        or (88 in ids and 87 in ids) or (90 in ids and heading and words >= 5)
    ):
        return .91, "Notice heading or subject with formal terms"
    if (notice or ad_type == "lost_found") and contact and (CLASSIFIED_INTENT.search(body) or signed):
        return .86, "Personal notice with contact"
    # A printed creative can have long OCR (qualifications, hours, addresses).
    # A grid or an editorial column covering part of it has no such boundary.
    bounded = bool({"visual_image", "printed_frame"} & set(signals))
    if bounded and topic and not political and contact and (service or brand or action):
        return .9, "Bounded business panel with contact and service details"
    if not compact and not (action or signed or (offer and bounded)):
        return 0, "Long prose without promotional intent"

    if (political or ids & ad_master.POLITICAL) and ELECTION_APPEAL.search(body) and words >= 4:
        return .9, "Direct election appeal"
    if ad_type in {"greeting", "tribute", "obituary", "political"} or ids & (
        ad_master.GREETINGS | ad_master.MEMORIALS | ad_master.POLITICAL
    ):
        if GREETING.search(body) and (signed or (layout and words >= 5 and "\n" in body)):
            return .88, "Signed or typeset greeting"
        if (ids & ad_master.MEMORIALS or ad_type == "obituary") and (
            signed or (schedule and (layout or contact or "\n" in body))
        ):
            return .9, "Family announcement with signature or service details"
    if political:
        if (signed and (schedule or action or (layout and "\n" in body))) or (
            action and contact and layout and "\n" in body
        ):
            return .87, "Sponsored political announcement"
        return 0, "Political reference without an appeal or sponsor"
    if topic and signed and (schedule or action or contact or (layout and words >= 6)):
        return .87, "Signed invitation or campaign"
    classified = ids & ad_master.CLASSIFIEDS or ad_type in {"classified", "matrimonial", "recruitment"}
    if (classified or not topic) and CLASSIFIED_INTENT.search(body) and (contact or action or formal):
        return .88, "Classified subject and response instructions"
    if ids & {51, 74, 78} and formal and (schedule or contact):
        return .88, "Applications invited with deadline or contact"
    if ids & {124, 126, 129, 130, 131, 132, 138} and schedule and (offer or contact or action):
        return .86, "Advertised event with schedule"
    if action and (contact or offer or topic and (words >= 3 or layout)):
        return .9, "Commercial call to action"
    if topic and offer and (contact or brand or layout or service or len(ids) > 1):
        return .88, "Product or service with promotional offer"
    if topic and contact and compact and (brand or service or bounded or
            ("\n" in body and words >= 4) or re.search(r"\b(?:call|contact|whatsapp)\b|संपर्क|सम्पर्क", body, re.I)):
        return .86, "Business listing with direct contact"
    if topic and layout and service and compact and "\n" in body:
        return .81, "Service panel with descriptive copy"
    if not topic and action and words >= 4 and re.search(r"\b(?:buy|book|shop|order) now\b", body, re.I):
        return .83, "Direct purchase invitation"
    return 0, "Insufficient commercial evidence"


def commercial_evidence(text, *, visual_score=0, visual_signals=None):
    return bool(_commercial_score(text, visual_score, list(visual_signals or ()))[0])


def score_advertisement(text, *, bbox=None, page=None, kind=None, visual_score=0.0, visual_signals=None):
    signals = list(visual_signals or ())
    visual_score = float(visual_score or 0)
    # Isolated visual proposals can be passed to crop OCR. Final classification
    # always supplies the page context, including for external model results.
    if not page and "page_layout" not in signals and kind == "image" and visual_score >= .35:
        if not text or IMPRINT_PANEL.search(text):
            return "advertisement", .55, "Visual proposal awaiting crop verification", signals
    score, reason = _commercial_score(text, visual_score, signals)
    if not score:
        return "editorial", .8, reason, signals
    if (looks_like_ocr_line_fragment(text, bbox, page)
            and not {"layout", "direct_contact", "call_to_action", "formal_terms", "signature", "promotion"} & set(signals)
            and not ELECTION_APPEAL.search(text) and not PAID_LABEL.search(text)
            and not NOTICE_HEADING.search(text)):
        return "editorial", .75, "Isolated text fragment", signals
    if "display_offer" not in signals and looks_like_merged_editorial_region(text, bbox, page, signals):
        return "editorial", .8, "Merged editorial columns", signals
    return "advertisement", score, reason, signals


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

    Apply this to both heuristic and model-proposed regions.
    """
    body = (text or "").strip()
    if not body or not bbox or not page or not page.get("width"):
        return False
    if NOTICE_HEADING.search(body) or NOTICE_TERMS.search(body) or PAID_LABEL.search(body):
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
        boxes = [regions[i]["bbox"] for i in finding.blocks
                 if 0 <= i < len(regions) and regions[i].get("bbox")]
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
