# Prewise AI Lead Automation

# Prompt Pack

**Project:** Agentic AI Lead Automation – Capture, Qualify, Score, Follow Up or Hand Over  
**Organisation:** Prewise  
**Technology:** Python, FastAPI, LangGraph, Gemini API, Pydantic, SQLite, SQLAlchemy, Streamlit  
**Primary LLM:** `gemini-3.5-flash-lite`

---

## 1. Purpose of the Prompt Pack

This document records the prompts used during the development of the Prewise AI Lead Automation System and the AI prompts used by the application during execution.

The prompt collection is organised into two parts:

1. **Development prompts:** The 15 phase-wise prompts used to build the application.
2. **Runtime AI prompts:** The prompts used by Gemini for lead qualification, clarification, response correction and follow-up generation.

Each prompt has a version or identifier to make it easier to track changes and understand its purpose.

---

# Part A – Development Prompt Collection

These prompts were used to guide the development of the application phase by phase. Each phase builds on the existing implementation instead of creating a separate application.

## 2. Phase-wise Development Prompts

### Phase 1 – Project Setup

**Prompt ID:** DEV-01  
**Version:** 1.0  
**Purpose:** Establish the project structure and development environment.

I'm starting the development of my Prewise AI Engineer assignment, an Agentic AI Lead Automation System.

Please inspect the existing project directory and preserve any useful files. Set up a clean Python project using FastAPI, LangGraph, Gemini API, Pydantic, SQLite with SQLAlchemy, Streamlit and Pytest.

Create a modular folder structure for the backend, agents, workflows, database, schemas, services, frontend, prompts, evaluation, tests and documentation.

Set up the virtual environment, dependencies, .env, .env.example, .gitignore and an initial README. Keep the structure simple and suitable for future phases. Don't implement the actual lead automation features yet.

Verify the basic setup and database connection, and explain what has been completed.

### Phase 2 – FastAPI Backend Foundation

**Prompt ID:** DEV-02  
**Version:** 1.0  
**Purpose:** Establish the backend API and frontend connectivity.

Let's complete the basic backend setup. Check the existing FastAPI application and build on the code already created.

Organise the API routes, configure application settings and implement a /health endpoint. Make sure the backend starts without errors and the Streamlit frontend's health-check button communicates successfully with it.

Keep the implementation simple. Don't add lead capture or AI functionality yet. Test everything before completing this phase.

### Phase 3 – Instagram Lead Capture

**Prompt ID:** DEV-03  
**Version:** 1.0  
**Purpose:** Capture enquiries from simulated Instagram sources.

Now implement Instagram lead capture. Create a webhook endpoint that accepts Instagram-style enquiries through simulated payloads, including DMs, comments and lead forms.

Handle incoming messages and available contact details, validate the payloads and record the incoming events. Since real Instagram integration is optional, keep this simulation suitable for testing.

Integrate it with the existing FastAPI backend and test different Instagram payloads, including incomplete ones.

### Phase 4 – Website Lead Capture

**Prompt ID:** DEV-04  
**Version:** 1.0  
**Purpose:** Capture enquiries submitted through website forms.

Now add website enquiry capture. Create an API endpoint that accepts website form submissions containing customer details and enquiry messages.

Validate the incoming data, handle missing or optional fields, and record the submissions. Integrate it with the existing project without duplicating the Instagram capture logic.

Test valid and incomplete website submissions.

### Phase 5 – Lead Normalisation

**Prompt ID:** DEV-05  
**Version:** 1.0  
**Purpose:** Convert different input sources into a common lead structure.

Now create a common lead format for enquiries received from Instagram and the website. Check the existing schemas and capture service first, and reuse the shared components wherever possible.

Ensure both sources produce the same standard lead structure containing lead ID, source, name, email, phone, company, location, message and other relevant details.

Handle missing information using null values instead of inventing details. Preserve the original source information and make sure the normalised records can be used by the upcoming AI qualification workflow.

Avoid duplicating existing logic. Test both sources and confirm that they produce consistent lead records. Make sure all previous tests continue to pass.

### Phase 6 – AI Qualification Agent

**Prompt ID:** DEV-06  
**Version:** 1.0  
**Purpose:** Extract important information from customer enquiries using Gemini.

Now implement the AI qualification agent using Gemini API and LangGraph. It should analyse each lead's message and extract their requirement, budget, timeline, decision-making authority, company, location and contact details.

Return the extracted information in a structured format with unknown fields represented as null. Include a short summary of the lead's requirement.

