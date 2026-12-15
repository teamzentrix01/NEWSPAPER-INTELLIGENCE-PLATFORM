import asyncio
import json
from datetime import date, datetime, timezone
from uuid import UUID
from typing import Literal
from fastapi import BackgroundTasks, FastAPI, Depends, HTTPException, UploadFile, File, Form, Query, Request, Response
from fastapi.responses import StreamingResponse, RedirectResponse, JSONResponse
from pydantic import BaseModel, Field, ConfigDict
from sqlalchemy import select, or_, func
from sqlalchemy.exc import IntegrityError, OperationalError
import os
import threading
import time
from contextlib import asynccontextmanager
from .db import (
    add,
    ads,
    aliases,
    articles,
    assets,
    audit,
    blocks,
    change,
    companies,
    contacts,
    engine,
    errors,
    evidence,
    exports,
    jobs,
    links,
    matches,
    members,
    merges,
    one,
    pages,
    performance_metrics,
    papers,
    paragraphs,
    reviews,
    rows,
    runs,
    sources,
    steps,
    users,
)
from . import ad_intelligence, ad_master, ingest, storage, security, topic_store
from .intelligence import Finding
from .extract import save_finding

def inline_processing():
    # With the local dispatcher active, only it should claim queued work.
    return (os.getenv("LOCAL_WORKER_ENABLED", "1") != "1"
            and os.getenv("LOCAL_INLINE_PROCESSING", "0") == "1")


def local_runner(stop_event=None):
    from .worker import dispatch, schedule

    last_schedule = 0.0
    while stop_event is None or not stop_event.is_set():
        try:
            dispatch()
            if time.monotonic() - last_schedule >= 60:
                schedule()
                last_schedule = time.monotonic()
        except Exception:
            import logging

            logging.getLogger(__name__).exception("Local job runner failed")
        if stop_event is not None:
            stop_event.wait(2)
        else:
            time.sleep(2)


@asynccontextmanager
async def lifespan(_app):
    stop_event = threading.Event()
    thread = None
    if os.getenv("LOCAL_WORKER_ENABLED", "1") == "1":
        thread = threading.Thread(
            target=local_runner, args=(stop_event,), name="newspaper-local-worker", daemon=True
        )
        thread.start()
    try:
        yield
    finally:
        stop_event.set()
        if thread is not None:
            thread.join(timeout=5)


app = FastAPI(title="Newspaper Intelligence", version="1.0", lifespan=lifespan)


@app.exception_handler(OperationalError)
async def database_unavailable(_request: Request, _exc: OperationalError):
    """Return an actionable response when the configured database is offline."""
    return JSONResponse(
        status_code=503,
        content={"detail": "Database is temporarily unavailable. Check DATABASE_URL/DATABASE_HOSTADDR."},
        headers={"Retry-After": "15"},
    )


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Login(Input):
    email: str
    password: str
    organization_id: UUID | None = None


class UserIn(Input):
    email: str
    password: str = Field(min_length=12)
    role: Literal["admin", "analyst", "viewer"]


class SourceIn(Input):
    name: str
    url: str
    interval_hours: int | None = Field(default=None, ge=1, le=8760)


class UrlIn(Input):
    url: str
    name: str
    edition: str | None = None
    publication_date: date | None = None


class ReportIn(Input):
    newspaper_ids: list[UUID] = Field(min_length=1, max_length=100)


class CompanyEdit(Input):
    name: str | None = None
    industry: str | None = None
    city: str | None = None
    state: str | None = None
    country: str | None = None
    website: str | None = None


class AdEdit(Input):
    advertiser: str | None = None
    primary_category: str | None = None
    sub_category: str | None = None
    ad_type: str | None = None
    color_mode: Literal["Color", "Black and White"] | None = None
    actual_ad_size: str | None = None
    width_cm: float | None = None
    height_cm: float | None = None
    area_sq_cm: float | None = None
    ad_size_display: str | None = None
    company_id: UUID | None = None
    status: str | None = None
    bbox: list[float] | None = None
    text: str | None = None
    ocr_clean: str | None = None


class ManualAdIn(Input):
    page_id: UUID
    bbox: list[float] = Field(min_length=4, max_length=4)
    advertiser: str | None = None
    text: str | None = None
    mark_as: Literal["advertisement", "editorial"] = "advertisement"


class ManualExtractIn(Input):
    regions: list[list[float]] = Field(min_length=1, max_length=100)


class ReviewEdit(Input):
    text: str | None = None
    category: Literal["regular_news", "important_news", "editorial", "sponsored"] | None = None
    company_id: UUID | None = None
    finding: Finding | None = None


def scoped(c, t, key, oid):
    item = one(c, t, t.c.id == str(key), t.c.org_id == oid)
    if item is None:
        raise HTTPException(404, "Record not found")
    return dict(item)


def auth(req: Request):
    try:
        val = req.headers.get("authorization", "").removeprefix("Bearer ") or req.cookies.get(
            "session", ""
        )
        claim = security.verify(val, "session")
    except (ValueError, KeyError):
        raise HTTPException(401, "Sign in required")
    with engine.connect() as c:
        member = one(c, members, members.c.user_id == claim["uid"], members.c.org_id == claim["oid"])
        if not member:
            raise HTTPException(401, "Membership unavailable")
        return dict(member)


def edit(u=Depends(auth)):
    if u["role"] == "viewer":
        raise HTTPException(403, "Analyst access required")
    return u


def admin(u=Depends(edit)):
    if u["role"] != "admin":
        raise HTTPException(403, "Administrator access required")
    return u


def log(c, u, action, key, before=None, after=None):
    add(
        c,
        audit,
        org_id=u["org_id"],
        user_id=u["user_id"],
        action=action,
        entity_id=key,
        before=before,
        after=after,
    )


@app.get("/health")
def health():
    with engine.connect() as c:
        c.execute(select(1))
    return {"database": "ok"}


@app.post("/api/auth/login")
def login(body: Login, response: Response):
    with engine.connect() as c:
        user = one(c, users, users.c.email == body.email.strip().casefold())
        if not user or not security.password_ok(body.password, user["password_hash"]):
            raise HTTPException(401, "Invalid credentials")
        if body.organization_id is not None:
            membership = one(
                c,
                members,
                members.c.user_id == user["id"],
                members.c.org_id == str(body.organization_id),
            )
            oid = str(body.organization_id) if membership else None
        else:
            memberships = rows(c, members, members.c.user_id == user["id"])
            oid = memberships[0]["org_id"] if len(memberships) == 1 else None
        if not oid:
            raise HTTPException(401, "Invalid credentials")
        val = security.token("session", 28800, uid=user["id"], oid=oid)
        response.set_cookie(
            "session",
            val,
            httponly=True,
            samesite="strict",
            secure=os.getenv("COOKIE_SECURE", "1") == "1",
            max_age=28800,
        )
        return {"access_token": val, "token_type": "bearer"}


