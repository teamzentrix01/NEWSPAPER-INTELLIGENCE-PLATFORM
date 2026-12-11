"""Return unverified image-only offline ad guesses to block review."""
from argparse import ArgumentParser
from uuid import UUID

from sqlalchemy import select
from app.db import add, ads, audit, blocks, change, contacts, engine, evidence, matches, one, reviews, rows, runs


def repair(paper_id):
    corrected = 0
    with engine.begin() as c:
        candidates = c.execute(select(ads).where(
            ads.c.paper_id == paper_id, ads.c.text == "", ads.c.headline == "Image region",
            ads.c.status == "needs_review", ads.c.company_id.is_(None),
        ).with_for_update()).mappings().all()
        for ad in candidates:
            aid = ad["id"]
            sources = rows(c, evidence, evidence.c.entity_id == aid)
            if len(sources) != 1:
                continue
            src = sources[0]
            run = one(c, runs, runs.c.id == src["run_id"])
            block = one(c, blocks, blocks.c.id == src["block_id"])
            if not run or (run["provider"], run["model"]) != ("local", "rules-v1"):
                continue
            if not block or block["text"] or block["kind"] != "advertisement":
                continue
            tasks = rows(c, reviews, reviews.c.entity_id.in_([aid, block["id"]]))
            if any(t["status"] != "needs_review" or t["entity_type"] == "block" for t in tasks):
                continue
            if one(c, contacts, contacts.c.ad_id == aid) or one(c, matches, matches.c.ad_id == aid):
                continue
            add(c, audit, org_id=ad["org_id"], action="ad.image_to_review", entity_id=aid,
                before={"ad": dict(ad, created_at=str(ad["created_at"])),
                        "block_id": block["id"], "run_id": run["id"]},
                after={"kind": "image"})
            c.execute(reviews.delete().where(reviews.c.entity_type == "advertisement", reviews.c.entity_id == aid))
            c.execute(evidence.delete().where(evidence.c.id == src["id"]))
            c.execute(ads.delete().where(ads.c.id == aid))
            change(c, blocks, block["id"], kind="image")
            add(c, reviews, org_id=ad["org_id"], entity_type="block", entity_id=block["id"],
                reason="Classification required", status="needs_review")
            corrected += 1
    return corrected


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("paper_id", type=UUID)
    print("Moved to image review:", repair(str(parser.parse_args().paper_id)))
