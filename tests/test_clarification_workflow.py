"""End-to-end tests for the AI clarification approval, simulated reply, requalification, and UI flow."""

import json
from pathlib import Path

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from streamlit.testing.v1 import AppTest

from backend.agents import QualificationAgent
from backend.api.routes.qualification import get_qualification_agent
from backend.database import Base, get_db
from backend.main import create_app
from frontend.api_client import PrewiseAPIClient

APP_PATH = str(Path(__file__).resolve().parent.parent / "frontend" / "app.py")


class RecordingLLMClient:
    """Fake LLM client recording prompts and returning queued JSON responses."""

    def __init__(self, responses: list[str], model_name: str = "gemini-3.5-flash-lite-test") -> None:
        self.responses = list(responses)
        self.model_name = model_name
        self.calls: list[dict[str, str]] = []

    def generate_json(self, *, system_prompt: str, user_prompt: str) -> str:
        self.calls.append({"system_prompt": system_prompt, "user_prompt": user_prompt})
        return self.responses.pop(0)


@pytest.fixture()
def clar_env(tmp_path):
    """Provide an isolated FastAPI TestClient, PrewiseAPIClient, and LLM queue helper."""
    db_path = tmp_path / "test_clarification.db"
    test_engine = create_engine(
        f"sqlite:///{db_path}",
        connect_args={"check_same_thread": False},
    )

    @event.listens_for(test_engine, "connect")
    def _fk_on(dbapi_conn, _rec) -> None:
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA foreign_keys=ON")
        cur.close()

    TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=test_engine)
    Base.metadata.create_all(bind=test_engine)

    app = create_app()

    def override_get_db():
        db = TestingSessionLocal()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db

    def use_llm(responses: list[str]) -> RecordingLLMClient:
        fake = RecordingLLMClient(responses)
        app.dependency_overrides[get_qualification_agent] = lambda: QualificationAgent(fake)
        return fake

    with TestClient(app) as client:
        yield client, PrewiseAPIClient("http://testserver", client=client), use_llm

    app.dependency_overrides.clear()
    test_engine.dispose()


