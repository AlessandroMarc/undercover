"""The UnderCover backend."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from backend import claims, documents, payouts, reference, runs
from backend.db import get_engine
from backend.seed import seed


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    engine = get_engine()
    seed(engine)
    yield
    engine.dispose()


app = FastAPI(title="UnderCover", lifespan=lifespan)

for module in (claims, documents, payouts, reference, runs):
    app.include_router(module.router)


@app.get("/api/health", operation_id="health")
def health() -> dict[str, str]:
    """Check that the backend is running."""
    return {"status": "ok"}
