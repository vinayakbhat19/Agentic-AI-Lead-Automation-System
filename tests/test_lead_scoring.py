"""Tests for the configurable lead scoring and routing decision engine."""

import json

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

from backend.agents import QualificationAgent
from backend.api.routes.qualification import get_qualification_agent
from backend.database import Base, get_db
from backend.main import create_app
from backend.schemas import ScoringConfig
from backend.services import classify_and_route


class QueueLLMClient:
    """Fake LLM double returning queued JSON responses."""

    def __init__(self, responses: list[str], model_name: str = "gemini-2.5-flash-test") -> None:
        self.responses = list(responses)
        self.model_name = model_name

    def generate_json(self, *, system_prompt: str, user_prompt: str) -> str:
        return self.responses.pop(0)


@pytest.fixture()
def scoring_env(tmp_path):
    """Provide an isolated TestClient and helper to queue AI responses."""
    db_path = tmp_path / "test_scoring.db"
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
        yield client, use_llm

    app.dependency_overrides.clear()
    test_engine.dispose()


def _create_and_qualify(client: TestClient, use_llm, *, enquiry: dict, ai_responses: list[str]) -> int:
    lead_id = client.post("/api/v1/enquiries/website", json=enquiry).json()["result"]["lead_id"]
    use_llm(ai_responses)
    q_res = client.post(f"/api/v1/leads/{lead_id}/qualify")
    assert q_res.status_code == 200
    return lead_id


def test_hot_lead_classification_and_priority_routing(scoring_env) -> None:
    """Strong requirement, >=5k budget, urgent timeline, and exec authority -> Hot."""
    client, use_llm = scoring_env
    lead_id = _create_and_qualify(
        client,
        use_llm,
        enquiry={
            "full_name": "Sophia Grant",
            "email": "sophia@grantlabs.io",
            "message": "CEO at Grant Labs. $20k budget, launching AI lead automation in 2 weeks.",
        },
        ai_responses=[
            json.dumps(
                {
                    "is_valid_enquiry": True,
                    "requirement": "AI lead automation system",
                    "budget": "$20,000",
                    "timeline": "2 weeks",
                    "decision_authority": "CEO",
                    "summary": "CEO at Grant Labs wants AI lead automation ($20k, 2 weeks).",
                }
            )
        ],
    )

    res = client.post(f"/api/v1/leads/{lead_id}/score")
    assert res.status_code == 200
    scored = res.json()["result"]

    assert scored["score"] == 100
    assert scored["classification"] == "Hot"
    assert scored["confidence"] == 1.0
    assert scored["needs_human_review"] is False
    assert scored["routing_decision"] == "priority_sales"
    assert "Signals:" in scored["explanation"]
    assert scored["signal_breakdown"]["budget"]["points"] == 30

    fetched = client.get(f"/api/v1/leads/{lead_id}/score")
    assert fetched.status_code == 200
    assert fetched.json()["classification"] == "Hot"
    assert client.get(f"/api/v1/leads/{lead_id}").json()["status"] == "hot"


def test_warm_lead_classification(scoring_env) -> None:
    """Complete lead with moderate signals (45 <= score < 75) -> Warm."""
    client, use_llm = scoring_env
    lead_id = _create_and_qualify(
        client,
        use_llm,
        enquiry={
            "full_name": "Liam Carter",
            "email": "liam@midmarket.co",
            "message": "Operations manager exploring CRM workflow automation, $3,000 budget, 3 months.",
        },
        ai_responses=[
            json.dumps(
                {
                    "is_valid_enquiry": True,
                    "requirement": "CRM workflow automation",
                    "budget": "$3,000",
                    "timeline": "3 months",
                    "decision_authority": "Operations Manager",
                    "summary": "Ops Manager exploring CRM automation ($3k, 3 months).",
                }
            )
        ],
    )

    res = client.post(f"/api/v1/leads/{lead_id}/score")
    assert res.status_code == 200
    scored = res.json()["result"]

    # 30 (req) + 18 (budget 0.6*30) + 16 (timeline 0.65*25) + 9 (auth 0.6*15) = 73
    assert scored["score"] == 73
    assert scored["classification"] == "Warm"
    assert scored["confidence"] == 1.0
    assert scored["needs_human_review"] is False
    assert scored["routing_decision"] == "sales_follow_up"


