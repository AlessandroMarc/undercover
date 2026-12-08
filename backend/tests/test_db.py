from pathlib import Path

from sqlalchemy import select

from backend import db, seed
from backend.db import claims

POSTGRES = "postgresql://postgres.abc:p%40ss@aws-0-eu.pooler.supabase.com:5432/postgres"


def test_without_database_url_the_backend_uses_sqlite(client, tmp_path):
    assert db.database_url() == f"sqlite:///{tmp_path / 'test.db'}"
    assert db.get_engine().dialect.name == "sqlite"


def test_database_url_selects_postgres_with_the_psycopg_driver(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", POSTGRES)
    assert db.database_url() == POSTGRES.replace(
        "postgresql://", "postgresql+psycopg://"
    )


def test_an_empty_database_url_counts_as_none(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "")
    assert db.database_url().startswith("sqlite:///")


def test_the_postgres_engine_has_a_small_pool_and_our_schema(monkeypatch):
    seen = {}
    monkeypatch.setattr(db, "create_engine", lambda url, **kwargs: seen.update(kwargs))
    db.make_engine.__wrapped__(db.database_url_for(POSTGRES))
    assert seen["pool_size"] == 4
    assert seen["max_overflow"] == 0
    assert seen["connect_args"] == {"options": "-c search_path=undercover"}


def test_reset_loads_everything_again(client):
    engine = db.get_engine()
    with engine.begin() as conn:
        conn.execute(claims.update().values(status="decided"))
    seed.reset(engine)
    with engine.connect() as conn:
        statuses = set(conn.execute(select(claims.c.status)).scalars())
    assert statuses == {"waiting"}


def test_no_router_writes_sql_and_only_db_builds_an_engine():
    for module in Path(db.__file__).parent.glob("*.py"):
        source = module.read_text(encoding="utf-8")
        if module.name != "db.py":
            for forbidden in ("create_engine", "sqlite", "DATABASE_URL", "undercover"):
                assert forbidden not in source.replace("UnderCover", ""), module.name
        if module.name not in ("seed.py", "db.py"):
            for forbidden in ("SELECT ", "INSERT ", "UPDATE ", "DELETE "):
                assert forbidden not in source, (module.name, forbidden)
