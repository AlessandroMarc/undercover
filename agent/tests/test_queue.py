import pytest
from langchain_core.messages import AIMessage

from agent import harness, tools, work, workflows
from agent.tests.stubs import call_tool, calls, decision, stub
from agent.tools import RunContext
from agent.workflows import RunFailed, run_queue


@pytest.fixture(autouse=True)
def no_retry_delay(monkeypatch):
    monkeypatch.setattr(harness, "RETRY_DELAY", 0)


def todos(*items):
    return ("write_todos", {"todos": [{"content": c, "status": s} for c, s in items]})


def take(claim_id):
    return calls(("work_claim", {"claim_id": claim_id}))


def declined(claim_id):
    """The scripted replies of a claim agent that declines the claim."""
    return [calls(decision("decline", 0.0)), AIMessage(content="Declined.")]


def finish(summary="All done."):
    return calls(("finish_run", {"summary": summary}))


def status(backend, claim_id):
    return backend.get(f"/api/claims/{claim_id}").json()["status"]


def statuses(backend):
    return [claim["status"] for claim in backend.get("/api/claims").json()]


def test_the_run_keeps_a_todo_list_and_a_summary(backend, saver):
    llm = stub(
        calls(("list_waiting_claims", {})),
        calls(todos(("CLM-1001 trip delay", "todo"))),
        calls(todos(("CLM-1001 trip delay", "in_progress"))),
        take("CLM-1001"),
        *declined("CLM-1001"),
        calls(todos(("CLM-1001 trip delay", "done"))),
        finish("One claim declined."),
        AIMessage(content="Finished."),
    )
    assert run_queue(1, "thread", llm, saver) == "One claim declined."
    run = backend.get("/api/runs/latest").json()
    assert run["status"] == "finished"
    assert run["cap"] == 1
    assert run["todos"] == [{"content": "CLM-1001 trip delay", "status": "done"}]
    assert status(backend, "CLM-1001") == "decided"
    assert statuses(backend).count("waiting") == 24


def test_the_cap_stops_a_third_claim(backend, capsys, saver):
    llm = stub(
        take("CLM-1001"),
        *declined("CLM-1001"),
        take("CLM-1002"),
        *declined("CLM-1002"),
        take("CLM-1003"),
        finish(),
        AIMessage(content="Finished."),
    )
    run_queue(2, "thread", llm, saver)
    assert "Error: your cap of 2 claims is used up" in capsys.readouterr().out
    assert status(backend, "CLM-1003") == "waiting"
    assert statuses(backend).count("waiting") == 23


def test_a_failed_claim_goes_back_and_is_tried_again(backend, capsys, saver):
    llm = stub(
        take("CLM-1001"),
        *[TimeoutError("slow")] * 3,
        finish(),
        take("CLM-1001"),
        *declined("CLM-1001"),
        take("CLM-1002"),
        *declined("CLM-1002"),
        finish(),
        AIMessage(content="Finished."),
    )
    run_queue(2, "thread", llm, saver)
    out = capsys.readouterr().out
    assert "back in the queue" in out
    assert "Not finished. CLM-1001 still waiting" in out
    assert status(backend, "CLM-1001") == "decided"
    assert status(backend, "CLM-1002") == "decided"
    assert backend.get("/api/runs/latest").json()["status"] == "finished"


def test_a_claim_that_fails_twice_is_left_for_a_handler_and_the_run_goes_on(
    backend, saver
):
    llm = stub(
        take("CLM-1001"),
        *[TimeoutError("slow")] * 3,
        take("CLM-1001"),
        *[TimeoutError("slow")] * 3,
        take("CLM-1002"),
        *declined("CLM-1002"),
        calls(todos(("CLM-1001", "left_for_handler"), ("CLM-1002", "done"))),
        finish(),
        AIMessage(content="Finished."),
    )
    run_queue(2, "thread", llm, saver)
    assert status(backend, "CLM-1001") == "needs_handler"
    assert status(backend, "CLM-1002") == "decided"
    run = backend.get("/api/runs/latest").json()
    assert run["status"] == "finished"
    assert run["todos"][0]["status"] == "left_for_handler"


def test_finishing_is_refused_while_the_cap_is_unused(backend, capsys, saver):
    llm = stub(
        take("CLM-1001"),
        *declined("CLM-1001"),
        finish(),
        take("CLM-1002"),
        *declined("CLM-1002"),
        finish(),
        AIMessage(content="Finished."),
    )
    run_queue(2, "thread", llm, saver)
    assert "You have taken 1 of your 2 claims" in capsys.readouterr().out
    assert status(backend, "CLM-1002") == "decided"


