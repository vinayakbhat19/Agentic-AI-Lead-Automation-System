"""Service workflow for approving, simulating, and processing AI clarification replies."""

from datetime import datetime, timezone
import hashlib
import json

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.agents.qualification_agent import QualificationAgent
from backend.database import commit_or_rollback
from backend.database.models import FollowUpMessage, IncomingEvent, Lead, LeadQualification
from backend.prompts import OPT_OUT_FOOTER
from backend.schemas.clarification import (
    ClarificationApproveRequest,
    ClarificationResponseRequest,
    ClarificationResponseResult,
    ClarificationSendRequest,
)
from backend.schemas.common import ContactDetails, LeadSummary
from backend.schemas.follow_up import FollowUpMessageRead
from backend.schemas.qualification import QualificationResultRead
from backend.schemas.scoring import LeadScoreRead
from backend.services.exceptions import LeadNotFoundError, LeadOptedOutError
from backend.services.follow_up import LeadUnderHumanReviewError, _resolve_delivery_channel
from backend.services.integrations import dispatch_outbound_message
from backend.services.handover import (
    detect_handover_triggers,
    flag_lead_for_human_review,
)
from backend.services.lead_capture import apply_lead_field_updates, detect_opt_out_phrase
from backend.services.qualification import qualify_lead
from backend.services.scoring import LeadNotQualifiedError, score_lead

_SENSITIVE_HANDOVER_CATEGORIES = {
    "legal_threat",
    "abusive_message",
    "sensitive_complaint",
    "prompt_injection",
    "human_requested",
    "manual_handover",
    "manual_assignment",
}
_CLARIFICATION_ONLY_CATEGORIES = {"incomplete_qualification", "low_confidence"}


class ClarificationNotNeededError(RuntimeError):
    """Raised when no clarifying questions exist for the lead."""


class ClarificationNotApprovedError(RuntimeError):
    """Raised when attempting to send clarifications prior to explicit approval."""


def _get_latest_qual_orm(db: Session, lead_id: int) -> LeadQualification | None:
    return db.scalar(
        select(LeadQualification)
        .where(LeadQualification.lead_id == lead_id)
        .order_by(LeadQualification.created_at.desc(), LeadQualification.id.desc())
        .limit(1)
    )


def _assert_clarification_send_allowed(db: Session, lead: Lead) -> None:
    """Enforce opt-out and sensitive/manual-resolution safety guards."""
    if lead.is_opted_out:
        raise LeadOptedOutError(
            f"Lead {lead.id} has opted out of communications; clarification actions are blocked."
        )

    if lead.review_status == "resolved_manually":
        raise LeadUnderHumanReviewError(
            f"Lead {lead.id} is marked 'resolved_manually'; automated/simulated clarification is blocked unless cleared."
        )

    if lead.review_status not in ("cleared",):
        trigger = detect_handover_triggers(lead.latest_message)
        if trigger is not None:
            category, reason, priority = trigger
            flag_lead_for_human_review(
                lead,
                category=category,
                reason=reason,
                priority=priority,
            )
            commit_or_rollback(db)
            raise LeadUnderHumanReviewError(
                f"Lead {lead.id} has a safety/human-review restriction ({reason}); cannot send clarifications."
            )

    if lead.requires_human_review and lead.handover_category in _SENSITIVE_HANDOVER_CATEGORIES:
        reason = lead.handover_reason or lead.handover_category or "sensitive human review"
        raise LeadUnderHumanReviewError(
            f"Lead {lead.id} is blocked under sensitive human review ({reason}) until cleared."
        )


def approve_clarification(
    db: Session,
    lead_id: int,
    request: ClarificationApproveRequest | None = None,
) -> QualificationResultRead:
    """Approve Gemini's generated clarifying questions before simulated sending."""
    lead = db.get(Lead, lead_id)
    if lead is None:
        raise LeadNotFoundError(f"Lead {lead_id} not found.")

    _assert_clarification_send_allowed(db, lead)

    qualification = _get_latest_qual_orm(db, lead_id)
    if qualification is None:
        raise LeadNotQualifiedError(
            f"Lead {lead_id} has not been qualified yet. Run qualification first."
        )
    if not qualification.clarifying_questions:
        raise ClarificationNotNeededError(
            f"Lead {lead_id} has no pending clarifying questions to approve."
        )

    req = request or ClarificationApproveRequest()
    if req.edited_questions is not None:
        qualification.clarifying_questions = req.edited_questions

    qualification.clarification_status = "approved"
    raw = dict(qualification.raw_ai_output or {})
    raw["clarification_approved_at"] = datetime.now(timezone.utc).isoformat()
    if req.approved_by:
        raw["clarification_approved_by"] = req.approved_by
    qualification.raw_ai_output = raw

    commit_or_rollback(db)
    db.refresh(qualification)
    return QualificationResultRead.model_validate(qualification)


