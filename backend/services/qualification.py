"""Service layer orchestrating lead qualification and database persistence."""

import hashlib
import json

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.agents.qualification_agent import QualificationAgent
from backend.database import commit_or_rollback
from backend.database.models import Lead, LeadQualification
from backend.schemas.common import NormalizedLead
from backend.schemas.qualification import QualificationResultRead
from backend.services.exceptions import LeadNotFoundError, LeadOptedOutError
from backend.services.lead_capture import apply_lead_field_updates
from backend.workflows import run_qualification_workflow


def _compute_qualification_input_hash(
    normalized_lead: NormalizedLead,
    event_count: int,
) -> str:
    """Fingerprint qualification inputs so unchanged leads are not re-qualified."""
    canonical = {
        "name": normalized_lead.name,
        "email": normalized_lead.email,
        "phone": normalized_lead.phone,
        "company": normalized_lead.company,
        "location": normalized_lead.location,
        "message": normalized_lead.message,
        "service_interest": normalized_lead.service_interest,
        "source_details": normalized_lead.source_details,
        "event_count": event_count,
    }
    serialized = json.dumps(canonical, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()


def qualify_lead(
    db: Session,
    lead_id: int,
    *,
    agent: QualificationAgent | None = None,
    force: bool = False,
) -> QualificationResultRead:
    """Run AI qualification idempotently for a lead and persist the structured result."""
    lead = db.get(Lead, lead_id)
    if lead is None:
        raise LeadNotFoundError(f"Lead {lead_id} not found.")
    if lead.is_opted_out:
        raise LeadOptedOutError(
            f"Lead {lead_id} has opted out of communications; automated qualification is blocked."
        )

    normalized_lead = NormalizedLead.from_lead(lead)
    input_hash = _compute_qualification_input_hash(normalized_lead, len(lead.events))

    latest_record = db.scalar(
        select(LeadQualification)
        .where(LeadQualification.lead_id == lead_id)
        .order_by(LeadQualification.created_at.desc(), LeadQualification.id.desc())
        .limit(1)
    )
    if not force and latest_record is not None and latest_record.input_hash == input_hash:
        return QualificationResultRead.model_validate(latest_record)

    # Enrich AI context with full chronological conversation & prior extraction when requalifying
    ai_lead = normalized_lead
    if len(lead.events) > 1 or latest_record is not None:
        enriched_details = dict(normalized_lead.source_details)
        if len(lead.events) > 1:
            enriched_details["conversation_history"] = [
                {
                    "event_type": evt.event_type,
                    "message": evt.message_text,
                    "received_at": evt.received_at.isoformat() if evt.received_at else None,
                }
                for evt in lead.events
                if evt.message_text
            ]
        if latest_record is not None:
            enriched_details["prior_qualification"] = {
                "requirement": latest_record.requirement,
                "budget": latest_record.budget,
                "timeline": latest_record.timeline,
                "decision_authority": latest_record.decision_authority,
                "company": latest_record.company,
                "location": latest_record.location,
                "clarifying_questions": list(latest_record.clarifying_questions or []),
            }
        ai_lead = normalized_lead.model_copy(update={"source_details": enriched_details})

    final_state = run_qualification_workflow(ai_lead, agent=agent)
    extraction = final_state["extraction"]
    assert extraction is not None

    # Enrich missing Lead profile fields only with non-null extracted values
    apply_lead_field_updates(
        lead,
        {
            "company": extraction.company,
            "location": extraction.location,
            "full_name": extraction.contact_details.name,
            "email": extraction.contact_details.email,
            "phone": extraction.contact_details.phone,
        },
        overwrite_existing=False,
    )

    if not lead.requires_human_review and not lead.is_opted_out:
        lead.status = final_state["qualification_status"]

    qualification = LeadQualification(
        lead_id=lead.id,
        status=final_state["qualification_status"],
        clarification_status=final_state["clarification_status"],
        requirement=extraction.requirement,
        budget=extraction.budget,
        timeline=extraction.timeline,
        decision_authority=extraction.decision_authority,
        company=extraction.company,
        location=extraction.location,
        contact_details=extraction.contact_details.model_dump(),
        summary=extraction.summary,
        missing_critical_fields=final_state["missing_critical_fields"],
        clarifying_questions=final_state["clarifying_questions"],
        is_ready_for_scoring=final_state["is_ready_for_scoring"],
        raw_ai_output=final_state["raw_ai_output"],
        input_hash=input_hash,
        attempts_used=final_state["attempts_used"],
        model_used=final_state["model_used"],
    )
    db.add(qualification)
    commit_or_rollback(db)
    db.refresh(qualification)

    return QualificationResultRead.model_validate(qualification)


def get_latest_qualification(
    db: Session,
    lead_id: int,
) -> QualificationResultRead | None:
    """Return the most recent qualification record for a lead, if any."""
    stmt = (
        select(LeadQualification)
        .where(LeadQualification.lead_id == lead_id)
        .order_by(LeadQualification.created_at.desc(), LeadQualification.id.desc())
        .limit(1)
    )
    record = db.scalar(stmt)
    return QualificationResultRead.model_validate(record) if record is not None else None


def list_qualifications(
    db: Session,
    *,
    lead_id: int | None = None,
    limit: int = 50,
    offset: int = 0,
) -> list[QualificationResultRead]:
    """List qualification records ordered newest-first."""
    stmt = select(LeadQualification)
    if lead_id is not None:
        stmt = stmt.where(LeadQualification.lead_id == lead_id)
    stmt = (
        stmt.order_by(LeadQualification.created_at.desc(), LeadQualification.id.desc())
        .offset(offset)
        .limit(limit)
    )
    return [QualificationResultRead.model_validate(item) for item in db.scalars(stmt).all()]
