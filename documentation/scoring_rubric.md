# Prewise Agentic AI Lead Automation — Scoring Rubric & Routing Rules

All weights, signal evaluators, confidence formulas, thresholds, and review-preservation guarantees below match `backend/config.py`, `backend/schemas/scoring.py`, `backend/services/scoring.py`, `backend/services/clarification.py`, and `backend/services/handover.py`.

---

## 1. Configurable Weights (Default Sum = 100)

Configured via environment variables (`.env`) and `ScoringConfig`:

| Signal | Config Field / Env Var | Default Max Points | Evaluated Qualification Field |
| --- | --- | ---: | --- |
| **Requirement Clarity & Intent** | `score_weight_requirement` | **30** | `qualification.requirement` |
| **Budget Readiness & Size** | `score_weight_budget` | **30** | `qualification.budget` |
| **Timeline Urgency** | `score_weight_timeline` | **25** | `qualification.timeline` |
| **Decision-Making Authority** | `score_weight_authority` | **15** | `qualification.decision_authority` |
| **Total** | `ScoringConfig` validator (`sum == 100`) | **100** | Capped at `100` |

### Exact Per-Signal Multiplier Rules (`_evaluate_*` in `backend/services/scoring.py`)

Points for each dimension equal `round(strength * max_points)`:

1. **Requirement (`max = 30`)**
   - Missing (`None`): `0.0` (0 pts)
   - Low-intent/exploratory phrases (`just looking`, `just browsing`, `browsing`, `curious`, `student`, `homework`, `no immediate need`, `general info`, `refund`, `complaint`, `dispute`): `0.2` (6 pts)
   - Very brief (`len < 4` chars): `0.4` (12 pts), marked `ambiguous=True`
   - Brief non-low-intent without strong keywords and `< 25` chars: `0.6` (18 pts)
   - Clear actionable business requirement (`ai`/`crm` acronym, length `>= 25`, or terms such as `automation`, `workflow`, `lead`, `agent`, `chatbot`, `integration`, `pipeline`, `qualification`, `routing`, `consulting`, `system`, `platform`, `sales`): `1.0` (30 pts)

2. **Budget (`max = 30`)** — `_parse_budget_amount` extracts the highest numeric value supporting `k` (`1e3`), `m` (`1e6`), and `l`/`lac`/`lakh` (`1e5`) suffixes:
   - Missing (`None`): `0.0` (0 pts)
   - Constrained (`no budget`, `zero`, `free`, `minimal`, `very low`, `tight budget`) or numeric `< 1,500`: `0.2` (6 pts)
   - Moderate/flexible (`1,500 – 4,999`, or `moderate`, `mid`, `flexible`): `0.6` (18 pts)
   - Non-numeric unclear mention: `0.45` (14 pts), marked `ambiguous=True`
   - Strong (`>= 5,000`, or `enterprise`, `approved`, `allocated`): `1.0` (30 pts)

3. **Timeline (`max = 25`)**
   - Missing (`None`): `0.0` (0 pts)
   - Long-term (`next year`, `6 months`, `12 months`, `no rush`, `later`, `someday`, `exploratory`): `0.2` (5 pts)
   - Uncertain (`tbd`, `unsure`, `not sure`, `depends`): `0.4` (10 pts), marked `ambiguous=True`
   - Non-standard format (fallback): `0.5` (13 pts), marked `ambiguous=True`
   - Medium-term (`2 months`, `3 months`, `60 days`, `90 days`, `quarter`, `q3`, `q4`): `0.65` (16 pts)
   - Urgent/near-term (`immediate`, `asap`, `urgent`, `right away`, `this week`, `next week`, `next month`, `1 month`, `within a month`, `30 days`, `2 weeks`, `3 weeks`, `4 weeks`, `q1`, `q2`): `1.0` (25 pts)

4. **Decision-Making Authority (`max = 15`)**
   - Missing (`None`): `0.0` (0 pts)
   - Non-decision-maker (`intern`, `student`, `assistant`, `researching`, `no authority`, `need approval`): `0.2` (3 pts)
   - Role unclear (fallback): `0.5` (8 pts), marked `ambiguous=True`
   - Influencer / manager (`manager`, `lead`, `operations`, `consultant`, `evaluating`, `coordinator`): `0.6` (9 pts)
   - Executive / final decision-maker (`ceo`, `cto`, `coo`, `cfo`, `cmo`, `vp`, `founder`, `co-founder`, `vice president`, `director`, `head of`, `owner`, `partner`, `president`, `decision maker`, `final say`): `1.0` (15 pts)

