"""The claim agent as a graph: the model and its tools, a check of the decision, a wait
for a handler's sign-off and the payment. LangGraph saves its state after every step."""

from typing import Annotated, TypedDict

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, AnyMessage, SystemMessage, ToolMessage
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from langgraph.graph.state import CompiledStateGraph
from langgraph.prebuilt import ToolNode
from langgraph.runtime import Runtime
from langgraph.types import interrupt

from agent import api, harness, steps
from agent.tools import CLAIM_TOOLS, ClaimContext

Run = Runtime[ClaimContext]


class ModelCallLimitExceededError(Exception):
    """The agent used all the model calls it is allowed on one claim."""


class UndecidedError(Exception):
    """The agent finished without recording a decision."""


class ClaimInput(TypedDict):
    """What a claim's graph starts with."""

    messages: list[AnyMessage]
    model_calls: int


class ClaimState(TypedDict):
    """What the graph keeps for one claim."""

    messages: Annotated[list[AnyMessage], add_messages]
    model_calls: int
    decision: str
    payout: float
    needs_signoff: bool
    signed_off_by: str


ClaimGraph = CompiledStateGraph[ClaimState, ClaimContext, ClaimInput, ClaimState]


def new_tool_results(messages: list[AnyMessage]) -> list[AnyMessage]:
    """The tool results at the end of the conversation, after the model's last reply."""
    results: list[AnyMessage] = []
    for message in reversed(messages):
        if not isinstance(message, ToolMessage):
            break
        results.insert(0, message)
    return results


class AgentNode:
    """The node that calls the model, counting its calls and recording its steps."""

    def __init__(self, llm: BaseChatModel) -> None:
        self.model = harness.retrying(llm.bind_tools(CLAIM_TOOLS))

    def __call__(self, state: ClaimState, runtime: Run):
        claim_id = runtime.context.claim_id
        steps.record(claim_id, new_tool_results(state["messages"]))
        if state["model_calls"] >= harness.CALL_LIMIT:
            raise ModelCallLimitExceededError(
                f"the agent used its {harness.CALL_LIMIT} model calls"
            )
        instructions = SystemMessage(api.get_instructions("claim"))
        reply = self.model.invoke([instructions, *state["messages"]])
        steps.record(claim_id, [reply])
        return {"messages": [reply], "model_calls": state["model_calls"] + 1}


def check(state: ClaimState, runtime: Run):
    """Read the claim back: what was decided, and whether it needs a sign-off."""
    claim = api.get_claim(runtime.context.claim_id)
    decision = claim["decision"]
    if decision is None:
        raise UndecidedError("the agent finished without a decision")
    needs_signoff = claim["status"] == api.AWAITING_SIGNOFF
    if needs_signoff:
        api.add_step(
            claim["claim_id"],
            "message",
            f"The payout of ${decision['payout']:,.2f} waits for a handler's sign-off.",
        )
    return {
        "decision": decision["decision"],
        "payout": decision["payout"],
        "needs_signoff": needs_signoff,
    }


def approval(state: ClaimState, runtime: Run):
    """Wait for a handler to sign off the payout."""
    answer = interrupt(
        {"claim_id": runtime.context.claim_id, "payout": state["payout"]}
    )
    handler = answer["handler"]
    api.add_step(
        runtime.context.claim_id, "message", f"{handler} signed off the payout."
    )
    return {"signed_off_by": handler}


def pay(state: ClaimState, runtime: Run):
    """Pay the claim. The backend treats a second payment as done."""
    api.pay_claim(runtime.context.claim_id, state["payout"])
    api.add_step(runtime.context.claim_id, "message", f"Paid ${state['payout']:,.2f}.")


def after_agent(state: ClaimState):
    """Run the tools the model asked for, or check what it decided."""
    last = state["messages"][-1]
    if isinstance(last, AIMessage) and last.tool_calls:
        return "tools"
    return "check"


def after_check(state: ClaimState):
    """Pay an approval, after a handler's sign-off if the backend said it needs one."""
    if state["decision"] != "approve":
        return END
    return "approval" if state["needs_signoff"] else "pay"


def build_graph(llm: BaseChatModel, checkpointer: BaseCheckpointSaver):
    """Build the claim agent's graph, saving its progress with the checkpointer."""
    builder = StateGraph(
        ClaimState, context_schema=ClaimContext, input_schema=ClaimInput
    )
    builder.add_node("agent", AgentNode(llm))
    builder.add_node("tools", ToolNode(CLAIM_TOOLS))
    builder.add_node("check", check)
    builder.add_node("approval", approval)
    builder.add_node("pay", pay)
    builder.add_edge(START, "agent")
    builder.add_conditional_edges("agent", after_agent, ["tools", "check"])
    builder.add_edge("tools", "agent")
    builder.add_conditional_edges("check", after_check, ["approval", "pay", END])
    builder.add_edge("approval", "pay")
    builder.add_edge("pay", END)
    return builder.compile(checkpointer=checkpointer)
