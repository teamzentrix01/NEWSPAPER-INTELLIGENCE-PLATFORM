"""Hindi and English newspaper ad topics shared by detection and enrichment."""

import json
import re
import unicodedata
from collections import defaultdict
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path


TOPICS = json.loads(Path(__file__).with_name("ad_topics.json").read_text(encoding="utf-8"))
BY_ID = {t["id"]: t for t in TOPICS}
PRIMARY_CATEGORIES = list(dict.fromkeys(t["primary"] for t in TOPICS))

# The same words can describe the seller, the product, or a formal notice.
# Prefer the purpose of a notice over the organization issuing it.
PUBLIC_BODIES = {68, 69, 70, 74, 75, 76, 78, 79, 82}
POLITICAL = set(range(104, 112))
GREETINGS = set(range(116, 124))
NOTICES = set(range(83, 104)) | {63, 64, 65, 66, 67, 75, 76}
CLASSIFIEDS = set(range(50, 63))
MEMORIALS = set(range(112, 116))
_GENERIC = {22, 83, 118, 119, 121, 135, 136, 137, 139, 140, 143}
_POLITICAL_SIGNER = re.compile(
    r"\b(?:mla|mp|councillor|party president|district president|minister|candidate)\b|"
    r"विधायक|सांसद|जिलाध्यक्ष|जिला अध्यक्ष|पार्षद|सभासद|मंत्री जी|प्रदेश अध्यक्ष", re.I)
_NAME_CHANGE = re.compile(r"अपना\s*नाम[\s\S]{1,100}?बदल(?:कर|ा)|नाम\s*परिवर्तन|"
                          r"changed my name|change of name|henceforth known", re.I)


def keyword_tokens(text):
    # Keep Devanagari matras attached, accept nukta variants and hyphenated terms.
    text = unicodedata.normalize("NFC", text.casefold())
    text = text.replace("\u093c", "").replace("\u200d", "").replace("\u200c", "")
    return tuple(re.findall(r"[a-z0-9]+|[\u0900-\u0963\u0966-\u097f]+", text))


def _index(topics):
    index = defaultdict(list)
    for topic in topics:
        for sub, aliases in topic["subcategories"].items():
            for alias in aliases:
                words = keyword_tokens(alias)
                index[words[0]].append((words, topic["id"], sub))
                # Common OCR output joins the words of Hindi headings.
                if len(words) > 1 and "\u0900" <= words[0][0] <= "\u097f":
                    joined = "".join(words)
                    index[joined].append(((joined,), topic["id"], sub))
    return index


_catalog = ContextVar("ad_category_catalog", default=(BY_ID, _index(TOPICS)))


@contextmanager
def using_topics(topics):
    """Keep a consistent catalog across OCR, classification and the register."""
    token = _catalog.set(({t["id"]: t for t in topics}, _index(topics)))
    try:
        yield
    finally:
        _catalog.reset(token)


@dataclass(frozen=True)
class Match:
    topic_id: int | str
    primary: str
    subcategory: str
    ad_type: str
    keyword: str
    topics: frozenset[int | str]
    keyword_only: bool


def _priority(key):
    if key in {100, 101}:
        return 6
    if (key in NOTICES and key != 83) or key in {74, 142}:
        return 5
    if key in CLASSIFIEDS or key in MEMORIALS or key in {105, 130}:
        return 4
    if key in _GENERIC or (key in PUBLIC_BODIES and key != 78):
        return 1
    return 3


def match(text):
    """Look up whole phrases once per token, with stable tie breaking."""
    by_id, index = _catalog.get()
    words = keyword_tokens(text or "")
    hits = {}
    for start, token in enumerate(words):
        for phrase, key, sub in index.get(token, ()):
            if words[start:start + len(phrase)] != phrase:
                continue
            # A specialty outweighs "MBBS" or "doctor" in the same clinic ad.
            specialty = key == 1 and sub != "Hospitals & Clinics"
            custom = by_id[key].get("custom", False)
            rank = (_priority(key), custom and len(phrase) > 1, specialty,
                    len(phrase) if custom else min(len(phrase), 3), custom, -start)
            if key not in hits or rank > hits[key][0]:
                hits[key] = (rank, sub, " ".join(phrase))
    if not hits:
        return None

    ids = frozenset(hits)
    key = max(hits, key=lambda k: hits[k][0])
    if ids & {100, 101}:
        key = 101 if 101 in ids else 100
    elif 65 in ids and _NAME_CHANGE.search(text):
        key = 65
    elif 88 in ids:
        key = 88
    elif ids & PUBLIC_BODIES and ids & {90, 91, 51, 87}:
        key = 75 if ids & {90, 91} else 74 if 51 in ids else 76
    elif 90 in ids:
        key = 90
    elif 105 in ids:
        key = 105
    elif (ids & POLITICAL or _POLITICAL_SIGNER.search(text)) and ids & (GREETINGS | MEMORIALS):
        if ids & MEMORIALS:
            key = 111
        elif 119 in ids:
            key = 108
        elif 118 in ids and not ids & {116, 121, 122}:
            key = 107
        else:
            key = 106
    elif 130 in ids:
        key = 130
    elif key == 50 and re.search(r"\bdealership enquir(?:y|ies)\b", text, re.I):
        # Sales ads may end with a separate dealership enquiry number.
        # Keep the repeatedly advertised product as the primary category.
        def repeated_product(k):
            _, sub, keyword = hits[k]
            return any(((word,), k, sub) in index.get(word, ()) and words.count(word) >= 2
                       for word in keyword.split())

        products = [k for k in ids if by_id[k]["ad_type"] == "display" and repeated_product(k)]
        if products and re.search(r"\d+\s*%\s*(?:off\b|तक|छूट)", text, re.I):
            key = max(products, key=lambda k: hits[k][0])
    elif 51 in ids and not ids & (NOTICES | {53, 60}):
        key = 51
    elif 1 in ids and not by_id[key].get("custom") and not ids & (NOTICES | CLASSIFIEDS | MEMORIALS | {142}):
        # A clinic address may mention a school, a temple or a bank.
        key = 1
    elif 7 in ids and 8 in ids and key in {7, 8}:
        key = 8

    topic = by_id[key]
    if key in hits:
        _, sub, keyword = hits[key]
    else:
        sub = next(iter(topic["subcategories"]))
        keyword = hits[max(hits, key=lambda k: hits[k][0])][2]
    return Match(key, topic["primary"], sub, topic["ad_type"], keyword, ids | {key},
                 keyword == " ".join(words))
