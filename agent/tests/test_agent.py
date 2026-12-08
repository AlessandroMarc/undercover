from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

from langchain_core.messages import AIMessage

from agent import api, graph, harness, steps, tools, workflows
from agent.tests.stubs import call_tool, stub
from agent.tools import ClaimContext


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
    for tool in (tools.get_claim, tools.decide_claim):
        assert "claim_id" not in tool.args


def test_only_the_api_module_knows_the_backend():
    for module in Path(api.__file__).parent.glob("*.py"):
        if module.name != "api.py":
            source = module.read_text(encoding="utf-8")
            for forbidden in ('"/api', "httpx", "localhost"):
                assert forbidden not in source, (module.name, forbidden)


def test_the_agent_reads_no_files():
    for module in (api, tools, harness, workflows, graph, steps):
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


def test_a_traced_run_passes_the_config_to_the_graph(backend, graph_for, monkeypatch):
    seen = {}

    @contextmanager
    def traced(session_id, **metadata):
        seen["session"] = session_id
        yield {"tags": ["traced"]}

    monkeypatch.setattr(workflows.harness, "traced", traced)
    claim = api.start_claim("CLM-1001")
    work = graph_for(stub(AIMessage(content="Nothing to do.")))
    work.invoke = lambda *args, **kwargs: seen.update(kwargs["config"])  # type: ignore
    workflows.run_graph(claim, work, workflows.first_task("CLM-1001"))
    assert seen["session"] == "CLM-1001-1"
    assert seen["tags"] == ["traced"]
    assert seen["configurable"] == {"thread_id": "CLM-1001-1"}


def test_only_the_harness_knows_langfuse():
    for module in Path(api.__file__).parent.glob("*.py"):
        if module.name != "harness.py":
            assert "langfuse" not in module.read_text(encoding="utf-8").lower()
