import itertools

import pytest
from langchain_core.messages import AIMessage

from agent import api, harness, workflows
from agent.tests.stubs import StubModel, calls, decision, stub


@pytest.fixture(autouse=True)
def no_retry_delay(monkeypatch):
    monkeypatch.setattr(harness, "RETRY_DELAY", 0)


def broken(times=3):
    return [TimeoutError("provider timed out")] * times


def test_a_transient_error_is_retried(backend):
    llm = stub(
        TimeoutError("slow"),
        calls(decision("decline", 0.0)),
        AIMessage(content="Declined."),
    )
    assert workflows.work_claim("CLM-1001", llm) == "CLM-1001: decline"
    assert backend.get("/api/claims/CLM-1001").json()["status"] == "decided"


def test_a_claim_that_keeps_failing_goes_back_then_to_a_handler(backend):
    first = workflows.work_claim("CLM-1001", stub(*broken()))
    assert first == (
        "CLM-1001: failed (TimeoutError: provider timed out), back in the queue"
    )
    claim = backend.get("/api/claims/CLM-1001").json()
    assert claim["status"] == "waiting"
    steps = backend.get("/api/claims/CLM-1001/steps").json()
    assert "Attempt 1 failed: TimeoutError" in steps[-1]["text"]

    second = workflows.work_claim("CLM-1001", stub(*broken()))
    assert second.startswith("CLM-1001: failed twice")
    assert backend.get("/api/claims/CLM-1001").json()["status"] == "needs_handler"


def test_a_claim_with_no_decision_fails(backend):
    line = workflows.work_claim("CLM-1001", stub(AIMessage(content="I am done.")))
    assert "the agent finished without a decision" in line
    assert backend.get("/api/claims/CLM-1001").json()["status"] == "waiting"


def test_an_agent_that_loops_hits_the_call_limit(backend, monkeypatch):
    monkeypatch.setattr(harness, "CALL_LIMIT", 3)
    forever = StubModel(
        messages=itertools.repeat(calls(("get_plan", {"plan": "premium"})))
    )
    line = workflows.work_claim("CLM-1001", forever)
    assert "ModelCallLimitExceededError" in line
    assert backend.get("/api/claims/CLM-1001").json()["status"] == "waiting"


def test_a_claim_decided_before_the_failure_is_paid_once_and_not_run_again(backend):
    llm = stub(calls(decision("approve", 420.0)), *broken())
    assert workflows.work_claim("CLM-1001", llm) == "CLM-1001: approve, payout $420.00"
    claim = backend.get("/api/claims/CLM-1001").json()
    assert claim["status"] == "decided"
    assert claim["payment"]["amount"] == 420.0
    with pytest.raises(api.ApiError, match="already decided"):
        workflows.work_claim("CLM-1001", stub())
    assert backend.get("/api/claims/CLM-1001").json()["payment"]["amount"] == 420.0


def test_a_payout_over_the_limit_is_left_for_sign_off(backend):
    llm = stub(calls(decision("approve", 1250.0)), *broken())
    line = workflows.work_claim("CLM-1002", llm)
    assert line == "CLM-1002: approve, payout $1,250.00, waiting for sign-off"
    claim = backend.get("/api/claims/CLM-1002").json()
    assert claim["status"] == "awaiting_signoff"
    assert claim["payment"] is None


def test_an_unknown_claim_is_an_error_not_a_failure(backend):
    with pytest.raises(api.ApiError, match="CLM-0000 not found"):
        workflows.work_claim("CLM-0000", stub())
