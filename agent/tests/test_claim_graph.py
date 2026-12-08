import itertools
from pathlib import Path

import pytest
from langchain_core.messages import AIMessage
from langgraph.checkpoint.memory import InMemorySaver

from agent import api, graph, harness, tools, workflows
from agent.tests.stubs import calls, decision, stub


class Stop(BaseException):
    """A stop that is not an error, as Ctrl-C or a killed process is."""


class StopAfterDecision(InMemorySaver):
    """A checkpointer that stops the run once, as the decision is recorded but before
    the graph can save that its tools ran."""

    armed = True

    def put_writes(self, config, writes, task_id, task_path=""):
        results = [
            m for channel, value in writes if channel == "messages" for m in value
        ]
        if self.armed and any(
            getattr(m, "name", "") == "decide_claim" for m in results
        ):
            self.armed = False
            raise Stop
        super().put_writes(config, writes, task_id, task_path)


@pytest.fixture(autouse=True)
def no_retry_delay(monkeypatch):
    monkeypatch.setattr(harness, "RETRY_DELAY", 0)


def broken(times=3):
    return [TimeoutError("provider timed out")] * times


def claim_of(backend, claim_id="CLM-1001"):
    return backend.get(f"/api/claims/{claim_id}").json()


def kinds(backend, claim_id="CLM-1001"):
    return [s["kind"] for s in backend.get(f"/api/claims/{claim_id}/steps").json()]


def sign_off(backend, claim_id="CLM-1002", handler="HND-02"):
    backend.post(f"/api/claims/{claim_id}/sign-off", json={"handler_id": handler})


def test_under_the_limit_the_graph_decides_pays_and_records_steps(backend, graph_for):
    llm = stub(
        calls(("get_claim", {})),
        calls(decision("approve", 420.0)),
        AIMessage(content="Approved for $420.00."),
    )
    line = workflows.work_claim("CLM-1001", graph_for(llm))
    assert line == "CLM-1001: approve, payout $420.00"
    claim = claim_of(backend)
    assert claim["status"] == "decided"
    assert claim["payment"]["amount"] == 420.0
    assert kinds(backend) == [
        *["tool_call", "tool_result"] * 2,
        "message",
        "message",
    ]
    texts = [s["text"] for s in backend.get("/api/claims/CLM-1001/steps").json()]
    assert texts[0] == "get_claim()"
    assert texts[-1] == "Paid $420.00."


def test_the_model_is_given_the_claim_instructions(backend, graph_for):
    llm = stub(AIMessage(content="Nothing to do."))
    workflows.work_claim("CLM-1001", graph_for(llm))
    first = llm.inputs[0][0]
    assert first.type == "system"
    assert first.content == backend.get("/api/instructions/claim").text


def test_over_the_limit_the_graph_waits_at_the_approval(backend, graph_for, saver):
    llm = stub(calls(decision("approve", 1250.0)), AIMessage(content="Approved."))
    line = workflows.work_claim("CLM-1002", graph_for(llm))
    assert line == "CLM-1002: approve, payout $1,250.00, waiting for sign-off"
    claim = claim_of(backend, "CLM-1002")
    assert claim["status"] == "awaiting_signoff"
    assert claim["payment"] is None
    state = graph_for(llm).get_state(workflows.settings(claim))
    assert state.next == ("approval",)
    assert state.interrupts[0].value == {"claim_id": "CLM-1002", "payout": 1250.0}


