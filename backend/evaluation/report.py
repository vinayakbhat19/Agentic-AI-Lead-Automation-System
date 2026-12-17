"""Human-readable Markdown evaluation report generator."""

from typing import Any

from backend.evaluation.metrics import CLASSES


def _pct(value: float) -> str:
    return f"{value * 100:.1f}%"


def generate_markdown_report(report_data: dict[str, Any]) -> str:
    """Render structured evaluation results into a clear Markdown report."""
    variants = report_data["variants"]
    winner = report_data["comparison"]["recommended_variant"]
    lines: list[str] = [
        "# Prewise Agentic AI Lead Automation — Evaluation Report",
        "",
        f"- **Generated At**: {report_data['generated_at']}",
        f"- **Mode**: `{report_data['mode']}`",
        f"- **Dataset Size**: {report_data['dataset_summary']['total_cases']} labelled synthetic leads "
        "(isolated from production DB)",
        "",
        "## Dataset Breakdown",
        "",
        "| Category | Count |",
        "| --- | ---: |",
    ]
    for cat, count in report_data["dataset_summary"]["by_category"].items():
        lines.append(f"| {cat} | {count} |")

    if "by_rubric_bucket" in report_data["dataset_summary"]:
        lines.extend(
            [
                "",
                "### Assignment Minimum-Count Verification (Overlapping Labels)",
                "",
                "| Rubric Bucket | Count |",
                "| --- | ---: |",
            ]
        )
        for bucket, count in report_data["dataset_summary"]["by_rubric_bucket"].items():
            lines.append(f"| {bucket} | {count} |")

    lines.extend(
        [
            "",
            "## Prompt Variant Comparison",
            "",
            "| Metric | " + " | ".join(v["label"] for v in variants) + " |",
            "| --- | " + " | ".join("---:" for _ in variants) + " |",
        ]
    )

    metric_rows = [
        ("Classification Accuracy", lambda m: _pct(m["classification_accuracy"])),
        ("Hot-Lead Recall", lambda m: _pct(m["hot_lead_recall"])),
        ("Field-Extraction Accuracy", lambda m: _pct(m["field_extraction_accuracy"])),
        ("Routing Correctness", lambda m: _pct(m["routing_correctness"])),
        ("Duplicate-Handling Correctness", lambda m: _pct(m["duplicate_handling_correctness"])),
        ("Avg Latency (ms)", lambda m: f"{m['avg_latency_ms']:.2f}"),
        ("P95 Latency (ms)", lambda m: f"{m['p95_latency_ms']:.2f}"),
        ("Est. Cost / Lead (USD)", lambda m: f"${m['estimated_cost_per_lead_usd']:.6f}"),
    ]
    for title, fmt in metric_rows:
        row = " | ".join(fmt(v["metrics"]) for v in variants)
        lines.append(f"| {title} | {row} |")

    lines.extend(
        [
            "",
            f"### Comparison Summary — Winner: `{winner}`",
            "",
            report_data["comparison"]["rationale"],
            "",
            "### Hot-Lead Recall & Safeguards",
            "",
            report_data["hot_lead_recall_analysis"],
        ]
    )

    for variant in variants:
        m = variant["metrics"]
        lines.extend(
            [
                "",
                f"## Detailed Results: {variant['label']} (`{variant['variant_id']}`)",
                "",
                "### Confusion Matrix (Actual rows × Predicted columns)",
                "",
                "| Actual \\ Predicted | Hot | Warm | Cold |",
                "| --- | ---: | ---: | ---: |",
            ]
        )
        cm = m["confusion_matrix"]
        for actual in CLASSES:
            lines.append(
                f"| **{actual}** | {cm[actual]['Hot']} | {cm[actual]['Warm']} | {cm[actual]['Cold']} |"
            )

        lines.extend(
            [
                "",
                "### Per-Class Precision, Recall & F1",
                "",
                "| Class | Support | Precision | Recall | F1 |",
                "| --- | ---: | ---: | ---: | ---: |",
            ]
        )
        for cls_name in CLASSES:
            pc = m["per_class_metrics"][cls_name]
            lines.append(
                f"| {cls_name} | {pc['support']} | {_pct(pc['precision'])} | "
                f"{_pct(pc['recall'])} | {_pct(pc['f1'])} |"
            )

        lines.extend(["", "### Failure Analysis", ""])
        if not m["misclassified_cases"]:
            lines.append("No misclassifications or mis-routed cases observed for this variant.")
        else:
            lines.append(
                "| Case | Category | Expected | Predicted | Score | Confidence | Cause & Improvement |"
            )
            lines.append("| --- | --- | --- | --- | ---: | ---: | --- |")
            for item in m["misclassified_cases"]:
                exp = f"{item['expected_classification']} / {item['expected_routing']}"
                pred = f"{item['predicted_classification']} / {item['predicted_routing']}"
                detail = f"{item['cause']} **Fix:** {item['suggested_fix']}"
                lines.append(
                    f"| {item['case_id']} | {item['category']} | {exp} | {pred} | "
                    f"{item['score']} | {item['confidence']} | {detail} |"
                )

    lines.extend(
        [
            "",
            "---",
            "*Cost estimates use Gemini 2.5 Flash reference rates "
            "($0.15 / 1M input tokens, $0.60 / 1M output tokens) with ~4 chars/token approximation.*",
            "",
        ]
    )
    return "\n".join(lines)
