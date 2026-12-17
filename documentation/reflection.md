# Prewise Agentic AI Lead Automation — Engineering Reflection

## 1. Implementation Retrospective

Building this system incrementally across clean architectural boundaries — ingestion (`lead_capture.py`), LangGraph AI qualification (`qualification_graph.py`), interactive clarification (`clarification.py`), deterministic scoring (`scoring.py`), handover controls (`handover.py`), simulated outreach (`follow_up.py`), and Streamlit (`frontend/app.py`) — made every feature independently testable and safe to evolve.

### Key Architectural Wins
1. **Deterministic Scoring Coupled with LLM Extraction:** Using `gemini-3.5-flash-lite` (`google-genai`) purely for structured JSON extraction and polite clarifying question generation — while keeping scoring weights (`30/30/25/15`), confidence math, Hot-lead recall safeguards, and handover routing deterministic in Python — makes business decisions explainable, auditable via `signal_breakdown`, and fast to test.
2. **Closed-Loop Clarification & Multi-Turn Requalification:** Extending one-shot qualification into a human-approved clarification cycle (`approve -> simulated_sent -> clarification_reply -> forced requalify with conversation_history + prior_qualification -> auto-rescore`) solved incomplete leads cleanly without fabricating assumptions or sending unapproved outbound messages. Incomplete leads scoring in the Warm band continue to stay `Warm` (`human_review`) while cleanly showing before/after score deltas.
3. **Human-Review Status Separation:** Allowing **Run Lead Scoring** to inspect and display the numeric score for `pending_review`, `in_review`, `escalated`, and `resolved_manually` leads — without mutating `review_status` or unlocking follow-ups — gave reviewers decision support while keeping compliance locks intact.
4. **Defense-in-Depth Security:** `<untrusted_lead_data>` boundaries, PII log masking (`redact_secrets`, `mask_pii_in_text`), Pydantic retry/repair loops, payload-hash idempotency, and opt-out enforcement protect every entry point, including clarification replies.

---

## 2. Insights from Live Gemini (`gemini-3.5-flash-lite`) 39-Case Evaluation

Running the full 39-case dataset (`78 / 78` steps across `baseline_v1` and `structured_guardrail_v2`) against the live model surfaced critical behavioral lessons that static unit mocks would have hidden:

1. **Prompt Guardrails Matter Enormously (`67.6%` → `85.3%` Accuracy):** `baseline_v1` rejected 11 of 34 scorable cases (`all 6 Cold` + `5 Warm`) as `invalid_enquiry`, yielding `0%` Cold recall. Adding explicit trust boundaries, null-on-unknown rules, and conservative `is_valid_enquiry=false` rules in `structured_guardrail_v2` lifted accuracy by `+17.7` points and recovered 4 of 6 Cold leads while keeping Hot recall at `100.0% (10/10)` at a tiny cost (~`\$0.000593/lead`).
2. **`gemini-3.5-flash-lite` Over-Rejects Exploratory Cold & Angry Sensitive Inputs:** Live runs marked exploratory Cold cases (`C01`, `C02`) and intake-quarantined complaints/abuse/legal threats (`HR02–HR05`) as `invalid_enquiry`. While CRM intake successfully quarantined `HR02–HR05` upfront (`pending_review`), downstream qualification should treat already-flagged `requires_human_review` leads as `human_review` directly instead of dropping them out of scoring.
3. **Subtle Handover Miss (`HR01`):** A subtle dissatisfaction/complaint case without strong regex trigger keywords bypassed intake regex detection and scored `54` (`confidence=0.60`), routing to `Warm / sales_follow_up` instead of `human_review`.
4. **Model Deprecation Resilience:** Migrating from `gemini-2.5-flash` (unavailable for newer API keys) to `gemini-3.5-flash-lite` and removing unsupported sampling parameters kept `GeminiLLMClient` compatible with `google-genai`.

---

## 3. Bugs Caught & Fixed During Development

- **Streamlit `st.form` State Persistence Bug (Capture Simulator):** Submitting Rahul Sharma followed by Arjun Mehta returned Rahul (Lead ID 1) because `st.form(..., clear_on_submit=True)` retained stale text widget keys across reruns unless explicitly reset before widget instantiation. Adding explicit one-shot reset flags (`_reset_sim_web`, `_reset_sim_ig`) cleanly isolated sequential lead submissions.
- **Evaluation Report Denominator Reconciliation:** Early report summaries excluded `invalid_enquiry` predictions from confusion matrices and reported Cold `0/0` precision as `0.0%`. Adding explicit `Unclassified/Invalid` columns, reconciling all 34 scorable + 3 invalid cases, and distinguishing intake vs downstream review layers corrected every metric.
- **Follow-Up & Review State Coupling:** Decoupling `score_lead()` from `lead.review_status` transitions ensured scoring an escalated or resolved lead never accidentally clears human review or unblocks automated outreach.

---

## 4. Current Limitations

1. **Simulated External Channels & Calendars:** Instagram webhooks, outbound clarification/follow-up deliveries, and Google Meet / Microsoft Teams booking links are persisted locally in SQLite rather than integrated with Meta Graph API, SMTP, or live calendar APIs.
2. **Regex-Dependent Subtle Complaint Detection (`HR01`):** Implicit hostility or passive dissatisfaction without explicit complaint keywords can miss regex intake triggers and rely on AI intent detection.
3. **Cold & Sensitive `is_valid_enquiry=false` Behavior:** Prompt wording for `is_valid_enquiry` still treats some zero-budget/student leads (`C01`, `C02`) or hostile leads (`HR02–HR04`) as non-business noise.
4. **Single-Process SQLite Database:** Appropriate for assignment evaluation and local CRM testing, though multi-worker production concurrency would require PostgreSQL and Alembic migrations.

---

## 5. Planned Next Improvements

1. **Exempt Intake-Flagged Leads from `invalid_enquiry` Drop & Add Sentiment/Complaint Classifier:** Bypass `invalid_enquiry` rejection when `lead.requires_human_review=True`, and add an explicit complaint/escalation boolean in `QualificationExtractionAIResponse` so subtle complaints (`HR01`) never route to `sales_follow_up`.
2. **Tighten Prompt Rule 4 for Exploratory Cold Leads:** Give explicit examples showing student, free-tier, and future-exploration enquiries (`C01`, `C02`) remain `is_valid_enquiry=true` so they score deterministically into `Cold / nurture_sequence`.
3. **Live Channel & Calendar Adapters:** Wire Meta Webhook signature verification (`X-Hub-Signature-256`), outbound email/Instagram Messaging APIs, and Google Calendar / Microsoft Graph free-busy booking endpoints.
4. **Production Database Migration:** Switch `DATABASE_URL` to PostgreSQL with connection pooling and schema migrations via Alembic.
