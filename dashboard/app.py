"""DoSec TargetForge — Unified X OSINT Dashboard (Streamlit).

Nine pages over the same local SQLite/evidence model used by the CLI and
FastAPI service:

A. Overview          B. New Investigation   C. Investigation Details
D. Profile & Posts   E. Relationship Graph  F. Content Intelligence
G. Findings & Exposure H. Evidence & Provenance I. Reports & Export

Read paths never contact a provider. Only the deliberate form submission on
"New Investigation" can start live collection, and it is protected by a local
idempotency key plus cooldown/budget guards in the collection service.
Reopening an existing investigation is always local and spends no credits.
"""

from __future__ import annotations

import html
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

import altair as alt
import pandas as pd
import streamlit as st

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DASHBOARD_DIR = Path(__file__).resolve().parent
for _path in (PROJECT_ROOT, DASHBOARD_DIR):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

from components.graph_view import render_relationship_graph  # noqa: E402
from targetforge_x.application import Application  # noqa: E402
from targetforge_x.collection.normalizer import validate_limit, validate_username  # noqa: E402
from targetforge_x.collection.service import LiveGuardError  # noqa: E402
from targetforge_x.config import APP_VERSION, SCHEMA_VERSION, get_settings  # noqa: E402
from targetforge_x.evidence import EvidenceIntegrityError  # noqa: E402

PAGES = [
    "Overview",
    "New Investigation",
    "Investigation Details",
    "Profile & Posts",
    "Relationship Graph",
    "Content Intelligence",
    "Findings & Exposure",
    "Evidence & Provenance",
    "Reports & Export",
]

STATUS_META: dict[str, tuple[str, str, str]] = {
    "FULL_LIVE_SUCCESS": ("success", "Live collection complete", "FULL_LIVE_SUCCESS"),
    "PARTIAL_LIVE_SUCCESS": ("warning", "Partial live collection", "PARTIAL_LIVE_SUCCESS"),
    "BLOCKED": ("danger", "Blocked — no live request permitted", "BLOCKED"),
    "FAILED": ("danger", "Collection failed", "FAILED"),
    "EVIDENCE_INTEGRITY_FAILED": ("danger", "Evidence integrity failed", "EVIDENCE_INTEGRITY_FAILED"),
    "NO_LIVE_DATA": ("neutral", "No live data", "NO_LIVE_DATA"),
    "RUNNING": ("info", "Run in progress", "RUNNING"),
    "VERIFIED": ("success", "Verified", "VERIFIED"),
    "FAILED_VERIFY": ("danger", "Verification failed", "FAILED"),
    "NOT_APPLICABLE_NO_EVIDENCE": ("neutral", "Not applicable — no evidence", "NOT_APPLICABLE_NO_EVIDENCE"),
    "FAILED_INTEGRITY": ("danger", "Integrity check failed", "FAILED"),
}

_CSS = """
<style>
  :root {
    --tf-ink: #0f172a;
    --tf-muted: #64748b;
    --tf-border: #e2e8f0;
    --tf-card: #ffffff;
    --tf-bg: #f6f8fb;
    --tf-accent: #1d4ed8;
  }
  .stApp { background: var(--tf-bg); }
  .block-container { padding-top: 1.6rem; padding-bottom: 3rem; max-width: 1420px; }
  h1, h2, h3 { letter-spacing: -0.01em; }
  .tf-hero {
    padding: 1.15rem 1.35rem; border: 1px solid var(--tf-border); border-radius: 14px;
    background: linear-gradient(135deg, #ffffff 0%, #eef4ff 100%); margin-bottom: 1rem;
  }
  .tf-hero h1 { margin: 0 0 .25rem 0; font-size: 1.65rem; line-height: 1.2; color: var(--tf-ink); }
  .tf-hero p { margin: 0; color: var(--tf-muted); font-size: .95rem; line-height: 1.5; }
  .tf-card {
    border: 1px solid var(--tf-border); border-radius: 12px; background: var(--tf-card);
    padding: 1rem 1.1rem; margin-bottom: .75rem;
  }
  .tf-card h3 { margin: 0 0 .35rem 0; font-size: 1rem; }
  .tf-muted { color: var(--tf-muted); font-size: .85rem; line-height: 1.5; }
  .tf-pill {
    display: inline-flex; align-items: center; gap: .35rem; padding: .2rem .62rem;
    border-radius: 999px; font-size: .76rem; font-weight: 700; letter-spacing: .02em;
    border: 1px solid transparent; line-height: 1.45; white-space: nowrap;
  }
  .tf-pill--success { background: #dcfce7; color: #14532d; border-color: #86efac; }
  .tf-pill--warning { background: #fef3c7; color: #78350f; border-color: #fcd34d; }
  .tf-pill--danger { background: #fee2e2; color: #7f1d1d; border-color: #fca5a5; }
  .tf-pill--info { background: #dbeafe; color: #1e3a8a; border-color: #93c5fd; }
  .tf-pill--neutral { background: #f1f5f9; color: #334155; border-color: #cbd5e1; }
  .tf-pill--purple { background: #ede9fe; color: #4c1d95; border-color: #c4b5fd; }
  .tf-metric-label { color: var(--tf-muted); font-size: .78rem; font-weight: 600; text-transform: uppercase; letter-spacing: .05em; }
  .tf-kv { display: grid; grid-template-columns: repeat(auto-fit, minmax(190px, 1fr)); gap: .65rem 1rem; margin: .4rem 0; }
  .tf-kv div b { display: block; font-size: .72rem; color: var(--tf-muted); text-transform: uppercase; letter-spacing: .04em; margin-bottom: .15rem; }
  .tf-kv div span { font-size: .88rem; color: var(--tf-ink); word-break: break-word; }
  .tf-code { font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: .78rem; }
  .tf-step { display: flex; gap: .6rem; align-items: flex-start; padding: .42rem 0; border-bottom: 1px dashed #e2e8f0; }
  .tf-step:last-child { border-bottom: 0; }
  .tf-step .tf-step-label { font-weight: 650; color: var(--tf-ink); font-size: .88rem; }
  .tf-step .tf-step-detail { color: var(--tf-muted); font-size: .8rem; }
  section[data-testid="stSidebar"] { border-right: 1px solid var(--tf-border); }
  div[data-testid="stMetric"] { background: transparent; }
  div[data-testid="stMetricValue"] { font-size: 1.45rem; color: var(--tf-ink); }
  .stButton button, .stDownloadButton button { border-radius: 9px; font-weight: 600; }
  @media (max-width: 760px) {
    .block-container { padding: 1rem .75rem 2rem .75rem; }
    .tf-hero { padding: .9rem 1rem; }
    .tf-hero h1 { font-size: 1.35rem; }
  }
</style>
"""


# ---------------------------------------------------------------------------
# Small helpers (pure, reusable in tests)
# ---------------------------------------------------------------------------
def _esc(value: Any) -> str:
    return html.escape("" if value is None else str(value))


def status_pill(status: str, *, label: Optional[str] = None, tone: Optional[str] = None) -> str:
    """Accessible, color-coded status badge. Text is always present."""

    meta = STATUS_META.get(status)
    if meta:
        default_tone, default_label, accessible = meta
    else:
        default_tone, default_label, accessible = "neutral", status.replace("_", " ").title(), status
    chosen_tone = tone or default_tone
    text = label or default_label
    return (
        f'<span class="tf-pill tf-pill--{_esc(chosen_tone)}" role="status" '
        f'aria-label="{_esc(accessible)}">{_esc(text)}</span>'
    )


def finding_pill(classification: str) -> str:
    tone = {
        "OBSERVATION": "info",
        "POTENTIAL_EXPOSURE": "warning",
        "CONFIRMED_FINDING": "success",
    }.get(classification, "neutral")
    return (
        f'<span class="tf-pill tf-pill--{tone}" role="status" '
        f'aria-label="{_esc(classification)}">{_esc(classification)}</span>'
    )


def format_timestamp(value: Any) -> str:
    if not value:
        return "—"
    text = str(value)
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    except ValueError:
        return text


def display_value(value: Any) -> str:
    if value is None:
        return "—"
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


def format_bytes(value: Any) -> str:
    try:
        size = int(value)
    except (TypeError, ValueError):
        return "—"
    if size < 1024:
        return f"{size} B"
    if size < 1024 * 1024:
        return f"{size / 1024:.1f} KB"
    return f"{size / (1024 * 1024):.2f} MB"


def artifact_mime(fmt: str) -> str:
    return {
        "json": "application/json",
        "pdf": "application/pdf",
        "csv_zip": "application/zip",
        "bundle_zip": "application/zip",
        "zip": "application/zip",
        "csv": "text/csv",
        "txt": "text/plain",
    }.get(fmt, "application/octet-stream")


def artifact_kind_label(fmt: str) -> str:
    return {
        "json": "JSON report",
        "pdf": "PDF report",
        "csv_zip": "CSV tables (ZIP)",
        "bundle_zip": "Evidence bundle (ZIP)",
        "bundle": "Evidence bundle",
        "csv": "CSV table",
        "txt": "Text",
    }.get(fmt, fmt.upper())


def _page_header(title: str, subtitle: str) -> None:
    st.markdown(
        f'<div class="tf-hero"><h1>{_esc(title)}</h1><p>{_esc(subtitle)}</p></div>',
        unsafe_allow_html=True,
    )


def _metric_row(items: list[tuple[str, Any, Optional[str]]]) -> None:
    columns = st.columns(len(items))
    for column, (label, value, help_text) in zip(columns, items):
        with column:
            with st.container(border=True):
                st.metric(label, value, help=help_text)


def _dataframe(rows: list[dict[str, Any]], *, columns: Optional[list[str]] = None,
               empty_note: Optional[str] = None, height: Optional[int] = None) -> None:
    if not rows:
        if empty_note:
            st.info(empty_note)
        return
    frame = pd.DataFrame(rows)
    if columns:
        frame = frame[[col for col in columns if col in frame.columns]]
    kwargs: dict[str, Any] = {"hide_index": True, "width": "stretch"}
    if height is not None:
        kwargs["height"] = height
    st.dataframe(frame, **kwargs)


def _report_banner(report: dict[str, Any]) -> None:
    status = report.get("report_status") or "UNKNOWN"
    pill = status_pill(status)
    latest_run = (report.get("collection") or {}).get("latest_run") or {}
    message = latest_run.get("error_message") or ""
    st.markdown(pill, unsafe_allow_html=True)
    if status == "FULL_LIVE_SUCCESS":
        st.success("Full live collection for the permitted scope; retained evidence passed integrity checks.", icon="✅")
    elif status == "PARTIAL_LIVE_SUCCESS":
        st.warning(
            "Partial live collection: only part of the requested dataset was retained. See coverage and limitations.",
            icon="⚠️",
        )
    elif status == "BLOCKED":
        st.warning("Live collection is blocked; no provider request was permitted and no records were fabricated.", icon="⛔")
    elif status == "EVIDENCE_INTEGRITY_FAILED":
        st.error(
            "Evidence integrity verification failed. Derived graph, content and findings are withheld by the builder.",
            icon="🚨",
        )
    elif status == "FAILED":
        st.error(f"Collection failed: {message or 'see collection run details'}", icon="❌")
    else:
        st.info(f"Report status: {status}" + (f" — {message}" if message else ""), icon="ℹ️")
    if message and status not in {"FAILED", "BLOCKED"}:
        with st.expander("Latest collection message", expanded=False):
            st.write(message)


