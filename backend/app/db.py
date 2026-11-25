import os
from pathlib import Path
from dotenv import load_dotenv
from uuid import uuid4
from sqlalchemy import create_engine, select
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
engine = create_engine(os.environ["DATABASE_URL"], pool_pre_ping=True)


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
