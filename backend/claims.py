"""The claims queue and the workflow of a claim: start, steps, decision, payment."""

import json

from fastapi import APIRouter, BackgroundTasks, HTTPException
from sqlalchemy import Connection, RowMapping, insert, select, update

from backend.agent_client import notify_signoff
from backend.common import Db, claim_row, document, now, payout_limit
from backend.db import claims, customers, payments, steps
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


def refuse_if_decided(row: RowMapping) -> None:
    if row["decision"] is not None:
        raise HTTPException(409, f"{row['claim_id']} is already decided")


def change_claim(db: Connection, claim_id: str, **values) -> None:
    db.execute(update(claims).where(claims.c.claim_id == claim_id).values(**values))


def insert_step(db: Connection, claim_id: str, kind: StepKind, text: str) -> Step:
    created_at = now()
    step_id = db.execute(
        insert(steps)
        .values(claim_id=claim_id, kind=kind, text=text, created_at=created_at)
        .returning(steps.c.id)
    ).scalar_one()
    return Step(id=step_id, kind=kind, text=text, created_at=created_at)


def record_payment(db: Connection, row: RowMapping) -> None:
    """Pay a claim its approved payout, noting who signed it off and when."""
    db.execute(
        insert(payments).values(
            claim_id=row["claim_id"],
            amount=row["payout"],
            paid_on=now(),
            signed_off_by=row["signed_off_by"],
            signed_off_on=row["signed_off_on"],
        )
    )


def build_claim(db: Connection, row: RowMapping) -> Claim:
    decision = None
    if row["decision"]:
        decision = Decision(
            decision=row["decision"],
            payout=row["payout"],
            explanation=row["explanation"],
            policy_section=row["policy_section"],
        )
    payment = (
        db.execute(
            select(
                payments.c.amount,
                payments.c.paid_on,
                payments.c.signed_off_by,
                payments.c.signed_off_on,
            ).where(payments.c.claim_id == row["claim_id"])
        )
        .mappings()
        .first()
    )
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
        attempts=row["attempts"],
        decision=decision,
        payment=Payment(**payment) if payment else None,
        sign_off=sign_off,
    )


def current_claim(db: Connection, claim_id: str) -> Claim:
    return build_claim(db, claim_row(db, claim_id))


@router.get("/api/claims", operation_id="list_claims")
def list_claims(db: Db) -> list[ClaimSummary]:
    """List every claim in the queue with its status."""
    names = {
        row.id: json.loads(row.body)["name"]
        for row in db.execute(select(customers.c.id, customers.c.body))
    }
    rows = db.execute(select(claims).order_by(claims.c.claim_id)).mappings()
    summaries = []
    for row in rows:
        body = json.loads(row["body"])
        summaries.append(
            ClaimSummary(
                claim_id=row["claim_id"],
                customer_name=names[row["customer_id"]],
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
    return current_claim(db, claim_id)


@router.post("/api/claims/{claim_id}/start", operation_id="start_claim")
def start_claim(claim_id: str, db: Db) -> Claim:
    """Mark a claim as in progress when the agent starts work on it."""
    row = claim_row(db, claim_id)
    if row["status"] == NEEDS_HANDLER:
        raise HTTPException(409, f"{claim_id} is left for a handler")
    refuse_if_decided(row)
    change_claim(db, claim_id, status=IN_PROGRESS, attempts=claims.c.attempts + 1)
    db.commit()
    return current_claim(db, claim_id)


@router.post("/api/claims/{claim_id}/failure", operation_id="fail_claim")
def fail_claim(claim_id: str, failure: NewFailure, db: Db) -> Claim:
    """Send a claim the agent could not finish back to the queue or to a handler."""
    row = claim_row(db, claim_id)
    if row["status"] != IN_PROGRESS:
        raise HTTPException(409, f"{claim_id} is not in progress")
    if row["decision"] is not None:
        raise HTTPException(
            409, f"{claim_id} has a decision, so it cannot be restarted"
        )
    left = row["attempts"] >= MAX_ATTEMPTS
    note = f"Attempt {row['attempts']} failed: {failure.reason}."
    note += " Left for a handler." if left else " Back in the queue."
    change_claim(db, claim_id, status=NEEDS_HANDLER if left else WAITING)
    insert_step(db, claim_id, "message", note)
    db.commit()
    return current_claim(db, claim_id)


@router.get("/api/claims/{claim_id}/steps", operation_id="list_steps")
def list_steps(claim_id: str, db: Db) -> list[Step]:
    """List what the agent did on a claim, oldest first."""
    claim_row(db, claim_id)
    rows = db.execute(
        select(steps.c.id, steps.c.kind, steps.c.text, steps.c.created_at)
        .where(steps.c.claim_id == claim_id)
        .order_by(steps.c.id)
    ).mappings()
    return [Step(**row) for row in rows]


@router.post("/api/claims/{claim_id}/steps", operation_id="add_step")
def add_step(claim_id: str, step: NewStep, db: Db) -> Step:
    """Record one step the agent took on a claim."""
    claim_row(db, claim_id)
    recorded = insert_step(db, claim_id, step.kind, step.text)
    db.commit()
    return recorded


@router.post("/api/claims/{claim_id}/decision", operation_id="decide_claim")
def decide_claim(claim_id: str, decision: Decision, db: Db) -> Claim:
    """Record the agent's decision, holding the payment above the approval limit."""
    row = claim_row(db, claim_id)
    if (row["decision"], row["payout"]) == (decision.decision, decision.payout):
        return build_claim(db, row)
    refuse_if_decided(row)
    if (decision.decision == "approve") != (decision.payout > 0):
        raise HTTPException(
            422, "Only an approval has a payout, and it must be above zero"
        )
    status = DECIDED
    if decision.decision == "approve":
        over_limit = decision.payout > payout_limit(db)
        status = AWAITING_SIGNOFF if over_limit else IN_PROGRESS
    change_claim(
        db,
        claim_id,
        status=status,
        decision=decision.decision,
        payout=decision.payout,
        explanation=decision.explanation,
        policy_section=decision.policy_section,
    )
    db.commit()
    return current_claim(db, claim_id)


@router.post("/api/claims/{claim_id}/payment", operation_id="pay_claim")
def pay_claim(claim_id: str, payment: NewPayment, db: Db) -> Claim:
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
    paid = db.execute(
        select(payments.c.claim_id).where(payments.c.claim_id == claim_id)
    ).first()
    if not paid:
        record_payment(db, row)
        change_claim(db, claim_id, status=DECIDED)
        db.commit()
    return current_claim(db, claim_id)


@router.post("/api/claims/{claim_id}/sign-off", operation_id="sign_off_claim")
def sign_off_claim(
    claim_id: str, sign_off: NewSignOff, db: Db, background: BackgroundTasks
) -> Claim:
    """Let a handler sign off a payout over the limit, and tell the agent."""
    row = claim_row(db, claim_id)
    handler = Handler.model_validate_json(document(db, "handlers", sign_off.handler_id))
    if not handler.can_approve_over_limit:
        raise HTTPException(
            403, f"{handler.name} cannot sign off payouts over the limit"
        )
    if row["status"] != AWAITING_SIGNOFF:
        raise HTTPException(409, f"{claim_id} is not waiting for sign-off")
    change_claim(
        db,
        claim_id,
        status=IN_PROGRESS,
        signed_off_by=handler.handler_id,
        signed_off_on=now(),
    )
    db.commit()
    background.add_task(notify_signoff, claim_id)
    return current_claim(db, claim_id)
