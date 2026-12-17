"""API routes for human handover, review queues, reviewer assignment, and outcomes."""

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from backend.database import get_db
from backend.schemas import (
    AssignReviewerRequest,
    HandoverPriority,
    HumanReviewRead,
    ManualHandoverRequest,
    ReviewStatus,
    ReviewUpdateRequest,
)
from backend.services import (
    LeadNotFoundError,
    assign_reviewer,
    create_manual_handover,
    list_pending_reviews,
    list_reviews,
    update_review,
)

router = APIRouter(tags=["human-review"])


@router.get("/reviews/pending", response_model=list[HumanReviewRead])
def fetch_pending_reviews(
    priority: HandoverPriority | None = Query(default=None),
    assigned_reviewer: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
) -> list[HumanReviewRead]:
    """List leads currently awaiting or undergoing human review, ordered by urgency."""
    return list_pending_reviews(
        db,
        priority=priority,
        assigned_reviewer=assigned_reviewer,
        limit=limit,
        offset=offset,
    )


@router.get("/reviews", response_model=list[HumanReviewRead])
def fetch_all_reviews(
    review_status: ReviewStatus | None = Query(default=None),
    priority: HandoverPriority | None = Query(default=None),
    assigned_reviewer: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
) -> list[HumanReviewRead]:
    """List all leads with a handover record, filterable by review status or priority."""
    return list_reviews(
        db,
        review_status=review_status,
        priority=priority,
        assigned_reviewer=assigned_reviewer,
        limit=limit,
        offset=offset,
    )


@router.post("/leads/{lead_id}/handover", response_model=HumanReviewRead)
def trigger_manual_handover(
    lead_id: int,
    payload: ManualHandoverRequest,
    db: Session = Depends(get_db),
) -> HumanReviewRead:
    """Manually escalate a lead to human review."""
    try:
        return create_manual_handover(db, lead_id, payload)
    except LeadNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc


@router.post("/leads/{lead_id}/review/assign", response_model=HumanReviewRead)
def assign_lead_reviewer(
    lead_id: int,
    payload: AssignReviewerRequest,
    db: Session = Depends(get_db),
) -> HumanReviewRead:
    """Assign a reviewer to a lead and mark pending reviews as in_review."""
    try:
        return assign_reviewer(db, lead_id, reviewer=payload.reviewer)
    except LeadNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc


@router.patch("/leads/{lead_id}/review", response_model=HumanReviewRead)
def update_lead_review(
    lead_id: int,
    payload: ReviewUpdateRequest,
    db: Session = Depends(get_db),
) -> HumanReviewRead:
    """Update review status (e.g. cleared, resolved_manually, escalated) and outcome."""
    try:
        return update_review(db, lead_id, payload)
    except LeadNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