def test_cold_lead_classification_only_when_complete_and_confident(scoring_env) -> None:
    """Complete low-intent/low-budget/long-timeline lead with high confidence -> Cold."""
    client, use_llm = scoring_env
    lead_id = _create_and_qualify(
        client,
        use_llm,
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
                    "summary": "Student researching with no budget and next-year timeline.",
                }
            )
        ],
    )

    res = client.post(f"/api/v1/leads/{lead_id}/score")
    assert res.status_code == 200
    scored = res.json()["result"]

    # 6 + 6 + 5 + 3 = 20 (< 45) with confidence = 1.0
    assert scored["score"] == 20
    assert scored["classification"] == "Cold"
    assert scored["confidence"] == 1.0
    assert scored["needs_human_review"] is False
    assert scored["routing_decision"] == "nurture_sequence"


def test_incomplete_lead_is_not_classified_as_cold_and_routes_to_human_review(scoring_env) -> None:
    """Incomplete lead with low numeric score stays Warm and routes to human_review."""
    client, use_llm = scoring_env
    lead_id = _create_and_qualify(
        client,
        use_llm,
        enquiry={
            "full_name": "Aria Gomez",
            "email": "aria@gomez.co",
            "message": "Need help automating inbound enquiries.",
        },
        ai_responses=[
            json.dumps(
                {
                    "is_valid_enquiry": True,
                    "requirement": "Automate inbound enquiries",
                    "budget": None,
                    "timeline": None,
                    "decision_authority": None,
                    "summary": "Wants inbound automation; budget and timeline missing.",
                }
            ),
            json.dumps({"questions": ["What budget and timeline are you targeting?"]}),
        ],
    )

    res = client.post(f"/api/v1/leads/{lead_id}/score")
    assert res.status_code == 200
    scored = res.json()["result"]

    # Score is 30 (< 45), confidence is 0.40 (< 0.60), and critical fields are missing
    assert scored["score"] == 30
    assert scored["classification"] == "Warm"
    assert scored["classification"] != "Cold"
    assert scored["confidence"] < 0.60
    assert scored["needs_human_review"] is True
    assert scored["routing_decision"] == "human_review"
    assert scored["missing_critical_fields"] == ["budget", "timeline"]
    assert client.get(f"/api/v1/leads/{lead_id}").json()["status"] == "human_review"


def test_low_confidence_complete_lead_routes_to_human_review_not_cold(scoring_env) -> None:
    """All fields present but ambiguous signals lower confidence (< 0.60) -> human_review."""
    client, use_llm = scoring_env
    lead_id = _create_and_qualify(
        client,
        use_llm,
        enquiry={
            "message": "Maybe looking at options, budget TBD, timeline unsure.",
        },
        ai_responses=[
            json.dumps(
                {
                    "is_valid_enquiry": True,
                    "requirement": "AI",  # < 4 chars -> ambiguous (-0.10)
                    "budget": "Depends on scope",  # ambiguous (-0.10)
                    "timeline": "TBD",  # ambiguous (-0.10)
                    "decision_authority": "Advisor",  # ambiguous (-0.10)
                    "summary": "Ambiguous enquiry across all qualification dimensions.",
                }
            )
        ],
    )

    res = client.post(f"/api/v1/leads/{lead_id}/score")
    assert res.status_code == 200
    scored = res.json()["result"]

    # 0.90 completeness (no direct contact) - 4*0.10 ambiguous = 0.50 < 0.60
    assert scored["confidence"] == 0.50
    assert scored["needs_human_review"] is True
    assert scored["routing_decision"] == "human_review"
    assert scored["classification"] != "Cold"


