"""Consent is scoped to the rendered proposal. Only a submit click can dispatch."""

import sqlite3

import streamlit as st

from targetforge_x.network.models import NetworkBudget
from targetforge_x.network.storage import NetworkStore
from targetforge_x.providers.base import ProviderError


def receipt_summary(bundle):
    snapshot = bundle.snapshot
    receipt = snapshot.pilot
    if receipt is None:
        return
    budget = NetworkBudget.for_response(bundle)
    st.subheader("xfetch · IDs only")
    st.caption(
        f"{snapshot.scope[0][1].title()} · Subject ID {snapshot.subject_id} · "
        f"Retrieved {snapshot.finished_at.isoformat()}"
    )
    st.code(receipt.source_url, language=None)
    st.json(
        {
            "HTTP": receipt.http_status,
            "outcome": receipt.outcome,
            "request_id": receipt.request_id,
            "recorded_charge": budget.recorded_credits,
            "logical_operations": budget.logical_operations,
            "http_attempts": budget.http_attempts,
            "pages_received": budget.pages,
            "historical_remaining": receipt.remaining,
            "approved_maximum": receipt.max_charge,
            "evidence_id": bundle.pages[0].evidence.evidence_id,
        }
    )
    if receipt.outcome != "accepted":
        st.error("Response retained for review. Graph and membership counts withheld.")
    else:
        st.caption(
            f"{len(bundle.observations)} unique IDs on this page. One page cannot establish "
            "the total, follow dates, a reciprocal relationship or an affiliation."
        )


def pilot_panel(app, iid, direction):
    st.subheader(f"Live {direction.title()} · May spend credits")
    st.caption(
        "Stored snapshots and local imports use 0 API credits. One target, one direction, one page. "
        "No retries, expansion, automatic top-ups or balance requests."
    )
    if not iid:
        st.warning("BLOCKED · Select an investigation with a verified public xfetch profile.")
        return
    limit = st.number_input("Requested IDs", 1, 25, 25, key="pilot_ids")
    plan = app.network_preflight(iid, direction, limit)
    last = app.credit_ledger().get("last_observation") or {}
    historical = last.get("credits_remaining")
    st.text(f"@{plan.username} · Account ID {plan.subject or 'unverified'} · {iid}")
    if plan.url:
        st.code("GET " + plan.url, language=None)
    st.caption(
        "xfetch-api-v1 · "
        + ("Credential configured" if plan.provider_ready else "Unavailable")
        + " · No connectivity check performed"
    )
    maximum = plan.budget.maximum_possible_charge
    cols = st.columns(3)
    cols[0].metric(
        "Allowed HTTP attempts", 0 if plan.blockers else 1, help="Pilot ceiling is one HTTP attempt."
    )
    cols[1].metric("Maximum credits", maximum if maximum is not None else "Unverified")
    cols[2].metric(
        "Historical balance",
        historical if historical is not None else "Unknown",
        help="Last verified profile or timeline balance. Never refreshed here.",
    )
    st.caption(
        "Published rate · 1 base credit plus 1 per 50 IDs. Estimate for 1–25 returned IDs · 2 credits. "
        "A historical balance does not enforce a spending ceiling."
    )
    if plan.blockers:
        st.error("BLOCKED · No live request permitted")
        for reason in plan.blockers:
            st.text("• " + reason)
    else:
        st.success("Scoped permission and cost review verified. Separate analyst approval required.")
        st.text(f"Review {plan.review.reference} · valid until {plan.review.expires_at.isoformat()}")

    if plan.subject:
        store = NetworkStore(app.repository)
        attempt = store.attempt(plan.subject, direction)
        if attempt and attempt["investigation_id"] == iid:
            st.caption(f"Previous attempt · {attempt['state']} · {attempt['started_at']}")
            if attempt["snapshot_id"]:
                try:
                    receipt_summary(store.load(iid, attempt["snapshot_id"]))
                except (KeyError, TypeError, ValueError):
                    st.error("Network evidence verification failed. Results withheld.")

    # Changing the investigation, direction, limit, profile evidence or review
    # drops consent even if the analyst then returns to an earlier setting.
    if st.session_state.get("pilot_scope") != plan.fingerprint:
        st.session_state.pop("pilot_consent", None)
        st.session_state.pilot_scope = plan.fingerprint
    approved = st.checkbox(
        "I approve this exact request and its verified maximum charge.",
        disabled=bool(plan.blockers),
        key="pilot_consent",
    )
    submitted = st.button(
        "Collect one page · May spend credits",
        disabled=bool(plan.blockers) or not approved,
        key="pilot_submit",
    )
    if submitted and approved and not plan.blockers:
        try:
            result = app.collect_network(iid, direction, limit, approval=plan.fingerprint)
        except (ProviderError, ValueError, KeyError, sqlite3.Error):
            st.error("Request blocked or interrupted. Review the attempt record. No retry was made.")
            return
        receipt_summary(result)
        st.caption("Select Stored investigation to review the verified snapshot.")
