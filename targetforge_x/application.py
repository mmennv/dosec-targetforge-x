"""Application composition root shared by CLI, API and dashboard."""

from __future__ import annotations

import json
import re
from threading import Lock
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Optional

from .collection.normalizer import validate_limit, validate_username
from .collection.service import CollectionService, InvestigationOutcome
from .config import SCHEMA_VERSION, Settings, get_settings
from .credits import (
    build_credit_ledger,
    estimate_collection_cost,
    evaluate_live_limits,
)
from .evidence.manager import EvidenceManager, EvidenceVerification
from .models import CapabilityName
from .providers.base import ProviderError, XProvider
from .providers.registry import build_default_router
from .providers.routing import ProviderRouter
from .reporting import build_report, export_formats
from .storage.database import Repository

_IMPORT_LOCK = Lock()

_REPORT_ID_RE = re.compile(r"(rep_[0-9a-f]{6,})", re.IGNORECASE)


def _artifact_format(name: str) -> str:
    lowered = name.lower()
    if lowered.endswith(".bundle.zip"):
        return "bundle_zip"
    if lowered.endswith(".bundle"):
        return "bundle"
    if lowered.endswith(".csv.zip"):
        return "csv_zip"
    if lowered.endswith(".report.json") or lowered.endswith(".json"):
        return "json"
    if lowered.endswith(".report.pdf") or lowered.endswith(".pdf"):
        return "pdf"
    return Path(lowered).suffix.lstrip(".") or "file"


