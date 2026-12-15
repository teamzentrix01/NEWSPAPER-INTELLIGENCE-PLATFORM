"""Preview a local detection pass on one completed upload. No writes by default."""

from argparse import ArgumentParser
from uuid import UUID

from sqlalchemy import case, select

from app.db import add, ads, audit, blocks, engine, evidence, one, pages, papers, reviews, rows
from app.extract import prepare_page
from app.ingest import lock_org


def _snapshot(c, paper, *, lock=False):
    oid = paper["org_id"]
    query = select(ads).where(ads.c.org_id == oid, ads.c.paper_id == paper["id"],
                              ads.c.status != "deleted").order_by(ads.c.id)
    if lock:
        query = query.with_for_update()
    current = c.execute(query).mappings().all()
    ids = [ad["id"] for ad in current]
    edited = set(c.scalars(select(audit.c.entity_id).where(
        audit.c.org_id == oid, audit.c.entity_id.in_(ids))))
    edited.update(c.scalars(select(reviews.c.entity_id).where(
        reviews.c.org_id == oid, reviews.c.entity_id.in_(ids), reviews.c.status != "needs_review")))
    return {a["id"]: (a["page_id"], a["bbox"], a["status"],
                      a["id"] not in edited and a["status"] in {"needs_review", "extracted"}
                      and a["dimension_source"] != "manual_correction"
                      and a["detection_source"] in {"heuristic", "visual_grid", "visual_image",
                                                    "visual_panel", "imprint_box", "printed_frame", "yolo_ad"})
            for a in current}


def recheck(c, paper_id, *, apply=False, expected=None):
    """Caller owns the transaction. Keep manually created, edited and reviewed ads."""
    paper = one(c, papers, papers.c.id == paper_id)
    if not paper or paper["status"] != "completed":
        raise ValueError("Choose one completed newspaper")
    oid = paper["org_id"]
    snapshot = _snapshot(c, paper)
    old = {key: status for key, (_, _, status, replace) in snapshot.items() if replace}
    sources = rows(c, pages, pages.c.paper_id == paper_id, pages.c.org_id == oid)
    if not sources or any(not p["image_id"] or p["status"] != "completed" for p in sources):
        raise ValueError("Incomplete page renders")
    batches = []
    for pg in sorted(sources, key=lambda p: p["number"]):
        keep = [box for page_id, box, _, replace in snapshot.values()
                if not replace and page_id == pg["id"] and box]
        keep.extend(b["bbox"] for b in rows(c, blocks, blocks.c.page_id == pg["id"],
                    blocks.c.reading_order == 9000, blocks.c.kind == "other") if b["bbox"])
        batch = prepare_page(c, paper, pg, keep, ads_only=True)
        batches.append(batch)
        print("Page", pg["number"], [(a["advertiser"], [round(x) for x in a["bbox"]])
                                     for a in batch.records[ads]])
    new = [a["id"] for b in batches for a in b.records[ads]]
    counts = (len(old), len(new))
    if not apply:
        return counts
    if expected != counts:
        raise ValueError("Detection counts changed. Check the preview before applying.")
    lock_org(c, oid)
    if _snapshot(c, paper, lock=True) != snapshot:
        raise ValueError("Advertisements changed during recheck")
    # Keep the previous evidence, crops and statuses recoverable.
    c.execute(ads.update().where(ads.c.org_id == oid, ads.c.paper_id == paper_id,
                                 ads.c.id.in_(old)).values(status="deleted"))
    c.execute(reviews.update().where(reviews.c.org_id == oid, reviews.c.entity_id.in_(old),
                                     reviews.c.entity_type == "advertisement",
                                     reviews.c.status == "needs_review").values(status="superseded"))
    linked = select(evidence.c.block_id).where(evidence.c.org_id == oid, evidence.c.entity_id.in_(old))
    preserved = select(evidence.c.block_id).where(evidence.c.org_id == oid,
                                                 evidence.c.entity_id.in_(snapshot.keys() - old.keys()))
    c.execute(blocks.update().where(
        blocks.c.org_id == oid, blocks.c.page_id.in_([p["id"] for p in sources]),
        blocks.c.kind == "advertisement", blocks.c.id.in_(linked), ~blocks.c.id.in_(preserved),
    ).values(kind=case((blocks.c.reading_order >= 1000, "other"),
                       (blocks.c.text == "", "image"), else_="text")))
    for batch in batches:
        if batch.records[ads]:
            batch.flush(c)
    add(c, audit, org_id=oid, entity_id=paper_id, action="advertisement.recheck",
        before={"statuses": old}, after={"ids": new})
    return counts


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("paper_id", type=UUID)
    parser.add_argument("--apply", type=int, nargs=2, metavar=("OLD_COUNT", "NEW_COUNT"))
    args = parser.parse_args()
    with engine.begin() as connection:
        counts = recheck(connection, str(args.paper_id), apply=bool(args.apply),
                         expected=tuple(args.apply or ()))
    print("Applied" if args.apply else "Preview", *counts)
