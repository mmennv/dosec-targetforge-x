"""Build the versioned integration report from stored evidence and analysis."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Optional

from ..analysis import analyze_content
from ..collection.normalizer import (
    account_node_id, derive_interactions, matches_profile_author, media_node_id, organization_node_id,
)
from ..config import APP_VERSION, SCHEMA_VERSION
from ..evidence.manager import EvidenceManager
from ..graph import build_graph
from ..models import (
    FindingClassification,
    InvestigationStatus,
    utc_now,
)
from ..models.entities import PageTrace
from ..providers.routing import ProviderRouter
from ..storage.database import Repository


def _unique(values) -> list[str]:
    result: list[str] = []
    for value in values:
        if value and value not in result:
            result.append(value)
    return result


def _dump(model: Any) -> dict[str, Any]:
    return model.model_dump(mode="json")


def continuous_pages(pages: list[PageTrace]) -> bool:
    """A missing response or a discontinuous cursor chain invalidates attribution."""
    seen: set[str] = set()
    for i, page in enumerate(pages):
        if len(set(page.post_ids)) != len(page.post_ids):
            return False
        if i == 0 and (page.cursor_out_sha256 or page.post_ids):
            return False
        token = page.cursor_out_sha256
        if token:
            if page.stop_reason == "exhausted":
                return False
            if token in seen and not (page.stop_reason == "cursor_cycle" or
                                      page.error_code in {"cursor_stalled", "cursor_cycle"}):
                return False
            seen.add(token)
        if page.index != i or page.run_id != pages[0].run_id:
            return False
        if i <= 1 and page.cursor_in_sha256 is not None:
            return False
        if i > 1 and (not page.cursor_in_sha256 or
                      page.cursor_in_sha256 != pages[i - 1].cursor_out_sha256):
            return False
        if page.error_code and page.stop_reason in {"requested_limit", "exhausted"}:
            return False
        if page.error_code and i < len(pages) - 1:
            return False
        if bool(page.stop_reason) != (i == len(pages) - 1):
            return False
    return True


def build_report(
    repository: Repository,
    evidence_manager: EvidenceManager,
    router: ProviderRouter,
    investigation_id: str,
    *,
    generated_at: Optional[datetime] = None,
) -> dict[str, Any]:
    investigation = repository.get_investigation(investigation_id)
    if investigation is None:
        raise KeyError(investigation_id)

    try:
        interactions = repository.list_interactions(investigation_id)
        unreadable_edges = False
    except (ValueError, TypeError, OverflowError):
        interactions = []
        unreadable_edges = True
    organizations = repository.list_organizations(investigation_id)
    evidence = repository.list_evidence(investigation_id)
    findings = repository.list_findings(investigation_id)
    runs = repository.list_collection_runs(investigation_id)
    accounts, posts, verification = evidence_manager.verify_retained(investigation_id, evidence)
    valid_ids = {item.evidence_id for item in verification if item.valid}
    referenced = {item.evidence_id for item in [*accounts, *posts]}
    referenced.update(media.evidence_id for post in posts for media in post.media)
    linked = [*interactions, *organizations, *findings]
    for item in linked:
        referenced.update(item.evidence_ids)
    invalid_refs = unreadable_edges or not referenced <= valid_ids or any(
        not item.evidence_ids or not item.source_urls for item in linked
    )
    # Validate entity attribution in addition to membership in this investigation.
    by_id = {record.evidence_id: set(record.entity_refs) for record in evidence}
    post_refs = {post.post_id: post.evidence_id for post in posts}
    invalid_refs |= any(
        f"post:x:{post.post_id}" not in by_id.get(post.evidence_id, set()) for post in posts
    )
    invalid_refs |= any(
        edge.source_post_id and post_refs.get(edge.source_post_id) not in edge.evidence_ids
        for edge in interactions
    )
    verified = {r.evidence_id: r for r in evidence if r.evidence_id in valid_ids}
    run_pages: dict[str, list[PageTrace]] = {}
    for record in evidence:
        if record.page:
            run_pages.setdefault(record.page.run_id, []).append(record.page)
    # Compare in both directions. Dropping every response of an earlier run
    # otherwise removes it from run_pages and bypasses the continuity check.
    expected_counts = {run.run_id: run.evidence_collected for run in runs}
    invalid_refs |= any(
        not continuous_pages(group) or expected_counts.get(key) != len(group)
        for key, group in run_pages.items()
    )
    if not any(r.representation == "legacy_unknown" for r in evidence):
        invalid_refs |= any(count and key not in run_pages for key, count in expected_counts.items())
    for item in [*accounts, *posts]:
        source = verified.get(item.evidence_id)
        if (not source or not source.page or source.provider != item.provider
                or source.retrieved_at != item.collected_at):
            invalid_refs = True
            continue
        if hasattr(item, "post_id"):
            if not source.page.index or item.post_id not in source.page.post_ids:
                invalid_refs = True
        elif source.page.index != 0:
            invalid_refs = True
    invalid_refs |= any(
        account_node_id(a.account_id, a.username) not in by_id.get(a.evidence_id, set())
        or any(aff.evidence_ids != [a.evidence_id] for aff in a.affiliations)
        for a in accounts
    )
    invalid_refs |= any(
        m.evidence_id != p.evidence_id or media_node_id(m.media_key) not in by_id.get(m.evidence_id, set())
        for p in posts for m in p.media
    )
    invalid_refs |= any(
        organization_node_id(org.organization_id) not in by_id.get(ref, set())
        for org in organizations for ref in org.evidence_ids
    )
    # Re-derive only explicit assertions and require every supporting page to agree.
    # Another page in the same run may support the same assertion. A matching
    # post ID alone is insufficient, and older runs must stay separate.
    support: dict[tuple[str, str], set[str]] = {}
    for record in verified.values():
        if record.page:
            for signature in record.page.edge_refs:
                support.setdefault((record.page.run_id, signature), set()).add(record.evidence_id)
    expected = {edge.support_ref(): edge for edge in derive_interactions(accounts, posts)}
    invalid_refs |= expected.keys() != {edge.support_ref() for edge in interactions}
    for edge in interactions:
        ref = edge.support_ref()
        primary = expected.get(ref)
        if (not primary or primary.retrieved_at != edge.retrieved_at or
                not set(primary.evidence_ids) <= set(edge.evidence_ids) or
                not set(primary.source_urls) <= set(edge.source_urls)):
            invalid_refs = True
        if not edge.supported_by(investigation_id, verified):
            invalid_refs = True
            continue
        origin = verified[edge.evidence_ids[0]].page
        if set(edge.evidence_ids) != support.get((origin.run_id, ref)):
            invalid_refs = True
    if len(verified) != len(evidence):
        invalid_refs = True
    if invalid_refs:
        interactions, findings = [], []
    findings = [item for item in findings if
                item.classification != FindingClassification.CONFIRMED_FINDING or
                (item.verified_at and all(verified[eid].representation == "original_bytes"
                                          for eid in item.evidence_ids))]
    graph = (build_graph(accounts, posts, interactions, organizations,
                         investigation_id=investigation_id, verified_evidence=verified)
             if not invalid_refs else build_graph([], [], [], []))
    content_analysis = analyze_content(accounts, posts) if not invalid_refs else analyze_content([], [])
    verification_dicts = [_dump(item) for item in verification]
    all_valid = bool(verification) and not invalid_refs and all(item.valid for item in verification)
    integrity_status = (
        "NOT_APPLICABLE_NO_EVIDENCE"
        if not verification and not invalid_refs
        else ("VERIFIED" if all_valid else "FAILED")
    )

    capability_matrix = router.capability_matrix()
    health_matrix = router.health_matrix()
    latest_run = runs[-1] if runs else None
    counts = repository.counts(investigation_id)

    latest_pages = run_pages.get(latest_run.run_id, []) if latest_run else []
    latest_records = [r for r in evidence if r.page and latest_run and r.page.run_id == latest_run.run_id]
    latest_ids = {r.evidence_id for r in latest_records}
    latest_posts = {key for page in latest_pages for key in page.post_ids}
    # Re-evaluate saved statuses, including those from before the attribution check.
    latest_account = next((a for a in accounts if a.evidence_id in latest_ids and a.username
                           and a.username.casefold() == investigation.target_username.casefold()), None)
    target_posts = {
        post.post_id for post in posts if post.evidence_id in latest_ids
        and latest_account and matches_profile_author(latest_account, post)
    }
    unconfirmed = latest_posts - target_posts
    source_limits = _unique([
        "Parsed serialization retained without original network bytes."
        if r.representation == "parsed_serialization" else
        "Legacy response lacks page provenance." if r.representation == "legacy_unknown" else
        "Response page metadata unavailable." if not r.page else None
        for r in evidence
    ])
    has_live_profile = bool(accounts)
    has_live_posts = bool(posts)
    is_complete = (
        investigation.status == InvestigationStatus.FULL_LIVE_SUCCESS
        and has_live_profile
        and latest_run is not None and latest_run.status.value == "FULL_LIVE_SUCCESS"
        and bool(latest_pages) and latest_pages[-1].stop_reason in {"exhausted", "requested_limit"}
        and all(r.representation == "original_bytes" and not r.page.error_code for r in latest_records)
        and latest_account is not None and not unconfirmed
        and len(latest_posts) == latest_run.posts_collected >= 2
        and latest_posts == {p.post_id for p in posts if p.evidence_id in latest_ids}
        and any(i.source_post_id and latest_ids.intersection(i.evidence_ids) for i in interactions)
        and all_valid
    )

    if invalid_refs or (evidence and not all_valid):
        report_status = "EVIDENCE_INTEGRITY_FAILED"
    elif not accounts and not posts:
        blocked_run = latest_run is not None and latest_run.status.value == "BLOCKED"
        if investigation.status == InvestigationStatus.BLOCKED or blocked_run:
            report_status = "BLOCKED"
        elif investigation.status == InvestigationStatus.FAILED:
            report_status = "FAILED"
        else:
            report_status = "NO_LIVE_DATA"
    elif is_complete:
        report_status = "FULL_LIVE_SUCCESS"
    else:
        report_status = "PARTIAL_LIVE_SUCCESS" if (has_live_profile or has_live_posts) else "FAILED"

    limitations: list[str] = list(source_limits)
    if unconfirmed and all_valid:
        limitations.append(
            f"Outer-author identity could not be confirmed for {len(unconfirmed)} latest-run posts. "
            "Content summaries include all retained posts, including context from the timeline."
        )
    for run in runs:
        limitations.extend(run.limitations)
    for report in capability_matrix:
        limitations.extend(report.limitations)
    limitations.extend(
        [
            "Only explicitly observable data from a permitted provider is represented; no inferred private relationships are added.",
            "No paid X API, unofficial mirror, access-control bypass, or fabricated record is used.",
        ]
    )
    if not accounts and not posts:
        limitations.insert(
            0,
            "No live profile or posts were collected for this investigation; content analysis, graph edges, and exposure findings are unavailable.",
        )
    if any(not check.valid for check in verification):
        limitations.insert(0, "At least one response failed SHA-256, byte size or metadata verification.")
    if invalid_refs:
        limitations.insert(0, "Evidence references could not be verified. Derived results are withheld.")
    limitations.append(
        "Hashes check retained bytes, available metadata and retained normalized rows where recorded. "
        "Source accuracy requires independent review."
    )
    limitations = _unique(limitations)

    exposure_counts = {kind.value: 0 for kind in FindingClassification}
    for finding in findings:
        exposure_counts[finding.classification.value] += 1

    analyst_items = [
        {
            "finding_id": finding.finding_id,
            "title": finding.title,
            "classification": finding.classification.value,
            "reason": "Evidence-backed classification requires analyst validation before operational use.",
        }
        for finding in findings
    ]
    analyst_notes = [
        "Human analyst review is always required; the module does not make automated employment or targeting decisions.",
        "Findings are classified as OBSERVATION, POTENTIAL_EXPOSURE or CONFIRMED_FINDING and never include individual phishing susceptibility scores or target rankings.",
    ]
    if not accounts and not posts:
        analyst_notes.insert(
            0,
            "No analytical findings were generated because no live data was collected; analysis cannot proceed on fabricated or fixture data.",
        )

    runs_dump = [_dump(run) for run in runs]
    def attributed(item):
        row = _dump(item)
        source = verified.get(item.evidence_id)
        if source and source.page:
            row["source_response"] = {
                "page_id": source.page.page_id, "provider": source.provider,
                "source_url": source.source_url, "operation": source.endpoint,
                "retrieved_at": _dump(source)["retrieved_at"], "sha256": source.content_sha256,
                "representation": source.representation, "page_error": source.page.error_code,
                "evidence_id": source.evidence_id, "stop_reason": source.page.stop_reason,
                "serialization": source.serialization, "page_index": source.page.index,
            }
        return row

    primary_account = attributed(accounts[0]) if accounts else None

    test_only = any(r.provider_id == investigation.provider and r.source_kind == "test_fixture_only"
                    for r in capability_matrix)
    report: dict[str, Any] = {
        "validation_context": "ISOLATED_SOFTWARE_TEST" if test_only else "APPLICATION",
        "schema_version": SCHEMA_VERSION,
        "report_type": "x_osint_investigation",
        "module_version": APP_VERSION,
        "report_id": "rep_" + uuid.uuid4().hex[:12],
        "generated_at": (generated_at or utc_now()).isoformat(),
        "report_status": report_status,
        "is_complete": is_complete,
        "completion_note": (
            "FULL_LIVE_SUCCESS: permitted live profile and posts were collected, with evidence integrity verified."
            if is_complete
            else "NOT COMPLETE: see report_status, collection runs and limitations; no missing data is fabricated."
        ),
        "investigation": _dump(investigation),
        "scope": {
            "target_username": investigation.target_username,
            "target_url": investigation.target_url,
            "requested_limit": investigation.requested_limit,
            "scope_notes": investigation.scope,
            "platform": "x",
            "authorised_use": "Defensive OSINT, security assessment or academic research with analyst oversight.",
        },
        "source_attribution": {
            "data_policy": (
                "Isolated software test. No live acquisition." if test_only else
                "Only genuinely live, permitted sources may produce investigation records. "
                "No paid API, paid scraping, fixture data, synthetic accounts, or historical archive is used in this report."
            ),
            "providers": [_dump(item) for item in capability_matrix],
            "provider_health": [_dump(item) for item in health_matrix],
        },
        "collection": {
            "latest_run": runs_dump[-1] if runs_dump else None,
            "runs": runs_dump,
            "records_collected": counts,
        },
        "coverage": {
            "requested_limit": investigation.requested_limit,
            "posts_retained": len(posts),
            "latest_run_id": latest_run.run_id if latest_run else None,
            "retrieved_pages": len(latest_pages),
            "post_pages": max(0, len(latest_pages) - 1),
            "page_ids": [page.page_id for page in latest_pages],
            "response_pages": [
                {"page_id": r.page.page_id, "role": "profile" if r.page.index == 0 else "posts",
                 "evidence_id": r.evidence_id, "available_posts": r.page.available_count,
                 "retained_posts": len(r.page.post_ids), "error_code": r.page.error_code}
                for r in latest_records
            ],
            "pages_with_errors": sum(bool(p.error_code) for p in latest_pages),
            "available_distinct_posts": len(latest_posts),
            "latest_target_authored_posts": len(target_posts) if not invalid_refs else None,
            "latest_unconfirmed_author_posts": len(unconfirmed) if not invalid_refs else None,
            "post_occurrences": sum(len(p.post_ids) for p in latest_pages),
            "pages_with_normalized_hashes": sum("normalized_sha256_v1" in r.request_metadata
                                                for r in latest_records),
            "pagination_stop": latest_pages[-1].stop_reason if latest_pages else None,
            "latest_error": latest_run.error_code if latest_run else None,
            "partial": report_status == "PARTIAL_LIVE_SUCCESS",
            "latest_run_status": latest_run.status.value if latest_run else None,
            "missing_source_fields": sorted({field for r in latest_records for field in r.missing_fields}),
            "evidence_integrity": integrity_status,
            "unverified_source_limitations": source_limits,
            "posts_with_publication_time": sum(post.published_at is not None for post in posts),
            "posts_with_missing_fields": sum(bool(post.missing_fields) for post in posts),
            "edges_with_event_time": graph["metadata"]["edges_with_observation_timestamp"],
            "derived_results_withheld": invalid_refs,
        },
        "primary_account": primary_account,
        "accounts": [attributed(account) for account in accounts],
        "posts": [
            {**attributed(post), "observed_in": [
                r.evidence_id for r in evidence if r.page and post.post_id in r.page.post_ids
            ]} for post in posts
        ],
        "media": [
            {
                "post_id": post.post_id,
                **attributed(media),
            }
            for post in posts
            for media in post.media
        ],
        "interactions": [_dump(interaction) for interaction in interactions],
        "organizations": [_dump(org) for org in organizations],
        "graph": graph,
        "analysis": {
            "content": content_analysis,
            "exposure": {
                "classifications": exposure_counts,
                "findings": [_dump(finding) for finding in findings],
                "method": (
                    "Deterministic rules over explicitly collected fields. No individual vulnerability score, "
                    "phishing target ranking, or speculative private relationship inference is produced."
                ),
            },
        },
        "findings": [_dump(finding) for finding in findings],
        "evidence": [_dump(record) for record in evidence],
        "evidence_integrity": {
            "status": integrity_status,
            "all_valid": all_valid if evidence or invalid_refs else None,
            "references_valid": not invalid_refs if evidence or invalid_refs else None,
            "verified_count": sum(1 for item in verification if item.valid),
            "evidence_count": len(verification),
            "checks": verification_dicts,
        },
        "limitations": limitations,
        "analyst_review": {
            "required": True,
            "items": analyst_items,
            "notes": analyst_notes,
        },
    }

    if not accounts and not posts:
        report["analysis"]["content"]["notes"] = [
            "No live posts are available; content observations are empty by design.",
            "No synthetic or fixture records were inserted to fill missing data.",
        ]

    return report
