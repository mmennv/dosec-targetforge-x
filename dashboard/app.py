"""DoSec TargetForge — Unified X OSINT Dashboard (Streamlit).

Ten pages over the same local SQLite/evidence model used by the CLI and
FastAPI service:

A. Overview          B. New Investigation   C. Investigation Details
D. Profile & Posts   E. Relationship Graph  F. Content Intelligence
G. Findings & Exposure H. Evidence & Provenance I. Reports & Export   J. Network Intelligence

Read paths never contact a provider. Only the deliberate form submission on
"New Investigation" can start live collection, and it is protected by a local
idempotency key plus cooldown/budget guards in the collection service.
Reopening an existing investigation is always local and spends no credits.
"""

from __future__ import annotations

import hashlib
import html
import importlib
import json
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional
from urllib.parse import urlsplit

import altair as alt
import pandas as pd
import streamlit as st

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DASHBOARD_DIR = Path(__file__).resolve().parent
for _path in (PROJECT_ROOT, DASHBOARD_DIR):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

from components import local_import, network_pilot, xcli
from components.graph_view import render_relationship_graph  # noqa: E402
from targetforge_x.application import Application  # noqa: E402
from targetforge_x.collection.normalizer import validate_limit, validate_username  # noqa: E402
from targetforge_x.collection.service import DATASET_NAMES, LiveGuardError  # noqa: E402
from targetforge_x.config import APP_VERSION, SCHEMA_VERSION, get_settings  # noqa: E402
from targetforge_x.evidence import EvidenceIntegrityError  # noqa: E402

from targetforge_x.network.analytics import analyze as analyze_network, build_follow_graph, compare as compare_network
from targetforge_x.network.storage import NetworkStore
from targetforge_x.network.synthetic import demo_snapshot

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
    "Network Intelligence",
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

# Semantic palette shared by Altair charts and HTML status elements. Values are
# chosen for AA contrast on white chart/card surfaces.
STATUS_LABELS = {
    "FULL_LIVE_SUCCESS": "Full live success",
    "PARTIAL_LIVE_SUCCESS": "Partial live success",
    "BLOCKED": "Blocked",
    "FAILED": "Failed",
    "EVIDENCE_INTEGRITY_FAILED": "Evidence integrity failed",
    "NO_LIVE_DATA": "No live data",
    "RUNNING": "Running",
}
STATUS_COLORS = {
    "FULL_LIVE_SUCCESS": "#15803d",
    "PARTIAL_LIVE_SUCCESS": "#b45309",
    "BLOCKED": "#b91c1c",
    "FAILED": "#b91c1c",
    "EVIDENCE_INTEGRITY_FAILED": "#b91c1c",
    "NO_LIVE_DATA": "#475569",
    "RUNNING": "#1d4ed8",
}
KIND_LABELS = {
    "original": "Original",
    "repost": "Repost",
    "quote": "Quote",
    "repost_of_quote": "Repost of quote",
    "reply": "Reply",
    "unclassified": "Unclassified",
}
KIND_COLORS = {
    "original": "#2563eb",
    "repost": "#0369a1",
    "quote": "#7c3aed",
    "repost_of_quote": "#b45309",
    "reply": "#047857",
    "unclassified": "#64748b",
}
CHART_AXIS = alt.Axis(
    labelColor="#334155",
    titleColor="#0f172a",
    gridColor="#e2e8f0",
    domainColor="#cbd5e1",
    tickColor="#cbd5e1",
    labelFontSize=11,
    titleFontSize=11,
    titleFontWeight="bold",
    titlePadding=10,
    labelPadding=4,
)


def _style_chart(chart: alt.TopLevelMixin) -> alt.TopLevelMixin:
    """Apply the single light chart theme used by every dashboard page."""

    return (
        chart.properties(background="#ffffff")
        .configure(background="#ffffff")
        .configure_view(strokeOpacity=0)
        .configure_axis(**CHART_AXIS.to_dict())
        .configure_legend(
            labelColor="#334155",
            titleColor="#0f172a",
            titleFontWeight="bold",
            labelFontSize=11,
            titleFontSize=11,
            padding=8,
        )
        .configure_title(color="#0f172a", fontWeight="bold", anchor="start")
    )


def _show_chart(chart: alt.TopLevelMixin) -> None:
    st.altair_chart(_style_chart(chart), width="stretch", theme=None)


def _kind_scale(domain: list[str]) -> alt.Scale:
    return alt.Scale(
        domain=domain,
        range=[KIND_COLORS.get(kind, "#64748b") for kind in domain],
    )


def _status_scale(domain: list[str]) -> alt.Scale:
    return alt.Scale(
        domain=domain,
        range=[STATUS_COLORS.get(status, "#475569") for status in domain],
    )


def _compact_urls(urls: list[str], *, limit: int = 2) -> str:
    """Render source links compactly while keeping the full URL accessible."""

    if not urls:
        return '<span class="tf-muted">None</span>'
    shown = []
    for index, url in enumerate(urls[:limit], start=1):
        label = "Source" if len(urls) == 1 else f"Source {index}"
        display = str(url)
        try:
            parsed = urlsplit(display)
            allowed = (
                parsed.scheme in {"http", "https"} and parsed.hostname and parsed.username is None
                and not any(ch.isspace() or ord(ch) < 32 or ch == "\\" for ch in display)
            )
        except ValueError:
            allowed = False
        if not allowed:
            shown.append('<span class="tf-muted">Invalid source link omitted</span>')
            continue
        if len(display) > 58:
            display = display[:55] + "…"
        shown.append(
            f'<a class="tf-url" href="{_esc(url)}" target="_blank" rel="noopener noreferrer" '
            f'title="{_esc(url)}">{_esc(label)} — {_esc(display)}</a>'
        )
    if len(urls) > limit:
        shown.append(f'<span class="tf-muted">+{len(urls) - limit} more in Technical details</span>')
    return "<br/>".join(shown)


