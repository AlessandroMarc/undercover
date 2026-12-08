from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

from langchain_core.messages import AIMessage

from agent import api, harness, tools, workflows
from agent.tests.stubs import call_tool, calls, decision, stub
from agent.tools import ClaimContext


def run(claim_id, thread_id, llm):
    api.start_claim(claim_id)
    return workflows.run_claim(claim_id, thread_id, llm)


def test_approve_under_the_limit_and_pay(backend):
    llm = stub(
        calls(("get_claim", {})),
        calls(decision("approve", 420.0)),
        calls(("pay_claim", {"amount": 420.0})),
        AIMessage(content="Approved for $420.00."),
    )
    assert run("CLM-1001", "thread-1", llm) == "Approved for $420.00."
    claim = backend.get("/api/claims/CLM-1001").json()
    assert claim["status"] == "decided"
    assert claim["decision"]["decision"] == "approve"
    assert claim["payment"]["amount"] == 420.0
    steps = backend.get("/api/claims/CLM-1001/steps").json()
    kinds = [step["kind"] for step in steps]
    assert kinds == ["tool_call", "tool_result"] * 3 + ["message"]
    assert steps[0]["text"] == "get_claim()"
    assert steps[1]["text"].startswith("get_claim: ")


def test_a_payout_over_the_limit_is_blocked(backend):
    llm = stub(
        calls(decision("approve", 1250.0)),
        calls(("pay_claim", {"amount": 1250.0})),
        AIMessage(content="Approved, waiting for sign-off."),
    )
    run("CLM-1002", "thread-2", llm)
    claim = backend.get("/api/claims/CLM-1002").json()
    assert claim["status"] == "awaiting_signoff"
    assert claim["payment"] is None
    steps = backend.get("/api/claims/CLM-1002/steps").json()
    refusal = [s for s in steps if s["text"].startswith("pay_claim: Error 409")]
    assert len(refusal) == 1
    assert "sign-off" in refusal[0]["text"]


def test_decline_leaves_no_payment(backend):
    llm = stub(calls(decision("decline", 0.0)), AIMessage(content="Declined."))
    run("CLM-1003", "thread-3", llm)
    claim = backend.get("/api/claims/CLM-1003").json()
    assert claim["status"] == "decided"
    assert claim["decision"]["decision"] == "decline"
    assert claim["payment"] is None


def test_reading_a_section_is_recorded_as_a_read_step(backend):
    llm = stub(
        calls(("search_sections", {"query": "meals"})),
        calls(("read_section", {"document": "claims-manual", "number": 10})),
        calls(("read_section", {"document": "claims-manual", "number": 99})),
        AIMessage(content="Looked it up."),
    )
    run("CLM-1001", "thread-read", llm)
    steps = backend.get("/api/claims/CLM-1001/steps").json()
    reads = [step["text"] for step in steps if step["kind"] == "read"]
    assert reads == ["Claims manual, 10. Meals without receipts"]
    assert any(
        s["kind"] == "tool_result" and s["text"].startswith("read_section: Error")
        for s in steps
    )


def test_the_instructions_come_from_the_api(backend, monkeypatch):
    seen = {}
    real = harness.create_agent

    def spy(*args, **kwargs):
        seen.update(kwargs)
        return real(*args, **kwargs)

    monkeypatch.setattr(harness, "create_agent", spy)
    run("CLM-1001", "thread-4", stub(AIMessage(content="Nothing to do.")))
    assert seen["system_prompt"] == backend.get("/api/instructions/claim").text


def test_the_claim_tools_return_data_and_refusals_as_text(backend):
    assert "Maya Patel" in tools.get_customer.invoke({"customer_id": "CUS-3001"})
    assert '"plan":"premium"' in tools.get_policy.invoke({"policy_id": "POL-2001"})
    assert tools.get_plan.invoke({"plan": "premium"}).startswith('{"plan":"premium"')
    sections = tools.list_sections.invoke({"document": "policy-wording"})
    assert "Your plan" in sections
    meals = tools.read_section.invoke({"document": "claims-manual", "number": 10})
    assert "Meals without receipts" in meals
    assert "Repeat claims" in tools.search_sections.invoke({"query": "third claim"})
    assert tools.get_policy.invoke({"policy_id": "POL-0000"}).startswith("Error 404")
    assert call_tool(tools.get_claim, ClaimContext("CLM-0000")).startswith("Error 404")


