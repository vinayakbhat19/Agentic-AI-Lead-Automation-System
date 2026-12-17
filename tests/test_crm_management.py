"""Tests for CRM database management, history, filtering, and safe updates."""

import json

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import sessionmaker

from backend.agents import QualificationAgent
from backend.api.routes.qualification import get_qualification_agent
from backend.database import Base, IncomingEvent, Lead, LeadQualification, get_db
from backend.main import create_app


class QueueLLMClient:
    """Simple deterministic LLM double returning queued JSON responses."""

    def __init__(self, responses: list[str], model_name: str = "gemini-2.5-flash-test") -> None:
        self.responses = list(responses)
        self.model_name = model_name

    def generate_json(self, *, system_prompt: str, user_prompt: str) -> str:
        return self.responses.pop(0)


@pytest.fixture()
def crm_env(tmp_path):
    """Provide an isolated SQLite-backed TestClient, session factory, and LLM helper."""
    db_path = tmp_path / "test_crm.db"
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

    def use_llm(responses: list[str]) -> None:
        fake = QueueLLMClient(responses)
        app.dependency_overrides[get_qualification_agent] = lambda: QualificationAgent(fake)

    with TestClient(app) as client:
        yield client, TestingSessionLocal, use_llm

    app.dependency_overrides.clear()
    test_engine.dispose()


def test_lead_complete_history_across_capture_and_multiple_qualifications(crm_env) -> None:
    """Lead history tracks source, events, qualifications, clarifying questions, and status."""
    client, _, use_llm = crm_env

    # 1. Capture Instagram DM (incomplete)
    ig_res = client.post(
        "/api/v1/webhooks/instagram",
        json={
            "event_type": "dm",
            "external_event_id": "crm_ig_1",
            "sender": {
                "ig_user_id": "ig_crm_1",
                "username": "nora_studio",
                "email": "nora@studio.co",
            },
            "message": "Interested in automating Instagram lead replies.",
        },
    )
    assert ig_res.status_code == 200
    lead_id = ig_res.json()["results"][0]["lead_id"]

    # 2. First qualification -> missing budget & timeline -> clarifying questions
    use_llm(
        [
            json.dumps(
                {
                    "is_valid_enquiry": True,
                    "requirement": "Automate Instagram lead replies",
                    "budget": None,
                    "timeline": None,
                    "decision_authority": None,
                    "company": "Nora Studio",
                    "location": None,
                    "contact_details": {"name": None, "email": "nora@studio.co", "phone": None},
                    "summary": "Nora Studio wants automated Instagram replies; budget and timeline missing.",
                }
            ),
            json.dumps(
                {
                    "questions": [
                        "What budget range do you have allocated for this automation?",
                        "What timeline are you aiming for?",
                    ]
                }
            ),
        ]
    )
    q1_res = client.post(f"/api/v1/leads/{lead_id}/qualify")
    assert q1_res.status_code == 200
    assert q1_res.json()["qualification"]["status"] == "needs_clarification"

    # 3. Follow-up Website enquiry from same lead with budget & timeline
    web_res = client.post(
        "/api/v1/enquiries/website",
        json={
            "external_event_id": "crm_web_2",
            "full_name": "Nora Ali",
            "email": "nora@studio.co",
            "phone": "+1 415 555 0177",
            "location": "Seattle, WA",
            "message": "Budget is $10k and we want to launch next month.",
        },
    )
    assert web_res.status_code == 200
    assert web_res.json()["result"]["lead_id"] == lead_id

    # 4. Second qualification -> complete
    use_llm(
        [
            json.dumps(
                {
                    "is_valid_enquiry": True,
                    "requirement": "Automate Instagram lead replies",
                    "budget": "$10k",
                    "timeline": "Next month",
                    "decision_authority": "Founder",
                    "company": "Nora Studio",
                    "location": "Seattle, WA",
                    "contact_details": {
                        "name": "Nora Ali",
                        "email": "nora@studio.co",
                        "phone": "+1 415 555 0177",
                    },
                    "summary": "Nora Ali at Nora Studio wants Instagram automation ($10k, next month).",
                }
            )
        ]
    )
    q2_res = client.post(f"/api/v1/leads/{lead_id}/qualify")
    assert q2_res.status_code == 200
    assert q2_res.json()["qualification"]["status"] == "qualified_complete"

    # 5. Inspect complete history
    hist_res = client.get(f"/api/v1/leads/{lead_id}/history")
    assert hist_res.status_code == 200
    history = hist_res.json()

    assert history["lead"]["source"] == "instagram"  # Original source preserved
    assert history["lead"]["status"] == "qualified_complete"
    assert history["normalized_lead"]["company"] == "Nora Studio"
    assert history["normalized_lead"]["location"] == "Seattle, WA"
    assert len(history["events"]) == 2
    assert [e["source"] for e in history["events"]] == ["instagram", "website"]
    assert len(history["qualifications"]) == 2
    assert history["qualifications"][0]["status"] == "needs_clarification"
    assert len(history["qualifications"][0]["clarifying_questions"]) == 2
    assert history["qualifications"][1]["status"] == "qualified_complete"
    assert history["latest_qualification"]["budget"] == "$10k"
    assert history["clarifying_questions"] == []

    assert client.get("/api/v1/leads/99999/history").status_code == 404


