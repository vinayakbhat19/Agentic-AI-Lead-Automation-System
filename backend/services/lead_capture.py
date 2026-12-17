"""Shared lead capture, normalization, and incoming event persistence service."""

from datetime import datetime, timezone
import hashlib
import json
import re
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from backend.database import commit_or_rollback
from backend.database.models import IncomingEvent, Lead
from backend.schemas.common import (
    CapturedEventResult,
    ContactDetails,
    IncomingEventRead,
    LeadSummary,
    NormalizedLead,
)
from backend.schemas.crm import (
    LeadHistoryResponse,
    LeadUpdatePayload,
    LeadWithQualification,
)
from backend.schemas.follow_up import FollowUpMessageRead
from backend.schemas.instagram import InstagramSimulatedPayload
from backend.schemas.qualification import QualificationResultRead
from backend.schemas.website import WebsiteEnquiryPayload
from backend.services.handover import detect_handover_triggers, flag_lead_for_human_review

_TRACKED_CONTACT_FIELDS = ("full_name", "email", "phone")
_OPT_OUT_PHRASE_RE = re.compile(
    r"(?:^\s*stop\s*[.!]?\s*$|\b(?:unsubscribe|opt[- ]?out|do not contact|stop messaging|remove me)\b)",
    re.IGNORECASE,
)


def detect_opt_out_phrase(message: str | None) -> bool:
    """Return True if an incoming message contains an explicit opt-out request."""
    if not message:
        return False
    return bool(_OPT_OUT_PHRASE_RE.search(message))


def _compute_contact_completeness(lead: Lead) -> tuple[bool, list[str]]:
    """Evaluate missing profile fields and whether direct follow-up contact exists.

    A lead is considered contact-complete when we have an identifier (full_name or
    username) and at least one direct contact method (email or phone). All missing
    fields from ``_TRACKED_CONTACT_FIELDS`` are still reported so future agents
    know what details remain to be collected.
    """
    missing = [
        field_name
        for field_name in _TRACKED_CONTACT_FIELDS
        if not getattr(lead, field_name)
    ]
    has_identity = bool(lead.full_name or lead.username)
    has_direct_contact = bool(lead.email or lead.phone)
    return (has_identity and has_direct_contact), missing


def apply_lead_field_updates(
    lead: Lead,
    updates: dict[str, Any],
    *,
    overwrite_existing: bool = False,
) -> None:
    """Apply non-null updates to a Lead without overwriting existing fields with null.

    When ``overwrite_existing`` is False, only missing/empty attributes are filled.
    When ``overwrite_existing`` is True, provided non-null values replace existing
    values while None or blank values still leave existing data untouched.
    """
    for attr, value in updates.items():
        if value is None:
            continue
        if isinstance(value, str) and not value.strip():
            continue
        if overwrite_existing or not getattr(lead, attr):
            setattr(lead, attr, value)

    is_complete, missing_fields = _compute_contact_completeness(lead)
    lead.is_contact_complete = is_complete
    lead.missing_fields = missing_fields


def _normalize_phone_digits(phone: str | None) -> str | None:
    """Strip non-numeric characters from a phone string for comparison."""
    if not phone:
        return None
    digits = re.sub(r"\D", "", phone)
    return digits if len(digits) >= 7 else None


def _phones_match(digits_a: str, digits_b: str) -> bool:
    """Compare two normalized phone digit strings safely across formatting differences."""
    if digits_a == digits_b:
        return True
    if len(digits_a) == 10 and len(digits_b) > 10 and digits_b.endswith(digits_a):
        return True
    if len(digits_b) == 10 and len(digits_a) > 10 and digits_a.endswith(digits_b):
        return True
    return False


