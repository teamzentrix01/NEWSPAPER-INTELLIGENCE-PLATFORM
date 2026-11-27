import os
from pathlib import Path
from dotenv import load_dotenv
from uuid import uuid4
from sqlalchemy import create_engine, select
from sqlalchemy.pool import NullPool
from .schema_v1 import (
    ads,
    aliases,
    articles,
    assets,
    audit,
    blocks,
    companies,
    contacts,
    doc,
    errors,
    evidence,
    exports,
    jobs,
    links,
    matches,
    members,
    merges,
    meta,
    org,
    pages,
    papers,
    paragraphs,
    reviews,
    runs,
    sources,
    steps,
    users,
)

load_dotenv(Path(__file__).resolve().parents[1] / ".env", override=False)
database_url = os.environ["DATABASE_URL"]
connect_args = (
    {"connect_timeout": int(os.getenv("DB_CONNECT_TIMEOUT", "15"))}
    if database_url.startswith(("postgresql://", "postgresql+"))
    else {}
)
# Do not pin Neon to a manually resolved IP. Neon endpoints rotate/fail over;
# forcing hostaddr can create repeated OperationalError after a reconnect.
engine = create_engine(
    database_url,
    connect_args=connect_args,
    pool_pre_ping=True,
    # Neon pooler connections can be rotated while a long OCR job is running.
    # A fresh connection per transaction prevents a stale pooled socket from
    # breaking the next page.
    poolclass=NullPool,
)


def add(c, t, **values):
    key = str(uuid4())
    c.execute(t.insert().values(id=key, **values))
    return key


def rows(c, t, *where):
    return [dict(x) for x in c.execute(select(t).where(*where)).mappings()]


def one(c, t, *where):
    return c.execute(select(t).where(*where)).mappings().first()


def change(c, t, key, **values):
    c.execute(t.update().where(t.c.id == key).values(**values))
