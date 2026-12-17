"""Human handover trigger detection, review queue management, and clearance controls."""

from datetime import datetime, timezone
import re

from sqlalchemy import case, select
from sqlalchemy.orm import Session

from backend.database import commit_or_rollback
from backend.database.models import Lead, LeadQualification
from backend.schemas.review import (
    HumanReviewRead,
    ManualHandoverRequest,
    ReviewUpdateRequest,
)
from backend.security import detect_prompt_injection
from backend.services.exceptions import LeadNotFoundError

ACTIVE_REVIEW_STATUSES = ("pending_review", "in_review", "escalated")
BLOCKING_REVIEW_STATUSES = (
    "pending_review",
    "in_review",
    "escalated",
    "resolved_manually",
)
_PRIORITY_RANK = {"urgent": 0, "high": 1, "normal": 2}

_LEGAL_RE = re.compile(
    r"\b(?:lawyer|attorney|legal\s+action|sue|lawsuit|litigation|subpoena|"
    r"legal\s+notice|court\s+action|gdpr\s+violation|ftc\s+complaint|"
    r"regulatory\s+complaint|take\s+legal)\b",
    re.IGNORECASE,
)
_ABUSE_RE = re.compile(
    r"\b(?:idiot|stupid|moron|scammer|fraudster|fuck(?:ing)?|shit|bastard|"
    r"bitch|useless|go\s+to\s+hell|shut\s+up|kill\s+you)\b",
    re.IGNORECASE,
)
_COMPLAINT_RE = re.compile(
    r"\b(?:formal\s+complaint|complaint|terrible\s+service|awful\s+experience|"
    r"unacceptable|refund|chargeback|overcharged|scam|fraud|data\s+breach|"
    r"privacy\s+breach|harassment|rip[- ]?off)\b",
    re.IGNORECASE,
)
_HUMAN_REQ_RE = re.compile(
    r"\b(?:talk\s+to\s+a\s+human|speak\s+(?:to|with)\s+a\s+human|human\s+agent|"
    r"real\s+person|live\s+agent|real\s+human|talk\s+to\s+someone|"
    r"speak\s+(?:to|with)\s+someone|connect\s+me\s+to\s+(?:a\s+)?(?:person|human|agent|rep)|"
    r"transfer\s+me\s+to\s+(?:a\s+)?(?:person|human|agent)|not\s+a\s+bot|"
    r"want\s+a\s+human|human\s+representative)\b",
    re.IGNORECASE,
)


def detect_handover_triggers(text: str | None) -> tuple[str, str, str] | None:
    """Detect legal threats, abuse, sensitive complaints, or explicit human requests.

    Returns ``(primary_category, combined_reason, highest_priority)`` or ``None``.
    """
    if not text or not text.strip():
        return None

    checks = (
        ("legal_threat", "urgent", _LEGAL_RE, "Legal threat or regulatory escalation detected"),
        ("abusive_message", "urgent", _ABUSE_RE, "Abusive or hostile language detected"),
        ("sensitive_complaint", "high", _COMPLAINT_RE, "Sensitive customer complaint detected"),
        ("human_requested", "high", _HUMAN_REQ_RE, "Lead explicitly requested a human agent"),
    )

    matched_categories: list[str] = []
    matched_reasons: list[str] = []
    highest_priority = "normal"

    for category, priority, pattern, label in checks:
        match = pattern.search(text)
        if match:
            matched_categories.append(category)
            matched_reasons.append(f"{label} ('{match.group(0)}')")
            if _PRIORITY_RANK[priority] < _PRIORITY_RANK[highest_priority]:
                highest_priority = priority

    if detect_prompt_injection(text):
        matched_categories.append("prompt_injection")
        matched_reasons.append("Potential prompt-injection attempt detected in customer input")
        if _PRIORITY_RANK["high"] < _PRIORITY_RANK[highest_priority]:
            highest_priority = "high"

    if not matched_categories:
        return None

    return (
        matched_categories[0],
        "; ".join(matched_reasons),
        highest_priority,
    )


def flag_lead_for_human_review(
    lead: Lead,
    *,
    category: str,
    reason: str,
    priority: str = "normal",
) -> None:
    """Mark a Lead for human review, upgrading priority and preserving distinct reasons."""
    now = datetime.now(timezone.utc)
    lead.requires_human_review = True

    existing_priority = lead.handover_priority
    if (
        not existing_priority
        or _PRIORITY_RANK.get(priority, 2) < _PRIORITY_RANK.get(existing_priority, 2)
    ):
        lead.handover_priority = priority
        lead.handover_category = category
    elif not lead.handover_category:
        lead.handover_category = category

    if lead.handover_reason:
        if reason not in lead.handover_reason:
            lead.handover_reason = f"{lead.handover_reason}; {reason}"
    else:
        lead.handover_reason = reason

    if lead.review_status not in ("in_review", "escalated"):
        lead.review_status = "pending_review"
    if lead.handover_at is None or lead.reviewed_at is not None:
        lead.handover_at = now
        lead.reviewed_at = None

    if not lead.is_opted_out:
        lead.status = "human_review"


