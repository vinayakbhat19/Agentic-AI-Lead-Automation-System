"""Shared JSON-validated LLM agent base with retry and response correction."""

import json
import logging
import re
from typing import Any, TypeVar

from pydantic import BaseModel, ValidationError

from backend.agents.gemini_client import (
    GeminiAPIError,
    GeminiConfigurationError,
    GeminiLLMClient,
    GeminiTimeoutError,
    LLMJsonClient,
)
from backend.config import settings
from backend.prompts import CORRECTION_SYSTEM_PROMPT, build_correction_prompt
from backend.security import mask_pii_in_text

logger = logging.getLogger(__name__)

TModel = TypeVar("TModel", bound=BaseModel)

_CODE_FENCE_RE = re.compile(r"^```(?:json)?\s*|\s*```$", re.IGNORECASE)


class AIOutputValidationError(RuntimeError):
    """Raised when AI responses remain invalid after retry and correction attempts."""


def _strip_markdown_fences(raw_text: str) -> str:
    """Remove accidental markdown code fences around JSON output."""
    return _CODE_FENCE_RE.sub("", raw_text.strip()).strip()


class BaseJsonAgent:
    """Shared base class for Gemini JSON agents with Pydantic & transient retries."""

    def __init__(
        self,
        llm_client: LLMJsonClient | None = None,
        *,
        max_retries: int | None = None,
    ) -> None:
        self._llm_client = llm_client
        self.max_retries = (
            max_retries if max_retries is not None else settings.gemini_max_retries
        )

    @property
    def llm_client(self) -> LLMJsonClient:
        """Lazily construct the default Gemini client when needed."""
        if self._llm_client is None:
            self._llm_client = GeminiLLMClient()
        return self._llm_client

    @property
    def model_name(self) -> str:
        """Return the active model identifier."""
        return self.llm_client.model_name

    def _invoke_with_retry(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        schema_cls: type[TModel],
    ) -> tuple[TModel, dict[str, Any], int]:
        """Call the LLM with transient error retries and Pydantic repair retries."""
        current_system = system_prompt
        current_prompt = user_prompt
        last_error: Exception | None = None

        total_attempts = 1 + max(0, self.max_retries)
        for attempt in range(1, total_attempts + 1):
            try:
                raw_output = self.llm_client.generate_json(
                    system_prompt=current_system,
                    user_prompt=current_prompt,
                )
            except GeminiConfigurationError:
                raise
            except (GeminiTimeoutError, GeminiAPIError) as exc:
                last_error = exc
                logger.warning(
                    "Transient LLM failure on attempt %s/%s for %s: %s",
                    attempt,
                    total_attempts,
                    schema_cls.__name__,
                    mask_pii_in_text(str(exc)),
                )
                continue

            cleaned = _strip_markdown_fences(raw_output)
            try:
                parsed = json.loads(cleaned)
                if not isinstance(parsed, dict):
                    raise ValueError("Expected top-level JSON object.")
                validated = schema_cls.model_validate(parsed)
                return validated, parsed, attempt
            except (json.JSONDecodeError, ValidationError, ValueError) as exc:
                last_error = exc
                logger.warning(
                    "AI output validation failed on attempt %s/%s for %s: %s",
                    attempt,
                    total_attempts,
                    schema_cls.__name__,
                    mask_pii_in_text(str(exc)),
                )
                if attempt < total_attempts:
                    current_system = CORRECTION_SYSTEM_PROMPT
                    current_prompt = build_correction_prompt(
                        original_prompt=user_prompt,
                        malformed_output=raw_output,
                        error_detail=str(exc),
                        expected_schema_name=schema_cls.__name__,
                    )

        if isinstance(last_error, (GeminiTimeoutError, GeminiAPIError)):
            raise last_error

        raise AIOutputValidationError(
            f"Failed to obtain valid {schema_cls.__name__} after {total_attempts} attempts: "
            f"{last_error}"
        )
