"""Follow-up personalization agent reusing shared JSON validation and retries."""

from backend.agents.base import BaseJsonAgent
from backend.database.models import Lead, LeadQualification
from backend.prompts import FOLLOW_UP_SYSTEM_PROMPT, build_follow_up_user_prompt
from backend.schemas.follow_up import FollowUpAIResponse


class FollowUpAgent(BaseJsonAgent):
    """Lightly personalizes approved follow-up templates via Gemini."""

    def personalize_follow_up(
        self,
        *,
        lead: Lead,
        qualification: LeadQualification,
        classification: str,
        template_id: str,
        draft_subject: str | None,
        draft_body: str | None,
        questions: list[str],
        meeting_platform: str | None,
    ) -> FollowUpAIResponse:
        """Personalize an approved follow-up draft while enforcing schema validation."""
        user_prompt = build_follow_up_user_prompt(
            lead=lead,
            qualification=qualification,
            classification=classification,
            template_id=template_id,
            draft_subject=draft_subject,
            draft_body=draft_body,
            questions=questions,
            meeting_platform=meeting_platform,
        )
        response, _, _ = self._invoke_with_retry(
            system_prompt=FOLLOW_UP_SYSTEM_PROMPT,
            user_prompt=user_prompt,
            schema_cls=FollowUpAIResponse,
        )
        return response
