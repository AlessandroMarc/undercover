"""The agent harness: the model, the retries and limits, and running an agent."""

import os
from collections.abc import Iterator
from typing import Any

from dotenv import load_dotenv
from langchain.agents import create_agent
from langchain.agents.middleware import ModelCallLimitMiddleware, ModelRetryMiddleware
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AnyMessage
from langchain_core.tools import BaseTool
from langchain_openai import ChatOpenAI
from pydantic import SecretStr

load_dotenv(override=True)

OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"
DEFAULT_MODEL = "deepseek/deepseek-v4.1-flash"
MODEL_RETRIES = 2
RETRY_DELAY = 1.0
CALL_LIMIT = 30


def model() -> ChatOpenAI:
    """Return the model named in MODEL_NAME, or DeepSeek V4.1 Flash by default."""
    name = os.getenv("MODEL_NAME")
    return ChatOpenAI(
        model=name or DEFAULT_MODEL,
        base_url=OPENROUTER_BASE_URL,
        api_key=SecretStr(os.environ["OPENROUTER_API_KEY"]),
        reasoning_effort=None if name else "low",
    )


def middleware(call_limit: int | None):
    return [
        ModelRetryMiddleware(
            max_retries=MODEL_RETRIES, on_failure="error", initial_delay=RETRY_DELAY
        ),
        ModelCallLimitMiddleware(
            run_limit=call_limit or CALL_LIMIT, exit_behavior="error"
        ),
    ]


def build_agent(
    llm: BaseChatModel,
    tools: list[BaseTool],
    instructions: str,
    context_schema: type,
    call_limit: int | None = None,
):
    """Build an agent with its model calls retried and their number capped."""
    return create_agent(
        llm,
        tools=tools,
        system_prompt=instructions,
        context_schema=context_schema,
        middleware=middleware(call_limit),
    )


def stream(agent, task: str, context: Any, thread_id: str) -> Iterator[AnyMessage]:
    """Run the agent on a task and yield each message it and its tools produce."""
    updates = agent.stream(
        {"messages": [{"role": "user", "content": task}]},
        config={"configurable": {"thread_id": thread_id}},
        context=context,
        stream_mode="updates",
    )
    for update in updates:
        for node in update.values():
            yield from (node or {}).get("messages", [])
