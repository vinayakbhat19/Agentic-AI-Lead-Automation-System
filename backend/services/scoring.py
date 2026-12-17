"""Configurable lead scoring and routing decision engine."""

from datetime import datetime, timezone
import re

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.database import commit_or_rollback
from backend.database.models import Lead, LeadQualification
from backend.schemas.scoring import (
    LeadClassification,
    LeadScoreRead,
    RoutingDecision,
    ScoringConfig,
    SignalScore,
)
from backend.services.exceptions import LeadNotFoundError, LeadOptedOutError
from backend.services.handover import (
    BLOCKING_REVIEW_STATUSES,
    detect_handover_triggers,
    flag_lead_for_human_review,
)

_BUDGET_NUM_RE = re.compile(
    r"(\d+(?:,\d{3})*(?:\.\d+)?)\s*(k|m|l|lac|lakh)?",
    re.IGNORECASE,
)


class LeadNotQualifiedError(RuntimeError):
    """Raised when scoring is requested before a lead has been qualified."""


class LeadNotScorableError(ValueError):
    """Raised when a qualification record is invalid and cannot be scored."""


def _evaluate_requirement(text: str | None, max_points: int) -> SignalScore:
    """Score requirement clarity and business intent."""
    if not text:
        return SignalScore(
            present=False,
            raw_value=None,
            strength=0.0,
            points=0,
            max_points=max_points,
            reason="Requirement missing.",
        )

    lowered = text.lower().strip()
    if len(lowered) < 4:
        strength = 0.4
        return SignalScore(
            present=True,
            raw_value=text,
            strength=strength,
            points=round(strength * max_points),
            max_points=max_points,
            ambiguous=True,
            reason="Requirement text is too brief to assess confidently.",
        )

    low_intent_terms = (
        "just looking",
        "just browsing",
        "browsing",
        "curious",
        "student",
        "homework",
        "no immediate need",
        "general info",
        "refund",
        "complaint",
        "dispute",
    )
    if any(term in lowered for term in low_intent_terms):
        strength = 0.2
        return SignalScore(
            present=True,
            raw_value=text,
            strength=strength,
            points=round(strength * max_points),
            max_points=max_points,
            reason="Low-intent or exploratory requirement.",
        )

    strong_terms = (
        "automation",
        "workflow",
        "lead",
        "agent",
        "chatbot",
        "integration",
        "pipeline",
        "qualification",
        "routing",
        "consulting",
        "system",
        "platform",
        "sales",
    )
    has_strong_acronym = bool(re.search(r"\b(ai|crm)\b", lowered))
    if has_strong_acronym or any(term in lowered for term in strong_terms) or len(lowered) >= 25:
        strength = 1.0
        return SignalScore(
            present=True,
            raw_value=text,
            strength=strength,
            points=round(strength * max_points),
            max_points=max_points,
            reason="Clear, actionable business requirement.",
        )

    strength = 0.6
    return SignalScore(
        present=True,
        raw_value=text,
        strength=strength,
        points=round(strength * max_points),
        max_points=max_points,
        reason="Brief requirement stated; could benefit from more detail.",
    )


def _parse_budget_amount(text: str) -> float | None:
    """Extract the highest numeric monetary amount in a budget string."""
    multipliers = {
        "k": 1_000.0,
        "m": 1_000_000.0,
        "l": 100_000.0,
        "lac": 100_000.0,
        "lakh": 100_000.0,
    }
    amounts: list[float] = []
    for num_str, suffix in _BUDGET_NUM_RE.findall(text):
        base = float(num_str.replace(",", ""))
        mult = multipliers.get((suffix or "").lower(), 1.0)
        amounts.append(base * mult)
    return max(amounts) if amounts else None