---

## 2. Confidence Score Calculation (`0.00 – 1.00`)

Confidence measures signal completeness and unambiguity independently of lead heat:
- `+0.30` if `requirement` is present
- `+0.25` if `budget` is present
- `+0.25` if `timeline` is present
- `+0.10` if `decision_authority` is present
- `+0.10` if direct contact details exist (`lead.email` or `lead.phone` or extracted email/phone)
- `-0.10` per signal marked `ambiguous=True`
- Clamped to `[0.0, 1.0]` and rounded to 2 decimal places.

Default minimum confidence threshold: `score_min_confidence = 0.60`.

---

## 3. Classification Thresholds & Routing Decisions

| Score & Guardrail Condition | Classification | `needs_human_review` | Routing Decision | Automated Action Permitted |
| --- | --- | --- | --- | --- |
| `score >= 75`, complete, `confidence >= 0.60`, no safety/blocking review | **Hot** | `false` | `priority_sales` | Simulated Google Meet / MS Teams consultation invite (`hot_consultation_invite_v1`) |
| `45 <= score <= 74`, complete, `confidence >= 0.60`, no safety/blocking review | **Warm** | `false` | `sales_follow_up` | Warm requirement-aware follow-up (`warm_clarification_v1`) |
| `score < 45`, complete, `confidence >= 0.60`, no safety/blocking review | **Cold** | `false` | `nurture_sequence` | Low-touch nurture (`cold_nurture_v1`) or park (`cold_parked_v1`) |
| Incomplete critical fields OR `needs_clarification` OR `confidence < 0.60` (when raw tier was `Hot`) | **Hot** | `true` | `human_review` | Human review queue (Warm/Hot recall protected) |
| Incomplete critical fields OR `needs_clarification` OR `confidence < 0.60` (when raw tier was `Warm` or `Cold`) | **Warm** (never auto-Cold) | `true` | `human_review` | AI clarification approval / human review queue |
| Any handover safety trigger OR active `BLOCKING_REVIEW_STATUSES` | **Hot** or **Warm** (Cold promoted to Warm) | `true` | `human_review` | Automated follow-ups blocked until cleared |
| `status == invalid_enquiry` or `is_ready_for_scoring == False` | Unscored (`422` if `/score` called) | Depends on intake trigger | Blocked from scoring | Intake handover triggers still quarantine lead if flagged |

---

## 4. Safety Guarantees & Review-Status Preservation

1. **Hot-Lead Recall Protection:** Strong `requirement` (30) + `budget` (30) + `timeline` (25) = `85 >= 75`, so urgent high-budget prospects still qualify as **Hot** even when `decision_authority` is unstated.
2. **Never Auto-Cold When Uncertain:** Missing critical fields (`requirement`, `budget`, `timeline`) or `confidence < 0.60` convert any provisional `Cold` tier to **Warm** and set `routing_decision = "human_review"`. Sensitive leads (`requires_human_review` or safety triggers) are also never classified as `Cold`.
3. **Human Review Status Preservation During Scoring (`score_lead`):**
   - `BLOCKING_REVIEW_STATUSES = ("pending_review", "in_review", "escalated", "resolved_manually")`.
   - Operators can run **Run Lead Scoring** (`POST /api/v1/leads/{lead_id}/score`) even while a lead is in any of these review statuses.
   - `score_lead()` computes and persists the numeric score and `Hot`/`Warm` classification (`Cold` promoted to `Warm`), sets `routing_decision = "human_review"`, preserves the existing `lead.review_status` untouched (`resolved_manually` also keeps `lead.status = "resolved_manually"`), and never unblocks automated follow-ups.
4. **Clarification Completion Transition (`submit_clarification_response`):**
   - If a customer reply resolves all missing critical fields (`status == "qualified_complete"` and `missing_critical_fields == []`), contains no new handover trigger, and the lead's prior hold was strictly incompleteness-only (`handover_category in {"incomplete_qualification", "low_confidence"}` and `review_status == "pending_review"`), the clarification service clears the incompleteness hold before rescoring into `priority_sales` / `sales_follow_up` / `nurture_sequence`.
   - Sensitive holds (`legal_threat`, `abusive_message`, `sensitive_complaint`, `prompt_injection`, `human_requested`, manual escalations) always require explicit reviewer clearance (`review_status = "cleared"`).
5. **Opt-Out Enforcement:** Opted-out leads (`is_opted_out = True`, including replies containing opt-out phrases) are blocked (`409 Conflict`) from qualification, scoring, clarification outreach, and follow-ups.
