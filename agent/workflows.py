"""Working claims and the queue: the business rules around the agents."""

import json
from uuid import uuid4

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, AnyMessage, ToolMessage

from agent import api, harness
from agent.tools import CLAIM_TOOLS, QUEUE_TOOLS, ClaimContext, RunContext

MAX_RESULT_CHARS = 400
MAX_REASON_CHARS = 100
QUEUE_CALL_LIMIT = 200
DOCUMENT_NAMES = {"policy-wording": "Policy wording", "claims-manual": "Claims manual"}


class RunFailed(Exception):
    """The run stopped before it finished."""


def steps_from(message: AnyMessage) -> list[tuple[str, str]]:
    """Turn one message of an agent's work into steps for the dashboard."""
    if isinstance(message, ToolMessage):
        text = str(message.content)
        if message.name == "read_section" and not text.startswith("Error"):
            section = json.loads(text)
            name = DOCUMENT_NAMES[section["document"]]
            return [("read", f"{name}, {section['number']}. {section['title']}")]
        if len(text) > MAX_RESULT_CHARS:
            text = text[:MAX_RESULT_CHARS] + "..."
        return [("tool_result", f"{message.name}: {text}")]
    if not isinstance(message, AIMessage):
        return []
    steps: list[tuple[str, str]] = []
    if message.text:
        steps.append(("message", str(message.text)))
    for call in message.tool_calls:
        arguments = ", ".join(f"{k}={v!r}" for k, v in call["args"].items())
        steps.append(("tool_call", f"{call['name']}({arguments})"))
    return steps


def run_claim(claim_id: str, thread_id: str, llm: BaseChatModel | None = None) -> str:
    """Run a fresh claim agent on a started claim, recording its steps."""
    agent = harness.build_agent(
        llm or harness.model(),
        CLAIM_TOOLS,
        api.get_instructions("claim"),
        ClaimContext,
    )
    reply = ""
    with harness.traced(thread_id, claim_id=claim_id) as trace:
        for message in harness.stream(
            agent, f"Claim {claim_id}", ClaimContext(claim_id), thread_id, trace
        ):
            for kind, text in steps_from(message):
                api.add_step(claim_id, kind, text)
            if isinstance(message, AIMessage):
                reply = str(message.text)
    return reply


def report(claim: dict) -> str:
    """One line on a decided claim: the decision, the payout and where it waits."""
    decision = claim["decision"]
    line = f"{claim['claim_id']}: {decision['decision']}"
    if decision["decision"] == "approve":
        line += f", payout ${decision['payout']:,.2f}"
    if claim["status"] == api.AWAITING_SIGNOFF:
        line += ", waiting for sign-off"
    return line


def work_claim(claim_id: str, llm: BaseChatModel | None = None) -> str:
    """Work one claim and return a one-line report, putting right what goes wrong.

    A claim with no decision afterwards goes back in the queue, or to a handler on
    its second failure. A claim that was decided is never run again, and an approval
    of $1,000 or less that was not paid yet is paid once.
    """
    api.start_claim(claim_id)
    reason = "the agent finished without a decision"
    try:
        run_claim(claim_id, f"{claim_id}-{uuid4().hex[:8]}", llm)
    except Exception as error:  # one bad claim must not stop the run
        reason = f"{type(error).__name__}: {error}"[:MAX_REASON_CHARS]
    claim = api.get_claim(claim_id)
    if claim["decision"] is None:
        failed = api.fail_claim(claim_id, reason)
        if failed["status"] == api.NEEDS_HANDLER:
            return f"{claim_id}: failed twice ({reason}), left for a handler"
        return f"{claim_id}: failed ({reason}), back in the queue"
    decision = claim["decision"]
    unpaid = claim["status"] == api.IN_PROGRESS and claim["payment"] is None
    if decision["decision"] == "approve" and unpaid:
        api.pay_claim(claim_id, decision["payout"])
        api.add_step(claim_id, "message", "Payment made after the agent's run.")
    return report(claim)


def release_stuck(claim_ids: list[str]) -> None:
    """Send any of these claims still in progress back to the queue."""
    current = {claim["claim_id"]: claim["status"] for claim in api.list_claims()}
    for claim_id in claim_ids:
        if current[claim_id] == api.IN_PROGRESS:
            api.fail_claim(claim_id, "the run ended while it was in progress")


def run_queue(
    limit: int | None, thread_id: str, llm: BaseChatModel | None = None
) -> str:
    """Work the queue, at most limit claims, and return the run's summary."""
    llm = llm or harness.model()
    waiting = [c for c in api.list_claims() if c["status"] == api.WAITING]
    cap = min(limit, len(waiting)) if limit else len(waiting)
    run = RunContext(
        api.start_run(cap)["run_id"], cap, lambda claim_id: work_claim(claim_id, llm)
    )
    agent = harness.build_agent(
        llm, QUEUE_TOOLS, api.get_instructions("queue"), RunContext, QUEUE_CALL_LIMIT
    )
    reason = "The queue agent stopped before it finished the run."
    try:
        for message in harness.stream(
            agent, f"Work the queue. Your cap is {cap} claims.", run, thread_id
        ):
            for kind, text in steps_from(message):
                print(f"{kind}: {text}")
    except Exception as error:
        reason = f"The run stopped: {type(error).__name__}: {error}"[:300]
    finally:
        release_stuck(run.taken)
        if api.get_run(run.run_id)["status"] == "running":
            api.finish_run(run.run_id, "failed", reason)
    finished = api.get_run(run.run_id)
    if finished["status"] != "finished":
        raise RunFailed(reason)
    return finished["summary"]
