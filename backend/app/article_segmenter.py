"""Deterministic article-region splitting for dense newspaper pages.

This layer runs before intelligence classification. It intentionally does not
try to understand the article topic; it only prevents an oversized OCR/layout
region from becoming one article when it contains multiple headline-like
sections. A source block is split only at strong boundaries, and every child
keeps a reference to its source block for auditability.
"""

from __future__ import annotations

import re
import unicodedata


_BREAK_RE = re.compile(r"(?:^|\s)(?:[|¦•·]+|[-—–]{2,})(?:\s|$)")
_END_RE = re.compile(r"[.!?।॥:]\s*$")


def _words(value: str) -> list[str]:
    return [part for part in re.split(r"\s+", value.strip()) if part]


def _script_letters(value: str) -> int:
    return sum(1 for ch in value if ch.isalpha())


def _headline_score(line: str, previous: str = "", following: str = "") -> float:
    """Score a line as a possible independent headline, conservatively."""
    value = " ".join(line.split())
    if not value:
        return 0.0
    count = len(_words(value))
    letters = _script_letters(value)
    if letters < 8 or count > 24:
        return 0.0
    score = 0.0
    if count <= 12:
        score += 0.25
    if len(value) <= 95:
        score += 0.2
    if previous and len(_words(previous)) >= 18:
        score += 0.2
    if following and len(_words(following)) >= 12:
        score += 0.2
    if _BREAK_RE.search(value):
        score += 0.25
    # A sentence-like line is usually body text, not a new headline.
    if _END_RE.search(value) and not value.endswith((":", "।")):
        score -= 0.15
    return score


def _candidate_cuts(lines: list[str]) -> list[int]:
    cuts = []
    for index in range(1, len(lines) - 1):
        current = lines[index].strip()
        previous = lines[index - 1].strip()
        following = lines[index + 1].strip()
        if not current:
            if previous and following:
                cuts.append(index)
            continue
        score = _headline_score(current, previous, following)
        # Require a meaningful body before and after a proposed anchor. This
        # avoids treating every bold subheading as a new article.
        before = sum(len(_words(line)) for line in lines[:index])
        after = sum(len(_words(line)) for line in lines[index + 1 :])
        if score >= 0.55 and before >= 18 and after >= 18:
            cuts.append(index)
    return cuts


def split_block(block: dict, page: dict | None = None, max_parts: int = 8) -> list[dict]:
    """Split a large text block at strong independent-headline boundaries.

    Coordinates are PDF/display page coordinates, matching ``content_blocks``.
    Text-only source blocks are divided into proportional vertical bands; this
    is a fallback for PDFs whose native text layer has already collapsed the
    original line geometry. OCR/YOLO blocks with good boundaries are returned
    unchanged.
    """
    text = (block.get("text") or "").replace("\r\n", "\n").strip()
    bbox = block.get("bbox")
    if not text or not bbox or len(bbox) != 4:
        return [block]
    lines = [line.strip() for line in text.split("\n")]
    if len(lines) < 8:
        return [block]
    page_height = float((page or {}).get("height") or 0)
    height = float(bbox[3]) - float(bbox[1])
    # Do not split normal short paragraphs or compact article regions.
    if height <= 0 or (page_height and height / page_height < 0.22):
        return [block]
    cuts = _candidate_cuts(lines)
    if not cuts:
        return [block]
    # Keep only well-spaced cuts; adjacent headline/subheading lines should
    # remain together rather than creating tiny false articles.
    selected = []
    for cut in cuts:
        if not selected or cut - selected[-1] >= 3:
            selected.append(cut)
    if not selected or len(selected) + 1 > max_parts:
        selected = selected[: max_parts - 1]

    boundaries = [0] + selected + [len(lines)]
    output = []
    total = max(1, len(lines))
    for part_no, (start, end) in enumerate(zip(boundaries, boundaries[1:])):
        part_lines = [line for line in lines[start:end] if line]
        part_text = "\n".join(part_lines).strip()
        if len(_words(part_text)) < 8:
            return [block]
        top = float(bbox[1]) + height * start / total
        bottom = float(bbox[1]) + height * end / total
        child = dict(block)
        child["text"] = part_text
        child["bbox"] = [bbox[0], top, bbox[2], bottom]
        child["split_from"] = block.get("id")
        child["split_reason"] = "independent_headline_boundary"
        child["split_part"] = part_no + 1
        output.append(child)
    return output or [block]


def split_blocks(blocks: list[dict], page: dict | None = None) -> list[dict]:
    """Split oversized source regions while preserving reading order."""
    result = []
    for block in blocks:
        result.extend(split_block(block, page=page))
    for index, block in enumerate(result):
        block["reading_order"] = index
    return result


def validate_no_transitive_merge(regions: list[dict]) -> list[dict]:
    """Return diagnostics for suspicious regions containing multiple anchors."""
    diagnostics = []
    for index, region in enumerate(regions):
        text = region.get("text") or ""
        lines = [line.strip() for line in text.splitlines() if line.strip()]
        anchors = [
            n
            for n, line in enumerate(lines)
            if _headline_score(
                line,
                lines[n - 1] if n else "",
                lines[n + 1] if n + 1 < len(lines) else "",
            )
            >= 0.4
        ]
        if len(anchors) > 1:
            diagnostics.append({
                "region_index": index,
                "reason": "multiple_headline_candidates",
                "headline_candidates": len(anchors),
            })
    return diagnostics