def test_boundary_scores_and_custom_config(scoring_env) -> None:
    """Verify exact boundary behavior at 75/74 (Hot/Warm) and 45/44 (Warm/Cold)."""
    client, use_llm = scoring_env
    cfg = ScoringConfig()

    # Exact threshold boundaries when complete & confident:
    c75, rev75, route75, _ = classify_and_route(
        score=75,
        confidence=0.60,
        missing_critical_fields=[],
        qualification_status="qualified_complete",
        config=cfg,
    )
    assert (c75, rev75, route75) == ("Hot", False, "priority_sales")

    c74, rev74, route74, _ = classify_and_route(
        score=74,
        confidence=0.60,
        missing_critical_fields=[],
        qualification_status="qualified_complete",
        config=cfg,
    )
    assert (c74, rev74, route74) == ("Warm", False, "sales_follow_up")

    c45, rev45, route45, _ = classify_and_route(
        score=45,
        confidence=0.60,
        missing_critical_fields=[],
        qualification_status="qualified_complete",
        config=cfg,
    )
    assert (c45, rev45, route45) == ("Warm", False, "sales_follow_up")

    c44, rev44, route44, _ = classify_and_route(
        score=44,
        confidence=0.60,
        missing_critical_fields=[],
        qualification_status="qualified_complete",
        config=cfg,
    )
    assert (c44, rev44, route44) == ("Cold", False, "nurture_sequence")

    # Low confidence boundary (0.59 vs 0.60) on score 44
    c_low, rev_low, route_low, _ = classify_and_route(
        score=44,
        confidence=0.59,
        missing_critical_fields=[],
        qualification_status="qualified_complete",
        config=cfg,
    )
    assert (c_low, rev_low, route_low) == ("Warm", True, "human_review")

    # End-to-end API boundary test using custom ScoringConfig
    lead_id = _create_and_qualify(
        client,
        use_llm,
        enquiry={
            "full_name": "Boundary Lead",
            "email": "boundary@test.io",
            "message": "Ops manager with $3k budget, 3 months timeline for CRM automation.",
        },
        ai_responses=[
            json.dumps(
                {
                    "is_valid_enquiry": True,
                    "requirement": "CRM automation",
                    "budget": "$3,000",
                    "timeline": "3 months",
                    "decision_authority": "Operations Manager",
                    "summary": "Boundary test lead scoring 73 under default weights.",
                }
            )
        ],
    )

    # Under default hot_threshold=75 -> Warm; under custom hot_threshold=73 -> Hot
    custom_res = client.post(
        f"/api/v1/leads/{lead_id}/score",
        json={
            "weight_requirement": 30,
            "weight_budget": 30,
            "weight_timeline": 25,
            "weight_authority": 15,
            "hot_threshold": 73,
            "warm_threshold": 45,
            "min_confidence": 0.60,
        },
    )
    assert custom_res.status_code == 200
    assert custom_res.json()["result"]["score"] == 73
    assert custom_res.json()["result"]["classification"] == "Hot"

    # Invalid ScoringConfig (weights not summing to 100) rejected with 422
    bad_cfg = client.post(
        f"/api/v1/leads/{lead_id}/score",
        json={"weight_requirement": 50, "weight_budget": 50, "weight_timeline": 25, "weight_authority": 15},
    )
    assert bad_cfg.status_code == 422


def test_scoring_error_cases_and_list_filters(scoring_env) -> None:
    """Verify 404/409/422 guards and GET /scores filtering."""
    client, use_llm = scoring_env

    assert client.post("/api/v1/leads/99999/score").status_code == 404
    assert client.get("/api/v1/leads/99999/score").status_code == 404

    # Unqualified lead -> 409 Conflict; GET score -> 404
    unqual_id = client.post(
        "/api/v1/enquiries/website",
        json={"email": "unqual@test.io", "message": "Need automation."},
    ).json()["result"]["lead_id"]
    assert client.post(f"/api/v1/leads/{unqual_id}/score").status_code == 409
    assert client.get(f"/api/v1/leads/{unqual_id}/score").status_code == 404

    # Invalid enquiry -> 422 when attempting to score
    invalid_id = _create_and_qualify(
        client,
        use_llm,
        enquiry={"message": "buy followers spam gibberish"},
        ai_responses=[
            json.dumps(
                {
                    "is_valid_enquiry": False,
                    "rejection_reason": "Spam",
                    "summary": "Spam message.",
                }
            )
        ],
    )
    assert client.post(f"/api/v1/leads/{invalid_id}/score").status_code == 422

    # Score one Hot lead and verify /scores filter + /history integration
    hot_id = _create_and_qualify(
        client,
        use_llm,
        enquiry={
            "full_name": "Maya Founder",
            "email": "maya@founder.io",
            "message": "Founder, $15k budget, ASAP AI automation.",
        },
        ai_responses=[
            json.dumps(
                {
                    "is_valid_enquiry": True,
                    "requirement": "AI workflow automation",
                    "budget": "$15k",
                    "timeline": "ASAP",
                    "decision_authority": "Founder",
                    "summary": "Founder ready with $15k ASAP.",
                }
            )
        ],
    )
    client.post(f"/api/v1/leads/{hot_id}/score")

    hot_scores = client.get("/api/v1/scores", params={"classification": "Hot"}).json()
    assert len(hot_scores) == 1
    assert hot_scores[0]["lead_id"] == hot_id

    review_scores = client.get("/api/v1/scores", params={"needs_human_review": True}).json()
    assert review_scores == []

    history = client.get(f"/api/v1/leads/{hot_id}/history").json()
    assert history["latest_qualification"]["classification"] == "Hot"
    assert history["latest_qualification"]["routing_decision"] == "priority_sales"
