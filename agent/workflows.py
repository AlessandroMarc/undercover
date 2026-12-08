"""Working claims and the queue: the business rules around the agents."""

from collections.abc import Iterator
from contextlib import contextmanager

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import HumanMessage
from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.types import Command

from agent import api, harness, steps
from agent.graph import ClaimGraph, ClaimInput, UndecidedError, build_graph
from agent.tools import QUEUE_TOOLS, ClaimContext, RunContext

MAX_REASON_CHARS = 100
QUEUE_CALL_LIMIT = 200


class RunFailed(Exception):
    """The run stopped before it finished."""


def thread_id(claim: dict) -> str:
    """The graph's thread for a claim's current attempt, such as CLM-1002-1."""
    return f"{claim['claim_id']}-{claim['attempts']}"


def first_task(claim_id: str) -> ClaimInput:
    """What the graph starts with: the claim to work, and no model calls yet."""
    return ClaimInput(messages=[HumanMessage(f"Claim {claim_id}")], model_calls=0)


def settings(claim: dict) -> RunnableConfig:
    return {"configurable": {"thread_id": thread_id(claim)}}


def run_graph(
    claim: dict, graph: ClaimGraph, start: ClaimInput | Command | None
) -> None:
    """Run the claim's graph on its thread, traced as one session."""
    with harness.traced(thread_id(claim), claim_id=claim["claim_id"]) as trace:
        graph.invoke(
            start,
            config={**settings(claim), **trace},
            context=ClaimContext(claim["claim_id"]),
            durability="sync",
        )


def report(claim: dict) -> str:
    """One line on a claim: the decision, the payout and what it waits for."""
    decision = claim["decision"]
    line = f"{claim['claim_id']}: {decision['decision']}"
    if decision["decision"] == "approve":
        line += f", payout ${decision['payout']:,.2f}"
    if claim["status"] == api.AWAITING_SIGNOFF:
        line += ", waiting for sign-off"
    elif claim["status"] == api.IN_PROGRESS:
        line += ", payment not made yet"
    return line


def put_right(claim_id: str, graph: ClaimGraph, error: Exception) -> str:
    """Handle a failed run: with no decision the claim goes back in the queue."""
    reason = f"{type(error).__name__}: {error}"[:MAX_REASON_CHARS]
    claim = api.get_claim(claim_id)
    if claim["decision"] is not None:
        return f"{claim_id}: stopped by an error after its decision ({reason})"
    graph.checkpointer.delete_thread(thread_id(claim))  # type: ignore[union-attr]
    failed = api.fail_claim(claim_id, reason)
    if failed["status"] == api.NEEDS_HANDLER:
        return f"{claim_id}: failed twice ({reason}), left for a handler"
    return f"{claim_id}: failed ({reason}), back in the queue"


def work_claim(claim_id: str, graph: ClaimGraph) -> str:
    """Start a claim and run the claim agent on it, returning a one-line report.

    An error before a decision puts the claim back in the queue on a new thread, or
    with a handler on its second failure. An error after the decision leaves it in
    progress, to be carried on. A stop that is not an error leaves it as it is.
    """
    claim = api.start_claim(claim_id)
    try:
        run_graph(claim, graph, first_task(claim_id))
    except Exception as error:  # one bad claim must not stop the run
        return put_right(claim_id, graph, error)
    return finished(claim_id, graph)


def finished(claim_id: str, graph: ClaimGraph) -> str:
    """Report on a claim after its graph stopped, with or without a decision."""
    claim = api.get_claim(claim_id)
    if claim["decision"] is None:
        return put_right(
            claim_id, graph, UndecidedError("the agent finished without a decision")
        )
    return report(claim)


def continue_claim(claim_id: str, graph: ClaimGraph) -> str:
    """Carry on with a claim in progress from where its thread stopped.

    A thread waiting at the approval is resumed once the claim has a sign-off, one
    stopped partway carries on from its last step, and a claim with no thread yet
    runs from the start. A claim that is finished or still waiting is left alone.
    """
    claim = api.get_claim(claim_id)
    state = graph.get_state(settings(claim))
    try:
        if not state.created_at:
            run_graph(claim, graph, first_task(claim_id))
        elif state.next == ("approval",):
            sign_off = claim["sign_off"]
            if sign_off is None:
                return report(claim)
            handler = sign_off["handler_name"]
            run_graph(claim, graph, Command(resume={"handler": handler}))
        elif state.next:
            run_graph(claim, graph, None)
    except Exception as error:
        return put_right(claim_id, graph, error)
    return finished(claim_id, graph)


def carry_on(graph: ClaimGraph) -> list[str]:
    """Carry on with every claim in progress: signed off, or stopped partway."""
    claims = [c for c in api.list_claims() if c["status"] == api.IN_PROGRESS]
    return [continue_claim(claim["claim_id"], graph) for claim in claims]


@contextmanager
def open_graph(llm: BaseChatModel | None = None) -> Iterator[ClaimGraph]:
    """Open the checkpointer and build the claim graph on it."""
    with harness.checkpointer() as saver:
        yield build_graph(llm or harness.model(), saver)


def queue_task(run: dict) -> str:
    """The queue agent's task, with the run's progress if it is a run carried on."""
    left = run["cap"] - len(run["claims"])
    task = f"Work the queue. Your cap is {run['cap']} claims."
    if run["claims"]:
        task += (
            f" This run was stopped and is carried on. It has taken "
            f"{', '.join(run['claims'])}, so you have {left} left."
        )
    if run["todos"]:
        task += "\nYour to-do list so far:\n" + "\n".join(
            f"- {todo['content']}: {todo['status']}" for todo in run["todos"]
        )
    return task


def start_or_continue_run(limit: int | None) -> dict:
    """Continue the latest run if it is still running, otherwise start a new one."""
    latest = api.get_latest_run()
    if latest and latest["status"] == "running":
        return latest
    waiting = [c for c in api.list_claims() if c["status"] == api.WAITING]
    return api.start_run(min(limit, len(waiting)) if limit else len(waiting))


def run_queue(
    limit: int | None,
    thread_id: str,
    llm: BaseChatModel,
    checkpointer: BaseCheckpointSaver,
) -> str:
    """Work the queue, at most limit claims, and return the run's summary.

    It first carries on with claims left in progress. A run that was stopped is
    continued, with the cap it has left, in place of starting another.
    """
    graph = build_graph(llm, checkpointer)
    for line in carry_on(graph):
        print(line)
    started = start_or_continue_run(limit)
    cap = started["cap"]
    run = RunContext(
        started["run_id"],
        cap,
        lambda claim_id: work_claim(claim_id, graph),
        list(started["claims"]),
    )
    agent = harness.build_agent(
        llm, QUEUE_TOOLS, api.get_instructions("queue"), RunContext, QUEUE_CALL_LIMIT
    )
    reason = "The queue agent stopped before it finished the run."
    try:
        for message in harness.stream(agent, queue_task(started), run, thread_id):
            for kind, text in steps.steps_from(message):
                print(f"{kind}: {text}")
    except Exception as error:
        reason = f"The run stopped: {type(error).__name__}: {error}"[:300]
    if api.get_run(run.run_id)["status"] == "running":
        api.finish_run(run.run_id, "failed", reason)
    finished_run = api.get_run(run.run_id)
    if finished_run["status"] != "finished":
        raise RunFailed(reason)
    return finished_run["summary"]