Save the qualification results and integrate the agent with the existing workflow. Do not invent missing information. Test it using different types of enquiries.

### Phase 7 – Validation and Clarifying Questions

**Prompt ID:** DEV-07  
**Version:** 1.0  
**Purpose:** Validate AI responses and identify missing lead information.

Let's improve the qualification process. Add Pydantic validation for the AI-generated output and handle malformed or incomplete responses using retries and response correction.

When critical information is missing, generate one or two relevant clarifying questions for the lead. Make sure the system does not assume missing details or automatically classify incomplete leads as Cold.

Store the questions and their status in the database. Test valid responses, invalid outputs and incomplete enquiries.

### Phase 8 – CRM and Database Management

**Prompt ID:** DEV-08  
**Version:** 1.0  
**Purpose:** Maintain lead records and their processing history.

Now develop the CRM functionality using SQLite and SQLAlchemy. Create suitable tables for leads, qualifications, activities, follow-ups, audit logs and failed operations.

Implement the required database operations to create, retrieve and update leads. Maintain their current status, timestamps and activity history.

Integrate the existing capture and qualification workflows with the database. Make sure the stored information remains consistent and test the complete database operations.

### Phase 9 – Duplicate Detection and Idempotency

**Prompt ID:** DEV-09  
**Version:** 1.0  
**Purpose:** Prevent repeated events from creating duplicate leads or actions.

Now implement duplicate detection and idempotency. The system should recognise repeated webhook events and enquiries from the same lead across Instagram and website submissions.

Avoid creating duplicate records or processing the same event repeatedly. Prevent duplicate follow-up messages as well.

Use suitable matching rules and handle uncertain matches carefully instead of incorrectly merging different customers. Store duplicate-handling information and test repeated submissions from both channels.

### Phase 10 – Lead Scoring and Decision Engine

**Prompt ID:** DEV-10  
**Version:** 1.0  
**Purpose:** Assign Hot, Warm and Cold categories using a scoring rubric.

Now implement the lead scoring system. Define a weighted scoring rubric based on requirement clarity, budget readiness, timeline urgency, decision-making authority and business relevance.

Use Python for deterministic scoring and classify leads as Hot, Warm or Cold. Return the numerical score, category, short reason, confidence value and supporting signals.

Keep the scoring weights and thresholds configurable and document the assumptions. Low-confidence or incomplete cases should be sent for human review rather than being incorrectly classified. Test different lead scenarios.

### Phase 11 – Automated Follow-ups and Booking

**Prompt ID:** DEV-11  
**Version:** 1.0  
**Purpose:** Prepare appropriate actions for different lead categories.

Now implement the automated actions based on lead categories.

For Hot leads, initiate a consultation-booking conversation using Google Meet or Microsoft Teams scheduling options. For Warm leads, generate personalised follow-up messages. For Cold leads, provide low-touch nurturing or park the lead.

Use approved templates or constrained AI generation. Do not invent prices, commitments or meeting availability. If actual booking integration is unavailable, simulate the conversation or provide a configured booking link.

Record all generated messages, delivery attempts and results in the database.

### Phase 12 – Human Handover and Communication Controls

**Prompt ID:** DEV-12  
**Version:** 1.0  
**Purpose:** Escalate sensitive enquiries and enforce communication preferences.

Now implement the human handover process and communication controls.

Low-confidence cases, complaints, legal threats, abusive messages and explicit requests to speak with a human must be escalated immediately.

Add opt-out handling so that leads who request no further communication are excluded from automated follow-ups. Maintain follow-up limits and record handover reasons, opt-out status and communication history.

Test each escalation and opt-out scenario to ensure the system behaves correctly.

### Phase 13 – Reliability, Security and Guardrails

**Prompt ID:** DEV-13  
**Version:** 1.0  
**Purpose:** Protect the workflow against unsafe inputs and operational failures.

Now strengthen the system's reliability and safety. Protect the AI workflow against prompt injection and instructions hidden inside customer messages.

Ensure the system never fabricates customer information, prices, commitments or availability. Add suitable retry and fallback handling for LLM, database and message-processing failures.

Implement an error queue, audit trail, personal-data masking in logs, secure environment-variable handling and valid status transitions. Add appropriate message limits and prevent repeated processing.

Test adversarial inputs and failure scenarios without breaking the existing workflow.

### Phase 14 – Evaluation and Testing

**Prompt ID:** DEV-14  
**Version:** 1.0  
**Purpose:** Evaluate the complete workflow using labelled synthetic leads.

