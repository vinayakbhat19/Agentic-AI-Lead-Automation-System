"""End-to-end integration tests for the Streamlit dashboard and FastAPI workflow."""

import json
from pathlib import Path

from fastapi.testclient import TestClient
import httpx
import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from streamlit.testing.v1 import AppTest

from backend.agents import QualificationAgent
from backend.api.routes.qualification import get_qualification_agent
from backend.database import Base, get_db
from backend.main import create_app
from frontend.api_client import BackendAPIError, PrewiseAPIClient

APP_PATH = str(Path(__file__).resolve().parent.parent / "frontend" / "app.py")


class QueueLLMClient:
    """Fake LLM double returning queued JSON responses."""

    def __init__(self, responses: list[str], model_name: str = "gemini-2.5-flash-test") -> None:
        self.responses = list(responses)
        self.model_name = model_name

    def generate_json(self, *, system_prompt: str, user_prompt: str) -> str:
        return self.responses.pop(0)


@pytest.fixture()
def e2e_env(tmp_path):
    """Provide an isolated FastAPI TestClient, PrewiseAPIClient, and LLM helper."""
    db_path = tmp_path / "test_e2e_dashboard.db"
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

    def use_qual_llm(responses: list[str]) -> None:
        fake = QueueLLMClient(responses)
        app.dependency_overrides[get_qualification_agent] = lambda: QualificationAgent(fake)

    with TestClient(app) as test_client:
        api_client = PrewiseAPIClient("http://testserver", client=test_client)
        yield test_client, api_client, use_qual_llm

    app.dependency_overrides.clear()
    test_engine.dispose()


