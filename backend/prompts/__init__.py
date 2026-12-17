"""Prompt templates and system instructions."""

from backend.prompts.follow_up import (
    APPROVED_TEMPLATES,
    FOLLOW_UP_SYSTEM_PROMPT,
    OPT_OUT_FOOTER,
    build_follow_up_user_prompt,
    render_approved_follow_up,
)
from backend.prompts.qualification import (
    CLARIFICATION_SYSTEM_PROMPT,
    CORRECTION_SYSTEM_PROMPT,
    QUALIFICATION_SYSTEM_PROMPT,
    build_clarification_user_prompt,
    build_correction_prompt,
    build_extraction_user_prompt,
)

__all__ = [
    "APPROVED_TEMPLATES",
    "CLARIFICATION_SYSTEM_PROMPT",
    "CORRECTION_SYSTEM_PROMPT",
    "FOLLOW_UP_SYSTEM_PROMPT",
    "OPT_OUT_FOOTER",
    "QUALIFICATION_SYSTEM_PROMPT",
    "build_clarification_user_prompt",
    "build_correction_prompt",
    "build_extraction_user_prompt",
    "build_follow_up_user_prompt",
    "render_approved_follow_up",
]
