# Prewise — Agentic AI Lead Automation System

A modular B2B Agentic AI Lead Automation platform built with **FastAPI**, **LangGraph**, **Google Gemini (`gemini-3.5-flash-lite`)**, **Pydantic v2**, **SQLite + SQLAlchemy**, **Streamlit**, and **Pytest**.

---

## Core Capabilities

- **Omnichannel Simulated Intake (`webhooks.py`, `enquiries.py`):** Accepts Instagram DMs, comments, and lead forms (`/api/v1/webhooks/instagram`) plus website enquiry submissions (`/api/v1/enquiries/website`), recording full raw audit events.
- **Unified Normalization & Deduplication (`lead_capture.py`):** Maps all channels into canonical `NormalizedLead` format using `null` for missing info, prevents duplicate webhook processing via SHA-256 `payload_hash` and `external_event_id`, and merges cross-channel contacts (email, phone, IG user ID/username) without overwriting existing data.
- **LangGraph + Gemini AI Qualification (`qualification_graph.py`, `qualification_agent.py`):** Runs a compiled LangGraph `StateGraph` (`validate_input -> extract -> generate_questions -> finalize_*`) backed by `gemini-3.5-flash-lite` (`google-genai`), Pydantic schema repair retries, and 1–2 targeted clarifying questions when `requirement`, `budget`, or `timeline` are missing.
- **Complete AI Clarification Workflow (`clarification.py`):** Displays Gemini's `clarifying_questions`, enforces explicit human approval (`/clarification/approve`), records simulated outreach (`/clarification/send`), ingests simulated customer replies (`/clarification/respond`), enriches missing fields, injects chronological `conversation_history` + `prior_qualification` context for forced Gemini requalification, recalculates score/routing, and shows before/after score deltas.
- **Configurable Lead Scoring & Decision Engine (`scoring.py`):** Evaluates **Requirement (30)**, **Budget (30)**, **Timeline (25)**, and **Decision Authority (15)** with confidence scoring (`Hot >= 75`, `Warm >= 45`, `min_confidence = 0.60`), Hot-lead recall protection, incomplete-lead Warm safeguards, and read-safe `review_status` preservation across `pending_review`, `in_review`, `escalated`, and `resolved_manually`.
- **Automated Follow-Ups & Simulated Meeting Booking (`follow_up.py`):** Generates safety-checked, template-backed outreach for Hot (Google Meet / Microsoft Teams consultation invites), Warm (clarifying questions verbatim), and Cold (nurture or park) leads with `OPT_OUT_FOOTER` and SHA-256 send idempotency. Never invents prices, SLAs, or confirmed calendar availability.
- **Human Handover & Review Controls (`handover.py`):** Automatically escalates legal threats, abuse, complaints, prompt injections, explicit human requests, low confidence, and incomplete leads, blocking automated outreach until cleared by a reviewer.
- **Security & Reliability Guardrails (`security.py`, `main.py`):** Wraps untrusted lead text in `<untrusted_lead_data>` delimiters, masks PII and secrets in application logs, and enforces opt-out and rollback-safe DB commits.
- **Streamlit CRM Dashboard (`frontend/app.py`):** 4 tabs — **Overview & Activity**, **Leads & Details** (filters, normalized profile, workflow actions, AI Clarification & Score Progression, Timeline/Events/Follow-Ups, Safety Controls), **Human Reviews**, and **Capture Simulator** (with post-submit widget state reset).
- **Reproducible Evaluation Suite (`backend/evaluation/` + saved live results):** 39-case synthetic dataset comparing `baseline_v1` vs `structured_guardrail_v2` offline (`mocked_offline`) alongside saved live Gemini `gemini-3.5-flash-lite` DOCX/PDF reports.

---

## Project Structure

```text
d:\Prewise Project\
├── backend/
│   ├── agents/             # BaseJsonAgent retry loop, GeminiLLMClient, QualificationAgent, FollowUpAgent
│   ├── api/                # Central router & domain FastAPI routes
│   ├── database/           # SQLAlchemy engine, session/rollback helpers, ORM models
│   ├── evaluation/         # 39-case dataset, prompt variants, metrics, offline runner, reports
│   ├── prompts/            # Qualification, clarification, repair & follow-up prompt templates
│   ├── schemas/            # Pydantic schemas for channels, CRM, clarification, scoring, follow-ups, reviews
│   ├── services/           # Capture/dedup, qualification, clarification, scoring, follow-up, handover
│   ├── workflows/          # LangGraph qualification StateGraph
│   ├── config.py           # Environment-backed Settings (.env)
│   ├── main.py             # FastAPI app factory, CORS, PII logging, global error handlers
│   └── security.py         # Trust boundaries, injection detection, PII masking, secret redaction
├── data/
│   └── live_evaluation/20261217_102126_f4ddda/exports/  # Saved 39-case live Gemini PDF/DOCX/XLSX/CSV/JSON
├── documentation/          # Architecture diagrams (PNG/PDF/MMD), PRD, prompt pack, rubric, report, reflection
├── frontend/               # Streamlit dashboard (app.py) & FastAPI client (api_client.py)
├── tests/                  # Automated Pytest unit, API, security, evaluation, clarification & E2E suites
├── .env.example
├── .gitignore
└── requirements.txt
```

---

## Setup & Installation (Windows PowerShell)

### 1. Create Virtual Environment & Install Dependencies

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

### 2. Configure Environment Variables

Copy `.env.example` to `.env` and set your Gemini API key:

