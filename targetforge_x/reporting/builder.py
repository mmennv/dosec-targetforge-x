"""Build the versioned integration report from stored evidence and analysis."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Optional

from ..analysis import analyze_content
from ..config import APP_VERSION, SCHEMA_VERSION
from ..evidence.manager import EvidenceManager
from ..graph import build_graph
from ..models import (
    FindingClassification,
    InvestigationStatus,
    utc_now,
)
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

    accounts = repository.list_accounts(investigation_id)
    posts = repository.list_posts(investigation_id)
    interactions = repository.list_interactions(investigation_id)
    organizations = repository.list_organizations(investigation_id)
    evidence = repository.list_evidence(investigation_id)
    findings = repository.list_findings(investigation_id)
    runs = repository.list_collection_runs(investigation_id)
    verification = evidence_manager.verify_all(investigation_id)
    valid_ids = {item.evidence_id for item in verification if item.valid}
    referenced = {item.evidence_id for item in [*accounts, *posts]}
    referenced.update(media.evidence_id for post in posts for media in post.media)
    linked = [*interactions, *organizations, *findings]
    for item in linked:
        referenced.update(item.evidence_ids)
    invalid_refs = not referenced <= valid_ids or any(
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
    # Quarantine derived results if their chain of evidence cannot be verified.
    if invalid_refs:
        interactions, findings = [], []
    graph = build_graph(accounts, posts, interactions, organizations) if not invalid_refs else build_graph([], [], [], [])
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

    has_live_profile = bool(accounts)
    has_live_posts = bool(posts)
    is_complete = (
        investigation.status == InvestigationStatus.FULL_LIVE_SUCCESS
        and has_live_profile
        and len(posts) >= 2
        and any(i.source_post_id for i in interactions)
        and all_valid
    )

    if not accounts and not posts:
        blocked_run = latest_run is not None and latest_run.status.value == "BLOCKED"
        if investigation.status == InvestigationStatus.BLOCKED or blocked_run:
            report_status = "BLOCKED"
        elif investigation.status == InvestigationStatus.FAILED:
            report_status = "FAILED"
        else:
            report_status = "NO_LIVE_DATA"
    elif is_complete:
        report_status = "FULL_LIVE_SUCCESS"
    elif invalid_refs or (evidence and not all_valid):
        report_status = "EVIDENCE_INTEGRITY_FAILED"
    else:
        report_status = "PARTIAL_LIVE_SUCCESS" if (has_live_profile or has_live_posts) else "FAILED"

    limitations: list[str] = []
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
        limitations.insert(0, "At least one stored evidence file failed SHA-256 or byte-size verification.")
    if invalid_refs:
        limitations.insert(0, "Evidence references could not be verified. Derived results are withheld.")
    limitations.append("SHA-256 checks retained bytes only. Source accuracy requires independent review.")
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
    primary_account = _dump(accounts[0]) if accounts else None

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
            "posts_with_publication_time": sum(post.published_at is not None for post in posts),
            "posts_with_missing_fields": sum(bool(post.missing_fields) for post in posts),
            "edges_with_event_time": graph["metadata"]["edges_with_observation_timestamp"],
            "derived_results_withheld": invalid_refs,
        },
        "primary_account": primary_account,
        "accounts": [_dump(account) for account in accounts],
        "posts": [_dump(post) for post in posts],
        "media": [
            {
                "post_id": post.post_id,
                **_dump(media),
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
