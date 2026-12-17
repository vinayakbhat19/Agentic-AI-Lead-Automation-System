"""API routes for running and inspecting AI lead qualification."""

from fastapi import APIRouter, Body, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from backend.agents import (
    GeminiAPIError,
    GeminiConfigurationError,
    GeminiTimeoutError,
    QualificationAgent,
    QualificationOutputError,
)
from backend.database import get_db
from backend.schemas import (
    ClarificationApproveRequest,
    ClarificationResponseRequest,
    ClarificationResponseResult,
    ClarificationSendRequest,
    ClarificationSendResponse,
    QualificationResultRead,
    QualificationRunResponse,
)
from backend.services import (
    ClarificationNotApprovedError,
    ClarificationNotNeededError,
    LeadNotFoundError,
    LeadNotQualifiedError,
    LeadOptedOutError,
    LeadUnderHumanReviewError,
    approve_clarification,
    get_latest_qualification,
    get_lead_by_id,
    list_qualifications,
    qualify_lead,
    send_simulated_clarification,
    submit_clarification_response,
)

router = APIRouter(tags=["qualification"])


def get_qualification_agent() -> QualificationAgent:
    """Dependency provider for QualificationAgent (overridable in tests)."""
    return QualificationAgent()


@router.post("/leads/{lead_id}/qualify", response_model=QualificationRunResponse)
def run_lead_qualification(
    lead_id: int,
    db: Session = Depends(get_db),
    agent: QualificationAgent = Depends(get_qualification_agent),
) -> QualificationRunResponse:
    """Trigger the LangGraph + Gemini qualification workflow for a captured lead."""
    try:
        result = qualify_lead(db, lead_id, agent=agent)
    except LeadNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
    except LeadOptedOutError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc
    except GeminiConfigurationError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        ) from exc
    except GeminiTimeoutError as exc:
        raise HTTPException(
            status_code=status.HTTP_504_GATEWAY_TIMEOUT,
            detail=str(exc),
        ) from exc
    except (QualificationOutputError, GeminiAPIError) as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=str(exc),
        ) from exc

    return QualificationRunResponse(status="ok", qualification=result)


@router.post("/leads/{lead_id}/clarification/approve", response_model=QualificationRunResponse)
def approve_lead_clarification(
    lead_id: int,
    payload: ClarificationApproveRequest | None = Body(default=None),
    db: Session = Depends(get_db),
) -> QualificationRunResponse:
    """Explicitly approve Gemini-generated clarifying questions before simulated sending."""
    try:
        result = approve_clarification(db, lead_id, payload)
    except LeadNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except (
        LeadOptedOutError,
        LeadUnderHumanReviewError,
        LeadNotQualifiedError,
        ClarificationNotNeededError,
    ) as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    return QualificationRunResponse(status="ok", qualification=result)


@router.post("/leads/{lead_id}/clarification/send", response_model=ClarificationSendResponse)
def send_lead_clarification_simulated(
    lead_id: int,
    payload: ClarificationSendRequest | None = Body(default=None),
    db: Session = Depends(get_db),
) -> ClarificationSendResponse:
    """Record a simulated clarification outreach message after approval."""
    try:
        message, qualification = send_simulated_clarification(db, lead_id, payload)
    except LeadNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except (
        LeadOptedOutError,
        LeadUnderHumanReviewError,
        LeadNotQualifiedError,
        ClarificationNotNeededError,
        ClarificationNotApprovedError,
    ) as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    return ClarificationSendResponse(status="ok", qualification=qualification, message=message)


@router.post("/leads/{lead_id}/clarification/respond", response_model=ClarificationResponseResult)
def submit_lead_clarification_response(
    lead_id: int,
    payload: ClarificationResponseRequest,
    db: Session = Depends(get_db),
    agent: QualificationAgent = Depends(get_qualification_agent),
) -> ClarificationResponseResult:
    """Submit a simulated customer reply, requalify via Gemini, and recalculate score/routing."""
    try:
        return submit_clarification_response(db, lead_id, payload, agent=agent)
    except LeadNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except (
        LeadOptedOutError,
        LeadNotQualifiedError,
        ClarificationNotNeededError,
        ClarificationNotApprovedError,
    ) as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except GeminiConfigurationError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)
        ) from exc
    except GeminiTimeoutError as exc:
        raise HTTPException(
            status_code=status.HTTP_504_GATEWAY_TIMEOUT, detail=str(exc)
        ) from exc
    except (QualificationOutputError, GeminiAPIError) as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc


@router.get("/leads/{lead_id}/qualification", response_model=QualificationResultRead)
def get_lead_qualification(
    lead_id: int,
    db: Session = Depends(get_db),
) -> QualificationResultRead:
    """Fetch the latest stored AI qualification result for a lead."""
    if get_lead_by_id(db, lead_id) is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Lead {lead_id} not found.",
        )
    qualification = get_latest_qualification(db, lead_id)
    if qualification is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"No qualification found for lead {lead_id}.",
        )
    return qualification


@router.get("/qualifications", response_model=list[QualificationResultRead])
def get_qualifications(
    lead_id: int | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
) -> list[QualificationResultRead]:
    """List qualification records for inspection and downstream scoring/routing."""
    return list_qualifications(db, lead_id=lead_id, limit=limit, offset=offset)
