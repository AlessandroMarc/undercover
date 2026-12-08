import json
from contextlib import contextmanager
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage

from agent import harness, service, tools, work, workflows
from agent.tests.stubs import call_tool, calls, decision, stub
from agent.tests.test_claim_graph import Stop, claim_of, sign_off
from agent.tests.test_queue import declined, finish, take, todos


@pytest.fixture(autouse=True)
def no_retry_delay(monkeypatch):
    monkeypatch.setattr(harness, "RETRY_DELAY", 0)


def held(graph_for, claim_id="CLM-1002"):
    """Work a claim over the limit until it waits for a sign-off."""
    llm = stub(calls(decision("approve", 1250.0)), AIMessage(content="Approved."))
    workflows.work_claim(claim_id, graph_for(llm))
    return llm


def service_on(graph):
    @contextmanager
    def open_graph():
        yield graph

    return TestClient(service.make_app(open_graph))


def test_a_sign_off_posted_to_the_service_pays_the_claim_once(backend, graph_for):
    llm = held(graph_for)
    with service_on(graph_for(llm)) as agent:
        sign_off(backend)
        assert agent.post("/claims/CLM-1002/resume").status_code == 202
        claim = claim_of(backend, "CLM-1002")
        assert claim["status"] == "decided"
        assert claim["payment"]["signed_off_by"] == "HND-02"
        assert agent.post("/claims/CLM-1002/resume").status_code == 409
        assert claim_of(backend, "CLM-1002")["payment"] == claim["payment"]


def test_the_service_refuses_a_claim_that_is_not_signed_off_and_in_progress(
    backend, graph_for
):
    llm = held(graph_for)
    with service_on(graph_for(llm)) as agent:
        assert agent.post("/claims/CLM-1002/resume").status_code == 409
        assert agent.post("/claims/CLM-1001/resume").status_code == 409
        assert agent.post("/claims/CLM-0000/resume").status_code == 404
        claim = claim_of(backend, "CLM-1002")
        assert (claim["status"], claim["payment"]) == ("awaiting_signoff", None)


def test_the_service_says_plainly_when_there_is_no_database(backend, capsys):
    @contextmanager
    def no_database():
        raise harness.MissingDatabaseError("Put DATABASE_URL in .env.")
        yield

    with TestClient(service.make_app(no_database)) as agent:
        answer = agent.post("/claims/CLM-1002/resume")
    assert answer.status_code == 503
    assert "DATABASE_URL" in answer.json()["detail"]
    assert "DATABASE_URL" in capsys.readouterr().out


def test_a_claim_signed_off_while_the_agent_was_away_is_paid_first(
    backend, graph_for, saver, capsys
):
    held(graph_for)
    sign_off(backend)
    llm = stub(
        take("CLM-1001"), *declined("CLM-1001"), finish("Done."), AIMessage(content=".")
    )
    assert workflows.run_queue(1, "queue", llm, saver) == "Done."
    out = capsys.readouterr().out
    assert out.index("CLM-1002: approve, payout $1,250.00") < out.index("tool_call")
    claim = claim_of(backend, "CLM-1002")
    assert (claim["status"], claim["payment"]["amount"]) == ("decided", 1250.0)


def test_a_claim_stopped_partway_is_finished_without_a_new_attempt(
    backend, graph_for, saver
):
    llm = stub(calls(("get_claim", {})), Stop())
    with pytest.raises(Stop):
        workflows.work_claim("CLM-1001", graph_for(llm))
    llm = stub(
        calls(decision("approve", 420.0)),
        AIMessage(content="Approved."),
        take("CLM-1002"),
        *declined("CLM-1002"),
        finish("Done."),
        AIMessage(content="."),
    )
    workflows.run_queue(1, "queue", llm, saver)
    claim = claim_of(backend)
    assert (claim["status"], claim["attempts"]) == ("decided", 1)
    assert claim["payment"]["amount"] == 420.0


def test_a_stopped_queue_run_is_continued_as_the_same_run(backend, saver):
    first = stub(
        calls(todos(("CLM-1001 trip delay", "in_progress"))),
        take("CLM-1001"),
        calls(("get_claim", {})),
        Stop(),
    )
    with pytest.raises(Stop):
        workflows.run_queue(3, "queue-1", first, saver)
    run = backend.get("/api/runs/latest").json()
    assert (run["status"], run["claims"], run["cap"]) == ("running", ["CLM-1001"], 3)

    second = stub(
        calls(decision("approve", 420.0)),
        AIMessage(content="Approved."),
        take("CLM-1002"),
        *declined("CLM-1002"),
        take("CLM-1003"),
        *declined("CLM-1003"),
        finish("Three done."),
        AIMessage(content="."),
    )
    assert workflows.run_queue(None, "queue-2", second, saver) == "Three done."
    assert "you have 2 left" in str(second.inputs)
    assert "CLM-1001 trip delay: in_progress" in str(second.inputs)
    latest = backend.get("/api/runs/latest").json()
    assert (latest["run_id"], latest["status"]) == (run["run_id"], "finished")
    assert latest["claims"] == ["CLM-1001", "CLM-1002", "CLM-1003"]
    first_claim = claim_of(backend)
    assert (first_claim["status"], first_claim["attempts"]) == ("decided", 1)
    assert first_claim["payment"]["amount"] == 420.0
    assert claim_of(backend, "CLM-1002")["payment"] is None


def test_ctrl_c_leaves_a_claim_in_progress_and_not_failed(backend, saver):
    with pytest.raises(KeyboardInterrupt):
        work.main(["CLM-1001"], stub(KeyboardInterrupt()), saver)
    claim = claim_of(backend)
    assert (claim["status"], claim["attempts"]) == ("in_progress", 1)


def test_the_command_line_resumes_a_claim_in_progress(
    backend, graph_for, saver, capsys
):
    llm = held(graph_for)
    sign_off(backend)
    work.main(["CLM-1002"], llm, saver)
    assert "CLM-1002: approve, payout $1,250.00" in capsys.readouterr().out
    assert claim_of(backend, "CLM-1002")["status"] == "decided"


def test_the_queue_agent_records_each_claim_it_takes(backend):
    run = tools.RunContext(
        backend.post("/api/runs", json={"cap": 1}).json()["run_id"], 1, lambda _: ""
    )
    call_tool(tools.work_claim, run, claim_id="CLM-1001")
    assert backend.get("/api/runs/latest").json()["claims"] == ["CLM-1001"]


ROOT = Path(__file__).parents[2]


def test_every_script_dev_starts_runs_on_windows():
    scripts = json.loads((ROOT / "package.json").read_text())["scripts"]
    started = [name for name in scripts if name.startswith("dev:")]
    assert {"dev:backend", "dev:agent", "dev:dashboard"} <= set(started)
    for name in started:
        command = scripts[name]
        assert command.split()[0] in {"node", "uv", "vite"}, name
        assert "&&" not in command, name
        assert "$" not in command, name
        assert not any("=" in word for word in command.split()[:3]), name


def test_the_backend_and_the_agent_do_not_import_each_other():
    for folder, other in (("backend", "agent"), ("agent", "backend")):
        for module in (ROOT / folder).glob("*.py"):
            for line in module.read_text(encoding="utf-8").splitlines():
                assert not line.startswith((f"import {other}", f"from {other}")), (
                    module.name,
                    line,
                )


def test_one_function_resumes_a_claim():
    for module in (service, work):
        source = Path(str(module.__file__)).read_text(encoding="utf-8")
        assert "Command(" not in source
        assert "get_state" not in source