def _evaluate_budget(text: str | None, max_points: int) -> SignalScore:
    """Score budget readiness and size."""
    if not text:
        return SignalScore(
            present=False,
            raw_value=None,
            strength=0.0,
            points=0,
            max_points=max_points,
            reason="Budget not provided.",
        )

    lowered = text.lower().strip()
    low_terms = ("no budget", "zero", "free", "minimal", "very low", "tight budget")
    if any(term in lowered for term in low_terms):
        strength = 0.2
        return SignalScore(
            present=True,
            raw_value=text,
            strength=strength,
            points=round(strength * max_points),
            max_points=max_points,
            reason="Low or constrained budget indicated.",
        )

    amount = _parse_budget_amount(lowered)
    if amount is not None:
        if amount >= 5_000:
            strength = 1.0
            reason = "Strong budget (>= 5,000)."
        elif amount >= 1_500:
            strength = 0.6
            reason = "Moderate budget (1,500 - 4,999)."
        else:
            strength = 0.2
            reason = "Small budget (< 1,500)."
        return SignalScore(
            present=True,
            raw_value=text,
            strength=strength,
            points=round(strength * max_points),
            max_points=max_points,
            reason=reason,
        )

    if any(term in lowered for term in ("enterprise", "approved", "allocated")):
        strength = 1.0
        return SignalScore(
            present=True,
            raw_value=text,
            strength=strength,
            points=round(strength * max_points),
            max_points=max_points,
            reason="Approved or enterprise-level budget indicated.",
        )

    if any(term in lowered for term in ("moderate", "mid", "flexible")):
        strength = 0.6
        return SignalScore(
            present=True,
            raw_value=text,
            strength=strength,
            points=round(strength * max_points),
            max_points=max_points,
            reason="Moderate or flexible budget indicated.",
        )

    strength = 0.45
    return SignalScore(
        present=True,
        raw_value=text,
        strength=strength,
        points=round(strength * max_points),
        max_points=max_points,
        ambiguous=True,
        reason="Budget mentioned without a clear amount or tier.",
    )


def _evaluate_timeline(text: str | None, max_points: int) -> SignalScore:
    """Score implementation urgency based on timeline."""
    if not text:
        return SignalScore(
            present=False,
            raw_value=None,
            strength=0.0,
            points=0,
            max_points=max_points,
            reason="Timeline not provided.",
        )

    lowered = text.lower().strip()
    uncertain_terms = ("tbd", "unsure", "not sure", "depends")
    if any(term in lowered for term in uncertain_terms):
        strength = 0.4
        return SignalScore(
            present=True,
            raw_value=text,
            strength=strength,
            points=round(strength * max_points),
            max_points=max_points,
            ambiguous=True,
            reason="Timeline is uncertain.",
        )

    long_terms = (
        "next year",
        "6 months",
        "12 months",
        "no rush",
        "later",
        "someday",
        "exploratory",
    )
    if any(term in lowered for term in long_terms):
        strength = 0.2
        return SignalScore(
            present=True,
            raw_value=text,
            strength=strength,
            points=round(strength * max_points),
            max_points=max_points,
            reason="Long-term or low-urgency timeline.",
        )

    urgent_terms = (
        "immediate",
        "asap",
        "urgent",
        "right away",
        "this week",
        "next week",
        "next month",
        "1 month",
        "within a month",
        "30 days",
        "2 weeks",
        "3 weeks",
        "4 weeks",
        "q1",
        "q2",
    )
    if any(term in lowered for term in urgent_terms):
        strength = 1.0
        return SignalScore(
            present=True,
            raw_value=text,
            strength=strength,
            points=round(strength * max_points),
            max_points=max_points,
            reason="Urgent or near-term timeline.",
        )

    medium_terms = ("2 months", "3 months", "60 days", "90 days", "quarter", "q3", "q4")
    if any(term in lowered for term in medium_terms):
        strength = 0.65
        return SignalScore(
            present=True,
            raw_value=text,
            strength=strength,
            points=round(strength * max_points),
            max_points=max_points,
            reason="Medium-term timeline (2-3 months / quarter).",
        )

    strength = 0.5
    return SignalScore(
        present=True,
        raw_value=text,
        strength=strength,
        points=round(strength * max_points),
        max_points=max_points,
        ambiguous=True,
        reason="Timeline stated in non-standard format.",
    )


