"""Routes for website form enquiry submissions."""

import logging

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from backend.database import get_db
from backend.schemas import (
    IncomingEventRead,
    WebsiteEnquiryPayload,
    WebsiteEnquiryResponse,
)
from backend.services import capture_website_enquiry, list_incoming_events

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/enquiries", tags=["enquiries"])


@router.post("/website", response_model=WebsiteEnquiryResponse)
def submit_website_enquiry(
    payload: WebsiteEnquiryPayload,
    db: Session = Depends(get_db),
) -> WebsiteEnquiryResponse:
    """Validate and record a website enquiry form submission."""
    raw_payload = payload.model_dump(mode="json")
    result = capture_website_enquiry(db, payload, raw_payload)
    logger.info(
        "Recorded website enquiry event_id=%s lead_id=%s duplicate=%s",
        result.event_id,
        result.lead_id,
        result.duplicate,
    )
    return WebsiteEnquiryResponse(status="ok", result=result)


@router.get("/website", response_model=list[IncomingEventRead])
def get_website_enquiries(
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
) -> list[IncomingEventRead]:
    """List recorded website enquiry submissions ordered newest-first."""
    events = list_incoming_events(db, source="website", limit=limit, offset=offset)
    return [IncomingEventRead.model_validate(item) for item in events]
