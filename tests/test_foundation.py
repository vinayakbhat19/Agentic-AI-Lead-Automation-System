"""Foundation smoke tests for dependencies, configuration, database, and API."""

import importlib

from fastapi.testclient import TestClient

from backend.config import Settings, settings
from backend.database import check_db_connection
from backend.main import app


def test_required_dependencies_importable() -> None:
    """Verify core stack packages are installed and importable."""
    packages = [
        "fastapi",
        "langgraph",
        "google.genai",
        "langchain_google_genai",
        "pydantic",
        "pydantic_settings",
        "sqlalchemy",
        "streamlit",
        "dotenv",
    ]
    for pkg in packages:
        assert importlib.import_module(pkg) is not None


def test_settings_defaults() -> None:
    """Verify configuration settings load with expected defaults."""
    assert isinstance(settings, Settings)
    assert settings.app_name
    assert settings.database_url.startswith("sqlite:///")
    assert settings.gemini_model


def test_database_connection() -> None:
    """Verify SQLite database connection succeeds."""
    assert check_db_connection() is True


def test_health_endpoint() -> None:
    """Verify FastAPI /health endpoint responds with OK and connected database."""
    with TestClient(app) as client:
        response = client.get("/health")

    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "ok"
    assert payload["database"] == "connected"
    assert "gemini_configured" in payload
