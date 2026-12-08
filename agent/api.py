"""The UnderCover backend's API: every call the agents make, and the one base URL."""

from typing import Any

import httpx

BACKEND_URL = "http://localhost:8000"

WAITING = "waiting"
IN_PROGRESS = "in_progress"
AWAITING_SIGNOFF = "awaiting_signoff"
DECIDED = "decided"
NEEDS_HANDLER = "needs_handler"


class ApiError(Exception):
    """The backend refused a call."""

    def __init__(self, status: int, detail: Any) -> None:
        super().__init__(f"Error {status}: {detail}")
        self.status = status
        self.detail = detail


def client() -> httpx.Client:
    return httpx.Client(base_url=BACKEND_URL, timeout=30)


def request(method: str, path: str, **options: Any) -> Any:
    """Call the backend and return its JSON, or its text if it is not JSON."""
    with client() as http:
        response = http.request(method, path, **options)
    if response.is_error:
        raise ApiError(response.status_code, response.json().get("detail"))
    if response.headers["content-type"].startswith("application/json"):
        return response.json()
    return response.text


def list_claims() -> list[dict]:
    return request("GET", "/api/claims")


def get_claim(claim_id: str) -> dict:
    return request("GET", f"/api/claims/{claim_id}")


def start_claim(claim_id: str) -> dict:
    return request("POST", f"/api/claims/{claim_id}/start")


def fail_claim(claim_id: str, reason: str) -> dict:
    return request("POST", f"/api/claims/{claim_id}/failure", json={"reason": reason})


def add_step(claim_id: str, kind: str, text: str) -> dict:
    return request(
        "POST", f"/api/claims/{claim_id}/steps", json={"kind": kind, "text": text}
    )


def decide_claim(
    claim_id: str, decision: str, payout: float, explanation: str, policy_section: str
) -> dict:
    body = {
        "decision": decision,
        "payout": payout,
        "explanation": explanation,
        "policy_section": policy_section,
    }
    return request("POST", f"/api/claims/{claim_id}/decision", json=body)


def pay_claim(claim_id: str, amount: float) -> dict:
    return request("POST", f"/api/claims/{claim_id}/payment", json={"amount": amount})


def work_out_payout(
    claim_id: str, benefit: str, lines: list[dict], paid_by_others: float
) -> dict:
    body = {"benefit": benefit, "lines": lines, "paid_by_others": paid_by_others}
    return request("POST", f"/api/claims/{claim_id}/payout-calculation", json=body)


def get_policy(policy_id: str) -> dict:
    return request("GET", f"/api/policies/{policy_id}")


def get_customer(customer_id: str) -> dict:
    return request("GET", f"/api/customers/{customer_id}")


def get_plan(plan: str) -> dict:
    return request("GET", f"/api/plans/{plan}")


def list_sections(document: str) -> list[dict]:
    return request("GET", f"/api/documents/{document}/sections")


def read_section(document: str, number: int) -> dict:
    return request("GET", f"/api/documents/{document}/sections/{number}")


def search_sections(query: str) -> list[dict]:
    return request("GET", "/api/sections", params={"query": query})


def get_instructions(agent: str) -> str:
    return request("GET", f"/api/instructions/{agent}")


def start_run(cap: int) -> dict:
    return request("POST", "/api/runs", json={"cap": cap})


def take_claim(run_id: int, claim_id: str) -> dict:
    return request("POST", f"/api/runs/{run_id}/claims", json={"claim_id": claim_id})


def get_latest_run() -> dict | None:
    return request("GET", "/api/runs/latest")


def get_run(run_id: int) -> dict:
    return request("GET", f"/api/runs/{run_id}")


def update_todos(run_id: int, todos: list[dict]) -> dict:
    return request("PUT", f"/api/runs/{run_id}/todos", json={"todos": todos})


def finish_run(run_id: int, status: str, summary: str) -> dict:
    return request(
        "POST",
        f"/api/runs/{run_id}/finish",
        json={"status": status, "summary": summary},
    )
