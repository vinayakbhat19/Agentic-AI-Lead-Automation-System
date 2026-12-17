"""Pydantic schemas for human handover, reviewer assignment, and review outcomes."""

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, field_validator

from backend.schemas.common import clean_optional_str

HandoverPriority = Literal["urgent", "high", "normal"]
ReviewStatus = Literal[
    "pending_review",
    "in_review",
    "cleared",
    "resolved_manually",
    "escalated",
]


class HumanReviewRead(BaseModel):
    """Serialized human handover and review state for a lead."""

    model_config = ConfigDict(from_attributes=True)

    lead_id: int
    source: str
    full_name: str | None = None
    email: str | None = None
    username: str | None = None
    status: str
    requires_human_review: bool
    handover_category: str | None = None
    handover_reason: str | None = None
    handover_priority: str | None = None
    review_status: str | None = None
    assigned_reviewer: str | None = None
    review_outcome: str | None = None
    handover_at: datetime | None = None
    reviewed_at: datetime | None = None

    @classmethod
    def from_lead(cls, lead: Any) -> "HumanReviewRead":
        """Map a Lead ORM record to HumanReviewRead."""
        return cls(
            lead_id=lead.id,
            source=lead.source,
            full_name=lead.full_name,
            email=lead.email,
            username=lead.username,
            status=lead.status,
            requires_human_review=lead.requires_human_review,
            handover_category=lead.handover_category,
            handover_reason=lead.handover_reason,
            handover_priority=lead.handover_priority,
            review_status=lead.review_status,
            assigned_reviewer=lead.assigned_reviewer,
            review_outcome=lead.review_outcome,
            handover_at=lead.handover_at,
            reviewed_at=lead.reviewed_at,
        )


class AssignReviewerRequest(BaseModel):
    """Payload to assign a human reviewer to a flagged lead."""

    reviewer: str

    @field_validator("reviewer", mode="before")
    @classmethod
    def validate_reviewer(cls, value: Any) -> str:
        """Ensure reviewer name or identifier is non-empty."""
        cleaned = clean_optional_str(value)
        if not cleaned:
            raise ValueError("reviewer must be a non-empty string.")
        return cleaned


class ReviewUpdateRequest(BaseModel):
    """Payload to update review status, priority, reviewer, and outcome."""

    review_status: ReviewStatus
    assigned_reviewer: str | None = None
    review_outcome: str | None = None
    handover_priority: HandoverPriority | None = None

    @field_validator("assigned_reviewer", "review_outcome", mode="before")
    @classmethod
    def normalize_optional_fields(cls, value: Any) -> str | None:
        """Trim whitespace and collapse blank strings to None."""
        return clean_optional_str(value)


class ManualHandoverRequest(BaseModel):
    """Optional payload to manually flag a lead for human review."""

    reason: str
    category: str = "manual_escalation"
    priority: HandoverPriority = "high"

    @field_validator("reason", "category", mode="before")
    @classmethod
    def require_non_empty(cls, value: Any) -> str:
        """Ensure reason and category are non-empty."""
        cleaned = clean_optional_str(value)
        if not cleaned:
            raise ValueError("Handover reason and category must be non-empty.")
        return cleaned
