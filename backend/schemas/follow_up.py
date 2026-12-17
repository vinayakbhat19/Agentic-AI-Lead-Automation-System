"""Pydantic schemas for automated follow-ups, booking invites, and opt-outs."""

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from backend.schemas.common import clean_optional_str

MeetingPlatform = Literal["google_meet", "microsoft_teams"]
ColdAction = Literal["nurture", "park"]


class FollowUpRequest(BaseModel):
    """Request options for generating and sending a simulated follow-up."""

    meeting_platform: MeetingPlatform | None = None
    cold_action: ColdAction = "nurture"
    channel: str | None = None
    use_ai: bool = False
    confirm_booking: bool = False

    @field_validator("channel", mode="before")
    @classmethod
    def normalize_channel(cls, value: Any) -> str | None:
        """Trim whitespace and normalize blank channel names to None."""
        return clean_optional_str(value)


class FollowUpAIResponse(BaseModel):
    """Validated AI-personalized follow-up message output."""

    subject: str
    message_body: str

    @field_validator("subject", "message_body", mode="before")
    @classmethod
    def require_non_empty(cls, value: Any) -> str:
        """Ensure AI follow-up output includes non-empty subject and body."""
        cleaned = clean_optional_str(value)
        if not cleaned:
            raise ValueError("Follow-up subject and message_body must be non-empty.")
        return cleaned


class FollowUpMessageRead(BaseModel):
    """Serialized follow-up message and booking status record."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    lead_id: int
    qualification_id: int | None
    classification: str
    routing_decision: str
    action_type: str
    template_id: str
    channel: str
    subject: str | None
    message_body: str | None
    clarifying_questions_included: list[str]
    meeting_platform: str | None
    booking_url: str | None
    booking_status: str
    booking_confirmed: bool
    delivery_status: str
    safety_checks: dict[str, Any] = Field(default_factory=dict)
    sent_at: datetime | None
    created_at: datetime


class FollowUpExecutionResponse(BaseModel):
    """API response returned after triggering a follow-up action."""

    status: str
    duplicate: bool = False
    follow_up: FollowUpMessageRead


class LeadOptOutRequest(BaseModel):
    """Payload to opt a lead out of automated follow-up communications."""

    reason: str | None = None

    @field_validator("reason", mode="before")
    @classmethod
    def normalize_reason(cls, value: Any) -> str | None:
        """Trim whitespace and normalize blank reasons to None."""
        return clean_optional_str(value)


class LeadOptOutResponse(BaseModel):
    """API response confirming a lead opt-out update."""

    status: str
    lead_id: int
    is_opted_out: bool
    opted_out_at: datetime
    opt_out_reason: str | None = None
