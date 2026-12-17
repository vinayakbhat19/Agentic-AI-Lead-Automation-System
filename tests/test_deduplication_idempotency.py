"""Tests for duplicate lead detection, cross-channel merging, and idempotency."""

import json

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

from backend.agents import QualificationAgent
from backend.api.routes.qualification import get_qualification_agent
from backend.database import Base, get_db
from backend.main import create_app


class TrackingLLMClient:
    """Fake LLM double tracking invocation count."""

    def __init__(self, responses: list[str], model_name: str = "gemini-2.5-flash-test") -> None:
        self.responses = list(responses)
        self.model_name = model_name
        self.calls: list[dict[str, str]] = []

    def generate_json(self, *, system_prompt: str, user_prompt: str) -> str:
        self.calls.append({"system_prompt": system_prompt, "user_prompt": user_prompt})
        return self.responses.pop(0)


@pytest.fixture()
def idempotency_env(tmp_path):
    """Provide an isolated TestClient and LLM helper for deduplication tests."""
    db_path = tmp_path / "test_dedup.db"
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

    def use_llm(responses: list[str]) -> TrackingLLMClient:
        fake = TrackingLLMClient(responses)
        app.dependency_overrides[get_qualification_agent] = lambda: QualificationAgent(fake)
        return fake

    with TestClient(app) as client:
        yield client, use_llm

    app.dependency_overrides.clear()
    test_engine.dispose()


def test_repeated_payloads_without_external_event_id_are_idempotent(idempotency_env) -> None:
    """Identical repeated webhooks or form submissions without IDs do not duplicate rows."""
    client, _ = idempotency_env

    ig_payload = {
        "event_type": "dm",
        "sender": {"username": "no_id_user"},
        "message": "Hello, what is your turnaround time?",
    }
    r1 = client.post("/api/v1/webhooks/instagram", json=ig_payload)
    r2 = client.post("/api/v1/webhooks/instagram", json=ig_payload)
    assert r1.status_code == 200 and r2.status_code == 200
    assert r1.json()["results"][0]["duplicate"] is False
    assert r2.json()["results"][0]["duplicate"] is True
    assert r2.json()["results"][0]["event_id"] == r1.json()["results"][0]["event_id"]

    # Different message from same user is NOT a duplicate event, but shares the same lead
    r3 = client.post(
        "/api/v1/webhooks/instagram",
        json={
            "event_type": "dm",
            "sender": {"username": "NO_ID_USER"},  # Case-insensitive handle match
            "message": "Also, do you support HubSpot?",
        },
    )
    assert r3.status_code == 200
    assert r3.json()["results"][0]["duplicate"] is False
    assert r3.json()["results"][0]["lead_id"] == r1.json()["results"][0]["lead_id"]
    assert len(client.get("/api/v1/webhooks/instagram/events").json()) == 2

    # Repeated anonymous DM without sender or ID is also deduplicated
    anon = {"event_type": "dm", "message": "Anonymous pricing check"}
    a1 = client.post("/api/v1/webhooks/instagram", json=anon)
    a2 = client.post("/api/v1/webhooks/instagram", json=anon)
    assert a1.json()["results"][0]["duplicate"] is False
    assert a2.json()["results"][0]["duplicate"] is True

    # Repeated website submission without ID is deduplicated
    web = {"email": "dup@web.io", "message": "Please send a proposal."}
    w1 = client.post("/api/v1/enquiries/website", json=web)
    w2 = client.post("/api/v1/enquiries/website", json=web)
    assert w1.json()["result"]["duplicate"] is False
    assert w2.json()["result"]["duplicate"] is True
    assert len(client.get("/api/v1/enquiries/website").json()) == 1


def test_cross_channel_deduplication_website_then_instagram_then_ig_followup(idempotency_env) -> None:
    """Website lead followed by Instagram DMs (with and without email) stay one lead."""
    client, _ = idempotency_env

    # 1. Website enquiry arrives first
    web_res = client.post(
        "/api/v1/enquiries/website",
        json={
            "full_name": "Maya Lin",
            "email": "Maya@LinStudio.com",
            "company": "Lin Studio",
            "message": "Interested in lead automation.",
        },
    )
    assert web_res.status_code == 200
    lead_id = web_res.json()["result"]["lead_id"]

    # 2. Same person sends an Instagram DM with email + ig_user_id + username
    ig_res_1 = client.post(
        "/api/v1/webhooks/instagram",
        json={
            "event_type": "dm",
            "external_event_id": "ig_maya_1",
            "sender": {
                "ig_user_id": "ig_maya_id",
                "username": "MayaLin_Design",
                "email": "maya@linstudio.com",
                "phone": "+1 (415) 555-0190",
            },
            "message": "Also reached out on IG!",
        },
    )
    assert ig_res_1.status_code == 200
    assert ig_res_1.json()["results"][0]["lead_id"] == lead_id

    # 3. Same person sends another IG DM using ONLY ig_user_id (no email)
    ig_res_2 = client.post(
        "/api/v1/webhooks/instagram",
        json={
            "event_type": "dm",
            "external_event_id": "ig_maya_2",
            "sender": {"ig_user_id": "ig_maya_id"},
            "message": "Following up here.",
        },
    )
    assert ig_res_2.status_code == 200
    assert ig_res_2.json()["results"][0]["lead_id"] == lead_id

    # 4. Same person comments using ONLY username in different case (no email, no ig_user_id)
    ig_res_3 = client.post(
        "/api/v1/webhooks/instagram",
        json={
            "event_type": "comment",
            "external_event_id": "ig_maya_3",
            "sender": {"username": "mayalin_design"},
            "message": "Checking comments too!",
        },
    )
    assert ig_res_3.status_code == 200
    assert ig_res_3.json()["results"][0]["lead_id"] == lead_id

    leads = client.get("/api/v1/leads").json()
    assert len(leads) == 1
    assert leads[0]["source"] == "website"  # Original source preserved
    assert leads[0]["full_name"] == "Maya Lin"  # Existing info preserved
    assert leads[0]["company"] == "Lin Studio"
    assert leads[0]["phone"] == "+1 (415) 555-0190"  # Newly available detail merged
    assert leads[0]["external_user_id"] == "ig_maya_id"


