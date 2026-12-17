"""Tests verifying the common NormalizedLead structure across Instagram and website sources."""

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from backend.database import Base, get_db
from backend.main import create_app

EXPECTED_NORMALIZED_KEYS = {
    "lead_id",
    "source",
    "channel",
    "name",
    "email",
    "phone",
    "company",
    "location",
    "message",
    "service_interest",
    "username",
    "external_user_id",
    "status",
    "is_contact_complete",
    "missing_fields",
    "source_details",
    "created_at",
    "updated_at",
}


@pytest.fixture()
def client(tmp_path):
    """Provide a FastAPI TestClient backed by an isolated temporary SQLite database."""
    db_path = tmp_path / "test_normalized_leads.db"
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


def test_instagram_and_website_produce_identical_normalized_schema(client: TestClient) -> None:
    """Both Instagram and website submissions emit the exact same NormalizedLead keys."""
    ig_res = client.post(
        "/api/v1/webhooks/instagram",
        json={
            "event_type": "lead_form",
            "external_event_id": "ig_norm_1",
            "form_id": "form_ai_01",
            "sender": {
                "ig_user_id": "ig_user_10",
                "username": "nina_ops",
            },
            "form_fields": {
                "full_name": "Nina Patel",
                "email": "nina@northstar.ai",
                "phone": "+1 650 555 0144",
                "company": "Northstar AI",
                "location": "Austin, TX",
                "service_interest": "Lead Qualification",
                "message": "Looking to automate Instagram lead intake.",
            },
        },
    )
    assert ig_res.status_code == 200
    ig_norm = ig_res.json()["results"][0]["normalized_lead"]

    web_res = client.post(
        "/api/v1/enquiries/website",
        json={
            "external_event_id": "web_norm_1",
            "full_name": "Liam Chen",
            "email": "liam@orbit.io",
            "phone": "+1 415 555 0199",
            "company": "Orbit Cloud",
            "location": "San Francisco, CA",
            "service_interest": "Workflow Automation",
            "page_url": "https://prewise.example/demo",
            "message": "Interested in a workflow demo.",
        },
    )
    assert web_res.status_code == 200
    web_norm = web_res.json()["result"]["normalized_lead"]

    assert set(ig_norm.keys()) == EXPECTED_NORMALIZED_KEYS
    assert set(web_norm.keys()) == EXPECTED_NORMALIZED_KEYS

    assert ig_norm["source"] == "instagram"
    assert ig_norm["channel"] == "lead_form"
    assert ig_norm["name"] == "Nina Patel"
    assert ig_norm["company"] == "Northstar AI"
    assert ig_norm["location"] == "Austin, TX"
    assert ig_norm["service_interest"] == "Lead Qualification"
    assert ig_norm["source_details"]["original_source"] == "instagram"
    assert ig_norm["source_details"]["form_id"] == "form_ai_01"

    assert web_norm["source"] == "website"
    assert web_norm["channel"] == "website_form"
    assert web_norm["name"] == "Liam Chen"
    assert web_norm["company"] == "Orbit Cloud"
    assert web_norm["location"] == "San Francisco, CA"
    assert web_norm["service_interest"] == "Workflow Automation"
    assert web_norm["username"] is None
    assert web_norm["external_user_id"] is None
    assert web_norm["source_details"]["original_source"] == "website"
    assert web_norm["source_details"]["page_url"] == "https://prewise.example/demo"


def test_missing_fields_remain_null_not_invented(client: TestClient) -> None:
    """Missing values remain None across both Instagram and website normalized leads."""
    ig_res = client.post(
        "/api/v1/webhooks/instagram",
        json={
            "event_type": "comment",
            "sender": {"username": "minimal_ig"},
            "message": "More info please",
        },
    )
    assert ig_res.status_code == 200
    ig_norm = ig_res.json()["results"][0]["normalized_lead"]

    web_res = client.post(
        "/api/v1/enquiries/website",
        json={
            "email": "anon@domain.com",
            "service_interest": "Pricing",
        },
    )
    assert web_res.status_code == 200
    web_norm = web_res.json()["result"]["normalized_lead"]

    for field in ("name", "email", "phone", "company", "location", "service_interest"):
        assert ig_norm[field] is None

    for field in ("name", "phone", "company", "location", "message", "username", "external_user_id"):
        assert web_norm[field] is None


def test_original_source_preserved_across_cross_channel_enrichment(client: TestClient) -> None:
    """Cross-channel enrichment keeps original source while filling missing fields."""
    ig_res = client.post(
        "/api/v1/webhooks/instagram",
        json={
            "event_type": "dm",
            "external_event_id": "ig_orig_1",
            "post_id": "post_777",
            "sender": {
                "ig_user_id": "ig_777",
                "username": "multi_touch",
                "email": "multi@touch.co",
            },
            "message": "Saw your Instagram post!",
        },
    )
    assert ig_res.status_code == 200
    lead_id = ig_res.json()["results"][0]["lead_id"]

    web_res = client.post(
        "/api/v1/enquiries/website",
        json={
            "external_event_id": "web_orig_2",
            "full_name": "Multi Touch",
            "email": "multi@touch.co",
            "company": "Touch Labs",
            "location": "London, UK",
            "page_url": "https://prewise.example/contact",
            "message": "Submitted the website form as well.",
        },
    )
    assert web_res.status_code == 200

    norm_res = client.get(f"/api/v1/leads/{lead_id}/normalized")
    assert norm_res.status_code == 200
    norm = norm_res.json()

    assert norm["lead_id"] == lead_id
    assert norm["source"] == "instagram"  # Original source preserved
    assert norm["channel"] == "website_form"
    assert norm["name"] == "Multi Touch"
    assert norm["company"] == "Touch Labs"
    assert norm["location"] == "London, UK"
    assert norm["source_details"]["original_source"] == "instagram"
    assert norm["source_details"]["original_channel"] == "dm"
    assert norm["source_details"]["latest_source"] == "website"
    assert norm["source_details"]["sources_seen"] == ["instagram", "website"]
    assert norm["source_details"]["post_id"] == "post_777"
    assert norm["source_details"]["page_url"] == "https://prewise.example/contact"

    all_norm = client.get("/api/v1/leads/normalized").json()
    assert len(all_norm) == 1
    assert all_norm[0]["lead_id"] == lead_id

    assert client.get("/api/v1/leads/99999/normalized").status_code == 404
