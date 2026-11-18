"""Runs of the queue agent, with their to-do lists."""

import json
import sqlite3

from fastapi import APIRouter, HTTPException

from backend.common import Db, now
from backend.models import NewRun, NewTodos, Run, RunEnd

router = APIRouter()

RUNNING = "running"


def run_row(db: sqlite3.Connection, run_id: int, *, running: bool) -> sqlite3.Row:
    row = db.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()
    if row is None:
        raise HTTPException(404, f"Run {run_id} not found")
    if running and row["status"] != RUNNING:
        raise HTTPException(409, f"Run {run_id} is over")
    return row


def build_run(row: sqlite3.Row) -> Run:
    return Run(
        run_id=row["id"],
        cap=row["cap"],
        status=row["status"],
        summary=row["summary"],
        started_at=row["started_at"],
        finished_at=row["finished_at"],
        todos=json.loads(row["todos"]),
    )


@router.post("/api/runs", operation_id="start_run")
def start_run(run: NewRun, db: Db) -> Run:
    """Start a run of the agent over the queue, working at most the cap in claims."""
    with db:
        cursor = db.execute(
            "INSERT INTO runs (cap, status, started_at) VALUES (?, ?, ?)",
            (run.cap, RUNNING, now()),
        )
    return build_run(run_row(db, cursor.lastrowid or 0, running=False))


@router.get("/api/runs/latest", operation_id="get_latest_run")
def get_latest_run(db: Db) -> Run | None:
    """Get the newest run with its to-do list, or nothing if there has been none."""
    row = db.execute("SELECT * FROM runs ORDER BY id DESC LIMIT 1").fetchone()
    return build_run(row) if row else None


@router.get("/api/runs/{run_id}", operation_id="get_run")
def get_run(run_id: int, db: Db) -> Run:
    """Get one run with its to-do list."""
    return build_run(run_row(db, run_id, running=False))


@router.put("/api/runs/{run_id}/todos", operation_id="update_todos")
def update_todos(run_id: int, todos: NewTodos, db: Db) -> Run:
    """Replace the to-do list of a running run."""
    run_row(db, run_id, running=True)
    with db:
        db.execute(
            "UPDATE runs SET todos = ? WHERE id = ?",
            (json.dumps([todo.model_dump() for todo in todos.todos]), run_id),
        )
    return build_run(run_row(db, run_id, running=False))


@router.post("/api/runs/{run_id}/finish", operation_id="finish_run")
def finish_run(run_id: int, end: RunEnd, db: Db) -> Run:
    """Close a running run with its status and a summary for the handlers."""
    run_row(db, run_id, running=True)
    with db:
        db.execute(
            "UPDATE runs SET status = ?, summary = ?, finished_at = ? WHERE id = ?",
            (end.status, end.summary, now(), run_id),
        )
    return build_run(run_row(db, run_id, running=False))