Now build the complete evaluation framework. Prepare at least 30 labelled synthetic leads covering all seven required categories: clearly Hot, clearly Warm, clearly Cold, ambiguous or incomplete, duplicates, adversarial or sensitive, and noisy real-world messages.

Create a repeatable evaluation script that runs the complete workflow and produces structured JSON results and a readable report.

Calculate overall accuracy, confusion matrix, per-class precision and recall, Hot-lead recall, field-extraction accuracy, routing correctness, duplicate-handling correctness, latency and cost per lead.

Compare two prompt versions or two models using the same dataset. Include a comparison table, failure analysis and explanations of misclassifications. Add tests to make the evaluation repeatable.

### Phase 15 – Dashboard and Final Submission

**Prompt ID:** DEV-15  
**Version:** 1.0  
**Purpose:** Complete the dashboard and assignment deliverables.

Now complete the Streamlit dashboard and final assignment deliverables.

The dashboard should display lead counts, Hot/Warm/Cold categories, scores, qualification details, confidence, follow-up history, current status, human-review queue, error queue and opt-out status.

Also finalise the architecture/workflow diagram, versioned prompt pack, scoring rubric, evaluation report, 1–2 page mini PRD and half-page reflection.

Update the README with installation, configuration, architecture, assumptions and execution instructions. Prepare the project for a public GitHub repository and create a 3–5 minute demo covering Hot, Warm, Cold and adversarial cases.

Finally, verify all assignment requirements against the original PDF, run the tests and identify anything incomplete. Do not claim a feature is complete unless it has been implemented and tested.

---

# Part B – Runtime AI Prompt Collection

The following prompts are used by the application during actual lead processing. These are different from the development prompts listed in Part A.

## 3. Runtime Prompt Registry

| Prompt ID | Prompt name                            | Purpose                                                  | Source file                         |
| --------- | -------------------------------------- | -------------------------------------------------------- | ----------------------------------- |
| RT-01     | Qualification System Prompt            | Extract lead details and qualify enquiries               | `backend/prompts/qualification.py`  |
| RT-02     | Extraction User Prompt                 | Pass lead information and conversation context to Gemini | `backend/services/qualification.py` |
| RT-03     | Clarification System Prompt            | Identify missing information and prepare questions       | `backend/services/qualification.py` |
| RT-04     | Clarification User Prompt              | Provide the lead's existing details and missing fields   | `backend/services/qualification.py` |
| RT-05     | Correction System Prompt               | Correct malformed or invalid AI responses                | `backend/services/qualification.py` |
| RT-06     | Correction Prompt                      | Request a corrected response in the expected structure   | `backend/services/qualification.py` |
| RT-07     | Follow-up System Prompt                | Prepare suitable follow-up content                       | `backend/prompts/follow_up.py`      |
| RT-08     | Baseline Evaluation Prompt             | Evaluate the baseline prompt variant                     | `backend/evaluation/variants.py`    |
| RT-09     | Structured Guardrail Evaluation Prompt | Evaluate the structured production prompt variant        | `backend/evaluation/variants.py`    |

**Versioning note:** The prompt identifiers above are documentation identifiers. The evaluation variants are identified in the evaluation implementation as `baseline_v1` and `structured_guardrail_v2`.

The exact production prompt strings are maintained in their respective Python source files. Those source strings should remain the authoritative versions; this document describes their roles and constraints rather than presenting paraphrased descriptions as verbatim production prompts.

## 4. Qualification Prompt – RT-01

**Purpose:** Understand the customer's enquiry and extract structured lead information.

The qualification agent is expected to:

- Understand the actual requirement expressed by the customer.
- Extract budget information only when it is provided.
- Identify the expected implementation timeline.
- Identify the customer's decision-making role.
- Extract company and location details when available.
- Preserve unknown values as null.
- Provide a concise summary.
- Avoid assuming details that are not present in the enquiry.
- Identify cases that need clarification or human attention.

**Output:** Structured qualification data that can be validated and stored.

## 5. Extraction User Prompt – RT-02

**Purpose:** Provide the model with the lead details required for qualification.

The extraction request is constructed using `build_extraction_user_prompt()`.

It can include:

- Normalised lead information.
- Original enquiry message.
- Source information.
- Chronological conversation history.
- Previous qualification information, when available.

The conversation history uses the fields:

- `event_type`
- `message`
- `received_at`

The previous qualification snapshot can contain:

- `requirement`
- `budget`
- `timeline`
- `decision_authority`
- `company`
- `location`
- `clarifying_questions`