def test_full_clarification_approval_reply_requalification_and_score_progression(clar_env) -> None:
    """Incomplete lead -> Gemini questions -> approval gate -> simulated reply -> requalify -> Hot score."""
    client, _, use_llm = clar_env

    # 1. Capture incomplete lead
    lead_id = client.post(
        "/api/v1/enquiries/website",
        json={
            "full_name": "Kavya Rao",
            "email": "kavya@brightstudio.io",
            "message": "We want to automate Instagram DM enquiries for our studio.",
        },
    ).json()["result"]["lead_id"]

    # 2. Initial qualification generates Gemini clarifying questions
    use_llm(
        [
            json.dumps(
                {
                    "is_valid_enquiry": True,
                    "requirement": "Automate Instagram DM enquiries",
                    "budget": None,
                    "timeline": None,
                    "decision_authority": None,
                    "summary": "Studio wants IG DM automation; budget and timeline missing.",
                }
            ),
            json.dumps(
                {
                    "questions": [
                        "What budget have you allocated for automating Instagram DMs?",
                        "What is your target launch timeline?",
                    ]
                }
            ),
        ]
    )
    q1 = client.post(f"/api/v1/leads/{lead_id}/qualify").json()["qualification"]
    assert q1["status"] == "needs_clarification"
    assert q1["clarification_status"] == "pending_clarification"
    assert len(q1["clarifying_questions"]) == 2

    # 3. Initial score: Warm (30) + routed to human_review due to incomplete fields
    s1 = client.post(f"/api/v1/leads/{lead_id}/score").json()["result"]
    assert s1["score"] == 30
    assert s1["classification"] == "Warm"
    assert s1["routing_decision"] == "human_review"

    # 4. Sending clarification before explicit approval must be blocked (409)
    assert client.post(f"/api/v1/leads/{lead_id}/clarification/send").status_code == 409

    # 5. Approve and send simulated clarification (no real external message sent)
    app_res = client.post(
        f"/api/v1/leads/{lead_id}/clarification/approve",
        json={"approved_by": "ops.lead"},
    )
    assert app_res.status_code == 200
    assert app_res.json()["qualification"]["clarification_status"] == "approved"

    send_res = client.post(f"/api/v1/leads/{lead_id}/clarification/send")
    assert send_res.status_code == 200
    send_body = send_res.json()
    assert send_body["qualification"]["clarification_status"] == "simulated_sent"
    assert send_body["message"]["delivery_status"] == "simulated_sent"
    assert send_body["message"]["action_type"] == "clarification_request"
    assert send_body["message"]["clarifying_questions_included"] == q1["clarifying_questions"]

    # 6. Submit customer reply providing budget, timeline, role, and company
    tracker = use_llm(
        [
            json.dumps(
                {
                    "is_valid_enquiry": True,
                    "requirement": "Automate Instagram DM enquiries",
                    "budget": "$12,000",
                    "timeline": "2 weeks",
                    "decision_authority": "Founder",
                    "company": "Bright Studio",
                    "summary": "Founder at Bright Studio wants IG DM automation ($12,000, 2 weeks).",
                }
            )
        ]
    )
    resp_res = client.post(
        f"/api/v1/leads/{lead_id}/clarification/respond",
        json={
            "customer_response": "Our budget is $12,000 and we want to launch in 2 weeks. I am the Founder.",
            "company": "Bright Studio",
        },
    )
    assert resp_res.status_code == 200
    body = resp_res.json()

    # Complete conversation + prior qualification context were sent to Gemini
    assert len(tracker.calls) == 1
    sent_prompt = tracker.calls[0]["user_prompt"]
    assert "We want to automate Instagram DM enquiries for our studio." in sent_prompt
    assert "Our budget is $12,000" in sent_prompt
    assert "prior_qualification" in sent_prompt

    assert body["previous_score"] == 30
    assert body["previous_classification"] == "Warm"
    assert body["previous_routing"] == "human_review"
    assert body["new_score"] == 100
    assert body["new_classification"] == "Hot"
    assert body["new_routing"] == "priority_sales"
    assert body["score_delta"] == 70

    # History preserves both events, both qualifications, and simulated clarification message
    history = client.get(f"/api/v1/leads/{lead_id}/history").json()
    assert len(history["events"]) == 2
    assert history["events"][1]["event_type"] == "clarification_reply"
    assert len(history["qualifications"]) == 2
    assert history["qualifications"][0]["score"] == 30
    assert history["qualifications"][1]["score"] == 100
    assert history["lead"]["full_name"] == "Kavya Rao"  # Existing details preserved
    assert history["lead"]["company"] == "Bright Studio"  # Missing detail filled
    assert len(history["follow_ups"]) == 1


def test_partial_clarification_reply_stays_warm_and_routes_to_human_review(clar_env) -> None:
    """Partial reply scoring in Warm range (57) stays Warm and routes to human_review when incomplete."""
    client, _, use_llm = clar_env

    lead_id = client.post(
        "/api/v1/enquiries/website",
        json={
            "full_name": "Samira Khan",
            "email": "samira@kco.io",
            "message": "Looking for CRM automation workflows.",
        },
    ).json()["result"]["lead_id"]

    use_llm(
        [
            json.dumps(
                {
                    "is_valid_enquiry": True,
                    "requirement": "CRM automation workflows",
                    "budget": None,
                    "timeline": None,
                    "summary": "Needs CRM automation; budget & timeline missing.",
                }
            ),
            json.dumps({"questions": ["What budget do you have?", "When do you plan to launch?"]}),
        ]
    )
    client.post(f"/api/v1/leads/{lead_id}/qualify")
    s1 = client.post(f"/api/v1/leads/{lead_id}/score").json()["result"]
    assert s1["score"] == 30

    client.post(f"/api/v1/leads/{lead_id}/clarification/approve")
    client.post(f"/api/v1/leads/{lead_id}/clarification/send")

    # Reply provides budget ($3,000 -> 18) and role (Manager -> 9), but timeline still missing
    use_llm(
        [
            json.dumps(
                {
                    "is_valid_enquiry": True,
                    "requirement": "CRM automation workflows",
                    "budget": "$3,000",
                    "timeline": None,
                    "decision_authority": "Operations Manager",
                    "summary": "Ops Manager has $3,000 budget; timeline still missing.",
                }
            ),
            json.dumps({"questions": ["What is your target launch date?"]}),
        ]
    )
    res = client.post(
        f"/api/v1/leads/{lead_id}/clarification/respond",
        json={"customer_response": "I am Operations Manager and budget is $3,000."},
    )
    assert res.status_code == 200
    data = res.json()
    assert data["previous_score"] == 30
    assert data["new_score"] == 57  # 30 (req) + 18 (budget) + 0 (timeline) + 9 (authority)
    assert data["new_classification"] == "Warm"
    assert data["new_routing"] == "human_review"
    assert data["updated_qualification"]["status"] == "needs_clarification"
    assert data["updated_qualification"]["missing_critical_fields"] == ["timeline"]