def _empty_page(message: str) -> None:
    st.info(message, icon="ℹ️")


# ---------------------------------------------------------------------------
# Application / state helpers
# ---------------------------------------------------------------------------
@st.cache_resource
def _application(data_dir: str, db_path: str, reports_dir: str) -> Application:
    return Application.build(data_dir=data_dir, db_path=db_path, reports_dir=reports_dir)


def _get_app() -> Application:
    settings = get_settings()
    return _application(str(settings.data_dir), str(settings.db_path), str(settings.reports_dir))


def _load_report(app: Application, investigation_id: Optional[str]) -> tuple[Optional[dict[str, Any]], Optional[str]]:
    if not investigation_id:
        return None, None
    try:
        return app.report(investigation_id), None
    except KeyError:
        return None, f"Investigation not found: {investigation_id}"
    except Exception as exc:  # pragma: no cover - defensive UI boundary
        return None, f"Could not read the selected investigation: {type(exc).__name__}: {exc}"


def _navigate(*, investigation_id: Optional[str] = None, page: Optional[str] = None) -> None:
    """Queue navigation before widgets are instantiated on the next rerun."""

    if investigation_id:
        st.session_state["_pending_select"] = investigation_id
    if page and page in PAGES:
        st.session_state["_pending_page"] = page
    st.rerun()


def _apply_pending_navigation() -> None:
    pending_page = st.session_state.pop("_pending_page", None)
    if pending_page in PAGES:
        st.session_state["page_selector"] = pending_page
    pending_select = st.session_state.pop("_pending_select", None)
    if pending_select:
        st.session_state["selected_investigation"] = pending_select
        st.session_state["investigation_selector"] = pending_select


def _inject_css() -> None:
    st.markdown(_CSS, unsafe_allow_html=True)


# ---------------------------------------------------------------------------
# Sidebar
# ---------------------------------------------------------------------------
def _render_sidebar(app: Application) -> tuple[Optional[str], str]:
    st.sidebar.markdown(
        '<div style="padding:.2rem 0 .6rem 0">'
        '<div style="font-size:1.15rem;font-weight:800;letter-spacing:-.01em">DoSec TargetForge</div>'
        f'<div class="tf-muted">X OSINT Module · v{_esc(APP_VERSION)} · <span class="tf-code">{_esc(SCHEMA_VERSION)}</span></div>'
        "</div>",
        unsafe_allow_html=True,
    )

    investigations = app.repository.list_investigations()
    ids = [inv.investigation_id for inv in investigations]
    labels = {
        inv.investigation_id: (
            f"@{inv.target_username} · {inv.status.value} · {inv.investigation_id[-6:]}"
        )
        for inv in investigations
    }
    if ids:
        stored = st.session_state.get("selected_investigation")
        if stored not in ids:
            stored = ids[0]
        st.session_state["selected_investigation"] = stored
        if st.session_state.get("investigation_selector") not in ids:
            st.session_state["investigation_selector"] = stored

        def _selection_changed() -> None:
            st.session_state["selected_investigation"] = st.session_state["investigation_selector"]

        selected = st.sidebar.selectbox(
            "Selected investigation",
            options=ids,
            key="investigation_selector",
            format_func=lambda value: labels.get(value, value),
            on_change=_selection_changed,
            help="The selection is stored in session state and persists across all pages and reruns.",
        )
        st.session_state["selected_investigation"] = selected
    else:
        selected = None
        st.session_state.pop("selected_investigation", None)
        st.session_state.pop("investigation_selector", None)
        st.sidebar.info("No investigations stored yet. Start from 'New Investigation'.")

    if "page_selector" not in st.session_state or st.session_state["page_selector"] not in PAGES:
        st.session_state["page_selector"] = "Overview" if selected else "New Investigation"

    page = st.sidebar.radio("Workspace", PAGES, key="page_selector")
    st.sidebar.divider()

    # Recorded credit snapshot (never refreshed online)
    ledger = app.credit_ledger()
    last = ledger.get("last_observation")
    st.sidebar.markdown("**Recorded credits**")
    if last:
        st.sidebar.metric("Last known remaining", last.get("credits_remaining"))
        st.sidebar.caption(
            f"Observed {format_timestamp(last.get('retrieved_at'))} · provider `{last.get('provider')}`"
        )
        if ledger.get("total_verified_charged") is not None:
            st.sidebar.caption(
                f"Verified historical consumption: **{ledger.get('total_verified_charged')}** credits "
                f"over {ledger.get('verified_request_count', 0)} request(s)."
            )
    else:
        st.sidebar.caption("No recorded credit observation in retained verified evidence.")
    st.sidebar.caption("Balance is read from retained evidence only — no network refresh.")

    st.sidebar.divider()
    st.sidebar.markdown("**Live provider health**")
    for health in app.router.health_matrix():
        tone = {
            "AVAILABLE": "success",
            "PARTIAL": "warning",
            "BLOCKED": "danger",
            "UNAVAILABLE": "danger",
        }.get(health.status.value, "neutral")
        st.sidebar.markdown(
            f'<div style="margin:.32rem 0">{status_pill(health.status.value, tone=tone)} '
            f'<span class="tf-code">{_esc(health.provider_id)}</span></div>',
            unsafe_allow_html=True,
        )
    st.sidebar.caption("Local storage · SQLite + retained evidence files")
    return selected, page


# ---------------------------------------------------------------------------
# A. Overview
# ---------------------------------------------------------------------------
def page_overview(app: Application, selected: Optional[str], report: Optional[dict[str, Any]]) -> None:
    _page_header(
        "Overview",
        "One workspace for the public-X workflow: scope, collect, verify evidence, analyse, inspect relationships, review findings and export reports.",
    )
    summaries = app.investigation_summaries()
    ledger = app.credit_ledger()
    if not summaries:
        _empty_page("No investigations are stored in SQLite yet. Open 'New Investigation' to define a scope.")
        return

    status_counts: dict[str, int] = {}
    for item in summaries:
        status_counts[item["report_status"]] = status_counts.get(item["report_status"], 0) + 1
    full_live = sum(1 for item in summaries if item["report_status"] == "FULL_LIVE_SUCCESS")
    verified = sum(1 for item in summaries if item.get("evidence_integrity") == "VERIFIED")
    last = ledger.get("last_observation")
    _metric_row(
        [
            ("Investigations", len(summaries), "Rows stored in SQLite"),
            ("Full live successes", full_live, "Status FULL_LIVE_SUCCESS"),
            ("Evidence-verified", verified, "Investigations whose retained evidence verifies"),
            (
                "Last known credits",
                last.get("credits_remaining") if last else "—",
                "From retained evidence; not refreshed online",
            ),
        ]
    )
    if last:
        st.caption(
            f"Credit observation recorded {format_timestamp(last.get('retrieved_at'))} from provider "
            f"`{last.get('provider')}` · verified historical consumption "
            f"{ledger.get('total_verified_charged') if ledger.get('total_verified_charged') is not None else 'unknown'} · "
            f"{ledger.get('verified_request_count', 0)} verified request(s). No provider call refreshes this balance."
        )

    # Status distribution chart from real rows
    status_rows = [
        {"report_status": status, "investigations": count}
        for status, count in sorted(status_counts.items())
    ]
    chart_col, selected_col = st.columns([1, 1.4], gap="large")
    with chart_col:
        st.subheader("Investigation status mix")
        st.caption("Real SQLite investigations grouped by report status.")
        status_df = pd.DataFrame(status_rows)
        chart = (
            alt.Chart(status_df)
            .mark_bar(cornerRadiusTopRight=4, cornerRadiusBottomRight=4)
            .encode(
                y=alt.Y("report_status:N", title=None, sort="-x"),
                x=alt.X("investigations:Q", title="Investigations", axis=alt.Axis(format="d")),
                color=alt.Color(
                    "report_status:N",
                    scale=alt.Scale(
                        domain=[row["report_status"] for row in status_rows],
                        range=["#16a34a", "#d97706", "#dc2626", "#64748b", "#2563eb"][: len(status_rows)],
                    ),
                    legend=None,
                ),
                tooltip=["report_status", "investigations"],
            )
            .properties(height=max(130, 42 * len(status_rows)))
        )
        st.altair_chart(chart, width="stretch")

    with selected_col:
        st.subheader("Selected investigation")
        if not report:
            _empty_page("Select an investigation from the sidebar to inspect its stored records.")
        else:
            inv = report["investigation"]
            counts = report["collection"]["records_collected"]
            st.markdown(
                f'<div class="tf-card">'
                f'<h3>@{_esc(inv["target_username"])} '
                f'<span class="tf-code" style="font-weight:400;color:#64748b">{_esc(inv["investigation_id"])}</span></h3>'
                f'<div style="margin:.35rem 0">{status_pill(report["report_status"])} '
                f'{status_pill("Integrity: " + str(report["evidence_integrity"]["status"]), tone="success" if report["evidence_integrity"]["status"] == "VERIFIED" else "neutral")}</div>'
                f'<div class="tf-muted">Provider <span class="tf-code">{_esc(inv.get("provider") or "—")}</span> · '
                f'requested limit {_esc(report["scope"]["requested_limit"])} · created {_esc(format_timestamp(inv.get("created_at")))}</div>'
                f'</div>',
                unsafe_allow_html=True,
            )
            _metric_row(
                [
                    ("Accounts", counts.get("accounts", 0), None),
                    ("Posts", counts.get("posts", 0), None),
                    ("Interactions", counts.get("interactions", 0), None),
                    ("Findings", counts.get("findings", 0), None),
                    ("Evidence", counts.get("evidence", 0), None),
                ]
            )
            st.caption(report.get("completion_note") or "")
            if inv.get("scope"):
                st.write(f"**Scope notes:** {inv['scope']}")

    st.divider()
    st.subheader("All stored investigations")
    rows = []
    for item in summaries:
        counts = item.get("records_collected") or {}
        latest = item.get("latest_run") or {}
        rows.append(
            {
                "investigation_id": item["investigation_id"],
                "target": "@" + str(item["target_username"]),
                "report_status": item["report_status"],
                "investigation_status": item["status"],
                "integrity": item.get("evidence_integrity"),
                "provider": item.get("provider"),
                "limit": item.get("requested_limit"),
                "accounts": counts.get("accounts", 0),
                "posts": counts.get("posts", 0),
                "evidence": counts.get("evidence", 0),
                "findings": counts.get("findings", 0),
                "credits_charged": (item.get("credits") or {}).get("total_charged"),
                "credits_remaining": (item.get("credits") or {}).get("latest_remaining"),
                "created_at": item.get("created_at"),
                "latest_run": latest.get("run_id"),
            }
        )
    _dataframe(rows)
    st.caption(
        "Blocked and failed requests are shown exactly as stored; they contain no fabricated records. "
        "Use the sidebar selector or the New Investigation page to reopen stored results without spending credits."
    )