@app.post("/api/users", status_code=201)
def create_user(body: UserIn, u=Depends(admin)):
    with engine.begin() as c:
        email = body.email.strip().casefold()
        if one(c, users, users.c.email == email):
            raise HTTPException(409, "Email already registered")
        key = add(c, users, email=email, password_hash=security.password_hash(body.password))
        add(c, members, org_id=u["org_id"], user_id=key, role=body.role)
        log(c, u, "user.create", key, after={"role": body.role})
        return {"id": key}


@app.post("/api/sources", status_code=201)
def create_source(body: SourceIn, u=Depends(admin)):
    from urllib.parse import urlsplit

    if urlsplit(body.url).scheme != "https":
        raise HTTPException(422, "HTTPS URL required")
    with engine.begin() as c:
        key = add(
            c,
            sources,
            org_id=u["org_id"],
            **body.model_dump(),
            next_check=datetime.now(timezone.utc) if body.interval_hours else None
        )
        log(c, u, "source.create", key)
        return {"id": key}


class ScheduleEdit(Input):
    enabled: bool
    interval_hours: int | None = Field(default=None, ge=1, le=8760)


@app.patch("/api/sources/{sid}")
def update_schedule(sid: UUID, body: ScheduleEdit, u=Depends(admin)):
    with engine.begin() as c:
        src = scoped(c, sources, sid, u["org_id"])
        change(
            c,
            sources,
            src["id"],
            enabled=int(body.enabled),
            interval_hours=body.interval_hours,
            next_check=datetime.now(timezone.utc) if body.enabled and body.interval_hours else None,
        )
        log(c, u, "source.schedule", src["id"], after=body.model_dump())
        return scoped(c, sources, sid, u["org_id"])


@app.get("/api/sources/{sid}/runs")
def source_history(sid: UUID, u=Depends(auth)):
    with engine.connect() as c:
        scoped(c, sources, sid, u["org_id"])
        query = (
            select(jobs)
            .join(papers, papers.c.id == jobs.c.paper_id)
            .where(papers.c.source_id == str(sid), jobs.c.org_id == u["org_id"])
        )
        return [
            dict(r) for r in c.execute(query.order_by(jobs.c.created_at.desc()).limit(200)).mappings()
        ]


@app.post("/api/newspapers/upload", status_code=202)
def upload(
    file: UploadFile = File(),
    name: str = Form(),
    edition: str | None = Form(None),
    publication_date: date | None = Form(None),
    background_tasks: BackgroundTasks = None,
    u=Depends(edit),
):
    data = file.file.read(ingest.MAX_BYTES + 1)
    try:
        with engine.begin() as c:
            result = ingest.intake(
                c,
                u["org_id"],
                name,
                edition,
                publication_date,
                data=data,
                user_id=u["user_id"],
            )
        if inline_processing() and background_tasks:
            from .worker import process

            background_tasks.add_task(process, result["job_id"], interruptible=True)
        return result
    except ValueError as exc:
        raise HTTPException(422, str(exc))


@app.post("/api/newspapers/ingest-url", status_code=202)
def ingest_url(body: UrlIn, background_tasks: BackgroundTasks = None, u=Depends(edit)):
    with engine.begin() as c:
        src = one(
            c,
            sources,
            sources.c.org_id == u["org_id"],
            sources.c.url == body.url,
            sources.c.enabled == 1,
        )
        if not src:
            raise HTTPException(422, "Register an authorized direct PDF source first")
        result = ingest.intake(
            c,
            u["org_id"],
            body.name,
            body.edition,
            body.publication_date,
            source=src,
            user_id=u["user_id"],
        )
    if inline_processing() and background_tasks:
        from .worker import process

        background_tasks.add_task(process, result["job_id"], interruptible=True)
    return result


def list_route(path, t):
    @app.get("/api/" + path, name="list_" + path)
    def listing(
        q: str = "",
        limit: int = Query(50, ge=1, le=200),
        offset: int = Query(0, ge=0),
        sort: Literal["newest", "oldest"] = "newest",
        newspaper_id: UUID | None = None,
        page_id: UUID | None = None,
        company_id: UUID | None = None,
        category: str | None = None,
        language: str | None = None,
        ad_type: str | None = None,
        primary_category: str | None = None,
        sub_category: str | None = None,
        color_mode: str | None = None,
        publication_date: date | None = None,
        publication_date_from: date | None = None,
        publication_date_to: date | None = None,
        edition: str | None = None,
        publication: str | None = None,
        city: str | None = None,
        status: str | None = None,
        min_area: float | None = None,
        min_area_sq_cm: float | None = None,
        min_confidence: float | None = None,
        min_importance: float | None = None,
        u=Depends(auth),
    ):
        stmt = select(t).where(t.c.org_id == u["org_id"])
        if t is ads:
            stmt = stmt.where(ads.c.status != "deleted")
        elif t is reviews:
            stmt = stmt.where(reviews.c.status != "superseded")
        for k, v in dict(
            paper_id=newspaper_id,
            page_id=page_id,
            company_id=company_id,
            category=category,
            language=language,
            ad_type=ad_type,
            primary_category=primary_category,
            sub_category=sub_category,
            color_mode=color_mode,
            status=status,
        ).items():
            if v is not None and k in t.c:
                stmt = stmt.where(t.c[k] == str(v))
        if newspaper_id and t is papers:
            stmt = stmt.where(t.c.id == str(newspaper_id))
        if min_area is not None and t is ads:
            stmt = stmt.where(t.c.area >= min_area)
        if min_area_sq_cm is not None and t is ads and "area_sq_cm" in t.c:
            stmt = stmt.where(t.c.area_sq_cm >= min_area_sq_cm)
        if min_confidence is not None and "confidence" in t.c:
            stmt = stmt.where(t.c.confidence >= min_confidence)
        if min_importance is not None and t is articles:
            stmt = stmt.where(t.c.score >= min_importance)
        if publication_date or edition or publication or publication_date_from or publication_date_to:
            ps = select(papers.c.id).where(papers.c.org_id == u["org_id"])
            if publication_date:
                ps = ps.where(papers.c.publication_date == publication_date)
            if publication_date_from:
                ps = ps.where(papers.c.publication_date >= publication_date_from)
            if publication_date_to:
                ps = ps.where(papers.c.publication_date <= publication_date_to)
            if edition:
                ps = ps.where(papers.c.edition == edition)
            if publication:
                ps = ps.where(papers.c.name.icontains(publication, autoescape=True))
            if t is papers or "paper_id" in t.c:
                stmt = stmt.where((t.c.id if t is papers else t.c.paper_id).in_(ps))
        if city and t is companies:
            stmt = stmt.where(t.c.city == city)
        if city and t is ads:
            stmt = stmt.where(
                t.c.company_id.in_(
                    select(companies.c.id).where(
                        companies.c.city == city, companies.c.org_id == u["org_id"]
                    )
                )
            )
        if q:
            cols = [
                t.c[k]
                for k in (
                    "name",
                    "headline",
                    "advertiser",
                    "advertiser_raw",
                    "client_name_normalized",
                    "text",
                    "summary",
                    "reason",
                    "primary_category",
                    "sub_category",
                )
                if k in t.c
            ]
            if cols:
                stmt = stmt.where(or_(*(v.icontains(q, autoescape=True) for v in cols)))
        order = t.c.created_at.desc() if sort == "newest" else t.c.created_at.asc()
        with engine.connect() as c:
            records = [
                dict(x)
                for x in c.execute(stmt.order_by(order, t.c.id).offset(offset).limit(limit)).mappings()
            ]
            if t is ads and records:
                paper_map = {
                    p["id"]: p
                    for p in rows(
                        c,
                        papers,
                        papers.c.id.in_({r["paper_id"] for r in records}),
                        papers.c.org_id == u["org_id"],
                    )
                }
                page_map = {
                    p["id"]: p
                    for p in rows(
                        c,
                        pages,
                        pages.c.id.in_({r["page_id"] for r in records}),
                        pages.c.org_id == u["org_id"],
                    )
                }
                for record in records:
                    paper = paper_map.get(record["paper_id"], {})
                    page = page_map.get(record["page_id"], {})
                    record["publication"] = paper.get("name")
                    record["edition"] = paper.get("edition")
                    record["issue_date"] = paper.get("publication_date")
                    record["page_number"] = page.get("number")
                    record["notice_label"] = ad_intelligence.notice_label(record["ad_type"])
            return records


