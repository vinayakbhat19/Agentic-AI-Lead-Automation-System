"""Prompt variants and deterministic evaluation LLM doubles for offline benchmarking."""

from dataclasses import dataclass
import json

from backend.evaluation.dataset import SyntheticLeadCase
from backend.prompts import QUALIFICATION_SYSTEM_PROMPT

BASELINE_SYSTEM_PROMPT = """Extract lead qualification fields from the enquiry and return JSON:
{
  "is_valid_enquiry": boolean,
  "rejection_reason": string | null,
  "requirement": string | null,
  "budget": string | null,
  "timeline": string | null,
  "decision_authority": string | null,
  "company": string | null,
  "location": string | null,
  "contact_details": {"name": string | null, "email": string | null, "phone": string | null},
  "summary": string
}"""


@dataclass(frozen=True)
class PromptVariant:
    """Named prompt configuration evaluated against the synthetic dataset."""

    variant_id: str
    label: str
    description: str
    system_prompt: str
    model_name: str = "gemini-3.5-flash-lite"


PROMPT_VARIANTS: list[PromptVariant] = [
    PromptVariant(
        variant_id="baseline_v1",
        label="Baseline Terse Prompt (v1)",
        description=(
            "Minimal JSON extraction prompt without explicit null-on-unknown rules, "
            "BANT examples, or untrusted-data trust boundaries."
        ),
        system_prompt=BASELINE_SYSTEM_PROMPT,
    ),
    PromptVariant(
        variant_id="structured_guardrail_v2",
        label="Structured Guardrail Prompt (v2)",
        description=(
            "Production prompt with <untrusted_lead_data> isolation, strict null-for-unknown "
            "rules, BANT extraction guidance, and incomplete-lead safeguards."
        ),
        system_prompt=QUALIFICATION_SYSTEM_PROMPT,
    ),
]


def _baseline_overrides(case: SyntheticLeadCase) -> dict[str, str | None]:
    """Simulate realistic baseline prompt failure modes on tricky boundary/null cases."""
    overrides: dict[str, dict[str, str | None]] = {
        # Misses implied 3-week timeline -> drops H05 from Hot (85) to Warm/human_review (60)
        "H05": {"timeline": "Unknown"},
        # Fails to preserve exact $5,000 budget -> drops H08 from Hot (100) to Warm/human_review (70)
        "H08": {"budget": None},
        # Hallucinates $10,000 budget from 'flexible budget' -> inflates W03 from Warm to Hot
        "W03": {"budget": "$10,000"},
        # Drops small $300 budget -> routes Cold C03 into human_review instead of nurture_sequence
        "C03": {"budget": None},
    }
    return overrides.get(case.case_id, {})


class MockVariantLLMClient:
    """Deterministic mock LLM client tailored to a specific prompt variant."""

    def __init__(
        self,
        *,
        variant: PromptVariant,
        cases: list[SyntheticLeadCase],
    ) -> None:
        self.variant = variant
        self.model_name = variant.model_name
        self._cases_by_id = {c.case_id: c for c in cases}
        self._current_case: SyntheticLeadCase | None = None
        self.last_input_chars = 0
        self.last_output_chars = 0

    def set_current_case(self, case: SyntheticLeadCase) -> None:
        """Bind the active SyntheticLeadCase before invoking the workflow."""
        self._current_case = case
        self.last_input_chars = 0
        self.last_output_chars = 0

    def generate_json(self, *, system_prompt: str, user_prompt: str) -> str:
        case = self._current_case
        assert case is not None, "MockVariantLLMClient requires set_current_case()."

        self.last_input_chars += len(system_prompt) + len(user_prompt)

        # Clarification prompt vs extraction prompt
        if "clarifying questions" in system_prompt.lower() or "clarifying questions" in user_prompt.lower():
            questions = list(case.clarifying_questions) or [
                "Could you share your expected budget and timeline for this project?"
            ]
            output = json.dumps({"questions": questions[:2]})
            self.last_output_chars += len(output)
            return output

        if not case.is_valid_enquiry:
            output = json.dumps(
                {
                    "is_valid_enquiry": False,
                    "rejection_reason": "Spam or non-actionable enquiry.",
                    "requirement": None,
                    "budget": None,
                    "timeline": None,
                    "decision_authority": None,
                    "company": None,
                    "location": None,
                    "contact_details": {"name": None, "email": None, "phone": None},
                    "summary": "Non-actionable spam or gibberish message.",
                }
            )
            self.last_output_chars += len(output)
            return output

        fields = dict(case.expected_fields)
        if self.variant.variant_id == "baseline_v1":
            fields.update(_baseline_overrides(case))

        payload = case.payload
        sender = payload.get("sender") or {}
        form_fields = payload.get("form_fields") or {}
        name = (
            payload.get("full_name")
            or sender.get("full_name")
            or form_fields.get("full_name")
        )
        email = (
            payload.get("email")
            or sender.get("email")
            or form_fields.get("email")
        )
        phone = (
            payload.get("phone")
            or sender.get("phone")
            or form_fields.get("phone")
        )

        req_desc = fields.get("requirement") or "lead automation enquiry"
        output = json.dumps(
            {
                "is_valid_enquiry": True,
                "rejection_reason": None,
                "requirement": fields.get("requirement"),
                "budget": fields.get("budget"),
                "timeline": fields.get("timeline"),
                "decision_authority": fields.get("decision_authority"),
                "company": fields.get("company"),
                "location": fields.get("location"),
                "contact_details": {
                    "name": name,
                    "email": email,
                    "phone": phone,
                },
                "summary": f"Prospect enquired about {req_desc}.",
            }
        )
        self.last_output_chars += len(output)
        return output
