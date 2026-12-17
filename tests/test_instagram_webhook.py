"""Tests for Instagram lead capture webhook, validation, and persistence."""

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from backend.config import settings
from backend.database import Base, get_db
from backend.main import create_app


@pytest.fixture()
def client(tmp_path):
    """Provide a FastAPI TestClient backed by an isolated temporary SQLite database."""
    db_path = tmp_path / "test_instagram_leads.db"
    test_engine = create_engine(
        f"sqlite:///{db_path}",
        connect_args={"check_same_thread": False},
    )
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

    with TestClient(app) as test_client:
        yield test_client

    app.dependency_overrides.clear()
    test_engine.dispose()


def test_instagram_dm_complete_payload(client: TestClient) -> None:
    """Simulated DM with full contact details creates a complete lead and event."""
    payload = {
        "event_type": "dm",
        "external_event_id": "ig_dm_001",
        "sender": {
            "ig_user_id": "17841400011",
            "username": "jane_founder",
            "full_name": "Jane Doe",
            "email": "Jane@Acme.io",
            "phone": "+1 (555) 234-5678",
        },
        "message": "Hi! Looking to automate lead follow-ups for our agency.",
    }

    res = client.post("/api/v1/webhooks/instagram", json=payload)
    assert res.status_code == 200
    body = res.json()
    assert body["status"] == "ok"
    assert body["processed_count"] == 1

    result = body["results"][0]
    assert result["event_type"] == "dm"
    assert result["duplicate"] is False
    assert result["is_contact_complete"] is True
    assert result["missing_fields"] == []
    assert result["lead"]["email"] == "jane@acme.io"
    assert result["lead"]["username"] == "jane_founder"
    assert result["lead"]["status"] == "new"


def test_instagram_comment_incomplete_payload(client: TestClient) -> None:
    """Simulated comment lacking email/phone/full_name is recorded as incomplete."""
    payload = {
        "event_type": "comment",
        "external_event_id": "ig_comment_001",
        "sender": {
            "username": "curious_buyer",
        },
        "message": "Price please? Interested in your enterprise plan.",
        "post_id": "post_987",
        "comment_id": "cmt_456",
    }

    res = client.post("/api/v1/webhooks/instagram", json=payload)
    assert res.status_code == 200
    result = res.json()["results"][0]
    assert result["event_type"] == "comment"
    assert result["is_contact_complete"] is False
    assert result["missing_fields"] == ["full_name", "email", "phone"]
    assert result["lead"]["username"] == "curious_buyer"
    assert result["lead"]["channel"] == "comment"


def test_instagram_lead_form_extracts_form_fields(client: TestClient) -> None:
    """Simulated lead form hydrates contact fields from form_fields even without message."""
    payload = {
        "event_type": "lead_form",
        "external_event_id": "ig_form_001",
        "form_id": "form_ai_audit",
        "ad_id": "ad_spring_01",
        "form_fields": {
            "full_name": "Alex Rivera",
            "email": "alex@riveratech.com",
            "company": "Rivera Tech",
            "team_size": "25",
        },
    }

    res = client.post("/api/v1/webhooks/instagram", json=payload)
    assert res.status_code == 200
    result = res.json()["results"][0]
    assert result["event_type"] == "lead_form"
    assert result["is_contact_complete"] is True
    assert result["missing_fields"] == ["phone"]
    assert result["lead"]["full_name"] == "Alex Rivera"
    assert result["lead"]["email"] == "alex@riveratech.com"

    events = client.get("/api/v1/webhooks/instagram/events").json()
    assert len(events) == 1
    assert events[0]["event_metadata"]["form_id"] == "form_ai_audit"
    assert events[0]["event_metadata"]["form_fields"]["company"] == "Rivera Tech"


def test_incomplete_payload_without_sender_and_subsequent_enrichment(client: TestClient) -> None:
    """Minimal payload without sender is accepted; matching ig_user_id enriches existing lead."""
    # 1. Completely anonymous DM (only message, no sender object)
    anon_res = client.post(
        "/api/v1/webhooks/instagram",
        json={"event_type": "dm", "message": "Hello, do you offer demos?"},
    )
    assert anon_res.status_code == 200
    anon_result = anon_res.json()["results"][0]
    assert anon_result["is_contact_complete"] is False
    assert anon_result["missing_fields"] == ["full_name", "email", "phone"]

    # 2. Incomplete DM with ig_user_id only
    first_dm = client.post(
        "/api/v1/webhooks/instagram",
        json={
            "event_type": "dm",
            "external_event_id": "dm_step_1",
            "sender": {"ig_user_id": "ig_555"},
            "message": "Hey, saw your reel about AI lead routing.",
        },
    )
    assert first_dm.status_code == 200
    lead_id = first_dm.json()["results"][0]["lead_id"]
    assert first_dm.json()["results"][0]["is_contact_complete"] is False

    # 3. Follow-up DM from same ig_user_id providing email & name
    second_dm = client.post(
        "/api/v1/webhooks/instagram",
        json={
            "event_type": "dm",
            "external_event_id": "dm_step_2",
            "sender": {
                "ig_user_id": "ig_555",
                "full_name": "Sam Patel",
                "email": "sam@patel.dev",
            },
            "message": "My email is sam@patel.dev",
        },
    )
    assert second_dm.status_code == 200
    enriched = second_dm.json()["results"][0]
    assert enriched["lead_id"] == lead_id
    assert enriched["is_contact_complete"] is True
    assert enriched["missing_fields"] == ["phone"]
    assert enriched["lead"]["full_name"] == "Sam Patel"
    assert enriched["lead"]["email"] == "sam@patel.dev"

    leads = client.get("/api/v1/leads").json()
    assert len(leads) == 2  # anonymous lead + enriched lead

    events = client.get("/api/v1/webhooks/instagram/events").json()
    assert len(events) == 3


