"""Metrics computation for lead qualification, scoring, routing, and deduplication."""

from dataclasses import dataclass
from typing import Any

CLASSES = ("Hot", "Warm", "Cold")
EXTRACTION_FIELDS = (
    "requirement",
    "budget",
    "timeline",
    "decision_authority",
    "company",
    "location",
)

# Gemini 2.5 Flash reference pricing (USD per 1M tokens) for estimation
_INPUT_COST_PER_1M = 0.15
_OUTPUT_COST_PER_1M = 0.60


@dataclass
class CaseOutcome:
    """Recorded evaluation result for a single synthetic lead case."""

    case_id: str
    category: str
    channel_endpoint: str
    expected_classification: str | None
    predicted_classification: str | None
    expected_routing: str
    predicted_routing: str
    expected_status: str
    predicted_status: str
    score: int | None
    confidence: float | None
    duplicate_expected: bool
    duplicate_detected: bool
    expected_same_lead_as: str | None
    resolved_lead_id: int
    same_lead_matched: bool
    extracted_fields: dict[str, Any]
    expected_fields: dict[str, Any]
    field_matches: int
    field_total: int
    latency_ms: float
    estimated_input_tokens: int
    estimated_output_tokens: int
    failure_cause: str | None = None
    suggested_fix: str | None = None


