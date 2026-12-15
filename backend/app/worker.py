import os
import logging
import multiprocessing
from multiprocessing.connection import wait
from concurrent.futures.process import BrokenProcessPool
from uuid import uuid4
from datetime import datetime, timezone, timedelta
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


class _Cancelled(Exception):
    """Roll back any page writes racing with a newer upload."""


def _is_processing(jid):
    with engine.connect() as c:
        return c.scalar(select(jobs.c.status).where(jobs.c.id == jid)) == "processing"


def _commit_progress(c, jid, stage, *, parallel=False):
    result = c.execute(jobs.update().where(
        jobs.c.id == jid, jobs.c.status == "processing"
    ).values(done=jobs.c.done + int(stage == "analyze"), dispatch_lease=_lease(),
             stage="parallel" if parallel else stage))
    if result.rowcount != 1:
        raise _Cancelled


def _lease():
    return datetime.now(timezone.utc) + timedelta(minutes=3)


def locked(c, jid):
    return c.execute(select(jobs).where(jobs.c.id == jid).with_for_update()).mappings().one()


def prepare(c, j):
    p = one(c, papers, papers.c.id == j["paper_id"])
    if not p["asset_id"]:
        data = ingest.fetch_url(p["source_url"])
        aid = storage.put(c, p["org_id"], data, "application/pdf")
        change(c, papers, p["id"], asset_id=aid)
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
        page_rows = [dict(id=str(uuid4()), org_id=p["org_id"], paper_id=p["id"],
                          number=n, status="queued") for n in range(1, doc.page_count+1)]
        c.execute(pages.insert(), page_rows)
        c.execute(steps.insert(), [
            dict(id=str(uuid4()), org_id=p["org_id"], job_id=j["id"],
                 page_id=row["id"], stage=stage, status="queued")
            for row in page_rows for stage in ("extract", "analyze")
        ])
    change(c, papers, p["id"], total_pages=doc.page_count, status="processing")
    change(c, jobs, j["id"], status="processing", stage="pages", total=doc.page_count,
           dispatch_lease=_lease())
    return p, doc