# ---------------------------------------------------------------------------
# B. New Investigation
# ---------------------------------------------------------------------------
def _new_form_key(username: str, limit: int, provider_id: Optional[str]) -> str:
    return f"{username.casefold()}|{limit}|{provider_id or 'auto'}"


def page_new_investigation(app: Application) -> None:
    _page_header(
        "New Investigation",
        "Validate a public X handle, review the credit preflight and permitted scope, then deliberately start collection. Reruns never start live collection.",
    )
    capabilities = app.router.capability_matrix()
    provider_options: list[Optional[str]] = [None] + [cap.provider_id for cap in capabilities]
    provider_labels = {None: "Auto — first permitted provider"}
    for cap in capabilities:
        provider_labels[cap.provider_id] = f"{cap.provider_id} — {cap.status.value}"

    input_col, limit_col, provider_col = st.columns([2.1, 1, 1.6])
    username_raw = input_col.text_input(
        "Public X username or profile URL",
        key="new_username",
        placeholder="@WHO or https://x.com/WHO",
        help="Handles are normalized locally. No network request is made while typing.",
    )
    limit = limit_col.number_input(
        "Maximum posts",
        min_value=1,
        max_value=100,
        value=int(st.session_state.get("new_limit", 10)),
        step=1,
        key="new_limit",
    )
    selected_provider = provider_col.selectbox(
        "Provider",
        options=provider_options,
        format_func=lambda value: provider_labels.get(value, str(value)),
        key="new_provider",
        help="Choose a provider when multiple are registered; blocked providers cannot collect.",
    )
    scope = st.text_area(
        "Scope notes (optional)",
        key="new_scope",
        placeholder="Purpose and analyst context (defensive / academic). Stored with the investigation.",
        height=72,
    )

    normalized: Optional[str] = None
    validation_error: Optional[str] = None
    if username_raw.strip():
        try:
            normalized = validate_username(username_raw)
            validate_limit(int(limit))
        except ValueError as exc:
            validation_error = str(exc)

    if not username_raw.strip():
        st.info("Enter a public X handle or profile URL to see normalization, scope and credit preflight. No request is made here.")
    elif validation_error:
        st.error(f"Invalid input: {validation_error}")
    else:
        try:
            preflight = app.credit_preflight(normalized, limit=int(limit), provider_id=selected_provider)
        except ValueError as exc:
            st.error(f"Preflight failed: {exc}")
            preflight = None
        if preflight:
            _render_preflight(preflight, limit=int(limit))

    if username_raw.strip() and normalized:
        _render_start_form(app, normalized, int(limit), selected_provider, scope)

    st.divider()
    with st.expander("Provider capability matrix (local check, no network)", expanded=False):
        for cap in capabilities:
            st.markdown(
                f"**{_esc(cap.provider_id)}** · {status_pill(cap.status.value)} "
                f'<span class="tf-muted">{_esc(cap.display_name)} · source_kind={_esc(cap.source_kind)}</span>',
                unsafe_allow_html=True,
            )
            _dataframe(
                [
                    {
                        "capability": item.name.value,
                        "supported": item.supported,
                        "permitted": item.permitted,
                        "documented": item.documented,
                        "zero_cost": item.zero_cost,
                        "reason": item.reason,
                    }
                    for item in cap.capabilities
                ]
            )
            for limitation in cap.limitations:
                st.caption(f"Limitation: {limitation}")


def _render_preflight(preflight: dict[str, Any], *, limit: int) -> None:
    norm = preflight["normalization"]
    st.subheader("Scope & preflight")
    with st.container(border=True):
        st.markdown(
            f'<div class="tf-kv">'
            f'<div><b>Input</b><span class="tf-code">{_esc(norm["input"])}</span></div>'
            f'<div><b>Normalized handle</b><span>@{_esc(norm["normalized_username"])}</span></div>'
            f'<div><b>Canonical profile</b><span class="tf-code">{_esc(norm["canonical_profile_url"])}</span></div>'
            f'<div><b>Post limit</b><span>{_esc(preflight["requested_limit"])}</span></div>'
            f'<div><b>Provider</b><span class="tf-code">{_esc(preflight.get("provider_id") or "—")}</span> '
            f'{status_pill(preflight.get("provider_status") or "UNKNOWN")}</div>'
            f'</div>',
            unsafe_allow_html=True,
        )
        st.caption(preflight["permitted_scope"])

    estimate = preflight["estimate"]
    limits = preflight["limits"]
    last_balance = preflight.get("last_known_balance")
    est_col, credit_col = st.columns(2, gap="large")
    with est_col:
        st.subheader("Credit estimate for proposed collection")
        with st.container(border=True):
            st.markdown(
                f'<div style="font-size:1.05rem;font-weight:700;margin-bottom:.35rem">{_esc(estimate["label"])}</div>'
                f'<div class="tf-muted">{_esc(estimate.get("uncertainty") or "")}</div>',
                unsafe_allow_html=True,
            )
            billing = estimate.get("documented_billing")
            if billing:
                st.caption(f"Documented billing: {billing}")
            if estimate.get("minimum_credits") is not None or estimate.get("maximum_credits") is not None:
                st.caption(
                    f"Range: {estimate.get('minimum_credits')} – {estimate.get('maximum_credits')} credits"
                )
            ref = estimate.get("reference_observation")
            if ref:
                st.caption(
                    f"Reference historical observation only: charged {ref.get('credits_charged')} "
                    f"(remaining {ref.get('credits_remaining')}) at {format_timestamp(ref.get('retrieved_at'))} "
                    f"— not an estimate for this new request."
                )
            st.caption(
                f"Configured request limit: {limits['requested_max_requests']} · effective request cap: "
                f"{limits['effective_max_requests']} · budget: "
                f"{limits['budget_credits'] if limits.get('budget_credits') is not None else 'no explicit cap'} · "
                f"exact cap enforceable: {limits['exact_cap_enforceable']}"
            )
            for warning in limits.get("warnings") or []:
                st.warning(warning)
            for error in limits.get("errors") or []:
                st.error(error)
            for basis in estimate.get("basis") or []:
                st.caption(f"• {basis}")
    with credit_col:
        st.subheader("Last known credit balance")
        with st.container(border=True):
            if last_balance:
                st.metric("Remaining credits (last recorded)", last_balance["credits_remaining"])
                st.caption(
                    f"Observed {format_timestamp(last_balance.get('observed_at'))} · provider "
                    f"`{last_balance.get('provider')}` · endpoint `{last_balance.get('endpoint')}` · "
                    f"investigation `{last_balance.get('investigation_id')}`"
                )
            else:
                st.info("No verified recorded balance exists in retained evidence. The estimate stays unknown rather than guessing.")
            consumed = preflight.get("verified_historical_consumption")
            st.caption(
                f"Verified historical consumption: {consumed if consumed is not None else 'unknown'} · "
                f"recorded requests: {preflight.get('request_count_recorded', 0)}"
            )
            st.caption("No network call is made to refresh this balance; it may be out of date.")
    st.warning(preflight["credit_warning"])

    existing = preflight.get("existing_investigations") or []
    if existing:
        st.subheader(f"Stored results already exist for @{preflight['target_username']}")
        st.info(
            "Reopening a stored investigation below reads SQLite and retained evidence only — it spends "
            "0 credits and does not refresh data. Starting a new live investigation will create a separate "
            "investigation and may spend credits; old results are never presented as fresh."
        )
        for item in existing:
            counts = item.get("records_collected") or {}
            cols = st.columns([4, 1.3])
            with cols[0]:
                st.markdown(
                    f'<div style="padding:.35rem 0">{status_pill(item["status"])} '
                    f'<span class="tf-code">{_esc(item["investigation_id"])}</span> '
                    f'<span class="tf-muted">@{_esc(item["target_username"])} · provider {_esc(item.get("provider") or "—")} · '
                    f'accounts {counts.get("accounts", 0)} · posts {counts.get("posts", 0)} · '
                    f'evidence {counts.get("evidence", 0)} · created {_esc(format_timestamp(item.get("created_at")))}</span></div>',
                    unsafe_allow_html=True,
                )
            with cols[1]:
                if st.button(
                    "Open stored (0 credits)",
                    key=f"reopen_{item['investigation_id']}",
                    width="stretch",
                ):
                    _navigate(investigation_id=item["investigation_id"], page="Investigation Details")


def _render_start_form(
    app: Application,
    normalized: str,
    limit: int,
    selected_provider: Optional[str],
    scope: str,
) -> None:
    # One idempotency key per submitted form context. It rotates only after a
    # start is processed, so duplicate submissions of the same form are
    # rejected by the database-backed guard.
    context = _new_form_key(normalized, limit, selected_provider)
    stored_context = st.session_state.get("new_inv_key_context")
    stored_key = st.session_state.get("new_inv_idempotency_key")
    if not stored_key or stored_context != context:
        st.session_state["new_inv_idempotency_key"] = f"ui_{uuid.uuid4().hex}"
        st.session_state["new_inv_key_context"] = context
        stored_key = st.session_state["new_inv_idempotency_key"]

    preflight: Optional[dict[str, Any]] = None
    try:
        preflight = app.credit_preflight(normalized, limit=limit, provider_id=selected_provider)
    except ValueError:
        preflight = None
    live_possible = bool(preflight and preflight.get("live_start_possible"))
    busy = bool(st.session_state.get("live_submit_inflight"))

    st.subheader("Start action")
    if preflight and not live_possible:
        st.warning(
            "No permitted live provider is currently available. Submitting records the request and "
            "an honest BLOCKED status; it collects no records and spends no credits."
        )
    elif live_possible:
        st.error(
            "Live start: this will contact the selected provider and may spend credits. "
            "Use 'Open stored' above to inspect existing results without any provider call.",
            icon="⚠️",
        )
    confirmed = st.checkbox(
        "I confirm this is a deliberate start. I understand it creates a new stored investigation, "
        "may spend provider credits, and will not reuse old results as fresh data.",
        key="new_live_confirm",
    )
    with st.form("new_investigation_form", clear_on_submit=False):
        label = (
            "Start live investigation (may spend credits)"
            if live_possible
            else "Record investigation request (blocked; no live data)"
        )
        submitted = st.form_submit_button(
            label,
            type="primary" if live_possible else "secondary",
            disabled=busy or (live_possible and not confirmed),
            width="stretch",
        )
    if not submitted:
        if busy:
            st.info("A submission is already in progress for this session.")
        return
    if busy:
        st.error("Duplicate submission blocked in this session; no new provider request was made.")
        return

    st.session_state["live_submit_inflight"] = True
    try:
        outcome = app.investigate(
            normalized,
            limit=limit,
            scope=scope.strip() or None,
            provider_id=selected_provider,
            idempotency_key=st.session_state.get("new_inv_idempotency_key"),
        )
    except LiveGuardError as exc:
        st.error(f"Live start blocked by local guard ({exc.code}): {exc} No provider request was made.")
    except ValueError as exc:
        st.error(f"Invalid input: {exc}")
    except Exception as exc:  # defensive: never present unexpected failure as success
        st.error(f"Investigation failed before completion: {type(exc).__name__}: {exc}")
    else:
        # Rotate the key so a future deliberate new investigation gets a new key.
        st.session_state["new_inv_idempotency_key"] = f"ui_{uuid.uuid4().hex}"
        st.session_state["last_outcome_id"] = outcome.investigation.investigation_id
        _navigate(investigation_id=outcome.investigation.investigation_id, page="Investigation Details")
    finally:
        st.session_state["live_submit_inflight"] = False


