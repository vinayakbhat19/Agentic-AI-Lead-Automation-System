"""Health check response schema."""

from pydantic import BaseModel


class HealthResponse(BaseModel):
    """Response model for the service health endpoint."""

    status: str
    app_name: str
    version: str
    environment: str
    database: str
    gemini_configured: bool
