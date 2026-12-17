"""Tests for website enquiry submission, validation, and shared lead persistence."""

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from backend.database import Base, get_db
from backend.main import create_app


@pytest.fixture()
def client(tmp_path):
    """Provide a FastAPI TestClient backed by an isolated temporary SQLite database."""
    db_path = tmp_path / "test_website_enquiries.db"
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


def test_website_enquiry_complete_payload(client: TestClient) -> None:
    """Valid complete website form submission creates a complete lead and event."""
    payload = {
        "external_event_id": "web_001",
        "full_name": "Priya Sharma",
        "email": "Priya@Acme.in",
        "phone": "+91 98765 43210",
        "company": "Acme Solutions",
        "service_interest": "Agentic AI Workflow",
        "page_url": "https://prewise.example/contact",
        "message": "We want to automate inbound lead qualification on our website.",
        "metadata": {"utm_source": "organic"},
    }

    res = client.post("/api/v1/enquiries/website", json=payload)
    assert res.status_code == 200
    body = res.json()
    assert body["status"] == "ok"

    result = body["result"]
    assert result["event_type"] == "website_form"
    assert result["duplicate"] is False
    assert result["is_contact_complete"] is True
    assert result["missing_fields"] == []
    assert result["lead"]["source"] == "website"
    assert result["lead"]["channel"] == "website_form"
    assert result["lead"]["email"] == "priya@acme.in"
    assert result["lead"]["full_name"] == "Priya Sharma"

    events = client.get("/api/v1/enquiries/website").json()
    assert len(events) == 1
    assert events[0]["event_metadata"]["company"] == "Acme Solutions"
    assert events[0]["event_metadata"]["service_interest"] == "Agentic AI Workflow"
    assert events[0]["event_metadata"]["utm_source"] == "organic"


def test_website_enquiry_incomplete_submissions(client: TestClient) -> None:
    """Incomplete submissions with missing optional contact fields are still recorded."""
    # 1. Only email + service_interest (no full_name, phone, or message)
    res_interest_only = client.post(
        "/api/v1/enquiries/website",
        json={
            "email": "lead@startup.io",
            "service_interest": "AI Chatbot",
        },
    )
    assert res_interest_only.status_code == 200
    r1 = res_interest_only.json()["result"]
    assert r1["is_contact_complete"] is False  # Missing full_name/username
    assert r1["missing_fields"] == ["full_name", "phone"]
    assert r1["lead"]["email"] == "lead@startup.io"

    # 2. Only message (no full_name, email, or phone)
    res_msg_only = client.post(
        "/api/v1/enquiries/website",
        json={"message": "Can someone reach out regarding pricing?"},
    )
    assert res_msg_only.status_code == 200
    r2 = res_msg_only.json()["result"]
    assert r2["is_contact_complete"] is False
    assert r2["missing_fields"] == ["full_name", "email", "phone"]

    # 3. Name + email + message (missing phone -> contact complete, phone flagged missing)
    res_no_phone = client.post(
        "/api/v1/enquiries/website",
        json={
            "full_name": "Jordan Lee",
            "email": "jordan@lee.co",
            "message": "Interested in a product demo next week.",
        },
    )
    assert res_no_phone.status_code == 200
    r3 = res_no_phone.json()["result"]
    assert r3["is_contact_complete"] is True
    assert r3["missing_fields"] == ["phone"]

    assert len(client.get("/api/v1/enquiries/website").json()) == 3


def test_website_enquiry_enriches_existing_instagram_lead_by_email(client: TestClient) -> None:
    """Submitting a website form with a known Instagram lead email merges onto the same lead."""
    ig_res = client.post(
        "/api/v1/webhooks/instagram",
        json={
            "event_type": "dm",
            "external_event_id": "ig_cross_1",
            "sender": {
                "ig_user_id": "ig_999",
                "username": "cross_channel_user",
                "email": "cross@company.com",
            },
            "message": "DM enquiry from Instagram",
        },
    )
    assert ig_res.status_code == 200
    ig_lead_id = ig_res.json()["results"][0]["lead_id"]

    web_res = client.post(
        "/api/v1/enquiries/website",
        json={
            "external_event_id": "web_cross_1",
            "full_name": "Cross User",
            "email": "cross@company.com",
            "phone": "+1 415 555 0101",
            "message": "Following up via website form.",
        },
    )
    assert web_res.status_code == 200
    web_result = web_res.json()["result"]
    assert web_result["lead_id"] == ig_lead_id
    assert web_result["is_contact_complete"] is True
    assert web_result["missing_fields"] == []
    assert web_result["lead"]["full_name"] == "Cross User"
    assert web_result["lead"]["phone"] == "+1 415 555 0101"

    # Website listing returns only website events, while /leads shows the single merged lead
    assert len(client.get("/api/v1/enquiries/website").json()) == 1
    assert len(client.get("/api/v1/leads").json()) == 1


def test_website_enquiry_idempotency(client: TestClient) -> None:
    """Re-sending the same external_event_id returns duplicate=True without extra records."""
    payload = {
        "external_event_id": "web_dup_42",
        "full_name": "Morgan Reed",
        "email": "morgan@reed.org",
        "message": "Need consulting support.",
    }
    first = client.post("/api/v1/enquiries/website", json=payload)
    second = client.post("/api/v1/enquiries/website", json=payload)

    assert first.status_code == 200
    assert second.status_code == 200
    assert first.json()["result"]["duplicate"] is False
    assert second.json()["result"]["duplicate"] is True
    assert len(client.get("/api/v1/enquiries/website").json()) == 1


def test_invalid_website_enquiries_rejected(client: TestClient) -> None:
    """Submissions with missing content or malformed contact fields return 422."""
    invalid_payloads = [
        {},
        {"full_name": "No Message", "email": "user@example.com"},
        {"message": "   ", "service_interest": "   "},
        {"email": "bad-email", "message": "Hello"},
        {"phone": "12345", "message": "Short phone"},
    ]

    for bad_payload in invalid_payloads:
        res = client.post("/api/v1/enquiries/website", json=bad_payload)
        assert res.status_code == 422, f"Expected 422 for {bad_payload}, got {res.status_code}"