# ---------------------------------------------------------------------------
# C. Investigation Details
# ---------------------------------------------------------------------------
def page_details(app: Application, selected: Optional[str], report: Optional[dict[str, Any]]) -> None:
    _page_header(
        "Investigation Details",
        "Status, scope, collection runs, workflow completion and stored provenance for the selected investigation.",
    )
    if not selected or not report:
        _empty_page("Select an investigation from the sidebar or start one from 'New Investigation'.")
        return
    inv = report["investigation"]
    _report_banner(report)
    st.markdown(
        f'<div class="tf-kv">'
        f'<div><b>Investigation ID</b><span class="tf-code">{_esc(inv["investigation_id"])}</span></div>'
        f'<div><b>Target</b><span>@{_esc(inv["target_username"])}</span></div>'
        f'<div><b>Profile URL</b><span class="tf-code">{_esc(inv.get("target_url"))}</span></div>'
        f'<div><b>Provider</b><span class="tf-code">{_esc(inv.get("provider") or "—")}</span></div>'
        f'<div><b>Investigation status</b><span>{status_pill(inv["status"])}</span></div>'
        f'<div><b>Report status</b><span>{status_pill(report["report_status"])}</span></div>'
        f'<div><b>Requested limit</b><span>{_esc(report["scope"]["requested_limit"])}</span></div>'
        f'<div><b>Created</b><span>{_esc(format_timestamp(inv.get("created_at")))}</span></div>'
        f'<div><b>Completed</b><span>{_esc(format_timestamp(inv.get("completed_at")))}</span></div>'
        f'<div><b>Complete for scope</b><span>{_esc(report["is_complete"])}</span></div>'
        f'</div>',
        unsafe_allow_html=True,
    )
    st.caption(report.get("completion_note") or "")
    if inv.get("scope"):
        st.write(f"**Scope notes:** {inv['scope']}")

    counts = report["collection"]["records_collected"]
    graph_meta = report["graph"]["metadata"]
    _metric_row(
        [
            ("Accounts", counts.get("accounts", 0), None),
            ("Posts", counts.get("posts", 0), None),
            ("Interactions", counts.get("interactions", 0), None),
            ("Graph nodes", graph_meta.get("node_count", 0), None),
            ("Graph edges", graph_meta.get("edge_count", 0), None),
            ("Evidence", counts.get("evidence", 0), None),
        ]
    )

    # Workflow pipeline with real statuses
    st.subheader("Workflow state")
    integrity_status = report["evidence_integrity"]["status"]
    artifacts = app.report_artifacts(selected)
    deliverables = [a for a in artifacts if a.get("deliverable")]
    steps = [
        ("Scope stored", status_pill("STORED", tone="info"), f"@{inv['target_username']} · limit {report['scope']['requested_limit']}"),
        (
            "Collection",
            status_pill(report["report_status"]),
            f"provider {inv.get('provider') or '—'} · status {inv.get('status')}",
        ),
        (
            "Evidence integrity",
            status_pill(integrity_status, label=integrity_status.replace("_", " ")),
            f"{report['evidence_integrity']['verified_count']}/{report['evidence_integrity']['evidence_count']} records verified",
        ),
        (
            "Content & corrections analysis",
            status_pill("AVAILABLE" if report["analysis"]["content"].get("total_posts") else "EMPTY", tone="success" if report["analysis"]["content"].get("total_posts") else "neutral"),
            (report.get("analysis", {}).get("corrections") or {}).get("version", "No correction layer applied"),
        ),
        (
            "Relationship graph",
            status_pill(f"{graph_meta.get('edge_count', 0)} edges", tone="info"),
            f"edge verification: {graph_meta.get('edge_verification', 'persisted_evidence_assertions')}",
        ),
        (
            "Findings",
            status_pill(f"{len(report['findings'])} finding(s)", tone="purple" if report["findings"] else "neutral"),
            "Classifications require analyst review.",
        ),
        (
            "Generated reports",
            status_pill(f"{len(deliverables)} deliverable(s)", tone="success" if deliverables else "neutral"),
            "Existing files are listed read-only; export actions live on the Reports page.",
        ),
    ]
    with st.container(border=True):
        for title, pill_html, detail in steps:
            st.markdown(
                f'<div class="tf-step"><div style="min-width:210px"><span class="tf-step-label">{_esc(title)}</span></div>'
                f'<div>{pill_html}<div class="tf-step-detail">{_esc(detail)}</div></div></div>',
                unsafe_allow_html=True,
            )

    st.subheader("Scope")
    exact_col, derived_col = st.columns([1, 1], gap="large")
    with exact_col:
        st.markdown("**Exact stored fields**")
        _dataframe(
            [
                {"field": key, "value": display_value(value)}
                for key, value in (report.get("scope") or {}).items()
            ]
        )
    with derived_col:
        st.markdown("**Report identity (read-only read)**")
        _dataframe(
            [
                {"field": "schema_version", "value": report["schema_version"]},
                {"field": "module_version", "value": report["module_version"]},
                {"field": "validation_context", "value": report.get("validation_context")},
                {"field": "report_id (this read)", "value": report["report_id"]},
                {"field": "generated_at (this read)", "value": format_timestamp(report["generated_at"])},
                {"field": "evidence_integrity", "value": integrity_status},
            ]
        )
        st.caption("The report ID is generated when a report is read; historical exported files keep their own IDs.")

    st.subheader("Collection runs")
    runs = report["collection"]["runs"]
    if not runs:
        _empty_page("No collection runs are stored for this investigation.")
    else:
        _dataframe(
            [
                {
                    "run_id": run["run_id"],
                    "provider": run.get("provider"),
                    "status": run["status"],
                    "started_at": format_timestamp(run.get("started_at")),
                    "finished_at": format_timestamp(run.get("finished_at")),
                    "error_code": run.get("error_code"),
                    "accounts": run.get("accounts_collected"),
                    "posts": run.get("posts_collected"),
                    "interactions": run.get("interactions_collected"),
                    "evidence": run.get("evidence_collected"),
                    "error_message": run.get("error_message"),
                }
                for run in runs
            ]
        )
        for run in reversed(runs):
            if run.get("limitations"):
                with st.expander(f"Limitations · run {run['run_id']}", expanded=False):
                    for item in run["limitations"]:
                        st.write(f"- {item}")

    credit_usage = report["collection"]["credit_usage"]
    with st.expander("Recorded credit usage for this investigation", expanded=False):
        requests = credit_usage.get("requests") or []
        _dataframe(
            [
                {
                    "evidence_id": item.get("evidence_id"),
                    "endpoint": item.get("endpoint"),
                    "http_status": item.get("http_status"),
                    "retrieved_at": item.get("retrieved_at"),
                    "credits_charged": item.get("credits_charged"),
                    "credits_remaining": item.get("credits_remaining"),
                    "credits_source": item.get("credits_source"),
                    "credits_explicit": item.get("credits_explicit"),
                }
                for item in requests
            ],
            empty_note="No credit-bearing response metadata was recorded for this investigation.",
        )
        st.caption(
            f"Total charged (recorded): {credit_usage.get('total_charged')} · "
            f"latest remaining (recorded): {credit_usage.get('latest_remaining')} · "
            "no network call refreshes these figures."
        )
        st.caption(credit_usage.get("basis") or "")


