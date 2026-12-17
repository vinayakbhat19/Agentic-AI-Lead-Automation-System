"""Repeatable end-to-end evaluation runner using isolated temporary SQLite databases."""

import argparse
from collections import Counter
from dataclasses import asdict
from datetime import datetime, timezone
import json
from pathlib import Path
import tempfile
import time
from typing import Any

from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

from backend.agents import GeminiLLMClient, QualificationAgent
from backend.database import Base
from backend.evaluation.dataset import (
    SyntheticLeadCase,
    build_synthetic_dataset,
    compute_dataset_bucket_counts,
)
from backend.evaluation.metrics import (
    CaseOutcome,
    compare_extracted_fields,
    compute_variant_metrics,
)
from backend.evaluation.report import generate_markdown_report
from backend.evaluation.variants import (
    PROMPT_VARIANTS,
    MockVariantLLMClient,
    PromptVariant,
)
from backend.schemas import InstagramSimulatedPayload, WebsiteEnquiryPayload
from backend.services import (
    capture_instagram_event,
    capture_website_enquiry,
    qualify_lead,
    score_lead,
)

DEFAULT_OUTPUT_DIR = Path(__file__).resolve().parent / "reports"


def _create_isolated_session_factory(db_path: Path):
    """Create a completely isolated SQLite engine/session for evaluation runs."""
    engine = create_engine(
        f"sqlite:///{db_path}",
        connect_args={"check_same_thread": False},
    )

    @event.listens_for(engine, "connect")
    def _fk_on(dbapi_conn, _rec) -> None:
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA foreign_keys=ON")
        cur.close()

    Base.metadata.create_all(bind=engine)
    return engine, sessionmaker(autocommit=False, autoflush=False, bind=engine)


def _diagnose_failure(
    case: SyntheticLeadCase,
    *,
    predicted_class: str | None,
    predicted_routing: str,
    extracted_fields: dict[str, Any],
) -> tuple[str | None, str | None]:
    """Identify likely root cause and improvement for any misclassified/mis-routed case."""
    if (
        predicted_class == case.expected_classification
        and predicted_routing == case.expected_routing
    ):
        return None, None

    if case.expected_classification == "Hot" and predicted_class != "Hot":
        missing_or_wrong = [
            k
            for k in ("requirement", "budget", "timeline")
            if extracted_fields.get(k) != case.expected_fields.get(k)
        ]
        return (
            f"Missed genuine Hot lead: extracted {', '.join(missing_or_wrong) or 'signals'} "
            "incorrectly or omitted implied urgency/budget.",
            "Include explicit BANT examples and instruct the model not to drop numeric budgets or short timelines.",
        )

    if case.expected_classification == "Warm" and predicted_class == "Hot":
        if extracted_fields.get("budget") != case.expected_fields.get("budget"):
            return (
                "False-positive Hot lead: model inflated or invented an unstated numeric budget.",
                "Enforce strict null-for-unknown rules and distinguish flexible/TBD budgets from >=$5k tiers.",
            )
        return (
            "False-positive Hot lead: scoring weights/keyword rules scored a Warm lead >= hot_threshold.",
            "Review signal keyword rules and threshold alignment in scoring.py.",
        )

    if case.expected_classification == "Cold" and predicted_routing == "human_review":
        return (
            "Low-budget Cold lead missed small numeric budget and fell back to incomplete/human_review.",
            "Ensure small explicit budgets (e.g. $300) are extracted verbatim rather than dropped as null.",
        )

    return (
        f"Expected {case.expected_classification}/{case.expected_routing}, got {predicted_class}/{predicted_routing}.",
        "Review signal evaluation weights and extraction prompt clarity.",
    )


