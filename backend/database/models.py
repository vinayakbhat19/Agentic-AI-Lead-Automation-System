"""SQLAlchemy ORM models for captured leads and incoming webhook events."""

from datetime import datetime, timezone

from sqlalchemy import Boolean, DateTime, Float, ForeignKey, Integer, JSON, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from backend.database.base import Base


def _utc_now() -> datetime:
    """Return current timezone-aware UTC timestamp."""
    return datetime.now(timezone.utc)


class Lead(Base):
    """Represents a prospective lead captured from external channels."""

    __tablename__ = "leads"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    source: Mapped[str] = mapped_column(String(50), default="instagram", index=True)
    channel: Mapped[str] = mapped_column(String(50), nullable=False)

    external_user_id: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)
    username: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)
    full_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    email: Mapped[str | None] = mapped_column(String(255), nullable=True, index=True)
    phone: Mapped[str | None] = mapped_column(String(64), nullable=True)
    company: Mapped[str | None] = mapped_column(String(255), nullable=True)
    location: Mapped[str | None] = mapped_column(String(255), nullable=True)
    service_interest: Mapped[str | None] = mapped_column(String(255), nullable=True)

    latest_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    source_metadata: Mapped[dict] = mapped_column(JSON, default=dict)
    status: Mapped[str] = mapped_column(String(50), default="new", index=True)

    is_contact_complete: Mapped[bool] = mapped_column(Boolean, default=False)
    missing_fields: Mapped[list[str]] = mapped_column(JSON, default=list)

    is_opted_out: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    opted_out_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    opt_out_reason: Mapped[str | None] = mapped_column(String(255), nullable=True)

    # Human handover & review controls
    requires_human_review: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    handover_category: Mapped[str | None] = mapped_column(String(50), nullable=True, index=True)
    handover_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    handover_priority: Mapped[str | None] = mapped_column(String(20), nullable=True, index=True)
    review_status: Mapped[str | None] = mapped_column(String(30), nullable=True, index=True)
    assigned_reviewer: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)
    review_outcome: Mapped[str | None] = mapped_column(Text, nullable=True)
    handover_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=_utc_now,
        onupdate=_utc_now,
    )

    events: Mapped[list["IncomingEvent"]] = relationship(
        "IncomingEvent",
        back_populates="lead",
        cascade="all, delete-orphan",
        order_by="IncomingEvent.received_at",
    )
    qualifications: Mapped[list["LeadQualification"]] = relationship(
        "LeadQualification",
        back_populates="lead",
        cascade="all, delete-orphan",
        order_by="LeadQualification.created_at",
    )
    follow_ups: Mapped[list["FollowUpMessage"]] = relationship(
        "FollowUpMessage",
        back_populates="lead",
        cascade="all, delete-orphan",
        order_by="FollowUpMessage.created_at",
    )


class IncomingEvent(Base):
    """Audit log of raw and normalized incoming channel webhook events."""

    __tablename__ = "incoming_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    lead_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("leads.id"),
        nullable=True,
        index=True,
    )
    source: Mapped[str] = mapped_column(String(50), default="instagram", index=True)
    event_type: Mapped[str] = mapped_column(String(50), nullable=False, index=True)
    external_event_id: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)
    payload_hash: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)

    message_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    contact_snapshot: Mapped[dict] = mapped_column(JSON, default=dict)
    event_metadata: Mapped[dict] = mapped_column(JSON, default=dict)
    raw_payload: Mapped[dict] = mapped_column(JSON, nullable=False)

    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now)

    lead: Mapped[Lead | None] = relationship("Lead", back_populates="events")


class LeadQualification(Base):
    """Structured AI qualification output and clarifying questions for a lead."""

    __tablename__ = "lead_qualifications"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    lead_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("leads.id"),
        nullable=False,
        index=True,
    )
    status: Mapped[str] = mapped_column(String(50), nullable=False, index=True)
    clarification_status: Mapped[str] = mapped_column(String(50), nullable=False, index=True)

    requirement: Mapped[str | None] = mapped_column(Text, nullable=True)
    budget: Mapped[str | None] = mapped_column(String(255), nullable=True)
    timeline: Mapped[str | None] = mapped_column(String(255), nullable=True)
    decision_authority: Mapped[str | None] = mapped_column(String(255), nullable=True)
    company: Mapped[str | None] = mapped_column(String(255), nullable=True)
    location: Mapped[str | None] = mapped_column(String(255), nullable=True)
    contact_details: Mapped[dict] = mapped_column(JSON, default=dict)
    summary: Mapped[str | None] = mapped_column(Text, nullable=True)

    missing_critical_fields: Mapped[list[str]] = mapped_column(JSON, default=list)
    clarifying_questions: Mapped[list[str]] = mapped_column(JSON, default=list)
    is_ready_for_scoring: Mapped[bool] = mapped_column(Boolean, default=True)

    raw_ai_output: Mapped[dict] = mapped_column(JSON, default=dict)
    input_hash: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    attempts_used: Mapped[int] = mapped_column(Integer, default=1)
    model_used: Mapped[str | None] = mapped_column(String(100), nullable=True)

    # Lead scoring & decision engine outputs
    score: Mapped[int | None] = mapped_column(Integer, nullable=True)
    classification: Mapped[str | None] = mapped_column(String(20), nullable=True, index=True)
    confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    scoring_explanation: Mapped[str | None] = mapped_column(Text, nullable=True)
    signal_breakdown: Mapped[dict] = mapped_column(JSON, default=dict)
    needs_human_review: Mapped[bool] = mapped_column(Boolean, default=False)
    routing_decision: Mapped[str | None] = mapped_column(String(50), nullable=True, index=True)
    scored_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=_utc_now,
        onupdate=_utc_now,
    )

    lead: Mapped[Lead] = relationship("Lead", back_populates="qualifications")


class FollowUpMessage(Base):
    """Persisted follow-up messages, booking invites, delivery status, and safety audit."""

    __tablename__ = "follow_up_messages"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    lead_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("leads.id"),
        nullable=False,
        index=True,
    )
    qualification_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("lead_qualifications.id"),
        nullable=True,
        index=True,
    )

    classification: Mapped[str] = mapped_column(String(20), nullable=False, index=True)
    routing_decision: Mapped[str] = mapped_column(String(50), nullable=False)
    action_type: Mapped[str] = mapped_column(String(50), nullable=False, index=True)
    template_id: Mapped[str] = mapped_column(String(64), nullable=False)
    channel: Mapped[str] = mapped_column(String(50), nullable=False)

    subject: Mapped[str | None] = mapped_column(String(255), nullable=True)
    message_body: Mapped[str | None] = mapped_column(Text, nullable=True)
    clarifying_questions_included: Mapped[list[str]] = mapped_column(JSON, default=list)

    meeting_platform: Mapped[str | None] = mapped_column(String(30), nullable=True)
    booking_url: Mapped[str | None] = mapped_column(String(512), nullable=True)
    booking_status: Mapped[str] = mapped_column(String(50), default="not_applicable")
    booking_confirmed: Mapped[bool] = mapped_column(Boolean, default=False)

    delivery_status: Mapped[str] = mapped_column(String(50), nullable=False, index=True)
    idempotency_key: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    safety_checks: Mapped[dict] = mapped_column(JSON, default=dict)

    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now)

    lead: Mapped[Lead] = relationship("Lead", back_populates="follow_ups")
    qualification: Mapped[LeadQualification | None] = relationship("LeadQualification")
