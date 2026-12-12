import hashlib
import http.client
import ipaddress
import os
import socket
import ssl
from urllib.parse import urlsplit
from urllib.robotparser import RobotFileParser
from sqlalchemy import select
from .db import add, audit, assets, change, jobs, one, org, papers
from . import storage

MAX_BYTES = int(os.getenv("MAX_PDF_MB", "50")) * 1024**2
MAX_PAGES = int(os.getenv("MAX_PAGES", "300"))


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
    c.execute(select(org.c.id).where(org.c.id == oid).with_for_update()).first()


def intake(c, oid, name, edition, date, data=None, source=None, user_id=None):
    lock_org(c, oid)
    digest = asset = None
    if data is not None:
        data, mime = normalize_upload(data)
        digest = hashlib.sha256(data).hexdigest()
        prior = one(c, papers, papers.c.org_id == oid, papers.c.file_hash == digest)
        if prior and prior["status"] == "completed":
            original = one(c, assets, assets.c.id == prior["asset_id"])
            try:
                storage.read(original)
            except FileNotFoundError:
                # Preserve the previous edition and its reviews. The new
                # extraction becomes the canonical result for these bytes.
                change(c, papers, prior["id"], file_hash=None)
                prior = None
        if prior:
            if user_id:
                add(c, audit, org_id=oid, user_id=user_id, action="paper.reupload",
                    entity_id=prior["id"], after={"name": name})
            job = one(c, jobs, jobs.c.paper_id == prior["id"])
            return dict(newspaper_id=prior["id"], job_id=job["id"])
        asset = storage.put(c, oid, data, mime)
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
        file_hash=digest,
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
