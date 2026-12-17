"""HTTP client wrapping existing FastAPI endpoints for the Streamlit dashboard."""

from typing import Any

import httpx


class BackendAPIError(RuntimeError):
    """Raised when the FastAPI backend returns an error or is unreachable."""

    def __init__(self, message: str, *, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


class PrewiseAPIClient:
    """Thin HTTP client connecting Streamlit directly to the FastAPI backend."""

    def __init__(
        self,
        base_url: str,
        *,
        timeout: float = 15.0,
        client: httpx.Client | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self._external_client = client

    def _request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
    ) -> Any:
        clean_params = (
            {k: v for k, v in params.items() if v is not None} if params else None
        )
        try:
            if self._external_client is not None:
                response = self._external_client.request(
                    method,
                    path,
                    params=clean_params,
                    json=json_body,
                )
            else:
                with httpx.Client(base_url=self.base_url, timeout=self.timeout) as client:
                    response = client.request(
                        method,
                        path,
                        params=clean_params,
                        json=json_body,
                    )
        except httpx.HTTPError as exc:
            raise BackendAPIError(
                f"Could not reach backend at {self.base_url}: {exc}"
            ) from exc

        if response.status_code >= 400:
            detail = response.text
            try:
                payload = response.json()
                if isinstance(payload, dict) and "detail" in payload:
                    detail = str(payload["detail"])
            except ValueError:
                pass
            raise BackendAPIError(detail, status_code=response.status_code)

        if not response.content:
            return None
        return response.json()

    def get_health(self) -> dict[str, Any]:
        """Fetch /health status."""
        return self._request("GET", "/health")

    def list_leads_with_qualifications(
        self,
        *,
        source: str | None = None,
        status: str | None = None,
        limit: int = 200,
    ) -> list[dict[str, Any]]:
        """Fetch leads paired with their latest qualification, score, and routing."""
        return self._request(
            "GET",
            "/api/v1/leads/with-qualifications",
            params={"source": source, "status": status, "limit": limit},
        )

    def get_lead_history(self, lead_id: int) -> dict[str, Any]:
        """Fetch complete CRM history for a single lead."""
        return self._request("GET", f"/api/v1/leads/{lead_id}/history")

    def qualify_lead(self, lead_id: int) -> dict[str, Any]:
        """Trigger AI qualification workflow for a lead."""
        return self._request("POST", f"/api/v1/leads/{lead_id}/qualify")

    def score_lead(self, lead_id: int) -> dict[str, Any]:
        """Trigger scoring and routing decision for a qualified lead."""
        return self._request("POST", f"/api/v1/leads/{lead_id}/score")

    def approve_clarification(
        self,
        lead_id: int,
        *,
        approved_by: str | None = None,
        edited_questions: list[str] | None = None,
    ) -> dict[str, Any]:
        """Approve Gemini's generated clarifying questions before simulated sending."""
        body: dict[str, Any] = {}
        if approved_by:
            body["approved_by"] = approved_by
        if edited_questions is not None:
            body["edited_questions"] = edited_questions
        return self._request(
            "POST",
            f"/api/v1/leads/{lead_id}/clarification/approve",
            json_body=body,
        )

    def send_simulated_clarification(
        self,
        lead_id: int,
        *,
        channel: str | None = None,
    ) -> dict[str, Any]:
        """Send an approved clarification message via the simulated workflow."""
        body: dict[str, Any] = {}
        if channel:
            body["channel"] = channel
        return self._request(
            "POST",
            f"/api/v1/leads/{lead_id}/clarification/send",
            json_body=body,
        )

    def submit_clarification_response(
        self,
        lead_id: int,
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        """Submit a simulated customer reply to requalify and rescore the lead."""
        return self._request(
            "POST",
            f"/api/v1/leads/{lead_id}/clarification/respond",
            json_body=payload,
        )

    def send_follow_up(
        self,
        lead_id: int,
        *,
        meeting_platform: str | None = None,
        cold_action: str = "nurture",
        use_ai: bool = False,
    ) -> dict[str, Any]:
        """Trigger simulated follow-up or consultation invitation."""
        body: dict[str, Any] = {"cold_action": cold_action, "use_ai": use_ai}
        if meeting_platform:
            body["meeting_platform"] = meeting_platform
        return self._request("POST", f"/api/v1/leads/{lead_id}/follow-up", json_body=body)

    def opt_out_lead(self, lead_id: int, *, reason: str | None = None) -> dict[str, Any]:
        """Mark a lead as opted out."""
        return self._request(
            "POST",
            f"/api/v1/leads/{lead_id}/opt-out",
            json_body={"reason": reason},
        )

    def list_follow_ups(self, *, limit: int = 50) -> list[dict[str, Any]]:
        """List recent follow-up deliveries across leads."""
        return self._request("GET", "/api/v1/follow-ups", params={"limit": limit})

    def list_pending_reviews(self, *, priority: str | None = None) -> list[dict[str, Any]]:
        """List leads currently awaiting or undergoing human review."""
        return self._request(
            "GET",
            "/api/v1/reviews/pending",
            params={"priority": priority, "limit": 200},
        )

    def list_all_reviews(self, *, review_status: str | None = None) -> list[dict[str, Any]]:
        """List all handover review records."""
        return self._request(
            "GET",
            "/api/v1/reviews",
            params={"review_status": review_status, "limit": 200},
        )

    def assign_reviewer(self, lead_id: int, *, reviewer: str) -> dict[str, Any]:
        """Assign a reviewer to a lead."""
        return self._request(
            "POST",
            f"/api/v1/leads/{lead_id}/review/assign",
            json_body={"reviewer": reviewer},
        )

    def update_review(
        self,
        lead_id: int,
        *,
        review_status: str,
        assigned_reviewer: str | None = None,
        review_outcome: str | None = None,
    ) -> dict[str, Any]:
        """Update review status and record outcome."""
        body: dict[str, Any] = {"review_status": review_status}
        if assigned_reviewer:
            body["assigned_reviewer"] = assigned_reviewer
        if review_outcome:
            body["review_outcome"] = review_outcome
        return self._request("PATCH", f"/api/v1/leads/{lead_id}/review", json_body=body)

    def create_manual_handover(
        self,
        lead_id: int,
        *,
        reason: str,
        priority: str = "high",
    ) -> dict[str, Any]:
        """Escalate a lead manually to human review."""
        return self._request(
            "POST",
            f"/api/v1/leads/{lead_id}/handover",
            json_body={"reason": reason, "priority": priority},
        )

    def submit_website_enquiry(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Submit a simulated website enquiry form."""
        return self._request("POST", "/api/v1/enquiries/website", json_body=payload)

    def submit_instagram_webhook(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Submit a simulated Instagram webhook event."""
        return self._request("POST", "/api/v1/webhooks/instagram", json_body=payload)
