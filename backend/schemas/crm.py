"""CRM schemas for lead updates, qualification views, and full lead history."""

from typing import Any

from pydantic import BaseModel, Field, field_validator

from backend.schemas.common import (
    ContactDetails,
    IncomingEventRead,
    LeadSummary,
    NormalizedLead,
    clean_optional_str,
)
from backend.schemas.follow_up import FollowUpMessageRead
from backend.schemas.qualification import QualificationResultRead


class LeadUpdatePayload(ContactDetails):
    """Partial CRM update payload; null or blank values never overwrite existing data."""

    service_interest: str | None = None
    latest_message: str | None = None
    status: str | None = None

    @field_validator("service_interest", "latest_message", "status", mode="before")
    @classmethod
    def normalize_optional_fields(cls, value: Any) -> str | None:
        """Trim whitespace and normalize blank strings to None."""
        return clean_optional_str(value)


class LeadWithQualification(BaseModel):
    """Lead summary paired with its latest AI qualification and clarifying questions."""

    lead: LeadSummary
    normalized_lead: NormalizedLead
    latest_qualification: QualificationResultRead | None = None
    clarifying_questions: list[str] = Field(default_factory=list)
    event_count: int = 0
    qualification_count: int = 0


class LeadHistoryResponse(BaseModel):
    """Complete CRM history for a lead across capture events and qualifications."""

    lead: LeadSummary
    normalized_lead: NormalizedLead
    latest_qualification: QualificationResultRead | None = None
    clarifying_questions: list[str] = Field(default_factory=list)
    events: list[IncomingEventRead] = Field(default_factory=list)
    qualifications: list[QualificationResultRead] = Field(default_factory=list)
    follow_ups: list[FollowUpMessageRead] = Field(default_factory=list)
