import os
from datetime import datetime, timezone, timedelta
import hashlib
import time
import pymupdf as fitz
from sqlalchemy import select, func
from sqlalchemy.exc import OperationalError
from .db import (
    add,
    assets,
    change,
    doc,
    engine,
    errors,
    exports,
    jobs,
    one,
    pages,
    papers,
    rows,
    sources,
    steps,
    performance_metrics,
)
from . import storage, ingest
from .extract import extract_page, analyze_page
from .report import workbook
from .performance import attach, current, detach, measure

def locked(c, jid):
    return c.execute(select(jobs).where(jobs.c.id == jid).with_for_update()).mappings().one()


def prepare(c, j):
    p = one(c, papers, papers.c.id == j["paper_id"])
    if not p["asset_id"]:
        data = ingest.fetch_url(p["source_url"])
        digest = hashlib.sha256(data).hexdigest()
        ingest.lock_org(c, p["org_id"])
        prior = one(c, papers, papers.c.org_id == p["org_id"], papers.c.file_hash == digest)
        if prior:
            change(c, papers, p["id"], status="duplicate")
            change(c, jobs, j["id"], stage="duplicate:" + prior["id"], status="completed")
            return None, None
        aid = storage.put(c, p["org_id"], data, "application/pdf")
        change(c, papers, p["id"], asset_id=aid, file_hash=digest)
    else:
        data = storage.read(one(c, assets, assets.c.id == p["asset_id"]))
    with measure("pdf_open_seconds"):
        doc = fitz.open(stream=data, filetype="pdf")
    if doc.needs_pass or not 0 < doc.page_count <= ingest.MAX_PAGES:
        doc.close()
        raise ValueError("Encrypted, empty or oversized page count")
    metrics = current()
    if metrics is not None:
        metrics["total_pages"] = doc.page_count
    if p["total_pages"] is None:
        for n in range(1, doc.page_count + 1):
            pid = add(c, pages, org_id=p["org_id"], paper_id=p["id"], number=n, status="queued")
            for stage in ("extract", "analyze"):
                add(
                    c,
                    steps,
                    org_id=p["org_id"],
                    job_id=j["id"],
                    page_id=pid,
                    stage=stage,
                    status="queued",
                )
    change(c, papers, p["id"], total_pages=doc.page_count, status="processing")
    change(c, jobs, j["id"], status="processing", stage="pages", total=doc.page_count)
    return p, doc