def test_cross_channel_phone_matching_and_incomplete_isolation(idempotency_env) -> None:
    """Matching formatted phone numbers merges leads; distinct anonymous leads stay separate."""
    client, _ = idempotency_env

    # Instagram lead form with formatted phone only (no email)
    ig_res = client.post(
        "/api/v1/webhooks/instagram",
        json={
            "event_type": "lead_form",
            "external_event_id": "ig_phone_1",
            "form_fields": {
                "full_name": "Omar Farooq",
                "phone": "+1 (555) 333-4444",
                "service_interest": "AI Sales Agent",
            },
        },
    )
    lead_id = ig_res.json()["results"][0]["lead_id"]

    # Website submission with unformatted 10-digit phone + email
    web_res = client.post(
        "/api/v1/enquiries/website",
        json={
            "external_event_id": "web_phone_1",
            "phone": "5553334444",
            "email": "omar@farooq.co",
            "message": "Sharing my email here.",
        },
    )
    assert web_res.status_code == 200
    result = web_res.json()["result"]
    assert result["lead_id"] == lead_id
    assert result["lead"]["source"] == "instagram"
    assert result["lead"]["full_name"] == "Omar Farooq"
    assert result["lead"]["email"] == "omar@farooq.co"
    assert result["lead"]["phone"] == "+1 (555) 333-4444"

    # Two different anonymous messages with zero contact details stay separate leads
    client.post("/api/v1/webhooks/instagram", json={"event_type": "dm", "message": "Hi there 1"})
    client.post("/api/v1/webhooks/instagram", json={"event_type": "dm", "message": "Hi there 2"})
    assert len(client.get("/api/v1/leads").json()) == 3


def test_repeated_qualification_requests_do_not_duplicate_records(idempotency_env) -> None:
    """Qualifying an unchanged lead twice returns existing result without calling LLM again."""
    client, use_llm = idempotency_env

    lead_id = client.post(
        "/api/v1/enquiries/website",
        json={
            "full_name": "Rohan Kapoor",
            "email": "rohan@kapoor.ai",
            "message": "Need AI workflow automation, budget $9k, timeline 1 month.",
        },
    ).json()["result"]["lead_id"]

    fake_llm = use_llm(
        [
            json.dumps(
                {
                    "is_valid_enquiry": True,
                    "requirement": "AI workflow automation",
                    "budget": "$9k",
                    "timeline": "1 month",
                    "summary": "Rohan Kapoor wants AI workflow automation ($9k, 1 month).",
                }
            ),
            # Second response used only after lead actually changes
            json.dumps(
                {
                    "is_valid_enquiry": True,
                    "requirement": "AI workflow automation",
                    "budget": "$9k",
                    "timeline": "1 month",
                    "company": "Kapoor AI",
                    "summary": "Rohan Kapoor at Kapoor AI wants AI workflow automation ($9k, 1 month).",
                }
            ),
        ]
    )

    q1 = client.post(f"/api/v1/leads/{lead_id}/qualify")
    q2 = client.post(f"/api/v1/leads/{lead_id}/qualify")
    assert q1.status_code == 200 and q2.status_code == 200
    assert q1.json()["qualification"]["id"] == q2.json()["qualification"]["id"]
    assert len(fake_llm.calls) == 1
    assert len(client.get("/api/v1/qualifications", params={"lead_id": lead_id}).json()) == 1

    # After updating lead details, qualifying runs again and creates a new qualification record
    client.patch(f"/api/v1/leads/{lead_id}", json={"company": "Kapoor AI"})
    q3 = client.post(f"/api/v1/leads/{lead_id}/qualify")
    assert q3.status_code == 200
    assert q3.json()["qualification"]["id"] != q1.json()["qualification"]["id"]
    assert len(fake_llm.calls) == 2
    assert len(client.get("/api/v1/qualifications", params={"lead_id": lead_id}).json()) == 2
