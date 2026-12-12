"""Immutable baseline shared by revision 0001 and the initial application."""

from sqlalchemy import (
    MetaData,
    Table,
    Column,
    String,
    Integer,
    Float,
    Text,
    DateTime,
    Date,
    ForeignKey,
    UniqueConstraint,
    JSON,
    func,
    Uuid,
)
from sqlalchemy.dialects.postgresql import JSONB
from uuid import uuid4

meta = MetaData()
doc = JSON().with_variant(JSONB(), "postgresql")


def col(name, kind=Text, *constraints, **kw):
    return Column(name, kind, *constraints, **kw)


def ref(name, target, optional=False):
    return col(name, Uuid(as_uuid=False), ForeignKey(target + ".id"), nullable=optional, index=True)


def table(name, *fields, owned=True):
    return Table(
        name,
        meta,
        col("id", Uuid(as_uuid=False), primary_key=True, default=lambda: str(uuid4())),
        *([ref("org_id", "organizations")] if owned else []),
        *fields,
        col("created_at", DateTime(timezone=True), nullable=False, server_default=func.now())
    )


org = table("organizations", col("name", nullable=False), owned=False)
users = table(
    "users", col("email", nullable=False, unique=True), col("password_hash", nullable=False), owned=False
)
members = table(
    "memberships",
    ref("user_id", "users"),
    col("role", nullable=False),
    UniqueConstraint("org_id", "user_id"),
)
sources = table(
    "newspaper_sources",
    col("name"),
    col("url", nullable=False),
    col("enabled", Integer, default=1),
    col("interval_hours", Integer),
    col("next_check", DateTime(timezone=True)),
    col("last_error"),
)
assets = table(
    "assets", col("object_key", unique=True, nullable=False), col("mime"), col("sha256", index=True)
)
papers = table(
    "newspapers",
    col("name"),
    col("edition"),
    col("publication_date", Date, index=True),
    col("source_url"),
    ref("source_id", "newspaper_sources", True),
    ref("asset_id", "assets", True),
    ref("uploaded_by", "users", True),
    col("source_type", nullable=False),
    col("file_hash"),
    col("total_pages", Integer),
    col("status", index=True),
    UniqueConstraint("org_id", "file_hash"),
)
pages = table(
    "newspaper_pages",
    ref("paper_id", "newspapers"),
    col("number", Integer),
    col("status"),
    col("width", Float),
    col("height", Float),
    col("rotation", Integer),
    col("render_width", Integer),
    col("render_height", Integer),
    col("language"),
    col("text"),
    col("method"),
    ref("image_id", "assets", True),
    UniqueConstraint("paper_id", "number"),
)
blocks = table(
    "content_blocks",
    ref("page_id", "newspaper_pages"),
    col("kind"),
    col("bbox", doc),
    col("reading_order", Integer),
    col("text"),
    col("language"),
    col("confidence", Float),
)
runs = table(
    "extraction_runs",
    ref("page_id", "newspaper_pages"),
    col("provider"),
    col("model"),
    col("schema_version"),
    col("raw", doc),
)
articles = table(
    "news_articles",
    ref("paper_id", "newspapers"),
    ref("page_id", "newspaper_pages"),
    ref("continuation_of", "news_articles", True),
    col("headline"),
    col("category", index=True),
    col("subcategory"),
    col("section"),
    col("summary"),
    col("score", Float),
    col("reason"),
    col("language"),
    col("confidence", Float),
    col("status"),
)
paragraphs = table(
    "article_paragraphs", ref("article_id", "news_articles"), col("number", Integer), col("text")
)
links = table(
    "paragraph_blocks", ref("paragraph_id", "article_paragraphs"), ref("block_id", "content_blocks")
)
companies = table(
    "companies",
    col("name", index=True),
    col("normalized_name", index=True),
    col("industry"),
    col("city"),
    col("state"),
    col("country"),
    col("website"),
    col("status"),
)
merges = table(
    "company_merges",
    ref("source_company_id", "companies"),
    ref("target_company_id", "companies"),
    col("snapshot", doc),
    col("status"),
)
aliases = table("company_aliases", ref("company_id", "companies"), col("name"))
ads = table(
    "advertisements",
    ref("paper_id", "newspapers"),
    ref("page_id", "newspaper_pages"),
    ref("company_id", "companies", True),
    col("advertiser"),
    col("advertiser_raw"),
    col("client_name_normalized"),
    col("headline"),
    col("ad_type"),
    col("brand"),
    col("product"),
    col("offer"),
    col("call_to_action"),
    col("section"),
    col("primary_category"),
    col("sub_category"),
    col("color_mode"),
    col("text"),
    col("ocr_raw"),
    col("ocr_clean"),
    col("ocr_lines", doc),
    col("ocr_confidence", Float),
    col("placement"),
    col("bbox", doc),
    col("width", Float),
    col("height", Float),
    col("area", Float),
    col("width_cm", Float),
    col("height_cm", Float),
    col("area_sq_cm", Float),
    col("ad_size_display"),
    col("actual_ad_size"),
    col("dimension_source"),
    col("dimension_confidence", Float),
    col("page_share", Float),
    col("unit"),
    ref("crop_id", "assets", True),
    col("language"),
    col("confidence", Float),
    col("company_match_confidence", Float),
    col("classification_confidence", Float),
    col("detection_source"),
    col("status"),
)
contacts = table(
    "company_contacts",
    ref("company_id", "companies", True),
    ref("ad_id", "advertisements"),
    col("kind"),
    col("value"),
    col("status"),
)
matches = table(
    "ad_company_matches",
    ref("ad_id", "advertisements"),
    ref("company_id", "companies", True),
    col("score", Float),
    col("signals", doc),
    col("status"),
)
evidence = table(
    "field_evidence",
    ref("block_id", "content_blocks"),
    ref("run_id", "extraction_runs"),
    col("entity_id", Uuid(as_uuid=False), index=True),
    col("field"),
    col("quote"),
)
reviews = table(
    "review_tasks",
    col("entity_type"),
    col("entity_id", Uuid(as_uuid=False), index=True),
    col("reason"),
    col("status", index=True),
)
audit = table(
    "audit_logs",
    ref("user_id", "users", True),
    col("action"),
    col("entity_id", Uuid(as_uuid=False)),
    col("before", doc),
    col("after", doc),
)
exports = table(
    "exports",
    ref("user_id", "users"),
    col("filters", doc),
    col("status"),
    ref("asset_id", "assets", True),
)
jobs = table(
    "processing_jobs",
    ref("paper_id", "newspapers", True),
    ref("export_id", "exports", True),
    col("dispatch_lease", DateTime(timezone=True)),
    col("kind"),
    col("status", index=True),
    col("stage"),
    col("done", Integer, default=0),
    col("total", Integer, default=0),
)
steps = table(
    "job_steps",
    ref("job_id", "processing_jobs"),
    ref("page_id", "newspaper_pages"),
    col("stage"),
    col("status"),
    col("attempts", Integer, default=0),
    UniqueConstraint("job_id", "page_id", "stage"),
)
errors = table(
    "processing_errors",
    ref("job_id", "processing_jobs"),
    ref("page_id", "newspaper_pages", True),
    col("stage"),
    col("message"),
)
