"""Working out the payout on an approved claim."""

import json

from fastapi import APIRouter

from backend.common import Db, claim_row, document, setting
from backend.models import PayoutCalculation, PayoutRequest, Plan, Policy
from backend.payout_rules import Rules
from backend.payout_rules import work_out_payout as apply_rules

router = APIRouter()


@router.post(
    "/api/claims/{claim_id}/payout-calculation", operation_id="work_out_payout"
)
def work_out_payout(claim_id: str, request: PayoutRequest, db: Db) -> PayoutCalculation:
    """Work out the payout on an approved claim from its policy and the payout rules."""
    policy_id = json.loads(claim_row(db, claim_id)["body"])["policy_id"]
    policy = Policy.model_validate_json(document(db, "policies", policy_id))
    plan = Plan.model_validate_json(document(db, "plans", policy.plan))
    rules = Rules(
        add_ons=json.loads(setting(db, "add_ons")),
        deductible_benefits=json.loads(setting(db, "deductible_benefits")),
        approval_limit=float(setting(db, "payout_approval_limit")),
        meal_allowance=float(setting(db, "meal_allowance")),
    )
    return apply_rules(policy, plan, request, rules)
