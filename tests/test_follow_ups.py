"""Tests for automated follow-ups, booking invites, safety checks, duplicates, and opt-outs."""

import json

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

from backend.agents import FollowUpAgent, QualificationAgent
from backend.api.routes.follow_ups import get_follow_up_agent
from backend.api.routes.qualification import get_qualification_agent
from backend.database import Base, get_db
from backend.main import create_app


class QueueLLMClient:
    """Fake LLM double returning queued JSON responses."""

    def __init__(self, responses: list[str], model_name: str = "gemini-2.5-flash-test") -> None:
        self.responses = list(responses)
        self.model_name = model_name

    def generate_json(self, *, system_prompt: str, user_prompt: str) -> str:
        return self.responses.pop(0)


@pytest.fixture()
def follow_up_env(tmp_path):
    """Provide an isolated TestClient and helpers for qualification and follow-up LLM doubles."""
    db_path = tmp_path / "test_follow_ups.db"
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

    def use_follow_up_llm(responses: list[str]) -> None:
        fake = QueueLLMClient(responses)
        app.dependency_overrides[get_follow_up_agent] = lambda: FollowUpAgent(fake)

    with TestClient(app) as client:
        yield client, use_qual_llm, use_follow_up_llm

    app.dependency_overrides.clear()
    test_engine.dispose()


def _create_qualified_scored_lead(
    client: TestClient,
    use_qual_llm,
    *,
    enquiry: dict,
    ai_responses: list[str],
    endpoint: str = "/api/v1/enquiries/website",
) -> int:
    res = client.post(endpoint, json=enquiry)
    assert res.status_code == 200
    body = res.json()
    lead_id = body["result"]["lead_id"] if "result" in body else body["results"][0]["lead_id"]

    use_qual_llm(ai_responses)
    assert client.post(f"/api/v1/leads/{lead_id}/qualify").status_code == 200
    assert client.post(f"/api/v1/leads/{lead_id}/score").status_code == 200
    return lead_id


def test_hot_lead_consultation_invite_google_meet_and_teams(follow_up_env) -> None:
    """Hot lead receives consultation invite for Meet or Teams without fake confirmation."""
    client, use_qual_llm, _ = follow_up_env
    lead_id = _create_qualified_scored_lead(
        client,
        use_qual_llm,
        enquiry={
            "full_name": "Elena Vance",
            "email": "elena@vancetech.io",
            "company": "Vance Tech",
            "message": "CEO at Vance Tech. $20k budget, launching AI lead automation in 2 weeks.",
        },
        ai_responses=[
            json.dumps(
                {
                    "is_valid_enquiry": True,
                    "requirement": "AI lead automation system",
                    "budget": "$20,000",
                    "timeline": "2 weeks",
                    "decision_authority": "CEO",
                    "summary": "CEO wants AI lead automation ($20k, 2 weeks).",
                }
            )
        ],
    )

    # Confirming booking without an actual booking integration is rejected (501)
    no_booking = client.post(
        f"/api/v1/leads/{lead_id}/follow-up",
        json={"meeting_platform": "google_meet", "confirm_booking": True},
    )
    assert no_booking.status_code == 501

    # Generate Google Meet consultation invitation
    res_meet = client.post(
        f"/api/v1/leads/{lead_id}/follow-up",
        json={"meeting_platform": "google_meet"},
    )
    assert res_meet.status_code == 200
    data = res_meet.json()
    assert data["duplicate"] is False
    fu = data["follow_up"]
    assert fu["classification"] == "Hot"
    assert fu["action_type"] == "consultation_invite"
    assert fu["template_id"] == "hot_consultation_invite_v1"
    assert fu["meeting_platform"] == "google_meet"
    assert fu["booking_confirmed"] is False
    assert fu["booking_status"] == "pending_external_booking"
    assert fu["delivery_status"] == "simulated_sent"
    assert "Google Meet" in fu["message_body"]
    assert "Elena Vance" in fu["message_body"]

    # Also test Microsoft Teams support on another Hot lead
    teams_lead_id = _create_qualified_scored_lead(
        client,
        use_qual_llm,
        enquiry={
            "full_name": "Marcus Chen",
            "email": "marcus@chencorp.com",
            "message": "Founder, $15k budget, ASAP CRM automation.",
        },
        ai_responses=[
            json.dumps(
                {
                    "is_valid_enquiry": True,
                    "requirement": "CRM automation",
                    "budget": "$15k",
                    "timeline": "ASAP",
                    "decision_authority": "Founder",
                    "summary": "Founder wants CRM automation ($15k, ASAP).",
                }
            )
        ],
    )
    res_teams = client.post(
        f"/api/v1/leads/{teams_lead_id}/follow-up",
        json={"meeting_platform": "microsoft_teams"},
    )
    assert res_teams.status_code == 200
    fu_teams = res_teams.json()["follow_up"]
    assert fu_teams["meeting_platform"] == "microsoft_teams"
    assert fu_teams["booking_confirmed"] is False
    assert "Microsoft Teams" in fu_teams["message_body"]


