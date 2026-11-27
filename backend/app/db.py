import os
from pathlib import Path
from dotenv import load_dotenv
from uuid import uuid4
from sqlalchemy import create_engine, event, select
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
local_data = Path(__file__).resolve().parents[1] / "data"
database_url = os.getenv("DATABASE_URL", f"sqlite:///{(local_data / 'newspaper.db').as_posix()}")
if database_url.startswith("sqlite"):
    local_data.mkdir(parents=True, exist_ok=True)
    engine = create_engine(
        database_url,
        connect_args={"check_same_thread": False, "timeout": 30},
        pool_pre_ping=True,
    )
    @event.listens_for(engine, "connect")
    def sqlite_connection(dbapi_connection, _connection_record):
        dbapi_connection.execute("PRAGMA foreign_keys=ON")

    with engine.connect() as connection:
        connection.exec_driver_sql("PRAGMA journal_mode=WAL")
else:
    engine = create_engine(database_url, pool_pre_ping=True)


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
