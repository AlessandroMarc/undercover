import pytest
from fastapi.testclient import TestClient
from langgraph.checkpoint.memory import InMemorySaver

from agent import api
from agent.graph import build_graph
from backend.main import app


@pytest.fixture(autouse=True)
def backend_in_process(tmp_path, monkeypatch):
    """Point the agent at the backend app, on a database of its own."""
    monkeypatch.setenv("UNDERCOVER_DB", str(tmp_path / "test.db"))
    monkeypatch.setattr(api, "client", lambda: TestClient(app))


@pytest.fixture
def backend():
    with TestClient(app) as client:
        yield client


@pytest.fixture
def saver():
    """The graph's checkpointer, in memory so the tests need no database."""
    return InMemorySaver()


@pytest.fixture
def graph_for(saver):
    """Build a claim graph on a stub model, sharing the test's checkpointer."""
    return lambda llm: build_graph(llm, saver)
