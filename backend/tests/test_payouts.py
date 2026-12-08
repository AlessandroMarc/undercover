import pytest
from sqlalchemy import text

from backend.db import connect
from backend.models import PayoutLine, Plan, Policy, Trip
from backend.payout_rules import Rules, limit_for

PATH = "/api/claims/{}/payout-calculation"


def line(kind="expense", amount=100.0, quantity=1, name="Line", **more):
    return {
        "description": name,
        "amount": amount,
        "quantity": quantity,
        "kind": kind,
        "nights": 0,
        "hours": 0.0,
    } | more


def calculate(client, benefit, lines, paid_by_others=0.0, claim_id="CLM-1001"):
    body = {"benefit": benefit, "lines": lines, "paid_by_others": paid_by_others}
    response = client.post(PATH.format(claim_id), json=body)
    assert response.status_code == 200, response.text
    return response.json()


def test_a_per_item_limit_and_the_deductible_apply_to_baggage(client):
    result = calculate(
        client,
        "baggage",
        [line("item", 700, name="Suitcase"), line("item", 120, 3, name="Shirts")],
    )
    assert [step["amount"] for step in result["calculation"]] == [300, 120, -50]
    assert result["calculation"][0]["step"] == "Suitcase, limited to $300.00"
    assert result["payout"] == 370.0
    assert result["needs_sign_off"] is False


def test_electronics_follow_the_add_on(client):
    laptop = [line("electronics", 1500, name="Laptop")]
    assert calculate(client, "baggage", laptop)["payout"] == 250.0
    plus = calculate(client, "baggage", laptop, claim_id="CLM-1009")
    assert plus["payout"] == 1150.0
    assert plus["needs_sign_off"] is True


def test_cash_is_capped_in_all(client):
    result = calculate(client, "baggage", [line("cash", 80), line("cash", 70)])
    assert result["calculation"][0]["amount"] == 100.0
    assert result["payout"] == 50.0


def test_hotel_and_the_benefit_maximum(client):
    result = calculate(client, "trip_delay", [line("hotel", 1400, nights=3)])
    assert [step["amount"] for step in result["calculation"]] == [1050, -250]
    assert result["payout"] == 800.0


def test_meals_without_receipts_are_a_daily_allowance(client):
    result = calculate(
        client, "trip_delay", [line("meals_without_receipts", 120, hours=30)]
    )
    assert result["payout"] == 70.0


def test_what_others_paid_comes_off_and_a_deductible_only_where_it_applies(client):
    assert calculate(client, "trip_delay", [line(amount=500)], 200)["payout"] == 300.0
    assert calculate(client, "trip_delay", [line(amount=500)])["payout"] == 500.0
    assert (
        calculate(client, "emergency_medical", [line(amount=1000)])["payout"] == 950.0
    )


def test_a_trip_benefit_is_capped_at_the_trip_cost(client):
    result = calculate(client, "trip_cancellation", [line(amount=4000)])
    assert result["payout"] == 3100.0
    assert result["needs_sign_off"] is True


def test_nothing_left_to_pay(client):
    result = calculate(client, "trip_delay", [line(amount=100)], 150)
    assert result["payout"] == 0.0
    assert result["calculation"][-1] == {
        "step": "Nothing is left to pay",
        "amount": 50.0,
    }


def test_the_sign_off_flag_follows_the_approval_limit_setting(client):
    lines = [line(amount=1500)]
    assert calculate(client, "trip_cancellation", lines)["needs_sign_off"] is True
    with connect() as conn:
        conn.execute(
            text(
                "UPDATE settings SET value = '5000' WHERE key = 'payout_approval_limit'"
            )
        )
        conn.commit()
    assert calculate(client, "trip_cancellation", lines)["needs_sign_off"] is False


def test_unknown_claim_and_benefit(client):
    body = {"benefit": "baggage", "lines": [], "paid_by_others": 0}
    assert client.post(PATH.format("CLM-0000"), json=body).status_code == 404
    body["benefit"] = "teleportation"
    assert client.post(PATH.format("CLM-1001"), json=body).status_code == 422


@pytest.mark.parametrize(
    ("travelers", "hotel", "meals"), [(1, 350, 35), (2, 350, 70), (3, 700, 105)]
)
def test_hotel_rooms_and_meals_follow_the_travelers(travelers, hotel, meals):
    policy = Policy(
        policy_id="P", customer_id="C", plan="premium", add_ons=[], purchased_on="",
        sold_through="", status="active", travelers=["t"] * travelers,
        trip=Trip(destination="", departs_on="", returns_on="", trip_cost=1000),
    )  # fmt: skip
    plan = Plan.model_validate_json(
        '{"plan":"premium","name":"","trip_cancellation_max":1,"trip_delay_waiting_hours":1,'
        '"trip_delay_max":1,"baggage_delay_waiting_hours":1,"baggage_delay_max":1,'
        '"baggage_max":1,"per_item_limit":1,"passport_max":1,"emergency_medical_max":1,"deductible":0}'
    )
    rules = Rules({}, [], 1000.0, 35.0)
    one_night = PayoutLine(
        description="", amount=0, quantity=1, kind="hotel", nights=1, hours=0
    )
    one_day = PayoutLine(
        description="",
        amount=0,
        quantity=1,
        kind="meals_without_receipts",
        nights=0,
        hours=24,
    )
    assert limit_for(one_night, policy, plan, rules) == hotel
    assert limit_for(one_day, policy, plan, rules) == meals