def test_warm_lead_follow_up_includes_requirement_and_clarifying_questions(follow_up_env) -> None:
    """Warm incomplete lead follow-up includes requirement, missing info, and clarifying questions."""
    client, use_qual_llm, _ = follow_up_env
    q1 = "What budget range have you allocated for automating Instagram enquiries?"
    q2 = "What target launch timeline are you aiming for?"

    lead_id = _create_qualified_scored_lead(
        client,
        use_qual_llm,
        endpoint="/api/v1/webhooks/instagram",
        enquiry={
            "event_type": "dm",
            "sender": {"ig_user_id": "ig_warm_1", "username": "warm_agency"},
            "message": "We want to automate our Instagram enquiries.",
        },
        ai_responses=[
            json.dumps(
                {
                    "is_valid_enquiry": True,
                    "requirement": "Automate Instagram enquiries",
                    "budget": None,
                    "timeline": None,
                    "decision_authority": None,
                    "summary": "Agency wants Instagram enquiry automation; budget/timeline missing.",
                }
            ),
            json.dumps({"questions": [q1, q2]}),
        ],
    )

    # Incomplete low-confidence Warm lead is held for human review until cleared
    blocked = client.post(f"/api/v1/leads/{lead_id}/follow-up")
    assert blocked.status_code == 409

    clear_res = client.patch(
        f"/api/v1/leads/{lead_id}/review",
        json={
            "review_status": "cleared",
            "assigned_reviewer": "qa_reviewer",
            "review_outcome": "Approved for automated clarifying follow-up",
        },
    )
    assert clear_res.status_code == 200

    res = client.post(f"/api/v1/leads/{lead_id}/follow-up")
    assert res.status_code == 200
    fu = res.json()["follow_up"]
    assert fu["classification"] == "Warm"
    assert fu["action_type"] == "clarifying_follow_up"
    assert fu["template_id"] == "warm_clarification_v1"
    assert fu["channel"] == "instagram_dm"
    assert fu["delivery_status"] == "simulated_sent"
    assert fu["clarifying_questions_included"] == [q1, q2]
    assert "Automate Instagram enquiries" in fu["message_body"]
    assert q1 in fu["message_body"]
    assert q2 in fu["message_body"]

    # CRM history reflects the sent follow-up
    history = client.get(f"/api/v1/leads/{lead_id}/history").json()
    assert len(history["follow_ups"]) == 1
    assert history["follow_ups"][0]["id"] == fu["id"]