def send_simulated_clarification(
    db: Session,
    lead_id: int,
    request: ClarificationSendRequest | None = None,
) -> tuple[FollowUpMessageRead, QualificationResultRead]:
    """Record a simulated clarification message after explicit approval (never sends real outbound)."""
    lead = db.get(Lead, lead_id)
    if lead is None:
        raise LeadNotFoundError(f"Lead {lead_id} not found.")

    _assert_clarification_send_allowed(db, lead)

    qualification = _get_latest_qual_orm(db, lead_id)
    if qualification is None:
        raise LeadNotQualifiedError(
            f"Lead {lead_id} has not been qualified yet. Run qualification first."
        )
    if not qualification.clarifying_questions:
        raise ClarificationNotNeededError(
            f"Lead {lead_id} has no clarifying questions to send."
        )
    if qualification.clarification_status not in ("approved", "simulated_sent"):
        raise ClarificationNotApprovedError(
            f"Clarification questions for lead {lead_id} must be approved before simulated sending."
        )

    req = request or ClarificationSendRequest()
    channel = _resolve_delivery_channel(lead, req.channel)
    greeting = lead.full_name or (f"@{lead.username.lstrip('@')}" if lead.username else "there")
    questions = list(qualification.clarifying_questions)
    questions_block = "\n".join(f"{idx}. {q}" for idx, q in enumerate(questions, start=1))
    req_phrase = qualification.requirement or lead.service_interest or "your enquiry"

    subject = f"Quick follow-up on {req_phrase}"[:255]
    message_body = (
        f"Hi {greeting},\n\n"
        f"Thank you for reaching out about {req_phrase}. To help us prepare the right next steps, "
        "could you share a quick update on:\n"
        f"{questions_block}\n\n"
        f"{OPT_OUT_FOOTER}"
    )

    idem_payload = json.dumps(
        {
            "lead_id": lead.id,
            "qualification_id": qualification.id,
            "action_type": "clarification_request",
            "questions": questions,
        },
        sort_keys=True,
    )
    idempotency_key = hashlib.sha256(idem_payload.encode("utf-8")).hexdigest()

    existing_msg = db.scalar(
        select(FollowUpMessage).where(
            FollowUpMessage.lead_id == lead.id,
            FollowUpMessage.idempotency_key == idempotency_key,
            FollowUpMessage.delivery_status == "simulated_sent",
        )
    )
    if existing_msg is not None:
        if qualification.clarification_status != "simulated_sent":
            qualification.clarification_status = "simulated_sent"
            commit_or_rollback(db)
            db.refresh(qualification)
        return (
            FollowUpMessageRead.model_validate(existing_msg),
            QualificationResultRead.model_validate(qualification),
        )

    delivery = dispatch_outbound_message(
        channel=channel,
        to_email=lead.email,
        instagram_user_id=lead.external_user_id,
        subject=subject,
        body=message_body,
    )
    record = FollowUpMessage(
        lead_id=lead.id,
        qualification_id=qualification.id,
        classification=qualification.classification or "Warm",
        routing_decision=qualification.routing_decision or "human_review",
        template_id="warm_clarification_v1",
        action_type="clarification_request",
        channel=channel,
        subject=subject,
        message_body=message_body,
        clarifying_questions_included=questions,
        meeting_platform=None,
        booking_url=None,
        booking_status="not_applicable",
        delivery_status=delivery.delivery_status,
        idempotency_key=idempotency_key,
        safety_checks={
            "template_id": "warm_clarification_v1",
            "approved_by_human": True,
            "simulated_only": delivery.delivery_status == "simulated_sent",
            "delivery_provider": delivery.provider,
            "passed": True,
        },
        sent_at=datetime.now(timezone.utc),
    )
    db.add(record)
    qualification.clarification_status = "simulated_sent"
    commit_or_rollback(db)
    db.refresh(record)
    db.refresh(qualification)
    return (
        FollowUpMessageRead.model_validate(record),
        QualificationResultRead.model_validate(qualification),
    )


