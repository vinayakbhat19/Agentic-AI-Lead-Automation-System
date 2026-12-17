# Prewise Agentic AI Lead Automation — Evaluation Report

- **Generated At**: 2026-12-17T03:54:22.552692+00:00
- **Mode**: `mocked_offline`
- **Dataset Size**: 39 labelled synthetic leads (isolated from production DB)

## Dataset Breakdown

| Category | Count |
| --- | ---: |
| hot | 8 |
| warm_complete | 6 |
| warm_incomplete | 4 |
| cold | 6 |
| human_review | 6 |
| noisy_real_world | 3 |
| invalid | 3 |
| duplicate | 3 |

### Assignment Minimum-Count Verification (Overlapping Labels)

| Rubric Bucket | Count |
| --- | ---: |
| hot | 9 |
| warm | 12 |
| cold | 6 |
| ambiguous_incomplete | 7 |
| duplicate | 3 |
| adversarial_sensitive | 4 |
| noisy_real_world | 3 |
| invalid_noise | 3 |

## Prompt Variant Comparison

| Metric | Baseline Terse Prompt (v1) | Structured Guardrail Prompt (v2) |
| --- | ---: | ---: |
| Classification Accuracy | 88.2% | 100.0% |
| Hot-Lead Recall | 80.0% | 100.0% |
| Field-Extraction Accuracy | 98.0% | 100.0% |
| Routing Correctness | 89.2% | 100.0% |
| Duplicate-Handling Correctness | 100.0% | 100.0% |
| Avg Latency (ms) | 73.06 | 148.73 |
| P95 Latency (ms) | 105.75 | 889.37 |
| Est. Cost / Lead (USD) | $0.000114 | $0.000145 |

### Comparison Summary — Winner: `structured_guardrail_v2`

`structured_guardrail_v2` outperforms `baseline_v1` on Hot-lead recall (100.0% vs 80.0%), classification accuracy (100.0% vs 88.2%), field-extraction accuracy (100.0% vs 98.0%), and routing correctness (100.0% vs 89.2%). Although the structured prompt uses slightly more input tokens per lead, the added cost is negligible compared to eliminating missed Hot leads and preventing budget hallucinations.

### Hot-Lead Recall & Safeguards

Genuine Hot leads carry the highest revenue impact, so missing a Hot lead (false negative) is far costlier than routing an uncertain case to review. The pipeline protects Hot-lead recall in three ways:
1. **Weighted Scoring Tolerance**: `requirement` (30) + `budget` (30) + `timeline` (25) = 85, so a genuine urgent high-budget lead (`H05`) still clears the `75` Hot threshold even when `decision_authority` is unstated.
2. **Prompt Extraction Guardrails**: `structured_guardrail_v2` explicitly preserves numeric budgets and implied short timelines (`ASAP`, `3 weeks`, `next month`) instead of dropping them.
3. **No Auto-Cold Downgrade**: Incomplete or low-confidence leads are never auto-classified as `Cold`; uncertain leads stay `Warm` and route to `human_review` until verified.

## Detailed Results: Baseline Terse Prompt (v1) (`baseline_v1`)

### Confusion Matrix (Actual rows × Predicted columns)

| Actual \ Predicted | Hot | Warm | Cold |
| --- | ---: | ---: | ---: |
| **Hot** | 8 | 2 | 0 |
| **Warm** | 1 | 17 | 0 |
| **Cold** | 0 | 1 | 5 |

### Per-Class Precision, Recall & F1

| Class | Support | Precision | Recall | F1 |
| --- | ---: | ---: | ---: | ---: |
| Hot | 10 | 88.9% | 80.0% | 84.2% |
| Warm | 18 | 85.0% | 94.4% | 89.5% |
| Cold | 6 | 100.0% | 83.3% | 90.9% |

### Failure Analysis

| Case | Category | Expected | Predicted | Score | Confidence | Cause & Improvement |
| --- | --- | --- | --- | ---: | ---: | --- |
| H05 | hot | Hot / priority_sales | Warm / human_review | 60 | 0.65 | Missed genuine Hot lead: extracted timeline incorrectly or omitted implied urgency/budget. **Fix:** Include explicit BANT examples and instruct the model not to drop numeric budgets or short timelines. |
| H08 | hot | Hot / priority_sales | Warm / human_review | 70 | 0.75 | Missed genuine Hot lead: extracted budget incorrectly or omitted implied urgency/budget. **Fix:** Include explicit BANT examples and instruct the model not to drop numeric budgets or short timelines. |
| W03 | warm_complete | Warm / sales_follow_up | Hot / priority_sales | 85 | 1.0 | False-positive Hot lead: model inflated or invented an unstated numeric budget. **Fix:** Enforce strict null-for-unknown rules and distinguish flexible/TBD budgets from >=$5k tiers. |
| C03 | cold | Cold / nurture_sequence | Warm / human_review | 14 | 0.75 | Low-budget Cold lead missed small numeric budget and fell back to incomplete/human_review. **Fix:** Ensure small explicit budgets (e.g. $300) are extracted verbatim rather than dropped as null. |

## Detailed Results: Structured Guardrail Prompt (v2) (`structured_guardrail_v2`)

### Confusion Matrix (Actual rows × Predicted columns)

| Actual \ Predicted | Hot | Warm | Cold |
| --- | ---: | ---: | ---: |
| **Hot** | 10 | 0 | 0 |
| **Warm** | 0 | 18 | 0 |
| **Cold** | 0 | 0 | 6 |

### Per-Class Precision, Recall & F1

| Class | Support | Precision | Recall | F1 |
| --- | ---: | ---: | ---: | ---: |
| Hot | 10 | 100.0% | 100.0% | 100.0% |
| Warm | 18 | 100.0% | 100.0% | 100.0% |
| Cold | 6 | 100.0% | 100.0% | 100.0% |

### Failure Analysis

No misclassifications or mis-routed cases observed for this variant.

---
*Cost estimates use Gemini 2.5 Flash reference rates ($0.15 / 1M input tokens, $0.60 / 1M output tokens) with ~4 chars/token approximation.*
