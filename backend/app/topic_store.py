"""Organization-scoped advertisement topics and the shared built-in catalog."""
import unicodedata

import sqlalchemy as sa

from . import ad_intelligence, ad_master
from .schema_v1 import doc, org


topics = sa.Table(
    "ad_category_topics", sa.MetaData(),
    sa.Column("id", sa.Uuid(as_uuid=False), primary_key=True),
    sa.Column("builtin_id", sa.Integer, unique=True),
    sa.Column("org_id", sa.Uuid(as_uuid=False), sa.ForeignKey(org.c.id)),
    sa.Column("topic", sa.Text, nullable=False),
    sa.Column("name_key", sa.Text, nullable=False),
    sa.Column("primary_category", sa.Text, nullable=False),
    sa.Column("ad_type", sa.Text, nullable=False),
    sa.Column("subcategories", doc, nullable=False),
    sa.Column("search_text", sa.Text, nullable=False),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    sa.UniqueConstraint("org_id", "name_key", name="uq_ad_topic_org_name"),
    sa.CheckConstraint("(org_id IS NULL) <> (builtin_id IS NULL)", name="ck_ad_topic_scope"),
)


def normalized(text):
    value = unicodedata.normalize("NFKC", text.casefold())
    value = value.replace("\u093c", "").replace("\u200c", "").replace("\u200d", "")
    return " ".join(value.split())


def values(item, org_id=None):
    terms = [item["topic"], item["primary"], ad_intelligence.AD_TYPE_LABELS[item["ad_type"]]]
    for sub, keywords in item["subcategories"].items():
        terms.extend([sub, *keywords])
    return dict(
        builtin_id=item.get("id") if org_id is None else None,
        org_id=org_id, topic=item["topic"], name_key=normalized(item["topic"]),
        primary_category=item["primary"], ad_type=item["ad_type"],
        subcategories=item["subcategories"], search_text="\n".join(map(normalized, terms)),
    )


def scope(oid):
    return sa.or_(topics.c.org_id.is_(None), topics.c.org_id == oid)


def _record(row):
    return {
        "id": row["builtin_id"] or row["id"], "custom": row["builtin_id"] is None,
        "topic": row["topic"], "primary": row["primary_category"],
        "ad_type": row["ad_type"], "subcategories": row["subcategories"],
    }


def _records(c, statement):
    return [_record(row) for row in c.execute(statement).mappings()]


def _query():
    t = topics.c
    return sa.select(t.id, t.builtin_id, t.topic, t.primary_category, t.ad_type, t.subcategories)


def list_topics(c, oid, q, offset, limit):
    t = topics.c
    where = scope(oid)
    for word in dict.fromkeys(normalized(q).split()):
        where = sa.and_(where, t.search_text.contains(word, autoescape=True))
    total = c.scalar(sa.select(sa.func.count()).select_from(topics).where(where))
    # New workspace entries first, then the original numbered list.
    records = _records(c, _query().where(where).order_by(
        t.builtin_id.is_not(None), t.builtin_id, t.created_at.desc(), t.id
    ).offset(offset).limit(limit))
    return dict(topics=records, total=total, offset=offset, limit=limit,
                ad_types=ad_intelligence.AD_TYPE_LABELS)


def catalog(c, oid):
    """Load once per page, never on each OCR fragment or from another organization."""
    return _records(c, _query().where(scope(oid)).order_by(topics.c.builtin_id, topics.c.id))
