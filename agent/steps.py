"""What an agent's work looks like on the claim page: one step for each thing it did."""

import json

from langchain_core.messages import AIMessage, AnyMessage, ToolMessage

from agent import api

MAX_RESULT_CHARS = 400
DOCUMENT_NAMES = {"policy-wording": "Policy wording", "claims-manual": "Claims manual"}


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


def record(claim_id: str, messages: list[AnyMessage]) -> None:
    """Post a step to the claim for everything in these messages."""
    for message in messages:
        for kind, text in steps_from(message):
            api.add_step(claim_id, kind, text)
