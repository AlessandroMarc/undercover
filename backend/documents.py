"""The policy wording and the claims manual by section, and the agents' instructions."""

from fastapi import APIRouter, HTTPException
from fastapi.responses import PlainTextResponse

from backend.common import Db, setting
from backend.models import AgentName, DocumentName, Section, SectionRef

router = APIRouter()


@router.get("/api/documents/{document}/sections", operation_id="list_sections")
def list_sections(document: DocumentName, db: Db) -> list[SectionRef]:
    """List the numbered sections of a document, as numbers and titles."""
    rows = db.execute(
        "SELECT document, number, title FROM sections WHERE document = ?"
        " ORDER BY number",
        (document,),
    ).fetchall()
    return [SectionRef(**row) for row in rows]


@router.get("/api/documents/{document}/sections/{number}", operation_id="get_section")
def get_section(document: DocumentName, number: int, db: Db) -> Section:
    """Get the text of one numbered section of a document."""
    row = db.execute(
        "SELECT document, number, title, body AS text FROM sections"
        " WHERE document = ? AND number = ?",
        (document, number),
    ).fetchone()
    if row is None:
        raise HTTPException(404, f"{document} has no section {number}")
    return Section(**row)


@router.get("/api/sections", operation_id="search_sections")
def search_sections(query: str, db: Db) -> list[SectionRef]:
    """Find the sections of both documents that contain every word of the query."""
    words = [f"%{word.lower()}%" for word in query.split()]
    if not words:
        return []
    rows = db.execute(
        "SELECT document, number, title FROM sections WHERE "  # noqa: S608
        + " AND ".join(["lower(title || ' ' || body) LIKE ?"] * len(words))
        + " ORDER BY document, number",
        words,
    ).fetchall()
    return [SectionRef(**row) for row in rows]


@router.get(
    "/api/instructions/{agent}",
    operation_id="get_instructions",
    response_class=PlainTextResponse,
)
def get_instructions(agent: AgentName, db: Db) -> str:
    """Get the instructions of the queue agent or the claim agent."""
    return setting(db, f"instructions_{agent}")
