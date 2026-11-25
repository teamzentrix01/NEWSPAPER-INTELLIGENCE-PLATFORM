"""Evaluate completed database records against independent page annotations."""

import argparse
import json
import re
from collections import Counter, defaultdict
from pathlib import Path
from .db import ads, articles, blocks, engine, evidence, one, pages, rows
from . import storage


def normalize(text):
    return " ".join((text or "").casefold().split())


def edit_distance(a, b):
    prev = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        cur = [i]
        for j, y in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[-1] + 1, prev[j - 1] + (x != y)))
        prev = cur
    return prev[-1]


def overlap(a, b):
    area = lambda v: max(0, v[2] - v[0]) * max(0, v[3] - v[1])
    inter = area([max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])])
    union = area(a) + area(b) - inter
    return inter / union if union else 0


def predictions(c, p):
    predicted = []
    for a in rows(c, ads, ads.c.page_id == p["id"]):
        predicted.append(dict(bbox=a["bbox"], category="advertisement", company=a["advertiser"]))
    for a in rows(c, articles, articles.c.page_id == p["id"]):
        ev = rows(c, evidence, evidence.c.entity_id == a["id"])
        boxes = [one(c, blocks, blocks.c.id == v["block_id"])["bbox"] for v in ev]
        if boxes:
            box = [
                min(v[0] for v in boxes),
                min(v[1] for v in boxes),
                max(v[2] for v in boxes),
                max(v[3] for v in boxes),
            ]
            predicted.append(dict(bbox=box, category=a["category"], company=None))
    return predicted


def evaluate(oid, annotations):
    result = defaultdict(Counter)
    with engine.connect() as c:
        for sample in annotations:
            p = one(
                c,
                pages,
                pages.c.paper_id == sample["newspaper_id"],
                pages.c.number == sample["page"],
                pages.c.org_id == oid,
            )
            if not p:
                raise ValueError("Missing annotated page")
            counts = result[sample["language"]]
            if p["method"] == "ocr":
                truth = normalize(sample["text"])
                counts["ocr_chars"] += len(truth)
                counts["ocr_errors"] += edit_distance(truth, normalize(p["text"]))
            truth = sample["regions"]
            pred = predictions(c, p)
            counts["target"] += len(truth)
            counts["pred"] += len(pred)
            counts["pages"] += 1
            for v in truth:
                counts["true:" + v["category"]] += 1
            for v in pred:
                counts["pred:" + v["category"]] += 1
                counts["company_predictions"] += bool(v["company"])
            pairs = sorted(
                (
                    (overlap(a["bbox"], b["bbox"]), i, j)
                    for i, a in enumerate(truth)
                    for j, b in enumerate(pred)
                ),
                reverse=True,
            )
            used_t, used_p = set(), set()
            for iou, i, j in pairs:
                if iou < 0.5:
                    break
                if i in used_t or j in used_p:
                    continue
                used_t.add(i)
                used_p.add(j)
                counts["matched"] += 1
                if truth[i]["category"] == pred[j]["category"]:
                    counts["correct:" + truth[i]["category"]] += 1
                if pred[j]["company"] and normalize(truth[i].get("company")) == normalize(
                    pred[j]["company"]
                ):
                    counts["company_correct"] += 1

    def ratio(a, b):
        return a / b if b else None

    report = {}
    for lang, v in result.items():
        classes = sorted({k.split(":", 1)[1] for k in v if ":" in k})
        f1 = {k: ratio(2 * v["correct:" + k], v["true:" + k] + v["pred:" + k]) for k in classes}
        report[lang] = dict(
            pages=v["pages"],
            ocr_character_accuracy=ratio(v["ocr_chars"] - v["ocr_errors"], v["ocr_chars"]),
            layout_precision=ratio(v["matched"], v["pred"]),
            layout_recall=ratio(v["matched"], v["target"]),
            classification_macro_f1=ratio(sum(f1.values()), len(f1)),
            class_f1=f1,
            company_name_precision=ratio(v["company_correct"], v["company_predictions"]),
        )
    return report


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("organization_id")
    cli.add_argument("annotations", type=Path)
    args = cli.parse_args()
    print(
        json.dumps(
            evaluate(args.organization_id, json.loads(args.annotations.read_text(encoding="utf-8"))),
            indent=2,
        )
    )
