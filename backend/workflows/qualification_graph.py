"""LangGraph state machine for AI lead qualification and clarifying questions."""

import re
from typing import Any, TypedDict

from langgraph.graph import END, START, StateGraph

from backend.agents.qualification_agent import QualificationAgent
from backend.schemas.common import NormalizedLead
from backend.schemas.qualification import (
    ExtractedContactDetails,
    QualificationExtractionAIResponse,
)

CRITICAL_QUALIFICATION_FIELDS = ("requirement", "budget", "timeline")
_ALNUM_RE = re.compile(r"[A-Za-z0-9]")


class QualificationState(TypedDict):
    """State passed between nodes in the LangGraph qualification workflow."""

    lead: NormalizedLead
    is_valid_enquiry: bool
    validation_reason: str | None
    extraction: QualificationExtractionAIResponse | None
    raw_ai_output: dict[str, Any]
    attempts_used: int
    model_used: str | None
    missing_critical_fields: list[str]
    clarifying_questions: list[str]
    qualification_status: str
    clarification_status: str
    is_ready_for_scoring: bool


def _has_meaningful_input(lead: NormalizedLead) -> tuple[bool, str | None]:
    """Validate that a normalized lead contains non-trivial enquiry content."""
    form_fields = lead.source_details.get("form_fields")
    has_form_fields = isinstance(form_fields, dict) and bool(form_fields)
    has_interest = bool(lead.service_interest and lead.service_interest.strip())
    message = (lead.message or "").strip()

    if not message and not has_interest and not has_form_fields:
        return False, "Enquiry contains no message, service interest, or form fields."

    if message and not has_interest and not has_form_fields:
        alnum_count = len(_ALNUM_RE.findall(message))
        if alnum_count < 3:
            return False, "Enquiry message does not contain enough meaningful text."

    return True, None


def build_qualification_graph(agent: QualificationAgent):
    """Build and compile the LangGraph StateGraph for lead qualification."""

    def validate_input_node(state: QualificationState) -> dict[str, Any]:
        is_valid, reason = _has_meaningful_input(state["lead"])
        return {
            "is_valid_enquiry": is_valid,
            "validation_reason": reason,
        }

    def route_after_input_validation(state: QualificationState) -> str:
        return "extract" if state["is_valid_enquiry"] else "finalize_invalid"

    def extract_qualification_node(state: QualificationState) -> dict[str, Any]:
        lead = state["lead"]
        extraction, raw_output, attempts = agent.extract_qualification(lead)

        merged_contact = ExtractedContactDetails(
            name=extraction.contact_details.name or lead.name,
            email=extraction.contact_details.email or lead.email,
            phone=extraction.contact_details.phone or lead.phone,
        )
        merged_extraction = extraction.model_copy(
            update={
                "company": extraction.company or lead.company,
                "location": extraction.location or lead.location,
                "contact_details": merged_contact,
            }
        )

        if not merged_extraction.is_valid_enquiry:
            return {
                "is_valid_enquiry": False,
                "validation_reason": merged_extraction.rejection_reason
                or "Enquiry flagged as invalid or non-actionable by qualification model.",
                "extraction": merged_extraction,
                "raw_ai_output": raw_output,
                "attempts_used": attempts,
                "model_used": agent.model_name,
                "missing_critical_fields": [],
            }

        missing_critical = [
            field_name
            for field_name in CRITICAL_QUALIFICATION_FIELDS
            if getattr(merged_extraction, field_name) is None
        ]
        return {
            "is_valid_enquiry": True,
            "extraction": merged_extraction,
            "raw_ai_output": raw_output,
            "attempts_used": attempts,
            "model_used": agent.model_name,
            "missing_critical_fields": missing_critical,
        }

    def route_after_extraction(state: QualificationState) -> str:
        if not state["is_valid_enquiry"]:
            return "finalize_invalid"
        if state["missing_critical_fields"]:
            return "generate_questions"
        return "finalize_complete"

    def generate_questions_node(state: QualificationState) -> dict[str, Any]:
        extraction = state["extraction"]
        assert extraction is not None
        questions = agent.generate_clarifying_questions(
            state["lead"],
            extraction,
            state["missing_critical_fields"],
        )
        return {
            "clarifying_questions": questions,
            "qualification_status": "needs_clarification",
            "clarification_status": "pending_clarification",
            "is_ready_for_scoring": True,
        }

    def finalize_complete_node(state: QualificationState) -> dict[str, Any]:
        return {
            "clarifying_questions": [],
            "qualification_status": "qualified_complete",
            "clarification_status": "not_needed",
            "is_ready_for_scoring": True,
        }

    def finalize_invalid_node(state: QualificationState) -> dict[str, Any]:
        extraction = state.get("extraction")
        if extraction is None:
            fallback_summary = (
                state.get("validation_reason")
                or "Invalid or empty enquiry; unable to qualify."
            )
            extraction = QualificationExtractionAIResponse(
                is_valid_enquiry=False,
                rejection_reason=state.get("validation_reason"),
                summary=fallback_summary,
            )
        return {
            "extraction": extraction,
            "missing_critical_fields": [],
            "clarifying_questions": [],
            "qualification_status": "invalid_enquiry",
            "clarification_status": "invalid_enquiry",
            "is_ready_for_scoring": False,
        }

    graph = StateGraph(QualificationState)
    graph.add_node("validate_input", validate_input_node)
    graph.add_node("extract", extract_qualification_node)
    graph.add_node("generate_questions", generate_questions_node)
    graph.add_node("finalize_complete", finalize_complete_node)
    graph.add_node("finalize_invalid", finalize_invalid_node)

    graph.add_edge(START, "validate_input")
    graph.add_conditional_edges(
        "validate_input",
        route_after_input_validation,
        {
            "extract": "extract",
            "finalize_invalid": "finalize_invalid",
        },
    )
    graph.add_conditional_edges(
        "extract",
        route_after_extraction,
        {
            "generate_questions": "generate_questions",
            "finalize_complete": "finalize_complete",
            "finalize_invalid": "finalize_invalid",
        },
    )
    graph.add_edge("generate_questions", END)
    graph.add_edge("finalize_complete", END)
    graph.add_edge("finalize_invalid", END)

    return graph.compile()


def run_qualification_workflow(
    lead: NormalizedLead,
    agent: QualificationAgent | None = None,
) -> QualificationState:
    """Execute the compiled LangGraph qualification workflow for a normalized lead."""
    resolved_agent = agent or QualificationAgent()
    compiled = build_qualification_graph(resolved_agent)
    initial_state: QualificationState = {
        "lead": lead,
        "is_valid_enquiry": True,
        "validation_reason": None,
        "extraction": None,
        "raw_ai_output": {},
        "attempts_used": 0,
        "model_used": None,
        "missing_critical_fields": [],
        "clarifying_questions": [],
        "qualification_status": "pending",
        "clarification_status": "not_needed",
        "is_ready_for_scoring": False,
    }
    return compiled.invoke(initial_state)
