"""DoSec TargetForge — X OSINT Dashboard (Streamlit)."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

import pandas as pd
import streamlit as st

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from targetforge_x.reporting import export_formats
from targetforge_x.application import Application
from targetforge_x.config import APP_VERSION, SCHEMA_VERSION, get_settings
from components.graph_view import render_relationship_graph

st.set_page_config(
    page_title="DoSec TargetForge — X OSINT",
    page_icon="🛰️",
    layout="wide",
    initial_sidebar_state="expanded",
)

PAGES = [
    "New Investigation",
    "Public Profile Overview",
    "Posts and Activity",
    "Content Intelligence",
    "Relationship Graph",
    "Organizational Exposure",
    "Evidence and Data Quality",
    "Reports and Export",
]


@st.cache_resource
def _application(data_dir: str, db_path: str, reports_dir: str) -> Application:
    return Application.build(data_dir=data_dir, db_path=db_path, reports_dir=reports_dir)


def _get_app() -> Application:
    settings = get_settings()
    return _application(str(settings.data_dir), str(settings.db_path), str(settings.reports_dir))


def _load_report(app: Application, investigation_id: str) -> dict[str, Any]:
    return app.report(investigation_id)


def _status_banner(report: dict[str, Any] | None, outcome: Any | None = None) -> None:
    if outcome is not None:
        status = outcome.investigation.status.value
        message = outcome.run.error_message or ""
        counts = outcome.counts
    elif report is not None:
        status = report["report_status"]
        latest = report["collection"].get("latest_run") or {}
        message = latest.get("error_message") or ""
        counts = report["collection"]["records_collected"]
    else:
        status = "NO_INVESTIGATION"
        message = ""
        counts = {}
    if status == "BLOCKED":
        st.warning("BLOCKED · No permitted zero-cost X provider is configured. This run collected no records.")
        if message:
            with st.expander("Collection limitations"):
                st.text(message)
    elif status in {"FULL_LIVE_SUCCESS"}:
        st.success(f"Report status: {status} — live profile and posts collected, evidence verified.", icon="✅")
    elif status in {"PARTIAL_LIVE_SUCCESS"}:
        st.warning(f"Report status: {status} — only part of the required dataset was collected. Not complete.", icon="⚠️")
    elif status == "EVIDENCE_INTEGRITY_FAILED":
        st.error("EVIDENCE INTEGRITY FAILED — stored raw evidence no longer matches its recorded SHA-256.", icon="🚨")
    elif status == "FAILED":
        st.error(f"Collection failed: {message or 'see limitations'}", icon="❌")
    else:
        st.info(f"Status: {status}" + (f" — {message}" if message else ""), icon="ℹ️")
    if counts:
        st.caption(
            f"accounts={counts.get('accounts', 0)} · posts={counts.get('posts', 0)} · "
            f"interactions={counts.get('interactions', 0)} · evidence={counts.get('evidence', 0)} · "
            f"findings={counts.get('findings', 0)}"
        )


def _empty_state(message: str) -> None:
    st.info(message)


def _dataframe(rows: list[dict[str, Any]], columns: list[str] | None = None) -> None:
    if not rows:
        return
    frame = pd.DataFrame(rows)
    if columns:
        frame = frame[[col for col in columns if col in frame.columns]]
    st.dataframe(frame, hide_index=True)


# ---------------------------------------------------------------------------
# Pages
# ---------------------------------------------------------------------------
def page_new_investigation(app: Application) -> None:
    st.header("New Investigation")
    st.caption("Enter a public X account within the scope of an authorized review.")
    if not app.router.available_permitted():
        st.warning("Live collection blocked. Running this form records the request and its status only.")
    with st.form("new_investigation"):
        col1, col2 = st.columns([2, 1])
        username = col1.text_input("Public X username or profile URL", placeholder="@WHO or https://x.com/WHO")
        limit = col2.slider("Maximum posts", min_value=1, max_value=50, value=10)
        scope = st.text_area("Scope notes (optional)", placeholder="Purpose and analyst context (defensive / academic).", height=70)
        submitted = st.form_submit_button("Run investigation", type="primary")
    if submitted:
        try:
            outcome = app.investigate(
                username, limit=limit, scope=scope or None
            )
        except ValueError as exc:
            st.error(f"Invalid input: {exc}")
        else:
            st.session_state["selected_investigation"] = outcome.investigation.investigation_id
            st.session_state["last_outcome_id"] = outcome.investigation.investigation_id
            st.rerun()

    st.divider()
    st.subheader("Provider capability matrix")
    for provider in app.router.capability_matrix():
        with st.expander(f"{provider.provider_id} — {provider.status.value}", expanded=True):
            st.caption(f"{provider.display_name} · source_kind={provider.source_kind}")
            _dataframe(
                [
                    {
                        "capability": cap.name.value,
                        "supported": cap.supported,
                        "permitted": cap.permitted,
                        "documented": cap.documented,
                        "zero_cost": cap.zero_cost,
                        "reason": cap.reason,
                    }
                    for cap in provider.capabilities
                ]
            )
            for limitation in provider.limitations:
                st.warning(limitation)


def page_profile(report: dict[str, Any] | None) -> None:
    st.header("Public Profile Overview")
    if report is None:
        _empty_state("Select or create an investigation in the sidebar.")
        return
    _status_banner(report)
    if not report["accounts"]:
        _empty_state(
            "No live account profile is available. The collection status is shown above; "
            "no placeholder profile is displayed."
        )
        return
    for account in report["accounts"]:
        with st.container(border=True):
            col1, col2 = st.columns([3, 1])
            col1.subheader(f"@{account.get('username') or 'unknown'} — {account.get('display_name') or 'no display name'}")
            col2.metric("Verified", str(account.get("verified")))
            st.write(account.get("bio") or "_No biography returned._")
            cols = st.columns(4)
            cols[0].write(f"**Account ID**  \n{account.get('account_id') or '—'}")
            cols[1].write(f"**Website**  \n{account.get('website') or '—'}")
            cols[2].write(f"**Location**  \n{account.get('location') or '—'}")
            cols[3].write(f"**Verification type**  \n{account.get('verification_type') or '—'}")
            flags = st.columns(4)
            flags[0].write(f"**Blue verified**  \n{account.get('blue_verified')}")
            flags[1].write(f"**Protected**  \n{account.get('protected')}")
            flags[2].write(f"**Identity verified**  \n{account.get('identity_verified')}")
            flags[3].write(f"**Created at**  \n{account.get('created_at') or '—'}")
            if account.get("pinned_post_ids"):
                st.write("**Pinned post IDs:** " + ", ".join(account["pinned_post_ids"]))
            if account.get("bio_urls"):
                st.write("**Bio URLs:** " + ", ".join(account["bio_urls"]))
            st.write("**Public metrics (only returned values)**")
            st.json(account.get("metrics") or {})
            if any(account.get("profile_entities", {}).values()):
                with st.expander("Profile entities"):
                    st.json(account["profile_entities"])
            st.write("**Evidence and provenance**")
            st.write(f"Evidence ID: `{account.get('evidence_id') or 'none'}`")
            st.write(f"Source URL: {account.get('source_url') or '—'}")
            st.write(f"Provider: `{account.get('provider')}` · collected at `{account.get('collected_at')}`")
            if account.get("missing_fields"):
                st.caption("Missing fields: " + ", ".join(account["missing_fields"]))
            if account.get("affiliations"):
                st.write("**Explicit affiliations**")
                _dataframe(account["affiliations"])
    if report["organizations"]:
        st.subheader("Organizations from explicit affiliations")
        _dataframe(
            [
                {
                    "organization_id": org["organization_id"],
                    "name": org["name"],
                    "domains": ", ".join(org.get("domains", [])),
                    "verification_status": org["verification_status"],
                    "evidence_ids": ", ".join(org.get("evidence_ids", [])),
                    "source_urls": ", ".join(org.get("source_urls", [])),
                }
                for org in report["organizations"]
            ]
        )


def page_posts(report: dict[str, Any] | None) -> None:
    st.header("Posts and Activity")
    if report is None:
        _empty_state("Select or create an investigation in the sidebar.")
        return
    _status_banner(report)
    if not report["posts"]:
        _empty_state("No live posts are available. No synthetic posts are shown.")
        return
    activity = report["analysis"]["content"]["activity_summary"]
    cols = st.columns(6)
    cols[0].metric("Posts", activity["total_posts"])
    cols[1].metric("With links", activity["posts_with_links"])
    cols[2].metric("With hashtags", activity["posts_with_hashtags"])
    cols[3].metric("Replies", activity["posts_that_are_replies"])
    cols[4].metric("Quotes", activity["posts_that_quote"])
    cols[5].metric("Reposts", activity["posts_that_are_reposts"])
    st.caption(
        f"Earliest post: {activity['earliest_post_at'] or 'unknown'} · Latest post: {activity['latest_post_at'] or 'unknown'} · "
        f"Posts with timestamp: {activity['posts_with_timestamp']}"
    )
    _dataframe(
        [
            {
                "post_id": post["post_id"],
                "published_at": post["published_at"],
                "retrieved_at": post["retrieved_at"],
                "author": post.get("author_username") or post.get("author_account_id"),
                "text": post.get("text"),
                "hashtags": ", ".join(post.get("hashtags", [])),
                "domains": ", ".join(post.get("domains", [])),
                "likes": post.get("metrics", {}).get("like_count"),
                "replies": post.get("metrics", {}).get("reply_count"),
                "reposts": post.get("metrics", {}).get("repost_count"),
                "quotes": post.get("metrics", {}).get("quote_count"),
                "evidence_id": post.get("evidence_id"),
            }
            for post in report["posts"]
        ]
    )
    for post in report["posts"]:
        with st.expander(f"Post {post['post_id']} — {(post.get('text') or '')[:70]}"):
            st.write(post.get("text") or "_No text returned._")
            col1, col2 = st.columns(2)
            col1.write(f"**Canonical URL**  \n{post.get('canonical_url') or '—'}")
            col1.write(f"**Source URL**  \n{post.get('source_url') or '—'}")
            col1.write(f"**Evidence ID**  \n`{post.get('evidence_id') or 'none'}`")
            col2.write(f"**Reply to**  \n{post.get('in_reply_to_post_id') or '—'}")
            col2.write(f"**Quoted post**  \n{post.get('quoted_post_id') or '—'}")
            col2.write(f"**Reposted post**  \n{post.get('reposted_post_id') or '—'}")
            st.write("**Public metrics (only returned values)**")
            st.json(post.get("metrics") or {})
            st.caption(f"Text field · {post.get('text_source') or 'unknown'} | "
                       f"Conversation · {post.get('conversation_id') or 'unknown'}")
            if post.get("references"):
                st.write("**Referenced posts and authors**")
                if any(ref.get("via_post_id") for ref in post["references"]):
                    st.caption("via_post_id identifies the embedded post that made the reference.")
                _dataframe(post["references"])
            if post.get("mentions"):
                st.write("**Mentions**")
                _dataframe(post["mentions"])
            if post.get("urls"):
                st.write("**URLs**")
                for url in post["urls"]:
                    st.write(url)
            if post.get("media"):
                st.write("**Media metadata**")
                _dataframe(post["media"])
            if post.get("missing_fields"):
                st.caption("Missing fields: " + ", ".join(post["missing_fields"]))


def page_content(report: dict[str, Any] | None) -> None:
    st.header("Content Intelligence")
    if report is None:
        _empty_state("Select or create an investigation in the sidebar.")
        return
    _status_banner(report)
    content = report["analysis"]["content"]
    if not report["posts"]:
        _empty_state("Content analysis is unavailable because no live posts were collected.")
        return
    st.caption(
        "Transparent, deterministic observations: hashtag/term frequencies, domains, mentions, media counts and available metrics. "
        "No semantic black box or fabricated metrics."
    )
    col1, col2 = st.columns(2)
    with col1:
        st.subheader("Hashtags")
        _dataframe(content["hashtag_counts"])
        st.subheader("Mentions")
        _dataframe(content["mention_counts"])
    with col2:
        st.subheader("Linked domains")
        _dataframe(content["domain_counts"])
        st.subheader("Frequent terms")
        _dataframe(content["topic_terms"])
    if content.get("document_references"):
        st.subheader("Document links")
        st.caption("Based on URL suffixes. No linked files were opened.")
        _dataframe(content["document_references"])
    st.subheader("Media summary")
    st.json(content["media_summary"])
    st.subheader("Available public metric summary")
    if content["metric_summary"]:
        _dataframe(
            [{"metric": key, **value} for key, value in content["metric_summary"].items()]
        )
    else:
        st.info("No public metrics were returned by the provider.")
    st.subheader("Activity summary")
    st.json(content["activity_summary"])


def page_graph(report: dict[str, Any] | None) -> None:
    st.header("Relationship Graph")
    if report is None:
        _empty_state("Select or create an investigation in the sidebar.")
        return
    _status_banner(report)
    graph = report["graph"]
    corrections = report.get("analysis", {}).get("corrections")
    if corrections:
        st.info(
            "Corrected relationship semantics (analysis-corrections-v1): repost activity is "
            "separated from authored content, and mentions inside reposted text are shown as "
            "'mentioned_in_reposted_content'. These are derived interpretations over "
            "SHA-256-verified evidence, NOT analyst verification. "
            "Placeholder nodes (referenced only, not independently collected) are marked in "
            "the detail panel."
        )
    st.caption(
        "Node types: account, post, organization, domain, url, media. "
        "Edges: authored, mentions, mentioned_in_reposted_content, replies_to, quotes, reposts, links_to, declared_organization, verified_affiliation, has_media. "
        "Every edge carries evidence IDs, source URLs, verification status and a category separating observed interactions from affiliations."
    )
    if not graph["nodes"]:
        _empty_state("No verified records are available for a graph.")
        render_relationship_graph(graph, height=120)
        return
    metadata = graph["metadata"]
    cols = st.columns(4)
    cols[0].metric("Nodes", metadata["node_count"])
    cols[1].metric("Edges", metadata["edge_count"])
    cols[2].metric("Observed interactions", metadata["edge_category_counts"].get("observed_interaction", 0))
    cols[3].metric("Affiliation edges", metadata["edge_category_counts"].get("declared_affiliation", 0) + metadata["edge_category_counts"].get("verified_affiliation", 0))
    render_relationship_graph(graph, height=720, evidence=report["evidence"])
    st.caption(
        f"Every edge has evidence: {metadata['every_edge_has_evidence']} · "
        f"Edge verification: {metadata.get('edge_verification', 'persisted_evidence_assertions')} · "
        "Graph export is available in the toolbar and via Reports & Export."
    )
    with st.expander("Graph tables (nodes and edges with evidence metadata)"):
        st.write("Nodes")
        _dataframe(graph["nodes"])
        st.write("Edges")
        _dataframe(
            [
                {
                    "id": edge["id"],
                    "source": edge["source"],
                    "target": edge["target"],
                    "type": edge["type"],
                    "category": edge["category"],
                    "verification_status": edge["verification_status"],
                    "published_at": edge.get("published_at"),
                    "observed_at": edge.get("observed_at"),
                    "retrieved_at": edge.get("retrieved_at"),
                    "analyst_verified_at": edge.get("analyst_verified_at"),
                    "attribution_notes": " | ".join(edge.get("properties", {}).get("attribution_notes") or []),
                    "evidence_ids": ", ".join(edge["evidence_ids"]),
                    "source_urls": ", ".join(edge["source_urls"]),
                }
                for edge in graph["edges"]
            ]
        )


def page_exposure(report: dict[str, Any] | None) -> None:
    st.header("Organizational Exposure")
    if report is None:
        _empty_state("Select or create an investigation in the sidebar.")
        return
    _status_banner(report)
    st.caption(
        "Classifications are explicit: OBSERVATION, POTENTIAL_EXPOSURE, CONFIRMED_FINDING. "
        "No individual phishing susceptibility scores, target rankings, or inferred private relationships are produced."
    )
    counts = report["analysis"]["exposure"]["classifications"]
    cols = st.columns(3)
    cols[0].metric("OBSERVATION", counts.get("OBSERVATION", 0))
    cols[1].metric("POTENTIAL_EXPOSURE", counts.get("POTENTIAL_EXPOSURE", 0))
    cols[2].metric("CONFIRMED_FINDING", counts.get("CONFIRMED_FINDING", 0))
    findings = report["findings"]
    if not findings:
        _empty_state("No evidence-backed findings were generated. For blocked/empty investigations, no findings are fabricated.")
        return
    for finding in findings:
        badge = {
            "OBSERVATION": "🔎",
            "POTENTIAL_EXPOSURE": "⚠️",
            "CONFIRMED_FINDING": "✅",
        }.get(finding["classification"], "•")
        with st.container(border=True):
            st.subheader(f"{badge} {finding['classification']} — {finding['title']}")
            st.write(finding["description"])
            st.write("**Evidence IDs:** " + ", ".join(f"`{eid}`" for eid in finding["evidence_ids"]))
            st.write("**Source URLs:** " + (", ".join(finding["source_urls"]) or "—"))
            st.write(f"**Analyst review required:** {finding['analyst_review_required']}")
            st.caption(f"Analyst verification time · {finding.get('verified_at') or 'Unverified'}")
            st.write(f"**Recommendation:** {finding.get('recommendation') or '—'}")
            if finding.get("limitations"):
                st.caption("Limitations: " + " | ".join(finding["limitations"]))


def page_evidence(report: dict[str, Any] | None, app: Application, investigation_id: str | None) -> None:
    st.header("Evidence and Data Quality")
    if report is None or investigation_id is None:
        _empty_state("Select or create an investigation in the sidebar.")
        return
    _status_banner(report)
    integrity = report["evidence_integrity"]
    cols = st.columns(3)
    cols[0].metric("Evidence integrity", "N/A" if integrity["all_valid"] is None else integrity["status"])
    cols[1].metric("Evidence records", integrity["evidence_count"])
    cols[2].metric("Verified records", integrity["verified_count"])
    if st.button("Re-verify stored SHA-256 hashes"):
        integrity = app.report(investigation_id)["evidence_integrity"]
        if integrity["status"] == "FAILED":
            st.error("Evidence integrity failed. Check response hashes, retained rows and relationship references.")
            for check in integrity["checks"]:
                if not check["valid"]:
                    st.error(f"{check['evidence_id']} · {check['reason']}")
        elif integrity["all_valid"] is None:
            st.info("No evidence files exist to verify (NOT_APPLICABLE_NO_EVIDENCE).")
        else:
            st.success("Evidence hashes and relationship references verified.")
    if not report["evidence"]:
        st.info("No raw evidence records are available.")
    else:
        _dataframe(
            [
                {
                    "evidence_id": item["evidence_id"],
                    "provider": item["provider"],
                    "source_url": item["source_url"],
                    "endpoint": item["endpoint"],
                    "retrieved_at": item["retrieved_at"],
                    "representation": item.get("representation"),
                    "run": (item.get("page") or {}).get("run_id"),
                    "page": (item.get("page") or {}).get("index"),
                    "page_error": (item.get("page") or {}).get("error_code"),
                    "http_status": item["http_status"],
                    "content_type": item["content_type"],
                    "content_sha256": item["content_sha256"],
                    "metadata_sha256": item.get("metadata_sha256"),
                    "byte_size": item["byte_size"],
                    "stored_path": item["stored_path"],
                    "entity_refs": ", ".join(item.get("entity_refs", [])),
                    "missing_fields": ", ".join(item.get("missing_fields", [])),
                }
                for item in report["evidence"]
            ]
        )
        st.caption("Integrity checks")
        _dataframe(integrity["checks"])
    st.subheader("Coverage")
    st.json(report["coverage"])
    st.subheader("Collection runs")
    runs = report["collection"]["runs"]
    if not runs:
        st.info("No collection runs recorded.")
    else:
        _dataframe(
            [
                {
                    "run_id": run["run_id"],
                    "provider": run["provider"],
                    "status": run["status"],
                    "started_at": run["started_at"],
                    "finished_at": run["finished_at"],
                    "error_code": run["error_code"],
                    "accounts_collected": run["accounts_collected"],
                    "posts_collected": run["posts_collected"],
                    "interactions_collected": run["interactions_collected"],
                    "evidence_collected": run["evidence_collected"],
                    "error_message": run["error_message"],
                }
                for run in runs
            ]
        )
        for run in runs:
            if run.get("limitations"):
                with st.expander(f"Limitations for run {run['run_id']}"):
                    for item in run["limitations"]:
                        st.write(f"- {item}")
    st.subheader("Known limitations")
    for limitation in report["limitations"]:
        st.write(f"- {limitation}")
    st.subheader("Analyst review")
    st.write(f"Required: {report['analyst_review']['required']}")
    for note in report["analyst_review"]["notes"]:
        st.write(f"- {note}")


def page_reports(report: dict[str, Any] | None, app: Application, investigation_id: str | None, selected_page: str) -> None:
    st.header("Reports and Export")
    if report is None or investigation_id is None:
        _empty_state("Select or create an investigation in the sidebar.")
        return
    _status_banner(report)
    st.caption(
        f"Schema `{report['schema_version']}` · report status `{report['report_status']}` · "
        f"complete for scope `{report['is_complete']}` · report ID `{report['report_id']}`"
    )
    if not report["accounts"] and not report["posts"]:
        st.info("Status-only export. No profile, posts or evidence files were collected.")
    try:
        formats = ["json", "csv", "pdf"] if report["evidence_integrity"]["status"] == "FAILED" else ["json", "csv", "pdf", "zip"]
        outputs = export_formats(report, app.evidence, app.settings.reports_dir / investigation_id, formats=formats)
    except Exception as exc:
        st.error(f"Export failed: {exc}")
        return
    cols = st.columns(4)
    for col, (fmt, label, mime, path) in zip(
        cols,
        [
            ("json", "JSON report", "application/json", outputs["json"]),
            ("csv", "CSV tables (ZIP)", "application/zip", outputs["csv"]),
            ("zip", "Evidence ZIP", "application/zip", outputs.get("zip")),
            ("pdf", "PDF report", "application/pdf", outputs["pdf"]),
        ],
    ):
        with col:
            if path is None:
                st.warning("Evidence bundle withheld")
                continue
            st.download_button(
                label,
                data=Path(path).read_bytes(),
                file_name=Path(path).name,
                mime=mime,
                key=f"download_{fmt}",
                **({"width": "stretch"} if hasattr(st, "iframe") else {"use_container_width": True}),
            )

    st.subheader("Integration JSON preview")
    st.json(report, expanded=False)
    with st.expander("Generated report paths"):
        for path in outputs.values():
            st.code(str(path), language="text")
    st.caption("PDF and ZIP generation happen locally in the reports directory. No cloud service is used.")


# ---------------------------------------------------------------------------
# Sidebar and routing
# ---------------------------------------------------------------------------
def main() -> None:
    app = _get_app()
    st.sidebar.title("DoSec TargetForge")
    st.sidebar.caption(f"X OSINT Module · v{APP_VERSION} · `{SCHEMA_VERSION}`")

    investigations = app.repository.list_investigations()
    ids = [inv.investigation_id for inv in investigations]
    labels = {inv.investigation_id: f"@{inv.target_username} · {inv.status.value} · {inv.investigation_id[-6:]}" for inv in investigations}
    default_id = st.session_state.get("selected_investigation")
    if default_id not in ids:
        default_id = ids[0] if ids else None
    if ids:
        selected = st.sidebar.selectbox(
            "Investigation",
            options=ids,
            index=ids.index(default_id) if default_id in ids else 0,
            format_func=lambda value: labels.get(value, value),
        )
        st.session_state["selected_investigation"] = selected
    else:
        selected = None
        st.session_state.pop("selected_investigation", None)
        st.sidebar.info("No investigations yet. Create one from 'New Investigation'.")

    page = st.sidebar.radio("Workspace", PAGES, index=PAGES.index("New Investigation") if selected is None else 0)
    st.sidebar.divider()
    st.sidebar.caption("Live provider status")
    for health in app.router.health_matrix():
        if health.status.value == "BLOCKED":
            st.sidebar.error(f"{health.provider_id}: {health.status.value}")
        else:
            st.sidebar.success(f"{health.provider_id}: {health.status.value}")
    st.sidebar.caption("Local storage · SQLite")

    report = _load_report(app, selected) if selected else None
    if page == "New Investigation":
        page_new_investigation(app)
        if selected and report is not None and st.session_state.get("last_outcome_id") == selected:
            st.divider()
            st.subheader("Latest investigation outcome")
            _status_banner(report)
    elif page == "Public Profile Overview":
        page_profile(report)
    elif page == "Posts and Activity":
        page_posts(report)
    elif page == "Content Intelligence":
        page_content(report)
    elif page == "Relationship Graph":
        page_graph(report)
    elif page == "Organizational Exposure":
        page_exposure(report)
    elif page == "Evidence and Data Quality":
        page_evidence(report, app, selected)
    elif page == "Reports and Export":
        page_reports(report, app, selected, page)


if __name__ == "__main__":
    main()