def submit_clarification_response(
    db: Session,
    lead_id: int,
    payload: ClarificationResponseRequest,
    *,
    agent: QualificationAgent | None = None,
) -> ClarificationResponseResult:
    """Record a simulated customer reply, update missing info, requalify, and rescore."""
    lead = db.get(Lead, lead_id)
    if lead is None:
        raise LeadNotFoundError(f"Lead {lead_id} not found.")
    if lead.is_opted_out:
        raise LeadOptedOutError(
            f"Lead {lead_id} has opted out of communications; clarification processing is blocked."
        )

    prev_qual_orm = _get_latest_qual_orm(db, lead_id)
    if prev_qual_orm is None:
        raise LeadNotQualifiedError(
            f"Lead {lead_id} has not been qualified yet. Run qualification first."
        )
    if not prev_qual_orm.clarifying_questions:
        raise ClarificationNotNeededError(
            f"Lead {lead_id} has no clarifying questions awaiting a response."
        )
    if prev_qual_orm.clarification_status not in ("approved", "simulated_sent"):
        raise ClarificationNotApprovedError(
            f"Clarification questions for lead {lead_id} must be approved before recording a reply."
        )

    prev_qual_snapshot = QualificationResultRead.model_validate(prev_qual_orm)
    prev_score = prev_qual_orm.score
    prev_class = prev_qual_orm.classification
    prev_routing = prev_qual_orm.routing_decision

    # 1. Record the customer's simulated reply in conversation history
    contact_snap = ContactDetails(
        full_name=payload.full_name,
        email=payload.email,
        phone=payload.phone,
        company=payload.company,
        location=payload.location,
    ).model_dump(exclude_none=True)

    reply_hash_src = json.dumps(
        {
            "lead_id": lead.id,
            "prev_qual_id": prev_qual_orm.id,
            "customer_response": payload.customer_response,
            "contact": contact_snap,
            "ts": datetime.now(timezone.utc).isoformat(),
        },
        sort_keys=True,
    )
    reply_hash = hashlib.sha256(reply_hash_src.encode("utf-8")).hexdigest()

    reply_event = IncomingEvent(
        lead_id=lead.id,
        source=lead.source,
        event_type="clarification_reply",
        external_event_id=None,
        payload_hash=reply_hash,
        message_text=payload.customer_response,
        contact_snapshot=contact_snap,
        event_metadata={
            "in_reply_to_qualification_id": prev_qual_orm.id,
            "clarifying_questions": list(prev_qual_orm.clarifying_questions or []),
            "simulated_reply": True,
        },
        raw_payload=payload.model_dump(mode="json"),
    )
    db.add(reply_event)

    apply_lead_field_updates(
        lead,
        {
            "full_name": payload.full_name,
            "email": payload.email,
            "phone": payload.phone,
            "company": payload.company,
            "location": payload.location,
        },
        overwrite_existing=False,
    )
    lead.latest_message = payload.customer_response
    prev_qual_orm.clarification_status = "response_received"

    # 2. Enforce opt-out & complaint/safety triggers on the customer's reply
    if detect_opt_out_phrase(payload.customer_response):
        lead.is_opted_out = True
        lead.opted_out_at = datetime.now(timezone.utc)
        lead.opt_out_reason = "Explicit opt-out detected in simulated clarification reply."
        lead.status = "opted_out"
        commit_or_rollback(db)
        raise LeadOptedOutError(
            f"Lead {lead_id} requested opt-out in their reply; further automated actions blocked."
        )

    reply_trigger = detect_handover_triggers(payload.customer_response)
    if reply_trigger is not None:
        category, reason, priority = reply_trigger
        if lead.review_status != "resolved_manually":
            flag_lead_for_human_review(
                lead,
                category=category,
                reason=reason,
                priority=priority,
            )

    commit_or_rollback(db)
    db.refresh(reply_event)
    db.refresh(lead)

    # 3. Requalify using complete conversation + prior qualification context
    updated_qual = qualify_lead(db, lead_id, agent=agent, force=True)

    # 4. Clear prior incompleteness-only flag if clarification resolved all missing fields cleanly
    db.refresh(lead)
    can_auto_resolve_incompleteness = (
        updated_qual.status == "qualified_complete"
        and not updated_qual.missing_critical_fields
        and reply_trigger is None
        and lead.review_status == "pending_review"
        and lead.handover_category in _CLARIFICATION_ONLY_CATEGORIES
    )
    if can_auto_resolve_incompleteness:
        lead.requires_human_review = False
        lead.review_status = None
        lead.handover_category = None
        lead.handover_reason = None
        lead.handover_priority = None
        lead.handover_at = None
        lead.reviewed_at = None
        commit_or_rollback(db)

    # 5. Recalculate score, classification, and routing
    updated_score: LeadScoreRead | None = None
    if updated_qual.is_ready_for_scoring:
        updated_score = score_lead(db, lead_id)
        updated_qual_refreshed = _get_latest_qual_orm(db, lead_id)
        if updated_qual_refreshed is not None:
            updated_qual = QualificationResultRead.model_validate(updated_qual_refreshed)

    db.refresh(lead)
    new_score = updated_score.score if updated_score is not None else None
    score_delta = (
        (new_score - prev_score)
        if (new_score is not None and prev_score is not None)
        else None
    )

    return ClarificationResponseResult(
        status="ok",
        event_id=reply_event.id,
        lead=LeadSummary.model_validate(lead),
        previous_qualification=prev_qual_snapshot,
        updated_qualification=updated_qual,
        updated_score=updated_score,
        previous_score=prev_score,
        previous_classification=prev_class,
        previous_routing=prev_routing,
        new_score=new_score,
        new_classification=updated_score.classification if updated_score else None,
        new_routing=updated_score.routing_decision if updated_score else None,
        score_delta=score_delta,
    )
