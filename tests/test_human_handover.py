"""Tests for human handover triggers, review queues, reviewer assignment, and follow-up blocking."""

import json

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

from backend.agents import QualificationAgent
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
def handover_env(tmp_path):
    """Provide an isolated TestClient and helper to queue AI qualification responses."""
    db_path = tmp_path / "test_handover.db"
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

    with TestClient(app) as client:
        yield client, use_qual_llm

    app.dependency_overrides.clear()
    test_engine.dispose()


def _qualify_and_score(
    client: TestClient,
    use_qual_llm,
    *,
    lead_id: int,
    ai_responses: list[str],
) -> None:
    use_qual_llm(ai_responses)
    assert client.post(f"/api/v1/leads/{lead_id}/qualify").status_code == 200
    assert client.post(f"/api/v1/leads/{lead_id}/score").status_code == 200


@pytest.mark.parametrize(
    ("message", "expected_category", "expected_priority"),
    [
        (
            "I am filing a formal complaint and demand a full refund for being overcharged.",
            "sensitive_complaint",
            "high",
        ),
        (
            "If this is not resolved today I will contact my lawyer and take legal action.",
            "legal_threat",
            "urgent",
        ),
        (
            "You useless scammer, this service is fucking terrible.",
            "abusive_message",
            "urgent",
        ),
        (
            "Please connect me to a human agent, I want to talk to a real person not a bot.",
            "human_requested",
            "high",
        ),
    ],
)
def test_sensitive_legal_abusive_and_human_request_messages_trigger_handover(
    handover_env,
    message: str,
    expected_category: str,
    expected_priority: str,
) -> None:
    """Sensitive, legal, abusive, and human-request messages auto-flag review and block follow-ups."""
    client, use_qual_llm = handover_env

    create_res = client.post(
        "/api/v1/enquiries/website",
        json={
            "full_name": "Jordan Case",
            "email": "jordan@case.io",
            "message": message,
        },
    )
    assert create_res.status_code == 200
    lead = create_res.json()["result"]["lead"]
    lead_id = lead["id"]

    assert lead["requires_human_review"] is True
    assert lead["handover_category"] == expected_category
    assert lead["handover_priority"] == expected_priority
    assert lead["review_status"] == "pending_review"
    assert lead["handover_at"] is not None
    assert lead["handover_reason"] is not None
    assert lead["status"] == "human_review"

    # Even if qualified & scored with strong budget/timeline, automated follow-up remains blocked
    _qualify_and_score(
        client,
        use_qual_llm,
        lead_id=lead_id,
        ai_responses=[
            json.dumps(
                {
                    "is_valid_enquiry": True,
                    "requirement": "Account support escalation",
                    "budget": "$10k",
                    "timeline": "ASAP",
                    "decision_authority": "Owner",
                    "summary": "Escalated customer enquiry.",
                }
            )
        ],
    )
    score_res = client.get(f"/api/v1/leads/{lead_id}/score").json()
    assert score_res["needs_human_review"] is True
    assert score_res["routing_decision"] == "human_review"

    follow_up_res = client.post(f"/api/v1/leads/{lead_id}/follow-up")
    assert follow_up_res.status_code == 409
    assert client.get(f"/api/v1/leads/{lead_id}/follow-ups").json() == []


