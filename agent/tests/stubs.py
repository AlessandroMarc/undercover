"""A scripted stand-in for the chat model, so tests never call a real one."""

from collections.abc import Iterator
from types import SimpleNamespace
from typing import Any, cast

from langchain.tools import ToolRuntime
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.tools import StructuredTool


class StubModel(GenericFakeChatModel):
    """A chat model that gives scripted replies, or raises a scripted error."""

    messages: Iterator[Any]  # type: ignore[assignment]
    inputs: list[Any] = []

    def bind_tools(self, tools, **kwargs):
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        self.inputs.append(messages)
        reply = next(self.messages)
        if isinstance(reply, BaseException):
            raise reply
        return ChatResult(generations=[ChatGeneration(message=reply)])


def calls(*tool_calls: tuple[str, dict]) -> AIMessage:
    return AIMessage(
        content="",
        tool_calls=[
            {"name": name, "args": args, "id": f"call-{index}"}
            for index, (name, args) in enumerate(tool_calls)
        ],
    )


def stub(*replies: AIMessage | BaseException) -> StubModel:
    return StubModel(messages=iter(replies))


def decision(kind, payout):
    return (
        "decide_claim",
        {
            "decision": kind,
            "payout": payout,
            "explanation": "Covered by the plan.",
            "policy_section": "3. Trip Delay",
        },
    )


def call_tool(tool, context, **arguments):
    """Call a tool that takes the runtime, giving it a stand-in holding the context."""
    here = cast(ToolRuntime, SimpleNamespace(context=context))
    func = cast(StructuredTool, tool).func
    assert func
    return func(runtime=here, **arguments)
