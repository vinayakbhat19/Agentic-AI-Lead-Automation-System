# Prewise Agentic AI Lead Automation — System Architecture

## Architecture Diagrams (Deliverable Exports)

- **Presentable Image (PNG):** [architecture_diagram.png](file:///d:/Prewise%20Project/documentation/architecture_diagram.png)
- **Presentable Vector Document (PDF):** [architecture_diagram.pdf](file:///d:/Prewise%20Project/documentation/architecture_diagram.pdf)
- **Editable Diagram Source (Mermaid):** [architecture_diagram.mmd](file:///d:/Prewise%20Project/documentation/architecture_diagram.mmd)

![Prewise System Architecture](architecture_diagram.png)

## System Flowchart (Editable Mermaid)

```mermaid
flowchart TB
    subgraph Channels["1. External Channels & Simulation UI"]
        IG["Instagram Webhook\n(DM / Comment / Lead Form)"]
        WEB["Website Form\n(Enquiry Submission)"]
        UI["Streamlit CRM Dashboard\n(frontend/app.py + api_client.py)"]
    end

    subgraph API["2. FastAPI Backend (backend/main.py + api/router.py)"]
        ROUTES["REST Routes (/health, /api/v1/*)\nwebhooks, enquiries, leads, qualification,\nclarification, scoring, follow-ups, reviews"]
        SEC["Security & Privacy Middleware\n<untrusted_lead_data> isolation, PII log masking,\nopt-out & handover trigger detection"]
    end

    subgraph Capture["3. Ingestion, Deduplication & Storage"]
        CAP["Lead Capture & Dedup Service\n(backend/services/lead_capture.py)\nPayload hash idempotency + cross-channel merge"]
        DB[("SQLite + SQLAlchemy 2.0\nleads | incoming_events\nlead_qualifications | follow_up_messages")]
    end

    subgraph Qual["4. LangGraph + Gemini AI Qualification"]
        LG["LangGraph StateGraph (qualification_graph.py)\nvalidate_input -> extract -> generate_questions\n-> finalize_complete / finalize_invalid"]
        GEM["GeminiLLMClient + QualificationAgent\nModel: gemini-3.5-flash-lite (google-genai)\nPydantic validation + JSON repair retries"]
    end

    subgraph Clarification["5. Clarification -> Reply -> Requalification Cycle"]
        APPROVE["Human Approval Gate\nPOST /clarification/approve"]
        SIMSEND["Simulated Clarification Send\nPOST /clarification/send (FollowUpMessage)"]
        REPLY["Customer Reply Ingestion\nPOST /clarification/respond\nAppends IncomingEvent + updates missing fields"]
        REQUAL["Requalification with Full Context\nconversation_history + prior_qualification\n-> Auto-rescores & updates routing"]
    end

    subgraph Decision["6. Scoring, Handover & Simulated Outreach"]
        SCORE["Weighted Scoring & Decision Engine (scoring.py)\nReq 30 | Budget 30 | Timeline 25 | Authority 15\nHot >=75 | Warm >=45 | Min Conf 0.60\nPreserves existing review_status on rescore"]
        HR["Human Handover Queue (handover.py)\nLegal, Abuse, Complaint, Prompt Injection,\nHuman Requested, Low Confidence, Incomplete"]
        FU["FollowUpAgent & Templates (follow_up.py)\nHot: Google Meet / MS Teams Invite (Simulated)\nWarm: Clarification Follow-up | Cold: Nurture/Park"]
    end

    IG --> ROUTES
    WEB --> ROUTES
    UI <--> ROUTES
    ROUTES --> SEC --> CAP --> DB

    DB --> LG
    LG <--> GEM
    LG --> DB

    DB --> APPROVE --> SIMSEND --> REPLY --> REQUAL
    REQUAL -->|"force=True + history"| LG

    DB --> SCORE
    SCORE -->|"Incomplete / Low Conf / Sensitive"| HR
    SCORE -->|"Cleared / Eligible"| FU
    SCORE -.->|"Preserves review_status"| HR
    HR -->|"Cleared by Reviewer"| FU
    FU --> DB
    HR <--> UI
```

## Technology Stack

| Layer | Technology | Purpose |
| --- | --- | --- |
| **API & Runtime** | Python, FastAPI, Uvicorn | REST endpoints (`/health`, `/api/v1/*`), CORS, lifespan DB init, exception handlers |
| **Agent Orchestration** | LangGraph (`StateGraph`), LangChain Core | Deterministic multi-node qualification state machine (`qualification_graph.py`) |
| **LLM Integration** | Google Gemini (`gemini-3.5-flash-lite`) via `google-genai` SDK | Strict JSON extraction, clarification generation, repair retries, follow-up tone polishing |
| **Validation & Config** | Pydantic v2, `pydantic-settings`, `python-dotenv` | Strict schema validation, request/response normalization, environment settings |
| **Persistence** | SQLite + SQLAlchemy 2.0 ORM | `leads`, `incoming_events`, `lead_qualifications`, `follow_up_messages` |
| **Presentation UI** | Streamlit + `httpx` | CRM dashboard (`frontend/app.py`) & typed client (`frontend/api_client.py`) |
| **Verification & Eval** | Pytest, synthetic 39-lead benchmark harness | Automated unit/integration tests + offline & live Gemini evaluation metrics/reports |

## Key Backend Components & Modules

| Module / Path | Responsibility |
| --- | --- |
| `backend/main.py` | FastAPI app factory, CORS middleware, PII log filter setup, global SQLAlchemy/500 error handlers |
| `backend/config.py` | Centralized `Settings` loaded from `.env` (Gemini model/timeout/retries, scoring weights, booking URLs) |
| `backend/api/router.py` | Registers `system_router` (`/health`) and versioned `api_router` (`/api/v1/...`) |
| `backend/api/routes/` | Domain routers: `health.py`, `webhooks.py`, `enquiries.py`, `leads.py`, `qualification.py`, `scoring.py`, `follow_ups.py`, `reviews.py` |
| `backend/security.py` | `<untrusted_lead_data>` delimiters, prompt-injection pattern detection, regex PII log masking & secret redaction |
| `backend/schemas/` | Normalized & channel schemas (`common.py`, `instagram.py`, `website.py`, `qualification.py`, `clarification.py`, `scoring.py`, `follow_up.py`, `review.py`, `crm.py`, `health.py`) |
| `backend/database/models.py` | ORM models (`Lead`, `IncomingEvent`, `LeadQualification`, `FollowUpMessage`) with full relationships and audit timestamps |
| `backend/services/lead_capture.py` | Event payload-hash idempotency, cross-channel identity resolution, null-safe merge, intake opt-out & handover detection |
| `backend/workflows/qualification_graph.py` | Compiled LangGraph `StateGraph` (`validate_input` → `extract` → `generate_questions` / `finalize_complete` / `finalize_invalid`) |
| `backend/agents/gemini_client.py` | `GeminiLLMClient` wrapping `google-genai` `models.generate_content` with HTTP timeout and safe error translation |
| `backend/agents/base.py` & `qualification_agent.py` | `BaseJsonAgent` Pydantic parsing + correction retry loop; `QualificationAgent` extraction & clarifying question calls |
| `backend/services/qualification.py` | `qualify_lead()` orchestration, `input_hash` caching, chronological `conversation_history` + `prior_qualification` enrichment on requalification |
| `backend/services/clarification.py` | `approve_clarification()`, `send_simulated_clarification()`, `submit_clarification_response()` (reply recording, opt-out/safety scan, incompleteness resolution, forced requalification, automatic rescoring & score delta) |
| `backend/services/scoring.py` | Weighted BANT scorer (`30/30/25/15`), confidence calculator, incomplete/low-confidence Warm fallback, and `BLOCKING_REVIEW_STATUSES` preservation |
| `backend/services/handover.py` | Regex + prompt-injection handover trigger detection, priority ordering (`urgent` > `high` > `normal`), review queue & reviewer clearance APIs |
| `backend/services/follow_up.py` & `agents/follow_up_agent.py` | Tiered template rendering (`hot_consultation_invite_v1`, `warm_clarification_v1`, `cold_nurture_v1`, `cold_parked_v1`), opt-out/human-review blockers, SHA-256 send idempotency, simulated Google Meet / MS Teams invites |
| `backend/evaluation/` | 39-case synthetic dataset (`dataset.py`), variant registry (`variants.py`), offline harness (`runner.py`), metrics (`metrics.py`), Markdown/JSON report generator (`report.py`) |
| `frontend/app.py` & `frontend/api_client.py` | 4-tab Streamlit CRM dashboard (Overview & Activity, Leads & Details, Human Reviews, Capture Simulator) communicating exclusively via FastAPI |

## Core Runtime Flows

1. **Intake & Deduplication:** Instagram webhook payloads (DM, comment, lead form) and website submissions normalize into `NormalizedLead`. Exact duplicate webhooks are ignored via `payload_hash` / `external_event_id`. Cross-channel contacts matching email, phone, external user ID, or username merge into one `Lead` without overwriting existing non-null fields.
2. **LangGraph Qualification:** `qualify_lead` builds the `NormalizedLead` payload (including chronological `conversation_history` and `prior_qualification` when requalifying) and runs the LangGraph state machine against `gemini-3.5-flash-lite` inside `<untrusted_lead_data>` boundaries with Pydantic repair retries.
3. **Clarification Loop:** When critical fields (`requirement`, `budget`, `timeline`) are missing, Gemini generates 1–2 `clarifying_questions` (`clarification_status = pending_clarification`). A reviewer approves (`approved`), sends a simulated clarification (`simulated_sent`), and can record a simulated customer reply (`/clarification/respond`), which triggers `qualify_lead(..., force=True)` and automatic rescoring with before/after comparison.
4. **Scoring & Human-Review Preservation:** `score_lead` computes the weighted BANT score (`0–100`), classification (`Hot`/`Warm`/`Cold`), confidence (`0.00–1.00`), and routing decision. Scoring works cleanly even when a lead has `pending_review`, `in_review`, `escalated`, or `resolved_manually` status — computing the score while keeping existing review flags and follow-up blocks intact.
5. **Simulated Follow-Ups & Controls:** Eligible, cleared, non-opted-out leads receive simulated outreach or Google Meet / MS Teams consultation invites using approved templates. No external emails/DMs or unconfirmed calendar bookings are ever emitted.
