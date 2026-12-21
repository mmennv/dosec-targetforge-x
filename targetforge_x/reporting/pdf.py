"""PDF intelligence report generated with ReportLab."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Iterable, Optional
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer


def _clean(value: Any) -> str:
    text = "" if value is None else str(value)
    # Keep unrenderable code points recoverable with the built-in PDF font.
    return text.replace("—", "-").replace("→", "->").encode("latin-1", "backslashreplace").decode("latin-1")


def _escaped(value: Any) -> str:
    return escape(_clean(value)).replace("\n", "<br/>")


def _value_list(values: Optional[Iterable[Any]], empty: str = "none") -> str:
    items = [str(item) for item in (values or []) if item not in (None, "")]
    return ", ".join(items) if items else empty


def _footer(canvas, doc) -> None:
    canvas.saveState()
    canvas.setFont("Helvetica", 8)
    canvas.setFillColor(colors.HexColor("#4b5563"))
    canvas.drawString(18 * mm, 10 * mm, "DoSec TargetForge - X OSINT Module - Evidence-based report")
    canvas.drawRightString(A4[0] - 18 * mm, 10 * mm, f"Page {doc.page}")
    canvas.restoreState()


def write_pdf(report: dict[str, Any], path: str | Path) -> Path:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)

    styles = getSampleStyleSheet()
    title = ParagraphStyle("TFTitle", parent=styles["Title"], fontName="Helvetica-Bold", fontSize=18, leading=22, spaceAfter=6)
    subtitle = ParagraphStyle("TFSub", parent=styles["Normal"], fontName="Helvetica", fontSize=9, leading=12, textColor=colors.HexColor("#374151"))
    h2 = ParagraphStyle("TFH2", parent=styles["Heading2"], fontName="Helvetica-Bold", fontSize=12.5, leading=16, spaceBefore=12, spaceAfter=5, textColor=colors.HexColor("#111827"))
    body = ParagraphStyle("TFBody", parent=styles["BodyText"], fontName="Helvetica", fontSize=9.2, leading=12.6, spaceAfter=4)
    small = ParagraphStyle("TFSmall", parent=styles["BodyText"], fontName="Helvetica", fontSize=8.2, leading=11, textColor=colors.HexColor("#374151"), spaceAfter=3)
    status_style = ParagraphStyle(
        "TFStatus", parent=body, fontName="Helvetica-Bold", fontSize=10.5, leading=14,
        backColor=colors.HexColor("#eef2ff"), borderPadding=6, spaceBefore=4, spaceAfter=10,
    )

    story: list[Any] = []

    def p(text: Any, style=body) -> None:
        story.append(Paragraph(_escaped(text), style))

    def heading(text: str) -> None:
        story.append(Paragraph(_escaped(text), h2))

    def bullet(text: str) -> None:
        p(f"- {text}", small)

    inv = report.get("investigation", {})
    graph = report.get("graph", {})
    metadata = graph.get("metadata", {})
    counts = report.get("collection", {}).get("records_collected", {})
    integrity = report.get("evidence_integrity", {})
    analyst = report.get("analyst_review", {})

    p("DoSec TargetForge - X OSINT Investigation Report" if report.get("is_complete")
      else "DoSec TargetForge - Incomplete collection", title)
    p(
        f"Report ID: {report.get('report_id')} | Schema: {report.get('schema_version')} | "
        f"Generated: {report.get('generated_at')} | Module: {report.get('module_version')}",
        subtitle,
    )
    story.append(Spacer(1, 5 * mm))
    p(
        f"STATUS: {report.get('report_status')} | COMPLETE FOR SCOPE: {report.get('is_complete')} | "
        f"Investigation: {inv.get('investigation_id')} | Target: @{inv.get('target_username')}",
        status_style,
    )
    p(report.get("completion_note", ""), small)

    heading("1. Scope and source coverage")
    scope = report.get("scope", {})
    p(f"Target username: @{scope.get('target_username')}")
    p(f"Canonical target URL: {scope.get('target_url') or 'not provided'}")
    p(f"Requested post limit: {scope.get('requested_limit')}")
    p(f"Scope notes: {scope.get('scope_notes') or 'not provided'}")
    p(f"Provider: {inv.get('provider') or 'none'}; Investigation status: {inv.get('status')}")
    runs = report.get("collection", {}).get("runs", [])
    if runs:
        seen_errors = set()
        for run in runs:
            p(
                f"Collection run {run.get('run_id')}: {run.get('status')} | provider={run.get('provider')} | "
                f"accounts={run.get('accounts_collected')} posts={run.get('posts_collected')} "
                f"interactions={run.get('interactions_collected')} evidence={run.get('evidence_collected')}"
            )
            if run.get("error_code") and run.get("error_message") not in seen_errors:
                seen_errors.add(run.get("error_message"))
                p(f"Run error: {run.get('error_code')} - {run.get('error_message')}", small)
    else:
        p("No collection runs recorded.")
    p(
        f"Live records: accounts={counts.get('accounts', 0)}, posts={counts.get('posts', 0)}, "
        f"media={counts.get('media', 0)}, interactions={counts.get('interactions', 0)}, "
        f"organizations={counts.get('organizations', 0)}, findings={counts.get('findings', 0)}, "
        f"evidence={counts.get('evidence', 0)}, graph nodes={metadata.get('node_count', 0)}, "
        f"graph edges={metadata.get('edge_count', 0)}."
    )
    for dataset in report.get("collection", {}).get("datasets", []):
        p(f"{dataset['dataset']} | {dataset['status']} | {dataset['collected_count']} collected "
          f"of {dataset['requested_limit']} requested | {dataset.get('error_code') or 'within sample'}", small)
    p(report.get("source_attribution", {}).get("data_policy", ""), small)
    for provider in report.get("source_attribution", {}).get("providers", []):
        p(f"Provider {provider.get('provider_id')}: {provider.get('status')} | {provider.get('display_name')}", small)

    coverage = report.get("coverage", {})
    p(f"Latest run | responses {coverage.get('retrieved_pages')} | post pages {coverage.get('post_pages')} | "
      f"distinct posts {coverage.get('available_distinct_posts')} | partial {coverage.get('partial')} | "
      f"stop {coverage.get('pagination_stop')} | integrity {coverage.get('evidence_integrity')}", small)
    p(f"Posts with publication time: {coverage.get('posts_with_publication_time')} | "
      f"Posts with missing fields: {coverage.get('posts_with_missing_fields')} | "
      f"Edges with an event time: {coverage.get('edges_with_event_time')}", small)
    if report.get("report_status") == "BLOCKED" and not counts.get("evidence"):
        heading("2. Collection limitations")
        p("No evidence, interactions or findings are available. This document records a blocked request only.")
        p("Integrity verification does not apply because no source bytes were retrieved.")
        for note in report.get("limitations", []):
            if not any(note == run.get("error_message") for run in runs):
                bullet(note)
    else:
        heading("2. Account information")
        accounts = report.get("accounts", [])
        if not accounts:
            p("No live account records were collected for this investigation.")
        for account in accounts:
            p(
                f"@{account.get('username')} (ID: {account.get('account_id')}) | Display name: "
                f"{account.get('display_name')} | Verified: {account.get('verified')} "
                f"({account.get('verification_type') or 'no type'})"
            )
            p(f"Bio: {account.get('bio') or 'not returned'}", small)
            entities = account.get("profile_entities") or {}
            if any(entities.values()):
                p(f"Bio mentions {_value_list(entities.get('bio_mentions'))} | "
                  f"hashtags {_value_list(entities.get('bio_hashtags'))} | "
                  f"website links {_value_list(entities.get('website_links'))}", small)
            p(
                f"Website: {account.get('website') or 'not returned'} | Location: {account.get('location') or 'not returned'} | "
                f"Metrics: {account.get('metrics')}",
                small,
            )
            p(
                f"Blue verified: {account.get('blue_verified')} | Protected: {account.get('protected')} | "
                f"Identity verified: {account.get('identity_verified')} | "
                f"Pinned posts: {_value_list(account.get('pinned_post_ids'))} | "
                f"Bio URLs: {_value_list(account.get('bio_urls'))}",
                small,
            )
            p(
                f"Evidence: {account.get('evidence_id') or 'none'} | Source: {account.get('source_url') or 'none'} | "
                f"Missing fields: {_value_list(account.get('missing_fields'))}",
                small,
            )

        heading("3. Posts and activity")
        posts = report.get("posts", [])
        content = report.get("analysis", {}).get("content", {})
        activity = content.get("activity_summary", {})
        corrections = report.get("analysis", {}).get("corrections", {})
        classification_summary = corrections.get("classification_summary")
        if not posts:
            p("No live posts were collected; activity analysis is unavailable.")
        else:
            p(
                f"Collected posts: {len(posts)} | With timestamp: {activity.get('posts_with_timestamp', 0)} | "
                f"Earliest: {activity.get('earliest_post_at') or 'unknown'} | Latest: {activity.get('latest_post_at') or 'unknown'}"
            )
            p(
                f"Posts with links: {activity.get('posts_with_links', 0)} | with hashtags: {activity.get('posts_with_hashtags', 0)} | "
                f"replies: {activity.get('posts_that_are_replies', 0)} | quotes: {activity.get('posts_that_quote', 0)} | "
                f"reposts: {activity.get('posts_that_are_reposts', 0)} "
                f"(explicit repost ID: {activity.get('posts_with_explicit_repost_id', 0)} | "
                f"reposts of quotes: {activity.get('posts_that_are_reposts_of_quotes', 0)} | "
                f"reposts without explicit origin ID: {activity.get('reposts_without_explicit_origin_id', 0)})"
            )
            if classification_summary:
                p(
                    "Evidence-based classification: "
                    + " | ".join(
                        f"{kind}: {count}"
                        for kind, count in sorted(classification_summary.items())
                    ),
                    small,
                )
                p(
                    "A repost can also be a quote. The timeline actor may be sharing someone else's "
                    "text. A handle in a leading RT marker does not establish an original post ID.",
                    small,
                )
            for post in posts:
                classification = post.get("post_classification") or {}
                p(
                    f"Post {post.get('post_id')} | kind={classification.get('kind', 'unknown')} | "
                    f"published_at={post.get('published_at') or 'unknown'} | "
                    f"retrieved_at={post.get('retrieved_at') or 'unknown'} | "
                    f"timeline actor={post.get('author_username') or post.get('author_account_id') or 'unknown'} | "
                    f"evidence={post.get('evidence_id') or 'none'}",
                    small,
                )
                if classification.get("attribution_notes"):
                    for note in classification["attribution_notes"]:
                        p(f"Attribution note: {note}", small)
                p(f"Source: {post.get('source_url') or 'unknown'}", small)
                p(f"Text ({post.get('text_source') or 'source field unknown'}) "
                  f"{post.get('text') or '[not returned]'}", small)
                p(f"Conversation {post.get('conversation_id') or 'unknown'}", small)
                for ref in post.get("references", []):
                    origin = ref.get("via_post_id") or post["post_id"]
                    p(f"Post {origin} | {ref['kind']} | post {ref.get('post_id') or 'unknown'} | "
                      f"referenced author {ref.get('author_username') or ref.get('author_account_id') or 'unknown'} | "
                      f"published {ref.get('published_at') or 'unknown'}", small)
                for media in post.get("media", []):
                    p(f"Media {media['media_key']} | {media['media_type']} | "
                      f"duration ms {media.get('duration_millis')} | ratio {media.get('aspect_ratio')} | "
                      f"source post {media.get('source_status_id')} | source user {media.get('source_user_id')} | "
                      f"alt {media.get('alt_text') or 'unknown'} | URL {media.get('url') or 'unknown'}", small)
                p(
                    f"Metrics: {post.get('metrics') or 'none returned'} | URLs: {_value_list(post.get('urls'))} | "
                    f"Hashtags: {_value_list(post.get('hashtags'))} | Missing: {_value_list(post.get('missing_fields'))}",
                    small,
                )

        for reference in content.get("document_references", []):
            p(f"Document link (suffix only) {reference['url']} | Evidence {reference['evidence_id']}", small)
        heading("4. Interactions and relationship graph")
        corrections = report.get("analysis", {}).get("corrections", {})
        if corrections:
            p(
                "Corrected relationship semantics applied: repost activity is separated from authored "
                "content, and mentions inside reposted text are reported as "
                "'mentioned_in_reposted_content' rather than the timeline owner's own mentions. "
                "These are derived interpretations over the same SHA-256-verified evidence; they are "
                "NOT analyst verification.",
                small,
            )
        p(
            f"Graph nodes: {metadata.get('node_count', 0)} {metadata.get('node_counts', {})}; edges: "
            f"{metadata.get('edge_count', 0)} {metadata.get('edge_counts', {})}; categories: "
            f"{metadata.get('edge_category_counts', {})}."
        )
        p(
            "Every edge must carry evidence IDs, source URLs, a relationship type, a verification status, "
            "separate source publication, retrieval and analyst verification timestamps (null when unknown) "
            "and a category separating observed interactions from declared or verified affiliations.",
            small,
        )
        interactions = report.get("interactions", [])
        if not interactions:
            p("No evidence-backed interactions were generated.")
        attribution_by_id = {
            edge.get("properties", {}).get("interaction_id"): edge.get("properties", {}).get("attribution_notes")
            for edge in report.get("graph", {}).get("edges", [])
        }
        for interaction in interactions:
            p(
                f"{interaction.get('relationship_type')} [{interaction.get('verification_status')}]: "
                f"{interaction.get('source_entity')} -> {interaction.get('target_entity')} | "
                f"observed_at={interaction.get('observed_at') or 'unknown'} | "
                f"source_published_at={interaction.get('source_published_at') or 'not returned'} | "
                f"retrieved_at={interaction.get('retrieved_at') or 'not returned'} | "
                f"analyst_verified_at={interaction.get('analyst_verified_at') or 'not returned'} | "
                f"evidence={_value_list(interaction.get('evidence_ids'))} | sources={_value_list(interaction.get('source_urls'))}",
                small,
            )
            for note in attribution_by_id.get(interaction.get("interaction_id")) or []:
                p(f"Attribution note: {note}", small)

        heading("5. Organizational exposure and findings")
        findings = report.get("findings", [])
        if not findings:
            p("No evidence-backed findings were generated for this investigation.")
        for finding in findings:
            p(f"{finding.get('classification')}: {finding.get('title')}")
            p(f"Analyst verification time: {finding.get('verified_at') or 'unverified'}", small)
            p(finding.get("description", ""), small)
            p(
                f"Evidence: {_value_list(finding.get('evidence_ids'))} | Sources: {_value_list(finding.get('source_urls'))} | "
                f"Analyst review required: {finding.get('analyst_review_required')}",
                small,
            )
            p(f"Recommendation: {finding.get('recommendation') or 'none'}", small)
            p(f"Limitations: {_value_list(finding.get('limitations'))}", small)

        heading("6. Content intelligence observations")
        if not posts:
            p("Content observations are unavailable because no live posts were collected.")
        else:
            hashtags_text = _value_list(
                [f"#{h.get('hashtag')} ({h.get('count')})" for h in content.get("hashtag_counts", [])],
                "none",
            )
            domains_text = _value_list(
                [f"{d.get('domain')} ({d.get('count')})" for d in content.get("domain_counts", [])],
                "none",
            )
            mentions_text = _value_list(
                [f"{m.get('mention')} ({m.get('count')})" for m in content.get("mention_counts", [])],
                "none",
            )
            terms_text = _value_list(
                [f"{t.get('term')} ({t.get('count')})" for t in content.get("topic_terms", [])],
                "none",
            )
            p(f"Top hashtags: {hashtags_text}", small)
            p(f"Linked domains: {domains_text}", small)
            p(f"Mentions: {mentions_text}", small)
            p(f"Frequent terms: {terms_text}", small)
            p(f"Metric summary: {content.get('metric_summary') or 'no metrics returned'}", small)
            for note in content.get("notes", []):
                bullet(note)

        heading("7. Evidence and data integrity")
        p(
            f"Evidence integrity: {integrity.get('status')} | verified {integrity.get('verified_count', 0)} of "
            f"{integrity.get('evidence_count', 0)} evidence records."
        )
        evidence_items = report.get("evidence", [])
        if not evidence_items:
            p("No raw evidence records exist for this investigation (expected when collection is BLOCKED).")
        for item in evidence_items:
            p(
                f"Evidence {item.get('evidence_id')}: {item.get('provider')} | {item.get('source_url')} | "
                f"{item.get('representation')} | page {(item.get('page') or {}).get('index')} | "
                f"SHA-256 {item.get('content_sha256')} | bytes={item.get('byte_size')} | path={item.get('stored_path')}",
                small,
            )
            p(
                f"Entities: {_value_list(item.get('entity_refs'))} | missing fields: {_value_list(item.get('missing_fields'))} | "
                f"retrieved: {item.get('retrieved_at')} | HTTP: {item.get('http_status')}",
                small,
            )
            metadata = item.get("request_metadata") or {}
            derived = item.get("derived_credits") or {}
            charged = metadata.get("credits_charged", derived.get("charged"))
            remaining = metadata.get("credits_remaining", derived.get("remaining"))
            if charged is not None or remaining is not None:
                p(
                    f"Credits: charged={charged if charged is not None else 'unknown'} "
                    f"remaining={remaining if remaining is not None else 'unknown'} "
                    f"({'explicit request metadata' if 'credits_charged' in metadata else 'derived from retained response meta'})",
                    small,
                )
        credit_usage = report.get("collection", {}).get("credit_usage") or {}
        if credit_usage.get("requests"):
            p(
                f"Credit usage: total charged {credit_usage.get('total_charged') or 'unknown'} | "
                f"latest remaining {credit_usage.get('latest_remaining') or 'unknown'}. {credit_usage.get('basis')}",
                small,
            )

        heading("8. Limitations and analyst review")
        for limitation in report.get("limitations", []):
            bullet(limitation)
        p("Analyst review required: yes.")
        for note in analyst.get("notes", []):
            bullet(note)
        for item in analyst.get("items", []):
            bullet(f"{item.get('classification')} - {item.get('title')} ({item.get('finding_id')}): {item.get('reason')}")

    doc = SimpleDocTemplate(
        str(target),
        pagesize=A4,
        leftMargin=18 * mm,
        rightMargin=18 * mm,
        topMargin=18 * mm,
        bottomMargin=18 * mm,
        title=f"TargetForge X OSINT Report - {inv.get('investigation_id')}",
        author="DoSec TargetForge",
    )
    doc.build(story, onFirstPage=_footer, onLaterPages=_footer)
    return target