def _compute_event_payload_hash(
    *,
    source: str,
    event_type: str,
    contact: ContactDetails,
    message: str | None,
    external_user_id: str | None,
    username: str | None,
    service_interest: str | None,
    event_metadata: dict[str, Any] | None,
) -> str:
    """Compute a deterministic SHA-256 fingerprint for an incoming event payload."""
    canonical = {
        "source": source,
        "event_type": event_type,
        "external_user_id": external_user_id,
        "username": username.lower() if username else None,
        "contact": contact.model_dump(exclude_none=True),
        "message": message,
        "service_interest": service_interest,
        "event_metadata": event_metadata or {},
    }
    serialized = json.dumps(canonical, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()


def _find_existing_event(
    db: Session,
    *,
    source: str,
    external_event_id: str | None,
    payload_hash: str,
) -> IncomingEvent | None:
    """Find a previously recorded duplicate event by external_event_id or payload hash."""
    if external_event_id:
        return db.scalar(
            select(IncomingEvent).where(
                IncomingEvent.source == source,
                IncomingEvent.external_event_id == external_event_id,
            )
        )
    return db.scalar(
        select(IncomingEvent).where(
            IncomingEvent.source == source,
            IncomingEvent.external_event_id.is_(None),
            IncomingEvent.payload_hash == payload_hash,
        )
    )


def _find_existing_lead(
    db: Session,
    *,
    external_user_id: str | None,
    username: str | None,
    email: str | None,
    phone: str | None,
) -> Lead | None:
    """Locate an existing lead across channels by handle, email, or normalized phone."""
    if external_user_id:
        lead = db.scalar(
            select(Lead).where(Lead.external_user_id == external_user_id)
        )
        if lead:
            return lead

    if username:
        lead = db.scalar(
            select(Lead).where(func.lower(Lead.username) == username.lower())
        )
        if lead:
            return lead

    if email:
        lead = db.scalar(select(Lead).where(func.lower(Lead.email) == email.lower()))
        if lead:
            return lead

    target_digits = _normalize_phone_digits(phone)
    if target_digits:
        candidates = db.scalars(select(Lead).where(Lead.phone.is_not(None))).all()
        for candidate in candidates:
            candidate_digits = _normalize_phone_digits(candidate.phone)
            if candidate_digits and _phones_match(target_digits, candidate_digits):
                return candidate

    return None


def _build_instagram_metadata(event: InstagramSimulatedPayload) -> dict[str, Any]:
    """Assemble channel-specific context metadata for Instagram events."""
    metadata = dict(event.metadata)
    optional_keys = {
        "media_id": event.media_id,
        "post_id": event.post_id,
        "comment_id": event.comment_id,
        "form_id": event.form_id,
        "ad_id": event.ad_id,
        "service_interest": event.service_interest,
    }
    for key, value in optional_keys.items():
        if value is not None:
            metadata[key] = value
    if event.form_fields:
        metadata["form_fields"] = event.form_fields
    if event.timestamp is not None:
        metadata["event_timestamp"] = event.timestamp.isoformat()
    return metadata


def _merge_source_metadata(
    existing: dict[str, Any] | None,
    *,
    source: str,
    event_type: str,
    event_metadata: dict[str, Any] | None,
) -> dict[str, Any]:
    """Preserve original source identity while accumulating channel metadata."""
    merged = dict(existing or {})
    merged.setdefault("original_source", source)
    merged.setdefault("original_channel", event_type)
    merged["latest_source"] = source
    merged["latest_channel"] = event_type

    sources_seen = list(merged.get("sources_seen", []))
    if source not in sources_seen:
        sources_seen.append(source)
    merged["sources_seen"] = sources_seen

    if event_metadata:
        for key, value in event_metadata.items():
            if value is not None and key not in merged:
                merged[key] = value
    return merged


def _build_capture_result(
    incoming_event: IncomingEvent,
    lead: Lead,
    *,
    duplicate: bool,
) -> CapturedEventResult:
    """Construct a consistent CapturedEventResult with normalized lead data."""
    return CapturedEventResult(
        event_id=incoming_event.id,
        lead_id=lead.id,
        event_type=incoming_event.event_type,
        duplicate=duplicate,
        is_contact_complete=lead.is_contact_complete,
        missing_fields=list(lead.missing_fields or []),
        lead=LeadSummary.model_validate(lead),
        normalized_lead=NormalizedLead.from_lead(lead),
    )


def capture_lead_event(
    db: Session,
    *,
    source: str,
    event_type: str,
    contact: ContactDetails,
    message: str | None,
    raw_payload: dict[str, Any],
    external_event_id: str | None = None,
    external_user_id: str | None = None,
    username: str | None = None,
    service_interest: str | None = None,
    event_metadata: dict[str, Any] | None = None,
) -> CapturedEventResult:
    """Persist an incoming lead enquiry event idempotently and upsert the lead."""
    payload_hash = _compute_event_payload_hash(
        source=source,
        event_type=event_type,
        contact=contact,
        message=message,
        external_user_id=external_user_id,
        username=username,
        service_interest=service_interest,
        event_metadata=event_metadata,
    )
    existing_event = _find_existing_event(
        db,
        source=source,
        external_event_id=external_event_id,
        payload_hash=payload_hash,
    )
    if existing_event and existing_event.lead is not None:
        return _build_capture_result(
            existing_event,
            existing_event.lead,
            duplicate=True,
        )

    lead = _find_existing_lead(
        db,
        external_user_id=external_user_id,
        username=username,
        email=contact.email,
        phone=contact.phone,
    )
    if lead is None:
        lead = Lead(
            source=source,
            channel=event_type,
            external_user_id=external_user_id,
            username=username,
            full_name=contact.full_name,
            email=contact.email,
            phone=contact.phone,
            company=contact.company,
            location=contact.location,
            service_interest=service_interest,
            latest_message=message,
            source_metadata=_merge_source_metadata(
                None,
                source=source,
                event_type=event_type,
                event_metadata=event_metadata,
            ),
            status="new",
        )
        db.add(lead)
    else:
        lead.channel = event_type
        apply_lead_field_updates(
            lead,
            {
                "external_user_id": external_user_id,
                "username": username,
                "full_name": contact.full_name,
                "email": contact.email,
                "phone": contact.phone,
                "company": contact.company,
                "location": contact.location,
                "service_interest": service_interest,
            },
            overwrite_existing=False,
        )
        if message:
            lead.latest_message = message
        lead.source_metadata = _merge_source_metadata(
            lead.source_metadata,
            source=source,
            event_type=event_type,
            event_metadata=event_metadata,
        )

    is_complete, missing_fields = _compute_contact_completeness(lead)
    lead.is_contact_complete = is_complete
    lead.missing_fields = missing_fields
    if detect_opt_out_phrase(message) and not lead.is_opted_out:
        lead.is_opted_out = True
        lead.opted_out_at = datetime.now(timezone.utc)
        lead.opt_out_reason = "Requested via incoming message"
        lead.status = "opted_out"

    combined_text = " ".join(
        part
        for part in (
            message,
            service_interest,
            json.dumps((event_metadata or {}).get("form_fields", {}))
            if event_metadata and event_metadata.get("form_fields")
            else None,
        )
        if part
    )
    handover_match = detect_handover_triggers(combined_text)
    if handover_match is not None:
        category, reason, priority = handover_match
        flag_lead_for_human_review(
            lead,
            category=category,
            reason=reason,
            priority=priority,
        )
    db.flush()

    contact_snapshot = contact.model_dump(exclude_none=True)
    if external_user_id:
        contact_snapshot["ig_user_id"] = external_user_id
    if username:
        contact_snapshot["username"] = username

    incoming_event = IncomingEvent(
        lead_id=lead.id,
        source=source,
        event_type=event_type,
        external_event_id=external_event_id,
        payload_hash=payload_hash,
        message_text=message,
        contact_snapshot=contact_snapshot,
        event_metadata=event_metadata or {},
        raw_payload=raw_payload,
    )
    db.add(incoming_event)
    commit_or_rollback(db)
    db.refresh(lead)
    db.refresh(incoming_event)

    return _build_capture_result(incoming_event, lead, duplicate=False)


def capture_instagram_event(
    db: Session,
    event: InstagramSimulatedPayload,
    raw_payload: dict[str, Any],
) -> CapturedEventResult:
    """Capture a normalized Instagram enquiry via the shared lead capture pipeline."""
    return capture_lead_event(
        db,
        source="instagram",
        event_type=event.event_type,
        contact=event.sender,
        message=event.message,
        raw_payload=raw_payload,
        external_event_id=event.external_event_id,
        external_user_id=event.sender.ig_user_id,
        username=event.sender.username,
        service_interest=event.service_interest,
        event_metadata=_build_instagram_metadata(event),
    )


def capture_website_enquiry(
    db: Session,
    payload: WebsiteEnquiryPayload,
    raw_payload: dict[str, Any],
) -> CapturedEventResult:
    """Capture a validated website enquiry via the shared lead capture pipeline."""
    return capture_lead_event(
        db,
        source="website",
        event_type="website_form",
        contact=payload.to_contact_details(),
        message=payload.message,
        raw_payload=raw_payload,
        external_event_id=payload.external_event_id,
        service_interest=payload.service_interest,
        event_metadata=payload.to_event_metadata(),
    )


def _build_leads_query(
    *,
    source: str | None = None,
    status: str | None = None,
    limit: int = 50,
    offset: int = 0,
):
    """Build a filtered, newest-first SQLAlchemy query for Lead rows."""
    stmt = select(Lead)
    if source:
        stmt = stmt.where(Lead.source == source)
    if status:
        stmt = stmt.where(Lead.status == status)
    return (
        stmt.order_by(Lead.created_at.desc(), Lead.id.desc())
        .offset(offset)
        .limit(limit)
    )


def list_leads(
    db: Session,
    *,
    source: str | None = None,
    status: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> list[Lead]:
    """Return captured leads ordered newest-first, optionally filtered by source/status."""
    stmt = _build_leads_query(source=source, status=status, limit=limit, offset=offset)
    return list(db.scalars(stmt).all())


def get_lead_by_id(db: Session, lead_id: int) -> Lead | None:
    """Return a single lead by primary key."""
    return db.get(Lead, lead_id)


def list_normalized_leads(
    db: Session,
    *,
    source: str | None = None,
    status: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> list[NormalizedLead]:
    """Return captured leads mapped to the canonical NormalizedLead structure."""
    leads = list_leads(db, source=source, status=status, limit=limit, offset=offset)
    return [NormalizedLead.from_lead(lead) for lead in leads]


def get_normalized_lead_by_id(db: Session, lead_id: int) -> NormalizedLead | None:
    """Return a single lead mapped to NormalizedLead, or None if not found."""
    lead = get_lead_by_id(db, lead_id)
    return NormalizedLead.from_lead(lead) if lead is not None else None


def list_leads_with_qualifications(
    db: Session,
    *,
    source: str | None = None,
    status: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> list[LeadWithQualification]:
    """Return leads with their latest qualification details and clarifying questions."""
    stmt = _build_leads_query(
        source=source,
        status=status,
        limit=limit,
        offset=offset,
    ).options(
        selectinload(Lead.qualifications),
        selectinload(Lead.events),
    )
    leads = list(db.scalars(stmt).all())

    results: list[LeadWithQualification] = []
    for lead in leads:
        latest_qual = (
            QualificationResultRead.model_validate(lead.qualifications[-1])
            if lead.qualifications
            else None
        )
        results.append(
            LeadWithQualification(
                lead=LeadSummary.model_validate(lead),
                normalized_lead=NormalizedLead.from_lead(lead),
                latest_qualification=latest_qual,
                clarifying_questions=(
                    list(latest_qual.clarifying_questions) if latest_qual else []
                ),
                event_count=len(lead.events),
                qualification_count=len(lead.qualifications),
            )
        )
    return results


def get_lead_history(db: Session, lead_id: int) -> LeadHistoryResponse | None:
    """Return complete CRM history for a lead (source, events, qualifications, follow-ups, status)."""
    stmt = (
        select(Lead)
        .where(Lead.id == lead_id)
        .options(
            selectinload(Lead.events),
            selectinload(Lead.qualifications),
            selectinload(Lead.follow_ups),
        )
    )
    lead = db.scalar(stmt)
    if lead is None:
        return None

    qualifications = [
        QualificationResultRead.model_validate(item) for item in lead.qualifications
    ]
    latest_qual = qualifications[-1] if qualifications else None
    events = [IncomingEventRead.model_validate(evt) for evt in lead.events]
    follow_ups = [FollowUpMessageRead.model_validate(item) for item in lead.follow_ups]

    return LeadHistoryResponse(
        lead=LeadSummary.model_validate(lead),
        normalized_lead=NormalizedLead.from_lead(lead),
        latest_qualification=latest_qual,
        clarifying_questions=(
            list(latest_qual.clarifying_questions) if latest_qual else []
        ),
        events=events,
        qualifications=qualifications,
        follow_ups=follow_ups,
    )


def update_lead(
    db: Session,
    lead_id: int,
    payload: LeadUpdatePayload,
) -> Lead | None:
    """Safely update a lead without overwriting existing fields with null/blank values."""
    lead = db.get(Lead, lead_id)
    if lead is None:
        return None

    updates = payload.model_dump(exclude_none=True)
    apply_lead_field_updates(lead, updates, overwrite_existing=True)
    commit_or_rollback(db)
    db.refresh(lead)
    return lead


def list_incoming_events(
    db: Session,
    source: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> list[IncomingEvent]:
    """Return recorded incoming webhook events ordered newest-first."""
    stmt = select(IncomingEvent)
    if source:
        stmt = stmt.where(IncomingEvent.source == source)
    stmt = (
        stmt.order_by(IncomingEvent.received_at.desc(), IncomingEvent.id.desc())
        .offset(offset)
        .limit(limit)
    )
    return list(db.scalars(stmt).all())