# ---------------------------------------------------------------------------
# D. Profile & Posts
# ---------------------------------------------------------------------------
def page_profile_and_posts(report: Optional[dict[str, Any]], selected: Optional[str]) -> None:
    _page_header(
        "Profile & Posts",
        "Collected public profile fields and posts with source-backed classification, metrics and provenance.",
    )
    if not selected or not report:
        _empty_page("Select an investigation from the sidebar to inspect its profile and posts.")
        return
    _report_banner(report)
    profile_tab, posts_tab = st.tabs(["Profile", f"Posts ({len(report['posts'])})"])

    with profile_tab:
        if not report["accounts"]:
            _empty_page(
                "No live profile record is stored for this investigation. Blocked/failed investigations show no placeholder profile."
            )
        else:
            for account in report["accounts"]:
                with st.container(border=True):
                    st.markdown(
                        f'<div style="display:flex;flex-wrap:wrap;gap:.5rem;align-items:center">'
                        f'<span style="font-size:1.3rem;font-weight:750">@{_esc(account.get("username") or "unknown")}</span>'
                        f'<span class="tf-muted">{_esc(account.get("display_name") or "no display name")}</span>'
                        f'{status_pill("verified=true" if account.get("verified") else "verified=false", tone="success" if account.get("verified") else "neutral")}'
                        f'{status_pill("protected=true" if account.get("protected") else "protected=false", tone="danger" if account.get("protected") else "neutral")}'
                        f'</div>'
                        f'<p style="margin:.55rem 0 .2rem 0">{_esc(account.get("bio") or "No biography returned.")}</p>',
                        unsafe_allow_html=True,
                    )
                    metrics = account.get("metrics") or {}
                    if metrics:
                        st.markdown("**Public metrics returned by the source**")
                        metric_items = [(key.replace("_", " ").title(), value, None) for key, value in metrics.items()]
                        _metric_row(metric_items[:6])
                        if len(metric_items) > 6:
                            _dataframe([{"metric": key, "value": value} for key, value in metrics.items()])
                    else:
                        st.caption("No public metrics were returned by the source.")
                    st.markdown("**Profile fields & provenance**")
                    _dataframe(
                        [
                            {"field": "account_id", "value": display_value(account.get("account_id"))},
                            {"field": "website", "value": display_value(account.get("website"))},
                            {"field": "location", "value": display_value(account.get("location"))},
                            {"field": "created_at", "value": format_timestamp(account.get("created_at"))},
                            {"field": "verification_type", "value": display_value(account.get("verification_type"))},
                            {"field": "blue_verified", "value": display_value(account.get("blue_verified"))},
                            {"field": "identity_verified", "value": display_value(account.get("identity_verified"))},
                            {"field": "source_url", "value": display_value(account.get("source_url"))},
                            {"field": "provider", "value": display_value(account.get("provider"))},
                            {"field": "collected_at", "value": format_timestamp(account.get("collected_at"))},
                            {"field": "evidence_id", "value": display_value(account.get("evidence_id"))},
                            {"field": "missing_fields", "value": ", ".join(account.get("missing_fields") or []) or "none"},
                            {"field": "pinned_post_ids", "value": ", ".join(account.get("pinned_post_ids") or []) or "—"},
                            {"field": "bio_urls", "value": ", ".join(account.get("bio_urls") or []) or "—"},
                        ]
                    )
                    if account.get("affiliations"):
                        st.markdown("**Explicit affiliations**")
                        _dataframe(account["affiliations"])
            if report["organizations"]:
                st.subheader("Organizations (explicit affiliations only)")
                _dataframe(
                    [
                        {
                            "organization_id": org["organization_id"],
                            "name": org["name"],
                            "domains": ", ".join(org.get("domains") or []),
                            "verification_status": org["verification_status"],
                            "evidence_ids": ", ".join(org.get("evidence_ids") or []),
                            "source_urls": ", ".join(org.get("source_urls") or []),
                        }
                        for org in report["organizations"]
                    ]
                )
            else:
                st.caption("No organizations were explicitly declared or verified in the collected profile.")

    with posts_tab:
        posts = report["posts"]
        if not posts:
            _empty_page("No live posts are stored. No synthetic posts or placeholder charts are shown.")
            return
        corrections = report.get("analysis", {}).get("corrections") or {}
        summary = corrections.get("classification_summary") or {}
        if summary:
            _metric_row(
                [
                    ("Posts", len(posts), None),
                    ("Original", summary.get("original", 0), None),
                    ("Repost", summary.get("repost", 0), None),
                    ("Quote", summary.get("quote", 0), None),
                    ("Repost of quote", summary.get("repost_of_quote", 0), None),
                    ("Reply", summary.get("reply", 0), None),
                ]
            )
            st.caption(
                f"Classification layer `{corrections.get('version')}` — derived read-only from retained "
                "SHA-256-verified evidence; not analyst verification."
            )
        else:
            st.caption("No corrected classification layer is available for this provider/investigation; stored flags are shown as-is.")

        # Local-only filters
        kind_options = ["All"] + [k for k in ("original", "repost", "quote", "repost_of_quote", "reply") if summary.get(k)]
        if not summary:
            kind_options = ["All"]
        filter_col, search_col = st.columns([1, 2])
        kind_filter = filter_col.selectbox(
            "Classification filter", kind_options, key=f"post_kind_{selected}"
        )
        query = search_col.text_input(
            "Search text, post ID or evidence ID", key=f"post_query_{selected}", placeholder="e.g. buzz or 21315"
        )

        filtered = []
        needle = query.strip().casefold()
        for post in posts:
            classification = post.get("post_classification") or {}
            kind = classification.get("kind") or "unclassified"
            if kind_filter != "All" and kind != kind_filter:
                continue
            haystack = " ".join(
                str(post.get(key) or "")
                for key in ("post_id", "text", "evidence_id", "author_username", "canonical_url")
            ).casefold()
            if needle and needle not in haystack:
                continue
            filtered.append(post)
        st.caption(f"Showing {len(filtered)} of {len(posts)} stored posts. Filters run locally over SQLite records.")

        # Publication time chart from real timestamps
        time_rows = []
        for post in posts:
            published = post.get("published_at") or post.get("created_at")
            if published:
                try:
                    time_rows.append(
                        {"date": pd.to_datetime(published, utc=True).floor("D"), "kind": (post.get("post_classification") or {}).get("kind", "unclassified")}
                    )
                except (ValueError, TypeError):
                    continue
        chart_col1, chart_col2 = st.columns(2, gap="large")
        with chart_col1:
            st.markdown("**Posts over time**")
            if time_rows:
                time_df = pd.DataFrame(time_rows)
                day_counts = time_df.groupby(["date", "kind"]).size().reset_index(name="posts")
                chart = (
                    alt.Chart(day_counts)
                    .mark_bar()
                    .encode(
                        x=alt.X("date:T", title="Publication date (UTC)"),
                        y=alt.Y("posts:Q", title="Posts", axis=alt.Axis(format="d")),
                        color=alt.Color(
                            "kind:N",
                            title="Classification",
                            scale=alt.Scale(
                                domain=["original", "repost", "quote", "repost_of_quote", "reply", "unclassified"],
                                range=["#2563eb", "#0ea5e9", "#7c3aed", "#d97706", "#059669", "#94a3b8"],
                            ),
                        ),
                        tooltip=["date:T", "kind:N", "posts:Q"],
                    )
                    .properties(height=260)
                )
                st.altair_chart(chart, width="stretch")
            else:
                st.info("No post publication timestamps were returned.")
        with chart_col2:
            st.markdown("**Classification mix**")
            if summary:
                kind_rows = [{"kind": key, "posts": value} for key, value in summary.items()]
                kind_df = pd.DataFrame(kind_rows)
                chart = (
                    alt.Chart(kind_df)
                    .mark_bar(cornerRadiusTopRight=4, cornerRadiusBottomRight=4)
                    .encode(
                        y=alt.Y("kind:N", title=None, sort="-x"),
                        x=alt.X("posts:Q", title="Posts", axis=alt.Axis(format="d")),
                        color=alt.Color("kind:N", legend=None, scale=alt.Scale(domain=[r["kind"] for r in kind_rows], range=["#2563eb", "#0ea5e9", "#7c3aed", "#d97706", "#059669"][: len(kind_rows)])),
                        tooltip=["kind", "posts"],
                    )
                    .properties(height=260)
                )
                st.altair_chart(chart, width="stretch")
            else:
                st.info("No classification summary available for this provider.")

        post_rows = []
        for post in filtered:
            classification = post.get("post_classification") or {}
            metrics = post.get("metrics") or {}
            post_rows.append(
                {
                    "post_id": post["post_id"],
                    "published_at": format_timestamp(post.get("published_at") or post.get("created_at")),
                    "kind": classification.get("kind", "unclassified"),
                    "author": post.get("author_username") or post.get("author_account_id"),
                    "text": (post.get("text") or "")[:140],
                    "likes": metrics.get("like_count"),
                    "replies": metrics.get("reply_count"),
                    "reposts": metrics.get("repost_count"),
                    "quotes": metrics.get("quote_count"),
                    "hashtags": ", ".join(post.get("hashtags") or []),
                    "domains": ", ".join(post.get("domains") or []),
                    "evidence_id": post.get("evidence_id"),
                }
            )
        _dataframe(post_rows, empty_note="No posts match the current local filter.")

        st.markdown("**Post details**")
        st.caption("Expand a post to inspect exact returned text, references, metrics, classification notes and evidence IDs.")
        for post in filtered:
            classification = post.get("post_classification") or {}
            kind = classification.get("kind") or "unclassified"
            title = f"[{kind}] {post['post_id']} — {(post.get('text') or '').replace(chr(10), ' ')[:80]}"
            with st.expander(title, expanded=False):
                st.write(post.get("text") or "_No text returned._")
                st.markdown(
                    f'{status_pill(kind)} {status_pill("evidence " + str(post.get("evidence_id")), tone="neutral")}',
                    unsafe_allow_html=True,
                )
                detail_cols = st.columns(2)
                with detail_cols[0]:
                    st.markdown(
                        f'<div class="tf-kv">'
                        f'<div><b>Canonical URL</b><span class="tf-code">{_esc(post.get("canonical_url") or "—")}</span></div>'
                        f'<div><b>Source URL</b><span class="tf-code">{_esc(post.get("source_url") or "—")}</span></div>'
                        f'<div><b>Published at</b><span>{_esc(format_timestamp(post.get("published_at") or post.get("created_at")))}</span></div>'
                        f'<div><b>Retrieved at</b><span>{_esc(format_timestamp(post.get("retrieved_at") or post.get("collected_at")))}</span></div>'
                        f'<div><b>Conversation</b><span class="tf-code">{_esc(post.get("conversation_id") or "—")}</span></div>'
                        f'<div><b>Language</b><span>{_esc(post.get("lang") or "—")}</span></div>'
                        f'</div>',
                        unsafe_allow_html=True,
                    )
                with detail_cols[1]:
                    st.markdown(
                        f'<div class="tf-kv">'
                        f'<div><b>Reply to post</b><span class="tf-code">{_esc(post.get("in_reply_to_post_id") or "—")}</span></div>'
                        f'<div><b>Quoted post</b><span class="tf-code">{_esc(post.get("quoted_post_id") or "—")}</span></div>'
                        f'<div><b>Reposted post ID</b><span class="tf-code">{_esc(post.get("reposted_post_id") or "not returned")}</span></div>'
                        f'<div><b>is_quote / is_retweet (source flags)</b><span>{_esc(post.get("is_quote"))} / {_esc(post.get("is_retweet"))}</span></div>'
                        f'</div>',
                        unsafe_allow_html=True,
                    )
                if classification:
                    st.markdown("**Classification & attribution notes**")
                    _dataframe(
                        [
                            {
                                "kind": classification.get("kind"),
                                "is_repost": classification.get("is_repost"),
                                "is_quote": classification.get("is_quote"),
                                "is_reply": classification.get("is_reply"),
                                "explicit_repost_id": classification.get("explicit_repost_id"),
                                "explicit_quote_id": classification.get("explicit_quote_id"),
                                "explicit_reply_id": classification.get("explicit_reply_id"),
                                "repost_origin_username": classification.get("repost_origin_username"),
                                "repost_origin_id_available": classification.get("repost_origin_id_available"),
                            }
                        ]
                    )
                    for note in classification.get("attribution_notes") or []:
                        st.caption(f"• {note}")
                if post.get("references"):
                    st.markdown("**Referenced posts**")
                    _dataframe(post["references"])
                if post.get("mentions"):
                    st.markdown("**Mentions**")
                    _dataframe(post["mentions"])
                if post.get("urls"):
                    st.markdown("**URLs (not fetched by the dashboard)**")
                    for url in post["urls"]:
                        st.code(url, language="text")
                if post.get("media"):
                    st.markdown("**Media metadata**")
                    _dataframe(post["media"])
                st.markdown("**Public metrics returned by the source**")
                if post.get("metrics"):
                    _dataframe([{"metric": key, "value": value} for key, value in post["metrics"].items()])
                else:
                    st.caption("No metrics were returned for this post.")
                if post.get("missing_fields"):
                    st.caption("Missing fields: " + ", ".join(post["missing_fields"]))


