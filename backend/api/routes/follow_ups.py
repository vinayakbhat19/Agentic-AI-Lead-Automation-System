"""API routes for automated follow-ups, booking invites, and opt-out management."""

from fastapi import APIRouter, Body, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from backend.agents import FollowUpAgent
from backend.database import get_db
from backend.schemas import (
    FollowUpExecutionResponse,
    FollowUpMessageRead,
    FollowUpRequest,
    LeadOptOutRequest,
    LeadOptOutResponse,
)
from backend.services import (
    BookingIntegrationUnavailableError,
    LeadNotFoundError,
    LeadNotQualifiedError,
    LeadNotScoredError,
    LeadOptedOutError,
    LeadUnderHumanReviewError,
    execute_follow_up,
    get_lead_by_id,
    list_follow_ups,
    opt_out_lead,
)

router = APIRouter(tags=["follow-ups"])


def get_follow_up_agent() -> FollowUpAgent:
    """Dependency provider for FollowUpAgent (overridable in tests)."""
    return FollowUpAgent()


@router.post("/leads/{lead_id}/follow-up", response_model=FollowUpExecutionResponse)
def trigger_lead_follow_up(
    lead_id: int,
    request: FollowUpRequest | None = Body(default=None),
    db: Session = Depends(get_db),
    agent: FollowUpAgent = Depends(get_follow_up_agent),
) -> FollowUpExecutionResponse:
    """Generate and record a simulated follow-up or consultation invite for a scored lead."""
    try:
        follow_up, is_duplicate = execute_follow_up(
            db,
            lead_id,
            request=request,
            agent=agent,
        )
    except LeadNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
    except (
        LeadOptedOutError,
        LeadUnderHumanReviewError,
        LeadNotQualifiedError,
        LeadNotScoredError,
    ) as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc
    except BookingIntegrationUnavailableError as exc:
        raise HTTPException(
            status_code=status.HTTP_501_NOT_IMPLEMENTED,
            detail=str(exc),
        ) from exc

    return FollowUpExecutionResponse(
        status="ok",
        duplicate=is_duplicate,
        follow_up=follow_up,
    )


@router.get("/leads/{lead_id}/follow-ups", response_model=list[FollowUpMessageRead])
def fetch_lead_follow_ups(
    lead_id: int,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
) -> list[FollowUpMessageRead]:
    """List follow-up history for a specific lead."""
    if get_lead_by_id(db, lead_id) is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Lead {lead_id} not found.",
        )
    return list_follow_ups(db, lead_id=lead_id, limit=limit, offset=offset)


@router.get("/follow-ups", response_model=list[FollowUpMessageRead])
def fetch_all_follow_ups(
    lead_id: int | None = Query(default=None),
    delivery_status: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
) -> list[FollowUpMessageRead]:
    """List stored follow-up messages across leads with optional filters."""
    return list_follow_ups(
        db,
        lead_id=lead_id,
        delivery_status=delivery_status,
        limit=limit,
        offset=offset,
    )


@router.post("/leads/{lead_id}/opt-out", response_model=LeadOptOutResponse)
def mark_lead_opted_out(
    lead_id: int,
    payload: LeadOptOutRequest | None = Body(default=None),
    db: Session = Depends(get_db),
) -> LeadOptOutResponse:
    """Opt a lead out of automated follow-ups."""
    try:
        return opt_out_lead(
            db,
            lead_id,
            reason=payload.reason if payload else None,
        )
    except LeadNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
