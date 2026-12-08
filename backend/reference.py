"""Reference records: policies, customers, plans and handlers."""

from fastapi import APIRouter
from sqlalchemy import select

from backend.common import Db, document
from backend.db import handlers
from backend.models import Customer, Handler, Plan, Policy

router = APIRouter()


@router.get("/api/policies/{policy_id}", operation_id="get_policy")
def get_policy(policy_id: str, db: Db) -> Policy:
    """Get a policy with its plan, add-ons, trip and travelers."""
    return Policy.model_validate_json(document(db, "policies", policy_id))


@router.get("/api/customers/{customer_id}", operation_id="get_customer")
def get_customer(customer_id: str, db: Db) -> Customer:
    """Get a customer's name and claim history, without contact details."""
    return Customer.model_validate_json(document(db, "customers", customer_id))


@router.get("/api/plans/{plan}", operation_id="get_plan")
def get_plan(plan: str, db: Db) -> Plan:
    """Get a plan's limits, waiting periods and deductible."""
    return Plan.model_validate_json(document(db, "plans", plan))


@router.get("/api/handlers", operation_id="list_handlers")
def list_handlers(db: Db) -> list[Handler]:
    """List the claims handlers."""
    rows = db.execute(select(handlers.c.body).order_by(handlers.c.id)).scalars()
    return [Handler.model_validate_json(body) for body in rows]
