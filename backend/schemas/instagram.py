"""Pydantic schemas and payload normalization for Instagram lead capture."""

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from backend.schemas.common import (
    CapturedEventResult,
    ContactDetails,
    IncomingEventRead,
    LeadSummary,
    clean_optional_str,
)


class InstagramContact(ContactDetails):
    """Available contact details extracted from an Instagram enquiry."""

    ig_user_id: str | None = Field(default=None, max_length=128)
    username: str | None = Field(default=None, max_length=128)

    @field_validator("ig_user_id", "username", mode="before")
    @classmethod
    def normalize_instagram_fields(cls, value: Any) -> str | None:
        """Trim whitespace and normalize empty strings to None."""
        return clean_optional_str(value)


class InstagramSimulatedPayload(BaseModel):
    """Direct simulated Instagram enquiry payload for DMs, comments, and lead forms."""

    event_type: Literal["dm", "comment", "lead_form"]
    external_event_id: str | None = Field(default=None, max_length=128)
    timestamp: datetime | None = None
    sender: InstagramContact = Field(default_factory=InstagramContact)
    message: str | None = Field(default=None, max_length=10_000)

    # Channel-specific optional context
    media_id: str | None = None
    post_id: str | None = None
    comment_id: str | None = None
    form_id: str | None = None
    ad_id: str | None = None
    service_interest: str | None = None
    form_fields: dict[str, Any] = Field(default_factory=dict)
    metadata: dict[str, Any] = Field(default_factory=dict)

    @field_validator(
        "external_event_id",
        "message",
        "media_id",
        "post_id",
        "comment_id",
        "form_id",
        "ad_id",
        "service_interest",
        mode="before",
    )
    @classmethod
    def normalize_strings(cls, value: Any) -> str | None:
        """Trim whitespace and normalize empty strings to None."""
        return clean_optional_str(value)

    @model_validator(mode="after")
    def hydrate_contact_and_require_content(self) -> "InstagramSimulatedPayload":
        """Extract lead-form contact fields if present and ensure enquiry has content."""
        if self.form_fields:
            contact_updates: dict[str, Any] = {}
            field_aliases = {
                "ig_user_id": ("ig_user_id", "user_id"),
                "username": ("username", "ig_username", "handle"),
                "full_name": ("full_name", "name"),
                "email": ("email", "email_address"),
                "phone": ("phone", "phone_number", "mobile"),
                "company": ("company", "company_name", "organization"),
                "location": ("location", "city", "country"),
            }
            for target_field, keys in field_aliases.items():
                if getattr(self.sender, target_field) is None:
                    for key in keys:
                        if key in self.form_fields and clean_optional_str(self.form_fields[key]):
                            contact_updates[target_field] = self.form_fields[key]
                            break

            if contact_updates:
                merged = self.sender.model_dump()
                merged.update(contact_updates)
                self.sender = InstagramContact.model_validate(merged)

            if self.service_interest is None:
                for interest_key in ("service_interest", "service", "interest"):
                    candidate = clean_optional_str(self.form_fields.get(interest_key))
                    if candidate:
                        self.service_interest = candidate
                        break

            if self.message is None:
                for msg_key in ("message", "enquiry", "inquiry", "notes", "comments"):
                    candidate = clean_optional_str(self.form_fields.get(msg_key))
                    if candidate:
                        self.message = candidate
                        break

        if self.message is None and not self.form_fields:
            raise ValueError(
                "Enquiry payload must include a non-empty 'message' or non-empty 'form_fields'."
            )
        return self


class MetaWebhookEntry(BaseModel):
    """Single entry item inside a Meta/Instagram-style webhook envelope."""

    model_config = ConfigDict(extra="allow")

    id: str | None = None
    time: int | datetime | None = None
    messaging: list[dict[str, Any]] = Field(default_factory=list)
    changes: list[dict[str, Any]] = Field(default_factory=list)


class InstagramWebhookEnvelope(BaseModel):
    """Meta/Instagram-style webhook envelope wrapping messaging or change events."""

    object: Literal["instagram"]
    entry: list[MetaWebhookEntry] = Field(min_length=1)


InstagramWebhookRequest = InstagramSimulatedPayload | InstagramWebhookEnvelope


