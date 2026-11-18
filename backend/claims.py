"""The claims queue and the workflow of a claim: start, steps, decision, payment."""

import json
import sqlite3

from fastapi import APIRouter, HTTPException

from backend.common import Db, document, now, payout_limit
from backend.models import (
    AWAITING_SIGNOFF,
    DECIDED,
    IN_PROGRESS,
    NEEDS_HANDLER,
    WAITING,
    Claim,
    ClaimSummary,
    Decision,
    Handler,
    NewFailure,
    NewPayment,
    NewSignOff,
    NewStep,
    Payment,
    SignOff,
    Step,
    StepKind,
)

router = APIRouter()

MAX_ATTEMPTS = 2
SETTLED = (AWAITING_SIGNOFF, DECIDED)


def claim_row(db: sqlite3.Connection, claim_id: str) -> sqlite3.Row:
    row = db.execute("SELECT * FROM claims WHERE claim_id = ?", (claim_id,)).fetchone()
    if row is None:
        raise HTTPException(404, f"{claim_id} not found")
    return row


def refuse_if_decided(row: sqlite3.Row) -> None:
    if row["status"] in SETTLED:
        raise HTTPException(409, f"{row['claim_id']} is already decided")


def set_status(db: sqlite3.Connection, claim_id: str, status: str) -> None:
    db.execute("UPDATE claims SET status = ? WHERE claim_id = ?", (status, claim_id))


def insert_step(
    db: sqlite3.Connection, claim_id: str, kind: StepKind, text: str
) -> Step:
    created_at = now()
    cursor = db.execute(
        "INSERT INTO steps (claim_id, kind, text, created_at) VALUES (?, ?, ?, ?)",
        (claim_id, kind, text, created_at),
    )
    return Step(id=cursor.lastrowid or 0, kind=kind, text=text, created_at=created_at)


def record_payment(db: sqlite3.Connection, claim_id: str, amount: float) -> Payment:
    paid_on = now()
    db.execute("INSERT INTO payments VALUES (?, ?, ?)", (claim_id, amount, paid_on))
    return Payment(amount=amount, paid_on=paid_on)


def build_claim(db: sqlite3.Connection, row: sqlite3.Row) -> Claim:
    decision = None
    if row["decision"]:
        decision = Decision(
            decision=row["decision"],
            payout=row["payout"],
            explanation=row["explanation"],
            policy_section=row["policy_section"],
        )
    payment = db.execute(
        "SELECT amount, paid_on FROM payments WHERE claim_id = ?", (row["claim_id"],)
    ).fetchone()
    sign_off = None
    if row["signed_off_by"]:
        handler = Handler.model_validate_json(
            document(db, "handlers", row["signed_off_by"])
        )
        sign_off = SignOff(
            handler_id=handler.handler_id,
            handler_name=handler.name,
            signed_off_on=row["signed_off_on"],
        )
    return Claim(
        **json.loads(row["body"]),
        status=row["status"],
        decision=decision,
        payment=Payment(**payment) if payment else None,
        sign_off=sign_off,
    )


@router.get("/api/claims", operation_id="list_claims")
def list_claims(db: Db) -> list[ClaimSummary]:
    """List every claim in the queue with its status."""
    rows = db.execute(
        "SELECT claim_id, status, decision, payout, body,"
        " (SELECT json_extract(body, '$.name') FROM customers"
        "  WHERE id = claims.customer_id) AS customer_name"
        " FROM claims ORDER BY claim_id"
    ).fetchall()
    summaries = []
    for row in rows:
        body = json.loads(row["body"])
        summaries.append(
            ClaimSummary(
                claim_id=row["claim_id"],
                customer_name=row["customer_name"],
                claim_type=body["claim_type"],
                summary=body["summary"],
                amount_claimed=body["amount_claimed"],
                status=row["status"],
                decision=row["decision"],
                payout=row["payout"],
            )
        )
    return summaries


@router.get("/api/claims/{claim_id}", operation_id="get_claim")
def get_claim(claim_id: str, db: Db) -> Claim:
    """Get one claim in full, with its status, decision, payment and sign-off."""
    return build_claim(db, claim_row(db, claim_id))


@router.post("/api/claims/{claim_id}/start", operation_id="start_claim")
def start_claim(claim_id: str, db: Db) -> Claim:
    """Mark a claim as in progress when the agent starts work on it."""
    row = claim_row(db, claim_id)
    if row["status"] == NEEDS_HANDLER:
        raise HTTPException(409, f"{claim_id} is left for a handler")
    refuse_if_decided(row)
    with db:
        db.execute(
            "UPDATE claims SET status = ?, attempts = attempts + 1 WHERE claim_id = ?",
            (IN_PROGRESS, claim_id),
        )
    return build_claim(db, claim_row(db, claim_id))


