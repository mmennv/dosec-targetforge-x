"""Explicit companion approval. Rendering and inspecting results never trigger a child."""

import sqlite3

import streamlit as st

from targetforge_x.imports import companion
from targetforge_x.network.evidence import digest

from .local_import import _overview


def panel(store):
    st.subheader("Public page · Local x-cli companion")
    st.caption(
        "One approved public page · 12 seconds · 5 MiB output · 0 xfetch credits. "
        "No sessions, follow lists, redirects, retries or media downloads."
    )
    handle = st.text_input("Public handle", key="xc_handle").strip().removeprefix("@")
    subject = st.text_input("Expected numeric account ID", key="xc_subject").strip()
    op = st.selectbox("Operation", ["profile", "timeline", "media"], key="xc_operation")
    limit = 1 if op == "profile" else st.number_input("Maximum posts", 1, 10, 5, key="xc_limit")
    if op == "media":
        st.caption("Media metadata includes its source post. Standalone downloads are disabled.")
    if st.session_state.get("xc_saved"):
        try:
            result = store.load(*st.session_state.xc_saved)
        except (ValueError, KeyError):
            st.error("Saved evidence failed verification.")
        else:
            with st.expander("Last saved companion result", expanded=True):
                _overview(result.report)
                st.json(
                    {k: result.report[k] for k in ("profile", "posts", "media", "evidence")},
                    expanded=False,
                )
                st.caption("Also available in Profile & Posts → Local imports.")
    token = None
    try:
        scope = companion.Scope(
            handle=handle.lower() if handle.isascii() else "", subject=subject, operation=op, limit=limit
        )
    except ValueError:
        st.info("Enter one public handle and its known numeric ID to preview. No lookup is performed.")
    else:
        st.code("x " + " ".join(scope.arguments()), language=None)
        st.caption(f"Proposed page · https://x.com/{scope.handle} · Account ID {scope.subject}")
        try:
            review = companion.preflight(store, scope)
        except ValueError as exc:
            st.warning("BLOCKED · " + str(exc))
        else:
            st.text(f"Review {review.reference} · expires {review.expires_at.isoformat()}")
            st.code("Binary SHA-256 " + review.binary_sha256, language=None)
            token = digest(review.model_dump(mode="json"))
    if st.session_state.get("xc_token") != token:
        st.session_state.pop("xc_permit", None)
        st.session_state.xc_token = token
    permitted = st.checkbox(
        "I confirm permission to read this public page and retain this exact output.",
        key="xc_permit",
        disabled=not token,
    )
    if (
        st.button("Run once and save evidence", key="xc_run", disabled=not token or not permitted)
        and token
        and permitted
    ):
        try:
            batch = companion.collect(store, scope, approval=token)
        except companion.LookupFailure as exc:
            st.error(str(exc))
            return
        except (ValueError, OSError, sqlite3.Error):
            st.error(
                "Run blocked, interrupted or output unusable. Check stored snapshots. No retry attempted."
            )
            return
        st.session_state.xc_saved = (batch.report["investigation_id"], batch.report["snapshot_id"])
        st.rerun()
