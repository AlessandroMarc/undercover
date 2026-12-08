"""The agent harness: the model, the retries and limits, and running an agent."""

import os
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from dotenv import load_dotenv
from langchain.agents import create_agent
from langchain.agents.middleware import ModelCallLimitMiddleware, ModelRetryMiddleware
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AnyMessage
from langchain_core.runnables import Runnable, RunnableConfig
from langchain_core.tools import BaseTool
from langchain_openai import ChatOpenAI
from langfuse import get_client, propagate_attributes
from langfuse.langchain import CallbackHandler
from langgraph.checkpoint.postgres import PostgresSaver
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool
from pydantic import SecretStr

load_dotenv(override=True)

OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"
DEFAULT_MODEL = "deepseek/deepseek-v4.1-flash"
MODEL_RETRIES = 2
RETRY_DELAY = 1.0
CALL_LIMIT = 30
POOL_SIZE = 3
SCHEMA = "undercover"


def model() -> ChatOpenAI:
    """Return the model named in MODEL_NAME, or DeepSeek V4.1 Flash by default."""
    name = os.getenv("MODEL_NAME")
    return ChatOpenAI(
        model=name or DEFAULT_MODEL,
        base_url=OPENROUTER_BASE_URL,
        api_key=SecretStr(os.environ["OPENROUTER_API_KEY"]),
        reasoning_effort=None if name else "low",
    )


def retrying(model: Runnable) -> Runnable:
    """Retry a failed model call, as the retry middleware does for the queue agent."""
    return model.with_retry(
        stop_after_attempt=MODEL_RETRIES + 1,
        exponential_jitter_params={"initial": RETRY_DELAY},
    )


class MissingDatabaseError(RuntimeError):
    """The claim agent has nowhere to save its progress."""


@contextmanager
def checkpointer() -> Iterator[PostgresSaver]:
    """Open the checkpointer on Supabase, in a small pool of connections."""
    url = os.environ.get("DATABASE_URL")
    if not url:
        raise MissingDatabaseError(
            "The claim agent keeps its progress in Supabase. Put DATABASE_URL in .env."
        )
    options = {
        "autocommit": True,
        "prepare_threshold": 0,
        "row_factory": dict_row,
        "options": f"-c search_path={SCHEMA}",
    }
    with ConnectionPool(
        url,
        min_size=1,
        max_size=POOL_SIZE,
        kwargs=options,
        check=ConnectionPool.check_connection,
    ) as pool:
        with pool.connection() as conn:
            conn.execute(f"CREATE SCHEMA IF NOT EXISTS {SCHEMA}")
        saver = PostgresSaver(pool)  # type: ignore[arg-type]
        saver.setup()
        yield saver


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


@contextmanager
def traced(session_id: str, **metadata: str) -> Iterator[RunnableConfig]:
    """Trace what runs inside in one Langfuse session, if it is set up.

    Gives the config to run with. A run inside another agent's tool needs the
    session set this way, as it is not the root of its trace.
    """
    if not os.getenv("LANGFUSE_PUBLIC_KEY"):
        yield RunnableConfig()
        return
    with propagate_attributes(session_id=session_id, metadata=metadata):
        yield RunnableConfig(callbacks=[CallbackHandler()])


def flush_traces() -> None:
    """Send any traces still waiting to Langfuse."""
    if os.getenv("LANGFUSE_PUBLIC_KEY"):
        get_client().flush()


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
