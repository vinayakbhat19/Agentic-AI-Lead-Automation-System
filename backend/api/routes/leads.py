"""CRM routes for listing, filtering, updating, and viewing full lead history."""

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from backend.database import get_db
from backend.schemas import (
    LeadHistoryResponse,
    LeadSummary,
    LeadUpdatePayload,
    LeadWithQualification,
    NormalizedLead,
)
from backend.services import (
    get_lead_by_id,
    get_lead_history,
    get_normalized_lead_by_id,
    list_leads,
    list_leads_with_qualifications,
    list_normalized_leads,
    update_lead,
)

router = APIRouter(prefix="/leads", tags=["leads"])


@router.get("", response_model=list[LeadSummary])
def get_leads(
    source: str | None = Query(default=None, description="Filter by lead source (e.g. instagram, website)"),
    lead_status: str | None = Query(default=None, alias="status", description="Filter by current lead status"),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
) -> list[LeadSummary]:
    """List captured leads ordered newest-first, with optional source/status filters."""
    leads = list_leads(db, source=source, status=lead_status, limit=limit, offset=offset)
    return [LeadSummary.model_validate(lead) for lead in leads]


@router.get("/normalized", response_model=list[NormalizedLead])
def get_normalized_leads(
    source: str | None = Query(default=None, description="Filter by lead source"),
    lead_status: str | None = Query(default=None, alias="status", description="Filter by current lead status"),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
) -> list[NormalizedLead]:
    """List captured leads in the common AI-ready normalized lead format."""
    return list_normalized_leads(
        db,
        source=source,
        status=lead_status,
        limit=limit,
        offset=offset,
    )


@router.get("/with-qualifications", response_model=list[LeadWithQualification])
def get_leads_with_qualifications(
    source: str | None = Query(default=None, description="Filter by lead source"),
    lead_status: str | None = Query(default=None, alias="status", description="Filter by current lead status"),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
) -> list[LeadWithQualification]:
    """List leads paired with their latest qualification details and clarifying questions."""
    return list_leads_with_qualifications(
        db,
        source=source,
        status=lead_status,
        limit=limit,
        offset=offset,
    )


@router.get("/{lead_id}", response_model=LeadSummary)
def get_lead(
    lead_id: int,
    db: Session = Depends(get_db),
) -> LeadSummary:
    """Retrieve a single captured lead by ID."""
    lead = get_lead_by_id(db, lead_id)
    if lead is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Lead {lead_id} not found.",
        )
    return LeadSummary.model_validate(lead)


@router.patch("/{lead_id}", response_model=LeadSummary)
def patch_lead(
    lead_id: int,
    payload: LeadUpdatePayload,
    db: Session = Depends(get_db),
) -> LeadSummary:
    """Update lead fields safely without overwriting existing values with nulls."""
    lead = update_lead(db, lead_id, payload)
    if lead is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Lead {lead_id} not found.",
        )
    return LeadSummary.model_validate(lead)


@router.get("/{lead_id}/normalized", response_model=NormalizedLead)
def get_normalized_lead(
    lead_id: int,
    db: Session = Depends(get_db),
) -> NormalizedLead:
    """Retrieve a single lead in the common AI-ready normalized lead format."""
    normalized = get_normalized_lead_by_id(db, lead_id)
    if normalized is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Lead {lead_id} not found.",
        )
    return normalized


@router.get("/{lead_id}/history", response_model=LeadHistoryResponse)
def get_lead_full_history(
    lead_id: int,
    db: Session = Depends(get_db),
) -> LeadHistoryResponse:
    """Retrieve complete lead history: source, events, qualifications, and clarifying questions."""
    history = get_lead_history(db, lead_id)
    if history is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Lead {lead_id} not found.",
        )
    return history
