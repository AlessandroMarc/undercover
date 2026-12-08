"""What the route modules share: the database, the clock and the stored documents."""

from datetime import UTC, datetime
from typing import Annotated, Literal

from fastapi import Depends, HTTPException
from sqlalchemy import Connection, RowMapping, Table, select

from backend.db import claims, get_db, handlers, plans, policies, settings
from backend.db import customers as customer_table

Db = Annotated[Connection, Depends(get_db)]

DOCUMENT_TABLES: dict[str, Table] = {
    "policies": policies,
    "customers": customer_table,
    "plans": plans,
    "handlers": handlers,
}


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def document(
    db: Connection,
    table: Literal["policies", "customers", "plans", "handlers"],
    key: str,
) -> str:
    """Return the stored JSON of a reference record, or 404."""
    records = DOCUMENT_TABLES[table]
    body = db.execute(select(records.c.body).where(records.c.id == key)).scalar()
    if body is None:
        raise HTTPException(404, f"{key} not found")
    return body


def setting(db: Connection, key: str) -> str:
    return db.execute(
        select(settings.c.value).where(settings.c.key == key)
    ).scalar_one()


def payout_limit(db: Connection) -> float:
    return float(setting(db, "payout_approval_limit"))


def claim_row(db: Connection, claim_id: str) -> RowMapping:
    row = (
        db.execute(select(claims).where(claims.c.claim_id == claim_id))
        .mappings()
        .first()
    )
    if row is None:
        raise HTTPException(404, f"{claim_id} not found")
    return row
