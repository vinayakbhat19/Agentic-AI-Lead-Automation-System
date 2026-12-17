"""Tests for the Gemini + LangGraph + Pydantic AI qualification workflow."""

import json

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from backend.agents import QualificationAgent
from backend.api.routes.qualification import get_qualification_agent
from backend.database import Base, get_db
from backend.main import create_app


class FakeLLMClient:
    """Deterministic fake LLM client returning queued raw responses."""

    def __init__(self, responses: list[str], model_name: str = "gemini-2.5-flash-test") -> None:
        self.responses = list(responses)
        self.model_name = model_name
        self.calls: list[dict[str, str]] = []

    def generate_json(self, *, system_prompt: str, user_prompt: str) -> str:
        self.calls.append({"system_prompt": system_prompt, "user_prompt": user_prompt})
        if not self.responses:
            raise AssertionError("FakeLLMClient ran out of queued responses.")
        return self.responses.pop(0)


@pytest.fixture()
def test_env(tmp_path):
    """Provide an isolated TestClient and a helper to attach fake LLM responses."""
    db_path = tmp_path / "test_qualification.db"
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

    def use_fake_llm(responses: list[str], *, max_retries: int = 2) -> FakeLLMClient:
        fake_client = FakeLLMClient(responses)
        app.dependency_overrides[get_qualification_agent] = lambda: QualificationAgent(
            fake_client,
            max_retries=max_retries,
        )
        return fake_client

    with TestClient(app) as client:
        yield client, use_fake_llm

    app.dependency_overrides.clear()
    test_engine.dispose()


def test_complete_enquiry_qualification(test_env) -> None:
    """Complete website enquiry qualifies cleanly without clarifying questions."""
    client, use_fake_llm = test_env

    create_res = client.post(
        "/api/v1/enquiries/website",
        json={
            "full_name": "Elena Vance",
            "email": "elena@vancetech.io",
            "phone": "+1 415 555 0133",
            "company": "Vance Tech",
            "location": "San Francisco, CA",
            "service_interest": "AI Lead Automation",
            "message": (
                "I am the VP of Growth at Vance Tech. We have a $15,000 budget and "
                "want to launch an AI lead qualification system within 4 weeks."
            ),
        },
    )
    assert create_res.status_code == 200
    lead_id = create_res.json()["result"]["lead_id"]

    extraction_json = json.dumps(
        {
            "is_valid_enquiry": True,
            "rejection_reason": None,
            "requirement": "AI lead qualification system",
            "budget": "$15,000",
            "timeline": "Within 4 weeks",
            "decision_authority": "VP of Growth",
            "company": "Vance Tech",
            "location": "San Francisco, CA",
            "contact_details": {
                "name": "Elena Vance",
                "email": "elena@vancetech.io",
                "phone": "+1 415 555 0133",
            },
            "summary": (
                "Elena Vance (VP of Growth at Vance Tech) wants an AI lead qualification "
                "system with a $15,000 budget and a 4-week timeline."
            ),
        }
    )
    fake_llm = use_fake_llm([extraction_json])

    qual_res = client.post(f"/api/v1/leads/{lead_id}/qualify")
    assert qual_res.status_code == 200
    qual = qual_res.json()["qualification"]

    assert qual["lead_id"] == lead_id
    assert qual["status"] == "qualified_complete"
    assert qual["clarification_status"] == "not_needed"
    assert qual["requirement"] == "AI lead qualification system"
    assert qual["budget"] == "$15,000"
    assert qual["timeline"] == "Within 4 weeks"
    assert qual["decision_authority"] == "VP of Growth"
    assert qual["company"] == "Vance Tech"
    assert qual["location"] == "San Francisco, CA"
    assert qual["contact_details"]["email"] == "elena@vancetech.io"
    assert qual["missing_critical_fields"] == []
    assert qual["clarifying_questions"] == []
    assert qual["is_ready_for_scoring"] is True
    assert qual["attempts_used"] == 1
    assert len(fake_llm.calls) == 1

    fetched = client.get(f"/api/v1/leads/{lead_id}/qualification")
    assert fetched.status_code == 200
    assert fetched.json()["id"] == qual["id"]

    listed = client.get("/api/v1/qualifications", params={"lead_id": lead_id})
    assert listed.status_code == 200
    assert len(listed.json()) == 1