def _extract_field_data(raw_field_data: Any) -> dict[str, Any]:
    """Convert Meta leadgen field_data list into a flat key-value dictionary."""
    if isinstance(raw_field_data, dict):
        return dict(raw_field_data)
    if not isinstance(raw_field_data, list):
        return {}
    result: dict[str, Any] = {}
    for item in raw_field_data:
        if not isinstance(item, dict):
            continue
        name = clean_optional_str(item.get("name"))
        values = item.get("values")
        if name and isinstance(values, list) and values:
            result[name] = values[0] if len(values) == 1 else values
    return result


def _contact_from_dict(sender_raw: dict[str, Any]) -> InstagramContact:
    """Build an InstagramContact from a Meta webhook sender dictionary."""
    return InstagramContact(
        ig_user_id=sender_raw.get("id") or sender_raw.get("ig_user_id"),
        username=sender_raw.get("username"),
        full_name=sender_raw.get("full_name") or sender_raw.get("name"),
        email=sender_raw.get("email"),
        phone=sender_raw.get("phone"),
        company=sender_raw.get("company"),
        location=sender_raw.get("location"),
    )


def normalize_instagram_payload(
    payload: InstagramWebhookRequest,
) -> list[tuple[InstagramSimulatedPayload, dict[str, Any]]]:
    """Normalize direct simulated payloads or Meta envelopes into event items."""
    raw_root = payload.model_dump(mode="json")
    if isinstance(payload, InstagramSimulatedPayload):
        return [(payload, raw_root)]

    normalized: list[tuple[InstagramSimulatedPayload, dict[str, Any]]] = []
    for entry in payload.entry:
        for msg_item in entry.messaging:
            sender_raw = msg_item.get("sender") or {}
            message_raw = msg_item.get("message") or {}
            text = (
                message_raw.get("text")
                if isinstance(message_raw, dict)
                else message_raw
            )
            event = InstagramSimulatedPayload(
                event_type="dm",
                external_event_id=(
                    message_raw.get("mid") if isinstance(message_raw, dict) else None
                ),
                timestamp=msg_item.get("timestamp") or entry.time,
                sender=_contact_from_dict(sender_raw),
                message=text,
                metadata={"entry_id": entry.id, "channel_format": "meta_messaging"},
            )
            normalized.append((event, msg_item))

        for change in entry.changes:
            field = clean_optional_str(change.get("field"))
            value = change.get("value") or {}
            if field == "comments":
                sender_raw = value.get("from") or value.get("sender") or {}
                media_raw = value.get("media") or {}
                event = InstagramSimulatedPayload(
                    event_type="comment",
                    external_event_id=value.get("id") or value.get("comment_id"),
                    timestamp=entry.time,
                    sender=_contact_from_dict(sender_raw),
                    message=value.get("text") or value.get("message"),
                    media_id=media_raw.get("id") or value.get("media_id"),
                    post_id=value.get("post_id"),
                    comment_id=value.get("id") or value.get("comment_id"),
                    metadata={"entry_id": entry.id, "channel_format": "meta_comments"},
                )
                normalized.append((event, change))
            elif field == "leadgen":
                form_fields = _extract_field_data(
                    value.get("field_data") or value.get("form_fields")
                )
                sender_raw = value.get("sender") or value.get("contact") or {}
                event = InstagramSimulatedPayload(
                    event_type="lead_form",
                    external_event_id=value.get("leadgen_id") or value.get("id"),
                    timestamp=value.get("created_time") or entry.time,
                    sender=_contact_from_dict(sender_raw),
                    message=value.get("message"),
                    form_id=value.get("form_id"),
                    ad_id=value.get("ad_id"),
                    form_fields=form_fields,
                    metadata={"entry_id": entry.id, "channel_format": "meta_leadgen"},
                )
                normalized.append((event, change))
            else:
                raise ValueError(f"Unsupported Instagram webhook change field: {field!r}")

    if not normalized:
        raise ValueError("Instagram webhook envelope contained no processable events.")
    return normalized


class InstagramWebhookResponse(BaseModel):
    """Response returned by the Instagram webhook endpoint."""

    status: str
    processed_count: int
    results: list[CapturedEventResult]
