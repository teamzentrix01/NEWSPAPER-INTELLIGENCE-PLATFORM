import http.client
import ipaddress
import os
import re
from datetime import date as issue_date
import socket
import ssl
from urllib.parse import urlsplit
from urllib.robotparser import RobotFileParser
from sqlalchemy import select
from .db import add, jobs, org, papers
from . import storage

MAX_BYTES = int(os.getenv("MAX_PDF_MB", "50")) * 1024**2
MAX_PAGES = int(os.getenv("MAX_PAGES", "300"))

_MONTHS = (
    "jan|january|जनवरी", "feb|february|फरवरी|फ़रवरी", "mar|march|मार्च",
    "apr|april|अप्रैल", "may|मई", "jun|june|जून", "jul|july|जुलाई",
    "aug|august|अगस्त", "sep|sept|september|सितम्बर|सितंबर",
    "oct|october|अक्टूबर", "nov|november|नवम्बर|नवंबर", "dec|december|दिसम्बर|दिसंबर",
)
_MONTH_NUM = {word: n for n, group in enumerate(_MONTHS, 1) for word in group.split("|")}
_ISSUE = re.compile(
    r"(?<!\d)(\d{1,2})[ ._/-]*(" + "|".join(_MONTHS) + r"|\d{1,2})[ ._/-]*(20\d{2})(?!\d)", re.I
)


def issue_metadata(paper, header):
    """Fill missing fields from the first page's masthead or an issue filename."""
    values = {}
    if not paper.get("publication_date"):
        for source in (header, paper.get("name") or ""):
            match = _ISSUE.search(source)
            if not match:
                continue
            day, month, year = match.groups()
            try:
                number = int(month) if month.isdigit() else _MONTH_NUM[month.lower()]
                values["publication_date"] = issue_date(int(year), number, int(day))
                break
            except ValueError:
                continue
    if not paper.get("edition"):
        edition = re.search(
            r"(?:\bedition\b|संस्करण)\s*[:\-]\s*([a-zA-Z\u0900-\u0963 ]{2,45})"
            r"|अंक\s*[:\-]?\s*\d+\s+([\u0900-\u0963]{3,30})(?=\s|$)", header, re.I
        )
        if edition:
            values["edition"] = (edition[1] or edition[2]).strip()
    return values


class PinnedHTTPS(http.client.HTTPSConnection):
    def connect(self):
        ips = [r[4][0] for r in socket.getaddrinfo(self.host, 443, type=socket.SOCK_STREAM)]
        if not ips or any(not ipaddress.ip_address(ip).is_global for ip in ips):
            raise ValueError("Source must resolve to public addresses")
        raw = socket.create_connection((ips[0], 443), timeout=self.timeout)
        self.sock = ssl.create_default_context().wrap_socket(raw, server_hostname=self.host)


def fetch_url(url):
    p = urlsplit(url)
    if p.scheme != "https" or not p.hostname or p.username or p.password or p.port not in (None, 443):
        raise ValueError("A public HTTPS PDF URL on port 443 is required")

    def get(path, limit):
        conn = PinnedHTTPS(p.hostname, timeout=20)
        try:
            conn.request("GET", path, headers={"User-Agent": "NewspaperIntelligence/1"})
            res = conn.getresponse()
            payload = res.read(limit + 1)
            if len(payload) > limit:
                raise ValueError("Source exceeds size limit")
            return res.status, payload
        finally:
            conn.close()

    status, body = get("/robots.txt", 512 * 1024)
    if status == 200:
        robots = RobotFileParser()
        robots.parse(body.decode(errors="replace").splitlines())
        if not robots.can_fetch("NewspaperIntelligence", url):
            raise ValueError("Source disallows collection")
    elif status not in (404, 410):
        raise ValueError("Unable to confirm source access")
    status, data = get((p.path or "/") + ("?" + p.query if p.query else ""), MAX_BYTES)
    if status != 200:
        raise ValueError(f"Direct PDF source returned HTTP {status}")
    validate(data)
    return data


