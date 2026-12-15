"""High-recall advertisement candidate generation from layout + visual cues.

Stage A proposes regions. Stage B (ad_decision / intelligence) classifies them.
Bounding boxes prefer visual/image extents and must not expand into editorial columns.
"""

from __future__ import annotations

import re

from PIL import ImageFilter, ImageStat


def _iou(a, b):
    ax0, ay0, ax1, ay1 = map(float, a)
    bx0, by0, bx1, by1 = map(float, b)
    iw = max(0.0, min(ax1, bx1) - max(ax0, bx0))
    ih = max(0.0, min(ay1, by1) - max(ay0, by0))
    inter = iw * ih
    if inter <= 0:
        return 0.0
    area_a = max(1e-6, (ax1 - ax0) * (ay1 - ay0))
    area_b = max(1e-6, (bx1 - bx0) * (by1 - by0))
    return inter / (area_a + area_b - inter)


def _containment(inner, outer):
    ix0, iy0, ix1, iy1 = map(float, inner)
    ox0, oy0, ox1, oy1 = map(float, outer)
    iw = max(0.0, min(ix1, ox1) - max(ix0, ox0))
    ih = max(0.0, min(iy1, oy1) - max(iy0, oy0))
    inter = iw * ih
    area = max(1e-6, (ix1 - ix0) * (iy1 - iy0))
    return inter / area


def _page_to_px(box, page, image):
    sx = image.width / float(page["width"] or 1)
    sy = image.height / float(page["height"] or 1)
    return [
        int(box[0] * sx),
        int(box[1] * sy),
        int(box[2] * sx),
        int(box[3] * sy),
    ]


def _px_to_page(box, page, image):
    sx = float(page["width"] or 1) / image.width
    sy = float(page["height"] or 1) / image.height
    return [
        box[0] * sx,
        box[1] * sy,
        box[2] * sx,
        box[3] * sy,
    ]


def visual_region_score(image, box_px):
    """Score how advertisement-like a crop looks without requiring OCR."""
    x0, y0, x1, y1 = box_px
    x0 = max(0, min(image.width - 1, x0))
    y0 = max(0, min(image.height - 1, y0))
    x1 = max(x0 + 1, min(image.width, x1))
    y1 = max(y0 + 1, min(image.height, y1))
    crop = image.crop((x0, y0, x1, y1))
    if crop.width < 8 or crop.height < 8:
        return 0.0, ["too_small"]
    sample = crop
    sample.thumbnail((160, 160))
    rgb = sample.convert("RGB")
    hsv = sample.convert("HSV")
    sat = ImageStat.Stat(hsv).mean[1]
    colorful = sum(hsv.getchannel("S").histogram()[51:]) / (sample.width * sample.height)
    edges = sample.convert("L").filter(ImageFilter.FIND_EDGES)
    edge_mean = ImageStat.Stat(edges).mean[0]
    # Uniform white news columns score low; color panels / bordered creatives score higher.
    score = 0.0
    signals = []
    if sat > 28 and colorful > 0.06:
        score += 0.45
        signals.append("color_panel")
    if edge_mean > 18:
        score += 0.2
        signals.append("structured_edges")
    # Aspect: strip ads and square display ads are common.
    aspect = crop.width / max(1, crop.height)
    if 0.35 <= aspect <= 3.2:
        score += 0.1
        signals.append("display_aspect")
    # Avoid nearly blank white crops.
    brightness = ImageStat.Stat(rgb).mean[0]
    if brightness > 245 and sat < 12:
        score -= 0.35
        signals.append("blank_paper")
    return max(0.0, min(1.0, score)), signals


def collect_text_for_box(box, blocks, min_overlap=0.85):
    """Gather OCR/native text mostly inside a candidate without expanding the box."""
    parts = []
    for block in blocks:
        bb = block.get("bbox")
        if not bb:
            continue
        # Prefer containment so neighboring columns are not pulled into ad text.
        if _containment(bb, box) >= min_overlap:
            text = (block.get("text") or "").strip()
            if text:
                parts.append(text)
    return "\n".join(parts)


