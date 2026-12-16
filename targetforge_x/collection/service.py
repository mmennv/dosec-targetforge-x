"""Collection orchestration for live X investigations."""

from __future__ import annotations

import logging
from typing import Optional

from .identity import normalize_target_url

from pydantic import Field

from ..analysis.exposure import analyze_exposure
from ..config import Settings
from ..evidence.manager import EvidenceManager
from ..models import (
    Affiliation,
    CapabilityName,
    CollectionRun,
    CollectionStatus,
    Investigation,
    InvestigationStatus,
    Organization,
    ProviderCapabilityReport,
    VerificationStatus,
    utc_now,
)
from ..models.entities import TFModel
from ..providers.base import (
    ProviderCollection,
    ProviderError,
    ProviderMalformedResponse,
    ProviderAccessBlocked,
    ProviderUnavailable,
    RawResponse,
    XProvider,
)
from ..providers.routing import ProviderRouter
from ..storage.database import Repository
from .normalizer import (
    account_node_id,
    derive_interactions,
    enrich_post,
    materialize_organizations,
    post_node_id,
    unique_strings,
    validate_limit,
    validate_username,
)


class InvestigationOutcome(TFModel):
    investigation: Investigation
    run: CollectionRun
    counts: dict[str, int] = Field(default_factory=dict)
    capability_matrix: list[ProviderCapabilityReport] = Field(default_factory=list)


