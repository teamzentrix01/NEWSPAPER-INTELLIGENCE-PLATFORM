import os
from pathlib import Path
from dotenv import load_dotenv
from uuid import uuid4
from time import perf_counter
from sqlalchemy import create_engine, event, select, Table, Column, String, ForeignKey, DateTime, func, Uuid, MetaData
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
from . import performance

# Kept outside the immutable baseline metadata; created in migration 0002.
performance_metrics = Table(
    "processing_metrics",
    MetaData(),
    Column("id", Uuid(as_uuid=False), primary_key=True),
    Column("org_id", Uuid(as_uuid=False), ForeignKey("organizations.id"), nullable=False, index=True),
    Column("job_id", Uuid(as_uuid=False), ForeignKey("processing_jobs.id"), nullable=False, index=True),
    Column("page_id", Uuid(as_uuid=False), ForeignKey("newspaper_pages.id"), nullable=True, index=True),
    Column("kind", String, nullable=False),
    Column("data", doc, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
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
    # Neon hostname resolution can fail intermittently on Windows networks.
    # When DATABASE_HOSTADDR is configured, psycopg connects to that address
    # while retaining DATABASE_URL's hostname for TLS/SNI semantics.
    postgres_connect_args = {}
    hostaddr = os.getenv("DATABASE_HOSTADDR", "").strip()
    if hostaddr:
        postgres_connect_args["hostaddr"] = hostaddr
    engine = create_engine(
        database_url,
        connect_args=postgres_connect_args,
        pool_pre_ping=True,
    )

    @event.listens_for(engine, "connect")
    def postgres_connection(dbapi_connection, _connection_record):
        """Allow long OCR/YOLO extraction transactions to finish on Neon.

        Page extraction performs model inference before its final database
        writes. Neon can otherwise terminate the transaction while it is idle
        during that inference, leaving pages without rendered image assets.
        """
        with dbapi_connection.cursor() as cursor:
            cursor.execute("SET idle_in_transaction_session_timeout = '30min'")
            cursor.execute("SET statement_timeout = '30min'")


@event.listens_for(engine, "before_cursor_execute")
def _start_query_timer(_conn, _cursor, _statement, _parameters, context, _many):
    context._perf_started = perf_counter()


@event.listens_for(engine, "after_cursor_execute")
def _finish_query_timer(_conn, _cursor, _statement, _parameters, context, _many):
    metrics = performance.current()
    started = getattr(context, "_perf_started", None)
    if metrics is not None and started is not None:
        metrics["database_execute_seconds"] = metrics.get("database_execute_seconds", 0.0) + perf_counter() - started


def add(c, t, **values):
    key = str(uuid4())
    c.execute(t.insert().values(id=key, **values))
    return key


def rows(c, t, *where):
    return [dict(x) for x in c.execute(select(t).where(*where)).mappings()]


def rows_for_ids(c, t, column, ids, *extra):
    values = [value for value in ids if value is not None]
    if not values:
        return []
    return rows(c, t, column.in_(values), *extra)


def one(c, t, *where):
    return c.execute(select(t).where(*where)).mappings().first()


def change(c, t, key, **values):
    c.execute(t.update().where(t.c.id == key).values(**values))