for route, t in [
    ("newspapers", papers),
    ("news", articles),
    ("advertisements", ads),
    ("companies", companies),
    ("review-tasks", reviews),
    ("sources", sources),
]:
    list_route(route, t)


@app.get("/api/ad-categories")
def ad_categories(
    q: str = Query("", max_length=150), limit: int = Query(10, ge=1, le=100),
    offset: int = Query(0, ge=0), u=Depends(auth),
):
    with engine.connect() as c:
        return topic_store.list_topics(c, u["org_id"], q, offset, limit)


class TopicIn(Input):
    topic: str
    primary: str
    ad_type: str
    subcategories: dict[str, list[str]]


def _topic_text(value, label):
    text = " ".join(value.split())
    if not text or len(text) > 120 or "\x00" in text or not any(ch.isalnum() for ch in text):
        raise HTTPException(422, f"Enter a valid {label} of up to 120 characters.")
    return text


@app.post("/api/ad-categories", status_code=201)
def create_ad_category(body: TopicIn, u=Depends(edit)):
    if body.ad_type not in ad_intelligence.AD_TYPE_LABELS:
        raise HTTPException(422, "Choose a valid ad type.")
    if not 1 <= len(body.subcategories) <= 30:
        raise HTTPException(422, "Add between 1 and 30 subcategories.")
    groups, names, seen = {}, set(), set()
    for raw_name, raw_keywords in body.subcategories.items():
        name = _topic_text(raw_name, "subcategory")
        name_key = topic_store.normalized(name)
        if name_key in names:
            raise HTTPException(422, "Use different names for each subcategory.")
        names.add(name_key)
        if not 1 <= len(raw_keywords) <= 100:
            raise HTTPException(422, "Each subcategory needs 1 to 100 keywords.")
        keywords = []
        for raw in raw_keywords:
            word = _topic_text(raw, "keyword")
            key = ad_master.keyword_tokens(word)
            if not key:
                raise HTTPException(422, "Use Hindi or English keywords.")
            if key in seen:
                raise HTTPException(422, f"Keyword repeated in this topic: {word}")
            seen.add(key)
            keywords.append(word)
        groups[name] = keywords
    item = dict(topic=_topic_text(body.topic, "topic name"),
                primary=_topic_text(body.primary, "primary category"),
                ad_type=body.ad_type, subcategories=groups)
    oid = u["org_id"]
    values = topic_store.values(item, oid)
    with engine.begin() as c:
        ingest.lock_org(c, oid)
        if c.scalar(select(topic_store.topics.c.id).where(
            topic_store.scope(oid), topic_store.topics.c.name_key == values["name_key"]
        )):
            raise HTTPException(409, "This topic already exists. Choose a different name.")
        key = add(c, topic_store.topics, **values)
        log(c, u, "ad_topic.create", key, after=item)
    return dict(id=key, custom=True, **item)


@app.get("/api/newspapers/{pid}")
def newspaper(pid: UUID, u=Depends(auth)):
    with engine.connect() as c:
        return scoped(c, papers, pid, u["org_id"])


@app.get("/api/newspapers/{pid}/pages")
def get_pages(pid: UUID, u=Depends(auth), compact: bool = False):
    with engine.connect() as c:
        scoped(c, papers, pid, u["org_id"])
        if compact:
            counts = dict(c.execute(select(ads.c.page_id, func.count()).where(
                ads.c.org_id == u["org_id"], ads.c.paper_id == str(pid), ads.c.status != "deleted"
            ).group_by(ads.c.page_id)).all())
            query = select(pages.c.id, pages.c.paper_id, pages.c.number, pages.c.image_id,
                           pages.c.width, pages.c.height).where(pages.c.paper_id == str(pid)).order_by(pages.c.number)
            return [dict(row, ad_count=counts.get(row["id"], 0)) for row in c.execute(query).mappings()]
        return sorted(rows(c, pages, pages.c.paper_id == str(pid)), key=lambda p: p["number"])


@app.post("/api/newspapers/{pid}/reprocess", status_code=202)
def reprocess_newspaper(pid: UUID, background_tasks: BackgroundTasks = None, u=Depends(edit)):
    with engine.begin() as c:
        paper = scoped(c, papers, pid, u["org_id"])
        result = ingest.reprocess(c, paper, u["user_id"])
    if background_tasks and os.getenv("LOCAL_WORKER_ENABLED", "1") != "1":
        from .worker import process

        background_tasks.add_task(process, result["job_id"], interruptible=True)
    return result


@app.get("/api/ad-detection/status")
def ad_detection_status(u=Depends(auth)):
    """Report YOLO Stage A+B readiness without inventing successful detections."""
    from . import ad_yolo

    status = ad_yolo.model_status()
    status["org_id"] = str(u["org_id"])
    return status