# ---------------------------------------------------------------------------
# E. Relationship Graph
# ---------------------------------------------------------------------------
def page_graph(app: Application, report: Optional[dict[str, Any]], selected: Optional[str]) -> None:
    _page_header(
        "Relationship Graph",
        "Interactive, evidence-linked graph with corrected repost/quote semantics and an explicit original-derivation comparison.",
    )
    if not selected or not report:
        _empty_page("Select an investigation from the sidebar to inspect its graph.")
        return
    _report_banner(report)
    corrections = report.get("analysis", {}).get("corrections") or {}
    has_corrections = bool(corrections.get("applied") and report.get("graph_original"))
    mode = "corrected"
    if has_corrections:
        mode_labels = {
            "corrected": "Corrected (analysis-corrections-v1)",
            "original": "Original stored derivation",
            "comparison": "Comparison summary",
        }
        mode = st.radio(
            "Graph interpretation",
            ["corrected", "original", "comparison"],
            format_func=lambda value: mode_labels[value],
            horizontal=True,
            key=f"graph_mode_{selected}",
        )
        st.info(
            "Corrected relationship semantics (analysis-corrections-v1): repost activity is separated "
            "from authored content and mentions inside reposted content are labelled "
            "'mentioned_in_reposted_content'. This is a derived interpretation over SHA-256-verified "
            "evidence, NOT analyst verification. Stored rows and edge verification_status remain "
            "OBSERVED; historical reports and evidence bytes are unchanged."
        )
    else:
        st.caption("No corrected re-derivation applies to this investigation; stored relationships are shown as-is.")

    bundle = app.graph_bundle(selected, mode=mode)
    evidence = report["evidence"]
    if mode == "comparison":
        corrected = bundle["corrected"]
        original = bundle["original"]
        c_meta = corrected["metadata"]
        o_meta = original["metadata"]
        rows = [
            {"metric": "nodes", "corrected": c_meta["node_count"], "original": o_meta["node_count"]},
            {"metric": "edges", "corrected": c_meta["edge_count"], "original": o_meta["edge_count"]},
        ]
        edge_types = sorted(set(c_meta.get("edge_counts", {})) | set(o_meta.get("edge_counts", {})))
        for edge_type in edge_types:
            rows.append(
                {
                    "metric": f"edge type: {edge_type}",
                    "corrected": c_meta.get("edge_counts", {}).get(edge_type, 0),
                    "original": o_meta.get("edge_counts", {}).get(edge_type, 0),
                }
            )
        rows.append(
            {
                "metric": "edge verification",
                "corrected": c_meta.get("edge_verification", "persisted_evidence_assertions"),
                "original": o_meta.get("edge_verification", "persisted_evidence_assertions"),
            }
        )
        rows.append(
            {
                "metric": "every edge has evidence",
                "corrected": c_meta.get("every_edge_has_evidence"),
                "original": o_meta.get("every_edge_has_evidence"),
            }
        )
        _dataframe(rows)
        for note in corrections.get("notes") or []:
            st.caption(f"• {note}")
        return

    graph = bundle["graph"]
    metadata = graph["metadata"]
    cols = st.columns(4)
    with cols[0]:
        with st.container(border=True):
            st.metric("Nodes", metadata["node_count"])
    with cols[1]:
        with st.container(border=True):
            st.metric("Edges", metadata["edge_count"])
    with cols[2]:
        with st.container(border=True):
            st.metric("Observed interactions", metadata.get("edge_category_counts", {}).get("observed_interaction", 0))
    with cols[3]:
        with st.container(border=True):
            st.metric(
                "Affiliation edges",
                metadata.get("edge_category_counts", {}).get("declared_affiliation", 0)
                + metadata.get("edge_category_counts", {}).get("verified_affiliation", 0),
            )
    st.caption(
        f"View: **{bundle['mode']}** · edge verification: `{metadata.get('edge_verification', 'persisted_evidence_assertions')}` · "
        f"every edge has evidence: {metadata.get('every_edge_has_evidence')} · "
        f"connected components: {metadata.get('connected_components')} · "
        "edge verification labels are not analyst verification."
    )
    if not graph["nodes"]:
        _empty_page("No verified records are available for a graph. Empty graphs are never padded with placeholder nodes.")
        render_relationship_graph(graph, height=120, evidence=evidence)
        return

    render_relationship_graph(graph, height=720, evidence=evidence)

    if graph.get("edges"):
        edge_types = sorted({edge["type"] for edge in graph["edges"]})
        category_counts = metadata.get("edge_category_counts", {})
        st.markdown("**Edge type counts (real graph rows)**")
        _dataframe(
            [
                {
                    "edge_type": edge_type,
                    "count": sum(1 for edge in graph["edges"] if edge["type"] == edge_type),
                }
                for edge_type in edge_types
            ]
        )
        st.caption("Category counts: " + ", ".join(f"{k}={v}" for k, v in sorted(category_counts.items())))

    with st.expander("Edges with attribution notes and evidence", expanded=False):
        edge_rows = []
        for edge in graph["edges"]:
            props = edge.get("properties") or {}
            edge_rows.append(
                {
                    "id": edge["id"],
                    "source": edge["source"],
                    "target": edge["target"],
                    "type": edge["type"],
                    "category": edge["category"],
                    "verification_status": edge["verification_status"],
                    "source_published_at": edge.get("source_published_at"),
                    "observed_at": edge.get("observed_at"),
                    "retrieved_at": edge.get("retrieved_at"),
                    "analyst_verified_at": edge.get("analyst_verified_at"),
                    "attribution_notes": " | ".join(props.get("attribution_notes") or []),
                    "evidence_ids": ", ".join(edge.get("evidence_ids") or []),
                    "source_urls": ", ".join(edge.get("source_urls") or []),
                }
            )
        _dataframe(edge_rows)
        for note in corrections.get("notes") or []:
            st.caption(f"• {note}")

    with st.expander("Graph nodes and evidence index", expanded=False):
        _dataframe(
            [
                {
                    "id": node["id"],
                    "type": node["type"],
                    "label": node["label"],
                    "collected": node.get("collected"),
                    "placeholder": node.get("placeholder"),
                    "evidence_ids": ", ".join(node.get("evidence_ids") or []),
                    "source_urls": ", ".join(node.get("source_urls") or []),
                }
                for node in graph["nodes"]
            ]
        )
        _dataframe(
            [
                {
                    "evidence_id": item["evidence_id"],
                    "provider": item.get("provider"),
                    "endpoint": item.get("endpoint"),
                    "source_url": item.get("source_url"),
                    "retrieved_at": item.get("retrieved_at"),
                    "content_sha256": item.get("content_sha256"),
                }
                for item in evidence
            ]
        )
    with st.expander("Graph JSON (current view)", expanded=False):
        st.json(graph, expanded=False)


# ---------------------------------------------------------------------------
# F. Content Intelligence
# ---------------------------------------------------------------------------
def _bar_from_counts(rows: list[dict[str, Any]], label_key: str, value_key: str,
                     title: str, color: str = "#2563eb") -> Optional[alt.Chart]:
    if not rows:
        return None
    frame = pd.DataFrame(rows)
    return (
        alt.Chart(frame)
        .mark_bar(cornerRadiusTopRight=4, cornerRadiusBottomRight=4, color=color)
        .encode(
            y=alt.Y(f"{label_key}:N", title=None, sort="-x"),
            x=alt.X(f"{value_key}:Q", title=title, axis=alt.Axis(format="d")),
            tooltip=[label_key, value_key],
        )
        .properties(height=max(140, 32 * len(rows)))
    )


