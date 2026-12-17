"""Streamlit CRM & Operations Dashboard for the Prewise Lead Automation System."""

import os
from pathlib import Path
import socket
import sys
import threading
import time
from typing import Any

_REPO_ROOT = str(Path(__file__).resolve().parent.parent)
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

from dotenv import load_dotenv
import streamlit as st

from frontend.api_client import BackendAPIError, PrewiseAPIClient

load_dotenv()


@st.cache_resource
def _ensure_embedded_backend() -> bool:
    """Start the FastAPI backend in a background thread when not already running (for Streamlit Cloud)."""
    try:
        for key, value in st.secrets.items():
            if isinstance(value, str) and key not in os.environ:
                os.environ[key] = value
    except Exception:
        pass

    backend_url = os.getenv("BACKEND_URL", "http://127.0.0.1:8000")
    if not backend_url.startswith(("http://127.0.0.1:8000", "http://localhost:8000")):
        return False

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        if sock.connect_ex(("127.0.0.1", 8000)) == 0:
            return True

    import uvicorn

    thread = threading.Thread(
        target=uvicorn.run,
        args=("backend.main:app",),
        kwargs={"host": "127.0.0.1", "port": 8000, "log_level": "warning"},
        daemon=True,
    )
    thread.start()

    for _ in range(30):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            if sock.connect_ex(("127.0.0.1", 8000)) == 0:
                return True
        time.sleep(0.2)
    return False


_ensure_embedded_backend()

BACKEND_URL = os.getenv("BACKEND_URL", "http://127.0.0.1:8000")

SOURCE_OPTIONS = ["All", "instagram", "website"]
STATUS_OPTIONS = [
    "All",
    "new",
    "qualified_complete",
    "needs_clarification",
    "invalid_enquiry",
    "hot",
    "warm",
    "cold",
    "human_review",
    "review_cleared",
    "resolved_manually",
    "follow_up_sent",
    "parked",
    "opted_out",
]
BLOCKING_REVIEW_STATUSES = {
    "pending_review",
    "in_review",
    "escalated",
    "resolved_manually",
}


def get_api_client() -> PrewiseAPIClient:
    """Return an API client (allows dependency injection in tests via session_state)."""
    injected = st.session_state.get("_api_client")
    if injected is not None:
        return injected
    return PrewiseAPIClient(BACKEND_URL)


def _lead_label(entry: dict[str, Any]) -> str:
    lead = entry["lead"]
    identity = (
        lead.get("full_name")
        or lead.get("email")
        or lead.get("username")
        or f"Lead #{lead['id']}"
    )
    return f"#{lead['id']} — {identity} ({lead['source']} | {lead['status']})"