def test_patch_lead_never_overwrites_existing_values_with_null(crm_env) -> None:
    """PATCH /leads/{id} saves valid updates while ignoring null and blank fields."""
    client, _, _ = crm_env

    create_res = client.post(
        "/api/v1/enquiries/website",
        json={
            "full_name": "Kiran Mehta",
            "email": "kiran@mehta.io",
            "company": "Mehta Systems",
            "message": "Looking for AI lead automation.",
        },
    )
    lead_id = create_res.json()["result"]["lead_id"]

    patch_res = client.patch(
        f"/api/v1/leads/{lead_id}",
        json={
            "full_name": None,
            "email": "   ",
            "company": None,
            "phone": "+91 98200 12345",
            "location": "Mumbai, India",
            "status": "follow_up_scheduled",
        },
    )
    assert patch_res.status_code == 200
    updated = patch_res.json()

    assert updated["full_name"] == "Kiran Mehta"
    assert updated["email"] == "kiran@mehta.io"
    assert updated["company"] == "Mehta Systems"
    assert updated["phone"] == "+91 98200 12345"
    assert updated["location"] == "Mumbai, India"
    assert updated["status"] == "follow_up_scheduled"
    assert updated["is_contact_complete"] is True
    assert updated["missing_fields"] == []

    assert client.patch("/api/v1/leads/99999", json={"location": "NYC"}).status_code == 404
    assert client.patch(f"/api/v1/leads/{lead_id}", json={"email": "bad-email"}).status_code == 422


def test_filter_leads_by_source_status_and_view_with_qualifications(crm_env) -> None:
    """Supports filtering by source & status and viewing leads with qualification details."""
    client, _, use_llm = crm_env

    # Lead 1: Instagram -> needs_clarification
    ig_lead_id = client.post(
        "/api/v1/webhooks/instagram",
        json={
            "event_type": "comment",
            "sender": {"username": "ig_prospect"},
            "message": "Tell me more about automation.",
        },
    ).json()["results"][0]["lead_id"]

    use_llm(
        [
            json.dumps(
                {
                    "is_valid_enquiry": True,
                    "requirement": "Automation details",
                    "budget": None,
                    "timeline": None,
                    "summary": "IG prospect asked for automation details.",
                }
            ),
            json.dumps({"questions": ["What budget and timeline are you considering?"]}),
        ]
    )
    client.post(f"/api/v1/leads/{ig_lead_id}/qualify")

    # Lead 2: Website -> qualified_complete
    web_q_lead_id = client.post(
        "/api/v1/enquiries/website",
        json={
            "full_name": "Tara Singh",
            "email": "tara@singh.co",
            "message": "Budget $12k, timeline 3 weeks for CRM automation.",
        },
    ).json()["result"]["lead_id"]

    use_llm(
        [
            json.dumps(
                {
                    "is_valid_enquiry": True,
                    "requirement": "CRM automation",
                    "budget": "$12k",
                    "timeline": "3 weeks",
                    "summary": "Tara Singh needs CRM automation ($12k, 3 weeks).",
                }
            )
        ]
    )
    client.post(f"/api/v1/leads/{web_q_lead_id}/qualify")

    # Lead 3: Website -> new (unqualified)
    client.post(
        "/api/v1/enquiries/website",
        json={"email": "new@web.co", "message": "Just browsing services."},
    )

    assert len(client.get("/api/v1/leads", params={"source": "instagram"}).json()) == 1
    assert len(client.get("/api/v1/leads", params={"source": "website"}).json()) == 2
    assert len(client.get("/api/v1/leads", params={"status": "needs_clarification"}).json()) == 1
    assert (
        len(
            client.get(
                "/api/v1/leads",
                params={"source": "website", "status": "qualified_complete"},
            ).json()
        )
        == 1
    )

    norm_filtered = client.get(
        "/api/v1/leads/normalized",
        params={"source": "instagram", "status": "needs_clarification"},
    ).json()
    assert len(norm_filtered) == 1
    assert norm_filtered[0]["lead_id"] == ig_lead_id

    with_qual_all = client.get("/api/v1/leads/with-qualifications").json()
    assert len(with_qual_all) == 3

    with_qual_ig = client.get(
        "/api/v1/leads/with-qualifications",
        params={"source": "instagram"},
    ).json()
    assert len(with_qual_ig) == 1
    assert with_qual_ig[0]["lead"]["id"] == ig_lead_id
    assert with_qual_ig[0]["latest_qualification"]["status"] == "needs_clarification"
    assert with_qual_ig[0]["clarifying_questions"] == [
        "What budget and timeline are you considering?"
    ]
    assert with_qual_ig[0]["event_count"] == 1
    assert with_qual_ig[0]["qualification_count"] == 1


def test_orm_relationships_and_cascade_delete(crm_env) -> None:
    """SQLAlchemy Lead relationships load events/qualifications and cascade deletes cleanly."""
    client, session_factory, use_llm = crm_env

    lead_id = client.post(
        "/api/v1/enquiries/website",
        json={
            "full_name": "Cascade Check",
            "email": "cascade@check.io",
            "message": "Budget $5k, timeline 2 weeks.",
        },
    ).json()["result"]["lead_id"]

    use_llm(
        [
            json.dumps(
                {
                    "is_valid_enquiry": True,
                    "requirement": "Lead automation",
                    "budget": "$5k",
                    "timeline": "2 weeks",
                    "summary": "Cascade test lead.",
                }
            )
        ]
    )
    client.post(f"/api/v1/leads/{lead_id}/qualify")

    with session_factory() as db:
        lead = db.get(Lead, lead_id)
        assert lead is not None
        assert len(lead.events) == 1
        assert len(lead.qualifications) == 1

        db.delete(lead)
        db.commit()

        assert db.scalars(select(IncomingEvent)).all() == []
        assert db.scalars(select(LeadQualification)).all() == []