def page_content(report: Optional[dict[str, Any]], selected: Optional[str]) -> None:
    _page_header(
        "Content Intelligence",
        "Deterministic, transparent observations computed from retained posts: activity, classifications, terms, mentions, domains and returned metrics.",
    )
    if not selected or not report:
        _empty_page("Select an investigation from the sidebar to inspect content analysis.")
        return
    _report_banner(report)
    if not report["posts"]:
        _empty_page("Content analysis is unavailable because no live posts were collected. No placeholder charts are shown.")
        return
    content = report["analysis"]["content"]
    activity = content["activity_summary"]
    corrections = report.get("analysis", {}).get("corrections") or {}
    summary = corrections.get("classification_summary") or {}
    _metric_row(
        [
            ("Posts analysed", content.get("total_posts", 0), None),
            ("With timestamps", activity.get("posts_with_timestamp", 0), None),
            ("Quotes", summary.get("quote", activity.get("posts_that_quote", 0)), None),
            ("Reposts", summary.get("repost", activity.get("posts_that_are_reposts", 0)), None),
            ("Reposts of quotes", summary.get("repost_of_quote", activity.get("posts_that_are_reposts_of_quotes", 0)), None),
            ("Replies", summary.get("reply", activity.get("posts_that_are_replies", 0)), None),
        ]
    )
    st.caption(
        f"Earliest post: {format_timestamp(activity.get('earliest_post_at'))} · "
        f"Latest post: {format_timestamp(activity.get('latest_post_at'))} · "
        f"Links: {activity.get('posts_with_links', 0)} · Hashtags: {activity.get('posts_with_hashtags', 0)} · "
        f"Explicit repost IDs available: {activity.get('posts_with_explicit_repost_id', 0)}"
    )
    if corrections.get("applied"):
        st.info(
            "Repost/quote classifications come from the read-only corrected layer over verified evidence. "
            "Where the source does not expose the original reposted post ID, none is inferred."
        )

    # Activity over time from real published timestamps
    time_rows = []
    for post in report["posts"]:
        published = post.get("published_at") or post.get("created_at")
        if published:
            try:
                time_rows.append({"date": pd.to_datetime(published, utc=True).floor("D")})
            except (ValueError, TypeError):
                continue
    if time_rows:
        day_df = pd.DataFrame(time_rows).groupby("date").size().reset_index(name="posts")
        chart = (
            alt.Chart(day_df)
            .mark_bar(color="#2563eb", cornerRadiusTopRight=4, cornerRadiusBottomRight=4)
            .encode(
                x=alt.X("date:T", title="Publication date (UTC)"),
                y=alt.Y("posts:Q", title="Posts", axis=alt.Axis(format="d")),
                tooltip=["date:T", "posts:Q"],
            )
            .properties(height=250)
        )
        st.markdown("**Publication activity**")
        st.altair_chart(chart, width="stretch")
    else:
        st.info("No publication timestamps were returned, so no activity timeline is drawn.")

    chart_col1, chart_col2 = st.columns(2, gap="large")
    with chart_col1:
        st.markdown("**Classification layers**")
        if summary:
            kind_rows = [{"kind": k, "posts": v} for k, v in summary.items()]
            chart = (
                alt.Chart(pd.DataFrame(kind_rows))
                .mark_bar(cornerRadiusTopRight=4, cornerRadiusBottomRight=4)
                .encode(
                    y=alt.Y("kind:N", title=None, sort="-x"),
                    x=alt.X("posts:Q", title="Posts", axis=alt.Axis(format="d")),
                    color=alt.Color(
                        "kind:N",
                        legend=None,
                        scale=alt.Scale(
                            domain=[r["kind"] for r in kind_rows],
                            range=["#2563eb", "#0ea5e9", "#7c3aed", "#d97706", "#059669"][: len(kind_rows)],
                        ),
                    ),
                    tooltip=["kind", "posts"],
                )
                .properties(height=220)
            )
            st.altair_chart(chart, width="stretch")
        else:
            st.caption("No corrected classification layer is available.")
    with chart_col2:
        st.markdown("**Mentions by frequency**")
        mention_rows = content.get("mention_counts") or []
        chart = _bar_from_counts(mention_rows[:15], "mention", "count", "Mentions", "#7c3aed")
        if chart is not None:
            st.altair_chart(chart, width="stretch")
        else:
            st.info("No mentions were returned in the retained posts.")

    st.subheader("Hashtags, domains and topic terms")
    entity_cols = st.columns(3, gap="large")
    for column, title, key, label_key, color in (
        (entity_cols[0], "Hashtags", "hashtag_counts", "hashtag", "#0ea5e9"),
        (entity_cols[1], "Linked domains", "domain_counts", "domain", "#059669"),
        (entity_cols[2], "Frequent terms", "topic_terms", "term", "#d97706"),
    ):
        with column:
            rows = content.get(key) or []
            st.markdown(f"**{title}**")
            chart = _bar_from_counts(rows[:12], label_key, "count", "Count", color)
            if chart is not None:
                st.altair_chart(chart, width="stretch")
            else:
                st.info(f"No {title.lower()} were returned.")
            if rows:
                with st.expander(f"{title} table ({len(rows)})", expanded=False):
                    _dataframe(rows)
    if content.get("document_references"):
        st.markdown("**Document links (URL suffix heuristic; files were not opened)**")
        _dataframe(content["document_references"])

    st.subheader("Returned public metrics")
    metric_summary = content.get("metric_summary") or {}
    if metric_summary:
        metric_rows = [{"metric": key, **value} for key, value in metric_summary.items()]
        chart_data = [row for row in metric_rows if isinstance(row.get("sum"), (int, float)) and row["sum"] > 0]
        m_col1, m_col2 = st.columns([1.6, 1], gap="large")
        with m_col1:
            _dataframe(metric_rows)
        with m_col2:
            if chart_data:
                chart = (
                    alt.Chart(pd.DataFrame(chart_data))
                    .mark_bar(color="#1d4ed8", cornerRadiusTopRight=4, cornerRadiusBottomRight=4)
                    .encode(
                        y=alt.Y("metric:N", title=None, sort="-x"),
                        x=alt.X("sum:Q", title="Total returned (log scale)", scale=alt.Scale(type="log")),
                        tooltip=["metric", "sum", "posts_with_metric", "min", "max"],
                    )
                    .properties(height=240)
                )
                st.altair_chart(chart, width="stretch")
                st.caption("Log scale keeps large impressions visible with smaller metrics; totals are exact source values.")
            else:
                st.caption("No positive metric totals to chart.")
    else:
        st.info("No public metrics were returned by the provider.")

    info_col1, info_col2 = st.columns(2, gap="large")
    with info_col1:
        st.markdown("**Media summary**")
        st.json(content.get("media_summary") or {})
    with info_col2:
        st.markdown("**Activity summary**")
        st.json(activity)
    for note in content.get("notes") or []:
        st.caption(f"• {note}")


# ---------------------------------------------------------------------------
# G. Findings & Exposure
# ---------------------------------------------------------------------------
def page_findings(report: Optional[dict[str, Any]], selected: Optional[str]) -> None:
    _page_header(
        "Findings & Exposure",
        "Evidence-backed observations with explicit classifications. No susceptibility scores, target rankings or invented exposure.",
    )
    if not selected or not report:
        _empty_page("Select an investigation from the sidebar to review findings.")
        return
    _report_banner(report)
    exposure = report["analysis"]["exposure"]
    counts = exposure["classifications"]
    _metric_row(
        [
            ("OBSERVATION", counts.get("OBSERVATION", 0), "Observable public metadata only"),
            ("POTENTIAL_EXPOSURE", counts.get("POTENTIAL_EXPOSURE", 0), "Requires analyst validation"),
            ("CONFIRMED_FINDING", counts.get("CONFIRMED_FINDING", 0), "Requires verified original-bytes evidence"),
            ("Total findings", len(report["findings"]), None),
        ]
    )
    st.caption(exposure.get("method") or "")
    findings = report["findings"]
    if not findings:
        _empty_page(
            "No evidence-backed findings were generated for this investigation. Blocked or empty collections never receive fabricated findings."
        )
    else:
        for finding in findings:
            with st.container(border=True):
                st.markdown(
                    f'<div style="margin-bottom:.35rem">{finding_pill(finding["classification"])} '
                    f'<span style="font-size:1.08rem;font-weight:750">{_esc(finding["title"])}</span></div>',
                    unsafe_allow_html=True,
                )
                st.write(finding["description"])
                st.markdown(
                    f'<div class="tf-kv">'
                    f'<div><b>Finding ID</b><span class="tf-code">{_esc(finding.get("finding_id"))}</span></div>'
                    f'<div><b>Analyst review required</b><span>{_esc(finding.get("analyst_review_required"))}</span></div>'
                    f'<div><b>Verified at</b><span>{_esc(format_timestamp(finding.get("verified_at")))}</span></div>'
                    f'<div><b>Created at</b><span>{_esc(format_timestamp(finding.get("created_at")))}</span></div>'
                    f'</div>',
                    unsafe_allow_html=True,
                )
                st.write("**Evidence IDs:** " + (", ".join(f"`{eid}`" for eid in finding.get("evidence_ids") or []) or "—"))
                st.write("**Source URLs:** " + (", ".join(finding.get("source_urls") or []) or "—"))
                st.write(f"**Recommendation:** {finding.get('recommendation') or '—'}")
                if finding.get("limitations"):
                    st.caption("Limitations: " + " | ".join(finding["limitations"]))
    st.divider()
    st.subheader("Analyst review")
    review = report["analyst_review"]
    st.write(f"Required: **{review.get('required')}**")
    for note in review.get("notes") or []:
        st.write(f"- {note}")
    if review.get("items"):
        _dataframe(review["items"])
    with st.expander("Exposure classifications detail", expanded=False):
        st.json(exposure, expanded=False)


