"""Build the versioned integration report from stored evidence and analysis."""

from __future__ import annotations

import hashlib
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

from ..analysis import analyze_content
from ..analysis.corrections import (
    CORRECTION_VERSION,
    classify_post,
    corrected_graph,
    corrected_interactions,
    credit_meta_from_body,
)
from ..collection.normalizer import (
    account_node_id, derive_interactions, matches_profile_author, media_node_id, organization_node_id,
)
from ..config import APP_VERSION, SCHEMA_VERSION
from ..evidence.manager import EvidenceManager
from ..graph import build_graph
from ..graph.datasets import sample_graph
from ..models import (
    FindingClassification,
    InteractionType,
    InvestigationStatus,
    ProviderStatus,
    utc_now,
)
from ..models.entities import PageTrace
from ..providers.routing import ProviderRouter
from ..storage.database import Repository

# Identify the source loaded by long-lived dashboard processes.
SOURCE_REVISION = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()


def _unique(values) -> list[str]:
    result: list[str] = []
    for value in values:
        if value and value not in result:
            result.append(value)
    return result


def _dump(model: Any) -> dict[str, Any]:
    return model.model_dump(mode="json")


def _read_evidence_body(
    evidence_manager: EvidenceManager, record: Any
) -> Optional[bytes]:
    """Read retained evidence bytes for report-time derivation (no network)."""

    try:
        path = evidence_manager.resolve_path(record)
    except (ValueError, TypeError, OSError):
        return None
    try:
        return path.read_bytes()
    except OSError:
        return None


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


