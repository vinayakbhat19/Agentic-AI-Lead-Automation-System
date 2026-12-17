"""Pydantic schemas for website form enquiry submissions."""

from typing import Any

from pydantic import BaseModel, Field, field_validator, model_validator

from backend.schemas.common import (
    CapturedEventResult,
    ContactDetails,
    clean_optional_str,
)


class WebsiteEnquiryPayload(ContactDetails):
    """Validated payload for website contact and enquiry form submissions."""

    external_event_id: str | None = Field(default=None, max_length=128)
    service_interest: str | None = Field(default=None, max_length=255)
    page_url: str | None = Field(default=None, max_length=512)
    message: str | None = Field(default=None, max_length=10_000)
    metadata: dict[str, Any] = Field(default_factory=dict)

    @field_validator(
        "external_event_id",
        "service_interest",
        "page_url",
        "message",
        mode="before",
    )
    @classmethod
    def normalize_strings(cls, value: Any) -> str | None:
        """Trim whitespace and collapse blank strings to None."""
        return clean_optional_str(value)

    @model_validator(mode="after")
    def require_enquiry_content(self) -> "WebsiteEnquiryPayload":
        """Ensure the website submission includes a message or service interest."""
        if self.message is None and self.service_interest is None:
            raise ValueError(
                "Website enquiry must include a non-empty 'message' or 'service_interest'."
            )
        return self

    def to_contact_details(self) -> ContactDetails:
        """Extract normalized core contact fields."""
        return ContactDetails(
            full_name=self.full_name,
            email=self.email,
            phone=self.phone,
            company=self.company,
            location=self.location,
        )

    def to_event_metadata(self) -> dict[str, Any]:
        """Build channel metadata dictionary for persistence."""
        meta = dict(self.metadata)
        for key in ("company", "location", "service_interest", "page_url"):
            value = getattr(self, key)
            if value is not None:
                meta[key] = value
        return meta


class WebsiteEnquiryResponse(BaseModel):
    """Response returned by the website enquiry endpoint."""

    status: str
    result: CapturedEventResult
