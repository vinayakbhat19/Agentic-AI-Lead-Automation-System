"""Tests for the FastAPI application, router wiring, and /health endpoint."""

from fastapi.testclient import TestClient

from backend.config import settings
from backend.main import app


def test_health_endpoint_ok() -> None:
    """Verify /health returns expected application status when database is connected."""
    with TestClient(app) as client:
        response = client.get(
            "/health",
            headers={"Origin": "http://localhost:8501"},
        )

    assert response.status_code == 200
    assert response.headers.get("access-control-allow-origin") == "http://localhost:8501"
    payload = response.json()
    assert payload == {
        "status": "ok",
        "app_name": settings.app_name,
        "version": settings.app_version,
        "environment": settings.app_env,
        "database": "connected",
        "gemini_configured": settings.is_gemini_configured,
    }


def test_health_endpoint_degraded_when_db_unavailable(monkeypatch) -> None:
    """Verify /health reports degraded status when database connectivity fails."""
    monkeypatch.setattr("backend.api.routes.health.check_db_connection", lambda: False)

    with TestClient(app) as client:
        response = client.get("/health")

    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "degraded"
    assert payload["database"] == "disconnected"