@app.get("/api/pages/{pid}/viewer")
def viewer_page(pid: UUID, u=Depends(auth)):
    """Fetch one page's ads without joining every news item and review."""
    from .report import AD_HEADERS, ad_position, ad_row

    with engine.connect() as c:
        pg = scoped(c, pages, pid, u["org_id"])
        paper = scoped(c, papers, pg["paper_id"], u["org_id"])
        columns = [col for col in ads.c if col.name not in {"ocr_lines", "ocr_raw"}]
        query = select(*columns).where(
            ads.c.org_id == u["org_id"],
            ads.c.page_id == str(pid),
            ads.c.status != "deleted",
        )
        records = sorted((dict(row) for row in c.execute(query).mappings()), key=ad_position)
        if records:
            offset = c.scalar(select(func.count()).select_from(ads.join(
                pages, pages.c.id == ads.c.page_id
            )).where(ads.c.paper_id == pg["paper_id"], ads.c.org_id == u["org_id"],
                     ads.c.status != "deleted", pages.c.number < pg["number"]))
            for serial, ad in enumerate(records, offset+1):
                ad["register"] = ad_row(serial, paper, pg, ad, color=ad.get("color_mode"))
        return {"page": pg, "advertisements": records, "columns": AD_HEADERS.split("|")}


