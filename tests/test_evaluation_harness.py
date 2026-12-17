"""Tests for the synthetic evaluation dataset, runner, metrics, and report output."""

import json
from pathlib import Path

from backend.evaluation import (
    build_synthetic_dataset,
    compute_dataset_bucket_counts,
    run_evaluation,
)


def test_synthetic_dataset_covers_all_required_categories() -> None:
    """Dataset meets assignment minimum counts across every required category and channel."""
    cases = build_synthetic_dataset()
    assert len(cases) >= 30

    categories = {c.category for c in cases}
    assert {
        "hot",
        "warm_complete",
        "warm_incomplete",
        "cold",
        "human_review",
        "noisy_real_world",
        "invalid",
        "duplicate",
    }.issubset(categories)

    buckets = compute_dataset_bucket_counts(cases)
    assert buckets["hot"] >= 5
    assert buckets["warm"] >= 5
    assert buckets["cold"] >= 5
    assert buckets["ambiguous_incomplete"] >= 5
    assert buckets["duplicate"] >= 3
    assert buckets["adversarial_sensitive"] >= 4
    assert buckets["noisy_real_world"] >= 3

    channels = {c.channel_endpoint for c in cases}
    assert channels == {"website", "instagram"}


def test_evaluation_runner_generates_json_and_markdown_without_touching_prod_db(tmp_path: Path) -> None:
    """Repeatable offline evaluation produces full metrics, comparison, and failure analysis."""
    prod_db = Path("data/prewise.db")
    prod_mtime_before = prod_db.stat().st_mtime_ns if prod_db.exists() else None

    result = run_evaluation(output_dir=tmp_path, use_live_gemini=False)

    prod_mtime_after = prod_db.stat().st_mtime_ns if prod_db.exists() else None
    assert prod_mtime_after == prod_mtime_before

    json_path = Path(result["json_report_path"])
    md_path = Path(result["markdown_report_path"])
    assert json_path.exists()
    assert md_path.exists()

    report = json.loads(json_path.read_text(encoding="utf-8"))
    assert report["mode"] == "mocked_offline"
    assert report["dataset_summary"]["total_cases"] >= 30
    bucket_summary = report["dataset_summary"]["by_rubric_bucket"]
    assert bucket_summary["hot"] >= 5
    assert bucket_summary["warm"] >= 5
    assert bucket_summary["cold"] >= 5
    assert bucket_summary["ambiguous_incomplete"] >= 5
    assert bucket_summary["duplicate"] >= 3
    assert bucket_summary["adversarial_sensitive"] >= 4
    assert bucket_summary["noisy_real_world"] >= 3
    assert len(report["variants"]) == 2

    base_variant, prod_variant = report["variants"]
    assert base_variant["variant_id"] == "baseline_v1"
    assert prod_variant["variant_id"] == "structured_guardrail_v2"

    for variant in report["variants"]:
        m = variant["metrics"]
        for required_key in (
            "classification_accuracy",
            "hot_lead_recall",
            "confusion_matrix",
            "per_class_metrics",
            "field_extraction_accuracy",
            "routing_correctness",
            "duplicate_handling_correctness",
            "avg_latency_ms",
            "estimated_cost_per_lead_usd",
            "misclassified_cases",
        ):
            assert required_key in m

    # Structured prompt v2 must outperform baseline_v1 on Hot-lead recall and accuracy
    m_base = base_variant["metrics"]
    m_prod = prod_variant["metrics"]
    assert m_prod["hot_lead_recall"] == 1.0
    assert m_prod["hot_lead_recall"] > m_base["hot_lead_recall"]
    assert m_prod["classification_accuracy"] > m_base["classification_accuracy"]
    assert m_prod["field_extraction_accuracy"] > m_base["field_extraction_accuracy"]
    assert m_prod["duplicate_handling_correctness"] == 1.0
    assert m_base["misclassified_count"] >= 3
    assert report["comparison"]["recommended_variant"] == "structured_guardrail_v2"

    md_text = md_path.read_text(encoding="utf-8")
    assert "## Prompt Variant Comparison" in md_text
    assert "### Hot-Lead Recall & Safeguards" in md_text
    assert "### Confusion Matrix" in md_text
    assert "### Per-Class Precision, Recall & F1" in md_text
    assert "### Failure Analysis" in md_text