def test_clarification_preserves_complaint_opt_out_and_manual_review_guards(clar_env) -> None:
    """Complaint triggers, opt-outs, and resolved_manually restrictions remain enforced."""
    client, _, use_llm = clar_env

    # 1. Sensitive complaint lead cannot send simulated clarifications while un-cleared
    comp_id = client.post(
        "/api/v1/enquiries/website",
        json={
            "full_name": "Jordan Case",
            "email": "jordan@case.io",
            "message": "Formal complaint: overcharged. Need CRM automation setup.",
        },
    ).json()["result"]["lead_id"]

    use_llm(
        [
            json.dumps(
                {
                    "is_valid_enquiry": True,
                    "requirement": "CRM automation setup",
                    "budget": None,
                    "timeline": None,
                    "summary": "Complaint plus CRM request.",
                }
            ),
            json.dumps({"questions": ["What timeline are you targeting?"]}),
        ]
    )
    client.post(f"/api/v1/leads/{comp_id}/qualify")
    assert client.post(f"/api/v1/leads/{comp_id}/clarification/approve").status_code == 409

    # 2. Normal incomplete lead whose customer reply contains a complaint stays in human_review
    lead_id = client.post(
        "/api/v1/enquiries/website",
        json={"full_name": "Riley Reed", "email": "riley@reed.co", "message": "Interested in AI workflows."},
    ).json()["result"]["lead_id"]
    use_llm(
        [
            json.dumps({"is_valid_enquiry": True, "requirement": "AI workflows", "summary": "Needs AI workflows."}),
            json.dumps({"questions": ["What is your budget and timeline?"]}),
        ]
    )
    client.post(f"/api/v1/leads/{lead_id}/qualify")
    client.post(f"/api/v1/leads/{lead_id}/clarification/approve")
    client.post(f"/api/v1/leads/{lead_id}/clarification/send")

    use_llm(
        [
            json.dumps(
                {
                    "is_valid_enquiry": True,
                    "requirement": "AI workflows",
                    "budget": "$15,000",
                    "timeline": "ASAP",
                    "decision_authority": "CEO",
                    "summary": "Customer complained and threatened legal notice despite $15k budget.",
                }
            )
        ]
    )
    reply_res = client.post(
        f"/api/v1/leads/{lead_id}/clarification/respond",
        json={"customer_response": "I will contact my lawyer about this overcharge, even though budget is $15k ASAP as CEO."},
    )
    assert reply_res.status_code == 200
    assert reply_res.json()["new_routing"] == "human_review"
    assert client.post(f"/api/v1/leads/{lead_id}/follow-up").status_code == 409

    # 3. Opt-out inside customer reply immediately opts lead out and blocks automation
    opt_id = client.post(
        "/api/v1/enquiries/website",
        json={"full_name": "Pat Zero", "email": "pat@zero.io", "message": "Need chatbot help."},
    ).json()["result"]["lead_id"]
    use_llm(
        [
            json.dumps({"is_valid_enquiry": True, "requirement": "Chatbot", "summary": "Needs chatbot."}),
            json.dumps({"questions": ["What budget do you have?"]}),
        ]
    )
    client.post(f"/api/v1/leads/{opt_id}/qualify")
    client.post(f"/api/v1/leads/{opt_id}/clarification/approve")
    client.post(f"/api/v1/leads/{opt_id}/clarification/send")

    opt_reply = client.post(
        f"/api/v1/leads/{opt_id}/clarification/respond",
        json={"customer_response": "STOP messaging me, please unsubscribe."},
    )
    assert opt_reply.status_code == 409
    assert client.get(f"/api/v1/leads/{opt_id}").json()["is_opted_out"] is True


