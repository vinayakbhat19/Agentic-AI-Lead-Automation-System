"""Pydantic schemas for AI lead qualification extraction, validation, and results."""

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator

from backend.schemas.common import clean_optional_str

_NULL_PLACEHOLDERS = {
    "n/a",
    "na",
    "none",
    "null",
    "unknown",
    "not specified",
    "not provided",
    "unspecified",
    "-",
}


def _clean_ai_optional_str(value: Any) -> str | None:
    """Normalize blank or placeholder AI strings to None without inventing info."""
    cleaned = clean_optional_str(value)
    if cleaned is None:
        return None
    if cleaned.lower() in _NULL_PLACEHOLDERS:
        return None
    return cleaned


class ExtractedContactDetails(BaseModel):
    """Contact details extracted or confirmed during AI qualification."""

    name: str | None = None
    email: str | None = None
    phone: str | None = None

    @field_validator("name", "email", "phone", mode="before")
    @classmethod
    def normalize_fields(cls, value: Any) -> str | None:
        """Normalize empty or placeholder values to None."""
        return _clean_ai_optional_str(value)


class QualificationExtractionAIResponse(BaseModel):
    """Validated structured response expected from Gemini extraction."""

    is_valid_enquiry: bool = True
    rejection_reason: str | None = None
    requirement: str | None = None
    budget: str | None = None
    timeline: str | None = None
    decision_authority: str | None = None
    company: str | None = None
    location: str | None = None
    contact_details: ExtractedContactDetails = Field(
        default_factory=ExtractedContactDetails
    )
    summary: str

    @field_validator(
        "rejection_reason",
        "requirement",
        "budget",
        "timeline",
        "decision_authority",
        "company",
        "location",
        mode="before",
    )
    @classmethod
    def normalize_optional_fields(cls, value: Any) -> str | None:
        """Convert blank or placeholder strings to None."""
        return _clean_ai_optional_str(value)

    @field_validator("summary", mode="before")
    @classmethod
    def validate_summary(cls, value: Any) -> str:
        """Ensure the AI always produces a non-empty summary."""
        cleaned = clean_optional_str(value)
        if not cleaned:
            raise ValueError("Qualification summary must be a non-empty string.")
        return cleaned


class ClarifyingQuestionsAIResponse(BaseModel):
    """Validated clarifying questions response from Gemini (1 to 2 questions)."""

    questions: list[str]

    @field_validator("questions", mode="before")
    @classmethod
    def normalize_questions(cls, value: Any) -> list[str]:
        """Validate 1 to 2 non-empty clarifying questions."""
        if not isinstance(value, list):
            raise ValueError("'questions' must be a list of strings.")
        cleaned = [item for item in (clean_optional_str(q) for q in value) if item]
        if not cleaned or len(cleaned) > 2:
            raise ValueError("'questions' must contain 1 or 2 non-empty questions.")
        return cleaned


class QualificationResultRead(BaseModel):
    """Stored qualification record usable by API clients and scoring/routing workflows."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    lead_id: int
    status: str
    clarification_status: str
    requirement: str | None
    budget: str | None
    timeline: str | None
    decision_authority: str | None
    company: str | None
    location: str | None
    contact_details: ExtractedContactDetails
    summary: str | None
    missing_critical_fields: list[str]
    clarifying_questions: list[str]
    is_ready_for_scoring: bool
    attempts_used: int
    model_used: str | None
    score: int | None = None
    classification: str | None = None
    confidence: float | None = None
    scoring_explanation: str | None = None
    signal_breakdown: dict[str, Any] = Field(default_factory=dict)
    needs_human_review: bool = False
    routing_decision: str | None = None
    scored_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class QualificationRunResponse(BaseModel):
    """Response returned when triggering qualification for a lead."""

    status: str
    qualification: QualificationResultRead