def split_large_text_block(block, page):
    """Split oversized column boxes into vertical bands using blank line gaps."""
    text = (block.get("text") or "").strip()
    bbox = block.get("bbox")
    if not text or not bbox or not page.get("height"):
        return [block]
    height = float(bbox[3]) - float(bbox[1])
    page_h = float(page["height"])
    # Only split column-sized regions that may mix news + bottom ads.
    if height / page_h < 0.28 or text.count("\n") < 4:
        return [block]
    lines = text.splitlines()
    if len(lines) < 5:
        return [block]
    # Find largest whitespace gap in the lower half (common ad placement).
    line_h = height / max(1, len(lines))
    best = None
    for i in range(len(lines) // 2, len(lines) - 1):
        if not lines[i].strip() or (len(lines[i].split()) <= 2 and i + 1 < len(lines)):
            # Prefer splits in lower 55% of the box.
            y = bbox[1] + (i + 1) * line_h
            if y < bbox[1] + height * 0.45:
                continue
            lower_text = "\n".join(lines[i + 1 :]).strip()
            if len(lower_text.split()) < 4:
                continue
            best = i
    if best is None:
        return [block]
    cut_y = bbox[1] + (best + 1) * line_h
    upper = dict(block)
    lower = dict(block)
    upper["text"] = "\n".join(lines[: best + 1]).strip()
    lower["text"] = "\n".join(lines[best + 1 :]).strip()
    upper["bbox"] = [bbox[0], bbox[1], bbox[2], cut_y]
    lower["bbox"] = [bbox[0], cut_y, bbox[2], bbox[3]]
    upper["split_from"] = block.get("id")
    lower["split_from"] = block.get("id")
    lower["kind"] = block.get("kind") or "text"
    return [upper, lower]


def refine_bbox_to_content(image, page, box, pad_ratio=0.01):
    """Shrink a box toward non-white content; keeps crops tight for OCR/export."""
    if not box or not page.get("width") or not page.get("height"):
        return box
    px = _page_to_px(box, page, image)
    x0, y0, x1, y1 = px
    crop = image.crop((max(0, x0), max(0, y0), min(image.width, x1), min(image.height, y1)))
    if crop.width < 12 or crop.height < 12:
        return box
    gray = crop.convert("L")
    # Threshold near-white paper.
    bw = gray.point(lambda p: 0 if p > 245 else 255)
    bbox = bw.getbbox()
    if not bbox:
        return box
    pad_x = int(crop.width * pad_ratio)
    pad_y = int(crop.height * pad_ratio)
    rx0 = max(0, x0 + bbox[0] - pad_x)
    ry0 = max(0, y0 + bbox[1] - pad_y)
    rx1 = min(image.width, x0 + bbox[2] + pad_x)
    ry1 = min(image.height, y0 + bbox[3] + pad_y)
    return _px_to_page([rx0, ry0, rx1, ry1], page, image)


def dedupe_candidates(candidates, iou_threshold=0.65):
    kept = []
    for item in sorted(
        candidates,
        key=lambda c: (
            c.get("visual_score", 0),
            (c["bbox"][2] - c["bbox"][0]) * (c["bbox"][3] - c["bbox"][1]),
        ),
        reverse=True,
    ):
        if any(_iou(item["bbox"], prev["bbox"]) >= iou_threshold for prev in kept):
            continue
        kept.append(item)
    return kept


def framed_panels(image, page):
    """Find printed rectangular boundaries, including small boxed notices."""
    try:
        import cv2
    except ImportError:
        return
    import numpy as np

    gray = np.asarray(image.convert("L"))
    ink = cv2.morphologyEx((gray < 170).astype("uint8"), cv2.MORPH_CLOSE,
                           np.ones((3, 3), np.uint8))
    contours = cv2.findContours(ink, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)[0]
    boxes = []
    for contour in contours:
        x, y, w, h = cv2.boundingRect(contour)
        if not .004 < w*h/gray.size < .55 or min(w, h) < 50:
            continue
        if cv2.contourArea(contour) < .94*w*h:
            continue
        boxes.append((x, y, x+w, y+h))
    kept = []
    for box in sorted(boxes, key=lambda b: (b[2]-b[0])*(b[3]-b[1]), reverse=True):
        if any(_iou(box, prior) > .75 for prior in kept):
            continue
        kept.append(box)
        yield _px_to_page(box, page, image)


def scan_display_boxes(image, page):
    """Recover large display artwork that the grid splits or rejects as too wide."""
    import cv2
    import numpy as np

    gray = np.asarray(image.convert("L"))
    seen = []
    for threshold in (175, 235):
        ink = (gray < threshold).astype("uint8")
        for contour in cv2.findContours(ink, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)[0]:
            x, y, w, h = cv2.boundingRect(contour)
            if w < image.width * .35 or h < image.height * .10 or w*h < gray.size * .055:
                continue
            if cv2.contourArea(contour) < .93*w*h:
                continue
            # A full-width creative often prints dealers and contacts in the
            # white margin underneath. Never extend ordinary inset panels.
            cover = (w > image.width * .78 and h > image.height * .55
                     and y+h > image.height * .78 and y < image.height * .25
                     and ink[y:y+h, x:x+w].mean() > .75)
            box = _px_to_page((x, y, x+w, image.height if cover else y+h), page, image)
            if any(_iou(box, prior) > .85 for prior in seen):
                continue
            seen.append(box)
            yield box, cover


def generate_visual_candidates(image, blocks, page):
    """Propose advertisement regions with high recall from images + visual panels."""
    if not page.get("width") or not page.get("height") or image is None:
        return []
    page_area = float(page["width"]) * float(page["height"])
    candidates = []

    # 1) Embedded / extracted image blocks in a plausible ad size band.
    for block in blocks:
        bbox = block.get("bbox")
        if not bbox:
            continue
        area = max(0.0, (bbox[2] - bbox[0]) * (bbox[3] - bbox[1]))
        frac = area / page_area
        if frac < 0.012 or frac > 0.92:
            continue
        # Skip ultra-wide full-width masthead strips at the very top.
        if bbox[1] < float(page["height"]) * 0.08 and (bbox[3] - bbox[1]) < float(page["height"]) * 0.08:
            continue
        px = _page_to_px(bbox, page, image)
        score, signals = visual_region_score(image, px)
        kind = block.get("kind")
        text = (block.get("text") or "").strip()
        # Image-like or strongly colored panels are high-recall candidates.
        if kind == "image" or score >= 0.35 or (not text and frac >= 0.02):
            if kind == "image" and score < 0.2 and frac < 0.03:
                continue
            text = text or collect_text_for_box(bbox, blocks)
            refined = refine_bbox_to_content(image, page, bbox)
            candidates.append(
                {
                    "bbox": refined,
                    "text": text,
                    "kind": "image" if kind == "image" or not text else kind,
                    "visual_score": score if kind == "image" else max(score, 0.4),
                    "visual_signals": signals + (["embedded_image"] if kind == "image" else ["color_panel"]),
                    "source_block_ids": [block["id"]] if block.get("id") else [],
                    "candidate_source": "visual_image" if kind == "image" else "visual_panel",
                }
            )

    # Cover the entire page including the final partial row and column.
    cell_w = min(image.width, max(32, image.width // 6))
    cell_h = min(image.height, max(32, image.height // 8))

    def starts(length, cell):
        return [*range(0, length-cell, max(1, cell//2)), length-cell]

    h_gap = max(6, int(cell_w * 0.18))
    v_gap = max(6, int(cell_h * 0.18))
    hot = []
    for y in starts(image.height, cell_h):
        for x in starts(image.width, cell_w):
            score, signals = visual_region_score(image, [x, y, x + cell_w, y + cell_h])
            if score >= 0.42:
                hot.append(([x, y, x + cell_w, y + cell_h], score, signals))

    # Merge only edge-adjacent hot cells. Never bridge across cold editorial gutters.
    used = [False] * len(hot)
    for i, (box, score, signals) in enumerate(hot):
        if used[i]:
            continue
        cluster = [box]
        cluster_score = score
        cluster_signals = set(signals)
        used[i] = True
        changed = True
        while changed:
            changed = False
            for j, (other, oscore, osignals) in enumerate(hot):
                if used[j]:
                    continue
                if not _edge_adjacent(cluster, other, h_gap=h_gap, v_gap=v_gap):
                    continue
                if _cold_bridge(image, cluster, other):
                    continue
                cluster.append(other)
                cluster_score = max(cluster_score, oscore)
                cluster_signals.update(osignals)
                used[j] = True
                changed = True

        for panel_px in _split_cluster_on_gutters(image, cluster, cell_w=cell_w, cell_h=cell_h):
            page_box = _px_to_page(panel_px, page, image)
            area = (page_box[2] - page_box[0]) * (page_box[3] - page_box[1])
            width_frac = (page_box[2] - page_box[0]) / max(1.0, float(page["width"]))
            # Reject page-spanning bottom strips that swallowed multiple panels.
            if area / page_area < 0.012 or area / page_area > 0.55:
                continue
            if width_frac > 0.62 and (page_box[3] - page_box[1]) / max(1.0, float(page["height"])) < 0.28:
                continue
            refined = refine_bbox_to_content(image, page, page_box)
            text = collect_text_for_box(refined, blocks)
            if _looks_like_editorial_column_fill(text, refined, page):
                continue
            candidates.append(
                {
                    "bbox": refined,
                    "text": text,
                    "kind": "image",
                    "visual_score": cluster_score,
                    "visual_signals": sorted(cluster_signals) + ["grid_panel"],
                    "source_block_ids": [],
                    "candidate_source": "visual_grid",
                }
            )

    # 3) Compact bordered imprint / notice boxes (RNI, publisher contact) as own candidates.
    for imprint in _detect_imprint_candidates(image, blocks, page):
        candidates.append(imprint)

    return isolate_panels(image, candidates, blocks, page)


def panel_boxes(image, box, depth=0):
    """Cut at continuous paper gutters between substantial printed panels."""
    import numpy as np

    left, top, right, bottom = box
    if depth >= 5 or (right-left < image.width*.22 and bottom-top < image.height*.14):
        return [box]
    if right <= left or bottom <= top:
        return [box]
    ink = np.asarray(image.crop(box).convert("L")) < 210
    for axis, extent in enumerate((image.width, image.height)):
        # Thin horizontal rules can cross an otherwise clear gutter.
        trim = int(ink.shape[axis] * .04)
        interior = np.take(ink, range(trim, ink.shape[axis]-trim), axis=axis)
        density = interior.mean(axis=axis)
        blank = density < .035
        margin = int(extent * (.10 if axis == 0 else .06))
        edges = np.flatnonzero(np.diff(np.r_[False, blank, False]))
        gaps = []
        for i, j in zip(edges[::2], edges[1::2]):
            if i == 0 or j == len(blank):
                continue
            framed = axis == 1 and min(density[i-1], density[j]) > .90
            if framed or j-i >= max(3, extent*(.006 if axis == 0 else .01)):
                gaps.append((j-i, (i+j)//2))
        for _, cut in sorted(gaps, reverse=True):
            if axis == 0 and margin*.9 < min(cut,len(blank)-cut) < extent*.11:
                continue
            halves = np.split(ink, [cut], axis=1-axis)
            if any(half.mean() < .04 for half in halves) or max(cut,len(blank)-cut) < margin:
                continue
            first, second = list(box), list(box)
            first[axis+2] = second[axis] = box[axis] + int(cut)
            parts = []
            for side, size in ((first, cut), (second, len(blank)-cut)):
                if size >= margin:
                    parts.extend(panel_boxes(image, side, depth+1))
            return parts
    return [box]


def isolate_panels(image, candidates, blocks, page):
    result = []
    for candidate in candidates:
        px = _page_to_px(candidate["bbox"], page, image)
        # Compact RNI notices already have a text boundary. The blank
        # interior of a bordered notice is not a gap between creatives.
        if candidate.get("candidate_source") == "imprint_box":
            result.append(candidate)
            continue
        pieces = panel_boxes(image, px)
        if pieces == [px]:
            result.append(candidate)
            continue
        for piece in pieces:
            score, signals = visual_region_score(image, piece)
            bbox = refine_bbox_to_content(image, page, _px_to_page(piece, page, image), 0)
            text = collect_text_for_box(bbox, blocks)
            if score < .35 or _looks_like_editorial_column_fill(text, bbox, page):
                continue
            result.append(dict(candidate, bbox=bbox, text=text, visual_score=score,
                               visual_signals=signals, source_block_ids=[]))
    return dedupe_candidates(result)


def _merge_boxes(boxes):
    return [
        min(b[0] for b in boxes),
        min(b[1] for b in boxes),
        max(b[2] for b in boxes),
        max(b[3] for b in boxes),
    ]


def _near(cluster, other, gap=12):
    """Legacy proximity helper (AABB inflate). Prefer _edge_adjacent for clustering."""
    x0, y0, x1, y1 = _merge_boxes(cluster)
    ox0, oy0, ox1, oy1 = other
    return not (ox0 > x1 + gap or x0 > ox1 + gap or oy0 > y1 + gap or y0 > oy1 + gap)


def _edge_adjacent(cluster, other, h_gap=10, v_gap=10):
    """True only when `other` shares an edge with some cell in the cluster (not the AABB)."""
    ox0, oy0, ox1, oy1 = other
    for x0, y0, x1, y1 in cluster:
        horiz_overlap = min(x1, ox1) - max(x0, ox0)
        vert_overlap = min(y1, oy1) - max(y0, oy0)
        # Side-by-side neighbors.
        if vert_overlap > 0 and (0 <= ox0 - x1 <= h_gap or 0 <= x0 - ox1 <= h_gap):
            return True
        # Stacked neighbors.
        if horiz_overlap > 0 and (0 <= oy0 - y1 <= v_gap or 0 <= y0 - oy1 <= v_gap):
            return True
        # Overlapping grid strides (half-step sampling) count as adjacent.
        if horiz_overlap > 0 and vert_overlap > 0:
            return True
    return False


def _cold_bridge(image, cluster, other):
    """Reject merges that would span a low-ink / low-color editorial gutter."""
    union = _merge_boxes(cluster + [other])
    cx0, cy0, cx1, cy1 = _merge_boxes(cluster)
    ox0, oy0, ox1, oy1 = other
    # Sample the band between the two boxes (not the boxes themselves).
    if ox0 >= cx1:
        band = [cx1, max(cy0, oy0), ox0, min(cy1, oy1)]
    elif cx0 >= ox1:
        band = [ox1, max(cy0, oy0), cx0, min(cy1, oy1)]
    elif oy0 >= cy1:
        band = [max(cx0, ox0), cy1, min(cx1, ox1), oy0]
    elif cy0 >= oy1:
        band = [max(cx0, ox0), oy1, min(cx1, ox1), cy0]
    else:
        return False
    if band[2] - band[0] < 4 or band[3] - band[1] < 4:
        return False
    score, _ = visual_region_score(image, band)
    # Cold white news columns / gutters score very low.
    return score < 0.22


def _split_cluster_on_gutters(image, cluster, cell_w=48, cell_h=48):
    """Split a fused cluster into separate panels on vertical/horizontal cold gutters."""
    if not cluster:
        return []
    merged = _merge_boxes(cluster)
    width = merged[2] - merged[0]
    height = merged[3] - merged[1]
    # Narrow panels need no split.
    if width < cell_w * 2.2 and height < cell_h * 2.2:
        return [merged]

    # Vertical gutters (column separators between imprint | news | portraits).
    if width >= cell_w * 2.2:
        split_x = _find_gutter_cut(image, merged, axis="x", cell=cell_w)
        if split_x is not None:
            left = [b for b in cluster if (b[0] + b[2]) / 2 < split_x]
            right = [b for b in cluster if (b[0] + b[2]) / 2 >= split_x]
            if left and right:
                panels = []
                panels.extend(_split_cluster_on_gutters(image, left, cell_w=cell_w, cell_h=cell_h))
                panels.extend(_split_cluster_on_gutters(image, right, cell_w=cell_w, cell_h=cell_h))
                return panels

    # Horizontal gutters (hospital display stacked above imprint).
    if height >= cell_h * 2.2:
        split_y = _find_gutter_cut(image, merged, axis="y", cell=cell_h)
        if split_y is not None:
            upper = [b for b in cluster if (b[1] + b[3]) / 2 < split_y]
            lower = [b for b in cluster if (b[1] + b[3]) / 2 >= split_y]
            if upper and lower:
                panels = []
                panels.extend(_split_cluster_on_gutters(image, upper, cell_w=cell_w, cell_h=cell_h))
                panels.extend(_split_cluster_on_gutters(image, lower, cell_w=cell_w, cell_h=cell_h))
                return panels

    return [merged]


def _find_gutter_cut(image, box, axis="x", cell=48):
    """Return a cut coordinate through the coldest interior gutter, or None."""
    x0, y0, x1, y1 = box
    best = None
    best_score = 1.0
    if axis == "x":
        span = x1 - x0
        if span < cell * 2:
            return None
        step = max(4, cell // 4)
        for x in range(x0 + cell // 2, x1 - cell // 2, step):
            band = [x - max(2, step // 2), y0, x + max(2, step // 2), y1]
            score, _ = visual_region_score(image, band)
            if score < best_score:
                best_score = score
                best = x
        if best is not None and best_score < 0.24:
            return best
    else:
        span = y1 - y0
        if span < cell * 2:
            return None
        step = max(4, cell // 4)
        for y in range(y0 + cell // 2, y1 - cell // 2, step):
            band = [x0, y - max(2, step // 2), x1, y + max(2, step // 2)]
            score, _ = visual_region_score(image, band)
            if score < best_score:
                best_score = score
                best = y
        if best is not None and best_score < 0.24:
            return best
    return None


def _looks_like_editorial_column_fill(text, bbox, page):
    """Reject grid panels that mostly scooped multi-column news body text."""
    body = (text or "").strip()
    if not body or not bbox or not page.get("width"):
        return False
    words = [w for w in body.split() if w]
    width_frac = (bbox[2] - bbox[0]) / max(1.0, float(page["width"]))
    # Wide region + long prose = editorial columns trapped in a bad merge.
    if width_frac >= 0.45 and len(words) >= 80 and body.count("\n") >= 6:
        return True
    # A full-width visual panel with ordinary prose is almost always a
    # grid/colour candidate that swallowed adjacent editorial columns. Keep
    # compact full-width notices possible, but reject dense multi-column text
    # before it reaches the advertisement classifier.
    if width_frac >= 0.70 and len(words) >= 30 and body.count("\n") >= 3:
        return True
    if width_frac >= 0.55 and len(words) >= 55:
        return True
    return False


_IMPRINT_HINT = re.compile(
    r"(?:"
    r"\bRNI\s*NO\.?\b|\bUPHIN/\d+/\d+\b|\bREGD\.?\s*NO\b|"
    r"printed\s+and\s+published|publisher|printer|"
    r"प्रकाशक|मुद्रक"
    r")",
    re.I,
)


def _detect_imprint_candidates(image, blocks, page):
    """Propose tight bordered imprint / RNI boxes as their own ad candidates."""
    page_area = float(page["width"]) * float(page["height"])
    page_h = float(page["height"])
    out = []
    for block in blocks:
        text = (block.get("text") or "").strip()
        bbox = block.get("bbox")
        if not text or not bbox:
            continue
        if not _IMPRINT_HINT.search(text):
            continue
        area = max(0.0, (bbox[2] - bbox[0]) * (bbox[3] - bbox[1]))
        frac = area / page_area
        # Imprints are compact bottom boxes — not full-width columns.
        if frac < 0.008 or frac > 0.22:
            continue
        if (bbox[2] - bbox[0]) / max(1.0, float(page["width"])) > 0.42:
            continue
        # Prefer lower half of the page.
        if bbox[1] < page_h * 0.35:
            continue
        px = _page_to_px(bbox, page, image)
        score, signals = visual_region_score(image, px)
        refined = refine_bbox_to_content(image, page, bbox)
        # Keep only the imprint text (do not pull neighboring columns).
        imprint_text = text
        out.append(
            {
                "bbox": refined,
                "text": imprint_text,
                "kind": "image",
                "visual_score": max(score, 0.48),
                "visual_signals": sorted(set(signals + ["imprint_box", "structured_edges"])),
                "source_block_ids": [block["id"]] if block.get("id") else [],
                "candidate_source": "imprint_box",
            }
        )
    return out


def separate_neighbor_boxes(boxes, min_gap_ratio=0.01, page=None):
    """Drop near-duplicate boxes; keep horizontally neighboring ads separate."""
    if len(boxes) < 2:
        return boxes
    page_w = float((page or {}).get("width") or 1)
    gap = page_w * min_gap_ratio
    result = []
    for box in sorted(boxes, key=lambda b: (b[1], b[0])):
        duplicate = False
        for other in result:
            if _iou(box, other) > 0.55 or _containment(box, other) > 0.85:
                duplicate = True
                break
            # Clear horizontal gutter → keep both.
            left, right = (box, other) if box[0] <= other[0] else (other, box)
            if right[0] - left[2] >= gap and _iou(box, other) < 0.15:
                continue
        if not duplicate:
            result.append(box)
    return result