def test_cold_lead_nurture_and_parking(follow_up_env) -> None:
    """Cold leads can receive a low-touch nurture message or be parked without sending."""
    client, use_qual_llm, _ = follow_up_env

    # Cold Lead 1 -> low-touch nurture
    cold_nurture_id = _create_qualified_scored_lead(
        client,
        use_qual_llm,
        enquiry={
            "full_name": "Evan Cole",
            "email": "evan@student.edu",
            "message": "Student researching AI, no budget, maybe next year.",
        },
        ai_responses=[
            json.dumps(
                {
                    "is_valid_enquiry": True,
                    "requirement": "Just browsing for a student project",
                    "budget": "No budget",
                    "timeline": "Next year",
                    "decision_authority": "Student",
                    "summary": "Student researching with no budget.",
                }
            )
        ],
    )
    res_nurture = client.post(
        f"/api/v1/leads/{cold_nurture_id}/follow-up",
        json={"cold_action": "nurture"},
    )
    assert res_nurture.status_code == 200
    fu_nurture = res_nurture.json()["follow_up"]
    assert fu_nurture["classification"] == "Cold"
    assert fu_nurture["action_type"] == "low_touch_nurture"
    assert fu_nurture["template_id"] == "cold_nurture_v1"
    assert fu_nurture["delivery_status"] == "simulated_sent"

    # Cold Lead 2 -> parked
    cold_park_id = _create_qualified_scored_lead(
        client,
        use_qual_llm,
        enquiry={
            "full_name": "Noel Park",
            "email": "noel@park.edu",
            "message": "Student curiosity only, no budget, next year.",
        },
        ai_responses=[
            json.dumps(
                {
                    "is_valid_enquiry": True,
                    "requirement": "Just browsing for homework",
                    "budget": "No budget",
                    "timeline": "Next year",
                    "decision_authority": "Student",
                    "summary": "Student curiosity only.",
                }
            )
        ],
    )
    res_park = client.post(
        f"/api/v1/leads/{cold_park_id}/follow-up",
        json={"cold_action": "park"},
    )
    assert res_park.status_code == 200
    fu_park = res_park.json()["follow_up"]
    assert fu_park["classification"] == "Cold"
    assert fu_park["action_type"] == "parked"
    assert fu_park["delivery_status"] == "parked"
    assert fu_park["message_body"] is None
    assert client.get(f"/api/v1/leads/{cold_park_id}").json()["status"] == "parked"


def test_duplicate_follow_ups_prevented(follow_up_env) -> None:
    """Repeated follow-up triggers for the same scored qualification do not send twice."""
    client, use_qual_llm, _ = follow_up_env
    lead_id = _create_qualified_scored_lead(
        client,
        use_qual_llm,
        enquiry={
            "full_name": "Priya Nair",
            "email": "priya@nair.ai",
            "message": "Founder, $12k budget, launch in 3 weeks for AI workflow.",
        },
        ai_responses=[
            json.dumps(
                {
                    "is_valid_enquiry": True,
                    "requirement": "AI workflow automation",
                    "budget": "$12k",
                    "timeline": "3 weeks",
                    "decision_authority": "Founder",
                    "summary": "Founder ready ($12k, 3 weeks).",
                }
            )
        ],
    )

    first = client.post(
        f"/api/v1/leads/{lead_id}/follow-up",
        json={"meeting_platform": "google_meet"},
    )
    second = client.post(
        f"/api/v1/leads/{lead_id}/follow-up",
        json={"meeting_platform": "google_meet"},
    )
    assert first.status_code == 200 and second.status_code == 200
    assert first.json()["duplicate"] is False
    assert second.json()["duplicate"] is True
    assert second.json()["follow_up"]["id"] == first.json()["follow_up"]["id"]
    assert len(client.get(f"/api/v1/leads/{lead_id}/follow-ups").json()) == 1