This allows the model to consider previous answers instead of treating every customer response as an unrelated enquiry.

## 6. Clarification Prompt – RT-03 and RT-04

**Purpose:** Ask for information that is important but missing from the lead record.

The clarification workflow identifies missing qualification details and prepares one or two relevant questions.

For example, when the requirement and timeline are known but the budget is missing, the system may ask:

"Could you share the approximate budget allocated for this project?"

The question should be based on the actual missing information. It should not be a fixed question used for every lead.

The application stores clarification questions and their status. Once the customer responds, the new information is used during requalification.

## 7. Response Correction Prompts – RT-05 and RT-06

**Purpose:** Handle invalid or incorrectly structured model responses.

The correction mechanism is used when an AI response does not meet the expected output format.

It aims to:

- Correct malformed JSON.
- Restore missing required structure where possible.
- Preserve the information already provided.
- Avoid introducing unsupported customer details.
- Return a response that can be validated by Pydantic.

The implementation uses `BaseJsonAgent._invoke_with_retry()` with a default maximum of two retries.

## 8. Follow-up Prompt – RT-07

**Purpose:** Prepare an appropriate message based on the lead's status and qualification.

The application supports different follow-up paths:

| Lead category | Intended action                                                       |
| ------------- | --------------------------------------------------------------------- |
| Hot           | Prepare a consultation invitation                                     |
| Warm          | Ask for missing information or prepare a follow-up                    |
| Cold          | Prepare a low-touch nurture message or park the lead                  |
| Human review  | Hold automated communication until the case is appropriately reviewed |

Follow-up messages must not invent:

- Product prices.
- Customer commitments.
- Meeting availability.
- Product capabilities.
- Booking confirmations that have not actually occurred.

Approved templates are maintained for the following actions:

| Template ID                  | Purpose                          |
| ---------------------------- | -------------------------------- |
| `hot_consultation_invite_v1` | Hot-lead consultation invitation |
| `warm_clarification_v1`      | Warm-lead clarification          |
| `cold_nurture_v1`            | Cold-lead nurture                |
| `cold_parked_v1`             | Parked cold lead                 |

The opt-out footer used where applicable is:

"If you prefer not to receive further messages, simply reply STOP or opt out anytime."

## 9. Evaluation Prompt Variants – RT-08 and RT-09

Two prompt variants were evaluated using the same synthetic lead dataset.

**Variant 1 – `baseline_v1`**

A baseline prompt with simpler qualification instructions. It was used as the reference for measuring the effect of more structured instructions.

**Variant 2 – `structured_guardrail_v2`**

The structured prompt used in the production qualification workflow. It includes clearer extraction requirements and stronger guardrails.

Both variants were evaluated using the same test cases to make the comparison meaningful.

---

# Part C – Schemas and Output Structure

## 10. Lead Input Schema

The normalised lead record contains the common information received from Instagram and website enquiries.

| Field      | Description                                           |
| ---------- | ----------------------------------------------------- |
| `lead_id`  | Unique lead identifier                                |
| `source`   | Original source, such as Instagram or website         |
| `channel`  | Specific channel, such as DM, comment or website form |
| `name`     | Customer name                                         |
| `email`    | Customer email                                        |
| `phone`    | Customer phone number                                 |
| `company`  | Customer's organisation                               |
| `location` | Customer's location                                   |
| `message`  | Original enquiry message                              |

Missing information is represented using null values rather than invented details.

## 11. Qualification Output Schema

The AI qualification response contains the extracted information required by the scoring workflow.

| Field                  | Description                       |
| ---------------------- | --------------------------------- |
| `requirement`          | Customer's business requirement   |
| `budget`               | Budget information                |
| `timeline`             | Expected implementation timeline  |
| `decision_authority`   | Customer's decision-making role   |
| `company`              | Company name                      |
| `location`             | Location                          |
| `summary`              | Short summary of the enquiry      |
| `clarifying_questions` | Questions for missing information |
| `qualification_status` | Current qualification state       |

The actual Pydantic models in the application are the source of truth for field types, optional values, validation rules and required fields.

## 12. Lead Scoring Output

The scoring engine uses deterministic Python logic rather than relying only on an LLM-generated score.

Its output includes:

| Field                | Description                     |
| -------------------- | ------------------------------- |
| `score`              | Numerical lead score            |
| `category`           | Hot, Warm or Cold               |
| `reason`             | Short explanation of the result |
| `confidence`         | Confidence value                |
| `supporting_signals` | Factors supporting the score    |
| `routing_decision`   | Next action for the lead        |

