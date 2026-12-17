"""AI qualification agent with Pydantic validation and retry/correction handling."""

from typing import Any

from backend.agents.base import AIOutputValidationError, BaseJsonAgent
from backend.agents.gemini_client import LLMJsonClient
from backend.prompts import (
    CLARIFICATION_SYSTEM_PROMPT,
    QUALIFICATION_SYSTEM_PROMPT,
    build_clarification_user_prompt,
    build_extraction_user_prompt,
)
from backend.schemas.common import NormalizedLead
from backend.schemas.qualification import (
    ClarifyingQuestionsAIResponse,
    QualificationExtractionAIResponse,
)

QualificationOutputError = AIOutputValidationError


class QualificationAgent(BaseJsonAgent):
    """Extracts structured qualification details and clarifying questions via Gemini."""

    def __init__(
        self,
        llm_client: LLMJsonClient | None = None,
        *,
        max_retries: int | None = None,
        extraction_system_prompt: str | None = None,
    ) -> None:
        super().__init__(llm_client, max_retries=max_retries)
        self.extraction_system_prompt = (
            extraction_system_prompt or QUALIFICATION_SYSTEM_PROMPT
        )

    def extract_qualification(
        self,
        lead: NormalizedLead,
    ) -> tuple[QualificationExtractionAIResponse, dict[str, Any], int]:
        """Extract requirement, budget, timeline, authority, company, location, and summary."""
        user_prompt = build_extraction_user_prompt(lead)
        return self._invoke_with_retry(
            system_prompt=self.extraction_system_prompt,
            user_prompt=user_prompt,
            schema_cls=QualificationExtractionAIResponse,
        )

    def generate_clarifying_questions(
        self,
        lead: NormalizedLead,
        extraction: QualificationExtractionAIResponse,
        missing_critical_fields: list[str],
    ) -> list[str]:
        """Generate 1 or 2 relevant clarifying questions for missing critical fields."""
        user_prompt = build_clarification_user_prompt(
            lead,
            extraction,
            missing_critical_fields,
        )
        response, _, _ = self._invoke_with_retry(
            system_prompt=CLARIFICATION_SYSTEM_PROMPT,
            user_prompt=user_prompt,
            schema_cls=ClarifyingQuestionsAIResponse,
        )
        return response.questions