def test_a_run_judges_its_own_outcome_when_another_run_starts(backend, saver):
    def another_run_fails(claim_id, llm):
        backend.post(f"/api/claims/{claim_id}/start")
        backend.post(
            f"/api/claims/{claim_id}/decision",
            json={
                "decision": "decline",
                "payout": 0,
                "explanation": "x",
                "policy_section": "y",
            },
        )
        other = backend.post("/api/runs", json={"cap": 1}).json()["run_id"]
        backend.post(
            f"/api/runs/{other}/finish", json={"status": "failed", "summary": "x"}
        )
        return "CLM-1001: decline"

    llm = stub(take("CLM-1001"), finish("Done."), AIMessage(content="."))
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(workflows, "work_claim", another_run_fails)
        assert run_queue(1, "thread", llm, saver) == "Done."


def test_with_no_limit_the_cap_is_every_waiting_claim(backend, saver):
    with pytest.raises(RunFailed, match="before it finished"):
        run_queue(None, "thread", stub(AIMessage(content="Nothing to do.")), saver)
    run = backend.get("/api/runs/latest").json()
    assert run["cap"] == 25
    assert run["status"] == "failed"
    assert "before it finished" in run["summary"]


def test_a_run_that_breaks_leaves_its_claim_to_be_carried_on(
    backend, monkeypatch, saver
):
    def break_after_starting(claim_id, llm):
        backend.post(f"/api/claims/{claim_id}/start")
        raise RuntimeError("boom")

    monkeypatch.setattr(workflows, "work_claim", break_after_starting)
    with pytest.raises(RunFailed, match="RuntimeError: boom"):
        run_queue(1, "thread", stub(take("CLM-1001")), saver)
    assert status(backend, "CLM-1001") == "in_progress"
    assert backend.get("/api/claims/CLM-1001").json()["attempts"] == 1
    assert backend.get("/api/runs/latest").json()["status"] == "failed"


def test_the_queue_tools_check_what_they_are_given(backend):
    run = RunContext(
        backend.post("/api/runs", json={"cap": 1}).json()["run_id"], 1, lambda _: ""
    )
    listing = tools.list_waiting_claims.invoke({})
    assert listing.startswith("CLM-1001 | trip_delay | $420.00 | ")
    assert len(listing.splitlines()) == 25
    assert "not waiting" in call_tool(tools.work_claim, run, claim_id="CLM-0000")
    backend.post("/api/claims/CLM-1001/start")
    assert "not waiting" in call_tool(tools.work_claim, run, claim_id="CLM-1001")


def test_the_queue_agent_cannot_decide_or_pay():
    names = {tool.name for tool in tools.QUEUE_TOOLS}
    assert names == {"list_waiting_claims", "work_claim", "write_todos", "finish_run"}


def test_work_runs_the_given_claims(backend, capsys, saver):
    llm = stub(*declined("CLM-1001"), *declined("CLM-1002"))
    work.main(["CLM-1001", "CLM-1002"], llm, saver)
    assert "CLM-1002: decline" in capsys.readouterr().out
    assert status(backend, "CLM-1001") == "decided"
    assert backend.get("/api/runs/latest").json() is None


def test_work_runs_the_queue_with_a_limit(backend, capsys, saver):
    llm = stub(
        take("CLM-1001"), *declined("CLM-1001"), finish("Done."), AIMessage(content=".")
    )
    work.main(["--limit", "1"], llm, saver)
    assert capsys.readouterr().out.strip().endswith("Done.")


def test_work_stops_on_an_unknown_claim(saver):
    with pytest.raises(SystemExit, match="CLM-0000: CLM-0000 not found"):
        work.main(["CLM-0000"], stub(), saver)


def test_work_stops_when_the_run_fails(backend, saver):
    with pytest.raises(SystemExit, match="before it finished"):
        work.main([], stub(AIMessage(content="Nothing.")), saver)


@pytest.mark.parametrize(
    "argv", [["--limit", "0"], ["--limit", "-2"], ["CLM-1001", "--limit", "2"]]
)
def test_work_refuses_a_bad_limit(argv, saver):
    with pytest.raises(SystemExit) as stop:
        work.main(argv, stub(), saver)
    assert stop.value.code == 2