def _evaluate_authority(text: str | None, max_points: int) -> SignalScore:
    """Score decision-making authority of the contact."""
    if not text:
        return SignalScore(
            present=False,
            raw_value=None,
            strength=0.0,
            points=0,
            max_points=max_points,
            reason="Decision-making authority not provided.",
        )

    lowered = text.lower().strip()
    non_decision_terms = ("intern", "student", "assistant", "researching", "no authority", "need approval")
    if any(term in lowered for term in non_decision_terms):
        strength = 0.2
        return SignalScore(
            present=True,
            raw_value=text,
            strength=strength,
            points=round(strength * max_points),
            max_points=max_points,
            reason="Non-decision-maker or requires external approval.",
        )

    decision_maker_terms = (
        "founder",
        "co-founder",
        "vice president",
        "director",
        "head of",
        "owner",
        "partner",
        "president",
        "decision maker",
        "final say",
    )
    has_exec_acronym = bool(re.search(r"\b(ceo|cto|coo|cfo|cmo|vp)\b", lowered))
    if has_exec_acronym or any(term in lowered for term in decision_maker_terms):
        strength = 1.0
        return SignalScore(
            present=True,
            raw_value=text,
            strength=strength,
            points=round(strength * max_points),
            max_points=max_points,
            reason="Executive or primary decision-maker.",
        )

    influencer_terms = ("manager", "lead", "operations", "consultant", "evaluating", "coordinator")
    if any(term in lowered for term in influencer_terms):
        strength = 0.6
        return SignalScore(
            present=True,
            raw_value=text,
            strength=strength,
            points=round(strength * max_points),
            max_points=max_points,
            reason="Manager or key internal evaluator.",
        )

    strength = 0.5
    return SignalScore(
        present=True,
        raw_value=text,
        strength=strength,
        points=round(strength * max_points),
        max_points=max_points,
        ambiguous=True,
        reason="Authority role unclear.",
    )


def classify_and_route(
    *,
    score: int,
    confidence: float,
    missing_critical_fields: list[str],
    qualification_status: str,
    config: ScoringConfig,
) -> tuple[LeadClassification, bool, RoutingDecision, list[str]]:
    """Apply configurable thresholds and incomplete/low-confidence safeguards."""
    is_incomplete = bool(missing_critical_fields) or qualification_status == "needs_clarification"
    is_low_confidence = confidence < config.min_confidence

    if score >= config.hot_threshold:
        raw_class: LeadClassification = "Hot"
    elif score >= config.warm_threshold:
        raw_class = "Warm"
    else:
        raw_class = "Cold"

    notes: list[str] = []
    if is_incomplete or is_low_confidence:
        # Never auto-classify incomplete or low-confidence leads as Cold
        final_class: LeadClassification = "Warm" if raw_class == "Cold" else raw_class
        needs_human_review = True
        routing: RoutingDecision = "human_review"
        if is_incomplete:
            notes.append(
                f"incomplete qualification (missing {', '.join(missing_critical_fields)})"
            )
        if is_low_confidence:
            notes.append(
                f"low confidence ({confidence:.2f} < {config.min_confidence:.2f})"
            )
        notes.append("routed for human review instead of auto-classifying as Cold")
        return final_class, needs_human_review, routing, notes

    if raw_class == "Hot":
        return "Hot", False, "priority_sales", ["high-intent signals meet Hot threshold"]
    if raw_class == "Warm":
        return "Warm", False, "sales_follow_up", ["moderate signals meet Warm threshold"]
    return "Cold", False, "nurture_sequence", ["complete signals scored below Warm threshold"]