def test_a_sign_off_resumes_the_same_thread_and_pays_once(backend, graph_for):
    llm = stub(calls(decision("approve", 1250.0)), AIMessage(content="Approved."))
    work = graph_for(llm)
    workflows.work_claim("CLM-1002", work)
    assert workflows.continue_claim("CLM-1002", work).endswith("waiting for sign-off")
    assert claim_of(backend, "CLM-1002")["payment"] is None

    sign_off(backend)
    assert workflows.continue_claim("CLM-1002", work) == (
        "CLM-1002: approve, payout $1,250.00"
    )
    claim = claim_of(backend, "CLM-1002")
    assert claim["status"] == "decided"
    assert claim["payment"]["signed_off_by"] == "HND-02"
    assert claim["payment"]["signed_off_on"] == claim["sign_off"]["signed_off_on"]
    assert next(llm.messages, None) is None
    assert len(llm.inputs) == 2

    workflows.continue_claim("CLM-1002", work)
    assert claim_of(backend, "CLM-1002")["payment"] == claim["payment"]
    assert len(llm.inputs) == 2


def test_a_claim_stopped_partway_carries_on_from_its_last_step(backend, graph_for):
    llm = stub(
        calls(("get_claim", {})),
        Stop(),
        calls(decision("approve", 420.0)),
        AIMessage(content="Approved."),
    )
    with pytest.raises(Stop):
        workflows.work_claim("CLM-1001", graph_for(llm))
    claim = claim_of(backend)
    assert (claim["status"], claim["attempts"], claim["decision"]) == (
        "in_progress",
        1,
        None,
    )

    line = workflows.continue_claim("CLM-1001", graph_for(llm))
    assert line == "CLM-1001: approve, payout $420.00"
    claim = claim_of(backend)
    assert (claim["status"], claim["attempts"]) == ("decided", 1)
    assert next(llm.messages, None) is None
    assert kinds(backend).count("tool_call") == 2


def test_a_stop_before_the_checkpoint_repeats_the_decision_once(backend):
    saver = StopAfterDecision()
    llm = stub(
        calls(decision("approve", 420.0)),
        calls(decision("approve", 420.0)),
        AIMessage(content="Approved."),
    )
    with pytest.raises(Stop):
        workflows.work_claim("CLM-1001", graph.build_graph(llm, saver))
    assert claim_of(backend)["decision"]["payout"] == 420.0

    workflows.continue_claim("CLM-1001", graph.build_graph(llm, saver))
    claim = claim_of(backend)
    assert (claim["status"], claim["attempts"]) == ("decided", 1)
    assert claim["payment"]["amount"] == 420.0
    results = [s for s in backend.get("/api/claims/CLM-1001/steps").json()]
    assert sum(s["text"].startswith("decide_claim(") for s in results) == 2


def test_a_claim_that_fails_goes_back_on_a_new_thread_then_to_a_handler(
    backend, graph_for, saver
):
    first = workflows.work_claim("CLM-1001", graph_for(stub(*broken())))
    assert first == (
        "CLM-1001: failed (TimeoutError: provider timed out), back in the queue"
    )
    claim = claim_of(backend)
    assert (claim["status"], claim["attempts"]) == ("waiting", 1)
    assert saver.get_tuple({"configurable": {"thread_id": "CLM-1001-1"}}) is None
    texts = [s["text"] for s in backend.get("/api/claims/CLM-1001/steps").json()]
    assert "Attempt 1 failed: TimeoutError" in texts[-1]

    llm = stub(*broken())
    second = workflows.work_claim("CLM-1001", graph_for(llm))
    assert second.startswith("CLM-1001: failed twice")
    assert claim_of(backend)["status"] == "needs_handler"
    assert claim_of(backend)["attempts"] == 2


def test_the_second_attempt_runs_on_its_own_thread(backend, graph_for, saver):
    workflows.work_claim("CLM-1001", graph_for(stub(*broken())))
    llm = stub(calls(decision("decline", 0.0)), AIMessage(content="Declined."))
    workflows.work_claim("CLM-1001", graph_for(llm))
    assert saver.get_tuple({"configurable": {"thread_id": "CLM-1001-2"}})
    assert saver.get_tuple({"configurable": {"thread_id": "CLM-1001-1"}}) is None