_CSS = """
<style>
  :root {
    --tf-ink: #0f172a;
    --tf-body: #1e293b;
    --tf-muted: #475569;
    --tf-subtle: #64748b;
    --tf-border: #d8e0ea;
    --tf-border-strong: #cbd5e1;
    --tf-card: #ffffff;
    --tf-card-alt: #f8fafc;
    --tf-bg: #f3f6fb;
    --tf-accent: #1d4ed8;
    --tf-accent-soft: #eff6ff;
    --tf-sidebar: #0b1220;
    --tf-sidebar-card: #111c2f;
    --tf-sidebar-ink: #e2e8f0;
    --tf-sidebar-muted: #cbd5e1;
    --tf-sidebar-border: #243247;
    --tf-success-bg: #dcfce7;
    --tf-success-ink: #14532d;
    --tf-warning-bg: #fef3c7;
    --tf-warning-ink: #78350f;
    --tf-danger-bg: #fee2e2;
    --tf-danger-ink: #7f1d1d;
    --tf-info-bg: #dbeafe;
    --tf-info-ink: #1e3a8a;
  }

  /* Tell Streamlit which palette to use for native widgets and the main
     scroll container. The same values live in .streamlit/config.toml. */
  .stApp, [data-testid="stAppViewContainer"] {
    background: var(--tf-bg) !important;
    color: var(--tf-ink) !important;
  }
  [data-testid="stMain"] { background: transparent !important; color: var(--tf-ink) !important; }
  [data-testid="stHeader"] { background: rgba(243, 246, 251, 0.92) !important; }
  [data-testid="stToolbar"] { color: var(--tf-ink) !important; }
  .block-container { padding-top: 4.5rem; padding-bottom: 3rem; max-width: 1440px; }

  h1, h2, h3, h4, h5, h6 { letter-spacing: -0.01em; color: var(--tf-ink); }
  [data-testid="stMarkdownContainer"] { color: var(--tf-body); }
  [data-testid="stMarkdownContainer"] p,
  [data-testid="stMarkdownContainer"] li,
  [data-testid="stMarkdownContainer"] blockquote { color: var(--tf-body); }
  [data-testid="stMarkdownContainer"] h1,
  [data-testid="stMarkdownContainer"] h2,
  [data-testid="stMarkdownContainer"] h3,
  [data-testid="stMarkdownContainer"] h4 { color: var(--tf-ink); }
  [data-testid="stMarkdownContainer"] strong { color: var(--tf-ink); }
  [data-testid="stCaptionContainer"] { color: var(--tf-muted) !important; opacity: 1 !important; }
  [data-testid="stCaptionContainer"] code { color: #1e40af; background: #e0eaff; }
  [data-testid="stSidebar"] [data-testid="stCaptionContainer"] code {
    color: #dbeafe; background: var(--tf-sidebar-border);
  }
  [data-testid="stSidebarCollapseButton"] button * { color: var(--tf-sidebar-ink) !important; }
  [data-testid="stSidebar"] label:has(input:focus-visible) {
    outline: 2px solid #93c5fd; outline-offset: 1px;
  }
  [data-testid="stCaptionContainer"] p { color: var(--tf-muted) !important; }
  [data-testid="stSubheader"] { color: var(--tf-ink) !important; }

  /* Widget labels, inputs, tabs, expanders, alerts and metrics: central fixes
     so every Streamlit surface uses the deliberate foreground palette. */
  [data-testid="stWidgetLabel"] label,
  [data-testid="stWidgetLabel"] p,
  label[data-testid="stWidgetLabel"] {
    color: var(--tf-ink) !important;
    font-weight: 600 !important;
    opacity: 1 !important;
  }
  [data-baseweb="input"], [data-baseweb="base-input"], [data-baseweb="textarea"] {
    background: #ffffff !important;
    border-color: var(--tf-border-strong) !important;
  }
  [data-baseweb="input"] input,
  [data-baseweb="base-input"] input,
  [data-baseweb="textarea"] textarea {
    color: var(--tf-ink) !important;
    background: #ffffff !important;
    caret-color: var(--tf-accent) !important;
  }
  [data-baseweb="input"] input::placeholder,
  [data-baseweb="textarea"] textarea::placeholder { color: #64748b !important; opacity: 1 !important; }
  [data-baseweb="select"] > div {
    background: #ffffff !important;
    border-color: var(--tf-border-strong) !important;
    color: var(--tf-ink) !important;
  }
  [data-baseweb="select"] span, [data-baseweb="select"] div { color: var(--tf-ink); }
  [data-baseweb="popover"] [role="listbox"] { background: #ffffff !important; }
  [role="option"] { color: var(--tf-ink) !important; background: #ffffff !important; }
  [role="option"]:hover, [role="option"][aria-selected="true"] { background: var(--tf-accent-soft) !important; }

  button[data-baseweb="tab"] { color: var(--tf-muted) !important; background: transparent !important; }
  button[data-baseweb="tab"] p { color: inherit !important; font-weight: 600; }
  button[data-baseweb="tab"][aria-selected="true"] { color: var(--tf-accent) !important; }
  button[data-baseweb="tab"]:hover { color: var(--tf-ink) !important; }
  div[data-baseweb="tab-highlight"] { background-color: var(--tf-accent) !important; }
  div[data-baseweb="tab-border"] { background-color: var(--tf-border) !important; }

  [data-testid="stExpander"] {
    background: var(--tf-card) !important;
    border: 1px solid var(--tf-border) !important;
    border-radius: 10px !important;
    overflow: hidden;
  }
  [data-testid="stExpander"] summary,
  [data-testid="stExpander"] details > summary {
    background: var(--tf-card-alt) !important;
    color: var(--tf-ink) !important;
    padding: 0.65rem 0.85rem !important;
  }
  [data-testid="stExpander"] summary p,
  [data-testid="stExpander"] summary span,
  [data-testid="stExpander"] summary div { color: var(--tf-ink) !important; font-weight: 600; }
  [data-testid="stExpander"] summary:hover { background: var(--tf-accent-soft) !important; }
  [data-testid="stExpander"] [data-testid="stExpanderDetails"] {
    background: var(--tf-card) !important;
    color: var(--tf-body) !important;
  }

  [data-testid="stMetric"] { background: transparent !important; }
  [data-testid="stMetricLabel"], [data-testid="stMetricLabel"] p {
    color: var(--tf-muted) !important;
    font-weight: 600 !important;
    opacity: 1 !important;
  }
  [data-testid="stMetricValue"] { color: var(--tf-ink) !important; }
  [data-testid="stMetricDelta"] { color: var(--tf-muted) !important; }
  [data-testid="stMetricLabel"] { overflow: visible !important; }
  [data-testid="stMetricLabel"] .stMarkdownEllipsis,
  [data-testid="stMetricLabel"] [data-testid="stMarkdownContainer"] {
    overflow: visible !important; text-overflow: clip !important; white-space: normal !important;
  }
  [data-testid="stMetricLabel"] p {
    font-size: .8rem !important; line-height: 1.3 !important;
    white-space: normal !important; overflow: visible !important; text-overflow: clip !important;
  }
  [data-testid="stMetricValue"] {
    font-size: clamp(1.25rem, 2.2vw, 1.85rem) !important;
    line-height: 1.2 !important; white-space: normal !important;
    overflow: visible !important; text-overflow: clip !important;
  }

  [data-testid="stAlert"] { border-radius: 10px !important; }
  [data-testid="stAlert"] [data-testid="stMarkdownContainer"] p,
  [data-testid="stAlert"] p { color: #0f172a !important; }

  .stButton > button, .stDownloadButton > button,
  [data-testid="stBaseButton-secondary"] {
    color: var(--tf-ink) !important;
    background: #ffffff !important;
    border: 1px solid var(--tf-border-strong) !important;
    border-radius: 9px !important;
    font-weight: 600 !important;
  }
  .stButton > button:hover, .stDownloadButton > button:hover,
  [data-testid="stBaseButton-secondary"]:hover {
    color: var(--tf-accent) !important;
    background: var(--tf-accent-soft) !important;
    border-color: #93c5fd !important;
  }
  .stButton > button[kind="primary"],
  [data-testid="stBaseButton-primary"],
  button[kind="primaryFormSubmit"] {
    color: #ffffff !important;
    background: var(--tf-accent) !important;
    border-color: var(--tf-accent) !important;
  }
  .stButton > button[kind="primary"]:hover,
  [data-testid="stBaseButton-primary"]:hover { background: #1e40af !important; border-color: #1e40af !important; }
  /* Markdown nested in buttons otherwise inherits the body foreground. */
  button [data-testid="stMarkdownContainer"], button [data-testid="stMarkdownContainer"] p {
    color: inherit !important;
  }
  [class*="st-key-reopen_"] button {
    color: var(--tf-success-ink) !important; background: var(--tf-success-bg) !important;
    border-color: #15803d !important;
  }
  [class*="st-key-reopen_"] button:hover { background: #bbf7d0 !important; }
  button[kind="primaryFormSubmit"]:disabled,
  button[kind="secondaryFormSubmit"]:disabled,
  .stButton > button:disabled, .stDownloadButton > button:disabled,
  [data-testid="stBaseButton-secondary"]:disabled, [data-testid="stBaseButton-primary"]:disabled {
    background: #e2e8f0 !important;
    color: var(--tf-muted) !important;
    border-color: #cbd5e1 !important;
    opacity: 1 !important;
    cursor: not-allowed !important;
  }
  button:focus-visible, [role="button"]:focus-visible, input:focus-visible,
  textarea:focus-visible, [data-baseweb="select"]:focus-within,
  summary:focus-visible, a:focus-visible {
    outline: 2px solid #2563eb !important;
    outline-offset: 2px !important;
  }

  [data-testid="stJson"] {
    background: var(--tf-card-alt) !important;
    color: var(--tf-ink) !important;
    border: 1px solid var(--tf-border) !important;
    border-radius: 8px !important;
  }
  [data-testid="stCode"], .stCode { background: #0f172a !important; border-radius: 8px !important; }
  [data-testid="stCode"] code, [data-testid="stCode"] pre, .stCode code, .stCode pre {
    color: #e2e8f0 !important;
    background: transparent !important;
  }
  [data-testid="stMarkdownContainer"] code {
    color: #0f172a;
    background: #e8eef7;
    padding: 0.1rem 0.32rem;
    border-radius: 4px;
    font-size: 0.84em;
  }

  /* Dark sidebar — cohesive with the light main canvas. Every interactive
     label is explicitly light so Streamlit's light theme cannot wash it out. */
  section[data-testid="stSidebar"] {
    background: var(--tf-sidebar) !important;
    border-right: 1px solid var(--tf-sidebar-border) !important;
  }
  section[data-testid="stSidebar"] > div,
  section[data-testid="stSidebar"] [data-testid="stSidebarContent"] {
    background: var(--tf-sidebar) !important;
    color: var(--tf-sidebar-ink) !important;
  }
  section[data-testid="stSidebar"] [data-testid="stMarkdownContainer"] { color: var(--tf-sidebar-ink) !important; }
  section[data-testid="stSidebar"] [data-testid="stMarkdownContainer"] p,
  section[data-testid="stSidebar"] [data-testid="stMarkdownContainer"] li,
  section[data-testid="stSidebar"] [data-testid="stMarkdownContainer"] strong,
  section[data-testid="stSidebar"] [data-testid="stMarkdownContainer"] h1,
  section[data-testid="stSidebar"] [data-testid="stMarkdownContainer"] h2,
  section[data-testid="stSidebar"] [data-testid="stMarkdownContainer"] h3,
  section[data-testid="stSidebar"] [data-testid="stMarkdownContainer"] h4 { color: var(--tf-sidebar-ink) !important; }
  section[data-testid="stSidebar"] [data-testid="stCaptionContainer"],
  section[data-testid="stSidebar"] [data-testid="stCaptionContainer"] p { color: var(--tf-sidebar-muted) !important; }
  section[data-testid="stSidebar"] [data-testid="stWidgetLabel"] label,
  section[data-testid="stSidebar"] [data-testid="stWidgetLabel"] p,
  section[data-testid="stSidebar"] label[data-testid="stWidgetLabel"] { color: #cbd5e1 !important; }
  section[data-testid="stSidebar"] [data-testid="stMetricValue"] { color: #f8fafc !important; }
  section[data-testid="stSidebar"] [data-testid="stMetricLabel"] p { color: var(--tf-sidebar-muted) !important; }
  section[data-testid="stSidebar"] [data-baseweb="select"] > div {
    background: var(--tf-sidebar-card) !important;
    border-color: #334155 !important;
    color: #f1f5f9 !important;
  }
  section[data-testid="stSidebar"] [data-baseweb="select"] span,
  section[data-testid="stSidebar"] [data-baseweb="select"] div { color: #f1f5f9 !important; }
  section[data-testid="stSidebar"] [data-baseweb="select"] svg { fill: #cbd5e1 !important; }
  section[data-testid="stSidebar"] [role="radiogroup"] { gap: 0.08rem; }
  section[data-testid="stSidebar"] [role="radiogroup"] label,
  section[data-testid="stSidebar"] [data-baseweb="radio"] {
    border-radius: 8px;
    padding: 0.25rem 0.4rem;
    margin: 0;
  }
  section[data-testid="stSidebar"] [role="radiogroup"] label:hover { background: #16233a !important; }
  section[data-testid="stSidebar"] [role="radiogroup"] label p { color: var(--tf-sidebar-ink) !important; }
  section[data-testid="stSidebar"] [role="radiogroup"] label:has(input:checked) { background: #1e3a8a !important; }
  section[data-testid="stSidebar"] [role="radiogroup"] label:has(input:checked) p { color: #ffffff !important; }
  section[data-testid="stSidebar"] hr { border-color: var(--tf-sidebar-border) !important; }
  section[data-testid="stSidebar"] a { color: #93c5fd !important; }

  /* Reusable dashboard components */
  .tf-hero {
    padding: 1.1rem 1.3rem; border: 1px solid var(--tf-border); border-radius: 14px;
    background: linear-gradient(135deg, #ffffff 0%, #edf3ff 100%);
    margin-bottom: 1.05rem; box-shadow: 0 1px 2px rgba(15, 23, 42, 0.04);
  }
  .tf-hero h1 { margin: 0 0 .28rem 0; font-size: 1.65rem; line-height: 1.2; color: var(--tf-ink); }
  .tf-hero p { margin: 0; color: var(--tf-muted); font-size: .94rem; line-height: 1.55; }
  .tf-card {
    border: 1px solid var(--tf-border); border-radius: 12px; background: var(--tf-card);
    padding: 1rem 1.1rem; margin-bottom: .75rem;
  }
  .tf-card h3, .tf-card h4 { margin: 0 0 .35rem 0; color: var(--tf-ink); }
  .tf-card p { color: var(--tf-body); }
  .tf-muted { color: var(--tf-muted) !important; font-size: .86rem; line-height: 1.5; }
  .tf-small { font-size: .82rem; color: var(--tf-muted); line-height: 1.5; }
  .tf-code {
    font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
    font-size: .78rem; color: var(--tf-ink);
    overflow-wrap: anywhere; word-break: break-word;
  }
  .tf-break { overflow-wrap: anywhere; word-break: break-all; }
  .tf-url {
    display: inline-block; max-width: 100%; overflow-wrap: anywhere; word-break: break-all;
    color: var(--tf-accent); text-decoration: none;
  }
  .tf-url:hover { text-decoration: underline; }
  .tf-pill {
    display: inline-flex; align-items: center; gap: .35rem; padding: .2rem .62rem;
    border-radius: 999px; font-size: .76rem; font-weight: 700; letter-spacing: .02em;
    border: 1px solid transparent; line-height: 1.45; white-space: nowrap;
  }
  .tf-pill--success { background: var(--tf-success-bg); color: var(--tf-success-ink); border-color: #86efac; }
  .tf-pill--warning { background: var(--tf-warning-bg); color: var(--tf-warning-ink); border-color: #fcd34d; }
  .tf-pill--danger { background: var(--tf-danger-bg); color: var(--tf-danger-ink); border-color: #fca5a5; }
  .tf-pill--info { background: var(--tf-info-bg); color: var(--tf-info-ink); border-color: #93c5fd; }
  .tf-pill--neutral { background: #f1f5f9; color: #334155; border-color: #cbd5e1; }
  .tf-pill--purple { background: #ede9fe; color: #4c1d95; border-color: #c4b5fd; }
  .tf-kv {
    display: grid; grid-template-columns: repeat(auto-fit, minmax(190px, 1fr));
    gap: .7rem 1rem; margin: .45rem 0;
  }
  .tf-kv div b {
    display: block; font-size: .71rem; color: var(--tf-muted); text-transform: uppercase;
    letter-spacing: .045em; margin-bottom: .16rem; font-weight: 700;
  }
  .tf-kv div span { font-size: .88rem; color: var(--tf-ink); overflow-wrap: anywhere; word-break: break-word; }
  .tf-note {
    border-left: 4px solid var(--tf-accent); background: var(--tf-card-alt);
    border-radius: 0 8px 8px 0; padding: .65rem .85rem; margin: .55rem 0;
    color: var(--tf-body); font-size: .88rem; line-height: 1.55;
  }
  .tf-note strong { color: var(--tf-ink); }
  .tf-statusbar {
    display: flex; flex-wrap: wrap; gap: .55rem; align-items: center;
    padding: .65rem .85rem; border: 1px solid var(--tf-border); border-radius: 10px;
    background: var(--tf-card-alt); margin-bottom: .8rem;
  }
  .tf-statusbar .tf-status-text { color: var(--tf-body); font-size: .86rem; }
  .tf-step { display: flex; gap: .65rem; align-items: flex-start; padding: .48rem 0; border-bottom: 1px dashed var(--tf-border); }
  .tf-step:last-child { border-bottom: 0; }
  .tf-step-label { font-weight: 650; color: var(--tf-ink); font-size: .88rem; }
  .tf-step-detail { color: var(--tf-muted); font-size: .82rem; line-height: 1.45; }
  .tf-timeline { margin: .3rem 0 .2rem 0; }
  .tf-timeline-item { position: relative; display: flex; gap: .85rem; padding-bottom: 1rem; }
  .tf-timeline-item:last-child { padding-bottom: 0; }
  .tf-timeline-item::before {
    content: ""; position: absolute; left: 12px; top: 26px; bottom: 0;
    width: 2px; background: var(--tf-border);
  }
  .tf-timeline-item:last-child::before { display: none; }
  .tf-timeline-dot {
    width: 26px; height: 26px; min-width: 26px; border-radius: 50%;
    background: var(--tf-accent); color: #ffffff; display: flex; align-items: center;
    justify-content: center; font-size: .78rem; font-weight: 800; z-index: 1;
  }
  .tf-timeline-dot.done { background: #15803d; }
  .tf-timeline-dot.warn { background: #b45309; }
  .tf-timeline-dot.off { background: #64748b; }
  .tf-timeline-body { flex: 1; min-width: 0; }
  .tf-timeline-title { font-weight: 700; color: var(--tf-ink); font-size: .93rem; margin-bottom: .18rem; }
  .tf-timeline-detail { color: var(--tf-muted); font-size: .84rem; line-height: 1.5; }
  .tf-workflow {
    display: grid; grid-template-columns: repeat(auto-fit, minmax(200px, 1fr));
    gap: .6rem; margin: .2rem 0 .9rem 0;
  }
  .tf-workflow-step {
    border: 1px solid var(--tf-border); border-radius: 10px; background: var(--tf-card);
    padding: .65rem .75rem;
  }
  .tf-workflow-step .num {
    display: inline-flex; width: 22px; height: 22px; border-radius: 50%;
    background: var(--tf-info-bg); color: var(--tf-info-ink); align-items: center;
    justify-content: center; font-size: .76rem; font-weight: 800; margin-bottom: .3rem;
  }
  .tf-workflow-step .label { display: block; color: var(--tf-ink); font-weight: 700; font-size: .84rem; }
  .tf-workflow-step .detail { display: block; color: var(--tf-muted); font-size: .78rem; line-height: 1.4; margin-top: .15rem; }
  .tf-post-card { border: 1px solid var(--tf-border); border-radius: 10px; padding: .8rem .9rem; margin-bottom: .65rem; background: var(--tf-card); }
  .tf-post-head { display: flex; flex-wrap: wrap; gap: .45rem; align-items: center; margin-bottom: .4rem; }
  .tf-post-text { white-space: pre-wrap; color: var(--tf-body); font-size: .92rem; line-height: 1.55; margin: .35rem 0 .5rem 0; overflow-wrap: anywhere; }
  .tf-post-meta { display: flex; flex-wrap: wrap; gap: .45rem .75rem; color: var(--tf-muted); font-size: .8rem; }
  .tf-chip {
    display: inline-block; border: 1px solid var(--tf-border); background: var(--tf-card-alt);
    color: var(--tf-body); border-radius: 999px; padding: .12rem .5rem; font-size: .76rem;
    line-height: 1.4; overflow-wrap: anywhere;
  }
  .tf-sha { font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: .76rem; overflow-wrap: anywhere; word-break: break-all; color: var(--tf-ink); }
  .tf-empty { border: 1px dashed var(--tf-border-strong); border-radius: 10px; padding: .8rem; background: var(--tf-card-alt); color: var(--tf-muted); font-size: .88rem; }
  .tf-report-title { display: flex; flex-wrap: wrap; gap: .5rem; align-items: center; margin-bottom: .3rem; }
  .tf-report-title .name { color: var(--tf-ink); font-weight: 750; font-size: 1.02rem; }
  .tf-actions { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: .5rem; margin-top: .55rem; }
  /* Sidebar helpers: never let the light-content component palette leak
     into the dark sidebar. */
  section[data-testid="stSidebar"] .tf-muted { color: var(--tf-sidebar-muted) !important; }
  section[data-testid="stSidebar"] .tf-code { color: var(--tf-sidebar-ink) !important; }
  section[data-testid="stSidebar"] [data-testid="stMarkdownContainer"] > div { color: var(--tf-sidebar-ink); }
  section[data-testid="stSidebar"] .tf-side-brand {
    padding: .1rem 0 .35rem 0; border-bottom: 1px solid var(--tf-sidebar-border);
    margin-bottom: .35rem;
  }
  section[data-testid="stSidebar"] .tf-side-brand .name {
    font-size: 1.12rem; font-weight: 800; letter-spacing: -.01em; color: #f8fafc;
  }
  section[data-testid="stSidebar"] .tf-side-brand .meta {
    color: var(--tf-sidebar-muted); font-size: .78rem; line-height: 1.5; margin-top: .18rem;
  }
  section[data-testid="stSidebar"] [data-baseweb="radio"] p,
  section[data-testid="stSidebar"] [role="radiogroup"] label p { font-size: .9rem; }
  section[data-testid="stSidebar"] label[data-baseweb="radio"]:has(input:checked) p { color: #ffffff !important; font-weight: 700; }
  section[data-testid="stSidebar"] [data-testid="stSidebarCollapseButton"] button,
  section[data-testid="stSidebar"] [data-testid="stSidebarCollapseButton"] svg,
  section[data-testid="stSidebar"] [data-testid="collapsedControl"] svg { color: #cbd5e1 !important; fill: #cbd5e1 !important; }
  [data-testid="stDataFrame"] { border: 1px solid var(--tf-border); border-radius: 10px; overflow: hidden; }
  [data-testid="stExpander"] { margin-bottom: .45rem; }
  details summary { cursor: pointer; }
  details summary:focus-visible { outline: 2px solid #2563eb; outline-offset: 2px; }

  /* Readable post, finding and analyst-review cards */
  .tf-post-actor { color: var(--tf-ink); font-weight: 650; font-size: .86rem; }
  .tf-post-attribution {
    color: var(--tf-body); background: var(--tf-card-alt); border: 1px solid var(--tf-border);
    border-radius: 8px; padding: .4rem .55rem; font-size: .8rem; line-height: 1.5; margin: .4rem 0;
  }
  .tf-post-attribution strong { color: var(--tf-ink); }
  .tf-finding-title { font-size: 1.05rem; font-weight: 750; color: var(--tf-ink); line-height: 1.35; }
  .tf-finding-card .tf-note { margin: .55rem 0; }
  .tf-list { margin: .3rem 0 .3rem 1.1rem; padding: 0; color: var(--tf-body); font-size: .86rem; line-height: 1.55; }
  .tf-list li { margin: .18rem 0; }
  .tf-review-card { border: 1px solid var(--tf-border); border-left: 4px solid var(--tf-accent); border-radius: 10px; background: var(--tf-card); padding: .85rem 1rem; margin-bottom: .7rem; }
  .tf-review-card h4 { margin: 0 0 .35rem 0; color: var(--tf-ink); }
  .tf-inline-label { font-size: .71rem; font-weight: 700; color: var(--tf-muted); text-transform: uppercase; letter-spacing: .045em; margin-right: .25rem; }
  .tf-evidence-id { font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: .76rem; background: #eef2f7; border: 1px solid var(--tf-border); border-radius: 6px; padding: .1rem .38rem; color: var(--tf-ink); overflow-wrap: anywhere; display: inline-block; margin: 0 .25rem .25rem 0; }
  .tf-workflow-step .num.done { background: var(--tf-success-bg); color: var(--tf-success-ink); }
  .tf-workflow-step .num.warn { background: var(--tf-warning-bg); color: var(--tf-warning-ink); }
  @media (max-width: 900px) {
    .tf-workflow { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  }
  @media (max-width: 760px) {
    .block-container { padding: 4.5rem .75rem 2rem .75rem; }
    .tf-hero { padding: .9rem 1rem; }
    .tf-hero h1 { font-size: 1.35rem; }
    .tf-workflow { grid-template-columns: 1fr; }
    .tf-actions { grid-template-columns: 1fr; }
    .tf-kv { grid-template-columns: 1fr; }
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


def _metric_row(
    items: list[tuple[str, Any, Optional[str]]], *, per_row: Optional[int] = None
) -> None:
    """Render metric cards; longer rows or long unbroken labels wrap for narrow screens."""

    if per_row:
        rows = [items[index : index + per_row] for index in range(0, len(items), per_row)]
    else:
        longest_token = max(
            (len(part) for label, _, _ in items for part in str(label).split()),
            default=0,
        )
        if len(items) > 4:
            rows = [items[index : index + 3] for index in range(0, len(items), 3)]
        elif longest_token > 14 and len(items) > 1:
            rows = [items[index : index + 2] for index in range(0, len(items), 2)]
        else:
            rows = [items]
    for row in rows:
        columns = st.columns(len(row))
        for column, (label, value, help_text) in zip(columns, row):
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
    """Compact, honest status strip instead of repeating large success banners."""

    status = report.get("report_status") or "UNKNOWN"
    integrity = (report.get("evidence_integrity") or {}).get("status") or "UNKNOWN"
    latest_run = (report.get("collection") or {}).get("latest_run") or {}
    message = latest_run.get("error_message") or ""
    if status == "FULL_LIVE_SUCCESS":
        summary = "Stored run completed. The integrity badge reflects local checks of retained evidence."
    elif status == "PARTIAL_LIVE_SUCCESS":
        summary = "Partial live collection — only part of the requested dataset was retained. Review coverage and limitations."
    elif status == "BLOCKED":
        summary = "Live collection is blocked — no provider request was permitted and no records were fabricated."
    elif status == "EVIDENCE_INTEGRITY_FAILED":
        summary = "Evidence integrity verification failed — derived graph, content and findings are withheld by the builder."
    elif status == "FAILED":
        summary = f"Collection failed: {message or 'see collection run details'}"
    else:
        summary = f"Report status: {status}" + (f" — {message}" if message else "")
    st.markdown(
        f'<div class="tf-statusbar">{status_pill(status)}'
        f'{status_pill("Integrity: " + integrity.replace("_", " "), tone="success" if integrity == "VERIFIED" else ("danger" if integrity == "FAILED" else "neutral"))}'
        f'<span class="tf-status-text">{_esc(summary)}</span></div>',
        unsafe_allow_html=True,
    )
    if status in {"BLOCKED", "FAILED", "EVIDENCE_INTEGRITY_FAILED"}:
        if status == "EVIDENCE_INTEGRITY_FAILED":
            st.error(summary, icon="🚨")
        elif status == "FAILED":
            st.error(summary, icon="❌")
        else:
            st.warning(summary, icon="⛔")
    if message and status not in {"FAILED", "BLOCKED"}:
        with st.expander("Latest collection message", expanded=False):
            st.write(message)


def _empty_page(message: str) -> None:
    st.info(message, icon="ℹ️")


# ---------------------------------------------------------------------------
# Application / state helpers
# ---------------------------------------------------------------------------
@st.cache_resource(max_entries=1)
def _application(data_dir: str, db_path: str, reports_dir: str, builder_revision: str) -> Application:
    # Streamlit can rerun this script without watching the sibling targetforge_x
    # package. Refresh the two by-value imports only when the loaded code is stale.
    from targetforge_x import application, reporting
    from targetforge_x.reporting import builder

    if getattr(builder, "SOURCE_REVISION", None) != builder_revision:
        importlib.reload(builder)
    if reporting.build_report is not builder.build_report:
        importlib.reload(reporting)
    if application.build_report is not builder.build_report:
        importlib.reload(application)
    return application.Application.build(data_dir=data_dir, db_path=db_path, reports_dir=reports_dir)


def _get_app() -> Application:
    settings = get_settings()
    source = PROJECT_ROOT / "targetforge_x" / "reporting" / "builder.py"
    return _application(
        str(settings.data_dir), str(settings.db_path), str(settings.reports_dir),
        hashlib.sha256(source.read_bytes()).hexdigest(),
    )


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
        '<div class="tf-side-brand">'
        '<div class="name">DoSec TargetForge</div>'
        f'<div class="meta">X OSINT Module · v{_esc(APP_VERSION)} · '
        f'<span class="tf-code">{_esc(SCHEMA_VERSION)}</span></div>'
        "</div>",
        unsafe_allow_html=True,
    )

    investigations = app.repository.list_investigations()
    ids = [inv.investigation_id for inv in investigations]
    short_status = {"FULL_LIVE_SUCCESS": "Full", "PARTIAL_LIVE_SUCCESS": "Partial"}
    labels = {
        inv.investigation_id: (
            f"@{inv.target_username} · {short_status.get(inv.status.value, inv.status.value.title())} · {inv.investigation_id[-6:]}"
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
        st.sidebar.caption("No provider investigations. Use New Investigation to import files or review live options.")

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
            f"Historical observation: {format_timestamp(last.get('retrieved_at'))} · "
            f"provider `{last.get('provider')}`"
        )
        if ledger.get("total_verified_charged") is not None:
            st.sidebar.caption(
                f"Verified historical consumption: **{ledger.get('total_verified_charged')}** credits "
                f"over {ledger.get('verified_request_count', 0)} request(s)."
            )
    else:
        st.sidebar.caption("No recorded credit observation in retained verified evidence.")
    st.sidebar.caption("Read from retained evidence only — never refreshed online.")

    st.sidebar.divider()
    st.sidebar.markdown("**Provider configuration**")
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
    st.markdown(
        '<div class="tf-note"><strong>Historical observations, not live telemetry:</strong> '
        'investigation statuses, credit balances and consumption shown here are read from retained '
        'SQLite records and verified evidence. Nothing on this page contacts a provider or refreshes a balance.</div>',
        unsafe_allow_html=True,
    )

    # Status distribution chart from real rows
    status_domain = [status for status, _ in sorted(status_counts.items())]
    status_rows = [
        {
            "report_status": status,
            "status_label": STATUS_LABELS.get(status, status.replace("_", " ").title()),
            "investigations": count,
        }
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
                y=alt.Y("status_label:N", title=None, sort="-x"),
                x=alt.X("investigations:Q", title="Investigations", axis=alt.Axis(format="d", tickMinStep=1)),
                color=alt.Color(
                    "report_status:N",
                    scale=_status_scale(status_domain),
                    legend=None,
                ),
                tooltip=[
                    alt.Tooltip("status_label:N", title="Report status"),
                    alt.Tooltip("investigations:Q", title="Investigations"),
                ],
            )
            .properties(height=max(150, 48 * len(status_rows)))
        )
        _show_chart(chart)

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
                    ("Stored interactions", counts.get("interactions", 0), None),
                    ("Findings", counts.get("findings", 0), None),
                    ("Evidence", counts.get("evidence", 0), None),
                ],
                per_row=2,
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
        "Validate a public X handle, review the permitted scope and credit preflight, then explicitly choose to open stored results or start a new live collection. Reruns never start live collection.",
    )
    st.markdown(
        '<div class="tf-workflow" aria-label="Four-step investigation workflow">'
        '<div class="tf-workflow-step"><span class="num">1</span>'
        '<span class="label">Enter target</span>'
        '<span class="detail">Type a public @handle or x.com profile URL. Normalization happens locally only.</span></div>'
        '<div class="tf-workflow-step"><span class="num">2</span>'
        '<span class="label">Review normalized scope</span>'
        '<span class="detail">Confirm the normalized handle, canonical profile URL, maximum posts and scope notes. No network call is made.</span></div>'
        '<div class="tf-workflow-step"><span class="num">3</span>'
        '<span class="label">Review provider &amp; credit cost</span>'
        '<span class="detail">Check provider status and the estimate — shown only when reliable, otherwise explicitly “Estimate unavailable”. Recorded balance is historical.</span></div>'
        '<div class="tf-workflow-step"><span class="num">4</span>'
        '<span class="label">Open stored or deliberately start live</span>'
        '<span class="detail">“Open Stored Investigation — 0 API Credits” is always local. “Start New Live Collection — Credits May Be Consumed” requires explicit confirmation.</span></div>'
        '</div>',
        unsafe_allow_html=True,
    )
    capabilities = app.router.capability_matrix()
    provider_options: list[Optional[str]] = [None] + [cap.provider_id for cap in capabilities]
    provider_labels = {None: "Auto — first permitted provider"}
    for cap in capabilities:
        provider_labels[cap.provider_id] = f"{cap.provider_id} — {cap.status.value}"

    st.subheader("1 · Enter target and scope")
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
        index=1 if len(capabilities) == 1 else 0,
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

    available_live = [
        cap
        for cap in capabilities
        if cap.status.value in {"AVAILABLE", "PARTIAL"}
        and cap.source_kind not in {"none", "test_fixture_only"}
    ]
    has_xfetch = any(cap.provider_id == "xfetch-api-v1" for cap in capabilities)
    if not available_live:
        if not has_xfetch:
            st.info(
                "Live collection is not configured in this dashboard process. The optional xfetch provider is "
                "registered only when XFETCH_API_KEY is present in the process environment; this dashboard never "
                "asks for, displays, logs or stores the key. This is a local configuration/gating state, not a "
                "claim that a provider is broken. You can still review the local preflight, record a blocked "
                "request (0 credits, no live data), or reopen stored investigations at 0 API credits.",
                icon="ℹ️",
            )
        else:
            st.info(
                "A live provider is registered but is not currently permitted or available for live starts in "
                "this process. Review the provider status and capability matrix below; this local gating state "
                "does not by itself mean the provider is down. Stored investigations remain available at 0 API credits.",
                icon="ℹ️",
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
            preflight = app.credit_preflight(username_raw, limit=int(limit), provider_id=selected_provider)
        except ValueError as exc:
            st.error(f"Preflight failed: {exc}")
            preflight = None
        if preflight:
            _render_preflight(preflight, limit=int(limit))
            _render_start_form(app, normalized, int(limit), selected_provider, scope, preflight)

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
        st.markdown(
            '<div class="tf-note"><strong>Open Stored Investigation — 0 API Credits.</strong> '
            'Reopening a stored investigation reads SQLite and retained evidence only: it makes no provider '
            'request, spends 0 API credits and does not refresh data. Old results are never presented as fresh. '
            'Starting a new live investigation below creates a separate investigation and may spend credits.</div>',
            unsafe_allow_html=True,
        )
        for item in existing:
            counts = item.get("records_collected") or {}
            cols = st.columns([4, 1.4])
            with cols[0]:
                st.markdown(
                    f'<div style="padding:.35rem 0">{status_pill(item["status"])} '
                    f'<span class="tf-code">{_esc(item["investigation_id"])}</span><br/>'
                    f'<span class="tf-muted">@{_esc(item["target_username"])} · provider {_esc(item.get("provider") or "—")} · '
                    f'accounts {counts.get("accounts", 0)} · posts {counts.get("posts", 0)} · '
                    f'evidence {counts.get("evidence", 0)} · created {_esc(format_timestamp(item.get("created_at")))}</span></div>',
                    unsafe_allow_html=True,
                )
            with cols[1]:
                if st.button(
                    "Open stored (0 credits) — local only",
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
    preflight: dict[str, Any],
) -> None:
    # Keep the key stable across reruns of one reviewed request. A changed
    # scope, target, limit or provider requires fresh confirmation.
    live_possible = bool(preflight.get("live_start_possible"))
    context = (
        _new_form_key(normalized, limit, selected_provider),
        preflight.get("provider_id"), scope.strip(), live_possible,
    )
    stored_context = st.session_state.get("new_inv_key_context")
    stored_key = st.session_state.get("new_inv_idempotency_key")
    if not stored_key or stored_context != context:
        st.session_state["new_live_confirm"] = False
        st.session_state["new_inv_idempotency_key"] = f"ui_{uuid.uuid4().hex}"
        st.session_state["new_inv_key_context"] = context

    busy = bool(st.session_state.get("live_submit_inflight"))

    st.subheader(
        "Start New Live Collection — Credits May Be Consumed"
        if live_possible
        else "Start action — live collection currently blocked (0 credits)"
    )
    if not live_possible:
        blocker = (preflight.get("collection_plan") or {}).get("timeline_blocker")
        st.warning(
            blocker or "No permitted live provider is currently available. Submitting records the request and "
            "an honest BLOCKED status; it collects no records and spends no credits."
        )
        st.caption(
            "This form cannot contact a provider in the current state. Opening a stored investigation above "
            "remains the zero-credit path and never refreshes data."
        )
    else:
        st.error(
            "Live start: this will contact the selected provider and may spend credits. "
            "Use 'Open stored' above to inspect existing results without any provider call.",
            icon="⚠️",
        )
    confirmed = live_possible and st.checkbox(
        "I confirm this is a deliberate live start. I understand it creates a new stored investigation, "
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

    if live_possible and not confirmed:
        st.error("Review the updated request and confirm before starting live collection.")
        return
    st.session_state["live_submit_inflight"] = True
    try:
        outcome = app.investigate(
            normalized,
            limit=limit,
            scope=scope.strip() or None,
            provider_id=selected_provider,
            idempotency_key=st.session_state.get("new_inv_idempotency_key"),
            dataset_limits=(
                {name: 1 if name == "profile" else limit for name in DATASET_NAMES}
                if preflight.get("provider_id") == "xfetch-api-v1" else None
            ),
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
        f'<div class="tf-card"><div class="tf-kv">'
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
        f'</div></div>',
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
            ("Stored interactions", counts.get("interactions", 0), None),
            ("Graph nodes", graph_meta.get("node_count", 0), None),
            ("Selected graph edges", graph_meta.get("edge_count", 0), None),
            ("Evidence", counts.get("evidence", 0), None),
        ]
    )

    # Workflow timeline with real statuses
    st.subheader("Workflow state")
    integrity_status = report["evidence_integrity"]["status"]
    artifacts = app.report_artifacts(selected)
    deliverables = [a for a in artifacts if a.get("deliverable")]
    report_status = report["report_status"]
    collection_state = "done" if report_status == "FULL_LIVE_SUCCESS" else ("warn" if report_status in {"PARTIAL_LIVE_SUCCESS", "BLOCKED", "FAILED", "EVIDENCE_INTEGRITY_FAILED"} else "off")
    integrity_state = "done" if integrity_status == "VERIFIED" else ("warn" if integrity_status == "FAILED" else "off")
    has_posts = bool(report["analysis"]["content"].get("total_posts"))
    has_edges = bool(graph_meta.get("edge_count"))
    steps = [
        ("Scope stored", "done", status_pill("STORED", tone="info"), f"@{inv['target_username']} · limit {report['scope']['requested_limit']} · created {format_timestamp(inv.get('created_at'))}"),
        (
            "Collection",
            collection_state,
            status_pill(report_status),
            f"provider {inv.get('provider') or '—'} · investigation status {inv.get('status')}",
        ),
        (
            "Evidence integrity",
            integrity_state,
            status_pill(integrity_status, label=integrity_status.replace("_", " ")),
            f"{report['evidence_integrity']['verified_count']}/{report['evidence_integrity']['evidence_count']} records verified locally",
        ),
        (
            "Content & corrections analysis",
            "done" if has_posts else "off",
            status_pill("AVAILABLE" if has_posts else "EMPTY", tone="success" if has_posts else "neutral"),
            (report.get("analysis", {}).get("corrections") or {}).get("version", "No correction layer applied"),
        ),
        (
            "Relationship graph",
            "done" if has_edges else "off",
            status_pill(f"{graph_meta.get('edge_count', 0)} edges", tone="info" if has_edges else "neutral"),
            f"edge verification: {graph_meta.get('edge_verification', 'persisted_evidence_assertions')}",
        ),
        (
            "Findings",
            "done" if report["findings"] else "off",
            status_pill(f"{len(report['findings'])} finding(s)", tone="purple" if report["findings"] else "neutral"),
            "Classifications require analyst review; no automated exposure conclusion is made here.",
        ),
        (
            "Generated reports",
            "done" if deliverables else "off",
            status_pill(f"{len(deliverables)} deliverable(s)", tone="success" if deliverables else "neutral"),
            "Existing files are listed read-only; explicit export actions live on the Reports & Export page.",
        ),
    ]
    timeline_html = "".join(
        f'<div class="tf-timeline-item">'
        f'<div class="tf-timeline-dot {state}">{index}</div>'
        f'<div class="tf-timeline-body">'
        f'<div class="tf-timeline-title">{_esc(title)}</div>'
        f'<div>{pill_html}</div>'
        f'<div class="tf-timeline-detail">{_esc(detail)}</div>'
        f'</div></div>'
        for index, (title, state, pill_html, detail) in enumerate(steps, start=1)
    )
    st.markdown(f'<div class="tf-card"><div class="tf-timeline">{timeline_html}</div></div>', unsafe_allow_html=True)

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
def _timeline_actor(post: dict[str, Any]) -> str:
    if post.get("author_username"):
        return f"@{post['author_username']}"
    return f"Account ID {post['author_account_id']}" if post.get("author_account_id") else "Unknown"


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
                username = account.get("username") or "unknown"
                display_name = account.get("display_name") or "No display name returned"
                source_url = account.get("source_url")
                profile_summary = (
                    '<div class="tf-card">'
                    '<div class="tf-post-head">'
                    f'<span class="tf-finding-title">@{_esc(username)}</span>'
                    f'<span class="tf-muted">{_esc(display_name)}</span>'
                    f'{status_pill("verified=true" if account.get("verified") else "verified=false", tone="success" if account.get("verified") else "neutral")}'
                    f'{status_pill("protected=true" if account.get("protected") else "protected=false", tone="danger" if account.get("protected") else "neutral")}'
                    '</div>'
                    f'<p class="tf-post-text">{_esc(account.get("bio") or "No biography returned by the source.")}</p>'
                    '<div class="tf-kv">'
                    f'<div><b>Source URL</b><span>{_compact_urls([source_url] if source_url else [])}</span></div>'
                    f'<div><b>Collected at</b><span>{_esc(format_timestamp(account.get("collected_at")))}</span></div>'
                    f'<div><b>Provider</b><span class="tf-code">{_esc(account.get("provider") or "—")}</span></div>'
                    f'<div><b>Evidence ID</b><span class="tf-code tf-break">{_esc(account.get("evidence_id") or "—")}</span></div>'
                    f'<div><b>Account ID</b><span class="tf-code">{_esc(account.get("account_id") or "—")}</span></div>'
                    f'<div><b>Verification type</b><span>{_esc(display_value(account.get("verification_type")))}</span></div>'
                    '</div></div>'
                )
                st.markdown(profile_summary, unsafe_allow_html=True)

                metrics = account.get("metrics") or {}
                st.markdown("**Public metrics returned by the source**")
                if metrics:
                    metric_items = [(key.replace("_", " ").title(), value, None) for key, value in metrics.items()]
                    _metric_row(metric_items[:6])
                    if len(metric_items) > 6:
                        _dataframe([{"metric": key, "value": value} for key, value in metrics.items()])
                else:
                    st.caption("No public metrics were returned by the source.")

                with st.expander("Profile fields & provenance (technical)", expanded=False):
                    st.caption(
                        "Exact fields retained from the source response, including URLs and timestamps. "
                        "Profile source URLs are links to the public profile; the dashboard does not fetch them."
                    )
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
        if posts and report["evidence_integrity"]["status"] == "VERIFIED":
            published = [datetime.fromisoformat(p["published_at"]) for p in posts if p.get("published_at")]
            coverage = report["coverage"]
            available = sum(p["available_posts"] or 0 for p in coverage["response_pages"] if p["role"] == "posts")
            newest = format_timestamp(max(published).isoformat()) if published else "Unknown"
            st.caption(f"Newest retained publication · {newest} · {len(posts)} stored · "
                       f"{available or 'Unknown'} returned across timeline pages · "
                       f"Stop reason · {coverage.get('pagination_stop') or 'Unknown'}. "
                       "Retrieval time does not establish timeline freshness.")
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
        kind_options = ["All"] + [k for k in ("original", "repost", "quote", "repost_of_quote", "reply", "unclassified") if summary.get(k)]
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
        st.caption(
            f"Showing {len(filtered)} of {len(posts)} stored posts. Filters run locally over SQLite records and make no network call."
        )

        # Publication time chart from real timestamps
        time_rows = []
        for post in posts:
            published = post.get("published_at") or post.get("created_at")
            if published:
                try:
                    time_rows.append(
                        {
                            "date": pd.to_datetime(published, utc=True).strftime("%Y-%m-%d"),
                            "kind": (post.get("post_classification") or {}).get("kind", "unclassified"),
                        }
                    )
                except (ValueError, TypeError):
                    continue
        chart_col1, chart_col2 = st.columns(2, gap="large")
        with chart_col1:
            st.markdown("**Posts over time**")
            if time_rows:
                time_df = pd.DataFrame(time_rows)
                time_df["kind_label"] = time_df["kind"].map(lambda value: KIND_LABELS.get(value, value.replace("_", " ").title()))
                day_counts = time_df.groupby(["date", "kind", "kind_label"]).size().reset_index(name="posts")
                present_kinds = [kind for kind in ("original", "repost", "quote", "repost_of_quote", "reply", "unclassified") if kind in set(day_counts["kind"])]
                day_counts["kind"] = pd.Categorical(day_counts["kind"], categories=present_kinds, ordered=True)
                day_counts = day_counts.sort_values(["date", "kind"])
                chart = (
                    alt.Chart(day_counts)
                    .mark_bar(cornerRadiusTopRight=3, cornerRadiusBottomRight=3)
                    .encode(
                        x=alt.X(
                            "date:O",
                            title="Publication date (UTC)",
                            sort=None,
                            axis=alt.Axis(labelAngle=-35, labelOverlap="greedy", labelSeparation=4, labelLimit=90),
                        ),
                        y=alt.Y("posts:Q", title="Posts", axis=alt.Axis(format="d", tickMinStep=1)),
                        color=alt.Color(
                            "kind_label:N",
                            title="Classification",
                            scale=alt.Scale(
                                domain=[KIND_LABELS.get(kind, kind) for kind in present_kinds],
                                range=[KIND_COLORS.get(kind, "#64748b") for kind in present_kinds],
                            ),
                        ),
                        order=alt.Order("kind_label:N"),
                        tooltip=[
                            alt.Tooltip("date:O", title="Publication date (UTC)"),
                            alt.Tooltip("kind_label:N", title="Classification"),
                            alt.Tooltip("posts:Q", title="Posts"),
                        ],
                    )
                    .properties(height=260)
                )
                _show_chart(chart)
                st.caption("Publication dates are UTC day values returned in the retained posts.")
            else:
                st.info("No post publication timestamps were returned.")
        with chart_col2:
            st.markdown("**Classification mix**")
            if summary:
                kind_domain = [key for key in ("original", "repost", "quote", "repost_of_quote", "reply", "unclassified") if key in summary]
                kind_rows = [
                    {
                        "kind": key,
                        "kind_label": KIND_LABELS.get(key, key.replace("_", " ").title()),
                        "posts": summary[key],
                    }
                    for key in kind_domain
                ]
                kind_df = pd.DataFrame(kind_rows)
                chart = (
                    alt.Chart(kind_df)
                    .mark_bar(cornerRadiusTopRight=4, cornerRadiusBottomRight=4)
                    .encode(
                        y=alt.Y("kind_label:N", title=None, sort="-x"),
                        x=alt.X("posts:Q", title="Posts", axis=alt.Axis(format="d", tickMinStep=1)),
                        color=alt.Color("kind:N", legend=None, scale=_kind_scale(kind_domain)),
                        tooltip=[
                            alt.Tooltip("kind_label:N", title="Classification"),
                            alt.Tooltip("posts:Q", title="Posts"),
                        ],
                    )
                    .properties(height=260)
                )
                _show_chart(chart)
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
                    "kind": KIND_LABELS.get(classification.get("kind", "unclassified"), classification.get("kind", "unclassified")),
                    "timeline_actor": _timeline_actor(post),
                    "text": (post.get("text") or "")[:140],
                    "likes": metrics.get("like_count"),
                    "replies": metrics.get("reply_count"),
                    "reposts": metrics.get("repost_count"),
                    "quotes": metrics.get("quote_count"),
                    "evidence_id": post.get("evidence_id"),
                }
            )
        _dataframe(post_rows, empty_note="No posts match the current local filter.")

        st.markdown("**Post cards & attribution**")
        st.caption(
            "Timeline actor identifies the outer author when the source provides one. "
            "For reposts and reposts of quotes, the original content author is shown only when the source "
            "exposes it at text level; the original reposted post ID is not inferred when absent. "
            "Expand a card for exact returned fields and technical provenance."
        )
        kind_tones = {
            "original": "info",
            "repost": "info",
            "quote": "purple",
            "repost_of_quote": "warning",
            "reply": "success",
            "unclassified": "neutral",
        }
        for post in filtered:
            classification = post.get("post_classification") or {}
            kind = classification.get("kind") or "unclassified"
            metrics = post.get("metrics") or {}
            timeline_actor = _timeline_actor(post)
            origin = classification.get("repost_origin_username")
            quoted_id = post.get("quoted_post_id")
            attribution_parts = [f"<strong>Timeline actor:</strong> {_esc(timeline_actor)}"]
            if origin and str(origin).casefold() != str(post.get("author_username") or "").casefold():
                attribution_parts.append(
                    f"<strong>Original content author (source-text level only):</strong> @{_esc(origin)} "
                    f"· original reposted post ID available: {_esc(display_value(classification.get('repost_origin_id_available')))}"
                )
            elif origin:
                attribution_parts.append(f"<strong>Original content author (source-text level only):</strong> @{_esc(origin)}")
            elif kind == "quote" and quoted_id:
                attribution_parts.append(
                    "<strong>Original content author:</strong> not returned by the source; only the quoted post reference is known."
                )
            else:
                attribution_parts.append(
                    "<strong>Original content author:</strong> not separately exposed by the source for this classification."
                )
            if quoted_id:
                attribution_parts.append(f"<strong>Quoted post reference:</strong> {_esc(quoted_id)} (ID only; not fetched by the dashboard)")
            if classification.get("attribution_notes"):
                attribution_parts.append(
                    "Attribution limits: " + _esc(" ".join(classification["attribution_notes"]))
                )
            metric_bits = []
            for key, label in (
                ("like_count", "Likes"),
                ("repost_count", "Reposts"),
                ("reply_count", "Replies"),
                ("quote_count", "Quotes"),
                ("bookmark_count", "Bookmarks"),
                ("impression_count", "Impressions"),
                ("view_count", "Views"),
            ):
                if key in metrics and metrics[key] is not None:
                    metric_bits.append(f"{label} {_esc(metrics[key])}")
            source_candidates = [post.get("source_url") or post.get("canonical_url")]
            card_html = (
                '<div class="tf-post-card">'
                '<div class="tf-post-head">'
                f'{status_pill(kind, tone=kind_tones.get(kind, "neutral"), label=KIND_LABELS.get(kind, str(kind).replace("_", " ").title()))}'
                f'<span class="tf-post-actor">{_esc(timeline_actor)}</span>'
                f'<span class="tf-chip">Post {_esc(post.get("post_id"))}</span>'
                f'<span class="tf-chip">{_esc(format_timestamp(post.get("published_at") or post.get("created_at")))}</span>'
                '</div>'
                f'<div class="tf-post-attribution">{" · ".join(attribution_parts)}</div>'
                f'<div class="tf-post-text">{_esc(post.get("text") or "No text returned by the source.")}</div>'
                f'<div class="tf-post-meta"><span>{_esc(" · ".join(metric_bits) if metric_bits else "No public metrics returned")}</span></div>'
                f'<div class="tf-post-meta" style="margin-top:.35rem">'
                f'<span>Source: {_compact_urls([u for u in source_candidates if u], limit=1)}</span>'
                f'<span>Evidence <span class="tf-evidence-id">{_esc(post.get("evidence_id") or "—")}</span></span>'
                f'<span>Retrieved {_esc(format_timestamp(post.get("retrieved_at") or post.get("collected_at")))}</span>'
                '</div></div>'
            )
            st.markdown(card_html, unsafe_allow_html=True)
            with st.expander(f"Technical post fields & provenance · {post['post_id']}", expanded=False):
                detail_cols = st.columns(2)
                with detail_cols[0]:
                    st.markdown(
                        f'<div class="tf-kv">'
                        f'<div><b>Canonical URL</b><span class="tf-code tf-break">{_esc(post.get("canonical_url") or "—")}</span></div>'
                        f'<div><b>Source URL</b><span class="tf-code tf-break">{_esc(post.get("source_url") or "—")}</span></div>'
                        f'<div><b>Published at</b><span>{_esc(format_timestamp(post.get("published_at") or post.get("created_at")))}</span></div>'
                        f'<div><b>Retrieved at</b><span>{_esc(format_timestamp(post.get("retrieved_at") or post.get("collected_at")))}</span></div>'
                        f'<div><b>Conversation</b><span class="tf-code tf-break">{_esc(post.get("conversation_id") or "—")}</span></div>'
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
                    st.markdown("**Mentions in post text**")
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
# J. Network Intelligence
# ---------------------------------------------------------------------------
def page_network(app: Application, report: Optional[dict[str, Any]], selected: Optional[str]) -> None:
    _page_header("Network Intelligence",
                 "Review directed follows within a single observation window. Live Follow Collection: DISABLED")
    view = st.radio("Network source", ["Stored investigation", "Synthetic Demo", "Local imports",
                                        "Live Followers", "Live Following"], horizontal=True,
                    key=f"network_source_{selected}")
    if view in ("Live Followers", "Live Following"):
        network_pilot.pilot_panel(app, selected, "followers" if view == "Live Followers" else "following")
        return
    st.caption("Stored snapshots, imports and the synthetic demo use 0 API credits.")
    if view == "Local imports":
        local_import.review(app.imports, "Network Intelligence", _network_snapshot)
        return
    if view == "Synthetic Demo":
        st.warning("Synthetic Demo · Fictional accounts and evidence only. Independent of the sidebar investigation.")
        examples = {bundle.snapshot.snapshot_id: bundle for bundle in map(demo_snapshot, (1, 2, 3))}
        _network_snapshot(list(examples), examples.__getitem__, "demo")
        return

    if not selected or not report:
        _empty_page("Select a stored investigation to review its network coverage.")
        return
    verified = report["evidence_integrity"]["status"] == "VERIFIED"
    account = (report["accounts"] or [{}])[0] if verified else {}
    metrics = account.get("metrics", {})
    st.subheader(f"@{report['investigation']['target_username']}")
    st.caption(f"Investigation `{selected}` · Profile captured {format_timestamp(account.get('collected_at'))}")
    if not verified:
        st.info("Verified profile metrics are unavailable.")
    store = NetworkStore(app.repository)
    ids = store.list_ids(selected)
    if not ids:
        _metric_row([
            ("Profile followers", metrics.get("followers_count", "Unknown"), "Reported by the stored profile"),
            ("Profile following", metrics.get("following_count", "Unknown"), "Reported by the stored profile"),
            ("Observed members", "Unknown", "No member lists were captured"),
            ("Coverage", "Unknown", "No follow snapshot is available"),
        ], per_row=4)
        st.markdown(
            '<div class="tf-review-card"><h4>Follow network not collected</h4>'
            'Profile totals do not identify individual accounts. No follow graph, mutual follows or '
            'snapshot changes can be established for this investigation.</div>', unsafe_allow_html=True,
        )
        st.caption("Try Synthetic Demo to explore the filters and evidence without making a request.")
        return
    if selected.startswith("synthetic_"):
        st.warning("Synthetic Demo · Stored test snapshots only.")
    else:
        if not verified:
            st.error("Profile evidence unavailable. Network withheld.")
            return
        st.caption(f"Historical profile totals · Followers {metrics.get('followers_count', 'Unknown')} · "
                   f"Following {metrics.get('following_count', 'Unknown')}. Observed IDs are separate.")
    _network_snapshot(ids, lambda sid: store.load(selected, sid), selected)


def _network_snapshot(ids, load, context: str) -> None:
    local = context.startswith("import_")
    label = "Local import" if local else "Synthetic Demo"
    chosen = ids[0] if local else st.selectbox("Network snapshot", ids, key=f"net_snapshot_{context}")
    try:
        bundle = load(chosen)
        if bundle.snapshot.pilot:
            label = "xfetch IDs"
            network_pilot.receipt_summary(bundle)
            if bundle.snapshot.pilot.outcome != "accepted":
                st.json(bundle.pages[0].evidence.model_dump())
                return
        result = analyze_network(bundle)
    except (KeyError, ValueError, TypeError):
        st.error("Network evidence failed verification. Graph and analytics withheld.")
        return
    s = bundle.snapshot
    prefix = f"net_{context}_{chosen}"
    coverage = "Complete for scope" if result["complete_for_scope"] else "Partial or unknown"
    if local:
        st.caption(f"Declared subject ID {s.subject_id} · {coverage}")
    else:
        st.caption(f"{label} · {s.investigation_id} · Subject {s.subject_id} · "
                   f"{format_timestamp(s.started_at)} to {format_timestamp(s.finished_at)} · {coverage}")
    if not result["complete_for_scope"]:
        if local:
            st.info("File receipt time is independent of collection. List completeness is unknown. Comparison is disabled.")
        elif s.pilot:
            st.info("Partial or unknown coverage. Unobserved edges are unknown. Comparison is disabled.")
        else:
            st.info("Partial coverage. Unobserved edges are unknown. Comparison is disabled.")

    def observed_count(direction, members):
        # An empty partial or unrequested list cannot establish a zero.
        complete = any(c.owner_id == s.subject_id and c.direction == direction and c.status == "complete"
                       for c in bundle.coverage)
        return len(members) if members or complete else "Unknown"

    _metric_row([
        ("Observed followers", observed_count("followers", result["incoming"]), "Unique incoming neighbors of the subject"),
        ("Observed following", observed_count("following", result["outgoing"]), "Unique outgoing neighbors of the subject"),
        ("Mutual pairs", len(result["mutual"]), "Both directions documented in this snapshot"),
        ("Weak components", len(result["weak_components"]), "Across the whole observed snapshot"),
    ], per_row=4)
    mode = st.radio("Graph filter", ["All", "Incoming", "Outgoing", "Mutual"], horizontal=True,
                    key=f"{prefix}_mode")
    graph = build_follow_graph(bundle, mode.lower())
    st.caption(f"{label} · {len(graph['nodes'])} nodes · {len(graph['edges'])} directed edges · "
               "Incoming and outgoing use the subject. Mutual shows all reciprocal pairs.")
    evidence = [{**p.evidence.model_dump(), "source_url": s.pilot.source_url if s.pilot else None, "retrieved_at": p.trace.retrieved_at.isoformat()}
                for p in bundle.pages]
    if graph["edges"]:
        render_relationship_graph(graph, height=610, evidence=evidence)
    else:
        _empty_page("No documented edges in this filter.")
    st.caption("Follows do not establish friendship, trust, collaboration or affiliation. "
               "Degrees and overlap cover only the observed lists. Community detection is disabled.")
    with st.expander("Members, degrees and overlap"):
        _dataframe(result["degrees"])
        st.json({k: result[k] for k in ("incoming", "outgoing", "mutual", "shared",
                                       "weak_components", "strong_components")})
    with st.expander("Coverage and evidence provenance"):
        unit = "list files" if local else "pages"
        st.caption(f"{s.version} · {len(evidence)} {unit} verified · Content, metadata and normalized SHA-256")
        if local:
            st.caption("One file is one evidence unit. Original page counts and cursors are unavailable. "
                       "These projection hashes cover follow records. The import manifest also covers profile fields.")
        _dataframe([item.model_dump() for item in bundle.coverage])
        st.json([{**ref, "trace": page.trace.model_dump(mode="json")}
                 for ref, page in zip(evidence, bundle.pages)], expanded=False)
        _dataframe([row.model_dump(mode="json") for row in bundle.observations])
    st.subheader("Snapshot comparison")
    options = [sid for sid in ids if sid != chosen]
    if not options or not result["complete_for_scope"]:
        st.caption("Two complete, comparable snapshots are required.")
        return
    other = st.selectbox("Compare with", options, key=f"{prefix}_compare")
    try:
        earlier, later = sorted((bundle, load(other)), key=lambda b: b.snapshot.started_at)
        changes = compare_network(earlier, later)
    except (KeyError, TypeError, ValueError):
        st.info("Comparison withheld. Check evidence, scope, time windows and list coverage.")
        return
    st.caption(f"{earlier.snapshot.snapshot_id} → {later.snapshot.snapshot_id} · "
               "Changes describe observations. They cannot date a follow or prove an unfollow.")
    st.json(changes)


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
        if mode == "original":
            st.info(
                "Original stored derivation shown as recorded: relationship assertions come from persisted "
                "evidence (verification_status OBSERVED) without the repost/quote correction layer. "
                "This view is kept for historical comparison; switch to 'Corrected' for the current "
                "read-only interpretation. Evidence bytes and historical reports are unchanged."
            )
        else:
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
        # Counts, verification labels and flags share each comparison column.
        # Format the display copy consistently before Arrow infers its types.
        _dataframe([{key: display_value(value) for key, value in row.items()} for row in rows])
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
            st.metric("Selected graph edges", metadata["edge_count"])
    with cols[2]:
        with st.container(border=True):
            st.metric(
                "Observed edges in selected graph",
                metadata.get("edge_category_counts", {}).get("observed_interaction", 0),
            )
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
                     title: str, color: str = "#2563eb", *, tooltip_title: str = "Term") -> Optional[alt.Chart]:
    if not rows:
        return None
    frame = pd.DataFrame(rows)
    return (
        alt.Chart(frame)
        .mark_bar(cornerRadiusTopRight=4, cornerRadiusBottomRight=4, color=color)
        .encode(
            y=alt.Y(f"{label_key}:N", title=None, sort="-x"),
            x=alt.X(f"{value_key}:Q", title=title, axis=alt.Axis(format="d", tickMinStep=1)),
            tooltip=[
                alt.Tooltip(f"{label_key}:N", title=tooltip_title),
                alt.Tooltip(f"{value_key}:Q", title=title),
            ],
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
                time_rows.append({"date": pd.to_datetime(published, utc=True).strftime("%Y-%m-%d")})
            except (ValueError, TypeError):
                continue
    if time_rows:
        day_df = pd.DataFrame(time_rows).groupby("date").size().reset_index(name="posts").sort_values("date")
        chart = (
            alt.Chart(day_df)
            .mark_bar(color="#2563eb", cornerRadiusTopRight=4, cornerRadiusBottomRight=4)
            .encode(
                x=alt.X(
                    "date:O",
                    title="Publication date (UTC)",
                    sort=None,
                    axis=alt.Axis(labelAngle=-35, labelOverlap="greedy", labelSeparation=4, labelLimit=90),
                ),
                y=alt.Y("posts:Q", title="Posts", axis=alt.Axis(format="d", tickMinStep=1)),
                tooltip=[
                    alt.Tooltip("date:O", title="Publication date (UTC)"),
                    alt.Tooltip("posts:Q", title="Posts"),
                ],
            )
            .properties(height=250)
        )
        st.markdown("**Publication activity**")
        _show_chart(chart)
        st.caption("Daily counts use UTC publication dates returned in retained posts; labels are explicit dates rather than repeated time ticks.")
    else:
        st.info("No publication timestamps were returned, so no activity timeline is drawn.")

    chart_col1, chart_col2 = st.columns(2, gap="large")
    with chart_col1:
        st.markdown("**Classification layers**")
        if summary:
            kind_domain = [key for key in ("original", "repost", "quote", "repost_of_quote", "reply", "unclassified") if key in summary]
            kind_rows = [
                {"kind": key, "kind_label": KIND_LABELS.get(key, key.replace("_", " ").title()), "posts": summary[key]}
                for key in kind_domain
            ]
            chart = (
                alt.Chart(pd.DataFrame(kind_rows))
                .mark_bar(cornerRadiusTopRight=4, cornerRadiusBottomRight=4)
                .encode(
                    y=alt.Y("kind_label:N", title=None, sort="-x"),
                    x=alt.X("posts:Q", title="Posts", axis=alt.Axis(format="d", tickMinStep=1)),
                    color=alt.Color("kind:N", legend=None, scale=_kind_scale(kind_domain)),
                    tooltip=[
                        alt.Tooltip("kind_label:N", title="Classification"),
                        alt.Tooltip("posts:Q", title="Posts"),
                    ],
                )
                .properties(height=220)
            )
            _show_chart(chart)
            st.caption("Deterministic corrected classifications over retained evidence; not AI semantic classification.")
        else:
            st.caption("No corrected classification layer is available.")
    with chart_col2:
        st.markdown("**Mentions observed in post text**")
        mention_rows = content.get("mention_counts") or []
        chart = _bar_from_counts(
            mention_rows[:15], "mention", "count", "Observed mentions", "#7c3aed", tooltip_title="Mention"
        )
        if chart is not None:
            _show_chart(chart)
            st.caption(
                "Frequency of @mentions appearing in retained post text (including reposted content). "
                "Observed mentions only — not confirmed personal or organisational relationships."
            )
        else:
            st.info("No @mentions were observed in the retained post text.")

    st.subheader("Hashtags, domains and topic terms")
    entity_cols = st.columns(3, gap="large")
    for column, title, key, label_key, color, singular in (
        (entity_cols[0], "Hashtags", "hashtag_counts", "hashtag", "#0369a1", "hashtags"),
        (entity_cols[1], "Linked domains", "domain_counts", "domain", "#047857", "linked domains"),
        (entity_cols[2], "Frequent terms", "topic_terms", "term", "#b45309", "topic terms"),
    ):
        with column:
            rows = content.get(key) or []
            st.markdown(f"**{title}**")
            chart = _bar_from_counts(
                rows[:12], label_key, "count", "Count", color, tooltip_title=title.rstrip("s")
            )
            if chart is not None:
                _show_chart(chart)
            else:
                st.info(f"No {singular} were observed in the retained posts. No placeholder chart is shown.")
            if rows:
                with st.expander(f"{title} table ({len(rows)})", expanded=False):
                    _dataframe(rows)
    st.caption(
        "Topic terms and hashtags are simple token/frequency observations, not semantic or AI classifications."
    )
    if content.get("document_references"):
        st.markdown("**Document links (URL suffix heuristic; files were not opened)**")
        _dataframe(content["document_references"])

    st.subheader("Returned public metrics")
    metric_summary = content.get("metric_summary") or {}
    if metric_summary:
        metric_rows = [{"metric": key, **value} for key, value in metric_summary.items()]
        chart_data = [row for row in metric_rows if isinstance(row.get("sum"), (int, float)) and row["sum"] > 0]
        _dataframe(metric_rows)
        if chart_data:
            metric_frame = pd.DataFrame(chart_data)
            metric_frame["baseline"] = 1.0
            max_sum = max(row["sum"] for row in chart_data)
            chart = (
                alt.Chart(metric_frame)
                .mark_bar(color="#1d4ed8", cornerRadiusTopRight=4, cornerRadiusBottomRight=4)
                .encode(
                    y=alt.Y("metric:N", title=None, sort="-x"),
                    x=alt.X(
                        "sum:Q",
                        title="Total returned (log scale)",
                        scale=alt.Scale(type="log", domain=[1, max_sum]),
                        axis=alt.Axis(format=",d", tickCount=4),
                    ),
                    x2="baseline:Q",
                    tooltip=[
                        alt.Tooltip("metric:N", title="Metric"),
                        alt.Tooltip("sum:Q", title="Total returned", format=",d"),
                        alt.Tooltip("posts_with_metric:Q", title="Posts with metric"),
                        alt.Tooltip("min:Q", title="Minimum"),
                        alt.Tooltip("max:Q", title="Maximum"),
                    ],
                )
                .properties(height=260)
            )
            _show_chart(chart)
            st.caption(
                "Log-scale bars start at 1 so large impressions and small totals are both visible; "
                "the table and tooltips show exact source totals."
            )
        else:
            st.caption("No positive metric totals to chart.")
    else:
        st.info("No public metrics were returned by the provider.")

    with st.expander("Advanced: raw activity & media summary JSON", expanded=False):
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
    st.markdown(
        '<div class="tf-note"><strong>Public-profile observation is not a confirmed vulnerability.</strong> '
        'An OBSERVATION records observable public metadata; it does not establish organisational exposure, '
        'weakness or exploitability. Classifications require analyst review before any operational use.</div>',
        unsafe_allow_html=True,
    )
    findings = report["findings"]
    if not findings:
        _empty_page(
            "No evidence-backed findings were generated for this investigation. Blocked or empty collections never receive fabricated findings."
        )
    else:
        catalog: dict[str, dict[str, str]] = {
            "OBSERVATION": ("info", "Observable public metadata only; not a confirmed vulnerability."),
            "POTENTIAL_EXPOSURE": ("warning", "Requires analyst validation before any exposure conclusion."),
            "CONFIRMED_FINDING": ("success", "Requires verified original-bytes evidence and analyst review."),
        }
        for finding in findings:
            classification = finding.get("classification") or "UNCLASSIFIED"
            tone, caveat = catalog.get(classification, ("neutral", "Classification requires analyst review."))
            evidence_chips = "".join(
                f'<span class="tf-evidence-id">{_esc(eid)}</span>'
                for eid in (finding.get("evidence_ids") or [])
            ) or '<span class="tf-muted">none recorded</span>'
            recommendation = finding.get("recommendation") or "No recommendation recorded."
            limitations_html = "".join(
                f"<li>{_esc(item)}</li>" for item in (finding.get("limitations") or [])
            )
            st.markdown(
                '<div class="tf-card tf-finding-card">'
                '<div class="tf-post-head">'
                f'{finding_pill(classification)}'
                f'<span class="tf-finding-title">{_esc(finding["title"])}</span>'
                '</div>'
                f'<p>{_esc(finding["description"])}</p>'
                f'<div class="tf-note"><strong>Classification caveat:</strong> {_esc(caveat)}</div>'
                '<div class="tf-kv">'
                f'<div><b>Finding ID</b><span class="tf-code tf-break">{_esc(finding.get("finding_id"))}</span></div>'
                f'<div><b>Analyst review required</b><span>{_esc(display_value(finding.get("analyst_review_required")))}</span></div>'
                f'<div><b>Verified at</b><span>{_esc(format_timestamp(finding.get("verified_at")))}</span></div>'
                f'<div><b>Created at</b><span>{_esc(format_timestamp(finding.get("created_at")))}</span></div>'
                '</div>'
                f'<div class="tf-note"><strong>Recommendation:</strong> {_esc(recommendation)}</div>'
                f'<div style="margin:.45rem 0"><span class="tf-inline-label">Evidence IDs</span>{evidence_chips}</div>'
                f'<div class="tf-kv"><div><b>Source URLs</b><span>{_compact_urls(finding.get("source_urls") or [])}</span></div></div>'
                + (f'<div><span class="tf-inline-label">Limitations</span><ul class="tf-list">{limitations_html}</ul></div>' if limitations_html else "")
                + '</div>',
                unsafe_allow_html=True,
            )
    st.divider()
    st.subheader("Analyst review")
    review = report["analyst_review"]
    st.markdown(
        '<div class="tf-review-card">'
        f'<h4>Human review required: {_esc(display_value(review.get("required")))}</h4>'
        '<ul class="tf-list">'
        + "".join(f"<li>{_esc(note)}</li>" for note in (review.get("notes") or []))
        + '</ul></div>',
        unsafe_allow_html=True,
    )
    if review.get("items"):
        _dataframe(review["items"])
    with st.expander("Exposure classifications detail (raw technical JSON)", expanded=False):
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
            ("Integrity", str(integrity["status"]).replace("_", " ").title(), None),
            ("Evidence", integrity["evidence_count"], None),
            ("Verified", integrity["verified_count"], None),
            ("References valid", integrity.get("references_valid"), None),
        ]
    )
    st.markdown(
        '<div class="tf-note"><strong>What local verification proves — and does not prove:</strong> '
        're-hashing retained files and re-checking stored metadata proves the retained bytes still match '
        'the SHA-256 hashes recorded at collection time. It does not independently confirm that the upstream '
        'source or X platform data is accurate or current, and it makes no provider request. Evidence bytes, '
        'hashes and timestamps are never modified by verification.</div>',
        unsafe_allow_html=True,
    )
    verify_clicked = st.button(
        "Re-verify stored evidence (local SHA-256)",
        key=f"verify_{selected}",
        width="stretch",
    )
    st.caption(
        "Re-verification re-hashes retained files and re-checks relationship/entity references on this machine. "
        "It performs no provider request and never modifies evidence bytes, hashes or timestamps."
    )
    if verify_clicked:
        try:
            app.verify_evidence(selected)
            refreshed = app.report(selected)["evidence_integrity"]
            if refreshed["status"] == "VERIFIED":
                st.success("Evidence hashes, metadata and relationship references verified locally. No provider request was made.")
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
            evidence_rows.append(
                {
                    "evidence_id": item["evidence_id"],
                    "endpoint": item.get("endpoint"),
                    "http_status": item.get("http_status"),
                    "retrieved_at": format_timestamp(item.get("retrieved_at")),
                    "size": format_bytes(item.get("byte_size")),
                    "record_integrity": "VERIFIED" if check.get("valid") else ("FAILED" if check else "not checked"),
                    "credits_charged": credit.get("credits_charged"),
                }
            )
        _dataframe(evidence_rows)
        failed = [item for item in integrity.get("checks") or [] if not item.get("valid")]
        if failed:
            for item in failed:
                st.error(f"{item.get('evidence_id')} · {item.get('reason')}")
        elif not integrity.get("all_valid") or not integrity.get("references_valid"):
            st.warning("Local verification is incomplete or references are invalid. Review the individual checks.")
        else:
            verified_summary = (
                f"{integrity.get('verified_count')}/{integrity.get('evidence_count')} records verified"
            )
            st.markdown(
                f'<div class="tf-statusbar">{status_pill(verified_summary, tone="success")}'
                '<span class="tf-status-text">All retained evidence files match their expected SHA-256, byte size, '
                'metadata and normalized references. Expand a record for hashes, paths, page metadata and raw checks.</span></div>',
                unsafe_allow_html=True,
            )
        for item in report["evidence"]:
            check = checks_by_id.get(item["evidence_id"]) or {}
            page = item.get("page") or {}
            with st.expander(
                f"Evidence detail · {item['evidence_id']} · {item.get('endpoint')} · HTTP {item.get('http_status')}",
                expanded=False,
            ):
                st.markdown(
                    f'<div class="tf-kv">'
                    f'<div><b>Source URL</b><span class="tf-code tf-break">{_esc(item.get("source_url"))}</span></div>'
                    f'<div><b>Endpoint</b><span class="tf-code tf-break">{_esc(item.get("endpoint"))}</span></div>'
                    f'<div><b>Provider</b><span class="tf-code">{_esc(item.get("provider"))}</span></div>'
                    f'<div><b>HTTP status</b><span>{_esc(item.get("http_status"))}</span></div>'
                    f'<div><b>Content type</b><span>{_esc(item.get("content_type"))}</span></div>'
                    f'<div><b>Byte size</b><span>{_esc(display_value(item.get("byte_size")))} bytes</span></div>'
                    f'<div><b>Content SHA-256</b><span class="tf-code tf-break">{_esc(item.get("content_sha256"))}</span></div>'
                    f'<div><b>Metadata SHA-256</b><span class="tf-code tf-break">{_esc(item.get("metadata_sha256"))}</span></div>'
                    f'<div><b>Stored path</b><span class="tf-code tf-break">{_esc(item.get("stored_path"))}</span></div>'
                    f'<div><b>Retrieved at</b><span>{_esc(format_timestamp(item.get("retrieved_at")))}</span></div>'
                    f'<div><b>Page index / ID</b><span class="tf-code tf-break">{_esc(page.get("index"))} / {_esc(page.get("page_id"))}</span></div>'
                    f'<div><b>Stop reason</b><span>{_esc(page.get("stop_reason"))}</span></div>'
                    f'<div><b>Cursor in/out SHA-256</b><span class="tf-code tf-break">{_esc(page.get("cursor_in_sha256"))} → {_esc(page.get("cursor_out_sha256"))}</span></div>'
                    f'<div><b>Entity refs</b><span class="tf-code tf-break">{_esc(", ".join(item.get("entity_refs") or []))}</span></div>'
                    f'<div><b>Missing fields</b><span>{_esc(", ".join(item.get("missing_fields") or []) or "none")}</span></div>'
                    f'</div>',
                    unsafe_allow_html=True,
                )
                with st.expander("Stored request metadata (technical JSON)", expanded=False):
                    st.json(item.get("request_metadata") or {})
                if check:
                    with st.expander("Verification check (technical JSON)", expanded=False):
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
    with st.expander("Coverage JSON (technical)", expanded=False):
        st.json(coverage, expanded=False)

    st.subheader("Known limitations")
    st.markdown(
        '<div class="tf-card"><ul class="tf-list">'
        + "".join(f"<li>{_esc(item)}</li>" for item in (report.get("limitations") or []))
        + '</ul></div>',
        unsafe_allow_html=True,
    )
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
def _parse_iso(value: Any) -> datetime:
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return datetime.min.replace(tzinfo=timezone.utc)


def _report_version_metadata(app: Application, selected: str, items: list[dict[str, Any]]) -> dict[str, Any]:
    """Read local report JSON (when present) to label historical versions honestly."""

    payload: dict[str, Any] = {}
    for artifact in items:
        if artifact.get("format") != "json":
            continue
        try:
            path = app.report_artifact_path(selected, artifact["relative_path"])
            candidate = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError):
            continue
        if (
            isinstance(candidate, dict) and candidate.get("report_id")
            and candidate["report_id"] == artifact.get("report_id")
            and isinstance(candidate.get("investigation"), dict)
            and candidate["investigation"].get("investigation_id") == selected
            and isinstance(candidate.get("analysis"), dict)
            and isinstance(candidate.get("graph"), dict)
            and isinstance(candidate["graph"].get("edges"), list)
            and isinstance(candidate["analysis"].get("corrections", {}), dict)
        ):
            payload = candidate
            break
    corrections = (payload.get("analysis") or {}).get("corrections") or {}
    edge_types = {
        edge.get("type")
        for edge in ((payload.get("graph") or {}).get("edges") or [])
        if isinstance(edge, dict)
    }
    corrected = bool(corrections.get("applied")) or bool(payload.get("graph_original")) or "mentioned_in_reposted_content" in edge_types
    generated_at = payload.get("generated_at")
    archived_under = items[0].get("archived_under") if items else None
    return {
        "corrected": corrected if payload else None,
        "generated_at": generated_at,
        "archived_under": archived_under,
        "report_id": (items[0].get("report_id") if items else None) or payload.get("report_id"),
    }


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
        "and never overwrites historical versions. Corrected versions are labelled from their stored report content; "
        "legacy original derivations remain available unchanged."
    )
    if not deliverables:
        st.info("No generated report files exist yet for this investigation. Use 'Generate fresh local exports' below.")
    else:
        grouped: dict[tuple[Optional[str], Optional[str]], list[dict[str, Any]]] = {}
        for item in deliverables:
            key = (item.get("report_id"), item.get("archived_under"))
            grouped.setdefault(key, []).append(item)
        group_records = []
        for (report_id, archived_under), items in grouped.items():
            info = _report_version_metadata(app, selected, items)
            group_records.append(((report_id, archived_under), items, info))
        ordered_groups = sorted(
            group_records,
            key=lambda record: (
                bool(record[2]["corrected"]),
                _parse_iso(record[2]["generated_at"]),
            ),
            reverse=True,
        )
        dated = [group for group in ordered_groups if group[2]["generated_at"]]
        latest_key = max(dated, key=lambda g: _parse_iso(g[2]["generated_at"]))[0] if dated else None
        for (report_id, archived_under), items, info in ordered_groups:
            within = sorted(items, key=lambda a: (a["format"], a["relative_path"]))
            if info["corrected"] is None:
                version_pill = status_pill("Unclassified", tone="neutral")
                description = "A matching report JSON is unavailable. The derivation cannot be verified."
            elif info["corrected"]:
                version_pill = status_pill("Corrected", tone="purple")
                description = "The repost and quote correction layer was applied."
            else:
                version_pill = status_pill("Original", tone="warning")
                description = "Original stored derivation retained for historical comparison."
            latest_pill = (
                ' <span class="tf-pill tf-pill--success">Latest</span>'
                if (report_id, archived_under) == latest_key
                else ""
            )
            archive_caption = (
                f"Archived under <code>{_esc(archived_under)}/</code> · " if archived_under else ""
            )
            with st.container(border=True):
                st.markdown(
                    '<div class="tf-report-title">'
                    f'<span class="name">Report version <code>{_esc(report_id or "unidentified")}</code></span>'
                    f'{version_pill}{latest_pill}'
                    f'<span class="tf-muted">Generated {_esc(format_timestamp(info["generated_at"]))}</span>'
                    '</div>'
                    f'<div class="tf-small">{archive_caption}'
                    f'{description}</div>',
                    unsafe_allow_html=True,
                )
                for start in range(0, len(within), 2):
                    columns = st.columns(min(2, len(within) - start))
                    for column, artifact in zip(columns, within[start : start + 2]):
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
                            st.download_button(
                                f"Download {artifact_kind_label(artifact['format'])}",
                                data=payload,
                                file_name=artifact["file_name"],
                                mime=artifact_mime(artifact["format"]),
                                key=f"dl_{selected}_{artifact['relative_path']}",
                                width="stretch",
                            )
                st.caption(f"Modified {format_timestamp(max(a['modified_at'] for a in items))}")
                with st.expander("Technical paths for this version", expanded=False):
                    for artifact in within:
                        st.code(artifact["relative_path"], language="text")
        with st.expander(f"Report history & technical paths — all directory files ({len(artifacts)})", expanded=False):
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
    st.markdown(
        '<div class="tf-note"><strong>Generate Fresh Local Exports is explicit and local only.</strong> '
        'It builds a new report read of the stored data, writes new files with a new report ID into the local '
        'reports directory, and preserves every prior version byte-for-byte. It never contacts a provider, '
        'spends credits or refreshes collected data. If evidence integrity failed, export is refused.</div>',
        unsafe_allow_html=True,
    )
    st.caption(
        "Fresh exports include JSON, CSV tables ZIP, PDF and (when integrity is not failed) an Evidence Bundle ZIP. "
        "Existing corrected and original files above remain untouched."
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

    if page == "New Investigation" and st.toggle("Import local x-cli files", key="local_upload"):
        local_import.upload(app.imports)
        return
    if page == "New Investigation" and st.toggle("Local x-cli companion", key="companion_open"):
        xcli.panel(app.imports)
        return
    if page in {"Profile & Posts", "Relationship Graph", "Evidence & Provenance", "Reports & Export"}:
        if st.toggle("Local imports", key="local_" + page):
            local_import.review(app.imports, page, _network_snapshot)
            return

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
    elif page == "Network Intelligence":
        page_network(app, report, selected)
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