def test_opt_out_blocks_follow_ups_explicitly_and_via_incoming_message(follow_up_env) -> None:
    """Both API opt-out and incoming opt-out phrases block follow-up delivery."""
    client, use_qual_llm, _ = follow_up_env

    # 1. Explicit opt-out via API
    lead_1 = _create_qualified_scored_lead(
        client,
        use_qual_llm,
        enquiry={
            "full_name": "Alex OptOut",
            "email": "alex@optout.io",
            "message": "CEO, $15k budget, ASAP AI automation.",
        },
        ai_responses=[
            json.dumps(
                {
                    "is_valid_enquiry": True,
                    "requirement": "AI automation",
                    "budget": "$15k",
                    "timeline": "ASAP",
                    "decision_authority": "CEO",
                    "summary": "CEO wants AI automation.",
                }
            )
        ],
    )
    opt_res = client.post(
        f"/api/v1/leads/{lead_1}/opt-out",
        json={"reason": "Requested no further emails"},
    )
    assert opt_res.status_code == 200
    assert opt_res.json()["is_opted_out"] is True

    blocked = client.post(f"/api/v1/leads/{lead_1}/follow-up")
    assert blocked.status_code == 409
    assert client.get(f"/api/v1/leads/{lead_1}/follow-ups").json() == []

    # 2. Automatic opt-out via incoming Instagram DM ("STOP")
    lead_2 = _create_qualified_scored_lead(
        client,
        use_qual_llm,
        endpoint="/api/v1/webhooks/instagram",
        enquiry={
            "event_type": "dm",
            "external_event_id": "ig_opt_1",
            "sender": {"ig_user_id": "ig_opt_user", "username": "opt_ig"},
            "message": "Looking into automation for our business.",
        },
        ai_responses=[
            json.dumps(
                {
                    "is_valid_enquiry": True,
                    "requirement": "Business automation",
                    "budget": None,
                    "timeline": None,
                    "summary": "Business automation enquiry.",
                }
            ),
            json.dumps({"questions": ["What budget range are you targeting?"]}),
        ],
    )
    # Prospect sends STOP
    stop_res = client.post(
        "/api/v1/webhooks/instagram",
        json={
            "event_type": "dm",
            "external_event_id": "ig_opt_2",
            "sender": {"ig_user_id": "ig_opt_user"},
            "message": "STOP",
        },
    )
    assert stop_res.status_code == 200
    assert stop_res.json()["results"][0]["lead"]["is_opted_out"] is True

    blocked_2 = client.post(f"/api/v1/leads/{lead_2}/follow-up")
    assert blocked_2.status_code == 409
    assert client.get(f"/api/v1/leads/{lead_2}/follow-ups").json() == []


def test_ai_safety_guardrails_block_invented_claims_and_fallback_to_template(follow_up_env) -> None:
    """AI messages inventing prices, guarantees, or meeting times fall back to approved template."""
    client, use_qual_llm, use_follow_up_llm = follow_up_env
    lead_id = _create_qualified_scored_lead(
        client,
        use_qual_llm,
        enquiry={
            "full_name": "Claire Safe",
            "email": "claire@safe.co",
            "message": "Director at Safe Co. Need AI lead routing, budget approved, next month.",
        },
        ai_responses=[
            json.dumps(
                {
                    "is_valid_enquiry": True,
                    "requirement": "AI lead routing",
                    "budget": "Approved",
                    "timeline": "Next month",
                    "decision_authority": "Director",
                    "summary": "Director wants AI lead routing next month.",
                }
            )
        ],
    )

    # Mock AI returns unsafe claims (invented discount, guarantee, and confirmed Monday time)
    use_follow_up_llm(
        [
            json.dumps(
                {
                    "subject": "Your Confirmed Consultation",
                    "message_body": (
                        "Hi Claire, we give a 100% guarantee and a $500 discount! "
                        "Your Google Meet is confirmed for Monday at 2 pm."
                    ),
                }
            )
        ]
    )

    res = client.post(
        f"/api/v1/leads/{lead_id}/follow-up",
        json={"meeting_platform": "google_meet", "use_ai": True},
    )
    assert res.status_code == 200
    fu = res.json()["follow_up"]

    assert fu["safety_checks"]["fallback_to_approved_template"] is True
    assert fu["safety_checks"]["ai_personalized"] is False
    assert len(fu["safety_checks"]["violations_blocked"]) >= 3
    assert "$500" not in fu["message_body"]
    assert "confirmed for Monday" not in fu["message_body"]
    assert fu["booking_confirmed"] is False


def test_follow_up_error_guards_and_filtering(follow_up_env) -> None:
    """Verify 404/409 guards and GET /follow-ups filtering."""
    client, _, _ = follow_up_env

    assert client.post("/api/v1/leads/99999/follow-up").status_code == 404
    assert client.get("/api/v1/leads/99999/follow-ups").status_code == 404
    assert client.post("/api/v1/leads/99999/opt-out").status_code == 404

    lead_id = client.post(
        "/api/v1/enquiries/website",
        json={"email": "notscored@test.io", "message": "Need automation."},
    ).json()["result"]["lead_id"]

    # Unqualified -> 409
    assert client.post(f"/api/v1/leads/{lead_id}/follow-up").status_code == 409
    assert client.get("/api/v1/follow-ups").json() == []