def test_low_confidence_lead_queued_for_review_and_blocked_until_cleared(handover_env) -> None:
    """Low-confidence leads enter human review on scoring and only send follow-up once cleared."""
    client, use_qual_llm = handover_env

    lead_id = client.post(
        "/api/v1/webhooks/instagram",
        json={
            "event_type": "dm",
            "sender": {"ig_user_id": "ig_low_conf", "username": "uncertain_lead"},
            "message": "Maybe looking for AI options, budget depends, timeline TBD.",
        },
    ).json()["results"][0]["lead_id"]

    _qualify_and_score(
        client,
        use_qual_llm,
        lead_id=lead_id,
        ai_responses=[
            json.dumps(
                {
                    "is_valid_enquiry": True,
                    "requirement": "AI",
                    "budget": "Depends",
                    "timeline": "TBD",
                    "decision_authority": "Advisor",
                    "summary": "Ambiguous enquiry across all signals.",
                }
            )
        ],
    )

    pending = client.get("/api/v1/reviews/pending").json()
    assert len(pending) == 1
    assert pending[0]["lead_id"] == lead_id
    assert pending[0]["handover_category"] == "low_confidence"
    assert pending[0]["handover_priority"] == "normal"
    assert pending[0]["review_status"] == "pending_review"

    # Blocked before reviewer clearance
    assert client.post(f"/api/v1/leads/{lead_id}/follow-up").status_code == 409

    # Assign reviewer -> moves to in_review, still blocked
    assign_res = client.post(
        f"/api/v1/leads/{lead_id}/review/assign",
        json={"reviewer": "alice.ops"},
    )
    assert assign_res.status_code == 200
    assert assign_res.json()["assigned_reviewer"] == "alice.ops"
    assert assign_res.json()["review_status"] == "in_review"
    assert client.post(f"/api/v1/leads/{lead_id}/follow-up").status_code == 409

    # Clear review with outcome -> removes from pending and unblocks follow-up
    clear_res = client.patch(
        f"/api/v1/leads/{lead_id}/review",
        json={
            "review_status": "cleared",
            "review_outcome": "Confirmed genuine prospect; allow automated follow-up.",
        },
    )
    assert clear_res.status_code == 200
    cleared = clear_res.json()
    assert cleared["requires_human_review"] is False
    assert cleared["review_status"] == "cleared"
    assert cleared["reviewed_at"] is not None
    assert cleared["review_outcome"] == "Confirmed genuine prospect; allow automated follow-up."

    assert client.get("/api/v1/reviews/pending").json() == []

    # Automated follow-up now succeeds
    fu_res = client.post(f"/api/v1/leads/{lead_id}/follow-up")
    assert fu_res.status_code == 200
    assert fu_res.json()["follow_up"]["delivery_status"] == "simulated_sent"


def test_resolved_manually_keeps_automated_follow_up_blocked_and_priority_ordering(handover_env) -> None:
    """Manual resolution keeps automation blocked; pending queue orders urgent -> high -> normal."""
    client, _ = handover_env

    # 1. Normal priority manual handover
    normal_id = client.post(
        "/api/v1/enquiries/website",
        json={"full_name": "Normal Lead", "email": "norm@co.io", "message": "General enquiry."},
    ).json()["result"]["lead_id"]
    client.post(
        f"/api/v1/leads/{normal_id}/handover",
        json={"reason": "VIP partner check", "priority": "normal"},
    )

    # 2. High priority human request
    high_id = client.post(
        "/api/v1/enquiries/website",
        json={
            "full_name": "High Lead",
            "email": "high@co.io",
            "message": "Please let me speak to a human agent.",
        },
    ).json()["result"]["lead_id"]

    # 3. Urgent priority legal threat
    urgent_id = client.post(
        "/api/v1/enquiries/website",
        json={
            "full_name": "Urgent Lead",
            "email": "urgent@co.io",
            "message": "My lawyer will send a legal notice tomorrow.",
        },
    ).json()["result"]["lead_id"]

    pending = client.get("/api/v1/reviews/pending").json()
    assert [item["lead_id"] for item in pending] == [urgent_id, high_id, normal_id]

    # Resolve urgent case manually -> removed from pending, but automated follow-up stays blocked
    resolve_res = client.patch(
        f"/api/v1/leads/{urgent_id}/review",
        json={
            "review_status": "resolved_manually",
            "assigned_reviewer": "legal.counsel",
            "review_outcome": "Handled directly by legal team; do not send automated messages.",
        },
    )
    assert resolve_res.status_code == 200
    assert resolve_res.json()["review_status"] == "resolved_manually"
    assert resolve_res.json()["reviewed_at"] is not None

    assert len(client.get("/api/v1/reviews/pending").json()) == 2
    assert len(client.get("/api/v1/reviews").json()) == 3
    assert len(client.get("/api/v1/reviews", params={"review_status": "resolved_manually"}).json()) == 1
    assert client.post(f"/api/v1/leads/{urgent_id}/follow-up").status_code == 409


