"""Application configuration loaded from environment variables."""

from functools import lru_cache
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Centralized application settings backed by environment variables and .env."""

    app_name: str = "Prewise Agentic AI Lead Automation"
    app_version: str = "0.1.0"
    app_env: str = "development"
    debug: bool = True
    log_level: str = "INFO"

    api_host: str = "127.0.0.1"
    api_port: int = 8000
    api_prefix: str = "/api/v1"
    cors_origins: list[str] = ["http://localhost:8501", "http://127.0.0.1:8501"]

    database_url: str = "sqlite:///./data/prewise.db"

    gemini_api_key: str = ""
    gemini_model: str = "gemini-3.5-flash-lite"
    gemini_temperature: float = 0.1
    gemini_max_retries: int = 2
    gemini_timeout_seconds: float = 20.0
    instagram_verify_token: str = "prewise-dev-verify-token"

    # Lead Scoring Weights (must sum to 100) & Decision Thresholds
    score_weight_requirement: int = 30
    score_weight_budget: int = 30
    score_weight_timeline: int = 25
    score_weight_authority: int = 15
    score_hot_threshold: int = 75
    score_warm_threshold: int = 45
    score_min_confidence: float = 0.60

    # Follow-up & Meeting Booking Settings (simulated until live integrations are added)
    default_meeting_platform: str = "google_meet"
    google_meet_booking_url: str = ""
    microsoft_teams_booking_url: str = ""
    booking_integration_enabled: bool = False

    # External Email (SMTP) Integration
    email_integration_enabled: bool = False
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_username: str = ""
    smtp_password: str = ""
    smtp_from_email: str = ""
    smtp_use_tls: bool = True

    # External Instagram / Meta Graph API Integration
    instagram_integration_enabled: bool = False
    instagram_access_token: str = ""
    instagram_graph_api_version: str = "v21.0"

    backend_url: str = "http://127.0.0.1:8000"

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    @property
    def is_gemini_configured(self) -> bool:
        """Return True if a non-placeholder Gemini API key is set."""
        key = self.gemini_api_key.strip()
        return bool(key and key != "your_gemini_api_key_here")


@lru_cache
def get_settings() -> Settings:
    """Return a cached Settings instance."""
    return Settings()


settings = get_settings()