def continuous_dataset_pages(pages: list[PageTrace]) -> bool:
    """Validate one non-post dataset cursor chain (search may start new base queries)."""

    if not pages:
        return False
    seen: set[str] = set()
    previous: Optional[PageTrace] = None
    for i, page in enumerate(pages):
        if (not page.dataset or page.dataset != pages[0].dataset
                or page.run_id != pages[0].run_id or page.index < 0
                or (previous is not None and page.index <= previous.index)):
            return False
        if len(set(page.post_ids)) != len(page.post_ids):
            return False
        if i == 0:
            if page.cursor_in_sha256 is not None:
                return False
        elif page.cursor_in_sha256 != (previous.cursor_out_sha256 if previous else None):
            return False
        token = page.cursor_out_sha256
        if token:
            if page.stop_reason == "exhausted":
                return False
            if token in seen and not (page.stop_reason == "cursor_cycle" or
                                      page.error_code in {"cursor_stalled", "cursor_cycle"}):
                return False
            seen.add(token)
        if page.error_code and page.stop_reason in {"requested_limit", "exhausted"}:
            return False
        if page.error_code and i < len(pages) - 1:
            return False
        if bool(page.stop_reason) != (i == len(pages) - 1):
            return False
        previous = page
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
    all_run_pages: dict[str, list[PageTrace]] = {}
    dataset_pages_by_run: dict[str, dict[str, list[PageTrace]]] = {}
    for record in evidence:
        if record.page:
            all_run_pages.setdefault(record.page.run_id, []).append(record.page)
            if record.page.dataset:
                dataset_pages_by_run.setdefault(record.page.run_id, {}).setdefault(
                    record.page.dataset, []
                ).append(record.page)
            else:
                run_pages.setdefault(record.page.run_id, []).append(record.page)
    # Compare in both directions. Dropping every response of an earlier run
    # otherwise removes it from the page map and bypasses the continuity check.
    expected_counts = {run.run_id: run.evidence_collected for run in runs}
    invalid_refs |= any(
        not continuous_pages(run_pages.get(key, []))
        or any(not continuous_dataset_pages(group)
               for group in dataset_pages_by_run.get(key, {}).values())
        or expected_counts.get(key) != len(group)
        for key, group in all_run_pages.items()
    )
    if not any(r.representation == "legacy_unknown" for r in evidence):
        invalid_refs |= any(count and key not in all_run_pages for key, count in expected_counts.items())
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
    # Only newly sealed manifests have per-row evidence references. Historical
    # summaries remain distinct and cannot feed the bounded sample graph.
    for run in runs:
        if not any(r.page and r.page.run_id == run.run_id
                   and "datasets_sha256_v1" in r.request_metadata for r in verified.values()):
            continue
        run_ids = {r.evidence_id for r in verified.values() if r.page and r.page.run_id == run.run_id}
        if any(not item.get("evidence_ids") or not set(item["evidence_ids"]) <= run_ids
               for dataset in run.datasets for item in dataset.get("items", [])):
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

    # ------------------------------------------------------------------
    # Corrected derived analysis (read-only, deterministic, no network).
    # Applied only when every retained evidence record verifies. The stored
    # rows, evidence bytes and hashes are never modified: the corrections are
    # derived interpretations presented alongside the original records.
    # ------------------------------------------------------------------
    used_provider = investigation.provider or next(
        (r.provider for r in evidence if r.provider), None
    )
    corrections_active = bool(
        all_valid
        and not invalid_refs
        and used_provider == "xfetch-api-v1"
        and accounts
        and posts
    )
    original_interactions = list(interactions)
    original_graph = graph
    corrections: dict[str, Any] = {}
    derived_credits_by_id: dict[str, dict[str, Any]] = {}
    if corrections_active:
        account = accounts[0]
        corrected = corrected_interactions([account], posts)
        # Corrections do not re-derive stored media attachments or profile assertions.
        kept_stored = [
            item for item in interactions
            if item.relationship_type in {
                InteractionType.DECLARED_ORGANIZATION,
                InteractionType.VERIFIED_AFFILIATION,
                InteractionType.HAS_MEDIA,
            } or (
                item.relationship_type == InteractionType.MENTIONS
                and item.source_post_id is None
            )
        ]
        interactions = [*kept_stored, *corrected]
        graph = corrected_graph(
            [account], posts, interactions, organizations,
            investigation_id=investigation_id, verified_evidence=verified,
        )
        classifications = [{"post_id": post.post_id, **classify_post(post)} for post in posts]
        kinds = ["original", "repost", "quote", "repost_of_quote", "reply"]
        if any(row["kind"] == "unclassified" for row in classifications):
            kinds.append("unclassified")
        corrections = {
            "version": CORRECTION_VERSION,
            "applied": True,
            "provider": used_provider,
            "basis": (
                "Deterministic read-only re-derivation over the retained, SHA-256-verified "
                "response bytes. Stored rows, evidence bytes, hashes and timestamps are unchanged."
            ),
            "post_classifications": classifications,
            "classification_summary": {
                kind: sum(row["kind"] == kind for row in classifications) for kind in kinds
            },
            "graph": {
                "node_count": graph["metadata"]["node_count"],
                "edge_count": graph["metadata"]["edge_count"],
                "edge_counts": graph["metadata"]["edge_counts"],
                "edge_category_counts": graph["metadata"]["edge_category_counts"],
            },
            "original_graph": {
                "node_count": original_graph["metadata"]["node_count"],
                "edge_count": original_graph["metadata"]["edge_count"],
                "edge_counts": original_graph["metadata"]["edge_counts"],
            },
            "notes": [
                "Reposts use explicit references, source flags or a leading RT @handle: marker. "
                "A text-level handle does not establish the original post ID.",
                "Mentions inside reposted content are reported as "
                "'mentioned_in_reposted_content' and never as the timeline owner's own "
                "mentions.",
                "Derived interpretations are NOT analyst verification; verification_status "
                "remains OBSERVED for every corrected edge.",
            ],
        }
    # Per-request credit accounting, explicit when the provider persisted it and
    # otherwise derived deterministically from the retained response bytes.
    credit_requests: list[dict[str, Any]] = []
    for record in sorted(evidence, key=lambda r: (r.page.index if r.page else 0)):
        meta = record.request_metadata or {}
        from_metadata = "credits_charged" in meta or "credits_remaining" in meta
        if from_metadata:
            charged, remaining = meta.get("credits_charged"), meta.get("credits_remaining")
        else:
            body = _read_evidence_body(evidence_manager, record)
            parsed = credit_meta_from_body(body) if body is not None else None
            charged = parsed.get("charged") if parsed else None
            remaining = parsed.get("remaining") if parsed else None
            if parsed is not None:
                derived_credits_by_id[record.evidence_id] = {
                    "charged": charged,
                    "remaining": remaining,
                    "explicit": False,
                    "source": "retained_response_meta",
                }
        credit_requests.append(
            {
                "evidence_id": record.evidence_id,
                "endpoint": record.endpoint,
                "http_status": record.http_status,
                "retrieved_at": _dump(record)["retrieved_at"],
                "credits_charged": charged,
                "credits_remaining": remaining,
                "credits_explicit": from_metadata,
                "credits_source": (
                    "request_metadata" if from_metadata
                    else "retained_response_meta" if charged is not None or remaining is not None
                    else None
                ),
            }
        )
    charged_values = [
        item["credits_charged"] for item in credit_requests
        if isinstance(item["credits_charged"], (int, float))
    ]
    credit_usage: dict[str, Any] = {
        "requests": credit_requests,
        "total_charged": sum(charged_values) if charged_values else None,
        "latest_remaining": next(
            (
                item["credits_remaining"]
                for item in reversed(credit_requests)
                if isinstance(item["credits_remaining"], (int, float))
            ),
            None,
        ),
        "basis": (
            "Explicit request metadata or deterministic extraction from retained response meta; "
            "no provider call is made and no figure is invented when metadata is absent."
        ),
    }

    capability_matrix = router.capability_matrix()
    health_matrix = router.health_matrix()
    latest_run = runs[-1] if runs else None
    counts = repository.counts(investigation_id)
    latest_pages = run_pages.get(latest_run.run_id, []) if latest_run else []
    latest_dataset_pages = [
        page for group in (dataset_pages_by_run.get(latest_run.run_id, {}).values()
                           if latest_run else []) for page in group
    ]
    latest_records = [r for r in evidence if r.page and latest_run and r.page.run_id == latest_run.run_id]
    latest_ids = {r.evidence_id for r in latest_records}
    latest_posts = {key for page in [*latest_pages, *latest_dataset_pages] for key in page.post_ids}
    # Re-evaluate saved statuses, including those from before the attribution check.
    latest_account = next((a for a in accounts if a.evidence_id in latest_ids and a.username
                           and a.username.casefold() == investigation.target_username.casefold()), None)
    target_posts = {
        post.post_id for post in posts if post.evidence_id in latest_ids
        and latest_account and matches_profile_author(latest_account, post)
    }
    related_posts = set()
    if investigation.status == InvestigationStatus.IMPORTED and latest_account:
        related_posts = {post.post_id for post in posts if post.post_id in latest_posts
                         and post.author_account_id and post.author_account_id != latest_account.account_id}
    unconfirmed = latest_posts - target_posts - related_posts
    source_limits = _unique([
        "Parsed serialization retained without original network bytes."
        if r.representation == "parsed_serialization" else
        "Legacy response lacks page provenance." if r.representation == "legacy_unknown" else
        "Response page metadata unavailable." if not r.page else None
        for r in evidence
    ])
    has_live_profile = bool(accounts)
    has_live_posts = bool(posts)
    requested_datasets = investigation.dataset_limits or {}
    recorded_datasets = latest_run.datasets if latest_run is not None else []
    if evidence and not all_valid:
        recorded_datasets = []
    datasets_complete = all(
        any(
            isinstance(item, dict) and item.get("dataset") == name
            and item.get("status") in {"completed", "collected", "empty"}
            for item in recorded_datasets
        )
        for name in requested_datasets
    ) if requested_datasets else True
    is_complete = (
        investigation.status == InvestigationStatus.FULL_LIVE_SUCCESS
        and has_live_profile
        and latest_run is not None and latest_run.status.value == "FULL_LIVE_SUCCESS"
        and bool(latest_pages) and (
            latest_pages[-1].stop_reason in {"exhausted", "requested_limit"}
            or (latest_run.provider == "twscrape" and latest_pages[-1].stop_reason == "sample_only")
        )
        and all(r.representation == "original_bytes" and not r.page.error_code for r in latest_records)
        and latest_account is not None and not unconfirmed
        and len(latest_posts) == latest_run.posts_collected >= 2
        and latest_posts == {p.post_id for p in posts if p.evidence_id in latest_ids}
        and any(i.source_post_id and latest_ids.intersection(i.evidence_ids) for i in interactions)
        and datasets_complete
        and all_valid
    )

    if invalid_refs or (evidence and not all_valid):
        report_status = "EVIDENCE_INTEGRITY_FAILED"
    elif investigation.status == InvestigationStatus.IMPORTED:
        report_status = "IMPORTED"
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
    if report_status == "IMPORTED":
        limitations.append("Counts cover distinct posts by all observed authors. See own_tweets for the target subset.")
    elif unconfirmed and all_valid:
        limitations.append(
            f"Outer-author identity could not be confirmed for {len(unconfirmed)} latest-run posts. "
            "Content summaries include all retained posts, including context from the timeline."
        )
    for run in runs:
        limitations.extend(run.limitations)
    # Only the provider(s) actually in use contribute operational limitations.
    # Blocked fallback providers stay visible under source_attribution.provider_health
    # but must never be presented as the collection status of this investigation.
    for report in capability_matrix:
        if report.status in (ProviderStatus.AVAILABLE, ProviderStatus.PARTIAL):
            limitations.extend(report.limitations)
    if used_provider == "xfetch-api-v1":
        # Explain legacy requested_limit labels without rewriting sealed page metadata.
        for record in latest_records:
            page = record.page
            if (all_valid and record.endpoint == "/search/recent" and record.http_status == 200
                    and page.available_count == 0 and page.cursor_out_sha256 and page.stop_reason):
                limitations.insert(0, (
                    f"Empty search page ({page.dataset or 'posts'}, {record.evidence_id}). "
                    "The provider returned zero rows with a continuation token. "
                    "The item limit was not reached. Later page contents are unknown."
                ))
        limitations.extend(
            [
                "Collected through xfetch, a third-party X-data relay; the original upstream "
                "X API response bytes are not provided.",
                "Independent X-platform authorization for the retained public data has not "
                "been established; a successful API request does not constitute X authorization.",
                "Repost attribution depends on the fields supplied. A leading RT marker can "
                "suggest an origin handle. Missing origin IDs remain unknown.",
            ]
        )
    limitations.extend(
        [
            "Relationships use observable fields. The analysis does not infer private relationships.",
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
    # Import-time permission does not grant ongoing inspection or export.
    # The reviewed explorer reads from the sealed file, never from these rows.
    if investigation.status == InvestigationStatus.IMPORTED:
        from ..imports.twscrape_import import NETWORK_DATASETS

        def public_rows(rows):
            return [
                {**item, "items": [], "status": "restricted", "stop_reason": "restricted",
                 "collected_count": 0, "returned_count": 0}
                if item["dataset"] in NETWORK_DATASETS else item for item in rows
            ]

        recorded_datasets = public_rows(recorded_datasets)
        for run_row in runs_dump:
            run_row["datasets"] = public_rows(run_row["datasets"])
    if evidence and not all_valid:
        for run_row in runs_dump:
            run_row["datasets"] = []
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
            "Offline import of an existing sample. No new collection." if report_status == "IMPORTED" else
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
                "Offline aggregate import. Collection and import timestamps are separate."
                if investigation.status == InvestigationStatus.IMPORTED else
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
            "datasets": recorded_datasets,
            "sample_graph": (
                sample_graph(recorded_datasets, latest_records)
                if all_valid and any(r.request_metadata.get("datasets_sha256_v1") for r in latest_records)
                else None
            ),
            "datasets_requested": requested_datasets,
            "records_collected": counts,
            "credit_usage": credit_usage,
        },
        "coverage": {
            "requested_limit": investigation.requested_limit,
            "posts_retained": len(posts),
            "latest_run_id": latest_run.run_id if latest_run else None,
            "retrieved_pages": len(latest_pages) + len(latest_dataset_pages),
            "post_pages": max(0, len(latest_pages) - 1),
            "dataset_pages": len(latest_dataset_pages),
            "page_ids": [page.page_id for page in [*latest_pages, *latest_dataset_pages]],
            "response_pages": [
                {"page_id": r.page.page_id,
                 "role": "profile" if r.page.index == 0 else (r.page.dataset or "posts"),
                 "evidence_id": r.evidence_id, "available_posts": r.page.available_count,
                 "retained_posts": len(r.page.post_ids), "error_code": r.page.error_code}
                for r in latest_records
            ],
            "pages_with_errors": sum(
                bool(p.error_code) for p in [*latest_pages, *latest_dataset_pages]
            ),
            "available_distinct_posts": len(latest_posts),
            "latest_target_authored_posts": len(target_posts) if not invalid_refs else None,
            "latest_related_posts": len(related_posts) if not invalid_refs else None,
            "latest_unconfirmed_author_posts": len(unconfirmed) if not invalid_refs else None,
            "post_occurrences": sum(len(p.post_ids) for p in latest_pages),
            "pages_with_normalized_hashes": sum("normalized_sha256_v1" in r.request_metadata
                                                for r in latest_records),
            "pagination_stop": latest_pages[-1].stop_reason if latest_pages else None,
            "latest_error": latest_run.error_code if latest_run else None,
            "partial": report_status in {"PARTIAL_LIVE_SUCCESS", "IMPORTED"},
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
            {
                **attributed(post),
                "observed_in": [
                    r.evidence_id for r in evidence if r.page and post.post_id in r.page.post_ids
                ],
                **(
                    {"post_classification": classify_post(post)}
                    if corrections_active or report_status == "IMPORTED" else {}
                ),
            } for post in posts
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
        **(
            {"interactions_original": [_dump(item) for item in original_interactions]}
            if corrections_active else {}
        ),
        "organizations": [_dump(org) for org in organizations],
        "graph": graph,
        **({"graph_original": original_graph} if corrections_active else {}),
        "analysis": {
            "content": content_analysis,
            **({"corrections": corrections} if corrections_active else {}),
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
        "evidence": [
            {
                **_dump(record),
                **(
                    {"derived_credits": derived_credits_by_id[record.evidence_id]}
                    if record.evidence_id in derived_credits_by_id else {}
                ),
            }
            for record in evidence
        ],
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
