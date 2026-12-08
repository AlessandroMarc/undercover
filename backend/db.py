"""The database: SQLite for the tests and local work, Postgres on Supabase."""

import os
from collections.abc import Iterator
from functools import cache
from pathlib import Path

from sqlalchemy import (
    Column,
    Connection,
    Engine,
    Float,
    Integer,
    MetaData,
    Table,
    Text,
    UniqueConstraint,
    create_engine,
    make_url,
    text,
)

DEFAULT_DB = Path(__file__).parent / "undercover.db"
SCHEMA = "undercover"
POOL_SIZE = 4

metadata = MetaData()


def records(name: str) -> Table:
    """A table of JSON documents, each stored under its id."""
    return Table(
        name,
        metadata,
        Column("id", Text, primary_key=True),
        Column("body", Text, nullable=False),
    )


settings = Table(
    "settings",
    metadata,
    Column("key", Text, primary_key=True),
    Column("value", Text, nullable=False),
)
sections = Table(
    "sections",
    metadata,
    Column("document", Text, primary_key=True),
    Column("number", Integer, primary_key=True),
    Column("title", Text, nullable=False),
    Column("body", Text, nullable=False),
)
policies = records("policies")
customers = records("customers")
plans = records("plans")
handlers = records("handlers")
claims = Table(
    "claims",
    metadata,
    Column("claim_id", Text, primary_key=True),
    Column("customer_id", Text, nullable=False),
    Column("body", Text, nullable=False),
    Column("status", Text, nullable=False),
    Column("decision", Text),
    Column("payout", Float),
    Column("explanation", Text),
    Column("policy_section", Text),
    Column("signed_off_by", Text),
    Column("signed_off_on", Text),
    Column("attempts", Integer, nullable=False, server_default="0"),
)
payments = Table(
    "payments",
    metadata,
    Column("claim_id", Text, primary_key=True),
    Column("amount", Float, nullable=False),
    Column("paid_on", Text, nullable=False),
    Column("signed_off_by", Text),
    Column("signed_off_on", Text),
)
runs = Table(
    "runs",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("cap", Integer, nullable=False),
    Column("status", Text, nullable=False),
    Column("summary", Text),
    Column("started_at", Text, nullable=False),
    Column("finished_at", Text),
    Column("todos", Text, nullable=False, server_default="[]"),
)
run_claims = Table(
    "run_claims",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("run_id", Integer, nullable=False),
    Column("claim_id", Text, nullable=False),
    UniqueConstraint("run_id", "claim_id"),
)
steps = Table(
    "steps",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("claim_id", Text, nullable=False),
    Column("kind", Text, nullable=False),
    Column("text", Text, nullable=False),
    Column("created_at", Text, nullable=False),
)


def database_url_for(url: str) -> str:
    """Change Supabase's connection string to the one for the psycopg driver."""
    return make_url(url).set(drivername="postgresql+psycopg").render_as_string(False)


def database_url() -> str:
    """Supabase's Postgres if DATABASE_URL is set, otherwise the SQLite file."""
    url = os.environ.get("DATABASE_URL")
    if url:
        return database_url_for(url)
    return f"sqlite:///{os.environ.get('UNDERCOVER_DB', DEFAULT_DB)}"


@cache
def make_engine(url: str) -> Engine:
    """One engine for each database. Postgres gets our schema and a small pool."""
    if url.startswith("sqlite"):
        return create_engine(url)
    return create_engine(
        url,
        pool_size=POOL_SIZE,
        max_overflow=0,
        pool_pre_ping=True,
        connect_args={"options": f"-c search_path={SCHEMA}"},
    )


def get_engine() -> Engine:
    return make_engine(database_url())


def connect() -> Connection:
    return get_engine().connect()


def get_db() -> Iterator[Connection]:
    """Give a request its own connection and close it afterwards."""
    with connect() as conn:
        yield conn


def create_tables(engine: Engine) -> None:
    """Make our schema on Postgres, then the tables, unless they are there."""
    if engine.dialect.name == "postgresql":
        with engine.begin() as conn:
            conn.execute(text(f"CREATE SCHEMA IF NOT EXISTS {SCHEMA}"))
    metadata.create_all(engine)


def drop_tables(engine: Engine) -> None:
    """Remove everything of ours: the whole schema on Postgres, the tables on SQLite."""
    if engine.dialect.name == "postgresql":
        with engine.begin() as conn:
            conn.execute(text(f"DROP SCHEMA IF EXISTS {SCHEMA} CASCADE"))
    else:
        metadata.drop_all(engine)
