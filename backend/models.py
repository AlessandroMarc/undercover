"""Shapes of what the API returns."""

from typing import Literal

from pydantic import BaseModel

Status = Literal[
    "waiting", "in_progress", "awaiting_signoff", "decided", "needs_handler"
]
WAITING: Status = "waiting"
IN_PROGRESS: Status = "in_progress"
AWAITING_SIGNOFF: Status = "awaiting_signoff"
DECIDED: Status = "decided"
NEEDS_HANDLER: Status = "needs_handler"
DecisionKind = Literal["approve", "decline", "refer"]
StepKind = Literal["tool_call", "tool_result", "message", "read"]
TodoStatus = Literal["todo", "in_progress", "done", "left_for_handler"]
RunStatus = Literal["running", "finished", "failed"]

DocumentName = Literal["policy-wording", "claims-manual"]
AgentName = Literal["queue", "claim"]


class Item(BaseModel):
    description: str
    category: str
    amount: float


class Document(BaseModel):
    name: str
    type: str
    content: str


class Decision(BaseModel):
    decision: DecisionKind
    payout: float
    explanation: str
    policy_section: str


class Payment(BaseModel):
    amount: float
    paid_on: str
    signed_off_by: str | None
    signed_off_on: str | None


class SignOff(BaseModel):
    handler_id: str
    handler_name: str
    signed_off_on: str


class Claim(BaseModel):
    claim_id: str
    policy_id: str
    customer_id: str
    claim_type: str
    submitted_on: str
    incident_date: str
    incident_location: str
    summary: str
    story: str
    items: list[Item]
    amount_claimed: float
    documents: list[Document]
    status: Status
    attempts: int
    decision: Decision | None
    payment: Payment | None
    sign_off: SignOff | None


class ClaimSummary(BaseModel):
    claim_id: str
    customer_name: str
    claim_type: str
    summary: str
    amount_claimed: float
    status: Status
    decision: DecisionKind | None
    payout: float | None


class Trip(BaseModel):
    destination: str
    departs_on: str
    returns_on: str
    trip_cost: float


class Policy(BaseModel):
    policy_id: str
    customer_id: str
    plan: str
    add_ons: list[str]
    purchased_on: str
    sold_through: str
    trip: Trip
    travelers: list[str]
    status: str


class PreviousClaim(BaseModel):
    claim_id: str
    filed_on: str
    incident_date: str
    claim_type: str
    summary: str
    outcome: str
    amount_paid: float


class Customer(BaseModel):
    customer_id: str
    name: str
    customer_since: str
    previous_claims: list[PreviousClaim]


class Plan(BaseModel):
    plan: str
    name: str
    trip_cancellation_max: float
    trip_delay_waiting_hours: int
    trip_delay_max: float
    baggage_delay_waiting_hours: int
    baggage_delay_max: float
    baggage_max: float
    per_item_limit: float
    passport_max: float
    emergency_medical_max: float
    deductible: float


class Handler(BaseModel):
    handler_id: str
    name: str
    role: str
    can_approve_over_limit: bool


class NewStep(BaseModel):
    kind: StepKind
    text: str


class Step(NewStep):
    id: int
    created_at: str


class NewPayment(BaseModel):
    amount: float


class NewSignOff(BaseModel):
    handler_id: str


class SectionRef(BaseModel):
    document: DocumentName
    number: int
    title: str


class Section(SectionRef):
    text: str


class NewFailure(BaseModel):
    reason: str


class Todo(BaseModel):
    content: str
    status: TodoStatus


class NewTodos(BaseModel):
    todos: list[Todo]


class NewRun(BaseModel):
    cap: int


class RunEnd(BaseModel):
    status: Literal["finished", "failed"]
    summary: str


class TakenClaim(BaseModel):
    claim_id: str


class Run(BaseModel):
    run_id: int
    cap: int
    status: RunStatus
    summary: str | None
    started_at: str
    finished_at: str | None
    todos: list[Todo]
    claims: list[str]


Benefit = Literal[
    "trip_cancellation",
    "trip_interruption",
    "trip_delay",
    "baggage_delay",
    "baggage",
    "passport",
    "emergency_medical",
]
LineKind = Literal[
    "item", "electronics", "cash", "expense", "hotel", "meals_without_receipts"
]


class PayoutLine(BaseModel):
    description: str
    amount: float
    quantity: int
    kind: LineKind
    nights: int
    hours: float


class PayoutRequest(BaseModel):
    benefit: Benefit
    lines: list[PayoutLine]
    paid_by_others: float


class PayoutStep(BaseModel):
    step: str
    amount: float


class PayoutCalculation(BaseModel):
    calculation: list[PayoutStep]
    payout: float
    needs_sign_off: bool
