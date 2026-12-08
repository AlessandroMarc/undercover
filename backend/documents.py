"""The policy wording and the claims manual by section, and the agents' instructions."""

from fastapi import APIRouter, HTTPException
from fastapi.responses import PlainTextResponse
from sqlalchemy import and_, func, select

from backend.common import Db, setting
from backend.db import sections
from backend.models import AgentName, DocumentName, Section, SectionRef

router = APIRouter()

REF = (sections.c.document, sections.c.number, sections.c.title)


@router.get("/api/documents/{document}/sections", operation_id="list_sections")
def list_sections(document: DocumentName, db: Db) -> list[SectionRef]:
    """List the numbered sections of a document, as numbers and titles."""
    rows = db.execute(
        select(*REF).where(sections.c.document == document).order_by(sections.c.number)
    ).mappings()
    return [SectionRef(**row) for row in rows]


@router.get("/api/documents/{document}/sections/{number}", operation_id="get_section")
def get_section(document: DocumentName, number: int, db: Db) -> Section:
    """Get the text of one numbered section of a document."""
    row = (
        db.execute(
            select(*REF, sections.c.body.label("text")).where(
                sections.c.document == document, sections.c.number == number
            )
        )
        .mappings()
        .first()
    )
    if row is None:
        raise HTTPException(404, f"{document} has no section {number}")
    return Section(**row)


@router.get("/api/sections", operation_id="search_sections")
def search_sections(query: str, db: Db) -> list[SectionRef]:
    """Find the sections of both documents that contain every word of the query."""
    words = [f"%{word.lower()}%" for word in query.split()]
    if not words:
        return []
    text = func.lower(sections.c.title + " " + sections.c.body)
    rows = db.execute(
        select(*REF)
        .where(and_(*(text.like(word) for word in words)))
        .order_by(sections.c.document, sections.c.number)
    ).mappings()
    return [SectionRef(**row) for row in rows]


@router.get(
    "/api/instructions/{agent}",
    operation_id="get_instructions",
    response_class=PlainTextResponse,
)
def get_instructions(agent: AgentName, db: Db) -> str:
    """Get the instructions of the queue agent or the claim agent."""
    return setting(db, f"instructions_{agent}")