class CollectionService:
    """Creates investigations, attempts permitted collection and records status honestly."""

    def __init__(
        self,
        settings: Settings,
        repository: Repository,
        evidence: EvidenceManager,
        router: ProviderRouter,
    ) -> None:
        self.settings = settings
        self.repo = repository
        self.evidence = evidence
        self.router = router

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------
    def investigate(
        self,
        target_username: str,
        *,
        limit: int = 10,
        target_url: Optional[str] = None,
        scope: Optional[str] = None,
        provider_id: Optional[str] = None,
    ) -> InvestigationOutcome:
        username = validate_username(target_username)
        limit = validate_limit(limit)
        if provider_id:
            try:
                self.router.get(provider_id)
            except ProviderError as exc:
                raise ValueError(str(exc)) from exc

        investigation = Investigation(
            target_username=username,
            target_url=normalize_target_url(target_url, username) or f"https://x.com/{username}",
            requested_limit=limit,
            scope=scope,
        )
        self.repo.create_investigation(investigation)
        return self._run_collection(investigation, provider_id=provider_id)

    def recollect(self, investigation_id: str, provider_id: Optional[str] = None) -> InvestigationOutcome:
        """Retry collection for an existing investigation, preserving prior records."""

        investigation = self.repo.get_investigation(investigation_id)
        if investigation is None:
            raise KeyError(investigation_id)
        return self._run_collection(investigation, provider_id=provider_id)

    # ------------------------------------------------------------------
    # Collection run
    # ------------------------------------------------------------------
    def _run_collection(
        self, investigation: Investigation, *, provider_id: Optional[str] = None
    ) -> InvestigationOutcome:
        started = utc_now()
        run = CollectionRun(
            investigation_id=investigation.investigation_id,
            provider=provider_id,
            status=CollectionStatus.RUNNING,
            started_at=started,
            requested_limit=investigation.requested_limit,
        )
        self.repo.save_collection_run(run)
        self.repo.update_investigation(
            investigation.investigation_id,
            status=InvestigationStatus.RUNNING,
            provider=provider_id,
        )
        investigation = investigation.model_copy(
            update={"status": InvestigationStatus.RUNNING, "provider": provider_id}
        )

        try:
            candidates = self.router.available_permitted(
                provider_id=provider_id, required=(CapabilityName.PROFILE,)
            )
        except ProviderError as exc:
            candidates = []
            selection_error: Optional[ProviderError] = exc
        else:
            selection_error = None

        if not candidates:
            message = self._blocked_message(provider_id, selection_error)
            provider_label = provider_id or self._default_provider_label()
            return self._finish_blocked(investigation, run, provider_label, message)

        causes: dict[str, ProviderError] = {}
        for provider in candidates:
            try:
                collection = provider.collect_username(
                    investigation.target_username, limit=investigation.requested_limit
                )
                counts = self._persist_collection(investigation, provider, collection)
            except ProviderError as exc:
                causes[provider.provider_id] = exc
                if exc.code in {"rate_limited", "access_blocked"}:
                    break
                continue
            except Exception as exc:  # defensive: never present unexpected failures as success
                return self._finish_unexpected_failure(investigation, run, provider.provider_id, exc)

            has_account = counts.get("accounts", 0) > 0
            has_posts = counts.get("posts", 0) > 0
            if collection.partial and collection.posts_raw is not None:
                collection.limitations.append("Page coverage incomplete or continuation stalled.")
            if has_account and counts["posts"] >= 2 and counts["post_edges"] and not collection.partial:
                status = CollectionStatus.FULL_LIVE_SUCCESS
                investigation_status = InvestigationStatus.FULL_LIVE_SUCCESS
                error_code = None
                error_message = None
            elif has_account or has_posts:
                status = CollectionStatus.PARTIAL_LIVE_SUCCESS
                investigation_status = InvestigationStatus.PARTIAL_LIVE_SUCCESS
                error_code = "partial_collection"
                error_message = (
                    "Only part of the required live dataset was retrieved (a profile and multiple distinct posts are required "
                    "for FULL_LIVE_SUCCESS)."
                )
            else:
                status = CollectionStatus.FAILED
                investigation_status = InvestigationStatus.FAILED
                error_code = "empty_collection"
                error_message = "Provider returned no profile or posts; no records were persisted."

            finished = utc_now()
            limitations = unique_strings(
                [
                    error_message,
                    *collection.limitations,
                    *provider.capabilities().limitations,
                ]
            )
            run = run.model_copy(
                update={
                    "provider": provider.provider_id,
                    "status": status,
                    "error_code": error_code,
                    "error_message": error_message,
                    "finished_at": finished,
                    "accounts_collected": counts.get("accounts", 0),
                    "posts_collected": counts.get("posts", 0),
                    "interactions_collected": counts.get("interactions", 0),
                    "evidence_collected": counts.get("evidence", 0),
                    "limitations": limitations,
                }
            )
            self.repo.save_collection_run(run)
            investigation = investigation.model_copy(
                update={
                    "status": investigation_status,
                    "provider": provider.provider_id,
                    "completed_at": finished,
                    "notes": unique_strings(
                        [*investigation.notes, f"Collection run {run.run_id}: {status.value}"]
                    ),
                }
            )
            self.repo.update_investigation(
                investigation.investigation_id,
                status=investigation_status,
                provider=provider.provider_id,
                completed_at=finished,
                notes=investigation.notes,
            )
            return InvestigationOutcome(
                investigation=investigation,
                run=run,
                counts=self.repo.counts(investigation.investigation_id),
                capability_matrix=self.router.capability_matrix(),
            )

        # Every candidate failed.
        all_blocked = all(
            isinstance(exc, (ProviderUnavailable,)) or exc.code in {"access_blocked", "not_supported"}
            for exc in causes.values()
        ) if causes else False
        message = "; ".join(f"{pid}: {exc.code} — {exc.message}" for pid, exc in causes.items())
        if all_blocked:
            return self._finish_blocked(
                investigation, run, ",".join(causes) or provider_id, message or "No permitted provider available"
            )
        finished = utc_now()
        run = run.model_copy(
            update={
                "provider": ",".join(causes) or provider_id,
                "status": CollectionStatus.FAILED,
                "error_code": next(iter(causes.values())).code if len(causes) == 1 else "all_providers_failed",
                "error_message": message or "All providers failed",
                "finished_at": finished,
                "limitations": [message or "All providers failed"],
            }
        )
        self.repo.save_collection_run(run)
        investigation = investigation.model_copy(
            update={
                "status": InvestigationStatus.FAILED,
                "provider": run.provider,
                "completed_at": finished,
                "notes": unique_strings([*investigation.notes, f"Collection run {run.run_id}: FAILED"]),
            }
        )
        self.repo.update_investigation(
            investigation.investigation_id,
            status=InvestigationStatus.FAILED,
            provider=run.provider,
            completed_at=finished,
            notes=investigation.notes,
        )
        return InvestigationOutcome(
            investigation=investigation,
            run=run,
            counts=self.repo.counts(investigation.investigation_id),
            capability_matrix=self.router.capability_matrix(),
        )

    # ------------------------------------------------------------------
    # Persistence of a successful collection
    # ------------------------------------------------------------------
    def _persist_collection(
        self, investigation: Investigation, provider: XProvider, collection: ProviderCollection
    ) -> dict[str, int]:
        inv_id = investigation.investigation_id
        profile_raw = collection.profile_raw
        posts_raw = collection.posts_raw
        if posts_raw is None and not collection.posts and collection.partial:
            # Profile-only providers have one source. Never request an unsupported timeline.
            posts_raw = profile_raw
        if not isinstance(profile_raw, RawResponse) or not isinstance(posts_raw, RawResponse):
            raise ProviderUnavailable("Provider returned non-RawResponse evidence containers")

        if collection.account.protected:
            raise ProviderAccessBlocked("Protected accounts are outside scope.")
        if (collection.account.username or "").casefold() != investigation.target_username.casefold():
            raise ProviderMalformedResponse("Profile identity mismatch")
        for raw in (profile_raw, posts_raw):
            if not raw.body or not raw.source_url or not 200 <= raw.http_status < 300:
                raise ProviderMalformedResponse("Missing or invalid source evidence")
        distinct = {}
        for post in collection.posts:
            if not post.post_id.strip():
                raise ProviderMalformedResponse("Post ID missing")
            distinct.setdefault(post.post_id, post)
            if len(distinct) == investigation.requested_limit:
                break
        posts_limited = [enrich_post(post) for post in distinct.values()]
        if collection.next_cursor and len(posts_limited) < investigation.requested_limit:
            collection.partial = True

        account = collection.account.model_copy(deep=True)
        account_node = account_node_id(account.account_id, account.username) or (
            f"account:x:{investigation.target_username.casefold()}"
        )
        profile_evidence = self.evidence.record_response(
            investigation_id=inv_id,
            provider=provider.provider_id,
            raw=profile_raw, persist=False,
            entity_refs=[account_node],
            missing_fields=account.missing_fields,
        )
        account_source_url = account.source_url or profile_raw.source_url
        affiliations: list[Affiliation] = []
        for affiliation in account.affiliations:
            affiliations.append(
                affiliation.model_copy(
                    update={
                        "evidence_ids": unique_strings(
                            [*affiliation.evidence_ids, profile_evidence.evidence_id]
                        ),
                        "source_url": affiliation.source_url or account_source_url,
                    }
                )
            )
        account = account.model_copy(
            update={
                "provider": provider.provider_id,
                "evidence_id": profile_evidence.evidence_id,
                "source_url": account_source_url,
                "collected_at": profile_raw.fetched_at,
                "affiliations": affiliations,
            }
        )

        posts_missing = unique_strings(
            [field for post in posts_limited for field in post.missing_fields]
        )
        posts_evidence = profile_evidence if posts_raw is profile_raw else self.evidence.record_response(
            investigation_id=inv_id,
            provider=provider.provider_id,
            raw=posts_raw, persist=False,
            entity_refs=[post_node_id(post.post_id) for post in posts_limited],
            missing_fields=posts_missing,
        )
        posts = []
        for post in posts_limited:
            post_source_url = post.source_url or post.canonical_url or posts_raw.source_url
            media = [
                media.model_copy(
                    update={
                        "evidence_id": posts_evidence.evidence_id,
                        "source_url": media.source_url or post_source_url,
                    }
                )
                for media in post.media
            ]
            posts.append(
                post.model_copy(
                    update={
                        "provider": provider.provider_id,
                        "evidence_id": posts_evidence.evidence_id,
                        "source_url": post_source_url,
                        "collected_at": posts_raw.fetched_at,
                        "media": media,
                    }
                )
            )

        # Organizations come only from explicit affiliations or provider-declared records.
        organizations_by_id: dict[str, Organization] = {
            org.organization_id: org for org in materialize_organizations([account])
        }
        for org in collection.organizations:
            existing = organizations_by_id.get(org.organization_id)
            if existing is None:
                merged = org.model_copy(
                    update={
                        "evidence_ids": unique_strings([*org.evidence_ids, profile_evidence.evidence_id])
                        if not org.evidence_ids
                        else unique_strings(org.evidence_ids),
                        "source_urls": unique_strings(org.source_urls)
                        or [account_source_url],
                    }
                )
                organizations_by_id[org.organization_id] = merged
            else:
                statuses = {existing.verification_status, org.verification_status}
                if VerificationStatus.VERIFIED in statuses:
                    status_value = VerificationStatus.VERIFIED
                elif VerificationStatus.DECLARED in statuses:
                    status_value = VerificationStatus.DECLARED
                else:
                    status_value = org.verification_status
                organizations_by_id[org.organization_id] = existing.model_copy(
                    update={
                        "domains": unique_strings([*existing.domains, *org.domains]),
                        "account_ids": unique_strings([*existing.account_ids, *org.account_ids]),
                        "evidence_ids": unique_strings([*existing.evidence_ids, *org.evidence_ids]),
                        "source_urls": unique_strings([*existing.source_urls, *org.source_urls]),
                        "verification_status": status_value,
                    }
                )

        organizations = list(organizations_by_id.values())
        interactions = derive_interactions([account], posts)
        findings = analyze_exposure(inv_id, [account], posts, organizations)

        with self.repo.transaction() as conn:
            for record in {r.evidence_id: r for r in (profile_evidence, posts_evidence)}.values():
                self.repo.save_evidence(record, conn=conn)
            # Refresh observable relationships when a retained source changes.
            for post in posts:
                conn.execute("DELETE FROM interactions WHERE investigation_id=? AND source_post_id=?",
                             (inv_id, post.post_id))
            conn.execute("DELETE FROM interactions WHERE investigation_id=? AND source_entity=? "
                         "AND relationship_type IN ('verified_affiliation','declared_organization')",
                         (inv_id, account_node))
            self.repo.save_account(inv_id, account, conn=conn)
            for org in organizations:
                self.repo.save_organization(inv_id, org, conn=conn)
            for post in posts:
                self.repo.save_post(inv_id, post, conn=conn)
            for interaction in interactions:
                self.repo.save_interaction(inv_id, interaction, conn=conn)
            self.repo.replace_findings(inv_id, findings, conn=conn)

        # Run counts describe this response, not cumulative investigation history.
        return {"accounts": 1, "posts": len(posts), "interactions": len(interactions),
                "post_edges": sum(bool(edge.source_post_id) for edge in interactions),
                "evidence": len({profile_evidence.evidence_id, posts_evidence.evidence_id})}

    # ------------------------------------------------------------------
    # Blocked / failure helpers
    # ------------------------------------------------------------------
    def _blocked_message(self, provider_id: Optional[str], selection_error: Optional[ProviderError]) -> str:
        if selection_error is not None:
            return f"{selection_error.code}: {selection_error.message}"
        providers = [self.router.get(provider_id)] if provider_id else self.router.providers()
        parts: list[str] = []
        for provider in providers:
            health = provider.health()
            report = provider.capabilities()
            detail = health.blocked_reason or health.detail
            if detail and detail not in parts:
                parts.append(detail)
            for limitation in report.limitations:
                if limitation not in parts:
                    parts.append(limitation)
        return " | ".join(parts) or "No permitted zero-cost live provider is available."

    def _default_provider_label(self) -> str:
        providers = self.router.providers()
        if providers:
            return providers[0].provider_id
        return "none"

    def _finish_blocked(
        self, investigation: Investigation, run: CollectionRun, provider_label: str, message: str
    ) -> InvestigationOutcome:
        finished = utc_now()
        run = run.model_copy(
            update={
                "provider": provider_label,
                "status": CollectionStatus.BLOCKED,
                "error_code": "access_blocked",
                "error_message": message,
                "finished_at": finished,
                "limitations": [message],
            }
        )
        self.repo.save_collection_run(run)
        investigation = investigation.model_copy(
            update={
                "status": InvestigationStatus.BLOCKED,
                "provider": provider_label,
                "completed_at": finished,
                "notes": unique_strings(
                    [*investigation.notes, f"Collection run {run.run_id}: BLOCKED (no live records stored)"]
                ),
            }
        )
        self.repo.update_investigation(
            investigation.investigation_id,
            status=InvestigationStatus.BLOCKED,
            provider=provider_label,
            completed_at=finished,
            notes=investigation.notes,
        )
        return InvestigationOutcome(
            investigation=investigation,
            run=run,
            counts=self.repo.counts(investigation.investigation_id),
            capability_matrix=self.router.capability_matrix(),
        )

    def _finish_unexpected_failure(
        self, investigation: Investigation, run: CollectionRun, provider_id: str, exc: Exception
    ) -> InvestigationOutcome:
        finished = utc_now()
        logging.getLogger(__name__).error(
            "provider_failure", extra={"run_id": run.run_id, "provider": provider_id,
                                       "error_type": type(exc).__name__}
        )
        message = f"Unexpected provider failure: {type(exc).__name__}"
        run = run.model_copy(
            update={
                "provider": provider_id,
                "status": CollectionStatus.FAILED,
                "error_code": "internal_error",
                "error_message": message,
                "finished_at": finished,
                "limitations": [message],
            }
        )
        self.repo.save_collection_run(run)
        investigation = investigation.model_copy(
            update={
                "status": InvestigationStatus.FAILED,
                "provider": provider_id,
                "completed_at": finished,
                "notes": unique_strings([*investigation.notes, f"Collection run {run.run_id}: FAILED"]),
            }
        )
        self.repo.update_investigation(
            investigation.investigation_id,
            status=InvestigationStatus.FAILED,
            provider=provider_id,
            completed_at=finished,
            notes=investigation.notes,
        )
        return InvestigationOutcome(
            investigation=investigation,
            run=run,
            counts=self.repo.counts(investigation.investigation_id),
            capability_matrix=self.router.capability_matrix(),
        )
