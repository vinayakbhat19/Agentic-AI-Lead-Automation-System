"""API routes for lead scoring and routing decisions."""

from fastapi import APIRouter, Body, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from backend.database import get_db
from backend.schemas import (
    LeadClassification,
    LeadScoreRead,
    LeadScoringResponse,
    ScoringConfig,
)
from backend.services import (
    LeadNotFoundError,
    LeadNotQualifiedError,
    LeadNotScorableError,
    LeadOptedOutError,
    get_lead_by_id,
    get_lead_score,
    list_lead_scores,
    score_lead,
)

router = APIRouter(tags=["scoring"])


@router.post("/leads/{lead_id}/score", response_model=LeadScoringResponse)
def run_lead_scoring(
    lead_id: int,
    config: ScoringConfig | None = Body(default=None),
    db: Session = Depends(get_db),
) -> LeadScoringResponse:
    """Score a qualified lead and persist classification, confidence, and routing."""
    try:
        result = score_lead(db, lead_id, config=config)
    except LeadNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
    except (LeadNotQualifiedError, LeadOptedOutError) as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc
    except LeadNotScorableError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from exc

    return LeadScoringResponse(status="ok", result=result)


@router.get("/leads/{lead_id}/score", response_model=LeadScoreRead)
def fetch_lead_score(
    lead_id: int,
    db: Session = Depends(get_db),
) -> LeadScoreRead:
    """Retrieve the latest stored score and routing decision for a lead."""
    if get_lead_by_id(db, lead_id) is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Lead {lead_id} not found.",
        )
    result = get_lead_score(db, lead_id)
    if result is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Lead {lead_id} has not been scored yet.",
        )
    return result


@router.get("/scores", response_model=list[LeadScoreRead])
def fetch_all_scores(
    classification: LeadClassification | None = Query(default=None),
    needs_human_review: bool | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
) -> list[LeadScoreRead]:
    """List scored leads with optional classification and human-review filters."""
    return list_lead_scores(
        db,
        classification=classification,
        needs_human_review=needs_human_review,
        limit=limit,
        offset=offset,
    )
