"""Shared Pydantic schemas and field validators for lead capture channels."""

from datetime import datetime
import re
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def clean_optional_str(value: Any) -> str | None:
    """Trim string values and collapse blank strings to None."""
    if value is None:
        return None
    text = str(value).strip()
    return text if text else None


class ContactDetails(BaseModel):
    """Reusable customer contact fields shared across lead capture sources."""

    full_name: str | None = Field(default=None, max_length=255)
    email: str | None = Field(default=None, max_length=255)
    phone: str | None = Field(default=None, max_length=64)
    company: str | None = Field(default=None, max_length=255)
    location: str | None = Field(default=None, max_length=255)

    @field_validator("full_name", "company", "location", mode="before")
    @classmethod
    def normalize_text_fields(cls, value: Any) -> str | None:
        """Trim whitespace and normalize blank strings to None."""
        return clean_optional_str(value)

    @field_validator("email", mode="before")
    @classmethod
    def validate_email(cls, value: Any) -> str | None:
        """Validate email syntax when an email address is provided."""
        cleaned = clean_optional_str(value)
        if cleaned is None:
            return None
        lowered = cleaned.lower()
        if not _EMAIL_RE.match(lowered):
            raise ValueError("Invalid email address format.")
        return lowered

    @field_validator("phone", mode="before")
    @classmethod
    def validate_phone(cls, value: Any) -> str | None:
        """Validate phone number contains at least 7 digits when provided."""
        cleaned = clean_optional_str(value)
        if cleaned is None:
            return None
        digits = re.sub(r"\D", "", cleaned)
        if len(digits) < 7:
            raise ValueError("Phone number must contain at least 7 digits.")
        return cleaned


class NormalizedLead(BaseModel):
    """Canonical source-agnostic lead structure for API consumers and AI workflows."""

    lead_id: int
    source: str
    channel: str
    name: str | None = None
    email: str | None = None
    phone: str | None = None
    company: str | None = None
    location: str | None = None
    message: str | None = None
    service_interest: str | None = None
    username: str | None = None
    external_user_id: str | None = None
    status: str = "new"
    is_contact_complete: bool = False
    missing_fields: list[str] = Field(default_factory=list)
    source_details: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime
    updated_at: datetime

    @classmethod
    def from_lead(cls, lead: Any) -> "NormalizedLead":
        """Build a NormalizedLead from a Lead ORM instance without inventing fields."""
        return cls(
            lead_id=lead.id,
            source=lead.source,
            channel=lead.channel,
            name=lead.full_name,
            email=lead.email,
            phone=lead.phone,
            company=lead.company,
            location=lead.location,
            message=lead.latest_message,
            service_interest=lead.service_interest,
            username=lead.username,
            external_user_id=lead.external_user_id,
            status=lead.status,
            is_contact_complete=lead.is_contact_complete,
            missing_fields=list(lead.missing_fields or []),
            source_details=dict(lead.source_metadata or {}),
            created_at=lead.created_at,
            updated_at=lead.updated_at,
        )


class LeadSummary(BaseModel):
    """Serialized view of a captured lead ORM record."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    source: str
    channel: str
    external_user_id: str | None
    username: str | None
    full_name: str | None
    email: str | None
    phone: str | None
    company: str | None = None
    location: str | None = None
    service_interest: str | None = None
    latest_message: str | None
    source_metadata: dict[str, Any] = Field(default_factory=dict)
    status: str
    is_contact_complete: bool
    missing_fields: list[str]
    is_opted_out: bool = False
    opted_out_at: datetime | None = None
    opt_out_reason: str | None = None
    requires_human_review: bool = False
    handover_category: str | None = None
    handover_reason: str | None = None
    handover_priority: str | None = None
    review_status: str | None = None
    assigned_reviewer: str | None = None
    review_outcome: str | None = None
    handover_at: datetime | None = None
    reviewed_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class IncomingEventRead(BaseModel):
    """Serialized view of a recorded incoming channel event."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    lead_id: int | None
    source: str
    event_type: str
    external_event_id: str | None
    message_text: str | None
    contact_snapshot: dict[str, Any]
    event_metadata: dict[str, Any]
    received_at: datetime


class CapturedEventResult(BaseModel):
    """Result summary for one processed lead capture event."""

    event_id: int
    lead_id: int
    event_type: str
    duplicate: bool = False
    is_contact_complete: bool
    missing_fields: list[str]
    lead: LeadSummary
    normalized_lead: NormalizedLead