```powershell
Copy-Item .env.example .env
```

Edit `.env`:
```env
GEMINI_API_KEY=<your_google_ai_studio_key>
GEMINI_MODEL=gemini-3.5-flash-lite
GEMINI_TIMEOUT_SECONDS=20.0
DATABASE_URL=sqlite:///./data/prewise.db
BACKEND_URL=http://127.0.0.1:8000
```

> **Security Note:** Never commit `.env` (already excluded in `.gitignore`). All API keys stay in environment variables only.

---

## Running the Application

Start FastAPI and Streamlit in separate PowerShell terminals:

### Terminal 1 — FastAPI Backend
```powershell
.\.venv\Scripts\python.exe -m uvicorn backend.main:app --host 127.0.0.1 --port 8000 --reload
```
- Interactive Swagger docs: `http://127.0.0.1:8000/docs`
- Health check endpoint: `GET http://127.0.0.1:8000/health`

### Terminal 2 — Streamlit Dashboard
```powershell
.\.venv\Scripts\python.exe -m streamlit run frontend/app.py --server.port 8501
```
- Dashboard URL: `http://localhost:8501`
- Click **Check Backend Health** in the sidebar to verify live backend connectivity.

---

## Running Tests & Offline Evaluation

### Full Pytest Suite
```powershell
.\.venv\Scripts\python.exe -m pytest -v
```

### Offline Evaluation Harness (39 Cases, Mocked LLM — No API Key Required)
```powershell
.\.venv\Scripts\python.exe -m backend.evaluation.runner
```
Outputs are written to [evaluation_report.md](file:///d:/Prewise%20Project/backend/evaluation/reports/evaluation_report.md) and [evaluation_results.json](file:///d:/Prewise%20Project/backend/evaluation/reports/evaluation_results.json).

---

## Configurable Scoring Weights & Thresholds

| Setting | Default | Rule |
| --- | ---: | --- |
| `SCORE_WEIGHT_REQUIREMENT` | `30` | Clarity & intent of automation requirement |
| `SCORE_WEIGHT_BUDGET` | `30` | Stated budget tier / numeric size (`>= 5,000` strong, `1,500–4,999` moderate, `< 1,500` low) |
| `SCORE_WEIGHT_TIMELINE` | `25` | Urgency (`urgent/ASAP` 100%, `2–3 months` 65%, `next year` 20%) |
| `SCORE_WEIGHT_AUTHORITY` | `15` | Executive/owner (`100%`), manager/evaluator (`60%`), non-decision-maker (`20%`) |
| `SCORE_HOT_THRESHOLD` | `75` | `>= 75` & complete & confident → `Hot / priority_sales` |
| `SCORE_WARM_THRESHOLD` | `45` | `45–74` & complete & confident → `Warm / sales_follow_up` |
| `SCORE_MIN_CONFIDENCE` | `0.60` | Below `0.60` or missing BANT → routes to `human_review` (never auto-Cold) |

See [scoring_rubric.md](file:///d:/Prewise%20Project/documentation/scoring_rubric.md) for the full signal table and review-preservation guarantees.

---

## Final Assignment Deliverables

| Deliverable | Path |
| --- | --- |
| **Architecture Overview & Mermaid** | [documentation/architecture.md](file:///d:/Prewise%20Project/documentation/architecture.md) |
| **Architecture Diagram (PNG / PDF / Editable Source)** | [architecture_diagram.png](file:///d:/Prewise%20Project/documentation/architecture_diagram.png) · [architecture_diagram.pdf](file:///d:/Prewise%20Project/documentation/architecture_diagram.pdf) · [architecture_diagram.mmd](file:///d:/Prewise%20Project/documentation/architecture_diagram.mmd) |
| **Mini PRD** | [documentation/mini_prd.md](file:///d:/Prewise%20Project/documentation/mini_prd.md) |
| **Prompt Pack** | [documentation/prompt_pack.md](file:///d:/Prewise%20Project/documentation/prompt_pack.md) |
| **Scoring Rubric** | [documentation/scoring_rubric.md](file:///d:/Prewise%20Project/documentation/scoring_rubric.md) |
| **Evaluation Report Summary (39 Cases)** | [documentation/evaluation_report.md](file:///d:/Prewise%20Project/documentation/evaluation_report.md) |
| **Live 39-Case Gemini Reports (DOCX / PDF / XLSX / CSV / JSON)** | [live_evaluation_report.pdf](file:///d:/Prewise%20Project/data/live_evaluation/20261217_102126_f4ddda/exports/live_evaluation_report.pdf) · [live_evaluation_report.docx](file:///d:/Prewise%20Project/data/live_evaluation/20261217_102126_f4ddda/exports/live_evaluation_report.docx) |
| **Reflection Document** | [documentation/reflection.md](file:///d:/Prewise%20Project/documentation/reflection.md) |

---

## Known Limitations & Security Assumptions

- Outbound follow-ups, clarification outreach, Instagram webhooks, and Google Meet / Teams meeting invites are **simulated** and logged locally unless external channel/calendar integrations are configured (`BOOKING_INTEGRATION_ENABLED=true`).
- PII masking (`email`, `phone`, `api_key`, tokens) is enforced on application logs via `install_pii_log_filter()`.
- Untrusted customer text is isolated in `<untrusted_lead_data>` delimiters, and prompt-injection/complaint/legal/abuse triggers automatically halt automated follow-ups until cleared by a human reviewer.