def test_meta_webhook_envelope_multiple_channels(client: TestClient) -> None:
    """Meta-style envelope processes DM, comment, and leadgen events in one payload."""
    envelope = {
        "object": "instagram",
        "entry": [
            {
                "id": "ig_business_page_1",
                "time": 1734370000,
                "messaging": [
                    {
                        "sender": {"id": "u_100", "username": "dm_sender"},
                        "message": {"mid": "mid_100", "text": "Interested in pricing"},
                    }
                ],
                "changes": [
                    {
                        "field": "comments",
                        "value": {
                            "id": "cmt_200",
                            "text": "Send me details!",
                            "from": {"id": "u_200", "username": "comment_user"},
                            "media": {"id": "media_200"},
                        },
                    },
                    {
                        "field": "leadgen",
                        "value": {
                            "leadgen_id": "lg_300",
                            "form_id": "form_300",
                            "field_data": [
                                {"name": "full_name", "values": ["Taylor Kim"]},
                                {"name": "email", "values": ["taylor@kim.co"]},
                            ],
                        },
                    },
                ],
            }
        ],
    }

    res = client.post("/api/v1/webhooks/instagram", json=envelope)
    assert res.status_code == 200
    body = res.json()
    assert body["processed_count"] == 3
    assert [item["event_type"] for item in body["results"]] == ["dm", "comment", "lead_form"]


def test_duplicate_external_event_id_is_idempotent(client: TestClient) -> None:
    """Re-sending the same external_event_id returns duplicate=True without duplicating rows."""
    payload = {
        "event_type": "dm",
        "external_event_id": "unique_evt_99",
        "sender": {"username": "repeat_user"},
        "message": "Checking in again.",
    }

    first = client.post("/api/v1/webhooks/instagram", json=payload)
    second = client.post("/api/v1/webhooks/instagram", json=payload)

    assert first.status_code == 200
    assert second.status_code == 200
    assert first.json()["results"][0]["duplicate"] is False
    assert second.json()["results"][0]["duplicate"] is True
    assert len(client.get("/api/v1/webhooks/instagram/events").json()) == 1


def test_invalid_instagram_payloads_rejected(client: TestClient) -> None:
    """Payloads with missing content, bad email/phone, or unknown types return 422."""
    invalid_cases = [
        {"event_type": "dm", "sender": {"username": "no_content"}},
        {"event_type": "dm", "message": "   "},
        {"event_type": "story_reply", "message": "Unsupported event type"},
        {
            "event_type": "dm",
            "sender": {"email": "not-an-email"},
            "message": "Bad email",
        },
        {
            "event_type": "dm",
            "sender": {"phone": "123"},
            "message": "Too short phone",
        },
        {
            "object": "instagram",
            "entry": [{"id": "1", "changes": [{"field": "unknown", "value": {}}]}],
        },
    ]

    for bad_payload in invalid_cases:
        res = client.post("/api/v1/webhooks/instagram", json=bad_payload)
        assert res.status_code == 422, f"Expected 422 for {bad_payload}, got {res.status_code}"


def test_webhook_verification_and_lead_lookup(client: TestClient) -> None:
    """Verify GET challenge handshake and /leads/{id} retrieval."""
    ok_verify = client.get(
        "/api/v1/webhooks/instagram",
        params={
            "hub.mode": "subscribe",
            "hub.verify_token": settings.instagram_verify_token,
            "hub.challenge": "123456",
        },
    )
    assert ok_verify.status_code == 200
    assert ok_verify.text == "123456"

    bad_verify = client.get(
        "/api/v1/webhooks/instagram",
        params={
            "hub.mode": "subscribe",
            "hub.verify_token": "wrong-token",
            "hub.challenge": "123456",
        },
    )
    assert bad_verify.status_code == 403

    missing_lead = client.get("/api/v1/leads/9999")
    assert missing_lead.status_code == 404
