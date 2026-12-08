"""Runs of the queue agent, with their to-do lists."""

import json

from fastapi import APIRouter, HTTPException
from sqlalchemy import Connection, RowMapping, insert, select, update
from sqlalchemy.exc import IntegrityError

from backend.common import Db, claim_row, now
from backend.db import run_claims, runs
from backend.models import NewRun, NewTodos, Run, RunEnd, TakenClaim

router = APIRouter()

RUNNING = "running"


def run_row(db: Connection, run_id: int, *, running: bool) -> RowMapping:
    row = db.execute(select(runs).where(runs.c.id == run_id)).mappings().first()
    if row is None:
        raise HTTPException(404, f"Run {run_id} not found")
    if running and row["status"] != RUNNING:
        raise HTTPException(409, f"Run {run_id} is over")
    return row


def build_run(db: Connection, row: RowMapping) -> Run:
    taken = db.execute(
        select(run_claims.c.claim_id)
        .where(run_claims.c.run_id == row["id"])
        .order_by(run_claims.c.id)
    ).scalars()
    return Run(
        run_id=row["id"],
        cap=row["cap"],
        status=row["status"],
        summary=row["summary"],
        started_at=row["started_at"],
        finished_at=row["finished_at"],
        todos=json.loads(row["todos"]),
        claims=list(taken),
    )


def change_run(db: Connection, run_id: int, **values) -> Run:
    db.execute(update(runs).where(runs.c.id == run_id).values(**values))
    db.commit()
    return build_run(db, run_row(db, run_id, running=False))


@router.post("/api/runs", operation_id="start_run")
def start_run(run: NewRun, db: Db) -> Run:
    """Start a run of the agent over the queue, working at most the cap in claims."""
    run_id = db.execute(
        insert(runs)
        .values(cap=run.cap, status=RUNNING, started_at=now())
        .returning(runs.c.id)
    ).scalar_one()
    db.commit()
    return build_run(db, run_row(db, run_id, running=False))


@router.get("/api/runs/latest", operation_id="get_latest_run")
def get_latest_run(db: Db) -> Run | None:
    """Get the newest run with its to-do list, or nothing if there has been none."""
    row = (
        db.execute(select(runs).order_by(runs.c.id.desc()).limit(1)).mappings().first()
    )
    return build_run(db, row) if row else None


@router.get("/api/runs/{run_id}", operation_id="get_run")
def get_run(run_id: int, db: Db) -> Run:
    """Get one run with its to-do list."""
    return build_run(db, run_row(db, run_id, running=False))


@router.put("/api/runs/{run_id}/todos", operation_id="update_todos")
def update_todos(run_id: int, todos: NewTodos, db: Db) -> Run:
    """Replace the to-do list of a running run."""
    run_row(db, run_id, running=True)
    return change_run(
        db, run_id, todos=json.dumps([todo.model_dump() for todo in todos.todos])
    )


@router.post("/api/runs/{run_id}/claims", operation_id="take_claim")
def take_claim(run_id: int, taken: TakenClaim, db: Db) -> Run:
    """Record that a running run has taken a claim, once however often it is sent."""
    row = run_row(db, run_id, running=True)
    claim_row(db, taken.claim_id)
    try:
        db.execute(insert(run_claims).values(run_id=run_id, claim_id=taken.claim_id))
        db.commit()
    except IntegrityError:  # taken already, or by a call at the same moment
        db.rollback()
    return build_run(db, row)


@router.post("/api/runs/{run_id}/finish", operation_id="finish_run")
def finish_run(run_id: int, end: RunEnd, db: Db) -> Run:
    """Close a running run with its status and a summary for the handlers."""
    run_row(db, run_id, running=True)
    return change_run(
        db, run_id, status=end.status, summary=end.summary, finished_at=now()
    )
