"""Evaluate advertisement detection against a JSON ground-truth file.

Ground truth format:
{
  "pages": [
    {
      "page_id": "...",  # optional when matching by newspaper+number
      "newspaper_id": "...",
      "page_number": 2,
      "boxes": [[x0,y0,x1,y1], ...]
    }
  ]
}

Usage:
  python -m tools.eval_ad_detection path/to/ground_truth.json
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from app.ad_candidates import _iou
from app.db import ads, engine, one, pages, papers, rows


def match_boxes(predicted, truth, iou_threshold=0.5):
    matched_truth = set()
    matched_pred = set()
    pairs = []
    for i, pb in enumerate(predicted):
        best_j, best_iou = None, 0.0
        for j, tb in enumerate(truth):
            if j in matched_truth:
                continue
            score = _iou(pb, tb)
            if score > best_iou:
                best_iou, best_j = score, j
        if best_j is not None and best_iou >= iou_threshold:
            matched_truth.add(best_j)
            matched_pred.add(i)
            pairs.append((i, best_j, best_iou))
    tp = len(matched_pred)
    fp = len(predicted) - tp
    fn = len(truth) - len(matched_truth)
    precision = tp / max(1, tp + fp)
    recall = tp / max(1, tp + fn)
    f1 = 2 * precision * recall / max(1e-9, precision + recall)
    mean_iou = sum(p[2] for p in pairs) / max(1, len(pairs))
    return {
        "tp": tp,
        "fp": fp,
        "fn": fn,
        "precision": round(precision, 4),
        "recall": round(recall, 4),
        "f1": round(f1, 4),
        "mean_iou": round(mean_iou, 4),
        "overmerged_estimate": sum(1 for pb in predicted if any(_iou(pb, tb) > 0.15 and _iou(pb, tb) < 0.5 for tb in truth)),
        "split_estimate": sum(1 for tb in truth if sum(1 for pb in predicted if _iou(pb, tb) > 0.15) > 1),
    }


def resolve_page(c, entry):
    if entry.get("page_id"):
        return one(c, pages, pages.c.id == entry["page_id"])
    return one(
        c,
        pages,
        pages.c.paper_id == entry["newspaper_id"],
        pages.c.number == entry["page_number"],
    )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("ground_truth")
    parser.add_argument("--iou", type=float, default=0.5)
    args = parser.parse_args()
    payload = json.loads(Path(args.ground_truth).read_text(encoding="utf-8"))
    totals = {"tp": 0, "fp": 0, "fn": 0}
    page_reports = []
    with engine.connect() as c:
        for entry in payload.get("pages", []):
            page = resolve_page(c, entry)
            if not page:
                page_reports.append({"entry": entry, "error": "page_not_found"})
                continue
            predicted = [a["bbox"] for a in rows(c, ads, ads.c.page_id == page["id"]) if a.get("bbox")]
            truth = entry.get("boxes") or []
            stats = match_boxes(predicted, truth, iou_threshold=args.iou)
            totals["tp"] += stats["tp"]
            totals["fp"] += stats["fp"]
            totals["fn"] += stats["fn"]
            page_reports.append(
                {
                    "page_id": page["id"],
                    "page_number": page["number"],
                    "predicted": len(predicted),
                    "truth": len(truth),
                    **stats,
                }
            )
    precision = totals["tp"] / max(1, totals["tp"] + totals["fp"])
    recall = totals["tp"] / max(1, totals["tp"] + totals["fn"])
    f1 = 2 * precision * recall / max(1e-9, precision + recall)
    report = {
        "pages": page_reports,
        "overall": {
            **totals,
            "precision": round(precision, 4),
            "recall": round(recall, 4),
            "f1": round(f1, 4),
            "missed_ad_count": totals["fn"],
            "false_positive_count": totals["fp"],
        },
    }
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