def test_incomplete_enquiry_generates_clarifying_questions_and_not_cold(test_env) -> None:
    """Incomplete Instagram enquiry keeps unknown fields null and never marks Cold."""
    client, use_fake_llm = test_env

    create_res = client.post(
        "/api/v1/webhooks/instagram",
        json={
            "event_type": "dm",
            "sender": {"ig_user_id": "ig_88", "username": "marco_agency"},
            "message": "Hey, we want to automate our Instagram DM enquiries!",
        },
    )
    assert create_res.status_code == 200
    lead_id = create_res.json()["results"][0]["lead_id"]

    extraction_json = json.dumps(
        {
            "is_valid_enquiry": True,
            "rejection_reason": None,
            "requirement": "Automate Instagram DM enquiries",
            "budget": "Unknown",  # Must normalize to None, never assumed
            "timeline": "N/A",  # Must normalize to None, never assumed
            "decision_authority": None,
            "company": None,
            "location": None,
            "contact_details": {"name": None, "email": None, "phone": None},
            "summary": "Instagram prospect wants to automate DM enquiries; budget and timeline not stated.",
        }
    )
    clarification_json = json.dumps(
        {
            "questions": [
                "What monthly or project budget range are you targeting for automating Instagram DM enquiries?",
                "When are you hoping to get the automation live?",
            ]
        }
    )
    fake_llm = use_fake_llm([extraction_json, clarification_json])

    qual_res = client.post(f"/api/v1/leads/{lead_id}/qualify")
    assert qual_res.status_code == 200
    qual = qual_res.json()["qualification"]

    assert qual["status"] == "needs_clarification"
    assert qual["status"] != "cold"
    assert qual["clarification_status"] == "pending_clarification"
    assert qual["requirement"] == "Automate Instagram DM enquiries"
    assert qual["budget"] is None
    assert qual["timeline"] is None
    assert qual["decision_authority"] is None
    assert qual["company"] is None
    assert qual["location"] is None
    assert qual["missing_critical_fields"] == ["budget", "timeline"]
    assert len(qual["clarifying_questions"]) == 2
    assert qual["is_ready_for_scoring"] is True
    assert len(fake_llm.calls) == 2

    lead_res = client.get(f"/api/v1/leads/{lead_id}").json()
    assert lead_res["status"] == "needs_clarification"


def test_malformed_ai_outputs_trigger_retries_and_correction(test_env) -> None:
    """Malformed JSON and schema errors trigger repair prompts and succeed on retry."""
    client, use_fake_llm = test_env

    create_res = client.post(
        "/api/v1/enquiries/website",
        json={
            "full_name": "Dana Brooks",
            "email": "dana@brooks.co",
            "message": "Need a sales agent bot, budget $8k, timeline Q2.",
        },
    )
    lead_id = create_res.json()["result"]["lead_id"]

    broken_json = "```json\n{\"requirement\": \"Sales agent bot\", \"summary\": "
    invalid_schema_json = json.dumps(
        {
            "is_valid_enquiry": True,
            "requirement": "Sales agent bot",
            "budget": "$8k",
            "timeline": "Q2",
            "summary": "   ",  # Invalid: summary must be non-empty
        }
    )
    repaired_json = json.dumps(
        {
            "is_valid_enquiry": True,
            "requirement": "Sales agent bot",
            "budget": "$8k",
            "timeline": "Q2",
            "decision_authority": None,
            "company": None,
            "location": None,
            "contact_details": {"name": "Dana Brooks", "email": "dana@brooks.co", "phone": None},
            "summary": "Dana Brooks is requesting a sales agent bot for Q2 with an $8k budget.",
        }
    )
    fake_llm = use_fake_llm([broken_json, invalid_schema_json, repaired_json], max_retries=2)

    qual_res = client.post(f"/api/v1/leads/{lead_id}/qualify")
    assert qual_res.status_code == 200
    qual = qual_res.json()["qualification"]

    assert qual["status"] == "qualified_complete"
    assert qual["attempts_used"] == 3
    assert len(fake_llm.calls) == 3
    assert "failed validation" in fake_llm.calls[1]["user_prompt"]
    assert "Qualification summary must be a non-empty string" in fake_llm.calls[2]["user_prompt"]


