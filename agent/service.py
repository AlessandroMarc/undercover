"""The agent's service: a sign-off arrives here and the agent picks the claim up."""

from collections.abc import Callable
from contextlib import AbstractContextManager, asynccontextmanager

from fastapi import BackgroundTasks, FastAPI, HTTPException, Request

from agent import api, harness, workflows
from agent.graph import ClaimGraph

OpenGraph = Callable[[], AbstractContextManager[ClaimGraph]]


def resume(claim_id: str, graph: ClaimGraph) -> None:
    """Carry on with a claim, then send its traces."""
    try:
        workflows.continue_claim(claim_id, graph)
    finally:
        harness.flush_traces()


def make_app(open_graph: OpenGraph) -> FastAPI:
    """Build the service. The graph is opened at startup and closed at shutdown."""

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        app.state.graph = None
        app.state.problem = ""
        try:
            with open_graph() as graph:
                app.state.graph = graph
                yield
        except harness.MissingDatabaseError as error:
            print(f"The agent's service cannot resume claims. {error}")
            app.state.problem = str(error)
            yield

    app = FastAPI(title="UnderCover agent", lifespan=lifespan)

    @app.post("/claims/{claim_id}/resume", status_code=202)
    def resume_claim(
        claim_id: str, tasks: BackgroundTasks, request: Request
    ) -> dict[str, str]:
        """Pick a claim back up after a sign-off, and answer before it is paid."""
        graph = request.app.state.graph
        if graph is None:
            raise HTTPException(503, request.app.state.problem)
        try:
            claim = api.get_claim(claim_id)
        except api.ApiError as error:
            raise HTTPException(error.status, error.detail) from error
        if claim["status"] != api.IN_PROGRESS or claim["sign_off"] is None:
            raise HTTPException(409, f"{claim_id} is not signed off and in progress")
        tasks.add_task(resume, claim_id, graph)
        return {"claim_id": claim_id}

    return app


app = make_app(workflows.open_graph)
