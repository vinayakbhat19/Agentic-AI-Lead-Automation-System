"""System health check route."""

from fastapi import APIRouter

from backend.config import settings
from backend.database import check_db_connection
from backend.schemas import HealthResponse

router = APIRouter(tags=["system"])


@router.get("/health", response_model=HealthResponse)
def health_check() -> HealthResponse:
    """Report API, database, and configuration readiness."""
    db_ok = check_db_connection()
    return HealthResponse(
        status="ok" if db_ok else "degraded",
        app_name=settings.app_name,
        version=settings.app_version,
        environment=settings.app_env,
        database="connected" if db_ok else "disconnected",
        gemini_configured=settings.is_gemini_configured,
    )