def _build_leads_table_rows(entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for entry in entries:
        lead = entry["lead"]
        qual = entry.get("latest_qualification") or {}
        rows.append(
            {
                "ID": lead["id"],
                "Name / Handle": lead.get("full_name") or lead.get("username") or "—",
                "Email": lead.get("email") or "—",
                "Source": lead["source"],
                "Channel": lead["channel"],
                "Status": lead["status"],
                "Score": qual.get("score"),
                "Class": qual.get("classification") or "—",
                "Routing": qual.get("routing_decision") or "—",
                "Review": lead.get("review_status") or "—",
                "Opted Out": "Yes" if lead.get("is_opted_out") else "No",
            }
        )
    return rows


def _render_sidebar(client: PrewiseAPIClient) -> None:
    with st.sidebar:
        st.header("System Status")
        st.caption(f"Backend: `{client.base_url}`")
        if st.button("Check Backend Health", width="stretch"):
            with st.spinner("Checking backend health..."):
                try:
                    health_data = client.get_health()
                    if health_data.get("status") == "ok":
                        st.success("Backend is reachable and healthy.")
                    else:
                        st.warning("Backend is reachable, but reported a degraded status.")
                    st.json(health_data)
                except BackendAPIError as exc:
                    st.error(str(exc))

        if st.button("Refresh Dashboard", width="stretch"):
            st.rerun()


def _render_kpis(
    all_entries: list[dict[str, Any]],
    pending_reviews: list[dict[str, Any]],
) -> None:
    total_leads = len(all_entries)
    hot_count = 0
    warm_count = 0
    cold_count = 0
    scores: list[int] = []

    for entry in all_entries:
        qual = entry.get("latest_qualification")
        if not qual:
            continue
        cls_name = qual.get("classification")
        if cls_name == "Hot":
            hot_count += 1
        elif cls_name == "Warm":
            warm_count += 1
        elif cls_name == "Cold":
            cold_count += 1
        if qual.get("score") is not None:
            scores.append(int(qual["score"]))

    avg_score = f"{(sum(scores) / len(scores)):.1f}" if scores else "—"

    c1, c2, c3, c4, c5, c6 = st.columns(6)
    c1.metric("Total Leads", total_leads)
    c2.metric("Hot Leads", hot_count)
    c3.metric("Warm Leads", warm_count)
    c4.metric("Cold Leads", cold_count)
    c5.metric("Pending Reviews", len(pending_reviews))
    c6.metric("Avg Score", avg_score)


def _render_overview_tab(
    all_entries: list[dict[str, Any]],
    recent_follow_ups: list[dict[str, Any]],
) -> None:
    st.subheader("Pipeline Overview & Lead Scores")
    if not all_entries:
        st.info("No leads captured yet. Use the Enquiry Simulator tab or API to capture leads.")
    else:
        st.dataframe(_build_leads_table_rows(all_entries), width="stretch", hide_index=True)

    st.subheader("Recent Automated Follow-Up Activity")
    if not recent_follow_ups:
        st.info("No follow-ups recorded yet.")
    else:
        activity_rows = [
            {
                "Follow-Up ID": item["id"],
                "Lead ID": item["lead_id"],
                "Class": item["classification"],
                "Action": item["action_type"],
                "Channel": item["channel"],
                "Delivery": item["delivery_status"],
                "Booking": item["booking_status"],
                "Platform": item.get("meeting_platform") or "—",
                "Created": item["created_at"],
            }
            for item in recent_follow_ups[:15]
        ]
        st.dataframe(activity_rows, width="stretch", hide_index=True)


def _render_workflow_status_banner(lead: dict[str, Any]) -> None:
    """Display the lead's actual review/safety status accurately."""
    if lead.get("is_opted_out"):
        st.warning("This lead has opted out. Automated qualification, scoring, and follow-ups are blocked.")
        return

    review_status = lead.get("review_status")
    requires_review = bool(lead.get("requires_human_review"))

    if review_status == "pending_review":
        st.warning(
            "Review status: `pending_review`. Awaiting human review — lead scoring is available, "
            "while automated follow-ups remain blocked until cleared by a reviewer."
        )
    elif review_status == "in_review":
        st.warning(
            "Review status: `in_review`. Currently assigned for human review — lead scoring is available, "
            "while automated follow-ups remain blocked until cleared by a reviewer."
        )
    elif review_status == "escalated":
        st.warning(
            "Review status: `escalated`. Escalated for human handling — lead scoring is available, "
            "while automated follow-ups remain blocked until cleared by a reviewer."
        )
    elif review_status == "resolved_manually":
        st.info(
            "Review status: `resolved_manually`. Resolved manually by a reviewer — lead scoring is available, "
            "while automated follow-ups remain disabled unless explicitly cleared."
        )
    elif review_status == "cleared":
        st.success(
            "Review status: `cleared`. Reviewer cleared this lead; automated follow-ups are permitted."
        )
    elif requires_review:
        st.warning(
            f"Review status: `{review_status or 'pending_review'}`. Lead scoring is available, "
            "while automated follow-ups remain blocked until cleared by a reviewer."
        )


def _render_lead_actions(client: PrewiseAPIClient, history: dict[str, Any]) -> None:
    lead = history["lead"]
    lead_id = lead["id"]
    latest_qual = history.get("latest_qualification")
    is_opted_out = bool(lead.get("is_opted_out"))
    under_review = bool(lead.get("requires_human_review")) or (
        lead.get("review_status") in BLOCKING_REVIEW_STATUSES
    )

    st.markdown("#### Automated Workflow Actions")
    _render_workflow_status_banner(lead)

    last_score_msg = st.session_state.pop(f"_last_score_msg_{lead_id}", None)
    if last_score_msg:
        st.success(last_score_msg)

    col_q, col_s, col_f = st.columns(3)

    with col_q:
        if st.button(
            "Run AI Qualification",
            key=f"qual_{lead_id}",
            disabled=is_opted_out,
            width="stretch",
        ):
            with st.spinner("Running AI qualification..."):
                try:
                    res = client.qualify_lead(lead_id)
                    st.success(f"Qualification complete: {res['qualification']['status']}")
                    st.rerun()
                except BackendAPIError as exc:
                    st.error(f"Qualification failed: {exc}")

    with col_s:
        can_score = bool(
            not is_opted_out
            and latest_qual
            and latest_qual.get("is_ready_for_scoring")
        )
        if st.button(
            "Run Lead Scoring",
            key=f"score_{lead_id}",
            disabled=not can_score,
            width="stretch",
        ):
            with st.spinner("Scoring lead..."):
                try:
                    res = client.score_lead(lead_id)
                    scored = res["result"]
                    st.session_state[f"_last_score_msg_{lead_id}"] = (
                        f"Score calculated: {scored['score']}/100 — {scored['classification']}"
                    )
                    st.rerun()
                except BackendAPIError as exc:
                    st.error(f"Scoring failed: {exc}")

    with col_f:
        is_scored = bool(latest_qual and latest_qual.get("scored_at"))
        can_follow_up = bool(is_scored and not is_opted_out and not under_review)
        classification = latest_qual.get("classification") if latest_qual else None

        meeting_platform = None
        cold_action = "nurture"
        if classification == "Hot":
            meeting_platform = st.selectbox(
                "Meeting Platform",
                ["google_meet", "microsoft_teams"],
                key=f"platform_{lead_id}",
            )
        elif classification == "Cold":
            cold_action = st.selectbox(
                "Cold Lead Action",
                ["nurture", "park"],
                key=f"cold_action_{lead_id}",
            )

        if st.button(
            "Send Automated Follow-Up",
            key=f"fu_{lead_id}",
            disabled=not can_follow_up,
            width="stretch",
        ):
            with st.spinner("Generating simulated follow-up..."):
                try:
                    res = client.send_follow_up(
                        lead_id,
                        meeting_platform=meeting_platform,
                        cold_action=cold_action,
                    )
                    status_msg = "already recorded (duplicate skipped)" if res["duplicate"] else res["follow_up"]["delivery_status"]
                    st.success(f"Follow-up status: {status_msg}")
                    st.rerun()
                except BackendAPIError as exc:
                    st.error(f"Follow-up blocked/failed: {exc}")

    with st.expander("Safety Controls: Opt-Out & Manual Escalation"):
        c_opt, c_esc = st.columns(2)
        with c_opt:
            opt_reason = st.text_input("Opt-out reason", key=f"opt_reason_{lead_id}")
            if st.button("Mark Opted Out", key=f"opt_btn_{lead_id}", disabled=is_opted_out):
                try:
                    client.opt_out_lead(lead_id, reason=opt_reason or None)
                    st.success("Lead marked as opted out.")
                    st.rerun()
                except BackendAPIError as exc:
                    st.error(str(exc))
        with c_esc:
            esc_reason = st.text_input("Escalation reason", key=f"esc_reason_{lead_id}")
            esc_prio = st.selectbox("Priority", ["high", "urgent", "normal"], key=f"esc_prio_{lead_id}")
            if st.button("Escalate to Human Review", key=f"esc_btn_{lead_id}"):
                if not esc_reason.strip():
                    st.warning("Please enter an escalation reason.")
                else:
                    try:
                        client.create_manual_handover(
                            lead_id,
                            reason=esc_reason.strip(),
                            priority=esc_prio,
                        )
                        st.success("Lead escalated for human review.")
                        st.rerun()
                    except BackendAPIError as exc:
                        st.error(str(exc))


_SENSITIVE_CLARIFICATION_BLOCKS = {
    "legal_threat",
    "abusive_message",
    "sensitive_complaint",
    "prompt_injection",
    "human_requested",
    "manual_handover",
    "manual_assignment",
}


def _render_score_comparison(qualifications: list[dict[str, Any]], lead_id: int) -> None:
    """Display old vs updated score, classification, and routing when multiple qualifications exist."""
    latest_diff = st.session_state.get(f"_clar_score_diff_{lead_id}")
    prev_qual = qualifications[-2] if len(qualifications) >= 2 else None
    curr_qual = qualifications[-1] if qualifications else None

    if latest_diff is not None:
        old_score = latest_diff.get("previous_score")
        new_score = latest_diff.get("new_score")
        old_cls = latest_diff.get("previous_classification") or "Unscored"
        new_cls = latest_diff.get("new_classification") or "Unscored"
        old_route = latest_diff.get("previous_routing") or "Unscored"
        new_route = latest_diff.get("new_routing") or "Unscored"
        delta = latest_diff.get("score_delta")
    elif prev_qual is not None and curr_qual is not None and curr_qual.get("scored_at"):
        old_score = prev_qual.get("score")
        new_score = curr_qual.get("score")
        old_cls = prev_qual.get("classification") or "Unscored"
        new_cls = curr_qual.get("classification") or "Unscored"
        old_route = prev_qual.get("routing_decision") or "Unscored"
        new_route = curr_qual.get("routing_decision") or "Unscored"
        delta = (new_score - old_score) if (new_score is not None and old_score is not None) else None
    else:
        return

    st.markdown("#### Score & Routing Progression (Previous vs Updated)")
    m1, m2, m3 = st.columns(3)
    m1.metric(
        "Updated Lead Score",
        f"{new_score}/100" if new_score is not None else "—",
        delta=(
            f"{delta:+d} (was {old_score}/100)"
            if delta is not None and old_score is not None
            else (f"Previous: {old_score}" if old_score is not None else None)
        ),
    )
    m2.metric("Classification", new_cls, delta=f"Was: {old_cls}" if old_cls != new_cls else "Unchanged")
    m3.metric("Routing", new_route, delta=f"Was: {old_route}" if old_route != new_route else "Unchanged")


def _render_clarification_workflow(client: PrewiseAPIClient, history: dict[str, Any]) -> None:
    """Render Gemini clarifying questions, approval gate, simulated reply, and score progression."""
    lead = history["lead"]
    lead_id = lead["id"]
    latest_qual = history.get("latest_qualification")
    qualifications = history.get("qualifications") or []
    is_opted_out = bool(lead.get("is_opted_out"))

    _render_score_comparison(qualifications, lead_id)

    if not latest_qual:
        return

    questions = latest_qual.get("clarifying_questions") or []
    clar_status = latest_qual.get("clarification_status") or "not_needed"
    if not questions and clar_status == "not_needed":
        return

    qual_id = latest_qual["id"]
    st.markdown("#### AI Clarification Workflow")
    missing_crit = latest_qual.get("missing_critical_fields") or []
    st.caption(
        f"Clarification status: `{clar_status}` | "
        f"Missing critical fields: `{', '.join(missing_crit) if missing_crit else 'None'}`"
    )

    if questions:
        st.markdown("**Clarifying Questions Generated by Gemini:**")
        for idx, question in enumerate(questions, start=1):
            st.markdown(f"{idx}. {question}")

    review_status = lead.get("review_status")
    handover_cat = lead.get("handover_category")
    clar_safety_blocked = bool(
        is_opted_out
        or review_status == "resolved_manually"
        or (
            bool(lead.get("requires_human_review"))
            and handover_cat in _SENSITIVE_CLARIFICATION_BLOCKS
            and review_status != "cleared"
        )
    )
    if is_opted_out:
        st.warning("Lead has opted out. Clarification outreach and requalification are blocked.")
    elif clar_safety_blocked:
        st.warning(
            f"Clarification outreach is blocked under safety/human-review restriction "
            f"(`{review_status}` / `{handover_cat}`) until cleared by a reviewer."
        )

    if questions and clar_status in ("pending_clarification", "approved"):
        if clar_status == "pending_clarification":
            approved_chk = st.checkbox(
                "Approve sending these clarification questions via simulated outreach",
                key=f"clar_approve_chk_{lead_id}_{qual_id}",
                disabled=clar_safety_blocked,
            )
            btn_label = "Approve & Send Simulated Clarification"
            can_send = approved_chk and not clar_safety_blocked
        else:
            st.info("Clarification questions approved. Ready to send via simulated outreach.")
            can_send = not clar_safety_blocked
            btn_label = "Send Simulated Clarification"

        if st.button(
            btn_label,
            key=f"clar_send_btn_{lead_id}_{qual_id}",
            disabled=not can_send,
        ):
            try:
                if clar_status == "pending_clarification":
                    client.approve_clarification(lead_id)
                client.send_simulated_clarification(lead_id)
                st.session_state[f"_clar_sent_notice_{lead_id}"] = (
                    "Simulated clarification recorded in Follow-Up History (no real customer message sent)."
                )
                st.rerun()
            except BackendAPIError as exc:
                st.error(f"Clarification send failed: {exc}")

    sent_notice = st.session_state.pop(f"_clar_sent_notice_{lead_id}", None)
    if sent_notice:
        st.success(sent_notice)
    elif clar_status == "simulated_sent":
        st.info("Simulated clarification sent (no real outbound message sent). Awaiting simulated customer reply.")

    if questions and clar_status in ("approved", "simulated_sent"):
        st.markdown("**Simulate Customer Reply**")
        if st.session_state.pop(f"_reset_clar_reply_{lead_id}", False):
            st.session_state[f"clar_reply_msg_{lead_id}_{qual_id}"] = ""
            st.session_state[f"clar_reply_phone_{lead_id}_{qual_id}"] = ""
            st.session_state[f"clar_reply_company_{lead_id}_{qual_id}"] = ""
            st.session_state[f"clar_reply_location_{lead_id}_{qual_id}"] = ""

        reply_msg = st.text_area(
            "Customer Response",
            key=f"clar_reply_msg_{lead_id}_{qual_id}",
            placeholder="Enter customer's reply (e.g., budget, timeline, decision authority)...",
            disabled=is_opted_out,
        )
        rc1, rc2, rc3 = st.columns(3)
        with rc1:
            reply_phone = st.text_input("Phone (if provided)", key=f"clar_reply_phone_{lead_id}_{qual_id}", disabled=is_opted_out)
        with rc2:
            reply_company = st.text_input("Company (if provided)", key=f"clar_reply_company_{lead_id}_{qual_id}", disabled=is_opted_out)
        with rc3:
            reply_location = st.text_input("Location (if provided)", key=f"clar_reply_location_{lead_id}_{qual_id}", disabled=is_opted_out)

        if st.button(
            "Submit Customer Response & Requalify",
            key=f"clar_reply_btn_{lead_id}_{qual_id}",
            disabled=is_opted_out,
            type="primary",
        ):
            cleaned_reply = _clean_optional_text(reply_msg)
            if not cleaned_reply:
                st.warning("Please enter a simulated customer response before submitting.")
            else:
                with st.spinner("Updating context, running Gemini requalification, and recalculating score..."):
                    try:
                        resp = client.submit_clarification_response(
                            lead_id,
                            {
                                "customer_response": cleaned_reply,
                                "phone": _clean_optional_text(reply_phone),
                                "company": _clean_optional_text(reply_company),
                                "location": _clean_optional_text(reply_location),
                            },
                        )
                        st.session_state[f"_clar_score_diff_{lead_id}"] = resp
                        st.session_state[f"_reset_clar_reply_{lead_id}"] = True
                        st.rerun()
                    except BackendAPIError as exc:
                        st.error(f"Clarification requalification failed: {exc}")


def _render_leads_tab(client: PrewiseAPIClient) -> None:
    st.subheader("Lead Directory & Detail Explorer")
    f1, f2 = st.columns(2)
    with f1:
        selected_source = st.selectbox("Filter by Source", SOURCE_OPTIONS)
    with f2:
        selected_status = st.selectbox("Filter by Status", STATUS_OPTIONS)

    try:
        filtered_entries = client.list_leads_with_qualifications(
            source=None if selected_source == "All" else selected_source,
            status=None if selected_status == "All" else selected_status,
        )
    except BackendAPIError as exc:
        st.error(f"Could not load leads: {exc}")
        return

    if not filtered_entries:
        st.info("No leads match the selected source and status filters.")
        return

    st.dataframe(
        _build_leads_table_rows(filtered_entries),
        width="stretch",
        hide_index=True,
    )

    label_to_id = {_lead_label(entry): entry["lead"]["id"] for entry in filtered_entries}
    selected_label = st.selectbox("Select a Lead to Inspect", list(label_to_id.keys()))
    selected_id = label_to_id[selected_label]

    try:
        history = client.get_lead_history(selected_id)
    except BackendAPIError as exc:
        st.error(f"Could not load lead history: {exc}")
        return

    lead = history["lead"]
    norm = history["normalized_lead"]
    latest_qual = history.get("latest_qualification")

    st.divider()
    st.markdown(f"### Lead #{lead['id']} — {norm.get('name') or norm.get('username') or 'Unnamed Prospect'}")

    d1, d2 = st.columns(2)
    with d1:
        st.markdown("**Profile & Normalized Lead Details**")
        st.json(
            {
                "source": norm["source"],
                "channel": norm["channel"],
                "status": norm["status"],
                "name": norm["name"],
                "email": norm["email"],
                "phone": norm["phone"],
                "company": norm["company"],
                "location": norm["location"],
                "username": norm["username"],
                "is_opted_out": lead.get("is_opted_out"),
                "requires_human_review": lead.get("requires_human_review"),
                "review_status": lead.get("review_status"),
            }
        )

    with d2:
        st.markdown("**Qualification & Scoring**")
        if not latest_qual:
            st.info("This lead has not been qualified yet.")
        else:
            st.json(
                {
                    "qualification_status": latest_qual["status"],
                    "requirement": latest_qual["requirement"],
                    "budget": latest_qual["budget"],
                    "timeline": latest_qual["timeline"],
                    "decision_authority": latest_qual["decision_authority"],
                    "summary": latest_qual["summary"],
                    "clarifying_questions": latest_qual["clarifying_questions"],
                    "score": latest_qual.get("score"),
                    "classification": latest_qual.get("classification"),
                    "confidence": latest_qual.get("confidence"),
                    "routing_decision": latest_qual.get("routing_decision"),
                    "scoring_explanation": latest_qual.get("scoring_explanation"),
                }
            )

    _render_lead_actions(client, history)
    _render_clarification_workflow(client, history)

    c_ev, c_fu = st.columns(2)
    with c_ev:
        st.markdown("#### Conversation / Capture History")
        events = history.get("events") or []
        if not events:
            st.info("No captured events recorded.")
        else:
            for evt in events:
                with st.expander(
                    f"[{evt['source']} / {evt['event_type']}] {evt['received_at']}",
                    expanded=True,
                ):
                    st.write(evt.get("message_text") or "_No message text (form submission)_")
                    if evt.get("event_metadata"):
                        st.caption(f"Metadata: {evt['event_metadata']}")

    with c_fu:
        st.markdown("#### Follow-Up History")
        follow_ups = history.get("follow_ups") or []
        if not follow_ups:
            st.info("No follow-ups generated for this lead yet.")
        else:
            for fu in follow_ups:
                with st.expander(
                    f"{fu['action_type']} ({fu['delivery_status']}) — {fu['created_at']}",
                    expanded=True,
                ):
                    if fu.get("subject"):
                        st.markdown(f"**Subject:** {fu['subject']}")
                    st.write(fu.get("message_body") or "_Parked without sending a message._")
                    if fu.get("meeting_platform"):
                        st.caption(
                            f"Meeting: {fu['meeting_platform']} | "
                            f"Booking status: {fu['booking_status']} | Confirmed: {fu['booking_confirmed']}"
                        )

    st.markdown("#### Qualification History")
    qual_history = history.get("qualifications") or []
    if not qual_history:
        st.info("No qualification runs recorded yet.")
    else:
        for idx, q in enumerate(qual_history, start=1):
            with st.expander(
                f"Qualification #{idx} — {q['status']} | {q.get('classification') or 'Unscored'} "
                f"({q.get('score') if q.get('score') is not None else '—'}/100) | {q['created_at']}",
                expanded=(idx == len(qual_history)),
            ):
                st.json(
                    {
                        "clarification_status": q.get("clarification_status"),
                        "requirement": q.get("requirement"),
                        "budget": q.get("budget"),
                        "timeline": q.get("timeline"),
                        "decision_authority": q.get("decision_authority"),
                        "missing_critical_fields": q.get("missing_critical_fields"),
                        "clarifying_questions": q.get("clarifying_questions"),
                        "score": q.get("score"),
                        "classification": q.get("classification"),
                        "routing_decision": q.get("routing_decision"),
                    }
                )


def _render_reviews_tab(
    client: PrewiseAPIClient,
    pending_reviews: list[dict[str, Any]],
) -> None:
    st.subheader("Human Review Queue")
    if not pending_reviews:
        st.success("No leads are currently pending human review.")
    else:
        review_rows = [
            {
                "Lead ID": item["lead_id"],
                "Priority": item.get("handover_priority") or "normal",
                "Category": item.get("handover_category") or "—",
                "Review Status": item.get("review_status"),
                "Reviewer": item.get("assigned_reviewer") or "Unassigned",
                "Contact": item.get("full_name") or item.get("email") or item.get("username") or "—",
                "Reason": item.get("handover_reason") or "—",
                "Handover At": item.get("handover_at"),
            }
            for item in pending_reviews
        ]
        st.dataframe(review_rows, width="stretch", hide_index=True)

        review_options = {
            f"#{item['lead_id']} [{(item.get('handover_priority') or 'normal').upper()}] "
            f"{item.get('handover_category') or 'review'} — {item.get('review_status')}": item[
                "lead_id"
            ]
            for item in pending_reviews
        }
        chosen_key = st.selectbox("Select Pending Review", list(review_options.keys()))
        chosen_lead_id = review_options[chosen_key]

        try:
            history = client.get_lead_history(chosen_lead_id)
            st.info(f"Latest Message: {history['lead'].get('latest_message') or '—'}")
        except BackendAPIError as exc:
            st.error(str(exc))

        col_assign, col_decide = st.columns(2)
        with col_assign:
            st.markdown("#### Assign Reviewer")
            reviewer_name = st.text_input("Reviewer Name", key=f"rev_assign_{chosen_lead_id}")
            if st.button("Assign Reviewer", key=f"rev_assign_btn_{chosen_lead_id}"):
                if not reviewer_name.strip():
                    st.warning("Please enter a reviewer name.")
                else:
                    try:
                        res = client.assign_reviewer(
                            chosen_lead_id,
                            reviewer=reviewer_name.strip(),
                        )
                        st.success(f"Assigned to {res['assigned_reviewer']} ({res['review_status']}).")
                        st.rerun()
                    except BackendAPIError as exc:
                        st.error(str(exc))

        with col_decide:
            st.markdown("#### Update Review Decision")
            new_status = st.selectbox(
                "Review Status",
                ["cleared", "resolved_manually", "in_review", "escalated", "pending_review"],
                key=f"rev_status_{chosen_lead_id}",
            )
            outcome_text = st.text_area(
                "Review Outcome / Notes",
                key=f"rev_outcome_{chosen_lead_id}",
            )
            if st.button("Save Review Decision", key=f"rev_save_btn_{chosen_lead_id}"):
                try:
                    res = client.update_review(
                        chosen_lead_id,
                        review_status=new_status,
                        review_outcome=outcome_text.strip() or None,
                    )
                    st.success(f"Review updated to `{res['review_status']}`.")
                    st.rerun()
                except BackendAPIError as exc:
                    st.error(str(exc))

    with st.expander("View Completed / Historical Reviews"):
        try:
            all_reviews = client.list_all_reviews()
            completed = [
                r
                for r in all_reviews
                if r.get("review_status") in ("cleared", "resolved_manually")
            ]
            if not completed:
                st.info("No completed reviews yet.")
            else:
                st.dataframe(completed, width="stretch", hide_index=True)
        except BackendAPIError as exc:
            st.error(str(exc))


_WEB_SIM_KEYS = (
    "sim_web_full_name",
    "sim_web_email",
    "sim_web_phone",
    "sim_web_company",
    "sim_web_location",
    "sim_web_service_interest",
    "sim_web_message",
)
_IG_SIM_KEYS = (
    "sim_ig_user_id",
    "sim_ig_username",
    "sim_ig_full_name",
    "sim_ig_email",
    "sim_ig_message",
)


def _clean_optional_text(value: str | None) -> str | None:
    if value is None:
        return None
    stripped = value.strip()
    return stripped if stripped else None


def _render_simulator_tab(client: PrewiseAPIClient) -> None:
    st.subheader("Lead Capture Simulator")
    st.caption("Simulate incoming Website forms and Instagram events directly against FastAPI.")

    if st.session_state.pop("_reset_sim_web", False):
        for key in _WEB_SIM_KEYS:
            st.session_state[key] = ""

    if st.session_state.pop("_reset_sim_ig", False):
        for key in _IG_SIM_KEYS:
            st.session_state[key] = ""

    c_web, c_ig = st.columns(2)
    with c_web:
        st.markdown("#### Website Enquiry Form")
        with st.form("sim_website_form", clear_on_submit=True):
            w_name = st.text_input("Full Name", key="sim_web_full_name")
            w_email = st.text_input("Email", key="sim_web_email")
            w_phone = st.text_input("Phone", key="sim_web_phone")
            w_company = st.text_input("Company", key="sim_web_company")
            w_location = st.text_input("Location", key="sim_web_location")
            w_interest = st.text_input("Service Interest", key="sim_web_service_interest")
            w_message = st.text_area("Enquiry Message", key="sim_web_message")
            if st.form_submit_button("Submit Website Enquiry"):
                try:
                    res = client.submit_website_enquiry(
                        {
                            "full_name": _clean_optional_text(w_name),
                            "email": _clean_optional_text(w_email),
                            "phone": _clean_optional_text(w_phone),
                            "company": _clean_optional_text(w_company),
                            "location": _clean_optional_text(w_location),
                            "service_interest": _clean_optional_text(w_interest),
                            "message": _clean_optional_text(w_message),
                        }
                    )
                    st.session_state["_sim_web_last_result"] = res["result"]
                    st.session_state["_reset_sim_web"] = True
                    st.rerun()
                except BackendAPIError as exc:
                    st.error(f"Submission failed: {exc}")

        last_web = st.session_state.get("_sim_web_last_result")
        if last_web is not None:
            st.success(f"Captured Website Lead #{last_web['lead_id']}")
            st.json(last_web["normalized_lead"])

    with c_ig:
        st.markdown("#### Instagram Webhook Event")
        with st.form("sim_instagram_form", clear_on_submit=True):
            ig_type = st.selectbox("Event Type", ["dm", "comment", "lead_form"], key="sim_ig_event_type")
            ig_user_id = st.text_input("IG User ID", key="sim_ig_user_id")
            ig_username = st.text_input("IG Username", key="sim_ig_username")
            ig_name = st.text_input("Full Name (optional)", key="sim_ig_full_name")
            ig_email = st.text_input("Email (optional)", key="sim_ig_email")
            ig_message = st.text_area("Message / Comment", key="sim_ig_message")
            if st.form_submit_button("Send Instagram Webhook"):
                try:
                    res = client.submit_instagram_webhook(
                        {
                            "event_type": ig_type,
                            "sender": {
                                "ig_user_id": _clean_optional_text(ig_user_id),
                                "username": _clean_optional_text(ig_username),
                                "full_name": _clean_optional_text(ig_name),
                                "email": _clean_optional_text(ig_email),
                            },
                            "message": _clean_optional_text(ig_message),
                        }
                    )
                    st.session_state["_sim_ig_last_result"] = res["results"][0]
                    st.session_state["_reset_sim_ig"] = True
                    st.rerun()
                except BackendAPIError as exc:
                    st.error(f"Webhook failed: {exc}")

        last_ig = st.session_state.get("_sim_ig_last_result")
        if last_ig is not None:
            st.success(f"Captured Instagram Lead #{last_ig['lead_id']}")
            st.json(last_ig["normalized_lead"])


def main() -> None:
    """Render the Streamlit dashboard."""
    st.set_page_config(
        page_title="Prewise Lead Automation",
        page_icon="🤖",
        layout="wide",
    )

    client = get_api_client()
    _render_sidebar(client)

    st.title("Prewise — Agentic AI Lead Automation Dashboard")
    st.caption("Unified CRM, AI Qualification, Scoring, Automated Follow-Ups & Human Handover")

    try:
        all_entries = client.list_leads_with_qualifications()
        pending_reviews = client.list_pending_reviews()
        recent_follow_ups = client.list_follow_ups(limit=20)
    except BackendAPIError as exc:
        st.error(
            f"Unable to load dashboard data from FastAPI ({client.base_url}): {exc}\n\n"
            "Start the backend with: `.\\.venv\\Scripts\\python.exe -m uvicorn backend.main:app --reload`"
        )
        return

    _render_kpis(all_entries, pending_reviews)
    st.divider()

    tab_overview, tab_leads, tab_reviews, tab_sim = st.tabs(
        [
            "Overview & Activity",
            "Leads & Details",
            f"Human Reviews ({len(pending_reviews)})",
            "Capture Simulator",
        ]
    )

    with tab_overview:
        _render_overview_tab(all_entries, recent_follow_ups)

    with tab_leads:
        _render_leads_tab(client)

    with tab_reviews:
        _render_reviews_tab(client, pending_reviews)

    with tab_sim:
        _render_simulator_tab(client)


if __name__ == "__main__":
    main()