def test_review_endpoints_404_and_validation_guards(handover_env) -> None:
    """Missing leads return 404 and blank reviewer names return 422."""
    client, _ = handover_env

    assert (
        client.post("/api/v1/leads/99999/review/assign", json={"reviewer": "bob"}).status_code
        == 404
    )
    assert (
        client.patch(
            "/api/v1/leads/99999/review",
            json={"review_status": "cleared"},
        ).status_code
        == 404
    )
    assert (
        client.post(
            "/api/v1/leads/99999/handover",
            json={"reason": "Manual check"},
        ).status_code
        == 404
    )

    lead_id = client.post(
        "/api/v1/enquiries/website",
        json={"email": "guard@test.io", "message": "Interested in automation."},
    ).json()["result"]["lead_id"]

    assert (
        client.post(f"/api/v1/leads/{lead_id}/review/assign", json={"reviewer": "   "}).status_code
        == 422
    )


@pytest.mark.parametrize(
    ("target_review_status", "expected_lead_status"),
    [
        ("pending_review", "human_review"),
        ("in_review", "human_review"),
        ("escalated", "human_review"),
        ("resolved_manually", "resolved_manually"),
    ],
)
def test_scoring_preserves_review_status_and_blocks_follow_ups(
    handover_env,
    target_review_status: str,
    expected_lead_status: str,
) -> None:
    """Scoring a reviewed/escalated/manual sensitive lead keeps review status & blocks follow-ups."""
    client, use_qual_llm = handover_env

    lead_id = client.post(
        "/api/v1/enquiries/website",
        json={
            "full_name": "Complaint Lead",
            "email": "complaint@test.io",
            "message": "Formal complaint: overcharged on billing, but still evaluating $10,000 AI rollout ASAP.",
        },
    ).json()["result"]["lead_id"]

    if target_review_status == "in_review":
        client.post(f"/api/v1/leads/{lead_id}/review/assign", json={"reviewer": "ops.sam"})
    elif target_review_status in ("escalated", "resolved_manually"):
        client.patch(
            f"/api/v1/leads/{lead_id}/review",
            json={
                "review_status": target_review_status,
                "assigned_reviewer": "ops.sam",
                "review_outcome": f"Set to {target_review_status}",
            },
        )

    before = client.get(f"/api/v1/leads/{lead_id}").json()
    assert before["review_status"] == target_review_status

    use_qual_llm(
        [
            json.dumps(
                {
                    "is_valid_enquiry": True,
                    "requirement": "AI rollout",
                    "budget": "$10,000",
                    "timeline": "ASAP",
                    "decision_authority": "Director",
                    "summary": "Sensitive complaint with strong budget/timeline.",
                }
            )
        ]
    )
    assert client.post(f"/api/v1/leads/{lead_id}/qualify").status_code == 200

    score_res = client.post(f"/api/v1/leads/{lead_id}/score")
    assert score_res.status_code == 200
    scored = score_res.json()["result"]
    assert scored["score"] == 100
    assert scored["classification"] == "Hot"
    assert scored["needs_human_review"] is True
    assert scored["routing_decision"] == "human_review"

    after = client.get(f"/api/v1/leads/{lead_id}").json()
    assert after["review_status"] == target_review_status
    assert after["status"] == expected_lead_status
    assert after["assigned_reviewer"] == before["assigned_reviewer"]
    assert after["review_outcome"] == before["review_outcome"]
    assert after["reviewed_at"] == before["reviewed_at"]

    # Automated follow-up must still remain blocked AND must not revert resolved_manually
    fu_res = client.post(f"/api/v1/leads/{lead_id}/follow-up")
    assert fu_res.status_code == 409
    assert client.get(f"/api/v1/leads/{lead_id}").json()["review_status"] == target_review_status
