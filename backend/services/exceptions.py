"""Shared domain exceptions for backend services."""


class LeadNotFoundError(LookupError):
    """Raised when a target lead ID does not exist."""


class LeadOptedOutError(RuntimeError):
    """Raised when an automated action is blocked because the lead opted out."""
