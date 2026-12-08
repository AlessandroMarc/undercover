"""Load UnderCover's records from data/ into the database."""

import json
import re
from pathlib import Path

from sqlalchemy import Connection, Engine, Table, delete, func, insert, select

from backend.db import (
    claims,
    create_tables,
    customers,
    drop_tables,
    get_engine,
    handlers,
    plans,
    policies,
    sections,
    settings,
)
from backend.models import WAITING

DATA_DIR = Path(__file__).parent.parent / "data"
HERE = Path(__file__).parent
DOCUMENTS = {"policy-wording": "policy_wording.md", "claims-manual": "claims_manual.md"}
HEADING = re.compile(r"^## (\d+)\. (.+)$", re.MULTILINE)


def read_json(name: str):
    return json.loads((DATA_DIR / name).read_text(encoding="utf-8"))


def settings_from_data() -> dict[str, str]:
    """The settings that come from company.json and plans.json."""
    company = read_json("company.json")
    plan_data = read_json("plans.json")
    return {
        "payout_approval_limit": str(company["payout_approval_limit"]),
        "meal_allowance": str(company["meal_allowance_without_receipts"]["amount"]),
        "add_ons": json.dumps({a["add_on"]: a for a in plan_data["add_ons"]}),
        "deductible_benefits": json.dumps(plan_data["deductible_applies_to"]),
    }


def seed(engine: Engine) -> None:
    """Create the tables, refresh the documents and load the records once."""
    create_tables(engine)
    with engine.begin() as conn:
        conn.execute(delete(settings))
        conn.execute(
            insert(settings),
            [
                {"key": key, "value": value}
                for key, value in {
                    "instructions_queue": (HERE / "instructions_queue.md").read_text(
                        encoding="utf-8"
                    ),
                    "instructions_claim": (HERE / "instructions_claim.md").read_text(
                        encoding="utf-8"
                    ),
                    **settings_from_data(),
                }.items()
            ],
        )
        load_sections(conn)
        if conn.execute(select(func.count()).select_from(claims)).scalar_one():
            return
        load(conn, policies, read_json("policies.json"), "policy_id")
        load(conn, customers, read_json("customers.json"), "customer_id")
        load(conn, plans, read_json("plans.json")["plans"], "plan")
        load(conn, handlers, read_json("handlers.json"), "handler_id")
        conn.execute(
            insert(claims),
            [
                {
                    "claim_id": claim["claim_id"],
                    "customer_id": claim["customer_id"],
                    "body": json.dumps(
                        {k: v for k, v in claim.items() if k != "status"}
                    ),
                    "status": WAITING,
                }
                for claim in read_json("claims.json")
            ],
        )


def load(conn: Connection, table: Table, records: list[dict], key: str) -> None:
    """Store each record as a JSON document under its id."""
    conn.execute(
        insert(table),
        [{"id": record[key], "body": json.dumps(record)} for record in records],
    )


def split_sections(text: str) -> list[tuple[int, str, str]]:
    """Split a document at its numbered headings into (number, title, body)."""
    headings = list(HEADING.finditer(text))
    ends = [heading.start() for heading in headings[1:]] + [len(text)]
    return [
        (int(heading.group(1)), heading.group(2), text[heading.end() : end].strip())
        for heading, end in zip(headings, ends, strict=True)
    ]


def load_sections(conn: Connection) -> None:
    """Store the policy wording and the claims manual a section at a time."""
    conn.execute(delete(sections))
    for document, name in DOCUMENTS.items():
        text = (DATA_DIR / name).read_text(encoding="utf-8")
        conn.execute(
            insert(sections),
            [
                {"document": document, "number": n, "title": t, "body": b}
                for n, t, b in split_sections(text)
            ],
        )


def reset(engine: Engine) -> None:
    """Throw everything away and load data/ again."""
    drop_tables(engine)
    seed(engine)


if __name__ == "__main__":
    reset(get_engine())
    print("Loaded the records from data/.")
