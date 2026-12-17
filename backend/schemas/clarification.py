"""Pydantic schemas for clarification approval, simulated sending, and customer reply requalification."""

import re

from pydantic import BaseModel, Field, field_validator

from backend.schemas.common import LeadSummary, clean_optional_str
from backend.schemas.follow_up import FollowUpMessageRead
from backend.schemas.qualification import QualificationResultRead
from backend.schemas.scoring import LeadScoreRead


class ClarificationApproveRequest(BaseModel):
    """Operator approval before simulating outbound clarification questions."""

    approved_by: str | None = Field(default=None, max_length=120)
    edited_questions: list[str] | None = None

    @field_validator("approved_by", mode="before")
    @classmethod
    def clean_approved_by(cls, value: str | None) -> str | None:
        return clean_optional_str(value)

    @field_validator("edited_questions", mode="before")
    @classmethod
    def validate_edited_questions(cls, value: list[str] | None) -> list[str] | None:
        if value is None:
            return None
        cleaned = [item for item in (clean_optional_str(q) for q in value) if item]
        if not cleaned or len(cleaned) > 2:
            raise ValueError("edited_questions must contain 1 or 2 non-empty questions.")
        return cleaned


class ClarificationSendRequest(BaseModel):
    """Simulated outbound clarification dispatch options."""

    channel: str | None = Field(default=None, max_length=50)

    @field_validator("channel", mode="before")
    @classmethod
    def clean_channel(cls, value: str | None) -> str | None:
        return clean_optional_str(value)


class ClarificationSendResponse(BaseModel):
    """Result returned when simulated clarification is sent."""

    status: str
    qualification: QualificationResultRead
    message: FollowUpMessageRead


class ClarificationResponseRequest(BaseModel):
    """Simulated customer reply providing missing details for requalification."""

    customer_response: str = Field(..., min_length=1, max_length=8000)
    full_name: str | None = Field(default=None, max_length=255)
    email: str | None = Field(default=None, max_length=255)
    phone: str | None = Field(default=None, max_length=50)
    company: str | None = Field(default=None, max_length=255)
    location: str | None = Field(default=None, max_length=255)

    @field_validator("customer_response", mode="before")
    @classmethod
    def clean_response(cls, value: str) -> str:
        cleaned = clean_optional_str(value)
        if not cleaned:
            raise ValueError("customer_response cannot be blank.")
        return cleaned

    @field_validator("full_name", "email", "company", "location", mode="before")
    @classmethod
    def clean_optional_fields(cls, value: str | None) -> str | None:
        return clean_optional_str(value)

    @field_validator("phone", mode="before")
    @classmethod
    def validate_phone(cls, value: str | None) -> str | None:
        cleaned = clean_optional_str(value)
        if cleaned is None:
            return None
        digits = re.sub(r"\D", "", cleaned)
        if len(digits) < 7:
            raise ValueError("Phone number must contain at least 7 digits.")
        return cleaned


class ClarificationResponseResult(BaseModel):
    """Complete requalification + rescoring outcome with before/after comparison."""

    status: str
    event_id: int
    lead: LeadSummary
    previous_qualification: QualificationResultRead | None = None
    updated_qualification: QualificationResultRead
    updated_score: LeadScoreRead | None = None
    previous_score: int | None = None
    previous_classification: str | None = None
    previous_routing: str | None = None
    new_score: int | None = None
    new_classification: str | None = None
    new_routing: str | None = None
    score_delta: int | None = None