def test_dashboard_handles_empty_state_health_and_backend_errors(e2e_env) -> None:
    """Dashboard handles empty DB, healthy backend, and unreachable backend cleanly."""
    _, api_client, _ = e2e_env

    # 1. Empty state renders cleanly with zero KPIs
    at = AppTest.from_file(APP_PATH, default_timeout=30)
    at.session_state["_api_client"] = api_client
    at.run()
    assert not at.exception

    metrics = {m.label: m.value for m in at.metric}
    assert metrics["Total Leads"] == "0"
    assert metrics["Hot Leads"] == "0"
    assert metrics["Warm Leads"] == "0"
    assert metrics["Cold Leads"] == "0"
    assert metrics["Pending Reviews"] == "0"

    # Sidebar health check works
    at.sidebar.button[0].click().run()
    assert any("Backend is reachable and healthy." in s.value for s in at.sidebar.success)

    # 2. Unreachable backend shows graceful error without crashing
    def broken_handler(_: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("Connection refused")

    broken_http = httpx.Client(transport=httpx.MockTransport(broken_handler), base_url="http://offline")
    offline_client = PrewiseAPIClient("http://offline", client=broken_http)

    at_offline = AppTest.from_file(APP_PATH, default_timeout=30)
    at_offline.session_state["_api_client"] = offline_client
    at_offline.run()
    assert not at_offline.exception
    assert any("Unable to load dashboard data" in e.value for e in at_offline.error)


def test_end_to_end_capture_to_dashboard_and_human_handover(e2e_env) -> None:
    """Full flow: capture -> qualify -> score -> follow-up -> handover -> UI review clearance."""
    _, api_client, use_qual_llm = e2e_env

    # 1. Hot Website lead -> qualify -> score -> Google Meet invite
    hot_res = api_client.submit_website_enquiry(
        {
            "full_name": "Elena Vance",
            "email": "elena@vancetech.io",
            "company": "Vance Tech",
            "location": "San Francisco, CA",
            "message": "VP of Growth at Vance Tech. $20k budget, launching AI lead automation in 2 weeks.",
        }
    )
    hot_id = hot_res["result"]["lead_id"]
    use_qual_llm(
        [
            json.dumps(
                {
                    "is_valid_enquiry": True,
                    "requirement": "AI lead automation",
                    "budget": "$20,000",
                    "timeline": "2 weeks",
                    "decision_authority": "VP of Growth",
                    "company": "Vance Tech",
                    "location": "San Francisco, CA",
                    "summary": "VP wants AI lead automation ($20k, 2 weeks).",
                }
            )
        ]
    )
    api_client.qualify_lead(hot_id)
    api_client.score_lead(hot_id)
    api_client.send_follow_up(hot_id, meeting_platform="google_meet")

    # 2. Cold Website lead -> qualify -> score -> parked
    cold_res = api_client.submit_website_enquiry(
        {
            "full_name": "Evan Cole",
            "email": "evan@student.edu",
            "message": "Student browsing for homework, no budget, next year.",
        }
    )
    cold_id = cold_res["result"]["lead_id"]
    use_qual_llm(
        [
            json.dumps(
                {
                    "is_valid_enquiry": True,
                    "requirement": "Just browsing for homework",
                    "budget": "No budget",
                    "timeline": "Next year",
                    "decision_authority": "Student",
                    "summary": "Student research enquiry.",
                }
            )
        ]
    )
    api_client.qualify_lead(cold_id)
    api_client.score_lead(cold_id)
    api_client.send_follow_up(cold_id, cold_action="park")

    # 3. Incomplete Warm Instagram DM -> qualify -> score -> enters Pending Human Review
    warm_ig = api_client.submit_instagram_webhook(
        {
            "event_type": "dm",
            "sender": {"ig_user_id": "ig_e2e_warm", "username": "growth_studio"},
            "message": "We want to automate our Instagram enquiries.",
        }
    )
    warm_id = warm_ig["results"][0]["lead_id"]
    use_qual_llm(
        [
            json.dumps(
                {
                    "is_valid_enquiry": True,
                    "requirement": "Automate Instagram enquiries",
                    "budget": None,
                    "timeline": None,
                    "summary": "Studio wants IG automation; budget/timeline missing.",
                }
            ),
            json.dumps(
                {
                    "questions": [
                        "What budget range are you considering?",
                        "When are you hoping to launch?",
                    ]
                }
            ),
        ]
    )
    api_client.qualify_lead(warm_id)
    api_client.score_lead(warm_id)

    # Blocked from automated follow-up while under review
    with pytest.raises(BackendAPIError) as exc_info:
        api_client.send_follow_up(warm_id)
    assert exc_info.value.status_code == 409

    # 4. Legal complaint website submission -> immediate urgent human review
    legal_res = api_client.submit_website_enquiry(
        {
            "full_name": "Derek Hale",
            "email": "derek@hale.co",
            "message": "My lawyer will contact you regarding legal action over this billing issue.",
        }
    )
    legal_id = legal_res["result"]["lead_id"]

    # 5. Render Streamlit Dashboard and verify KPIs, filters, and review queue
    at = AppTest.from_file(APP_PATH, default_timeout=30)
    at.session_state["_api_client"] = api_client
    at.run()
    assert not at.exception

    metrics = {m.label: m.value for m in at.metric}
    assert metrics["Total Leads"] == "4"
    assert metrics["Hot Leads"] == "1"
    assert metrics["Warm Leads"] == "1"
    assert metrics["Cold Leads"] == "1"
    assert metrics["Pending Reviews"] == "2"  # warm_id + legal_id
    assert metrics["Avg Score"] != "—"

    # Filter Leads tab by source="instagram"
    source_box = next(sb for sb in at.selectbox if sb.label == "Filter by Source")
    source_box.select("instagram").run()
    assert not at.exception

    # Assign reviewer and clear warm_id in Human Reviews section via API client,
    # then verify dashboard updates Pending Reviews -> 1 and follow-up unblocks
    api_client.assign_reviewer(warm_id, reviewer="reviewer.jane")
    api_client.update_review(
        warm_id,
        review_status="cleared",
        review_outcome="Cleared for clarifying follow-up",
    )
    fu_res = api_client.send_follow_up(warm_id)
    assert fu_res["follow_up"]["delivery_status"] == "simulated_sent"
    assert len(fu_res["follow_up"]["clarifying_questions_included"]) == 2

    # Opt out legal_id and verify opt-out persisted
    api_client.opt_out_lead(legal_id, reason="Escalated legal matter")
    with pytest.raises(BackendAPIError) as opt_exc:
        api_client.qualify_lead(legal_id)
    assert opt_exc.value.status_code == 409

    # Re-run dashboard and confirm Pending Reviews updated to 1
    at_updated = AppTest.from_file(APP_PATH, default_timeout=30)
    at_updated.session_state["_api_client"] = api_client
    at_updated.run()
    assert not at_updated.exception
    updated_metrics = {m.label: m.value for m in at_updated.metric}
    assert updated_metrics["Pending Reviews"] == "1"


def test_capture_simulator_clears_stale_form_values_and_creates_separate_leads(e2e_env) -> None:
    """Submitting Rahul then Arjun via Capture Simulator clears stale fields and creates 2 separate leads."""
    test_client, api_client, _ = e2e_env

    at = AppTest.from_file(APP_PATH, default_timeout=30)
    at.session_state["_api_client"] = api_client
    at.run()
    assert not at.exception

    # 1. Submit Rahul Sharma via Website Enquiry simulator form
    at.text_input(key="sim_web_full_name").set_value("Rahul Sharma")
    at.text_input(key="sim_web_email").set_value("rahul.sharma@example.com")
    at.text_input(key="sim_web_phone").set_value("+91 9876543210")
    at.text_input(key="sim_web_company").set_value("TechNova Solutions")
    at.text_area(key="sim_web_message").set_value(
        "We want an AI customer support chatbot with $10,000 budget."
    )
    submit_web = next(b for b in at.button if b.label == "Submit Website Enquiry")
    submit_web.click().run()
    assert not at.exception
    assert any("Captured Website Lead #1" in s.value for s in at.success)

    # Stale inputs from Rahul's submission must be cleared after submit
    assert at.text_input(key="sim_web_phone").value == ""
    assert at.text_input(key="sim_web_company").value == ""

    # 2. Submit Arjun Mehta in the same dashboard session without re-entering Rahul's phone/company
    at.text_input(key="sim_web_full_name").set_value("Arjun Mehta")
    at.text_input(key="sim_web_email").set_value("arjun.mehta@example.com")
    at.text_area(key="sim_web_message").set_value(
        "We need an AI lead workflow with $15,000 approved budget immediately."
    )
    submit_web = next(b for b in at.button if b.label == "Submit Website Enquiry")
    submit_web.click().run()
    assert not at.exception
    assert any("Captured Website Lead #2" in s.value for s in at.success)

    leads = test_client.get("/api/v1/leads").json()
    assert len(leads) == 2
    leads_by_id = {lead["id"]: lead for lead in leads}
    assert leads_by_id[1]["full_name"] == "Rahul Sharma"
    assert leads_by_id[1]["email"] == "rahul.sharma@example.com"
    assert leads_by_id[1]["phone"] == "+91 9876543210"
    assert leads_by_id[1]["company"] == "TechNova Solutions"

    assert leads_by_id[2]["full_name"] == "Arjun Mehta"
    assert leads_by_id[2]["email"] == "arjun.mehta@example.com"
    assert leads_by_id[2]["phone"] is None
    assert leads_by_id[2]["company"] is None

    # 3. Also verify Instagram simulator clears fields between submissions
    at.text_input(key="sim_ig_user_id").set_value("ig_rahul_1")
    at.text_input(key="sim_ig_username").set_value("rahul_ig")
    at.text_input(key="sim_ig_full_name").set_value("Rahul Sharma")
    at.text_input(key="sim_ig_email").set_value("rahul.sharma@example.com")
    at.text_area(key="sim_ig_message").set_value("Checking via IG DM")
    submit_ig = next(b for b in at.button if b.label == "Send Instagram Webhook")
    submit_ig.click().run()
    assert not at.exception
    assert at.text_input(key="sim_ig_user_id").value == ""
    assert at.text_input(key="sim_ig_username").value == ""

    at.text_input(key="sim_ig_user_id").set_value("ig_arjun_2")
    at.text_input(key="sim_ig_username").set_value("arjun_ig")
    at.text_input(key="sim_ig_full_name").set_value("Arjun Mehta")
    at.text_input(key="sim_ig_email").set_value("arjun.mehta@example.com")
    at.text_area(key="sim_ig_message").set_value("Arjun IG DM enquiry")
    submit_ig = next(b for b in at.button if b.label == "Send Instagram Webhook")
    submit_ig.click().run()
    assert not at.exception

    leads_after_ig = test_client.get("/api/v1/leads").json()
    assert len(leads_after_ig) == 2  # Cross-channel IG merged into Rahul (#1) and Arjun (#2) cleanly!


@pytest.mark.parametrize(
    ("review_status", "expected_banner_fragment"),
    [
        ("pending_review", "Review status: `pending_review`."),
        ("in_review", "Review status: `in_review`."),
        ("escalated", "Review status: `escalated`."),
        ("resolved_manually", "Review status: `resolved_manually`."),
    ],
)
def test_dashboard_scoring_enabled_and_banner_accurate_for_review_statuses(
    e2e_env,
    review_status: str,
    expected_banner_fragment: str,
) -> None:
    """Run Lead Scoring stays enabled, displays exact review status, preserves it, and keeps follow-up disabled."""
    test_client, api_client, use_qual_llm = e2e_env

    lead_id = api_client.submit_website_enquiry(
        {
            "full_name": "Nina Patel",
            "email": "nina@patel.co",
            "message": "Formal complaint about onboarding delay, need $12,000 AI workflow next week.",
        }
    )["result"]["lead_id"]

    use_qual_llm(
        [
            json.dumps(
                {
                    "is_valid_enquiry": True,
                    "requirement": "AI workflow",
                    "budget": "$12,000",
                    "timeline": "Next week",
                    "decision_authority": "Founder",
                    "summary": "Sensitive complaint with urgent $12k AI workflow.",
                }
            )
        ]
    )
    api_client.qualify_lead(lead_id)

    if review_status == "in_review":
        api_client.assign_reviewer(lead_id, reviewer="reviewer.nina")
    elif review_status in ("escalated", "resolved_manually"):
        api_client.update_review(
            lead_id,
            review_status=review_status,
            assigned_reviewer="reviewer.nina",
            review_outcome=f"Marked {review_status}",
        )

    at = AppTest.from_file(APP_PATH, default_timeout=30)
    at.session_state["_api_client"] = api_client
    at.run()
    assert not at.exception

    banners = [w.value for w in at.warning] + [i.value for i in at.info]
    assert any(expected_banner_fragment in b for b in banners)
    assert not any("under human review" in b.lower() for b in banners)

    score_btn = next(b for b in at.button if b.label == "Run Lead Scoring")
    follow_btn = next(b for b in at.button if b.label == "Send Automated Follow-Up")
    assert score_btn.disabled is False
    assert follow_btn.disabled is True

    score_btn.click().run()
    assert not at.exception
    assert any("Score calculated: 100/100 — Hot" in s.value for s in at.success)

    # Review status unchanged, and Send Automated Follow-Up remains disabled
    assert test_client.get(f"/api/v1/leads/{lead_id}").json()["review_status"] == review_status
    assert next(b for b in at.button if b.label == "Send Automated Follow-Up").disabled is True
