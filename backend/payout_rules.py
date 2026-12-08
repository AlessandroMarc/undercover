"""UnderCover's payout rules for an approved claim (wording section 10).

Plain functions: no database, no HTTP."""

from dataclasses import dataclass
from math import ceil, inf

from backend.models import (
    Benefit,
    PayoutCalculation,
    PayoutLine,
    PayoutRequest,
    PayoutStep,
    Plan,
    Policy,
)

CASH_LIMIT = 100.0
HOTEL_NIGHT_LIMIT = 350.0
ELECTRONICS_PLUS = "electronics_plus"
TRIP_COST_BENEFITS = ("trip_cancellation", "trip_interruption")

BENEFIT_MAXIMUM = {
    "trip_cancellation": "trip_cancellation_max",
    "trip_interruption": "trip_cancellation_max",
    "trip_delay": "trip_delay_max",
    "baggage_delay": "baggage_delay_max",
    "baggage": "baggage_max",
    "passport": "passport_max",
    "emergency_medical": "emergency_medical_max",
}


@dataclass(frozen=True)
class Rules:
    """What the rules need from UnderCover's records and settings."""

    add_ons: dict[str, dict]
    deductible_benefits: list[str]
    approval_limit: float
    meal_allowance: float


def step(description: str, amount: float) -> PayoutStep:
    return PayoutStep(step=description, amount=round(amount, 2))


def limit_for(line: PayoutLine, policy: Policy, plan: Plan, rules: Rules) -> float:
    """Return the most UnderCover pays for one line, or infinity if it has no limit."""
    travelers = len(policy.travelers)
    match line.kind:
        case "item":
            return plan.per_item_limit * line.quantity
        case "electronics":
            plus = rules.add_ons[ELECTRONICS_PLUS]["electronics_per_item_limit"]
            per_item = (
                plus if ELECTRONICS_PLUS in policy.add_ons else plan.per_item_limit
            )
            return per_item * line.quantity
        case "hotel":
            return HOTEL_NIGHT_LIMIT * ceil(travelers / 2) * line.nights
        case "meals_without_receipts":
            return rules.meal_allowance * travelers * ceil(line.hours / 24)
        case _:
            return inf


def eligible_amount(
    line: PayoutLine, policy: Policy, plan: Plan, rules: Rules
) -> PayoutStep:
    """Return the amount claimed for a line, or its limit if that is lower."""
    limit = limit_for(line, policy, plan, rules)
    if line.amount > limit:
        return step(f"{line.description}, limited to ${limit:,.2f}", limit)
    return step(line.description, line.amount)


def benefit_maximum(policy: Policy, plan: Plan, benefit: Benefit) -> float:
    """Return the most the plan pays for a benefit, and for a trip at most its cost."""
    maximum = getattr(plan, BENEFIT_MAXIMUM[benefit])
    if benefit in TRIP_COST_BENEFITS:
        return min(maximum, policy.trip.trip_cost)
    return maximum


def adjust(
    calculation: list[PayoutStep],
    total: float,
    request: PayoutRequest,
    deductible_due: float,
    maximum: float,
) -> float:
    """Take off what others paid, the deductible and the amount over the maximum."""
    if request.paid_by_others:
        calculation.append(
            step("Less what others have paid or refunded", -request.paid_by_others)
        )
        total -= request.paid_by_others

    if total > 0:
        deductible = min(deductible_due, total)
        if deductible:
            calculation.append(step("Less the deductible", -deductible))
            total -= deductible

    if total > maximum:
        calculation.append(
            step(
                f"Less the amount over the maximum of ${maximum:,.0f}", maximum - total
            )
        )
        total = maximum

    if total < 0:
        calculation.append(step("Nothing is left to pay", -total))
        total = 0.0
    return total


def work_out_payout(
    policy: Policy, plan: Plan, request: PayoutRequest, rules: Rules
) -> PayoutCalculation:
    """Work out the payout on an approved claim, following section 10 of the wording."""
    calculation = [
        eligible_amount(line, policy, plan, rules)
        for line in request.lines
        if line.kind != "cash"
    ]
    cash = sum(line.amount for line in request.lines if line.kind == "cash")
    if cash:
        calculation.append(
            step(f"Cash, up to ${CASH_LIMIT:,.0f} in all", min(cash, CASH_LIMIT))
        )
    total = sum(entry.amount for entry in calculation)
    deductible = plan.deductible if request.benefit in rules.deductible_benefits else 0
    maximum = benefit_maximum(policy, plan, request.benefit)
    payout = round(adjust(calculation, total, request, deductible, maximum), 2)
    return PayoutCalculation(
        calculation=calculation,
        payout=payout,
        needs_sign_off=payout > rules.approval_limit,
    )