@router.post("/api/claims/{claim_id}/failure", operation_id="fail_claim")
def fail_claim(claim_id: str, failure: NewFailure, db: Db) -> Claim:
    """Send a claim the agent could not finish back to the queue or to a handler."""
    row = claim_row(db, claim_id)
    if row["status"] != IN_PROGRESS:
        raise HTTPException(409, f"{claim_id} is not in progress")
    left = row["attempts"] >= MAX_ATTEMPTS
    note = f"Attempt {row['attempts']} failed: {failure.reason}."
    note += " Left for a handler." if left else " Back in the queue."
    with db:
        set_status(db, claim_id, NEEDS_HANDLER if left else WAITING)
        insert_step(db, claim_id, "message", note)
    return build_claim(db, claim_row(db, claim_id))


@router.get("/api/claims/{claim_id}/steps", operation_id="list_steps")
def list_steps(claim_id: str, db: Db) -> list[Step]:
    """List what the agent did on a claim, oldest first."""
    claim_row(db, claim_id)
    rows = db.execute(
        "SELECT id, kind, text, created_at FROM steps WHERE claim_id = ? ORDER BY id",
        (claim_id,),
    ).fetchall()
    return [Step(**row) for row in rows]


@router.post("/api/claims/{claim_id}/steps", operation_id="add_step")
def add_step(claim_id: str, step: NewStep, db: Db) -> Step:
    """Record one step the agent took on a claim."""
    claim_row(db, claim_id)
    with db:
        return insert_step(db, claim_id, step.kind, step.text)


@router.post("/api/claims/{claim_id}/decision", operation_id="decide_claim")
def decide_claim(claim_id: str, decision: Decision, db: Db) -> Claim:
    """Record the agent's decision, holding the payment above the approval limit."""
    refuse_if_decided(claim_row(db, claim_id))
    if (decision.decision == "approve") != (decision.payout > 0):
        raise HTTPException(
            422, "Only an approval has a payout, and it must be above zero"
        )
    over_limit = decision.payout > payout_limit(db)
    with db:
        db.execute(
            "UPDATE claims SET status = ?, decision = ?, payout = ?, explanation = ?,"
            " policy_section = ? WHERE claim_id = ?",
            (
                AWAITING_SIGNOFF if over_limit else DECIDED,
                decision.decision,
                decision.payout,
                decision.explanation,
                decision.policy_section,
                claim_id,
            ),
        )
    return build_claim(db, claim_row(db, claim_id))


@router.post("/api/claims/{claim_id}/payment", operation_id="pay_claim")
def pay_claim(claim_id: str, payment: NewPayment, db: Db) -> Payment:
    """Pay an approved claim, refusing a payout over the limit before sign-off."""
    row = claim_row(db, claim_id)
    if row["decision"] != "approve":
        raise HTTPException(409, f"{claim_id} is not approved")
    if row["payout"] > payout_limit(db) and not row["signed_off_by"]:
        raise HTTPException(
            409, f"{claim_id} needs a handler's sign-off before payment"
        )
    if payment.amount != row["payout"]:
        raise HTTPException(409, f"The approved payout is {row['payout']:.2f}")
    if db.execute("SELECT 1 FROM payments WHERE claim_id = ?", (claim_id,)).fetchone():
        raise HTTPException(409, f"{claim_id} is already paid")
    with db:
        return record_payment(db, claim_id, payment.amount)


@router.post("/api/claims/{claim_id}/sign-off", operation_id="sign_off_claim")
def sign_off_claim(claim_id: str, sign_off: NewSignOff, db: Db) -> Claim:
    """Let a handler sign off a payout over the limit, which releases the payment."""
    row = claim_row(db, claim_id)
    handler = Handler.model_validate_json(document(db, "handlers", sign_off.handler_id))
    if not handler.can_approve_over_limit:
        raise HTTPException(
            403, f"{handler.name} cannot sign off payouts over the limit"
        )
    if row["status"] != AWAITING_SIGNOFF:
        raise HTTPException(409, f"{claim_id} is not waiting for sign-off")
    with db:
        db.execute(
            "UPDATE claims SET status = ?, signed_off_by = ?, signed_off_on = ?"
            " WHERE claim_id = ?",
            (DECIDED, handler.handler_id, now(), claim_id),
        )
        record_payment(db, claim_id, row["payout"])
    return build_claim(db, claim_row(db, claim_id))