def _normalize_field_value(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip().lower()
    return text if text else None


def compare_extracted_fields(
    expected: dict[str, Any],
    predicted: dict[str, Any],
) -> tuple[int, int]:
    """Compare expected vs predicted qualification fields; return (matched, total)."""
    if not expected:
        return 0, 0
    matched = 0
    total = 0
    for field_name in EXTRACTION_FIELDS:
        if field_name not in expected:
            continue
        total += 1
        exp_val = _normalize_field_value(expected[field_name])
        pred_val = _normalize_field_value(predicted.get(field_name))
        if exp_val is None and pred_val is None:
            matched += 1
        elif exp_val is not None and pred_val is not None:
            if exp_val == pred_val or exp_val in pred_val or pred_val in exp_val:
                matched += 1
    return matched, total


def estimate_cost_usd(input_tokens: int, output_tokens: int) -> float:
    """Estimate Gemini API cost in USD from approximate input/output token counts."""
    input_cost = (input_tokens / 1_000_000.0) * _INPUT_COST_PER_1M
    output_cost = (output_tokens / 1_000_000.0) * _OUTPUT_COST_PER_1M
    return round(input_cost + output_cost, 8)


def compute_variant_metrics(outcomes: list[CaseOutcome]) -> dict[str, Any]:
    """Compute classification, confusion matrix, extraction, routing, dedup, latency, and cost."""
    scorable = [
        o for o in outcomes if not o.duplicate_expected and o.expected_classification in CLASSES
    ]
    cls_correct = sum(
        1 for o in scorable if o.predicted_classification == o.expected_classification
    )
    classification_accuracy = round(cls_correct / len(scorable), 4) if scorable else 0.0

    # Confusion matrix: actual -> predicted -> count
    confusion_matrix: dict[str, dict[str, int]] = {
        actual: {pred: 0 for pred in CLASSES} for actual in CLASSES
    }
    for o in scorable:
        actual = o.expected_classification
        pred = o.predicted_classification
        if actual in CLASSES and pred in CLASSES:
            confusion_matrix[actual][pred] += 1

    per_class: dict[str, dict[str, float | int]] = {}
    for cls_name in CLASSES:
        tp = confusion_matrix[cls_name][cls_name]
        fp = sum(confusion_matrix[other][cls_name] for other in CLASSES if other != cls_name)
        fn = sum(confusion_matrix[cls_name][other] for other in CLASSES if other != cls_name)
        precision = round(tp / (tp + fp), 4) if (tp + fp) else 0.0
        recall = round(tp / (tp + fn), 4) if (tp + fn) else 0.0
        f1 = (
            round(2 * precision * recall / (precision + recall), 4)
            if (precision + recall)
            else 0.0
        )
        per_class[cls_name] = {
            "support": tp + fn,
            "tp": tp,
            "fp": fp,
            "fn": fn,
            "precision": precision,
            "recall": recall,
            "f1": f1,
        }

    # Field extraction accuracy across non-duplicate valid cases
    total_fields = sum(o.field_total for o in outcomes if not o.duplicate_expected)
    matched_fields = sum(o.field_matches for o in outcomes if not o.duplicate_expected)
    field_extraction_accuracy = (
        round(matched_fields / total_fields, 4) if total_fields else 0.0
    )

    # Routing correctness across all non-duplicate cases (including invalid_enquiry)
    non_dup = [o for o in outcomes if not o.duplicate_expected]
    routing_correct = sum(1 for o in non_dup if o.predicted_routing == o.expected_routing)
    routing_correctness = round(routing_correct / len(non_dup), 4) if non_dup else 0.0

    # Duplicate-handling & cross-channel merge correctness across all cases
    dup_checks = [
        o for o in outcomes if o.duplicate_expected or o.expected_same_lead_as is not None
    ]
    dup_correct = sum(
        1
        for o in dup_checks
        if (o.duplicate_detected == o.duplicate_expected) and o.same_lead_matched
    )
    duplicate_correctness = round(dup_correct / len(dup_checks), 4) if dup_checks else 0.0

    # Overall duplicate-flag accuracy across all cases too
    all_dup_flag_correct = sum(
        1 for o in outcomes if o.duplicate_detected == o.duplicate_expected
    )

    latencies = sorted(o.latency_ms for o in outcomes)
    avg_latency_ms = round(sum(latencies) / len(latencies), 3) if latencies else 0.0
    p95_idx = min(len(latencies) - 1, int(0.95 * len(latencies))) if latencies else 0
    p95_latency_ms = round(latencies[p95_idx], 3) if latencies else 0.0

    total_in_tokens = sum(o.estimated_input_tokens for o in outcomes)
    total_out_tokens = sum(o.estimated_output_tokens for o in outcomes)
    total_cost_usd = estimate_cost_usd(total_in_tokens, total_out_tokens)
    cost_per_lead_usd = round(total_cost_usd / len(outcomes), 8) if outcomes else 0.0

    misclassified = [
        {
            "case_id": o.case_id,
            "category": o.category,
            "channel": o.channel_endpoint,
            "expected_classification": o.expected_classification,
            "predicted_classification": o.predicted_classification,
            "expected_routing": o.expected_routing,
            "predicted_routing": o.predicted_routing,
            "score": o.score,
            "confidence": o.confidence,
            "cause": o.failure_cause or "Signal mismatch or extraction error.",
            "suggested_fix": o.suggested_fix or "Refine prompt instructions and threshold tuning.",
        }
        for o in non_dup
        if (
            o.predicted_classification != o.expected_classification
            or o.predicted_routing != o.expected_routing
        )
    ]

    return {
        "total_cases": len(outcomes),
        "scorable_cases": len(scorable),
        "classification_accuracy": classification_accuracy,
        "hot_lead_recall": per_class["Hot"]["recall"],
        "confusion_matrix": confusion_matrix,
        "per_class_metrics": per_class,
        "field_extraction_accuracy": field_extraction_accuracy,
        "matched_fields": matched_fields,
        "total_fields": total_fields,
        "routing_correctness": routing_correctness,
        "duplicate_handling_correctness": duplicate_correctness,
        "all_cases_duplicate_flag_accuracy": round(
            all_dup_flag_correct / len(outcomes), 4
        )
        if outcomes
        else 0.0,
        "avg_latency_ms": avg_latency_ms,
        "p95_latency_ms": p95_latency_ms,
        "total_duration_ms": round(sum(latencies), 3),
        "estimated_input_tokens": total_in_tokens,
        "estimated_output_tokens": total_out_tokens,
        "total_estimated_cost_usd": total_cost_usd,
        "estimated_cost_per_lead_usd": cost_per_lead_usd,
        "misclassified_count": len(misclassified),
        "misclassified_cases": misclassified,
    }
