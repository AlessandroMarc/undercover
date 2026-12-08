from pathlib import Path

import httpx
from sqlalchemy import select

from backend import agent_client, claims
from backend.db import claims as table
from backend.db import connect, payments
from backend.tests.test_workflow import CLAIM, decide, pay, sign_off


def get(client, claim_id=CLAIM):
    return client.get(f"/api/claims/{claim_id}").json()


def payment_rows():
    with connect() as conn:
        return conn.execute(select(payments)).all()


def test_a_repeated_decision_returns_the_claim_and_keeps_the_first_reasons(client):
    first = decide(client).json()
    again = client.post(
        f"/api/claims/{CLAIM}/decision",
        json={
            "decision": "approve",
            "payout": 420.0,
            "explanation": "Said another way.",
            "policy_section": "3. Trip Delay",
        },
    )
    assert again.status_code == 200
    assert again.json() == first
    assert decide(client, payout=421.0).status_code == 409
    assert decide(client, "refer", 0.0).status_code == 409


def test_a_repeated_payment_is_done_and_pays_once(client):
    decide(client)
    first = pay(client, 420.0).json()
    again = pay(client, 420.0)
    assert again.status_code == 200
    assert again.json() == first
    assert len(payment_rows()) == 1
    assert pay(client, 400.0).status_code == 409


def test_a_claim_with_a_decision_cannot_be_failed_back(client):
    client.post(f"/api/claims/{CLAIM}/start")
    decide(client)
    response = client.post(f"/api/claims/{CLAIM}/failure", json={"reason": "late"})
    assert response.status_code == 409
    assert get(client)["status"] == "in_progress"
    assert get(client)["attempts"] == 1


def test_the_agent_hears_of_a_sign_off_once_it_is_saved(
    client, agent_notices, monkeypatch
):
    seen = []

    def agent_reads_the_claim(claim_id):
        with connect() as conn:
            row = conn.execute(
                select(table.c.status, table.c.signed_off_by).where(
                    table.c.claim_id == claim_id
                )
            ).one()
        seen.append((claim_id, row.status, row.signed_off_by))

    monkeypatch.setattr(claims, "notify_signoff", agent_reads_the_claim)
    decide(client, payout=1250.0)
    assert sign_off(client, "HND-99").status_code == 404
    assert seen == []
    assert sign_off(client, "HND-02").status_code == 200
    assert seen == [(CLAIM, "in_progress", "HND-02")]
    assert agent_notices == []


def test_refused_sign_offs_tell_the_agent_nothing(client, agent_notices):
    assert sign_off(client).status_code == 409
    decide(client, payout=1250.0)
    assert sign_off(client, "HND-01", "CLM-0000").status_code == 404
    assert agent_notices == []
    sign_off(client, "HND-02")
    assert agent_notices == [CLAIM]


def test_the_sign_off_stands_when_the_agent_cannot_be_reached(client, monkeypatch):
    def refused(*args, **kwargs):
        raise httpx.ConnectError("refused")

    monkeypatch.setattr(claims, "notify_signoff", agent_client.notify_signoff)
    monkeypatch.setattr(agent_client.httpx, "post", refused)
    decide(client, payout=1250.0)
    assert sign_off(client, "HND-02").status_code == 200
    assert get(client)["sign_off"]["handler_id"] == "HND-02"


def test_the_agent_service_address_comes_from_the_environment(monkeypatch):
    calls = []
    monkeypatch.setattr(agent_client.httpx, "post", lambda url, **kw: calls.append(url))
    monkeypatch.delenv("UNDERCOVER_AGENT", raising=False)
    agent_client.notify_signoff("CLM-1")
    monkeypatch.setenv("UNDERCOVER_AGENT", "http://127.0.0.1:8003")
    agent_client.notify_signoff("CLM-2")
    assert calls == [
        "http://127.0.0.1:8002/claims/CLM-1/resume",
        "http://127.0.0.1:8003/claims/CLM-2/resume",
    ]


def test_only_the_agent_client_makes_requests_from_the_backend():
    for module in Path(claims.__file__).parent.glob("*.py"):
        if module.name != "agent_client.py":
            source = module.read_text(encoding="utf-8")
            for forbidden in ("httpx", "http://"):
                assert forbidden not in source, (module.name, forbidden)
