"""Work the claims: uv run -m agent.work [--limit N | CLAIM_ID ...]."""

import argparse
import sys
from uuid import uuid4

from langchain_core.language_models import BaseChatModel
from langgraph.checkpoint.base import BaseCheckpointSaver

from agent import api, harness
from agent.graph import build_graph
from agent.workflows import RunFailed, continue_claim, run_queue, work_claim


def positive(text: str) -> int:
    number = int(text)
    if number < 1:
        raise argparse.ArgumentTypeError("must be 1 or more")
    return number


def parse(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="agent.work", description=__doc__)
    parser.add_argument("claim_ids", nargs="*", help="work just these claims")
    parser.add_argument("--limit", type=positive, help="work at most this many claims")
    args = parser.parse_args(argv)
    if args.claim_ids and args.limit:
        parser.error("give claim ids or --limit, not both")
    return args


def main(
    argv: list[str],
    llm: BaseChatModel | None = None,
    saver: BaseCheckpointSaver | None = None,
) -> None:
    """Work the named claims, or the whole queue with the queue agent."""
    args = parse(argv)
    try:
        if saver:
            run(args, llm or harness.model(), saver)
        else:
            with harness.checkpointer() as opened:
                run(args, llm or harness.model(), opened)
    finally:
        harness.flush_traces()


def run(args: argparse.Namespace, llm: BaseChatModel, saver: BaseCheckpointSaver):
    """Work the claims or the queue that the command line asked for."""
    graph = build_graph(llm, saver)
    for claim_id in args.claim_ids:
        print(f"{claim_id}: working")
        try:
            if api.get_claim(claim_id)["status"] == api.IN_PROGRESS:
                print(continue_claim(claim_id, graph))
            else:
                print(work_claim(claim_id, graph))
        except api.ApiError as error:
            raise SystemExit(f"{claim_id}: {error.detail}") from error
    if not args.claim_ids:
        try:
            print(run_queue(args.limit, f"queue-{uuid4().hex[:8]}", llm, saver))
        except RunFailed as error:
            raise SystemExit(str(error)) from error


if __name__ == "__main__":
    main(sys.argv[1:])