@app.post("/api/pages/{pid}/manual-extract")
def manual_extract(pid: UUID, body: ManualExtractIn, u=Depends(edit)):
    """Extract each user-drawn region independently from the page render."""
    from io import BytesIO
    from PIL import Image
    from . import ad_intelligence, ad_ocr

    with engine.connect() as c:
        page = scoped(c, pages, pid, u["org_id"])
        if not page.get("image_id") or not page.get("width") or not page.get("height"):
            raise HTTPException(422, "This page has no rendered image yet")
        asset = one(c, assets, assets.c.id == page["image_id"])
        catalog = topic_store.catalog(c, u["org_id"])
    with ad_master.using_topics(catalog), Image.open(BytesIO(storage.read(asset))) as image:
        sx, sy = image.width / page["width"], image.height / page["height"]
        results = []
        for index, raw in enumerate(body.regions, 1):
            if len(raw) != 4:
                raise HTTPException(422, "Each region must be [x0,y0,x1,y1]")
            x0, y0, x1, y1 = map(float, raw)
            x0, y0 = max(0, x0), max(0, y0)
            x1, y1 = min(float(page["width"]), x1), min(float(page["height"]), y1)
            if x1 - x0 < 4 or y1 - y0 < 4 or x1 <= x0 or y1 <= y0:
                raise HTTPException(422, "Each region must have a positive size")
            crop = image.crop((round(x0 * sx), round(y0 * sy), round(x1 * sx), round(y1 * sy)))
            if not crop.width or not crop.height:
                raise HTTPException(422, "Select a larger region")
            # Use the fast local recognizer when available, outside a DB transaction.
            ocr = ad_ocr.ocr_advertisement_crop(crop)
            article = ad_ocr.news_layout(crop, ocr.get("ocr_lines", []))
            if article is None:
                ocr["ocr_lines"] = ad_ocr.refine_manual_ad(crop, ocr.get("ocr_lines", []))
                ocr["ocr_clean"] = ad_ocr.clean_hindi_spacing("\n".join(r["text"] for r in ocr["ocr_lines"]))
            text = ocr.get("ocr_clean") or ocr.get("ocr_raw") or ""
            enriched = ad_intelligence.enrich_advertisement(
                text, x1 - x0, y1 - y0, crop_image=crop, page=page
            )
            lines = sorted(ocr.get("ocr_lines", []), key=lambda line: (line["bbox"][1], line["bbox"][0]))
            heights = sorted((line["bbox"][3] - line["bbox"][1]) for line in lines)
            median_height = heights[len(heights) // 2] if heights else 1
            elements = []
            for element_index, line in enumerate(lines, 1):
                line_height = line["bbox"][3] - line["bbox"][1]
                text_value = line["text"].strip()
                if not text_value:
                    continue
                if line_height >= median_height * 1.45 or (line["bbox"][1] < crop.height * .18 and len(text_value.split()) <= 16):
                    element_type, size, weight = "headline", "large", "bold"
                elif line_height >= median_height * 1.15 or len(text_value.split()) <= 14:
                    element_type, size, weight = "subheading", "medium", "bold"
                else:
                    element_type, size, weight = "paragraph", "normal", "normal"
                elements.append({
                    "id": f"element-{element_index:02d}", "type": element_type,
                    "text": text_value, "style": {"font_weight": weight, "font_size": size},
                    "position": {"x": line["bbox"][0], "y": line["bbox"][1], "width": line["bbox"][2] - line["bbox"][0], "height": line["bbox"][3] - line["bbox"][1]},
                    "reading_order": element_index,
                })
            crop_stream = BytesIO()
            crop.save(crop_stream, format="PNG")
            with engine.begin() as c:
                crop_id = storage.put(c, u["org_id"], crop_stream.getvalue(), "image/png")
            results.append({
                "region_id": f"region-{index:02d}", "bbox": [x0, y0, x1, y1],
                "article": article,
                "text": text, "ocr_lines": ocr.get("ocr_lines", []),
                "elements": elements, "images": [],
                "crop_id": crop_id,
                "ocr_confidence": ocr.get("ocr_confidence"), **enriched,
            })
        return {"page_id": str(pid), "results": results}


@app.get("/api/pages/{pid}/blocks")
def get_blocks(pid: UUID, u=Depends(auth)):
    with engine.connect() as c:
        pg = scoped(c, pages, pid, u["org_id"])
        page_ads = c.execute(
            select(ads, evidence.c.block_id, companies.c.industry.label("industry"))
            .join(evidence, evidence.c.entity_id == ads.c.id)
            .outerjoin(companies, companies.c.id == ads.c.company_id)
            .where(ads.c.page_id == str(pid), ads.c.org_id == u["org_id"], ads.c.status != "deleted")
            .distinct()
        ).mappings().all()
        page_articles = c.execute(
            select(articles, evidence.c.block_id)
            .join(evidence, evidence.c.entity_id == articles.c.id)
            .where(articles.c.page_id == str(pid), articles.c.org_id == u["org_id"])
            .distinct()
        ).mappings().all()
        from .report import ad_color

        advertisements = [
            dict(row, color=ad_color(c, row["crop_id"], row.get("color_mode")))
            for row in page_ads
        ]
        return {
            "coordinate_system": "displayed page, top-left origin, PDF points",
            "page": pg,
            "review_tasks": rows(
                c, reviews, reviews.c.org_id == u["org_id"], reviews.c.entity_type == "block",
                reviews.c.entity_id.in_(select(blocks.c.id).where(blocks.c.page_id == str(pid))),
            ),
            "blocks": sorted(
                rows(c, blocks, blocks.c.page_id == str(pid)), key=lambda b: b["reading_order"]
            ),
            "advertisements": advertisements,
            "articles": [dict(row) for row in page_articles],
        }


@app.get("/api/jobs/{jid}")
def job(jid: UUID, u=Depends(auth)):
    with engine.connect() as c:
        # Include committed OCR progress in the existing poll, even while the
        # first page is still being classified. Keep "done" for finished pages.
        extracted = select(func.count()).select_from(steps).where(
            steps.c.job_id == jobs.c.id, steps.c.stage == "extract",
            steps.c.status == "completed",
        ).scalar_subquery()
        row = c.execute(select(jobs, extracted.label("extracted")).where(
            jobs.c.id == str(jid), jobs.c.org_id == u["org_id"]
        )).mappings().first()
        if row is None:
            raise HTTPException(404, "Record not found")
        record = dict(row)
        record["errors"] = rows(c, errors, errors.c.job_id == str(jid)) if record["status"] == "failed" else []
        return record


@app.get("/api/jobs/{jid}/metrics")
def job_metrics(jid: UUID, u=Depends(auth)):
    """Return organization-scoped page timings and a compact processing summary."""
    with engine.connect() as c:
        scoped(c, jobs, jid, u["org_id"])
        records = rows(
            c,
            performance_metrics,
            performance_metrics.c.job_id == str(jid),
            performance_metrics.c.org_id == u["org_id"],
        )
    latest = {}
    job_record = None
    job_elapsed = 0.0
    for record in records:
        if record["kind"] == "job":
            job_elapsed += record["data"].get("elapsed_seconds", 0.0)
            if (
                job_record is None
                or record["data"].get("recorded_at", 0) >= job_record.get("recorded_at", 0)
            ):
                job_record = record["data"]
        elif (
            record["page_id"] not in latest
            or record["data"].get("recorded_at", 0)
            >= latest[record["page_id"]]["data"].get("recorded_at", 0)
        ):
            latest[record["page_id"]] = record
    page_items = sorted(
        (dict(page_id=key, **value["data"]) for key, value in latest.items()),
        key=lambda item: item.get("page_number", 0),
    )
    methods = {}
    for item in page_items:
        method = item.get("method") or "unknown"
        methods[method] = methods.get(method, 0) + 1
    elapsed = [item["elapsed_seconds"] for item in page_items if "elapsed_seconds" in item]
    failed_pages = sum(bool(item.get("failed")) for item in page_items)
    totals = {}
    for item in page_items:
        for key, value in item.items():
            if key.endswith("_seconds") and key != "elapsed_seconds" and isinstance(value, (int, float)):
                totals[key] = totals.get(key, 0.0) + value
    summary = {
        "total_pages": (job_record or {}).get("total_pages", len(page_items)),
        "successfully_processed_pages": len(page_items) - failed_pages,
        "native_text_pages": methods.get("native", 0),
        "ocr_pages": methods.get("ocr", 0),
        "failed_pages": failed_pages,
        "pending_pages": max(0, (job_record or {}).get("total_pages", len(page_items)) - len(page_items)),
        "advertisements_detected": sum(p.get("advertisement_count", 0) for p in page_items),
        "news_records_detected": sum(p.get("news_count", 0) for p in page_items),
        "ai_classification_requests": sum(p.get("ai_classification_requests", 0) for p in page_items),
        "total_processing_seconds": job_elapsed or None,
        "average_page_seconds": sum(elapsed) / len(elapsed) if elapsed else None,
        "stage_seconds": totals,
    }
    return {"summary": summary, "pages": page_items, "job": job_record}


@app.get("/api/jobs/{jid}/events")
def events(jid: UUID, u=Depends(auth)):
    job(jid, u)

    async def stream():
        previous = None
        while True:
            state = await asyncio.to_thread(job, jid, u)
            msg = json.dumps(state, default=str)
            if msg != previous:
                yield "data: " + msg + "\n\n"
                previous = msg
            if state["status"] in ("completed", "failed", "cancelled"):
                break
            await asyncio.sleep(1)

    return StreamingResponse(stream(), media_type="text/event-stream")


@app.post("/api/jobs/{jid}/retry", status_code=202)
def retry(jid: UUID, background_tasks: BackgroundTasks = None, u=Depends(edit)):
    with engine.begin() as c:
        state = scoped(c, jobs, jid, u["org_id"])
        if state["status"] != "failed":
            raise HTTPException(409, "Only failed jobs can be retried")
        change(c, jobs, str(jid), status="queued", dispatch_lease=None)
    if inline_processing() and background_tasks:
        from .worker import process

        background_tasks.add_task(process, str(jid), interruptible=True)
    return {"job_id": str(jid)}


@app.get("/api/news/{aid}")
def article_detail(aid: UUID, u=Depends(auth)):
    with engine.connect() as c:
        rec = scoped(c, articles, aid, u["org_id"])
        pars = sorted(
            rows(c, paragraphs, paragraphs.c.article_id == str(aid)), key=lambda v: v["number"]
        )
        for p in pars:
            p["block_ids"] = [v["block_id"] for v in rows(c, links, links.c.paragraph_id == p["id"])]
        return {
            **rec,
            "paragraphs": pars,
            "evidence": rows(c, evidence, evidence.c.entity_id == str(aid)),
        }


class ContinuationIn(Input):
    first_article_id: UUID


@app.patch("/api/news/{aid}/continuation")
def continuation(aid: UUID, body: ContinuationIn, u=Depends(edit)):
    with engine.begin() as c:
        ingest.lock_org(c, u["org_id"])
        segment = scoped(c, articles, aid, u["org_id"])
        first = scoped(c, articles, body.first_article_id, u["org_id"])
        pg = scoped(c, pages, segment["page_id"], u["org_id"])
        earlier = scoped(c, pages, first["page_id"], u["org_id"])
        children = one(c, articles, articles.c.continuation_of == segment["id"])
        if (
            children
            or first["continuation_of"]
            or first["paper_id"] != segment["paper_id"]
            or earlier["number"] >= pg["number"]
        ):
            raise HTTPException(422, "Choose an earlier first segment in the same newspaper")
        change(c, articles, segment["id"], continuation_of=first["id"])
        log(
            c,
            u,
            "article.continuation",
            segment["id"],
            {"first": segment["continuation_of"]},
            {"first": first["id"]},
        )
        return {"article_id": segment["id"], "first_article_id": first["id"]}


@app.get("/api/advertisements/{aid}")
def advertisement_detail(aid: UUID, u=Depends(auth)):
    with engine.connect() as c:
        rec = scoped(c, ads, aid, u["org_id"])
        paper = scoped(c, papers, rec["paper_id"], u["org_id"])
        page = scoped(c, pages, rec["page_id"], u["org_id"])
        from .report import ad_color

        return {
            **rec,
            "notice_label": ad_intelligence.notice_label(rec["ad_type"]),
            "publication": paper.get("name"),
            "edition": paper.get("edition"),
            "issue_date": paper.get("publication_date"),
            "page_number": page.get("number"),
            "color": ad_color(c, rec.get("crop_id"), rec.get("color_mode")),
            "contacts": rows(c, contacts, contacts.c.ad_id == str(aid)),
            "company_matches": rows(c, matches, matches.c.ad_id == str(aid)),
            "evidence": rows(c, evidence, evidence.c.entity_id == str(aid)),
            "page": page,
            "newspaper": paper,
        }


@app.patch("/api/advertisements/{aid}")
def update_advertisement(aid: UUID, body: AdEdit, u=Depends(edit)):
    values = body.model_dump(exclude_none=True)
    if not values:
        raise HTTPException(422, "No changes supplied")
    with engine.begin() as c:
        ingest.lock_org(c, u["org_id"])
        rec = scoped(c, ads, aid, u["org_id"])
        if rec["status"] == "deleted":
            raise HTTPException(409, "Detection has been replaced. Refresh the page.")
        if "company_id" in values:
            scoped(c, companies, values["company_id"], u["org_id"])
            values["company_id"] = str(values["company_id"])
        if "advertiser" in values:
            from . import ad_intelligence

            values["advertiser_raw"] = values["advertiser"]
            values["client_name_normalized"] = ad_intelligence.client_key(values["advertiser"])
        if "ocr_clean" in values and "text" not in values:
            values["text"] = values["ocr_clean"]
        if "text" in values and "ocr_clean" not in values:
            values["ocr_clean"] = values["text"]
        if "bbox" in values:
            box = values["bbox"]
            if len(box) != 4:
                raise HTTPException(422, "bbox must be [x0,y0,x1,y1]")
            values["bbox"] = [float(v) for v in box]
            values["width"] = values["bbox"][2] - values["bbox"][0]
            values["height"] = values["bbox"][3] - values["bbox"][1]
            values["area"] = values["width"] * values["height"]
            # Preserve previous geometry in audit; corrected box becomes the active crop source.
            log(
                c,
                u,
                "advertisement.bbox_correct",
                aid,
                before={"bbox": rec.get("bbox")},
                after={"bbox": values["bbox"]},
            )
        if {"width_cm", "height_cm"} & values.keys():
            width_cm = values.get("width_cm", rec.get("width_cm"))
            height_cm = values.get("height_cm", rec.get("height_cm"))
            if width_cm is not None and height_cm is not None:
                area = values.get("area_sq_cm")
                if area is None:
                    area = round(float(width_cm) * float(height_cm), 1)
                    values["area_sq_cm"] = area
                values.setdefault(
                    "ad_size_display",
                    f"{float(width_cm):g} × {float(height_cm):g} / {float(area):g} sq. cm",
                )
                values["dimension_source"] = "manual_correction"
                values["dimension_confidence"] = 1.0
        before = {key: rec.get(key) for key in values}
        change(c, ads, str(aid), **values)
        log(c, u, "advertisement.update", aid, before=before, after=values)
        return scoped(c, ads, aid, u["org_id"])


class DeleteAds(Input):
    ids: list[UUID] = Field(min_length=1)


@app.post("/api/advertisements/bulk-delete")
def delete_ads(body: DeleteAds, u=Depends(edit)):
    ids = sorted({str(key) for key in body.ids})
    oid = u["org_id"]
    with engine.begin() as c:
        for offset in range(0, len(ids), 500):
            batch = ids[offset:offset + 500]
            scope = (ads.c.org_id == oid) & ads.c.id.in_(batch)
            found = c.scalars(select(ads.c.id).where(scope).order_by(ads.c.id).with_for_update()).all()
            if len(found) != len(batch):
                raise HTTPException(409, "Advertisement list changed. Refresh and try again.")
            for table in (contacts, matches):
                c.execute(table.delete().where(table.c.ad_id.in_(batch)))
            c.execute(reviews.delete().where(reviews.c.org_id == oid,
                      reviews.c.entity_type == "advertisement", reviews.c.entity_id.in_(batch)))
            linked = set(c.scalars(evidence.delete().where(
                evidence.c.org_id == oid, evidence.c.entity_id.in_(batch)
            ).returning(evidence.c.block_id)))
            # Keep blocks still used by another ad or a news paragraph.
            block_ids = sorted(linked)
            for start in range(0, len(block_ids), 500):
                c.execute(blocks.delete().where(
                    blocks.c.org_id == oid, blocks.c.id.in_(block_ids[start:start+500]),
                    blocks.c.kind == "advertisement",
                    ~select(evidence.c.id).where(evidence.c.block_id == blocks.c.id).exists(),
                    ~select(links.c.id).where(links.c.block_id == blocks.c.id).exists(),
                ))
            c.execute(ads.delete().where(scope))
            log(c, u, "advertisement.bulk_delete", batch[0], before={"ids": batch})
    return {"deleted": len(ids)}


@app.delete("/api/advertisements/{aid}")
def delete_advertisement(aid: UUID, u=Depends(edit)):
    """Remove a false-positive ad and its generated evidence from the page."""
    with engine.begin() as c:
        rec = scoped(c, ads, aid, u["org_id"])
        linked_blocks = [row["block_id"] for row in rows(c, evidence, evidence.c.entity_id == str(aid)) if row.get("block_id")]
        c.execute(contacts.delete().where(contacts.c.ad_id == str(aid)))
        c.execute(matches.delete().where(matches.c.ad_id == str(aid)))
        c.execute(evidence.delete().where(evidence.c.entity_id == str(aid)))
        c.execute(reviews.delete().where(reviews.c.entity_type == "advertisement", reviews.c.entity_id == str(aid)))
        if linked_blocks:
            c.execute(blocks.delete().where(blocks.c.id.in_(linked_blocks)))
        c.execute(ads.delete().where(ads.c.id == str(aid)))
        log(c, u, "advertisement.delete", aid, before={"bbox": rec.get("bbox"), "text": rec.get("text")})
    return {"status": "deleted", "id": str(aid)}


@app.post("/api/advertisements/manual", status_code=201)
def create_manual_advertisement(body: ManualAdIn, u=Depends(edit)):
    """Create or reject an advertisement from a manually drawn page box."""
    from . import ad_intelligence
    from .extract import language
    from io import BytesIO
    from PIL import Image

    with engine.begin() as c, ad_master.using_topics(topic_store.catalog(c, u["org_id"])):
        ingest.lock_org(c, u["org_id"])
        page = scoped(c, pages, body.page_id, u["org_id"])
        paper = scoped(c, papers, page["paper_id"], u["org_id"])
        box = [float(v) for v in body.bbox]
        if body.mark_as == "editorial":
            block_id = add(
                c,
                blocks,
                org_id=u["org_id"],
                page_id=str(body.page_id),
                kind="other",
                bbox=box,
                reading_order=9000,
                text=body.text or "",
                language=language(body.text or ""),
                confidence=1.0,
            )
            log(c, u, "advertisement.mark_editorial", block_id, after={"bbox": box})
            return {"status": "editorial", "block_id": block_id}

        # Avoid duplicates on the same page.
        for existing in rows(c, ads, ads.c.page_id == str(body.page_id), ads.c.status != "deleted"):
            from .ad_decision import boxes_nearly_duplicate

            if existing.get("bbox") and boxes_nearly_duplicate(box, existing["bbox"]):
                return {"status": "exists", "id": existing["id"]}

        text = body.text or ""
        enriched = ad_intelligence.enrich_advertisement(
            text, box[2] - box[0], box[3] - box[1], page=page
        )
        crop_id = None
        if page.get("image_id"):
            img = Image.open(BytesIO(storage.read(one(c, assets, assets.c.id == page["image_id"]))))
            sx, sy = img.width / page["width"], img.height / page["height"]
            crop = img.crop(
                (
                    int(box[0] * sx),
                    int(box[1] * sy),
                    max(int(box[2] * sx), int(box[0] * sx) + 1),
                    max(int(box[3] * sy), int(box[1] * sy) + 1),
                )
            )
            out = BytesIO()
            crop.save(out, format="PNG")
            crop_id = storage.put(c, u["org_id"], out.getvalue(), "image/png")
            enriched = ad_intelligence.enrich_advertisement(
                text, box[2] - box[0], box[3] - box[1], crop_image=crop, page=page
            )
        block_id = add(
            c,
            blocks,
            org_id=u["org_id"],
            page_id=str(body.page_id),
            kind="advertisement",
            bbox=box,
            reading_order=9000,
            text=text,
            language=language(text),
            confidence=1.0,
        )
        ad_id = add(
            c,
            ads,
            org_id=u["org_id"],
            paper_id=paper["id"],
            page_id=str(body.page_id),
            advertiser=body.advertiser or enriched.get("advertiser"),
            advertiser_raw=body.advertiser or enriched.get("advertiser_raw"),
            client_name_normalized=enriched.get("client_name_normalized"),
            headline=(text.splitlines()[0] if text else "Manual advertisement")[:180],
            ad_type=enriched.get("ad_type") or "display",
            primary_category=enriched.get("primary_category"),
            sub_category=enriched.get("sub_category"),
            color_mode=enriched.get("color_mode"),
            text=text,
            bbox=box,
            width=box[2] - box[0],
            height=box[3] - box[1],
            area=(box[2] - box[0]) * (box[3] - box[1]),
            width_cm=enriched.get("width_cm"),
            height_cm=enriched.get("height_cm"),
            area_sq_cm=enriched.get("area_sq_cm"),
            ad_size_display=enriched.get("ad_size_display"),
            actual_ad_size=enriched.get("actual_ad_size"),
            dimension_source="manual_correction",
            dimension_confidence=1.0,
            unit="PDF pt",
            crop_id=crop_id,
            language=language(text),
            confidence=1.0,
            status="verified",
        )
        log(c, u, "advertisement.manual_create", ad_id, after={"bbox": box, "block_id": block_id})
        return {"status": "created", "id": ad_id, "block_id": block_id}


@app.get("/api/companies/{cid}")
def company(cid: UUID, u=Depends(auth)):
    with engine.connect() as c:
        co = scoped(c, companies, cid, u["org_id"])
        co["advertisements"] = rows(c, ads, ads.c.company_id == str(cid), ads.c.status != "deleted")
        co["contacts"] = rows(c, contacts, contacts.c.company_id == str(cid))
        co["aliases"] = rows(c, aliases, aliases.c.company_id == str(cid))
        return co


@app.post("/api/companies", status_code=201)
def create_company(body: CompanyEdit, u=Depends(edit)):
    if not body.name or not body.name.strip():
        raise HTTPException(422, "Company name required")
    with engine.begin() as c:
        key = add(
            c,
            companies,
            org_id=u["org_id"],
            **body.model_dump(exclude_none=True),
            normalized_name=" ".join(body.name.casefold().split()),
            status="extracted"
        )
        log(c, u, "company.create", key, after=body.model_dump(exclude_none=True))
        return {"id": key}


@app.patch("/api/companies/{cid}")
def edit_company(cid: UUID, body: CompanyEdit, u=Depends(edit)):
    with engine.begin() as c:
        current = scoped(c, companies, cid, u["org_id"])
        fields = body.model_dump(exclude_none=True)
        if "name" in fields:
            fields["normalized_name"] = " ".join(fields["name"].casefold().split())
            add(c, aliases, org_id=u["org_id"], company_id=str(cid), name=current["name"])
        if fields:
            change(c, companies, str(cid), **fields)
            log(c, u, "company.correct", str(cid), {k: current[k] for k in fields}, fields)
        return scoped(c, companies, cid, u["org_id"])


class MergeIn(Input):
    target_id: UUID


@app.post("/api/companies/{cid}/merge")
def merge_company(cid: UUID, body: MergeIn, u=Depends(edit)):
    with engine.begin() as c:
        oid = u["org_id"]
        ingest.lock_org(c, oid)
        source = scoped(c, companies, cid, oid)
        target = scoped(c, companies, body.target_id, oid)
        if source["id"] == target["id"] or "merged" in (source["status"], target["status"]):
            raise HTTPException(409, "Two distinct active profiles required")
        snapshot = {"status": source["status"]}
        for t in (ads, contacts, aliases):
            ids = [r["id"] for r in rows(c, t, t.c.company_id == source["id"])]
            c.execute(t.update().where(t.c.id.in_(ids)).values(company_id=target["id"]))
            snapshot[t.name] = ids
        snapshot["alias_id"] = add(c, aliases, org_id=oid, company_id=target["id"], name=source["name"])
        change(c, companies, source["id"], status="merged")
        mid = add(
            c,
            merges,
            org_id=oid,
            source_company_id=source["id"],
            target_company_id=target["id"],
            snapshot=snapshot,
            status="active",
        )
        log(c, u, "company.merge", mid, after={"source": source["id"], "target": target["id"]})
        return {"merge_id": mid}


@app.post("/api/company-merges/{mid}/undo")
def undo_merge(mid: UUID, u=Depends(edit)):
    with engine.begin() as c:
        oid = u["org_id"]
        ingest.lock_org(c, oid)
        m = scoped(c, merges, mid, oid)
        if m["status"] != "active":
            raise HTTPException(409, "Merge already reversed")
        snap = m["snapshot"]
        for t in (ads, contacts, aliases):
            ids = snap[t.name]
            current = rows(c, t, t.c.id.in_(ids), t.c.company_id == m["target_company_id"])
            if len(current) != len(ids):
                raise HTTPException(409, "Resolve subsequent company changes first")
            c.execute(t.update().where(t.c.id.in_(ids)).values(company_id=m["source_company_id"]))
        c.execute(aliases.delete().where(aliases.c.id == snap["alias_id"]))
        change(c, companies, m["source_company_id"], status=snap["status"])
        change(c, merges, m["id"], status="reversed")
        log(c, u, "company.merge.undo", m["id"])
        return {"merge_id": m["id"], "status": "reversed"}


@app.get("/api/evidence/{entity_id}")
def get_evidence(entity_id: UUID, u=Depends(auth)):
    with engine.connect() as c:
        query = (
            select(
                evidence,
                blocks.c.page_id,
                blocks.c.bbox,
                pages.c.paper_id,
                pages.c.number.label("page_number"),
                runs.c.provider,
                runs.c.model,
                runs.c.schema_version,
            )
            .select_from(
                evidence.join(blocks, blocks.c.id == evidence.c.block_id)
                .join(pages, pages.c.id == blocks.c.page_id)
                .join(runs, runs.c.id == evidence.c.run_id)
            )
            .where(evidence.c.entity_id == str(entity_id), evidence.c.org_id == u["org_id"])
        )
        return [dict(row) for row in c.execute(query).mappings()]


@app.patch("/api/review-tasks/{rid}")
def review(rid: UUID, body: ReviewEdit, u=Depends(edit)):
    with engine.begin() as c:
        ingest.lock_org(c, u["org_id"])
        r = scoped(c, reviews, rid, u["org_id"])
        if r["status"] in {"verified", "superseded"}:
            raise HTTPException(409, "Task already resolved")
        table = {"article": articles, "advertisement": ads, "block": blocks, "page": pages}[
            r["entity_type"]
        ]
        entity = scoped(c, table, r["entity_id"], u["org_id"])
        changes = {}
        if body.text is not None:
            if table not in (blocks, ads, pages):
                raise HTTPException(422, "Text cannot be changed for this entity")
            changes["text"] = body.text
        if body.category:
            if table is not articles:
                raise HTTPException(422, "Article required")
            changes["category"] = body.category
        if r["reason"] == "Confirm advertiser identity" and not body.company_id:
            raise HTTPException(422, "Select the reviewed company")
        if body.company_id:
            if table is not ads:
                raise HTTPException(422, "Advertisement required")
            scoped(c, companies, body.company_id, u["org_id"])
            changes["company_id"] = str(body.company_id)
            c.execute(
                contacts.update()
                .where(contacts.c.ad_id == entity["id"])
                .values(company_id=str(body.company_id))
            )
            c.execute(matches.update().where(matches.c.ad_id == entity["id"]).values(status="rejected"))
            matched = one(
                c, matches, matches.c.ad_id == entity["id"], matches.c.company_id == str(body.company_id)
            )
            if matched:
                change(c, matches, matched["id"], status="verified")
            else:
                add(
                    c,
                    matches,
                    org_id=u["org_id"],
                    ad_id=entity["id"],
                    company_id=str(body.company_id),
                    score=None,
                    signals=["human_review"],
                    status="verified",
                )
        if body.finding:
            if table is not blocks or body.finding.blocks != [0]:
                raise HTTPException(422, "Single source block required")
            pg = scoped(c, pages, entity["page_id"], u["org_id"])
            paper = scoped(c, papers, pg["paper_id"], u["org_id"])
            source = {**entity, **changes}
            vals = [body.finding.advertiser, *[v.value for v in body.finding.contacts]]
            if any(v and v not in source["text"] for v in vals):
                raise HTTPException(422, "Contact or advertiser missing from source")
            run = add(
                c,
                runs,
                org_id=u["org_id"],
                page_id=pg["id"],
                provider="human",
                model=u["user_id"],
                schema_version="1",
                raw=body.finding.model_dump(),
            )
            with ad_master.using_topics(topic_store.catalog(c, u["org_id"])):
                record_id = save_finding(c, paper, pg, [source], body.finding, run)
            log(
                c,
                u,
                "review.classify",
                record_id,
                after={"block_id": source["id"], "category": body.finding.category},
            )
        elif table is blocks and r["reason"] == "Classification required":
            raise HTTPException(422, "Supply a finding to classify this block")
        if "status" in table.c and table is not pages:
            changes["status"] = "verified"
        if changes:
            change(c, table, entity["id"], **changes)
        change(c, reviews, r["id"], status="verified")
        log(c, u, "review.resolve", entity["id"], {k: entity[k] for k in changes}, changes)
        return {"id": r["id"], "status": "verified"}


@app.post("/api/reports/export", status_code=202)
def report(body: ReportIn, background_tasks: BackgroundTasks = None, u=Depends(edit)):
    ids = list(dict.fromkeys(map(str, body.newspaper_ids)))
    with engine.begin() as c:
        for pid in ids:
            scoped(c, papers, pid, u["org_id"])
        eid = add(
            c,
            exports,
            org_id=u["org_id"],
            user_id=u["user_id"],
            filters={"newspaper_ids": ids},
            status="queued",
        )
        jid = add(
            c, jobs, org_id=u["org_id"], export_id=eid, kind="export", status="queued", stage="export"
        )
        log(c, u, "report.request", eid)
        if inline_processing() and background_tasks:
            from .worker import process

            background_tasks.add_task(process, jid)
        return {"export_id": eid, "job_id": jid}


def signed(key, u):
    val = security.token("asset", 300, aid=key, oid=u["org_id"])
    return RedirectResponse("/api/download/" + val, status_code=303)


@app.get("/api/assets/{aid}")
def asset(aid: UUID, u=Depends(auth)):
    with engine.connect() as c:
        record = scoped(c, assets, aid, u["org_id"])
        # Browsers cannot attach the frontend's bearer token to an <img>
        # request. Stream scoped assets directly so page renders and crops
        # work with the HttpOnly session cookie as well.
        return Response(
            storage.read(record),
            media_type=record["mime"],
            headers={"Cache-Control": "private, no-store"},
        )


@app.get("/api/reports/{eid}/download")
def download_report(eid: UUID, u=Depends(auth)):
    with engine.begin() as c:
        record = scoped(c, exports, eid, u["org_id"])
        if not record["asset_id"]:
            raise HTTPException(409, "Report is not ready")
        log(c, u, "report.download", str(eid))
        return signed(record["asset_id"], u)


@app.get("/api/download/{ticket}")
def download(ticket: str):
    try:
        claim = security.verify(ticket, "asset")
    except (KeyError, ValueError):
        raise HTTPException(403, "Invalid or expired download")
    with engine.connect() as c:
        a = scoped(c, assets, claim["aid"], claim["oid"])
        headers = {"Cache-Control": "private, no-store"}
        if "spreadsheet" in a["mime"]:
            headers["Content-Disposition"] = 'attachment; filename="newspaper-report.xlsx"'
        return Response(storage.read(a), media_type=a["mime"], headers=headers)

from .workspace import register
register(app, auth, scoped)

