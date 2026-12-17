"""Automated follow-up, simulated delivery, booking invite, and opt-out service."""

from datetime import datetime, timezone
import hashlib
import json
import re
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.agents.base import AIOutputValidationError
from backend.agents.follow_up_agent import FollowUpAgent
from backend.agents.gemini_client import (
    GeminiAPIError,
    GeminiConfigurationError,
    GeminiTimeoutError,
)
from backend.config import settings
from backend.services.integrations import dispatch_outbound_message
from backend.database import commit_or_rollback
from backend.database.models import FollowUpMessage, Lead, LeadQualification
from backend.prompts import (
    APPROVED_TEMPLATES,
    OPT_OUT_FOOTER,
    render_approved_follow_up,
)
from backend.schemas.follow_up import (
    FollowUpMessageRead,
    FollowUpRequest,
    LeadOptOutResponse,
)
from backend.services.exceptions import LeadNotFoundError, LeadOptedOutError
from backend.services.handover import (
    BLOCKING_REVIEW_STATUSES,
    detect_handover_triggers,
    flag_lead_for_human_review,
)
from backend.services.scoring import LeadNotQualifiedError

_PRICE_RE = re.compile(
    r"([$€£₹]\s*\d[\d,]*(?:\.\d+)?|\b\d+(?:,\d{3})*\s*(?:usd|eur|inr|dollars?)\b|\b(?:discount|free\s+trial|%\s*off)\b)",
    re.IGNORECASE,
)
_PROMISE_RE = re.compile(
    r"\b(?:guarantee[ds]?|100%|money[- ]back|zero[- ]risk|promise[ds]?|sla)\b",
    re.IGNORECASE,
)
_AVAILABILITY_RE = re.compile(
    r"(?:\b(?:confirmed\s+for|booked\s+for|meeting\s+is\s+set|calendar\s+invite\s+sent|available\s+on\s+(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday))\b|\bat\s+\d{1,2}(?::\d{2})?\s*(?:am|pm)\b)",
    re.IGNORECASE,
)


class LeadUnderHumanReviewError(RuntimeError):
    """Raised when follow-up is blocked while a lead is pending/handled under human review."""


class LeadNotScoredError(RuntimeError):
    """Raised when follow-up is requested before scoring and routing."""


class BookingIntegrationUnavailableError(RuntimeError):
    """Raised when confirming a booking is requested without a live calendar integration."""


def _resolve_delivery_channel(lead: Lead, requested_channel: str | None) -> str:
    """Choose an appropriate simulated outreach channel from available lead details."""
    if requested_channel:
        return requested_channel
    if lead.email:
        return "email"
    if lead.source == "instagram":
        return "instagram_dm"
    if lead.phone:
        return "sms"
    return lead.source


def _resolve_booking_url(meeting_platform: str) -> str | None:
    """Return configured external scheduling link if available; never invent one."""
    if meeting_platform == "microsoft_teams":
        url = settings.microsoft_teams_booking_url.strip()
        return url or None
    url = settings.google_meet_booking_url.strip()
    return url or None