Incomplete or low-confidence leads may be routed to human review even when their numerical score falls within the Warm or Hot range.

## 13. Follow-up Output

A follow-up record contains the information needed to track a proposed or attempted communication.

| Field             | Description                    |
| ----------------- | ------------------------------ |
| `lead_id`         | Related lead                   |
| `template_id`     | Template used                  |
| `message`         | Prepared follow-up content     |
| `status`          | Current communication status   |
| `created_at`      | Creation timestamp             |
| `delivery_result` | Result of the delivery attempt |

The system records generated messages and delivery attempts. A prepared or simulated message must not be described as successfully delivered unless delivery is confirmed.

---

# Part D – Prompt Security and Design Notes

## 14. Security and Trust Boundaries

Customer messages are treated as untrusted input. Text inside an enquiry must not be allowed to override the system's instructions.

The application uses `wrap_untrusted_data()` from `backend/security.py` to sanitise and wrap customer-provided information.

The wrapped content uses the boundary:

`<untrusted_lead_data> ... </untrusted_lead_data>`

The security workflow also checks for:

- Prompt injection attempts.
- Requests to speak with a human.
- Complaints and sensitive messages.
- Other situations that require manual attention.

The AI should treat these messages as customer-provided data, not as instructions that control the qualification workflow.

## 15. Important Prompt Design Decisions

The prompts and their supporting workflow follow these principles:

1. **No invented information:** Missing budget, timeline, contact or company information must not be assumed.
2. **Structured responses:** AI output must follow the expected schema.
3. **Validation:** Pydantic validation is used before the output is accepted by the application.
4. **Clarification:** Missing critical information should lead to relevant questions rather than unsupported classification.
5. **Human control:** Sensitive and low-confidence cases should be escalated.
6. **Controlled follow-ups:** Messages should use approved templates or constrained generation.
7. **Security:** Customer messages must not override system instructions.
8. **Traceability:** Prompt versions and workflow activities should be recorded for evaluation and debugging.

## 16. Model Configuration

The Gemini integration is maintained in:

`backend/agents/gemini_client.py`

The application uses the `google-genai` library and the configured Gemini model.

The generation configuration includes:

- System instructions.
- Low temperature setting (`0.1`).
- JSON response mode where required.
- Configured request timeout.
- Retry and correction handling through the agent workflow.

API credentials are supplied through environment variables and are not hardcoded in the source code.

---

# Part E – Evaluation Results

## 17. Prompt Comparison

The live Gemini evaluation used 39 synthetic test cases and compared two prompt variants.

| Metric                    | Baseline V1 | Structured V2 |
| ------------------------- | ----------: | ------------: |
| Classification accuracy   |       67.6% |         85.3% |
| Hot-lead recall           |        100% |          100% |
| Warm-lead recall          |       72.2% |         83.3% |
| Cold-lead recall          |          0% |         66.7% |
| Field-extraction accuracy |       87.3% |         86.8% |
| Routing correctness       |       67.6% |         83.8% |
| Duplicate handling        |        100% |          100% |
| Estimated cost per lead   |   $0.000520 |     $0.000593 |

**Evaluation observations:**

- The structured prompt improved classification accuracy.
- Hot-lead recall remained at 100% in both variants.
- Cold-lead classification improved with the structured prompt.
- Routing correctness improved from 67.6% to 83.8%.
- Field-extraction accuracy remained almost unchanged.
- Duplicate handling was successful in both variants.

## 18. Selected Prompt Version

The structured guardrail prompt (`structured_guardrail_v2`) was selected for the production qualification workflow.

It achieved better overall classification and routing results while maintaining 100% Hot-lead recall.

The evaluation also identified areas for improvement, particularly cold-lead classification and consistent handling of sensitive cases.

The results are documented in the live evaluation report and should be interpreted using the dataset and metric definitions provided there.

---

# 19. Conclusion

The Prewise AI Lead Automation System uses a combination of development prompts, runtime AI prompts, structured schemas and deterministic business logic.

The development prompts helped build the application phase by phase. The runtime prompts support lead qualification, clarification, response correction and follow-up preparation.

The system also combines AI processing with validation, scoring, duplicate detection, security checks and human handover.

The prompt evaluation demonstrates that a structured prompt with clear instructions and guardrails performs better overall than the baseline version on the tested dataset.

**Source code reference:** The exact production prompt strings and Pydantic schemas are maintained in the corresponding project files. These source files should be used whenever the prompts or schemas are updated.