def evaluate_qualification_score(
    qualification: LeadQualification,
    lead: Lead,
    *,
    config: ScoringConfig | None = None,
) -> tuple[
    int,
    LeadClassification,
    float,
    str,
    dict[str, SignalScore],
    bool,
    RoutingDecision,
]:
    """Compute score, classification, confidence, explanation, and routing decision."""
    cfg = config or ScoringConfig()

    breakdown: dict[str, SignalScore] = {
        "requirement": _evaluate_requirement(qualification.requirement, cfg.weight_requirement),
        "budget": _evaluate_budget(qualification.budget, cfg.weight_budget),
        "timeline": _evaluate_timeline(qualification.timeline, cfg.weight_timeline),
        "decision_authority": _evaluate_authority(
            qualification.decision_authority,
            cfg.weight_authority,
        ),
    }

    total_score = min(100, sum(signal.points for signal in breakdown.values()))

    # Compute confidence from completeness of key signals & contactability
    confidence = 0.0
    if breakdown["requirement"].present:
        confidence += 0.30
    if breakdown["budget"].present:
        confidence += 0.25
    if breakdown["timeline"].present:
        confidence += 0.25
    if breakdown["decision_authority"].present:
        confidence += 0.10

    contact_dict = qualification.contact_details or {}
    has_direct_contact = bool(
        lead.email
        or lead.phone
        or contact_dict.get("email")
        or contact_dict.get("phone")
    )
    if has_direct_contact:
        confidence += 0.10

    ambiguous_count = sum(1 for s in breakdown.values() if s.ambiguous)
    confidence = round(max(0.0, min(1.0, confidence - (0.10 * ambiguous_count))), 2)

    missing_critical = list(qualification.missing_critical_fields or [])
    classification, needs_human_review, routing, decision_notes = classify_and_route(
        score=total_score,
        confidence=confidence,
        missing_critical_fields=missing_critical,
        qualification_status=qualification.status,
        config=cfg,
    )

    signal_parts = [
        f"{name}={sig.points}/{sig.max_points} ({sig.reason.rstrip('.')})"
        for name, sig in breakdown.items()
    ]
    explanation = (
        f"Classified as {classification} (score {total_score}/100, confidence {confidence:.2f}; "
        f"{'; '.join(decision_notes)}). Signals: {', '.join(signal_parts)}."
    )

    return (
        total_score,
        classification,
        confidence,
        explanation,
        breakdown,
        needs_human_review,
        routing,
    )


def _to_score_read(record: LeadQualification) -> LeadScoreRead:
    """Map a scored LeadQualification ORM record to LeadScoreRead."""
    breakdown = {
        key: SignalScore.model_validate(val)
        for key, val in (record.signal_breakdown or {}).items()
    }
    return LeadScoreRead(
        qualification_id=record.id,
        lead_id=record.lead_id,
        score=record.score or 0,
        classification=record.classification or "Warm",
        confidence=record.confidence if record.confidence is not None else 0.0,
        explanation=record.scoring_explanation or "",
        signal_breakdown=breakdown,
        needs_human_review=record.needs_human_review,
        routing_decision=record.routing_decision or "human_review",
        missing_critical_fields=list(record.missing_critical_fields or []),
        scored_at=record.scored_at or record.updated_at,
    )


