"""External integration adapters for Email (SMTP), Instagram (Meta Graph API), and Calendar booking."""

from __future__ import annotations

import logging
import smtplib
from dataclasses import dataclass
from email.message import EmailMessage

import httpx

from backend.config import settings

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class DeliveryResult:
    """Outcome of an outbound message dispatch attempt."""

    delivery_status: str  # "sent" | "simulated_sent" | "failed"
    provider: str
    detail: str | None = None


def send_email_smtp(
    to_email: str,
    subject: str,
    body: str,
) -> DeliveryResult:
    """Send an email via SMTP when EMAIL_INTEGRATION_ENABLED=true, else simulate."""
    if not settings.email_integration_enabled:
        return DeliveryResult(
            delivery_status="simulated_sent",
            provider="smtp_simulated",
            detail="EMAIL_INTEGRATION_ENABLED is false",
        )

    if not settings.smtp_host or not settings.smtp_from_email:
        logger.warning("Email integration enabled but SMTP_HOST/SMTP_FROM_EMAIL missing; simulating send.")
        return DeliveryResult(
            delivery_status="simulated_sent",
            provider="smtp_simulated",
            detail="Missing SMTP_HOST or SMTP_FROM_EMAIL",
        )

    msg = EmailMessage()
    msg["From"] = settings.smtp_from_email
    msg["To"] = to_email
    msg["Subject"] = subject
    msg.set_content(body)

    try:
        with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=15) as server:
            if settings.smtp_use_tls:
                server.starttls()
            if settings.smtp_username and settings.smtp_password:
                server.login(settings.smtp_username, settings.smtp_password)
            server.send_message(msg)
        return DeliveryResult(delivery_status="sent", provider="smtp")
    except Exception as exc:
        logger.error("SMTP send failed: %s", exc)
        return DeliveryResult(delivery_status="failed", provider="smtp", detail=str(exc))


def send_instagram_dm(
    recipient_id: str,
    message_text: str,
) -> DeliveryResult:
    """Send an Instagram DM via Meta Graph API when INSTAGRAM_INTEGRATION_ENABLED=true, else simulate."""
    if not settings.instagram_integration_enabled:
        return DeliveryResult(
            delivery_status="simulated_sent",
            provider="instagram_simulated",
            detail="INSTAGRAM_INTEGRATION_ENABLED is false",
        )

    token = settings.instagram_access_token.strip()
    if not token or not recipient_id:
        logger.warning("Instagram integration enabled but token or recipient_id missing; simulating send.")
        return DeliveryResult(
            delivery_status="simulated_sent",
            provider="instagram_simulated",
            detail="Missing INSTAGRAM_ACCESS_TOKEN or recipient_id",
        )

    url = f"https://graph.facebook.com/{settings.instagram_graph_api_version}/me/messages"
    payload = {
        "recipient": {"id": recipient_id},
        "message": {"text": message_text},
    }
    headers = {"Authorization": f"Bearer {token}"}

    try:
        with httpx.Client(timeout=15.0) as client:
            resp = client.post(url, json=payload, headers=headers)
            resp.raise_for_status()
        return DeliveryResult(delivery_status="sent", provider="meta_graph_api")
    except Exception as exc:
        logger.error("Instagram Graph API send failed: %s", exc)
        return DeliveryResult(delivery_status="failed", provider="meta_graph_api", detail=str(exc))


def dispatch_outbound_message(
    *,
    channel: str,
    to_email: str | None,
    instagram_user_id: str | None,
    subject: str,
    body: str,
) -> DeliveryResult:
    """Route an outbound message to the appropriate live or simulated channel adapter."""
    normalized = (channel or "").lower()
    if normalized in ("instagram", "instagram_dm", "ig") and instagram_user_id:
        return send_instagram_dm(instagram_user_id, body)
    if to_email:
        return send_email_smtp(to_email, subject, body)
    if instagram_user_id:
        return send_instagram_dm(instagram_user_id, body)
    return DeliveryResult(
        delivery_status="simulated_sent",
        provider="simulated",
        detail="No external recipient address or integration enabled",
    )