@dataclass
class Application:
    settings: Settings
    repository: Repository
    evidence: EvidenceManager
    router: ProviderRouter
    collection: CollectionService

    @classmethod
    def build(
        cls,
        *,
        data_dir: str | Path | None = None,
        db_path: str | Path | None = None,
        reports_dir: str | Path | None = None,
        extra_providers: Iterable[XProvider] = (),
    ) -> "Application":
        settings = get_settings(data_dir=data_dir, db_path=db_path, reports_dir=reports_dir).ensure()
        extra_providers = tuple(extra_providers)
        defaults = get_settings()
        if (settings.db_path == defaults.db_path or settings.data_dir == defaults.data_dir
                or settings.reports_dir == defaults.reports_dir):
            if any(p.capabilities().source_kind == "test_fixture_only" for p in extra_providers):
                raise ValueError("Test providers require isolated data, database and reports paths")
        repository = Repository(settings.db_path)
        evidence = EvidenceManager(settings.evidence_dir, repository)
        router = build_default_router(extra_providers)
        collection = CollectionService(settings, repository, evidence, router)
        application = cls(
            settings=settings,
            repository=repository,
            evidence=evidence,
            router=router,
            collection=collection,
        )
        # Local guard preflight reads the recorded credit ledger. It performs
        # no provider call and never refreshes a balance online.
        collection.ledger_provider = application.credit_ledger
        return application

    def investigate(
        self,
        username: str,
        *,
        limit: int = 10,
        target_url: Optional[str] = None,
        scope: Optional[str] = None,
        provider_id: Optional[str] = None,
        idempotency_key: Optional[str] = None,
        dataset_limits: Optional[dict[str, int]] = None,
        approved_credits: int | None = None,
    ) -> InvestigationOutcome:
        return self.collection.investigate(
            username,
            limit=limit,
            target_url=target_url,
            scope=scope,
            provider_id=provider_id,
            idempotency_key=idempotency_key,
            dataset_limits=dataset_limits, approved_credits=approved_credits,
        )

    def import_twscrape_aggregate(self, source, **options):
        from .config import PROJECT_ROOT
        from .imports.twscrape_import import TwscrapeImportError, import_twscrape_aggregate
        from .offline import offline_mode

        paths = (self.settings.db_path, self.settings.data_dir, self.settings.reports_dir)
        if not offline_mode() or any(
            path.resolve().is_relative_to(PROJECT_ROOT / folder)
            for path in paths for folder in ("data", "reports")
        ):
            raise TwscrapeImportError("Offline import requires isolated storage and TARGETFORGE_OFFLINE=1")
        with _IMPORT_LOCK:
            return import_twscrape_aggregate(self, source, **options)

    def import_manifest(self, iid):
        path = self._report_directory(iid) / "import_manifest.json"
        if not path.is_file() or path.is_symlink():
            return None
        manifest = json.loads(path.read_bytes())
        if manifest["investigation"]["investigation_id"] != iid:
            raise ValueError("Manifest investigation mismatch")
        source = manifest["source"]
        record = self.repository.get_evidence(iid, source["evidence_id"])
        if (not record or record.request_metadata.get("dataset") != "source_artifact"
                or source["sha256"] != record.content_sha256 or not self.evidence.verify(record).valid):
            raise ValueError("Manifest source verification failed")
        return manifest

    def dataset_exports(self, iid):
        """Write versioned JSON only on an explicit local export request."""
        from tempfile import mkdtemp
        from .reporting.dataset_exports import write_dataset_exports
        from .evidence.manager import EvidenceIntegrityError

        report = self.report(iid)
        if report["evidence_integrity"]["status"] != "VERIFIED":
            raise EvidenceIntegrityError("Dataset export requires verified observations")
        root = self._report_directory(iid)
        root.mkdir(parents=True, exist_ok=True)
        destination = mkdtemp(prefix="datasets-", dir=root)
        return write_dataset_exports(report, destination, import_manifest=self.import_manifest(iid))

    def dataset_documents(self, iid):
        from .reporting.dataset_exports import build_dataset_exports
        report = self.report(iid)
        if report["evidence_integrity"]["status"] != "VERIFIED":
            return {}
        return build_dataset_exports(report, import_manifest=self.import_manifest(iid))

    def import_has_network_rows(self, iid):
        from .imports.twscrape_import import NETWORK_DATASETS
        inv = self.repository.get_investigation(iid)
        return bool(inv and inv.status.value == "IMPORTED" and any(
            d.get("items") for run in self.repository.list_collection_runs(iid)
            for d in run.datasets if d["dataset"] in NETWORK_DATASETS
        ))

    def evidence_download_allowed(self, iid, eid):
        from .imports.twscrape_import import NETWORK_DATASETS
        record = self.repository.get_evidence(iid, eid)
        if not record or not self.evidence.verify(record).valid:
            return False, "Evidence verification failed"
        meta = record.request_metadata
        if meta.get("restricted") or (meta.get("import_source_sha256")
                                      and meta.get("dataset") in NETWORK_DATASETS):
            return False, "Restricted source material. Use reviewed per-dataset exports."
        return True, ""

    @property
    def imports(self):
        from .imports.store import ImportStore
        return ImportStore(self.repository)

    def network_preflight(self, investigation_id, direction, limit):
        from .network.pilot import preflight
        return preflight(self, investigation_id, direction, limit)

    def network_bundles(self, investigation_id: str) -> dict[str, Any]:
        """Read-only follow-network snapshots, analytics and comparison.

        Separate latest verified samples from historical snapshots. No provider requests.
        """

        if self.repository.get_investigation(investigation_id) is None:
            raise KeyError(investigation_id)
        from .imports.raw_memberships import restricted_summary
        from .network.analytics import analyze, build_follow_graph, compare
        from .network.storage import NetworkStore

        store = NetworkStore(self.repository)
        snapshot_ids = store.list_ids(investigation_id)
        bundles = []
        snapshots = []
        for snapshot_id in snapshot_ids:
            bundle = store.load(investigation_id, snapshot_id)
            bundles.append(bundle)
            snapshots.append(
                {
                    "snapshot_id": snapshot_id,
                    "investigation_id": investigation_id,
                    "summary": analyze(bundle),
                    "graph": build_follow_graph(bundle),
                }
            )
        comparison = None
        if len(bundles) >= 2:
            try:
                comparison = compare(bundles[0], bundles[1])
            except ValueError as exc:
                comparison = {"unavailable": str(exc)}
        report = self.report(investigation_id)
        collection = report["collection"]
        summary = None
        if report["evidence_integrity"]["status"] == "VERIFIED":
            summary = restricted_summary(self, investigation_id)
        return {
            "investigation_id": investigation_id,
            "has_snapshots": bool(snapshots),
            "restricted_membership_summary": summary,
            "sample_graph": collection.get("sample_graph"),
            "datasets": [d for d in collection["datasets"] if d["dataset"] in
                         ("followers", "following", "verified_followers")],
            "snapshots": snapshots,
            "comparison": comparison,
            "live_status": (
                "Unreviewed collection remains BLOCKED. Each direction requires scoped permission. "
                "Viewing stored observations or snapshots does not contact a provider."
            ),
        }

    def collect_network(self, investigation_id, direction, limit, *, approval):
        from .providers.base import ProviderAccessBlocked
        from .providers.xfetch_provider import XFetchProvider

        provider = next((p for p in self.router.providers() if isinstance(p, XFetchProvider)), None)
        if not provider:
            raise ProviderAccessBlocked("No xfetch provider configured")
        return provider.collect_follow_ids(self, investigation_id, direction, limit, approval=approval)

    def report(self, investigation_id: str) -> dict:
        return build_report(
            self.repository, self.evidence, self.router, investigation_id
        )

    # ------------------------------------------------------------------
    # Read-only application services shared by API and dashboard.
    # None of these methods trigger collection or refresh credits online.
    # ------------------------------------------------------------------
    def investigation_summaries(self) -> list[dict[str, Any]]:
        summaries: list[dict[str, Any]] = []
        for investigation in self.repository.list_investigations():
            report = self.report(investigation.investigation_id)
            usage = report["collection"]["credit_usage"]
            summaries.append(
                {
                    **investigation.model_dump(mode="json"),
                    "records_collected": report["collection"]["records_collected"],
                    "report_status": report["report_status"],
                    "is_complete": report["is_complete"],
                    "evidence_integrity": report["evidence_integrity"]["status"],
                    "latest_run": report["collection"].get("latest_run"),
                    "credits": {
                        "total_charged": usage.get("total_charged"),
                        "latest_remaining": usage.get("latest_remaining"),
                    },
                }
            )
        return summaries

    def credit_ledger(self) -> dict[str, Any]:
        reports = [
            self.report(investigation.investigation_id)
            for investigation in self.repository.list_investigations()
        ]
        ledger = build_credit_ledger(reports)
        return {"schema_version": SCHEMA_VERSION, **ledger}

    def recorded_credits(self, investigation_id: str) -> dict[str, Any]:
        report = self.report(investigation_id)
        usage = report["collection"]["credit_usage"]
        integrity = report["evidence_integrity"]["status"]
        verified = integrity == "VERIFIED"
        ledger = build_credit_ledger([report])
        return {
            "investigation_id": investigation_id,
            "report_status": report["report_status"],
            "evidence_integrity": integrity,
            "provider": report["investigation"].get("provider"),
            "credit_usage": usage,
            "verified_total_charged": usage.get("total_charged") if verified else None,
            "latest_remaining": usage.get("latest_remaining") if verified else None,
            "last_observation": ledger.get("last_observation"),
            "balance_refreshed_by_network": False,
            "basis": usage.get("basis"),
            "uncertainty": (
                "Credits are recorded from retained evidence request metadata or response meta. "
                "No provider call is made to refresh the balance; a newer balance may differ."
            ),
        }

    def credit_preflight(
        self,
        username: str,
        *,
        limit: int = 10,
        provider_id: Optional[str] = None,
    ) -> dict[str, Any]:
        """Pure local preflight for the New Investigation page (no network)."""

        normalized = validate_username(username)
        limit = validate_limit(limit)
        if provider_id:
            try:
                self.router.get(provider_id)
            except ProviderError as exc:
                raise ValueError(str(exc)) from exc

        ledger = self.credit_ledger()
        capabilities = self.router.capability_matrix()
        health_by_id = {item.provider_id: item for item in self.router.health_matrix()}
        candidates = self.router.available_permitted(
            provider_id=provider_id, required=(CapabilityName.PROFILE,), prefer=CapabilityName.POSTS
        )
        candidate_ids = [provider.provider_id for provider in candidates]

        selected_cap = None
        if provider_id:
            selected_cap = next((c for c in capabilities if c.provider_id == provider_id), None)
        elif candidate_ids:
            selected_cap = next((c for c in capabilities if c.provider_id == candidate_ids[0]), None)
        elif capabilities:
            selected_cap = capabilities[0]

        selected_id = selected_cap.provider_id if selected_cap else provider_id
        from .providers.twscrape_collection import DATASETS, MAX_OPERATIONS
        primary = selected_id == "twscrape"
        policy = self.router.get(selected_id).policy if primary else None
        reason = self.router.get(selected_id).target_blocker(normalized) if primary else None
        eligible = bool(selected_id and selected_id in candidate_ids and not reason)
        estimate = estimate_collection_cost(
            selected_id,
            limit=limit,
            provider_status=selected_cap.status.value if selected_cap else None,
            eligible=eligible,
            source_kind=selected_cap.source_kind if selected_cap else None,
            ledger=ledger,
        )
        from .providers.xfetch_provider import TIMELINE_BUDGET, compatible_maximum, timeline_maximum

        selected = self.router.get(selected_id) if selected_id else None
        compatible = selected_id == "xfetch-api-v1" and selected.content_source == "compatible"
        timeline = compatible or (selected_id == "xfetch-api-v1" and selected.content_source == "timeline")
        budget = min(TIMELINE_BUDGET, self.settings.live_credit_budget or TIMELINE_BUDGET)
        if compatible and eligible and 5 <= limit <= 10:
            estimate.update(
                status="bounded", estimate_available=True, minimum_credits=2, maximum_credits=limit + 2,
                label=f"Profile and /2 timeline · up to {limit + 2} credits",
                uncertainty="One profile and one page. Only returned posts incur item charges.",
                documented_billing="1 profile credit + 1 timeline credit + 1 per returned tweet.",
                server_bounded=True,
            )
        if primary:
            estimate.update(status="zero_cost", estimate_available=True, label="No xfetch credits",
                            minimum_credits=0, maximum_credits=0, depends_on_returned_items=False,
                            documented_billing=None, basis=["twscrape only"], uncertainty=reason)
        limits = evaluate_live_limits(
            budget_credits=None if primary else self.settings.live_credit_budget,
            max_requests=self.settings.live_max_requests,
            estimate=estimate,
            ledger={} if primary else ledger,
        )
        existing = [
            inv for inv in self.repository.list_investigations()
            if inv.target_username.casefold() == normalized.casefold()
        ]
        existing_items = []
        for inv in existing:
            existing_items.append(
                {
                    **inv.model_dump(mode="json"),
                    "records_collected": self.repository.counts(inv.investigation_id),
                }
            )
        last = ledger.get("last_observation")
        provider_options = []
        for cap in capabilities:
            health = health_by_id.get(cap.provider_id)
            provider_options.append(
                {
                    "provider_id": cap.provider_id,
                    "display_name": cap.display_name,
                    "status": cap.status.value,
                    "health_status": health.status.value if health else None,
                    "source_kind": cap.source_kind,
                    "eligible_for_live": cap.provider_id in candidate_ids,
                    "blocked_reason": (health.blocked_reason if health else None),
                    "notes": cap.notes,
                    "limitations": cap.limitations,
                }
            )
        timeline_blocker = None
        if timeline:
            try:
                if compatible:
                    compatible_maximum(limit, budget - 1)
                else:
                    timeline_maximum("tweets/replies", budget - 1)
                if limit > 10:
                    timeline_blocker = "Use a local timeline limit of at most ten."
                elif limits["effective_max_requests"] < 2:
                    timeline_blocker = "Profile plus timeline requires two requests."
            except ProviderError as exc:
                timeline_blocker = exc.message
        if primary and not eligible and not reason:
            reason = health_by_id[selected_id].detail
        live_possible = eligible and bool(limits["allowed"]) and not timeline_blocker
        return {
            "schema_version": SCHEMA_VERSION,
            "normalization": {
                "input": username,
                "normalized_username": normalized,
                "canonical_profile_url": f"https://x.com/{normalized}",
            },
            "target_username": normalized,
            "requested_limit": limit,
            "providers": provider_options,
            "provider_id": selected_id,
            "provider_status": selected_cap.status.value if selected_cap else None,
            "live_start_possible": live_possible,
            "primary_blocker": reason,
            "provider_policy": "twscrape-first-v1",
            "live_start_will_spend_credits": bool(
                live_possible and not primary and (selected_cap.source_kind if selected_cap else None) != "test_fixture_only"
            ),
            "estimate": estimate,
            "limits": limits,
            "last_known_balance": (
                {
                    "credits_remaining": last.get("credits_remaining"),
                    "observed_at": last.get("retrieved_at"),
                    "provider": last.get("provider"),
                    "endpoint": last.get("endpoint"),
                    "investigation_id": last.get("investigation_id"),
                    "evidence_id": last.get("evidence_id"),
                    "verified": last.get("verified"),
                }
                if last
                else None
            ),
            "verified_historical_consumption": ledger.get("total_verified_charged"),
            "request_count_recorded": ledger.get("request_count", 0),
            "balance_refreshed_by_network": False,
            "existing_investigations": existing_items,
            "same_username_reopen_available": bool(existing_items),
            "collection_plan": {
                "default_datasets": list(DATASETS) if primary else ["profile", "posts", "replies", "followers", "following", "mentions", "media"],
                "per_dataset_limit": min(10, limit),
                "max_requests": min(policy.max_requests if policy and policy.max_requests else MAX_OPERATIONS,
                                    MAX_OPERATIONS if primary else 2 if compatible else 6 if timeline else 7, limits["effective_max_requests"]),
                "max_credits_at_published_rates": estimate["maximum_credits"] if timeline or primary else min(
                    9 + 4 * min(limit, 10), self.settings.live_credit_budget or 49
                ),
                "timeline_blocker": timeline_blocker,
                "timeline_credit_budget": budget if timeline else None,
                "audience_review_required": True,
                "search_mode": "scoped" if primary else "disabled" if timeline else "recent_only",
                "historical_search_enabled": False,
                "note": (
                    f"Up to {policy.pages_per_source} pages per content source within server limits. Network samples require scoped review."
                    if policy else "One page per approved operation, up to ten rows each and eight referenced posts."
                    if primary else
                    "One profile and one bounded /2 user timeline. No media, dedicated replies or audience reads."
                    if compatible else
                    "One profile and one mixed timeline page. Only authored replies and outgoing "
                    "mentions are in scope. Audience reads require separate review."
                    if timeline else
                    "One profile, two recent searches, and up to four reviewed audience reads. "
                    "At most ten items per dataset. No historical search or retries."
                ),
            },
            "permitted_scope": (
                "Only approved sources for the requested public handle. One bounded page per operation. "
                "Follow directions require specific review. No automatic fallback."
                if primary else "Paid fallback requires explicit approval. Only bounded requests may run."
                if compatible else "Only explicitly authorized public data may be collected."
            ),
            "credit_warning": (
                "No xfetch requests. Approved public sources only." if primary else
                "One profile lookup and one /2 page with server-side max_results. No retries or extra pages."
                if compatible else
                "Starting a live investigation can spend xfetch credits. The last recorded balance "
                "is not refreshed online. When pricing depends on returned items the exact cost is "
                "unknown before collection; the request limit and credit budget bound the request "
                "count, not per-item charges across the profile, posts, replies, followers, "
                "following and timeline responses. Duplicate live submissions are blocked by "
                "idempotency key and cooldown."
            ),
        }

    def profiles(self, investigation_id: str) -> dict[str, Any]:
        report = self.report(investigation_id)
        return {
            "investigation_id": investigation_id,
            "target_username": report["investigation"]["target_username"],
            "report_status": report["report_status"],
            "evidence_integrity": report["evidence_integrity"],
            "primary_account": report["primary_account"],
            "about": next((d["items"] for d in report["collection"]["datasets"] if d["dataset"]=="about"), []),
            "accounts": report["accounts"],
            "organizations": report["organizations"],
            "limitations": report["limitations"],
        }

    def posts(self, investigation_id: str) -> dict[str, Any]:
        report = self.report(investigation_id)
        corrections = report.get("analysis", {}).get("corrections") or {}
        return {
            "investigation_id": investigation_id,
            "target_username": report["investigation"]["target_username"],
            "report_status": report["report_status"],
            "posts": report["posts"],
            "datasets": report["collection"]["datasets"],
            "media": report["media"],
            "target_account_id": (report.get("primary_account") or {}).get("account_id"),
            "classification_summary": (
                dict(Counter(p["post_classification"]["kind"] for p in report["posts"]))
                if report["report_status"] == "IMPORTED" else corrections.get("classification_summary")
            ),
            "post_classifications": corrections.get("post_classifications"),
            "activity_summary": report["analysis"]["content"]["activity_summary"],
            "evidence_integrity": report["evidence_integrity"],
        }

    def analysis_bundle(self, investigation_id: str) -> dict[str, Any]:
        report = self.report(investigation_id)
        return {
            "investigation_id": investigation_id,
            "report_status": report["report_status"],
            "analysis": report["analysis"],
            "findings": report["findings"],
            "limitations": report["limitations"],
            "analyst_review": report["analyst_review"],
        }

    def findings_bundle(self, investigation_id: str) -> dict[str, Any]:
        report = self.report(investigation_id)
        return {
            "investigation_id": investigation_id,
            "report_status": report["report_status"],
            "classifications": report["analysis"]["exposure"]["classifications"],
            "findings": report["findings"],
            "analyst_review": report["analyst_review"],
            "method": report["analysis"]["exposure"].get("method"),
            "evidence_integrity": report["evidence_integrity"],
        }

    def graph_bundle(self, investigation_id: str, mode: str = "corrected") -> dict[str, Any]:
        if mode not in {"corrected", "original", "comparison"}:
            raise ValueError("graph mode must be corrected, original or comparison")
        report = self.report(investigation_id)
        corrected = report["graph"]
        original = report.get("graph_original", corrected)
        corrections = report.get("analysis", {}).get("corrections")
        if mode == "original":
            return {
                "investigation_id": investigation_id,
                "mode": "original",
                "graph": original,
                "corrections_applied": False,
                "corrections": None,
            }
        if mode == "comparison":
            return {
                "investigation_id": investigation_id,
                "mode": "comparison",
                "corrected": corrected,
                "original": original,
                "corrections_applied": bool(corrections and corrections.get("applied")),
                "corrections": corrections,
            }
        return {
            "investigation_id": investigation_id,
            "mode": "corrected" if corrections else "original",
            "graph": corrected,
            "corrections_applied": bool(corrections and corrections.get("applied")),
            "corrections": corrections,
        }

    def conversation_bundle(self, investigation_id: str) -> dict[str, Any]:
        """Conversation intelligence: thread summary and evidence-linked graph.

        Built only from collected post rows whose evidence verified locally.
        Uncollected parents and other-user replies are reported as unavailable
        or placeholder nodes — never fabricated.
        """

        from .analysis.conversations import analyze_conversations
        from .graph.conversations import build_conversation_graph

        accounts = self.repository.list_accounts(investigation_id)
        posts = self.repository.list_posts(investigation_id)
        verification = self.verify_evidence(investigation_id)
        valid_ids = {item.evidence_id for item in verification if item.valid}
        records = {
            record.evidence_id: record
            for record in self.repository.list_evidence(investigation_id)
            if record.evidence_id in valid_ids
        }
        report = self.report(investigation_id)
        return {
            "investigation_id": investigation_id,
            "report_status": report["report_status"],
            "summary": analyze_conversations(accounts, posts),
            "graph": build_conversation_graph(
                accounts, posts, investigation_id=investigation_id, verified_evidence=records
            ),
        }

    def evidence_bundle(self, investigation_id: str) -> dict[str, Any]:
        from .evidence.manager import EvidenceIntegrityError
        from .evidence.status import evidence_rows, retained_source

        report = self.report(investigation_id)
        try:
            doc, source = retained_source(self, self.repository.get_investigation(investigation_id))
        except EvidenceIntegrityError:
            # Keep failed checks visible in Evidence Center. Explorer remains fail-closed.
            doc, source = None, None
        rows = evidence_rows(report, doc, source)
        return {
            "investigation_id": investigation_id,
            "report_status": report["report_status"],
            "evidence": rows,
            "integrity": {**report["evidence_integrity"], "records": {
                item["evidence_id"]: item["current_verification"] for item in rows
            }},
            "coverage": report["coverage"],
        }

    def _report_directory(self, investigation_id: str) -> Path:
        root = self.settings.reports_dir.resolve()
        directory = root / investigation_id
        if directory.is_symlink() or directory.resolve().parent != root:
            raise ValueError("Invalid investigation report directory")
        return directory

    def report_artifacts(self, investigation_id: str) -> list[dict[str, Any]]:
        """List already generated local report artifacts. Never regenerates."""

        if self.repository.get_investigation(investigation_id) is None:
            raise KeyError(investigation_id)
        try:
            base = self._report_directory(investigation_id)
        except ValueError:
            return []
        if not base.is_dir():
            return []
        items: list[dict[str, Any]] = []
        for path in sorted(base.rglob("*")):
            if path.is_symlink() or not path.is_file():
                continue
            relative = path.relative_to(base)
            if any(part.startswith(".") for part in relative.parts):
                continue
            resolved = path.resolve()
            if not resolved.is_relative_to(base):
                continue
            stat = resolved.stat()
            display = relative.as_posix()
            match = _REPORT_ID_RE.search(display)
            fmt = _artifact_format(resolved.name)
            extracted_bundle = ".bundle/" in display
            items.append(
                {
                    "investigation_id": investigation_id,
                    "relative_path": display,
                    "file_name": resolved.name,
                    "format": fmt,
                    "deliverable": fmt in {"json", "pdf", "csv_zip", "bundle_zip"}
                    and not extracted_bundle,
                    "report_id": match.group(1) if match else None,
                    "archived_under": relative.parts[0] if len(relative.parts) > 1 else None,
                    "byte_size": stat.st_size,
                    "modified_at": datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc).isoformat(),
                }
            )
        return items

    def report_artifact_path(self, investigation_id: str, relative_path: str) -> Path:
        """Resolve an existing generated artifact safely (no traversal)."""

        if self.repository.get_investigation(investigation_id) is None:
            raise KeyError(investigation_id)
        requested = (relative_path or "").strip()
        if not requested or "\x00" in requested or ".." in Path(requested).parts:
            raise ValueError("Invalid report artifact path")
        if Path(requested).is_absolute():
            raise ValueError("Invalid report artifact path")
        base = self._report_directory(investigation_id)
        candidate = base / requested
        if candidate.resolve() != candidate:
            raise FileNotFoundError(relative_path)
        if not candidate.is_relative_to(base) or not candidate.is_file():
            raise FileNotFoundError(relative_path)
        if any(part.startswith(".") for part in candidate.relative_to(base).parts):
            raise FileNotFoundError(relative_path)
        return candidate

    def verify_evidence(self, investigation_id: str) -> list[EvidenceVerification]:
        if self.repository.get_investigation(investigation_id) is None:
            raise KeyError(investigation_id)
        return self.evidence.verify_all(investigation_id)

    def export(
        self,
        investigation_id: str,
        formats: Iterable[str] = ("json", "csv", "zip", "pdf"),
        out_dir: str | Path | None = None,
    ) -> dict[str, Path]:
        report = self.report(investigation_id)
        target_dir = (
            Path(out_dir).expanduser().resolve()
            if out_dir is not None
            else self._report_directory(investigation_id)
        )
        return export_formats(report, self.evidence, target_dir, formats=formats)