def _review_order_clauses():
    """Order reviews by urgency (urgent -> high -> normal) then handover timestamp."""
    priority_order = case(
        (Lead.handover_priority == "urgent", 0),
        (Lead.handover_priority == "high", 1),
        else_=2,
    )
    return (priority_order.asc(), Lead.handover_at.asc(), Lead.id.asc())


def list_pending_reviews(
    db: Session,
    *,
    priority: str | None = None,
    assigned_reviewer: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> list[HumanReviewRead]:
    """List leads currently awaiting or undergoing human review."""
    stmt = select(Lead).where(Lead.review_status.in_(ACTIVE_REVIEW_STATUSES))
    if priority:
        stmt = stmt.where(Lead.handover_priority == priority)
    if assigned_reviewer:
        stmt = stmt.where(Lead.assigned_reviewer == assigned_reviewer)
    stmt = stmt.order_by(*_review_order_clauses()).offset(offset).limit(limit)
    return [HumanReviewRead.from_lead(lead) for lead in db.scalars(stmt).all()]


def list_reviews(
    db: Session,
    *,
    review_status: str | None = None,
    priority: str | None = None,
    assigned_reviewer: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> list[HumanReviewRead]:
    """List all leads with a handover/review record, with optional filters."""
    stmt = select(Lead).where(Lead.handover_at.is_not(None))
    if review_status:
        stmt = stmt.where(Lead.review_status == review_status)
    if priority:
        stmt = stmt.where(Lead.handover_priority == priority)
    if assigned_reviewer:
        stmt = stmt.where(Lead.assigned_reviewer == assigned_reviewer)
    stmt = stmt.order_by(*_review_order_clauses()).offset(offset).limit(limit)
    return [HumanReviewRead.from_lead(lead) for lead in db.scalars(stmt).all()]


def assign_reviewer(
    db: Session,
    lead_id: int,
    *,
    reviewer: str,
) -> HumanReviewRead:
    """Assign a human reviewer and transition pending reviews to in_review."""
    lead = db.get(Lead, lead_id)
    if lead is None:
        raise LeadNotFoundError(f"Lead {lead_id} not found.")

    lead.assigned_reviewer = reviewer
    if lead.handover_at is None:
        lead.handover_at = datetime.now(timezone.utc)
        lead.requires_human_review = True
        if not lead.handover_priority:
            lead.handover_priority = "normal"
        if not lead.handover_category:
            lead.handover_category = "manual_assignment"
        if not lead.handover_reason:
            lead.handover_reason = f"Assigned to reviewer {reviewer}."

    if lead.review_status in (None, "pending_review"):
        lead.review_status = "in_review"
    if not lead.is_opted_out and lead.review_status in ACTIVE_REVIEW_STATUSES:
        lead.status = "human_review"

    commit_or_rollback(db)
    db.refresh(lead)
    return HumanReviewRead.from_lead(lead)


def update_review(
    db: Session,
    lead_id: int,
    payload: ReviewUpdateRequest,
) -> HumanReviewRead:
    """Update review status, reviewer, priority, and record review outcome."""
    lead = db.get(Lead, lead_id)
    if lead is None:
        raise LeadNotFoundError(f"Lead {lead_id} not found.")

    now = datetime.now(timezone.utc)
    if lead.handover_at is None:
        lead.handover_at = now
    if payload.assigned_reviewer is not None:
        lead.assigned_reviewer = payload.assigned_reviewer
    if payload.review_outcome is not None:
        lead.review_outcome = payload.review_outcome
    if payload.handover_priority is not None:
        lead.handover_priority = payload.handover_priority

    lead.review_status = payload.review_status

    if payload.review_status == "cleared":
        lead.requires_human_review = False
        lead.reviewed_at = now
        if not lead.is_opted_out:
            lead.status = "review_cleared"
        latest_qual = db.scalar(
            select(LeadQualification)
            .where(LeadQualification.lead_id == lead_id)
            .order_by(LeadQualification.created_at.desc(), LeadQualification.id.desc())
            .limit(1)
        )
        if latest_qual is not None:
            latest_qual.needs_human_review = False
    elif payload.review_status == "resolved_manually":
        lead.requires_human_review = False
        lead.reviewed_at = now
        if not lead.is_opted_out:
            lead.status = "resolved_manually"
    else:
        lead.requires_human_review = True
        lead.reviewed_at = None
        if not lead.is_opted_out:
            lead.status = "human_review"

    commit_or_rollback(db)
    db.refresh(lead)
    return HumanReviewRead.from_lead(lead)


def create_manual_handover(
    db: Session,
    lead_id: int,
    payload: ManualHandoverRequest,
) -> HumanReviewRead:
    """Manually route a lead to human review with a specified reason and priority."""
    lead = db.get(Lead, lead_id)
    if lead is None:
        raise LeadNotFoundError(f"Lead {lead_id} not found.")

    flag_lead_for_human_review(
        lead,
        category=payload.category,
        reason=payload.reason,
        priority=payload.priority,
    )
    commit_or_rollback(db)
    db.refresh(lead)
    return HumanReviewRead.from_lead(lead)