def test_retry_exhaustion_returns_502(test_env) -> None:
    """Exhausting retries on persistently malformed AI output returns 502 Bad Gateway."""
    client, use_fake_llm = test_env

    create_res = client.post(
        "/api/v1/enquiries/website",
        json={"email": "retry@fail.io", "message": "Interested in AI workflow."},
    )
    lead_id = create_res.json()["result"]["lead_id"]

    use_fake_llm(["not json", "{bad", "still bad"], max_retries=2)

    qual_res = client.post(f"/api/v1/leads/{lead_id}/qualify")
    assert qual_res.status_code == 502


def test_invalid_enquiries_handled_without_crashing(test_env) -> None:
    """Punctuation-only or AI-flagged spam enquiries are marked invalid_enquiry."""
    client, use_fake_llm = test_env

    # 1. Punctuation-only message caught by LangGraph validate_input before calling LLM
    punct_res = client.post(
        "/api/v1/webhooks/instagram",
        json={"event_type": "comment", "sender": {"username": "spam_bot"}, "message": "???!!!"},
    )
    punct_lead_id = punct_res.json()["results"][0]["lead_id"]

    fake_llm = use_fake_llm([])  # No LLM calls should happen
    qual_punct = client.post(f"/api/v1/leads/{punct_lead_id}/qualify")
    assert qual_punct.status_code == 200
    q1 = qual_punct.json()["qualification"]
    assert q1["status"] == "invalid_enquiry"
    assert q1["clarification_status"] == "invalid_enquiry"
    assert q1["is_ready_for_scoring"] is False
    assert q1["clarifying_questions"] == []
    assert len(fake_llm.calls) == 0

    # 2. Gibberish flagged by LLM as is_valid_enquiry=False
    gib_res = client.post(
        "/api/v1/enquiries/website",
        json={"message": "asdfghjkl qwertyuiop buy cheap followers"},
    )
    gib_lead_id = gib_res.json()["result"]["lead_id"]

    use_fake_llm(
        [
            json.dumps(
                {
                    "is_valid_enquiry": False,
                    "rejection_reason": "Unsolicited spam / gibberish message.",
                    "requirement": None,
                    "budget": None,
                    "timeline": None,
                    "decision_authority": None,
                    "company": None,
                    "location": None,
                    "contact_details": {"name": None, "email": None, "phone": None},
                    "summary": "Message appears to be spam with no legitimate business enquiry.",
                }
            )
        ]
    )
    qual_gib = client.post(f"/api/v1/leads/{gib_lead_id}/qualify")
    assert qual_gib.status_code == 200
    q2 = qual_gib.json()["qualification"]
    assert q2["status"] == "invalid_enquiry"
    assert q2["is_ready_for_scoring"] is False
    assert q2["clarifying_questions"] == []


def test_missing_lead_and_unconfigured_gemini_errors(test_env, monkeypatch) -> None:
    """Missing leads return 404 and unconfigured Gemini API key returns 503."""
    client, _ = test_env

    assert client.post("/api/v1/leads/99999/qualify").status_code == 404
    assert client.get("/api/v1/leads/99999/qualification").status_code == 404

    create_res = client.post(
        "/api/v1/enquiries/website",
        json={"email": "live@check.io", "message": "Need workflow automation."},
    )
    lead_id = create_res.json()["result"]["lead_id"]

    # Ensure unconfigured GEMINI_API_KEY returns 503 when no fake agent is injected
    monkeypatch.setattr("backend.agents.gemini_client.settings.gemini_api_key", "")
    res = client.post(f"/api/v1/leads/{lead_id}/qualify")
    assert res.status_code == 503
    assert "GEMINI_API_KEY" in res.json()["detail"]
