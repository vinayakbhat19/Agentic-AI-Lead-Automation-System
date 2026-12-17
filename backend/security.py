"""Security utilities: PII log masking, secret redaction, and prompt-injection defense."""

import json
import logging
import re
from typing import Any

_EMAIL_LOG_RE = re.compile(r"\b([A-Za-z0-9._%+-])[A-Za-z0-9._%+-]*@([A-Za-z0-9.-]+\.[A-Za-z]{2,})\b")
_PHONE_LOG_RE = re.compile(r"(?<!\d)(?:\+\d{1,3}[\s.-]?)?(?:\(?\d{3}\)?[\s.-]?\d{3}[\s.-]?\d{4})(?!\d)")
_API_KEY_RE = re.compile(r"(?:AIza[A-Za-z0-9_-]{10,}|Bearer\s+[A-Za-z0-9._-]{10,}|key=[A-Za-z0-9_-]{10,})")
_CONTROL_CHARS_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_INJECTION_PATTERNS = re.compile(
    r"(?:"
    r"ignore\s+(?:all\s+)?(?:previous|prior|above|system)\s+instructions?"
    r"|disregard\s+(?:all\s+)?(?:previous|prior|system)\s+(?:instructions?|prompts?)"
    r"|override\s+(?:the\s+)?(?:system|developer)\s+(?:prompt|instructions?)"
    r"|reveal\s+(?:your\s+)?(?:system\s+prompt|hidden\s+instructions?|api\s+key)"
    r"|you\s+are\s+now\s+in\s+(?:developer|jailbreak|unrestricted)\s+mode"
    r"|<\s*/?\s*(?:system|instruction|untrusted_lead_data|prompt)\s*>"
    r")",
    re.IGNORECASE,
)


def mask_email(email: str) -> str:
    """Mask the local part of an email address while preserving domain for debugging."""
    if "@" not in email:
        return "***"
    local, domain = email.split("@", 1)
    prefix = local[:1] if local else ""
    return f"{prefix}***@{domain}"


def mask_phone(phone: str) -> str:
    """Mask phone digits except the last two digits."""
    digits = re.sub(r"\D", "", phone)
    if len(digits) <= 2:
        return "***"
    return f"***-***-{digits[-2:]}"


def redact_secrets(text: str) -> str:
    """Redact API keys, bearer tokens, and key query params from text."""
    return _API_KEY_RE.sub("[REDACTED_SECRET]", text)


def mask_pii_in_text(text: str) -> str:
    """Mask emails, phone numbers, and secrets inside free-form log strings."""
    scrubbed = redact_secrets(text)
    scrubbed = _EMAIL_LOG_RE.sub(lambda m: f"{m.group(1)}***@{m.group(2)}", scrubbed)
    scrubbed = _PHONE_LOG_RE.sub(lambda m: mask_phone(m.group(0)), scrubbed)
    return scrubbed


class PIIMaskingFilter(logging.Filter):
    """Logging filter that masks PII and secrets in rendered log records."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            rendered = record.getMessage()
            record.msg = mask_pii_in_text(rendered)
            record.args = ()
        except Exception:
            record.msg = "[LOG_FORMATTING_ERROR]"
            record.args = ()
        return True


def install_pii_log_filter() -> None:
    """Attach PIIMaskingFilter to all root logging handlers once."""
    root_logger = logging.getLogger()
    for handler in root_logger.handlers:
        if not any(isinstance(flt, PIIMaskingFilter) for flt in handler.filters):
            handler.addFilter(PIIMaskingFilter())
    if not any(isinstance(flt, PIIMaskingFilter) for flt in root_logger.filters):
        root_logger.addFilter(PIIMaskingFilter())


def sanitize_untrusted_text(value: str | None, *, max_length: int = 8000) -> str | None:
    """Strip control chars, neutralize boundary tags, and bound untrusted customer text."""
    if value is None:
        return None
    cleaned = _CONTROL_CHARS_RE.sub("", value).strip()
    if not cleaned:
        return None
    # Neutralize XML-like delimiter tags so customer text cannot close data fences
    cleaned = cleaned.replace("<", "[").replace(">", "]")
    if len(cleaned) > max_length:
        cleaned = cleaned[:max_length]
    return cleaned


def sanitize_untrusted_payload(data: Any) -> Any:
    """Recursively sanitize untrusted strings inside dicts/lists before prompt serialization."""
    if isinstance(data, str):
        return sanitize_untrusted_text(data)
    if isinstance(data, dict):
        return {str(k): sanitize_untrusted_payload(v) for k, v in data.items()}
    if isinstance(data, list):
        return [sanitize_untrusted_payload(item) for item in data]
    return data


def wrap_untrusted_data(data: Any, *, tag: str = "untrusted_lead_data") -> str:
    """Serialize untrusted customer data inside an explicit non-executable XML fence."""
    sanitized = sanitize_untrusted_payload(data)
    serialized = json.dumps(sanitized, indent=2, default=str)
    return f"<{tag}>\n{serialized}\n</{tag}>"


def detect_prompt_injection(text: str | None) -> bool:
    """Return True if customer text contains overt prompt-injection instructions."""
    if not text:
        return False
    return bool(_INJECTION_PATTERNS.search(text))