def _compute_follow_up_idempotency_key(
    *,
    lead_id: int,
    qualification_id: int,
    action_type: str,
    meeting_platform: str | None,
) -> str:
    """Fingerprint a follow-up action so repeated triggers do not send twice."""
    payload = {
        "lead_id": lead_id,
        "qualification_id": qualification_id,
        "action_type": action_type,
        "meeting_platform": meeting_platform,
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def validate_follow_up_safety(
    *,
    message_body: str,
    lead: Lead,
    qualification: LeadQualification,
    required_questions: list[str],
) -> list[str]:
    """Return safety violation descriptions if message invents claims or drops questions."""
    violations: list[str] = []
    source_context = " ".join(
        part
        for part in (
            lead.latest_message,
            qualification.requirement,
            qualification.budget,
        )
        if part
    ).lower()

    for match in _PRICE_RE.findall(message_body):
        if match.lower() not in source_context:
            violations.append(f"Invented price/offer reference detected: {match!r}")

    for match in _PROMISE_RE.findall(message_body):
        if match.lower() not in source_context:
            violations.append(f"Invented promise/guarantee detected: {match!r}")

    for match in _AVAILABILITY_RE.findall(message_body):
        violations.append(f"Invented meeting availability/confirmation detected: {match!r}")

    lower_body = message_body.lower()
    for question in required_questions:
        if question.lower() not in lower_body:
            violations.append(f"Missing required clarifying question: {question!r}")

    return violations


def opt_out_lead(
    db: Session,
    lead_id: int,
    *,
    reason: str | None = None,
) -> LeadOptOutResponse:
    """Mark a lead as opted out of follow-up communications."""
    lead = db.get(Lead, lead_id)
    if lead is None:
        raise LeadNotFoundError(f"Lead {lead_id} not found.")

    if not lead.is_opted_out:
        lead.is_opted_out = True
        lead.opted_out_at = datetime.now(timezone.utc)
        lead.status = "opted_out"
    if reason:
        lead.opt_out_reason = reason

    commit_or_rollback(db)
    db.refresh(lead)
    return LeadOptOutResponse(
        status="ok",
        lead_id=lead.id,
        is_opted_out=lead.is_opted_out,
        opted_out_at=lead.opted_out_at or datetime.now(timezone.utc),
        opt_out_reason=lead.opt_out_reason,
    )


def execute_follow_up(
    db: Session,
    lead_id: int,
    request: FollowUpRequest | None = None,
    *,
    agent: FollowUpAgent | None = None,
) -> tuple[FollowUpMessageRead, bool]:
    """Generate, validate, and record a simulated follow-up based on lead scoring."""
    req = request or FollowUpRequest()
    lead = db.get(Lead, lead_id)
    if lead is None:
        raise LeadNotFoundError(f"Lead {lead_id} not found.")

    if lead.is_opted_out:
        raise LeadOptedOutError(
            f"Lead {lead_id} has opted out of communications; follow-up blocked."
        )

    if lead.review_status not in ("cleared", *BLOCKING_REVIEW_STATUSES):
        trigger = detect_handover_triggers(lead.latest_message)
        if trigger is not None:
            category, reason, priority = trigger
            flag_lead_for_human_review(
                lead,
                category=category,
                reason=reason,
                priority=priority,
            )
            db.commit()
            raise LeadUnderHumanReviewError(
                f"Lead {lead_id} is under human review ({reason}) and cannot receive automated follow-ups."
            )

    if lead.requires_human_review or lead.review_status in BLOCKING_REVIEW_STATUSES:
        reason_detail = lead.handover_reason or "pending reviewer clearance"
        raise LeadUnderHumanReviewError(
            f"Lead {lead_id} is under human review ({reason_detail}) and cannot receive automated follow-ups until cleared."
        )

    qualification = db.scalar(
        select(LeadQualification)
        .where(LeadQualification.lead_id == lead_id)
        .order_by(LeadQualification.created_at.desc(), LeadQualification.id.desc())
        .limit(1)
    )
    if qualification is None:
        raise LeadNotQualifiedError(
            f"Lead {lead_id} has not been qualified yet. Run qualification first."
        )
    if qualification.scored_at is None or qualification.classification is None:
        raise LeadNotScoredError(
            f"Lead {lead_id} has not been scored yet. Run scoring before follow-up."
        )

    if req.confirm_booking and not settings.booking_integration_enabled:
        raise BookingIntegrationUnavailableError(
            "Cannot confirm meeting booking without an active Google Meet or Microsoft Teams booking integration."
        )

    classification = qualification.classification
    routing_decision = qualification.routing_decision or "human_review"

    meeting_platform: str | None = None
    booking_url: str | None = None
    booking_status = "not_applicable"
    if classification == "Hot":
        meeting_platform = req.meeting_platform or settings.default_meeting_platform
        booking_url = _resolve_booking_url(meeting_platform)
        booking_status = "booking_link_shared" if booking_url else "pending_external_booking"

    template_id, action_type, subject, message_body, questions_included = render_approved_follow_up(
        lead=lead,
        qualification=qualification,
        classification=classification,
        meeting_platform=meeting_platform or settings.default_meeting_platform,
        booking_url=booking_url,
        cold_action=req.cold_action,
    )

    idempotency_key = _compute_follow_up_idempotency_key(
        lead_id=lead.id,
        qualification_id=qualification.id,
        action_type=action_type,
        meeting_platform=meeting_platform,
    )
    existing = db.scalar(
        select(FollowUpMessage).where(
            FollowUpMessage.lead_id == lead.id,
            FollowUpMessage.idempotency_key == idempotency_key,
            FollowUpMessage.delivery_status.in_(("simulated_sent", "parked")),
        )
    )
    if existing is not None:
        return FollowUpMessageRead.model_validate(existing), True

    safety_checks: dict[str, Any] = {
        "template_id": template_id,
        "approved_template": template_id in APPROVED_TEMPLATES,
        "ai_personalized": False,
        "fallback_to_approved_template": False,
        "violations_blocked": [],
        "passed": True,
    }

    if req.use_ai and action_type != "parked" and message_body is not None:
        try:
            resolved_agent = agent or FollowUpAgent()
            ai_result = resolved_agent.personalize_follow_up(
                lead=lead,
                qualification=qualification,
                classification=classification,
                template_id=template_id,
                draft_subject=subject,
                draft_body=message_body,
                questions=questions_included,
                meeting_platform=meeting_platform,
            )
            candidate_body = ai_result.message_body
            if OPT_OUT_FOOTER.lower() not in candidate_body.lower():
                candidate_body = f"{candidate_body}\n\n{OPT_OUT_FOOTER}"

            violations = validate_follow_up_safety(
                message_body=candidate_body,
                lead=lead,
                qualification=qualification,
                required_questions=questions_included,
            )
            if violations:
                safety_checks["fallback_to_approved_template"] = True
                safety_checks["violations_blocked"] = violations
            else:
                subject = ai_result.subject[:255]
                message_body = candidate_body
                safety_checks["ai_personalized"] = True
        except (
            AIOutputValidationError,
            GeminiConfigurationError,
            GeminiTimeoutError,
            GeminiAPIError,
        ) as exc:
            safety_checks["fallback_to_approved_template"] = True
            safety_checks["violations_blocked"] = [str(exc)]

    now = datetime.now(timezone.utc)
    if action_type == "parked":
        delivery_status = "parked"
        sent_at = None
        lead.status = "parked"
    else:
        delivery_channel = _resolve_delivery_channel(lead, req.channel)
        delivery = dispatch_outbound_message(
            channel=delivery_channel,
            to_email=lead.email,
            instagram_user_id=lead.external_user_id,
            subject=subject,
            body=message_body,
        )
        delivery_status = delivery.delivery_status
        safety_checks["delivery_provider"] = delivery.provider
        sent_at = now
        if not qualification.needs_human_review:
            lead.status = "follow_up_sent"

    record = FollowUpMessage(
        lead_id=lead.id,
        qualification_id=qualification.id,
        classification=classification,
        routing_decision=routing_decision,
        action_type=action_type,
        template_id=template_id,
        channel=_resolve_delivery_channel(lead, req.channel),
        subject=subject,
        message_body=message_body,
        clarifying_questions_included=questions_included,
        meeting_platform=meeting_platform,
        booking_url=booking_url,
        booking_status=booking_status,
        booking_confirmed=False,
        delivery_status=delivery_status,
        idempotency_key=idempotency_key,
        safety_checks=safety_checks,
        sent_at=sent_at,
    )
    db.add(record)
    commit_or_rollback(db)
    db.refresh(record)

    return FollowUpMessageRead.model_validate(record), False


def list_follow_ups(
    db: Session,
    *,
    lead_id: int | None = None,
    delivery_status: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> list[FollowUpMessageRead]:
    """List persisted follow-up messages ordered newest-first."""
    stmt = select(FollowUpMessage)
    if lead_id is not None:
        stmt = stmt.where(FollowUpMessage.lead_id == lead_id)
    if delivery_status:
        stmt = stmt.where(FollowUpMessage.delivery_status == delivery_status)
    stmt = (
        stmt.order_by(FollowUpMessage.created_at.desc(), FollowUpMessage.id.desc())
        .offset(offset)
        .limit(limit)
    )
    return [FollowUpMessageRead.model_validate(item) for item in db.scalars(stmt).all()]