def test_a_claim_agent_can_only_touch_its_own_claim():
    for tool in (tools.get_claim, tools.decide_claim, tools.pay_claim):
        assert "claim_id" not in tool.args


def test_only_the_api_module_knows_the_backend():
    for module in Path(api.__file__).parent.glob("*.py"):
        if module.name != "api.py":
            source = module.read_text(encoding="utf-8")
            for forbidden in ('"/api', "httpx", "localhost"):
                assert forbidden not in source, (module.name, forbidden)


def test_the_agent_reads_no_files():
    for module in (api, tools, harness, workflows):
        source = Path(str(module.__file__)).read_text(encoding="utf-8")
        for forbidden in ("data/", "read_text", "open(", "evals"):
            assert forbidden not in source, (module.__name__, forbidden)


def test_model_name(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")
    monkeypatch.delenv("MODEL_NAME", raising=False)
    assert harness.model().model_name == "deepseek/deepseek-v4.1-flash"
    monkeypatch.setenv("MODEL_NAME", "openrouter/free")
    assert harness.model().model_name == "openrouter/free"


def test_the_payout_tool_works_on_its_own_claim_only(backend):
    assert "claim_id" not in tools.calculate_payout.args
    line = {"description": "Hotel", "amount": 500.0, "kind": "hotel", "nights": 2}
    answer = call_tool(
        tools.calculate_payout,
        ClaimContext("CLM-1001"),
        benefit="trip_delay",
        lines=[tools.PayoutLine(**line)],
        paid_by_others=0.0,
    )
    assert '"payout":500.0' in answer
    refused = call_tool(
        tools.calculate_payout,
        ClaimContext("CLM-0000"),
        benefit="trip_delay",
        lines=[],
        paid_by_others=0.0,
    )
    assert refused.startswith("Error 404")


def test_traces_go_to_one_langfuse_session_for_each_thread(monkeypatch):
    with harness.traced("CLM-1001-1", claim_id="CLM-1001") as config:
        assert config == {}
    seen = []

    @contextmanager
    def propagate(**attributes):
        seen.append(attributes)
        yield

    monkeypatch.setenv("LANGFUSE_PUBLIC_KEY", "pk-test")
    monkeypatch.setattr(harness, "CallbackHandler", lambda: "handler")
    monkeypatch.setattr(harness, "propagate_attributes", propagate)
    with harness.traced("CLM-1001-1", claim_id="CLM-1001") as config:
        assert config == {"callbacks": ["handler"]}
        assert seen == [
            {"session_id": "CLM-1001-1", "metadata": {"claim_id": "CLM-1001"}}
        ]


def test_flushing_asks_langfuse_to_send_what_is_waiting(monkeypatch):
    flushed = []
    monkeypatch.setenv("LANGFUSE_PUBLIC_KEY", "pk-test")
    client = SimpleNamespace(flush=lambda: flushed.append(1))
    monkeypatch.setattr(harness, "get_client", lambda: client)
    harness.flush_traces()
    assert flushed == [1]


def test_a_traced_run_passes_the_config_to_the_agent(backend, monkeypatch):
    seen = {}
    real = harness.stream

    @contextmanager
    def traced(session_id, **metadata):
        seen["session"] = session_id
        yield {"tags": ["traced"]}

    def spy(agent, task, context, thread_id, trace=None):
        seen["trace"] = trace
        return real(agent, task, context, thread_id)

    monkeypatch.setattr(workflows.harness, "traced", traced)
    monkeypatch.setattr(workflows.harness, "stream", spy)
    run("CLM-1001", "CLM-1001-1", stub(AIMessage(content="Nothing to do.")))
    assert seen == {"session": "CLM-1001-1", "trace": {"tags": ["traced"]}}


def test_only_the_harness_knows_langfuse():
    for module in Path(api.__file__).parent.glob("*.py"):
        if module.name != "harness.py":
            assert "langfuse" not in module.read_text(encoding="utf-8").lower()