def _page_count_limit():
    # Separate processes keep PyMuPDF and native OCR state thread-confined.
    # SQLite has one writer and the test runner uses single-process mocks.
    if engine.dialect.name != "postgresql":
        return 1
    cpu = os.cpu_count() or 2
    # Windows spawns a separate copy of native OCR libraries in every child.
    default = min(2 if os.name == "nt" else 4, max(1, cpu // 2))
    if os.getenv("YOLO_MODEL") or os.getenv("AD_YOLO_ENABLED") == "1":
        default = 1
    return min(cpu, max(1, int(os.getenv("PAGE_WORKERS", str(default)))))


def _scan_workers(pdf, page_list, workers):
    """Don't load two full inference pipelines on a memory-constrained PC."""
    if workers <= 1 or os.getenv("PAGE_WORKERS"):
        return workers
    if all(pdf[pg["number"] - 1].get_text().strip() for pg in page_list):
        return workers
    try:
        import psutil

        # Leave room for the browser, OS and temporary recognition batches.
        available = psutil.virtual_memory().available
        return min(workers, max(1, available // (2 * 1024**3)))
    except (ImportError, OSError):
        return 1 if os.name == "nt" else workers


def _page_task(jid, paper, pg, source, parallel=True):
    """Each child opens its own PDF and connections. Only lock this page's step."""
    metrics = {"page_number": pg["number"], "started_at": time.time()}
    token = attach(metrics)
    stage = "extract"
    try:
        for stage in ("extract", "analyze"):
            for attempt in range(3):
                try:
                    with engine.begin() as c:
                        if c.scalar(select(jobs.c.status).where(jobs.c.id == jid)) != "processing":
                            raise _Cancelled
                        step = c.execute(select(steps).where(
                            steps.c.job_id == jid, steps.c.page_id == pg["id"],
                            steps.c.stage == stage).with_for_update()).mappings().one()
                        if step["status"] == "completed":
                            break
                        if stage == "extract":
                            with fitz.open(stream=storage.read(source), filetype="pdf") as pdf:
                                extract_page(c, paper, pg, pdf[pg["number"] - 1])
                        else:
                            analyze_page(c, paper, one(c, pages, pages.c.id == pg["id"]))
                        change(c, steps, step["id"], status="completed", attempts=step["attempts"]+1)
                        if stage == "analyze":
                            snapshot = dict(metrics)
                            snapshot["elapsed_seconds"] = time.time() - snapshot.pop("started_at")
                            snapshot["recorded_at"] = time.time()
                            add(c, performance_metrics, org_id=paper["org_id"], job_id=jid,
                                page_id=pg["id"], kind="page", data=snapshot)
                        _commit_progress(c, jid, stage, parallel=parallel)
                    break
                except OperationalError:
                    if attempt == 2:
                        raise
                    time.sleep(1.5 * (attempt+1))
        return None
    except _Cancelled:
        raise
    except Exception as exc:
        return pg["id"], stage, metrics, str(exc)[:400]
    finally:
        detach(token)


def _run_pages(result, jid, paper, batch, source, parallel):
    with result:
        try:
            for pg in batch:
                failure = _page_task(jid, paper, pg, source, parallel)
                if failure:
                    result.send(failure)
                    return
        except _Cancelled:
            pass
        result.send(None)


def _parallel_pages(jid, paper, page_list, source, workers):
    # Each process belongs only to this job. A running native OCR call cannot
    # be cancelled via Future.cancel(), so keep handles to the actual children.
    ctx = multiprocessing.get_context("spawn")
    children = {}
    pending = set()
    try:
        for index in range(workers):
            reader, writer = ctx.Pipe(duplex=False)
            child = ctx.Process(target=_run_pages, args=(
                writer, jid, paper, page_list[index::workers], source, workers > 1,
            ))
            try:
                child.start()
            finally:
                writer.close()
            children[reader] = child
            pending.add(reader)
        while pending:
            for reader in wait(pending, timeout=1):
                try:
                    failure = reader.recv()
                except EOFError as exc:
                    raise BrokenProcessPool("Page worker exited unexpectedly") from exc
                pending.remove(reader)
                if failure:
                    return failure
            if pending and not _is_processing(jid):
                raise _Cancelled
    finally:
        for reader, child in children.items():
            reader.close()
            if reader in pending and child.is_alive():
                child.terminate()
            child.join()
            child.close()


def process(jid, *, interruptible=False):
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
            if j["status"] in ("completed", "failed", "cancelled"):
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
            workers = min(len(page_list), _page_count_limit())
            workers = _scan_workers(doc, page_list, workers)
            job_metrics["page_workers"] = workers
            use_children = workers > 1 or (workers == 1 and interruptible)
            if use_children:
                asset_id = paper["asset_id"] or one(c, papers, papers.c.id == paper["id"])["asset_id"]
                source = dict(one(c, assets, assets.c.id == asset_id))
                if workers > 1:
                    change(c, jobs, jid, stage="parallel")
        if use_children:
            stage = "parallel" if workers > 1 else "pages"
            try:
                failure = _parallel_pages(jid, dict(paper), page_list, source, workers)
            except BrokenProcessPool:
                # The serial loop below checks each committed step before retrying.
                logging.getLogger(__name__).warning(
                    "Page worker exited for job %s, resuming serially", jid, exc_info=True
                )
            else:
                if failure:
                    active, stage, page_metrics, message = failure
                    raise RuntimeError(message)
                page_list = []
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
                            if c.scalar(select(jobs.c.status).where(jobs.c.id == jid)) != "processing":
                                raise _Cancelled
                            step = c.execute(select(steps).where(
                                steps.c.job_id == jid,
                                steps.c.page_id == active,
                                steps.c.stage == stage,
                            ).with_for_update()).mappings().one()
                            if step["status"] == "completed":
                                break
                            if stage == "extract":
                                extract_page(c, paper, pg, doc[pg["number"] - 1])
                            else:
                                analyze_page(c, paper, one(c, pages, pages.c.id == active))
                            change(c, steps, step["id"], status="completed", attempts=step["attempts"] + 1)
                            _commit_progress(c, jid, stage)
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
            if latest["status"] != "processing":
                return
            remaining = c.execute(
                select(func.count())
                .select_from(pages)
                .where(pages.c.paper_id == paper["id"], pages.c.status != "completed")
            ).scalar_one()
            if remaining:
                change(c, jobs, jid, status="queued", stage="pages", dispatch_lease=None)
            else:
                header = c.scalar(select(func.substr(pages.c.text, 1, 240)).where(
                    pages.c.paper_id == paper["id"], pages.c.number == 1))
                change(c, papers, paper["id"], status="completed",
                       **ingest.issue_metadata(paper, header or ""))
                change(c, jobs, jid, status="completed", stage="finished")
        job_metrics["elapsed_seconds"] = time.time() - job_metrics["job_started_at"]
        job_metrics.pop("job_started_at", None)
        job_metrics["recorded_at"] = time.time()
        with engine.begin() as c:
            add(c, performance_metrics, org_id=j["org_id"], job_id=jid,
                page_id=None, kind="job", data=job_metrics)
    except _Cancelled:
        return
    except Exception as exc:
        with engine.begin() as c:
            j = locked(c, jid)
            if j["status"] in ("completed", "cancelled"):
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
            logging.getLogger(__name__).warning(
                "job_failed job=%s stage=%s page=%s error=%s", jid, stage, active, msg
            )
    finally:
        if doc is not None:
            doc.close()
        detach(job_token)


def _claim_job(c):
    # Active workers lock individual steps. Skip them during recovery.
    now = datetime.now(timezone.utc)
    eligible = (jobs.c.status == "queued") | (
        (jobs.c.status == "processing") & jobs.c.paper_id.is_not(None)
    )
    query = (select(jobs.c.id, jobs.c.status)
             .where(eligible, jobs.c.dispatch_lease.is_(None) | (jobs.c.dispatch_lease <= now))
             .order_by((jobs.c.status == "queued").desc(), jobs.c.created_at)
             .limit(1).with_for_update(skip_locked=True))
    row = c.execute(query).first()
    if row is None:
        return None
    if row.status == "processing":
        unfinished = (steps.c.job_id == row.id) & (steps.c.status != "completed")
        count = c.scalar(select(func.count()).select_from(steps).where(unfinished))
        available = c.scalars(select(steps.c.id).where(unfinished)
                              .with_for_update(skip_locked=True)).all()
        if len(available) != count:
            # Let the next poll consider other interrupted jobs.
            change(c, jobs, row.id, dispatch_lease=_lease())
            return None
    change(c, jobs, row.id, dispatch_lease=_lease())
    return row.id


def dispatch():
    # Claim only what this runner can start before its lease expires.
    with engine.begin() as c:
        jid = _claim_job(c)
    if jid is not None:
        process(jid, interruptible=True)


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