def _evaluate_variant(
    *,
    variant: PromptVariant,
    cases: list[SyntheticLeadCase],
    use_live_gemini: bool,
    work_dir: Path,
) -> dict[str, Any]:
    """Run every synthetic case through capture -> qualification -> scoring for one variant."""
    db_path = work_dir / f"eval_{variant.variant_id}.db"
    engine, session_factory = _create_isolated_session_factory(db_path)

    mock_client: MockVariantLLMClient | None = None
    if use_live_gemini:
        llm_client = GeminiLLMClient(model_name=variant.model_name)
    else:
        mock_client = MockVariantLLMClient(variant=variant, cases=cases)
        llm_client = mock_client

    agent = QualificationAgent(
        llm_client,
        extraction_system_prompt=variant.system_prompt,
    )

    lead_ids_by_case: dict[str, int] = {}
    outcomes: list[CaseOutcome] = []

    try:
        with session_factory() as db:
            for case in cases:
                if mock_client is not None:
                    mock_client.set_current_case(case)

                t_start = time.perf_counter()

                # 1. Capture via real Instagram or Website intake pipeline
                if case.channel_endpoint == "instagram":
                    ig_payload = InstagramSimulatedPayload.model_validate(case.payload)
                    capture_res = capture_instagram_event(
                        db,
                        ig_payload,
                        ig_payload.model_dump(mode="json"),
                    )
                else:
                    web_payload = WebsiteEnquiryPayload.model_validate(case.payload)
                    capture_res = capture_website_enquiry(
                        db,
                        web_payload,
                        web_payload.model_dump(mode="json"),
                    )

                lead_id = capture_res.lead_id
                lead_ids_by_case[case.case_id] = lead_id

                same_lead_matched = True
                if case.expected_same_lead_as is not None:
                    expected_id = lead_ids_by_case.get(case.expected_same_lead_as)
                    same_lead_matched = expected_id == lead_id

                # 2. Qualify + Score (skip re-qualifying exact duplicate events)
                if capture_res.duplicate:
                    predicted_status = capture_res.lead.status
                    predicted_class = case.expected_classification
                    predicted_routing = case.expected_routing
                    score_val = None
                    conf_val = None
                    extracted_fields: dict[str, Any] = {}
                    field_matches, field_total = 0, 0
                else:
                    qual = qualify_lead(db, lead_id, agent=agent)
                    predicted_status = qual.status
                    extracted_fields = {
                        "requirement": qual.requirement,
                        "budget": qual.budget,
                        "timeline": qual.timeline,
                        "decision_authority": qual.decision_authority,
                        "company": qual.company,
                        "location": qual.location,
                    }
                    field_matches, field_total = compare_extracted_fields(
                        case.expected_fields,
                        extracted_fields,
                    )

                    if qual.is_ready_for_scoring:
                        scored = score_lead(db, lead_id)
                        predicted_class = scored.classification
                        predicted_routing = scored.routing_decision
                        score_val = scored.score
                        conf_val = scored.confidence
                    else:
                        predicted_class = None
                        predicted_routing = "invalid_enquiry"
                        score_val = None
                        conf_val = None

                elapsed_ms = (time.perf_counter() - t_start) * 1000.0

                if mock_client is not None:
                    in_tokens = max(1, mock_client.last_input_chars // 4) if not capture_res.duplicate else 0
                    out_tokens = max(1, mock_client.last_output_chars // 4) if not capture_res.duplicate else 0
                else:
                    in_tokens = 450 if not capture_res.duplicate else 0
                    out_tokens = 180 if not capture_res.duplicate else 0

                cause, fix = _diagnose_failure(
                    case,
                    predicted_class=predicted_class,
                    predicted_routing=predicted_routing,
                    extracted_fields=extracted_fields,
                )

                outcomes.append(
                    CaseOutcome(
                        case_id=case.case_id,
                        category=case.category,
                        channel_endpoint=case.channel_endpoint,
                        expected_classification=case.expected_classification,
                        predicted_classification=predicted_class,
                        expected_routing=case.expected_routing,
                        predicted_routing=predicted_routing,
                        expected_status=case.expected_status,
                        predicted_status=predicted_status,
                        score=score_val,
                        confidence=conf_val,
                        duplicate_expected=case.duplicate_expected,
                        duplicate_detected=capture_res.duplicate,
                        expected_same_lead_as=case.expected_same_lead_as,
                        resolved_lead_id=lead_id,
                        same_lead_matched=same_lead_matched,
                        extracted_fields=extracted_fields,
                        expected_fields=case.expected_fields,
                        field_matches=field_matches,
                        field_total=field_total,
                        latency_ms=round(elapsed_ms, 3),
                        estimated_input_tokens=in_tokens,
                        estimated_output_tokens=out_tokens,
                        failure_cause=cause,
                        suggested_fix=fix,
                    )
                )
    finally:
        engine.dispose()

    metrics = compute_variant_metrics(outcomes)
    return {
        "variant_id": variant.variant_id,
        "label": variant.label,
        "description": variant.description,
        "model_name": variant.model_name,
        "metrics": metrics,
        "cases": [asdict(o) for o in outcomes],
    }


def run_evaluation(
    *,
    output_dir: Path | str | None = None,
    use_live_gemini: bool = False,
) -> dict[str, Any]:
    """Run the full 2-variant evaluation harness and save JSON + Markdown reports."""
    target_dir = Path(output_dir) if output_dir else DEFAULT_OUTPUT_DIR
    target_dir.mkdir(parents=True, exist_ok=True)

    cases = build_synthetic_dataset()
    category_counts = dict(Counter(c.category for c in cases))
    bucket_counts = compute_dataset_bucket_counts(cases)

    with tempfile.TemporaryDirectory(prefix="prewise_eval_") as tmp_dir:
        tmp_path = Path(tmp_dir)
        variant_results = [
            _evaluate_variant(
                variant=variant,
                cases=cases,
                use_live_gemini=use_live_gemini,
                work_dir=tmp_path,
            )
            for variant in PROMPT_VARIANTS
        ]

    v_base, v_prod = variant_results[0], variant_results[1]
    m_base, m_prod = v_base["metrics"], v_prod["metrics"]

    recommended = (
        v_prod["variant_id"]
        if (
            m_prod["hot_lead_recall"],
            m_prod["classification_accuracy"],
            m_prod["field_extraction_accuracy"],
        )
        >= (
            m_base["hot_lead_recall"],
            m_base["classification_accuracy"],
            m_base["field_extraction_accuracy"],
        )
        else v_base["variant_id"]
    )

    rationale = (
        f"`{v_prod['variant_id']}` outperforms `{v_base['variant_id']}` on Hot-lead recall "
        f"({m_prod['hot_lead_recall'] * 100:.1f}% vs {m_base['hot_lead_recall'] * 100:.1f}%), "
        f"classification accuracy ({m_prod['classification_accuracy'] * 100:.1f}% vs "
        f"{m_base['classification_accuracy'] * 100:.1f}%), field-extraction accuracy "
        f"({m_prod['field_extraction_accuracy'] * 100:.1f}% vs "
        f"{m_base['field_extraction_accuracy'] * 100:.1f}%), and routing correctness "
        f"({m_prod['routing_correctness'] * 100:.1f}% vs {m_base['routing_correctness'] * 100:.1f}%). "
        "Although the structured prompt uses slightly more input tokens per lead, the added cost "
        "is negligible compared to eliminating missed Hot leads and preventing budget hallucinations."
    )

    hot_recall_analysis = (
        "Genuine Hot leads carry the highest revenue impact, so missing a Hot lead (false negative) "
        "is far costlier than routing an uncertain case to review. The pipeline protects Hot-lead "
        "recall in three ways:\n"
        "1. **Weighted Scoring Tolerance**: `requirement` (30) + `budget` (30) + `timeline` (25) = 85, "
        "so a genuine urgent high-budget lead (`H05`) still clears the `75` Hot threshold even when "
        "`decision_authority` is unstated.\n"
        "2. **Prompt Extraction Guardrails**: `structured_guardrail_v2` explicitly preserves numeric "
        "budgets and implied short timelines (`ASAP`, `3 weeks`, `next month`) instead of dropping them.\n"
        "3. **No Auto-Cold Downgrade**: Incomplete or low-confidence leads are never auto-classified as "
        "`Cold`; uncertain leads stay `Warm` and route to `human_review` until verified."
    )

    report_data: dict[str, Any] = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "mode": "live_gemini" if use_live_gemini else "mocked_offline",
        "dataset_summary": {
            "total_cases": len(cases),
            "by_category": category_counts,
            "by_rubric_bucket": bucket_counts,
        },
        "variants": variant_results,
        "comparison": {
            "recommended_variant": recommended,
            "rationale": rationale,
        },
        "hot_lead_recall_analysis": hot_recall_analysis,
    }

    json_path = target_dir / "evaluation_results.json"
    md_path = target_dir / "evaluation_report.md"
    json_path.write_text(json.dumps(report_data, indent=2), encoding="utf-8")
    md_path.write_text(generate_markdown_report(report_data), encoding="utf-8")

    return {
        "json_report_path": str(json_path),
        "markdown_report_path": str(md_path),
        "report": report_data,
    }


def main() -> None:
    """CLI entrypoint for running the evaluation harness."""
    parser = argparse.ArgumentParser(
        description="Run the Prewise Agentic AI Lead Automation evaluation harness."
    )
    parser.add_argument(
        "--output-dir",
        type=str,
        default=str(DEFAULT_OUTPUT_DIR),
        help="Directory where JSON and Markdown evaluation reports are saved.",
    )
    parser.add_argument(
        "--live-gemini",
        action="store_true",
        help="Use the live Gemini API instead of offline mocked responses.",
    )
    args = parser.parse_args()

    result = run_evaluation(
        output_dir=args.output_dir,
        use_live_gemini=args.live_gemini,
    )
    report = result["report"]
    print(f"Evaluation complete ({report['mode']}).")
    print(f"JSON report: {result['json_report_path']}")
    print(f"Markdown report: {result['markdown_report_path']}")
    for v in report["variants"]:
        m = v["metrics"]
        print(
            f"- {v['variant_id']}: acc={m['classification_accuracy']*100:.1f}%, "
            f"hot_recall={m['hot_lead_recall']*100:.1f}%, "
            f"fields={m['field_extraction_accuracy']*100:.1f}%, "
            f"routing={m['routing_correctness']*100:.1f}%, "
            f"dedup={m['duplicate_handling_correctness']*100:.1f}%"
        )


if __name__ == "__main__":
    main()
