"""The tools of the claim agent and the queue agent, and the context they run in."""

import json
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Literal

from langchain.tools import ToolRuntime
from langchain_core.tools import tool
from pydantic import BaseModel

from agent import api

Document = Literal["policy-wording", "claims-manual"]


@dataclass(frozen=True)
class ClaimContext:
    """What a claim agent works on: its tools can only touch this claim."""

    claim_id: str


@dataclass
class RunContext:
    """One run of the queue agent: its cap, how it works a claim, the claims taken."""

    run_id: int
    cap: int
    work_claim: Callable[[str], str]
    taken: list[str] = field(default_factory=list)


class Todo(BaseModel):
    content: str
    status: Literal["todo", "in_progress", "done", "left_for_handler"]


def reply(call: Callable[..., Any], *args: Any) -> str:
    """Return what a backend call gave as text, or its refusal for the model to read."""
    try:
        result = call(*args)
    except api.ApiError as error:
        return str(error)
    return (
        result if isinstance(result, str) else json.dumps(result, separators=(",", ":"))
    )


@tool
def get_claim(runtime: ToolRuntime[ClaimContext]) -> str:
    """Get your claim: the story, items, documents, status and any decision."""
    return reply(api.get_claim, runtime.context.claim_id)


@tool
def get_policy(policy_id: str) -> str:
    """Get a policy: its plan, add-ons, purchase date, trip and travelers."""
    return reply(api.get_policy, policy_id)


@tool
def get_customer(customer_id: str) -> str:
    """Get a customer's name and claim history."""
    return reply(api.get_customer, customer_id)


@tool
def get_plan(plan: str) -> str:
    """Get a plan's limits, waiting periods and deductible, by plan name."""
    return reply(api.get_plan, plan)


@tool
def list_sections(document: Document) -> str:
    """List the numbered sections of the policy wording or the claims manual."""
    return reply(api.list_sections, document)


@tool
def search_sections(query: str) -> str:
    """Find the sections of the wording and the manual that contain every word."""
    return reply(api.search_sections, query)


@tool
def read_section(document: Document, number: int) -> str:
    """Read one numbered section of the policy wording or the claims manual."""
    return reply(api.read_section, document, number)


@tool
def decide_claim(
    decision: Literal["approve", "decline", "refer"],
    payout: float,
    explanation: str,
    policy_section: str,
    runtime: ToolRuntime[ClaimContext],
) -> str:
    """Record the decision on your claim. The payout is 0 unless you approve."""
    return reply(
        api.decide_claim,
        runtime.context.claim_id,
        decision,
        payout,
        explanation,
        policy_section,
    )


@tool
def pay_claim(amount: float, runtime: ToolRuntime[ClaimContext]) -> str:
    """Pay your approved claim its payout. Payouts over $1,000 wait for sign-off."""
    return reply(api.pay_claim, runtime.context.claim_id, amount)


CLAIM_TOOLS = [
    get_claim,
    get_policy,
    get_customer,
    get_plan,
    list_sections,
    search_sections,
    read_section,
    decide_claim,
    pay_claim,
]


def statuses() -> dict[str, str]:
    return {claim["claim_id"]: claim["status"] for claim in api.list_claims()}


def missed_claims(run: RunContext) -> str:
    """Say what the run has missed, or return nothing if it may finish."""
    current = statuses()
    back = [c for c in run.taken if current[c] in (api.WAITING, api.IN_PROGRESS)]
    if back:
        return f"{', '.join(back)} still waiting or in progress. Work them first."
    others = [c for c, s in current.items() if s == api.WAITING and c not in run.taken]
    if len(run.taken) < run.cap and others:
        return (
            f"You have taken {len(run.taken)} of your {run.cap} claims, and these "
            f"are still waiting: {', '.join(others[:10])}. Work them first."
        )
    return ""


@tool
def list_waiting_claims() -> str:
    """List the claims still waiting: id, type, amount claimed and a summary."""
    lines = [
        f"{c['claim_id']} | {c['claim_type']} | ${c['amount_claimed']:,.2f}"
        f" | {c['summary']}"
        for c in api.list_claims()
        if c["status"] == api.WAITING
    ]
    return "\n".join(lines) or "No claims are waiting."


@tool
def work_claim(claim_id: str, runtime: ToolRuntime[RunContext]) -> str:
    """Hand one waiting claim to a fresh claim agent. Returns a one-line report."""
    run = runtime.context
    if claim_id not in run.taken and len(run.taken) >= run.cap:
        return f"Error: your cap of {run.cap} claims is used up. Do not take more."
    if statuses().get(claim_id) != api.WAITING:
        return f"Error: {claim_id} is not waiting."
    if claim_id not in run.taken:
        run.taken.append(claim_id)
    try:
        return run.work_claim(claim_id)
    except api.ApiError as error:
        return str(error)


@tool
def write_todos(todos: list[Todo], runtime: ToolRuntime[RunContext]) -> str:
    """Write the whole to-do list for this run, replacing the last one."""
    api.update_todos(runtime.context.run_id, [todo.model_dump() for todo in todos])
    return "To-do list saved."


@tool
def finish_run(summary: str, runtime: ToolRuntime[RunContext]) -> str:
    """End the run with a short summary for the handlers, if no claim was missed."""
    missed = missed_claims(runtime.context)
    if missed:
        return f"Not finished. {missed}"
    api.finish_run(runtime.context.run_id, "finished", summary)
    return "Run finished."


QUEUE_TOOLS = [list_waiting_claims, work_claim, write_todos, finish_run]