def score_lead(
    db: Session,
    lead_id: int,
    *,
    config: ScoringConfig | None = None,
) -> LeadScoreRead:
    """Score the latest qualification of a lead and persist the decision in the database."""
    lead = db.get(Lead, lead_id)
    if lead is None:
        raise LeadNotFoundError(f"Lead {lead_id} not found.")
    if lead.is_opted_out:
        raise LeadOptedOutError(
            f"Lead {lead_id} has opted out of communications; automated scoring is blocked."
        )

    qualification = db.scalar(
        select(LeadQualification)
        .where(LeadQualification.lead_id == lead_id)
        .order_by(LeadQualification.created_at.desc(), LeadQualification.id.desc())
        .limit(1)
    )
    if qualification is None:
        raise LeadNotQualifiedError(
            f"Lead {lead_id} has not been qualified yet. Run qualification first."
        )
    if not qualification.is_ready_for_scoring or qualification.status == "invalid_enquiry":
        raise LeadNotScorableError(
            f"Lead {lead_id} qualification is marked '{qualification.status}' and cannot be scored."
        )

    (
        total_score,
        classification,
        confidence,
        explanation,
        breakdown,
        needs_human_review,
        routing_decision,
    ) = evaluate_qualification_score(qualification, lead, config=config)

    cfg = config or ScoringConfig()
    combined_text = " ".join(
        part
        for part in (
            lead.latest_message,
            qualification.requirement,
            qualification.summary,
            *(evt.message_text for evt in lead.events if evt.message_text),
        )
        if part
    )
    content_trigger = detect_handover_triggers(combined_text)
    existing_review_status = lead.review_status
    has_blocking_review = existing_review_status in BLOCKING_REVIEW_STATUSES

    if has_blocking_review:
        # Preserve existing review_status (pending_review/in_review/escalated/resolved_manually)
        # while enforcing human-review routing and sensitive-lead Cold protection.
        needs_human_review = True
        routing_decision = "human_review"
        if content_trigger is not None:
            _cat, reason, _prio = content_trigger
            if classification == "Cold":
                classification = "Warm"
            explanation = f"{explanation} Human-review protection active: {reason}."
        elif lead.requires_human_review and classification == "Cold":
            classification = "Warm"
    elif content_trigger is not None:
        category, reason, priority = content_trigger
        flag_lead_for_human_review(
            lead,
            category=category,
            reason=reason,
            priority=priority,
        )
        needs_human_review = True
        routing_decision = "human_review"
        if classification == "Cold":
            classification = "Warm"
        explanation = f"{explanation} Escalated for human review: {reason}."
    elif lead.requires_human_review:
        needs_human_review = True
        routing_decision = "human_review"
        if classification == "Cold":
            classification = "Warm"
    elif needs_human_review and lead.review_status not in ("cleared", "resolved_manually"):
        if confidence < cfg.min_confidence:
            flag_lead_for_human_review(
                lead,
                category="low_confidence",
                reason=f"Low scoring confidence ({confidence:.2f} < {cfg.min_confidence:.2f}).",
                priority="normal",
            )
        elif qualification.missing_critical_fields:
            missing_list = ", ".join(qualification.missing_critical_fields)
            flag_lead_for_human_review(
                lead,
                category="incomplete_qualification",
                reason=f"Incomplete qualification (missing {missing_list}).",
                priority="normal",
            )

    now = datetime.now(timezone.utc)
    qualification.score = total_score
    qualification.classification = classification
    qualification.confidence = confidence
    qualification.scoring_explanation = explanation
    qualification.signal_breakdown = {
        key: sig.model_dump() for key, sig in breakdown.items()
    }
    qualification.needs_human_review = needs_human_review
    qualification.routing_decision = routing_decision
    qualification.scored_at = now

    if not lead.is_opted_out:
        if existing_review_status == "resolved_manually":
            lead.status = "resolved_manually"
        elif has_blocking_review or needs_human_review:
            lead.status = "human_review"
        else:
            lead.status = classification.lower()

    commit_or_rollback(db)
    db.refresh(qualification)
    return _to_score_read(qualification)


def get_lead_score(db: Session, lead_id: int) -> LeadScoreRead | None:
    """Return the latest stored score for a lead, or None if not yet scored."""
    qualification = db.scalar(
        select(LeadQualification)
        .where(
            LeadQualification.lead_id == lead_id,
            LeadQualification.scored_at.is_not(None),
        )
        .order_by(LeadQualification.scored_at.desc(), LeadQualification.id.desc())
        .limit(1)
    )
    return _to_score_read(qualification) if qualification is not None else None


def list_lead_scores(
    db: Session,
    *,
    classification: str | None = None,
    needs_human_review: bool | None = None,
    limit: int = 50,
    offset: int = 0,
) -> list[LeadScoreRead]:
    """List scored qualifications with optional classification/review filters."""
    stmt = select(LeadQualification).where(LeadQualification.scored_at.is_not(None))
    if classification:
        stmt = stmt.where(LeadQualification.classification == classification)
    if needs_human_review is not None:
        stmt = stmt.where(LeadQualification.needs_human_review == needs_human_review)
    stmt = (
        stmt.order_by(LeadQualification.scored_at.desc(), LeadQualification.id.desc())
        .offset(offset)
        .limit(limit)
    )
    return [_to_score_read(item) for item in db.scalars(stmt).all()]
