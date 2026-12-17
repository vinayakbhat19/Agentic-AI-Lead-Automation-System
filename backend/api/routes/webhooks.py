"""Webhook routes for simulated and external lead capture channels."""

import logging

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import PlainTextResponse
from pydantic import ValidationError
from sqlalchemy.orm import Session

from backend.config import settings
from backend.database import get_db
from backend.schemas import (
    IncomingEventRead,
    InstagramWebhookRequest,
    InstagramWebhookResponse,
    normalize_instagram_payload,
)
from backend.services import capture_instagram_event, list_incoming_events

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/webhooks", tags=["webhooks"])


@router.get("/instagram", response_class=PlainTextResponse)
def verify_instagram_webhook(
    hub_mode: str | None = Query(default=None, alias="hub.mode"),
    hub_verify_token: str | None = Query(default=None, alias="hub.verify_token"),
    hub_challenge: str | None = Query(default=None, alias="hub.challenge"),
) -> str:
    """Support optional Meta/Instagram webhook verification challenge."""
    if (
        hub_mode == "subscribe"
        and hub_verify_token == settings.instagram_verify_token
        and hub_challenge is not None
    ):
        return hub_challenge
    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail="Invalid webhook verification token or parameters.",
    )


@router.post("/instagram", response_model=InstagramWebhookResponse)
def receive_instagram_webhook(
    payload: InstagramWebhookRequest,
    db: Session = Depends(get_db),
) -> InstagramWebhookResponse:
    """Accept simulated Instagram DM, comment, and lead form enquiries."""
    try:
        events = normalize_instagram_payload(payload)
    except (ValidationError, ValueError) as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from exc

    results = []
    for normalized_event, raw_event_payload in events:
        result = capture_instagram_event(db, normalized_event, raw_event_payload)
        logger.info(
            "Recorded Instagram %s event_id=%s lead_id=%s duplicate=%s",
            result.event_type,
            result.event_id,
            result.lead_id,
            result.duplicate,
        )
        results.append(result)

    return InstagramWebhookResponse(
        status="ok",
        processed_count=len(results),
        results=results,
    )


@router.get("/instagram/events", response_model=list[IncomingEventRead])
def get_instagram_events(
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
) -> list[IncomingEventRead]:
    """List recorded Instagram webhook events for debugging and verification."""
    events = list_incoming_events(db, source="instagram", limit=limit, offset=offset)
    return [IncomingEventRead.model_validate(item) for item in events]