# ---------------------------------------------------------------------------
# H. Evidence & Provenance
# ---------------------------------------------------------------------------
def page_evidence(app: Application, report: Optional[dict[str, Any]], selected: Optional[str]) -> None:
    _page_header(
        "Evidence & Provenance",
        "Retained response metadata, SHA-256 integrity checks, coverage and collection limitations. Verification is entirely local.",
    )
    if not selected or not report:
        _empty_page("Select an investigation from the sidebar to inspect evidence provenance.")
        return
    _report_banner(report)
    integrity = report["evidence_integrity"]
    _metric_row(
        [
            ("Integrity status", integrity["status"].replace("_", " "), None),
            ("Evidence records", integrity["evidence_count"], None),
            ("Verified records", integrity["verified_count"], None),
            ("References valid", integrity.get("references_valid"), None),
        ]
    )
    button_col, note_col = st.columns([1.2, 2.4])
    with button_col:
        verify_clicked = st.button(
            "Re-verify stored evidence (local SHA-256)",
            key=f"verify_{selected}",
            width="stretch",
        )
    with note_col:
        st.caption(
            "Re-verification re-hashes retained files and re-checks relationship/entity references on this machine. "
            "It performs no provider request and never modifies evidence bytes, hashes or timestamps."
        )
    if verify_clicked:
        try:
            app.verify_evidence(selected)
            refreshed = app.report(selected)["evidence_integrity"]
            if refreshed["status"] == "VERIFIED":
                st.success("Evidence hashes, metadata and relationship references verified locally.")
            elif refreshed["status"] == "FAILED":
                st.error("Evidence integrity failed. Derived results are withheld by the report builder.")
                for check in refreshed.get("checks") or []:
                    if not check.get("valid"):
                        st.error(f"{check.get('evidence_id')} · {check.get('reason')}")
            else:
                st.info("No evidence files exist to verify for this investigation.")
        except Exception as exc:  # defensive local boundary
            st.error(f"Verification could not complete: {type(exc).__name__}: {exc}")

    if not report["evidence"]:
        _empty_page("No raw evidence records are stored for this investigation (blocked/failed request or no live data).")
    else:
        st.subheader("Evidence records")
        checks_by_id = {item.get("evidence_id"): item for item in integrity.get("checks") or []}
        used_credit = {
            item.get("evidence_id"): item
            for item in (report["collection"]["credit_usage"].get("requests") or [])
        }
        evidence_rows = []
        for item in report["evidence"]:
            check = checks_by_id.get(item["evidence_id"]) or {}
            credit = used_credit.get(item["evidence_id"]) or {}
            page = item.get("page") or {}
            evidence_rows.append(
                {
                    "evidence_id": item["evidence_id"],
                    "provider": item.get("provider"),
                    "endpoint": item.get("endpoint"),
                    "http_status": item.get("http_status"),
                    "representation": item.get("representation"),
                    "serialization": item.get("serialization"),
                    "retrieved_at": format_timestamp(item.get("retrieved_at")),
                    "byte_size": item.get("byte_size"),
                    "content_sha256": item.get("content_sha256"),
                    "metadata_sha256": item.get("metadata_sha256"),
                    "page": f"{page.get('index')} · {page.get('page_id')}" if page else "—",
                    "stop_reason": page.get("stop_reason"),
                    "page_error": page.get("error_code"),
                    "credits_charged": credit.get("credits_charged"),
                    "credits_remaining": credit.get("credits_remaining"),
                    "credits_source": credit.get("credits_source"),
                    "valid": check.get("valid"),
                    "reason": check.get("reason"),
                    "stored_path": item.get("stored_path"),
                    "source_url": item.get("source_url"),
                }
            )
        _dataframe(evidence_rows)
        st.caption("Integrity checks are shown for every record; failures are also listed below.")
        failed = [item for item in integrity.get("checks") or [] if not item.get("valid")]
        if failed:
            for item in failed:
                st.error(f"{item.get('evidence_id')} · {item.get('reason')}")
        else:
            st.success(
                "All retained evidence files match their expected SHA-256, byte size, metadata and normalized checks."
            )
        for item in report["evidence"]:
            check = checks_by_id.get(item["evidence_id"]) or {}
            with st.expander(f"Evidence detail · {item['evidence_id']} · {item.get('endpoint')}", expanded=False):
                page = item.get("page") or {}
                st.markdown(
                    f'<div class="tf-kv">'
                    f'<div><b>Source URL</b><span class="tf-code">{_esc(item.get("source_url"))}</span></div>'
                    f'<div><b>Endpoint</b><span class="tf-code">{_esc(item.get("endpoint"))}</span></div>'
                    f'<div><b>Provider</b><span class="tf-code">{_esc(item.get("provider"))}</span></div>'
                    f'<div><b>HTTP status</b><span>{_esc(item.get("http_status"))}</span></div>'
                    f'<div><b>Content type</b><span>{_esc(item.get("content_type"))}</span></div>'
                    f'<div><b>Byte size</b><span>{_esc(format_bytes(item.get("byte_size")))}</span></div>'
                    f'<div><b>Content SHA-256</b><span class="tf-code">{_esc(item.get("content_sha256"))}</span></div>'
                    f'<div><b>Metadata SHA-256</b><span class="tf-code">{_esc(item.get("metadata_sha256"))}</span></div>'
                    f'<div><b>Stored path</b><span class="tf-code">{_esc(item.get("stored_path"))}</span></div>'
                    f'<div><b>Retrieved at</b><span>{_esc(format_timestamp(item.get("retrieved_at")))}</span></div>'
                    f'<div><b>Page index / ID</b><span class="tf-code">{_esc(page.get("index"))} / {_esc(page.get("page_id"))}</span></div>'
                    f'<div><b>Stop reason</b><span>{_esc(page.get("stop_reason"))}</span></div>'
                    f'<div><b>Cursor in/out SHA-256</b><span class="tf-code">{_esc(page.get("cursor_in_sha256"))} → {_esc(page.get("cursor_out_sha256"))}</span></div>'
                    f'<div><b>Entity refs</b><span class="tf-code">{_esc(", ".join(item.get("entity_refs") or []))}</span></div>'
                    f'<div><b>Missing fields</b><span>{_esc(", ".join(item.get("missing_fields") or []) or "none")}</span></div>'
                    f'</div>',
                    unsafe_allow_html=True,
                )
                st.markdown("**Stored request metadata**")
                st.json(item.get("request_metadata") or {})
                if check:
                    st.markdown("**Verification check**")
                    st.json(check)
                if item.get("notes"):
                    st.markdown("**Notes**")
                    for note in item["notes"]:
                        st.caption(f"• {note}")

    st.subheader("Coverage")
    coverage = report["coverage"]
    _metric_row(
        [
            ("Requested limit", coverage.get("requested_limit"), None),
            ("Posts retained", coverage.get("posts_retained"), None),
            ("Retrieved pages", coverage.get("retrieved_pages"), None),
            ("Post pages", coverage.get("post_pages"), None),
            ("Available distinct posts", coverage.get("available_distinct_posts"), None),
            ("Pagination stop", coverage.get("pagination_stop") or "—", None),
        ]
    )
    st.caption(
        f"Latest target-authored posts: {coverage.get('latest_target_authored_posts')} · "
        f"unconfirmed-author posts: {coverage.get('latest_unconfirmed_author_posts')} · "
        f"posts with publication time: {coverage.get('posts_with_publication_time')} · "
        f"derived results withheld: {coverage.get('derived_results_withheld')}"
    )
    if coverage.get("response_pages"):
        _dataframe(coverage["response_pages"])
    with st.expander("Coverage JSON", expanded=False):
        st.json(coverage, expanded=False)

    st.subheader("Known limitations")
    for limitation in report.get("limitations") or []:
        st.write(f"- {limitation}")
    with st.expander("Source attribution & provider health (diagnostics)", expanded=False):
        attribution = report.get("source_attribution") or {}
        st.write(attribution.get("data_policy") or "")
        _dataframe(attribution.get("provider_health") or [])
        _dataframe(
            [
                {
                    "provider_id": item.get("provider_id"),
                    "status": item.get("status"),
                    "source_kind": item.get("source_kind"),
                }
                for item in attribution.get("providers") or []
            ]
        )


# ---------------------------------------------------------------------------
# I. Reports & Export
# ---------------------------------------------------------------------------
def page_reports(app: Application, report: Optional[dict[str, Any]], selected: Optional[str]) -> None:
    _page_header(
        "Reports & Export",
        "Download existing report versions without regenerating, or deliberately generate fresh local exports for the current read.",
    )
    if not selected or not report:
        _empty_page("Select an investigation from the sidebar to review reports and exports.")
        return
    _report_banner(report)
    st.caption(
        f"Current read · schema `{report['schema_version']}` · report_id `{report['report_id']}` · "
        f"report_status `{report['report_status']}` · complete for scope `{report['is_complete']}` · "
        f"evidence integrity `{report['evidence_integrity']['status']}`"
    )
    notice = st.session_state.pop("report_export_notice", None)
    if notice:
        st.success(notice)

    artifacts = app.report_artifacts(selected)
    deliverables = [item for item in artifacts if item.get("deliverable")]
    st.subheader("Existing generated report versions")
    st.caption(
        "Listed read-only from the local reports directory. Downloading an existing file does not regenerate it "
        "and never overwrites historical versions."
    )
    if not deliverables:
        st.info("No generated report files exist yet for this investigation. Use 'Generate fresh local exports' below.")
    else:
        grouped: dict[tuple[Optional[str], Optional[str]], list[dict[str, Any]]] = {}
        for item in deliverables:
            key = (item.get("report_id"), item.get("archived_under"))
            grouped.setdefault(key, []).append(item)
        ordered_groups = sorted(
            grouped.items(),
            key=lambda pair: max(a["modified_at"] for a in pair[1]),
            reverse=True,
        )
        for (report_id, archived_under), items in ordered_groups:
            within = sorted(items, key=lambda a: (a["format"], a["relative_path"]))
            archive_label = f" · archived under `{archived_under}/`" if archived_under else ""
            with st.container(border=True):
                st.markdown(f"**Report version `{report_id or 'unidentified'}`**{archive_label}")
                columns = st.columns(max(1, len(within)))
                for column, artifact in zip(columns, within):
                    with column:
                        try:
                            path = app.report_artifact_path(selected, artifact["relative_path"])
                            payload = path.read_bytes()
                        except (OSError, ValueError):
                            st.warning(f"File unavailable: {artifact['relative_path']}")
                            continue
                        st.markdown(
                            f'{status_pill(artifact["format"], tone="info")} '
                            f'<span class="tf-muted">{_esc(format_bytes(artifact["byte_size"]))}</span>',
                            unsafe_allow_html=True,
                        )
                        st.caption(artifact["file_name"])
                        st.download_button(
                            f"Download {artifact_kind_label(artifact['format'])}",
                            data=payload,
                            file_name=artifact["file_name"],
                            mime=artifact_mime(artifact["format"]),
                            key=f"dl_{selected}_{artifact['relative_path']}",
                            width="stretch",
                        )
                st.caption(
                    "Modified " + format_timestamp(max(a["modified_at"] for a in items))
                    + " · paths: " + ", ".join(f"`{a['relative_path']}`" for a in within)
                )
        with st.expander(f"All report directory files ({len(artifacts)})", expanded=False):
            _dataframe(
                [
                    {
                        "relative_path": item["relative_path"],
                        "format": item["format"],
                        "deliverable": item.get("deliverable"),
                        "report_id": item.get("report_id"),
                        "archived_under": item.get("archived_under"),
                        "byte_size": item["byte_size"],
                        "modified_at": format_timestamp(item.get("modified_at")),
                    }
                    for item in artifacts
                ]
            )

    st.subheader("Generate fresh local exports")
    st.caption(
        "This action is explicit and local only: it builds a new report read, writes new files with a new "
        "report ID into the reports directory, and preserves all prior versions. It makes no provider request."
    )
    if st.button(
        "Generate fresh local exports (JSON, CSV ZIP, PDF, Bundle ZIP)",
        key=f"regen_{selected}",
        type="primary",
    ):
        try:
            formats = ["json", "csv", "pdf"]
            infer_integrity = report["evidence_integrity"]["status"]
            if infer_integrity != "FAILED":
                formats.append("zip")
            outputs = app.export(selected, formats=formats)
            st.session_state["report_export_notice"] = (
                f"Generated {len(outputs)} local export(s) for investigation {selected} "
                f"in {app.settings.reports_dir / selected}. Historical versions were not modified."
            )
            st.rerun()
        except EvidenceIntegrityError as exc:
            st.error(f"Export refused because evidence integrity failed: {exc}")
        except Exception as exc:
            st.error(f"Export failed: {type(exc).__name__}: {exc}")

    with st.expander("Integration JSON preview (current read)", expanded=False):
        st.json(report, expanded=False)
    with st.expander("Recorded credit usage (this investigation)", expanded=False):
        usage = report["collection"]["credit_usage"]
        _dataframe(
            [
                {
                    "evidence_id": item.get("evidence_id"),
                    "endpoint": item.get("endpoint"),
                    "retrieved_at": item.get("retrieved_at"),
                    "credits_charged": item.get("credits_charged"),
                    "credits_remaining": item.get("credits_remaining"),
                    "credits_source": item.get("credits_source"),
                }
                for item in usage.get("requests") or []
            ],
            empty_note="No credit metadata recorded for this investigation.",
        )
        st.caption(
            f"Total recorded charged: {usage.get('total_charged')} · latest recorded remaining: "
            f"{usage.get('latest_remaining')} · {usage.get('basis')}"
        )


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------
def main() -> None:
    st.set_page_config(
        page_title="DoSec TargetForge — X OSINT",
        page_icon="🛰️",
        layout="wide",
        initial_sidebar_state="expanded",
    )
    _inject_css()
    _apply_pending_navigation()
    app = _get_app()
    selected, page = _render_sidebar(app)
    report, error = _load_report(app, selected)
    if error:
        st.error(error)

    if page == "Overview":
        page_overview(app, selected, report)
    elif page == "New Investigation":
        page_new_investigation(app)
    elif page == "Investigation Details":
        page_details(app, selected, report)
    elif page == "Profile & Posts":
        page_profile_and_posts(report, selected)
    elif page == "Relationship Graph":
        page_graph(app, report, selected)
    elif page == "Content Intelligence":
        page_content(report, selected)
    elif page == "Findings & Exposure":
        page_findings(report, selected)
    elif page == "Evidence & Provenance":
        page_evidence(app, report, selected)
    elif page == "Reports & Export":
        page_reports(app, report, selected)


if __name__ == "__main__":
    main()