_IMAGE_MAGIC = (
    (b"\xff\xd8\xff", "jpeg"),
    (b"\x89PNG\r\n\x1a\n", "png"),
    (b"II*\x00", "tiff"),
    (b"MM\x00*", "tiff"),
)


def _sniff_image(data):
    for magic, kind in _IMAGE_MAGIC:
        if data.startswith(magic):
            return kind
    return None


def image_bytes_to_pdf(data):
    """Wrap a single raster page as a one-page PDF for the existing pipeline."""
    import pymupdf

    kind = _sniff_image(data)
    if not kind:
        raise ValueError("Unsupported image type")
    src = pymupdf.open(stream=data, filetype=kind)
    try:
        pdf_bytes = src.convert_to_pdf()
    finally:
        src.close()
    return pdf_bytes


def validate(data):
    if len(data) > MAX_BYTES:
        raise ValueError("File exceeds size limit")
    if data.startswith(b"%PDF-"):
        return "application/pdf"
    if _sniff_image(data):
        return "image"
    raise ValueError("Expected a PDF or image (JPG/PNG/TIFF) within the size limit")


def normalize_upload(data):
    """Return (pdf_bytes, mime) so worker/extract always see a PDF."""
    kind = validate(data)
    if kind == "application/pdf":
        return data, "application/pdf"
    return image_bytes_to_pdf(data), "application/pdf"


def lock_org(c, oid):
    # Serialize identity resolution without conflicting with the KEY SHARE
    # locks taken by other pages when inserting organization-owned rows.
    c.execute(select(org.c.id).where(org.c.id == oid).with_for_update(key_share=True)).first()


def _cancel_previous_uploads(c, oid, user_id):
    # The organization lock serializes concurrent submissions. This update
    # commits only if the replacement newspaper and job are created too.
    owned = select(papers.c.id).where(
        papers.c.org_id == oid, papers.c.uploaded_by == user_id
    )
    cancelled = c.scalars(
        jobs.update().where(
            jobs.c.org_id == oid, jobs.c.kind == "process",
            jobs.c.paper_id.in_(owned), jobs.c.status.in_(("queued", "processing")),
        ).values(status="cancelled", stage="cancelled", dispatch_lease=None)
        .returning(jobs.c.paper_id)
    ).all()
    if cancelled:
        c.execute(papers.update().where(
            papers.c.org_id == oid, papers.c.id.in_(cancelled)
        ).values(status="cancelled"))


def intake(c, oid, name, edition, date, data=None, source=None, user_id=None):
    lock_org(c, oid)
    asset = None
    if data is not None:
        data, mime = normalize_upload(data)
        # Storage may share immutable bytes. Each submission owns its results.
        asset = storage.put(c, oid, data, mime)
    if user_id is not None:
        _cancel_previous_uploads(c, oid, user_id)
    pid = add(
        c,
        papers,
        org_id=oid,
        name=name,
        edition=edition,
        publication_date=date,
        status="queued",
        asset_id=asset,
        uploaded_by=user_id,
        source_type="url" if source else "upload",
        file_hash=None,
        source_id=source and source["id"],
        source_url=source and source["url"],
    )
    jid = add(c, jobs, org_id=oid, paper_id=pid, kind="process", status="queued", stage="ingest")
    return dict(newspaper_id=pid, job_id=jid)


def reprocess(c, paper, user_id):
    """Create a fresh derived edition from the existing stored PDF."""
    if not paper["asset_id"]:
        raise ValueError("This newspaper has no stored PDF")
    pid = add(
        c,
        papers,
        org_id=paper["org_id"],
        name=paper["name"] + " (reprocessed)",
        edition=paper["edition"],
        publication_date=paper["publication_date"],
        status="queued",
        asset_id=paper["asset_id"],
        uploaded_by=user_id,
        source_type=paper["source_type"],
        file_hash=None,
        source_id=paper["source_id"],
        source_url=paper["source_url"],
    )
    jid = add(c, jobs, org_id=paper["org_id"], paper_id=pid, kind="process", status="queued", stage="ingest")
    return {"newspaper_id": pid, "job_id": jid}
