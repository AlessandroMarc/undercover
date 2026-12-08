"""The agent's service: its address, its paths and the one call the backend makes."""

import logging
import os

import httpx

DEFAULT_AGENT = "http://127.0.0.1:8002"
TIMEOUT = 3

logger = logging.getLogger("uvicorn.error")


def notify_signoff(claim_id: str) -> None:
    """Tell the agent's service that a claim was signed off, so it can pay it.

    The sign-off is already saved and stands if the agent cannot be reached.
    """
    address = os.environ.get("UNDERCOVER_AGENT") or DEFAULT_AGENT
    try:
        httpx.post(f"{address}/claims/{claim_id}/resume", timeout=TIMEOUT)
    except httpx.HTTPError as error:
        logger.warning("Could not tell the agent about %s: %s", claim_id, error)