def test_streamlit_clarification_ui_end_to_end(clar_env) -> None:
    """Dashboard displays Gemini questions, enforces approval checkbox, simulates reply, and shows score delta."""
    _, api_client, use_llm = clar_env

    lead_id = api_client.submit_website_enquiry(
        {
            "full_name": "Dev Mehta",
            "email": "dev@studiomehta.io",
            "message": "Looking to automate Instagram lead replies.",
        }
    )["result"]["lead_id"]

    use_llm(
        [
            json.dumps(
                {
                    "is_valid_enquiry": True,
                    "requirement": "Automate Instagram lead replies",
                    "budget": None,
                    "timeline": None,
                    "summary": "Studio needs IG lead reply automation.",
                }
            ),
            json.dumps(
                {
                    "questions": [
                        "What budget range is planned for this IG automation?",
                        "When are you aiming to go live?",
                    ]
                }
            ),
        ]
    )
    api_client.qualify_lead(lead_id)
    api_client.score_lead(lead_id)

    at = AppTest.from_file(APP_PATH, default_timeout=30)
    at.session_state["_api_client"] = api_client
    at.run()
    assert not at.exception

    # Gemini questions displayed verbatim, and Send button disabled until approval checkbox ticked
    md_text = "\n".join(m.value for m in at.markdown)
    assert "What budget range is planned for this IG automation?" in md_text
    assert "When are you aiming to go live?" in md_text

    send_clar_btn = next(b for b in at.button if b.label == "Approve & Send Simulated Clarification")
    assert send_clar_btn.disabled is True

    # Approve via checkbox -> send simulated clarification
    qual_id = api_client.get_lead_history(lead_id)["latest_qualification"]["id"]
    at.checkbox(key=f"clar_approve_chk_{lead_id}_{qual_id}").check().run()
    assert not at.exception
    send_clar_btn = next(b for b in at.button if b.label == "Approve & Send Simulated Clarification")
    assert send_clar_btn.disabled is False
    send_clar_btn.click().run()
    assert not at.exception
    assert any("Simulated clarification recorded" in s.value for s in at.success)

    # Submit customer reply in dashboard UI -> requalify + rescore -> verify score diff metrics
    use_llm(
        [
            json.dumps(
                {
                    "is_valid_enquiry": True,
                    "requirement": "Automate Instagram lead replies",
                    "budget": "$10,000",
                    "timeline": "2 weeks",
                    "decision_authority": "Founder",
                    "company": "Studio Mehta",
                    "summary": "Founder at Studio Mehta confirmed $10k budget and 2-week launch.",
                }
            )
        ]
    )
    at.text_area(key=f"clar_reply_msg_{lead_id}_{qual_id}").set_value(
        "Budget is $10,000 and we go live in 2 weeks. I am the Founder."
    )
    at.text_input(key=f"clar_reply_company_{lead_id}_{qual_id}").set_value("Studio Mehta")
    reply_btn = next(b for b in at.button if b.label == "Submit Customer Response & Requalify")
    reply_btn.click().run()
    assert not at.exception

    metrics_by_label = {m.label: m for m in at.metric}
    assert metrics_by_label["Updated Lead Score"].value == "100/100"
    assert "+70 (was 30/100)" in (metrics_by_label["Updated Lead Score"].delta or "")
    assert metrics_by_label["Classification"].value == "Hot"
    assert metrics_by_label["Routing"].value == "priority_sales"