def test_an_error_after_the_decision_keeps_the_claim_and_its_thread(
    backend, graph_for, saver
):
    llm = stub(calls(decision("approve", 420.0)), *broken())
    line = workflows.work_claim("CLM-1001", graph_for(llm))
    assert line.startswith("CLM-1001: stopped by an error after its decision")
    claim = claim_of(backend)
    assert (claim["status"], claim["attempts"]) == ("in_progress", 1)
    assert claim["decision"]["payout"] == 420.0
    assert saver.get_tuple({"configurable": {"thread_id": "CLM-1001-1"}})

    llm = stub(AIMessage(content="Approved."))
    line = workflows.continue_claim("CLM-1001", graph_for(llm))
    assert line == "CLM-1001: approve, payout $420.00"
    claim = claim_of(backend)
    assert (claim["status"], claim["payment"]["amount"]) == ("decided", 420.0)


def test_a_transient_model_error_is_retried(backend, graph_for):
    llm = stub(
        TimeoutError("slow"),
        calls(decision("decline", 0.0)),
        AIMessage(content="Declined."),
    )
    assert workflows.work_claim("CLM-1001", graph_for(llm)) == "CLM-1001: decline"
    assert claim_of(backend)["status"] == "decided"


def test_the_thirty_first_model_call_fails_the_claim(backend, graph_for):
    calls_made = []

    def forever():
        for number in itertools.count():
            calls_made.append(number)
            yield calls(("get_plan", {"plan": "premium"}))

    llm = stub()
    llm.messages = forever()
    line = workflows.work_claim("CLM-1001", graph_for(llm))
    assert "ModelCallLimitExceededError" in line
    assert len(calls_made) == harness.CALL_LIMIT == 30
    assert claim_of(backend)["status"] == "waiting"


def test_a_model_that_ends_without_a_decision_fails_the_claim(backend, graph_for):
    line = workflows.work_claim(
        "CLM-1001", graph_for(stub(AIMessage(content="I am done.")))
    )
    assert "the agent finished without a decision" in line
    assert claim_of(backend)["status"] == "waiting"


@pytest.mark.parametrize("kind", ["decline", "refer"])
def test_a_decline_and_a_refer_end_at_the_check_with_no_payment(
    backend, graph_for, kind
):
    llm = stub(calls(decision(kind, 0.0)), AIMessage(content="Done."))
    assert workflows.work_claim("CLM-1003", graph_for(llm)) == f"CLM-1003: {kind}"
    claim = claim_of(backend, "CLM-1003")
    assert (claim["status"], claim["payment"]) == ("decided", None)


def test_an_unknown_claim_is_an_error_not_a_failure(backend, graph_for):
    with pytest.raises(api.ApiError, match="CLM-0000 not found"):
        workflows.work_claim("CLM-0000", graph_for(stub()))


def test_the_claim_agent_has_no_pay_tool_and_takes_no_claim_id():
    names = {tool.name for tool in tools.CLAIM_TOOLS}
    assert "pay_claim" not in names
    assert all("claim_id" not in tool.args for tool in tools.CLAIM_TOOLS)


def test_the_graph_knows_no_limit():
    source = Path(graph.__file__).read_text(encoding="utf-8")
    for forbidden in ("1000", "limit", "payout >"):
        assert forbidden not in source


def imports_of(module) -> set[str]:
    lines = Path(str(module.__file__)).read_text(encoding="utf-8").splitlines()
    return {line for line in lines if line.startswith(("import ", "from "))}


def test_the_modules_depend_on_each_other_in_one_direction():
    assert not [i for i in imports_of(graph) if "workflows" in i]
    assert not [i for i in imports_of(harness) if i.split()[1].split(".")[0] == "agent"]
    assert "from agent import api, harness, steps" in imports_of(workflows)
    assert any(i.startswith("from agent.graph import") for i in imports_of(workflows))


def test_one_function_names_a_thread():
    sources = [
        m.read_text(encoding="utf-8") for m in Path(api.__file__).parent.glob("*.py")
    ]
    assert sum(source.count("['attempts']") for source in sources) == 1
