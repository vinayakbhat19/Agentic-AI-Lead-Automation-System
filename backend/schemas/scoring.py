"""Pydantic schemas for the configurable lead scoring and decision engine."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from backend.config import settings

LeadClassification = Literal["Hot", "Warm", "Cold"]
RoutingDecision = Literal[
    "priority_sales",
    "sales_follow_up",
    "human_review",
    "nurture_sequence",
]


class ScoringConfig(BaseModel):
    """Configurable weights, classification thresholds, and confidence cutoff."""

    weight_requirement: int = Field(default=settings.score_weight_requirement, ge=0, le=100)
    weight_budget: int = Field(default=settings.score_weight_budget, ge=0, le=100)
    weight_timeline: int = Field(default=settings.score_weight_timeline, ge=0, le=100)
    weight_authority: int = Field(default=settings.score_weight_authority, ge=0, le=100)
    hot_threshold: int = Field(default=settings.score_hot_threshold, ge=1, le=100)
    warm_threshold: int = Field(default=settings.score_warm_threshold, ge=0, le=99)
    min_confidence: float = Field(default=settings.score_min_confidence, ge=0.0, le=1.0)

    @model_validator(mode="after")
    def validate_thresholds_and_weights(self) -> "ScoringConfig":
        """Ensure thresholds are ordered and weights sum to 100."""
        if self.warm_threshold >= self.hot_threshold:
            raise ValueError("warm_threshold must be strictly less than hot_threshold.")
        total_weight = (
            self.weight_requirement
            + self.weight_budget
            + self.weight_timeline
            + self.weight_authority
        )
        if total_weight != 100:
            raise ValueError(f"Scoring weights must sum to 100 (got {total_weight}).")
        return self


class SignalScore(BaseModel):
    """Individual dimension evaluation contributing to the total lead score."""

    present: bool
    raw_value: str | None = None
    strength: float = Field(ge=0.0, le=1.0)
    points: int = Field(ge=0, le=100)
    max_points: int = Field(ge=0, le=100)
    ambiguous: bool = False
    reason: str


class LeadScoreRead(BaseModel):
    """Persisted scoring and routing decision record for a qualified lead."""

    model_config = ConfigDict(from_attributes=True)

    qualification_id: int
    lead_id: int
    score: int
    classification: LeadClassification
    confidence: float
    explanation: str
    signal_breakdown: dict[str, SignalScore]
    needs_human_review: bool
    routing_decision: RoutingDecision
    missing_critical_fields: list[str]
    scored_at: datetime


class LeadScoringResponse(BaseModel):
    """API response returned when scoring a qualified lead."""

    status: str
    result: LeadScoreRead
