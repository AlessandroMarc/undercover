"""What the route modules share: the database, the clock and the stored documents."""

import sqlite3
from datetime import UTC, datetime
from typing import Annotated, Literal

from fastapi import Depends, HTTPException

from backend.db import get_db

Db = Annotated[sqlite3.Connection, Depends(get_db)]

DOCUMENT_QUERIES = {
    "policies": "SELECT body FROM policies WHERE id = ?",
    "customers": "SELECT body FROM customers WHERE id = ?",
    "plans": "SELECT body FROM plans WHERE id = ?",
    "handlers": "SELECT body FROM handlers WHERE id = ?",
}


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def document(
    db: sqlite3.Connection,
    table: Literal["policies", "customers", "plans", "handlers"],
    key: str,
) -> str:
    """Return the stored JSON of a reference record, or 404."""
    row = db.execute(DOCUMENT_QUERIES[table], (key,)).fetchone()
    if row is None:
        raise HTTPException(404, f"{key} not found")
    return row["body"]


def setting(db: sqlite3.Connection, key: str) -> str:
    return db.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()[0]


def payout_limit(db: sqlite3.Connection) -> float:
    return float(setting(db, "payout_approval_limit"))


def claim_row(db: sqlite3.Connection, claim_id: str) -> sqlite3.Row:
    row = db.execute("SELECT * FROM claims WHERE claim_id = ?", (claim_id,)).fetchone()
    if row is None:
        raise HTTPException(404, f"{claim_id} not found")
    return row
