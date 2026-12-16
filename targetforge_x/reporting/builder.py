"""Build the versioned integration report from stored evidence and analysis."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any, Optional

from ..analysis import analyze_content
from ..config import APP_VERSION, SCHEMA_VERSION
from ..evidence.manager import EvidenceManager
from ..graph import build_graph
from ..models import (
    FindingClassification,
    InvestigationStatus,
    ProviderStatus,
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
    graph = build_graph(accounts, posts, interactions, organizations)
    content_analysis = analyze_content(accounts, posts)
    verification = evidence_manager.verify_all(investigation_id)
    verification_dicts = [_dump(item) for item in verification]
    all_valid = bool(verification) and all(item.valid for item in verification)
    integrity_status = (
        "NOT_APPLICABLE_NO_EVIDENCE"
        if not verification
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
        and has_live_posts
        and all_valid
    )

    if not accounts and not posts:
        blocked_run = any(run.status.value == "BLOCKED" for run in runs)
        if investigation.status == InvestigationStatus.BLOCKED or blocked_run:
            report_status = "BLOCKED"
        elif investigation.status == InvestigationStatus.FAILED:
            report_status = "FAILED"
        else:
            report_status = "NO_LIVE_DATA"
    elif is_complete:
        report_status = "FULL_LIVE_SUCCESS"
    elif evidence and not all_valid:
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
    if evidence and not all_valid:
        limitations.insert(0, "At least one stored evidence file failed SHA-256 or byte-size verification.")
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

    report: dict[str, Any] = {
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
                "Only genuinely live, permitted sources may produce investigation records. "
                "No paid API, paid scraping, fixture data, synthetic accounts, or historical archive is used in this report."
            ),
            "providers": [_dump(item) for item in capability_matrix],
            "provider_health": [_dump(item) for item in health_matrix],
        },
        "collection": {
            "latest_run": runs_dump[-1] if runs_dump else None,
            "runs": runs_dump,
            "records_collected": {
                **counts,
                "interactions": len(interactions),
                "organizations": len(organizations),
                "findings": len(findings),
            },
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
            "all_valid": all_valid if evidence else None,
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
