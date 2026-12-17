"""Gemini API client wrapper with timeout configuration and safe error handling."""

from typing import Protocol

from google import genai
from google.genai import errors as genai_errors
from google.genai import types
import httpx

try:
    import httpx2

    _TIMEOUT_EXCEPTIONS: tuple[type[BaseException], ...] = (
        TimeoutError,
        httpx.TimeoutException,
        httpx2.TimeoutException,
    )
    _HTTP_API_EXCEPTIONS: tuple[type[BaseException], ...] = (
        genai_errors.APIError,
        httpx.HTTPError,
        httpx2.HTTPError,
        OSError,
    )
except ImportError:  # pragma: no cover - fallback when httpx2 is not bundled
    _TIMEOUT_EXCEPTIONS = (TimeoutError, httpx.TimeoutException)
    _HTTP_API_EXCEPTIONS = (genai_errors.APIError, httpx.HTTPError, OSError)

from backend.config import settings
from backend.security import redact_secrets


class GeminiConfigurationError(RuntimeError):
    """Raised when Gemini API credentials are missing or unconfigured."""


class GeminiTimeoutError(TimeoutError):
    """Raised when a Gemini API request exceeds the configured timeout."""


class GeminiAPIError(RuntimeError):
    """Raised when an upstream Gemini API or transport error occurs."""


class LLMJsonClient(Protocol):
    """Protocol for JSON-generating LLM clients (enables clean test doubles)."""

    model_name: str

    def generate_json(self, *, system_prompt: str, user_prompt: str) -> str:
        """Generate a JSON string given system and user prompts."""


class GeminiLLMClient:
    """Thin wrapper around the official google-genai SDK with timeout and redaction."""

    def __init__(
        self,
        *,
        api_key: str | None = None,
        model_name: str | None = None,
        temperature: float | None = None,
        timeout_seconds: float | None = None,
    ) -> None:
        resolved_key = (api_key if api_key is not None else settings.gemini_api_key).strip()
        if not resolved_key or resolved_key == "your_gemini_api_key_here":
            raise GeminiConfigurationError(
                "GEMINI_API_KEY is not configured. Set it in .env before running AI qualification."
            )
        self.model_name = model_name or settings.gemini_model
        self.temperature = (
            temperature if temperature is not None else settings.gemini_temperature
        )
        self.timeout_seconds = (
            timeout_seconds
            if timeout_seconds is not None
            else settings.gemini_timeout_seconds
        )
        timeout_ms = max(1000, int(self.timeout_seconds * 1000))
        self._client = genai.Client(
            api_key=resolved_key,
            http_options=types.HttpOptions(timeout=timeout_ms),
        )

    def generate_json(self, *, system_prompt: str, user_prompt: str) -> str:
        """Invoke Gemini and return raw text configured for JSON, raising safe errors."""
        try:
            response = self._client.models.generate_content(
                model=self.model_name,
                contents=user_prompt,
                config=types.GenerateContentConfig(
                    system_instruction=system_prompt,
                    temperature=self.temperature,
                    response_mime_type="application/json",
                ),
            )
            return response.text or ""
        except _TIMEOUT_EXCEPTIONS as exc:
            raise GeminiTimeoutError(
                f"Gemini request timed out after {self.timeout_seconds}s."
            ) from exc
        except _HTTP_API_EXCEPTIONS as exc:
            safe_msg = redact_secrets(str(exc))
            raise GeminiAPIError(f"Gemini API request failed: {safe_msg}") from exc