def process(jid):
    doc = None
    active = None
    stage = "ingest"
    job_metrics = {"job_started_at": time.time()}
    job_token = attach(job_metrics)
    page_metrics = None
    prior_elapsed = 0.0
    try:
        with engine.begin() as c:
            j = locked(c, jid)
            if j["status"] in ("completed", "failed"):
                return
            if j["kind"] == "export":
                stage = "export"
                ex = one(c, exports, exports.c.id == j["export_id"])
                with measure("excel_generation_seconds"):
                    aid = workbook(c, ex)
                change(c, exports, ex["id"], status="completed", asset_id=aid)
                change(c, jobs, jid, status="completed", stage=stage, done=1, total=1)
                job_metrics["elapsed_seconds"] = time.time() - job_metrics.pop("job_started_at", time.time())
                job_metrics["recorded_at"] = time.time()
                add(c, performance_metrics, org_id=j["org_id"], job_id=jid,
                    page_id=None, kind="job", data=job_metrics)
                return
            paper, doc = prepare(c, j)
            if doc is None:
                return
            unfinished = sorted(
                rows(c, pages, pages.c.paper_id == paper["id"], pages.c.status != "completed"),
                key=lambda pg: pg["number"],
            )
            # Process a complete normal newspaper in one local task. This
            # avoids repeated PDF/database setup for every four-page batch.
            batch_size = max(1, int(os.getenv("PAGES_PER_TASK", str(ingest.MAX_PAGES))))
            page_list = unfinished[:batch_size]
        for pg in page_list:
            active = pg["id"]
            with engine.connect() as c:
                previous = rows(c, performance_metrics,
                    performance_metrics.c.job_id == jid,
                    performance_metrics.c.page_id == active,
                    performance_metrics.c.kind == "page")
            prior_page = max(previous, key=lambda item: item["data"].get("recorded_at", 0))["data"] if previous else {}
            page_metrics = dict(prior_page)
            prior_elapsed = page_metrics.pop("elapsed_seconds", 0.0)
            page_metrics.pop("recorded_at", None)
            page_metrics.pop("failed", None)
            page_metrics["page_number"] = pg["number"]
            page_metrics["started_at"] = time.time()
            page_token = attach(page_metrics)
            for stage in ("extract", "analyze"):
                for attempt in range(3):
                    try:
                        with engine.begin() as c:
                            state = locked(c, jid)
                            if state["status"] in ("failed", "completed"):
                                return
                            step = one(
                                c,
                                steps,
                                steps.c.job_id == jid,
                                steps.c.page_id == active,
                                steps.c.stage == stage,
                            )
                            if step["status"] == "completed":
                                break
                            if stage == "extract":
                                extract_page(c, paper, pg, doc[pg["number"] - 1])
                            else:
                                analyze_page(c, paper, one(c, pages, pages.c.id == active))
                            change(c, steps, step["id"], status="completed", attempts=step["attempts"] + 1)
                            change(c, jobs, jid, stage=stage, done=state["done"] + int(stage == "analyze"))
                            if stage == "analyze":
                                stored_page_metrics = dict(page_metrics)
                                stored_page_metrics["elapsed_seconds"] = prior_elapsed + time.time() - page_metrics["started_at"]
                                stored_page_metrics.pop("started_at", None)
                                stored_page_metrics["recorded_at"] = time.time()
                                add(c, performance_metrics, org_id=paper["org_id"], job_id=jid,
                                    page_id=active, kind="page", data=stored_page_metrics)
                        break
                    except OperationalError:
                        if attempt == 2:
                            raise
                        time.sleep(1.5 * (attempt + 1))
            detach(page_token)
            active = None
        with engine.begin() as c:
            latest = locked(c, jid)
            if latest["status"] in ("failed", "completed"):
                return
            remaining = c.execute(
                select(func.count())
                .select_from(pages)
                .where(pages.c.paper_id == paper["id"], pages.c.status != "completed")
            ).scalar_one()
            if remaining:
                change(c, jobs, jid, status="queued", stage="pages", dispatch_lease=None)
            else:
                change(c, papers, paper["id"], status="completed")
                change(c, jobs, jid, status="completed", stage="finished")
        job_metrics["elapsed_seconds"] = time.time() - job_metrics["job_started_at"]
        job_metrics.pop("job_started_at", None)
        job_metrics["recorded_at"] = time.time()
        with engine.begin() as c:
            add(c, performance_metrics, org_id=j["org_id"], job_id=jid,
                page_id=None, kind="job", data=job_metrics)
    except Exception as exc:
        with engine.begin() as c:
            j = locked(c, jid)
            if j["status"] == "completed":
                return
            msg = (
                str(exc)[:400] or type(exc).__name__
            )
            add(c, errors, org_id=j["org_id"], job_id=jid, page_id=active, stage=stage, message=msg)
            change(c, jobs, jid, status="failed", stage=stage)
            if active:
                change(c, pages, active, status="failed")
                step = one(
                    c, steps, steps.c.job_id == jid, steps.c.page_id == active, steps.c.stage == stage
                )
                change(c, steps, step["id"], status="failed", attempts=step["attempts"] + 1)
                if page_metrics is not None:
                    page_metrics["elapsed_seconds"] = prior_elapsed + time.time() - page_metrics.pop("started_at", time.time())
                    page_metrics["failed"] = True
                    page_metrics["recorded_at"] = time.time()
                    add(c, performance_metrics, org_id=j["org_id"],
                        job_id=jid, page_id=active, kind="page", data=page_metrics)
            if j["paper_id"]:
                change(c, papers, j["paper_id"], status="failed")
            if j["export_id"]:
                change(c, exports, j["export_id"], status="failed")
            job_metrics["elapsed_seconds"] = time.time() - job_metrics.pop("job_started_at", time.time())
            job_metrics["recorded_at"] = time.time()
            add(c, performance_metrics, org_id=j["org_id"], job_id=jid,
                page_id=None, kind="job", data=job_metrics)
            import logging

            logging.getLogger(__name__).warning(
                "job_failed job=%s stage=%s page=%s error=%s", jid, stage, active, msg
            )
    finally:
        if doc is not None:
            doc.close()
        detach(job_token)


def dispatch():
    now = datetime.now(timezone.utc)
    with engine.begin() as c:
        query = (
            select(jobs.c.id)
            .where(
                jobs.c.status == "queued",
                jobs.c.dispatch_lease.is_(None) | (jobs.c.dispatch_lease <= now),
            )
            .order_by(jobs.c.created_at)
            .limit(100)
            .with_for_update(skip_locked=True)
        )
        pending = c.execute(query).scalars().all()
        if pending:
            c.execute(
                jobs.update()
                .where(jobs.c.id.in_(pending))
                .values(dispatch_lease=now + timedelta(minutes=3))
            )
    for jid in pending:
        process(jid)


def schedule():
    now = datetime.now(timezone.utc)
    with engine.begin() as c:
        due = (
            c.execute(
                select(sources)
                .where(sources.c.enabled == 1, sources.c.next_check <= now)
                .with_for_update(skip_locked=True)
            )
            .mappings()
            .all()
        )
        for source in due:
            ingest.intake(c, source["org_id"], source["name"], None, now.date(), source=source)
            change(c, sources, source["id"], next_check=now + timedelta(hours=source["interval_hours"]))
