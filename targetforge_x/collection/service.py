"""Collection orchestration for live X investigations."""

from __future__ import annotations

import logging
import sqlite3
import uuid
from contextlib import ExitStack
from datetime import timedelta, timezone
from typing import Any, Callable, Optional

from .checkpoints import CheckpointError, CheckpointJournal
from .identity import normalize_target_url

from pydantic import Field

from ..analysis.exposure import analyze_exposure
from ..config import Settings
from ..credits import estimate_collection_cost, evaluate_live_limits, parse_iso_timestamp
from ..evidence.hashing import canonical_json_bytes, cursor_hash, normalized_digest, response_id, sha256_bytes
from ..evidence.manager import EvidenceIntegrityError, EvidenceManager
from ..models import (
    Post,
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
from ..models.entities import PageTrace, TFModel
from ..providers.base import (
    DatasetSummary,
    PostsFetch,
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
    matches_profile_author,
    materialize_organizations,
    post_node_id,
    organization_node_id,
    media_node_id,
    unique_strings,
    validate_limit,
    validate_username,
)


# A RUNNING run older than this is treated as interrupted (process crash/kill).
STALE_RUN_SECONDS = 15 * 60


class LiveGuardError(ValueError):
    """A deliberate live start was blocked by local duplicate/credit guards.

    No provider request has been made when this is raised.
    """

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


class InvestigationOutcome(TFModel):
    investigation: Investigation
    run: CollectionRun
    counts: dict[str, int] = Field(default_factory=dict)
    capability_matrix: list[ProviderCapabilityReport] = Field(default_factory=list)


DATASET_NAMES = ("profile", "posts", "replies", "followers", "following", "mentions", "media")
DATASET_PAGES = {*DATASET_NAMES, "search", "followers_lookup", "following_lookup",
                 "about", "verified_followers", "received", "referenced_tweets"}
DATASET_CLEAN_STATUSES = {"completed", "collected", "empty"}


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
        # Set by Application so live guard preflight can read the recorded
        # credit ledger. It performs no network access.
        self.ledger_provider: Optional[Callable[[], dict[str, Any]]] = None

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
        idempotency_key: Optional[str] = None,
        dataset_limits: Optional[dict[str, int]] = None,
        approved_credits: int | None = None,
    ) -> InvestigationOutcome:
        username = validate_username(target_username)
        limit = validate_limit(limit)
        normalized_datasets = self._validate_dataset_limits(dataset_limits)
        if normalized_datasets and not provider_id:
            raise ValueError("Explicit dataset limits require a selected provider")
        if normalized_datasets and provider_id == "twscrape":
            raise ValueError("twscrape uses the approved one-page sample scope")
        if normalized_datasets and (limit > 10 or normalized_datasets.get("posts", limit) > limit):
            raise ValueError("Bounded posts must fit the requested limit of at most ten")
        if provider_id:
            try:
                requested = self.router.get(provider_id)
                if (provider_id == "xfetch-api-v1" and requested.content_source == "compatible"
                        and not normalized_datasets):
                    normalized_datasets = {k: 1 if k == "profile" else limit for k in DATASET_NAMES}
            except ProviderError as exc:
                raise ValueError(str(exc)) from exc

        max_requests, action_key = self._live_guard(
            username, limit, provider_id, idempotency_key, approved_credits
        )
        investigation = Investigation(
            target_username=username,
            target_url=normalize_target_url(target_url, username) or f"https://x.com/{username}",
            requested_limit=limit,
            dataset_limits=normalized_datasets,
            scope=scope,
        )
        self.repo.create_investigation(investigation)
        if action_key:
            self._record_live_action(action_key, investigation.investigation_id, username, provider_id)
        return self._run_collection(
            investigation, provider_id=provider_id, max_requests=max_requests, request_key=action_key
        )

    def import_collection(self, investigation, provider, collection):
        """Persist one immutable offline snapshot using the same evidence transaction."""
        iid = investigation.investigation_id
        run = CollectionRun(investigation_id=iid, provider=provider.provider_id,
                            requested_limit=investigation.requested_limit, started_at=investigation.created_at)
        with ExitStack() as cleanup:
            with self.repo.transaction() as conn:
                self.repo.create_investigation(investigation, conn=conn)
                self.repo.save_collection_run(run, conn=conn)
                counts = self._persist_collection(
                    investigation, provider, collection, run.run_id, conn, cleanup,
                    importing=True,
                )
                investigation, run = self._finalize_run(
                    investigation, provider, collection, run, counts, conn, importing=True,
                )
            cleanup.pop_all()
        return InvestigationOutcome(investigation=investigation, run=run,
                                    counts=self.repo.counts(iid),
                                    capability_matrix=self.router.capability_matrix())

    def recollect(
        self,
        investigation_id: str,
        provider_id: Optional[str] = None,
        *,
        idempotency_key: Optional[str] = None,
        approved_credits: int | None = None,
    ) -> InvestigationOutcome:
        """Retry collection for an existing investigation, preserving prior records."""

        investigation = self.repo.get_investigation(investigation_id)
        if investigation is None:
            raise KeyError(investigation_id)
        if investigation.status == InvestigationStatus.IMPORTED:
            raise LiveGuardError("immutable_import", "Start a separate investigation for new data")
        pending_checkpoint = self.repo.latest_resumable_checkpoint(
            investigation.investigation_id
        )
        if investigation.provider in {"twscrape", "xfetch-api-v1"}:
            if provider_id and provider_id != investigation.provider:
                raise LiveGuardError("provider_conflict", "Use a separate investigation for another provider")
            provider_id = investigation.provider
        elif pending_checkpoint is not None:
            if provider_id not in (None, "twscrape"):
                raise LiveGuardError(
                    "provider_conflict",
                    "A durable twscrape checkpoint exists for this investigation; "
                    "use a separate investigation for another provider",
                )
            provider_id = "twscrape"
        self._guard_resumable(investigation)
        resume_checkpoint = self._resume_checkpoint(investigation, provider_id)
        max_requests, action_key = self._live_guard(
            investigation.target_username,
            investigation.requested_limit,
            provider_id,
            idempotency_key, approved_credits,
        )
        if action_key:
            self._record_live_action(
                action_key, investigation.investigation_id,
                investigation.target_username, provider_id,
            )
        return self._run_collection(
            investigation, provider_id=provider_id, max_requests=max_requests,
            request_key=action_key, resume_checkpoint=resume_checkpoint,
        )

    def _guard_resumable(self, investigation: Investigation) -> None:
        """Block concurrent resume and close stale RUNNING runs left by a crash.

        A RUNNING run younger than ``STALE_RUN_SECONDS`` means a collection is
        still active and resume is refused without reserving any live action.
        Older RUNNING runs are closed as FAILED/interrupted so a deliberate
        resume can proceed. Stored records and evidence are never modified.
        """

        running = [
            run for run in self.repo.list_collection_runs(investigation.investigation_id)
            if run.status == CollectionStatus.RUNNING
        ]
        if not running:
            return
        now = utc_now()
        fresh = []
        for run in running:
            started = run.started_at
            if started.tzinfo is None:
                started = started.replace(tzinfo=timezone.utc)
            if (now - started).total_seconds() < STALE_RUN_SECONDS:
                fresh.append(run)
        if fresh:
            raise LiveGuardError(
                "run_in_progress",
                f"Collection run {fresh[0].run_id} is still marked RUNNING. "
                "Wait for it to finish or cancel it before resuming.",
            )
        has_checkpoint = self.repo.latest_resumable_checkpoint(
            investigation.investigation_id
        ) is not None
        for run in running:
            interrupted = run.model_copy(
                update={
                    "status": CollectionStatus.FAILED,
                    "error_code": "interrupted",
                    "error_message": (
                        "Interrupted run recovered before resume; durable checkpoint retained."
                        if has_checkpoint else
                        "Interrupted run recovered before resume; no partial records were committed."
                    ),
                    "finished_at": now,
                    "limitations": unique_strings(
                        [*run.limitations, "Stale RUNNING run recovered before resume."]
                    ),
                }
            )
            self.repo.save_collection_run(interrupted)
        if investigation.status == InvestigationStatus.RUNNING:
            self.repo.update_investigation(
                investigation.investigation_id,
                status=InvestigationStatus.FAILED,
                completed_at=now,
                notes=unique_strings(
                    [*investigation.notes,
                     "A stale RUNNING collection run was recovered as FAILED (interrupted)."]
                ),
            )

    @staticmethod
    def _validate_dataset_limits(dataset_limits: Optional[dict[str, int]]) -> dict[str, int]:
        if dataset_limits is None:
            return {}
        if not isinstance(dataset_limits, dict):
            raise ValueError("dataset_limits must be a mapping of dataset names to limits")
        dataset_limits = dict(dataset_limits)
        # Previous clients sent a recent search scope instead of named derived datasets.
        if "search" in dataset_limits:
            search = dataset_limits.pop("search")
            if type(search) is not int or not 1 <= search <= 10:
                raise ValueError("Invalid search limit")
            dataset_limits.setdefault("mentions", search)
            dataset_limits.setdefault("media", search)
        unknown = sorted(set(dataset_limits) - set(DATASET_NAMES))
        if unknown:
            raise ValueError(f"Unsupported dataset(s): {', '.join(str(item) for item in unknown)}")
        normalized: dict[str, int] = {}
        for name in DATASET_NAMES:
            if name not in dataset_limits:
                continue
            value = dataset_limits[name]
            if type(value) is not int or not 1 <= value <= (1 if name == "profile" else 10):
                raise ValueError(f"Invalid bounded dataset limit for {name}")
            normalized[name] = value
        return normalized

    # ------------------------------------------------------------------
    # Live-start guards (local only; no network and no credentials)
    # ------------------------------------------------------------------
    def _live_guard(
        self,
        username: str,
        limit: int,
        provider_id: Optional[str],
        idempotency_key: Optional[str],
        approved_credits: int | None,
    ) -> tuple[Optional[int], Optional[str]]:
        """Preflight a potential live start before any network request.

        Returns ``(max_requests, action_key)``. Blocked selections and the
        isolated test fixture provider return ``(None, None)`` so existing
        status-only requests and offline software tests are unchanged. For a
        live provider, the idempotency key and cooldown are checked, the
        request limit and credit budget are evaluated, and the key is reserved
        in the local guard table before the provider can be called.
        """

        try:
            candidates = self.router.available_permitted(
                provider_id=provider_id,
                required=(CapabilityName.PROFILE,),
                prefer=CapabilityName.POSTS,
            )
        except ProviderError:
            candidates = []
        live = [
            provider for provider in candidates
            if provider.capabilities().source_kind != "test_fixture_only"
        ]
        if not live:
            return None, None

        provider = live[0]
        if provider.provider_id == "xfetch-api-v1" and provider.content_source == "compatible":
            if type(approved_credits) is not int or approved_credits != limit + 2 or approved_credits > 15:
                raise LiveGuardError("credit_approval_required", "Confirm the current maximum xfetch charge")
        capability = provider.capabilities()
        ledger = self.ledger_provider() if self.ledger_provider else {}
        estimate = estimate_collection_cost(
            provider.provider_id,
            limit=limit,
            provider_status=capability.status.value,
            eligible=True,
            source_kind=capability.source_kind,
            ledger=ledger,
        )
        if provider.provider_id == "xfetch-api-v1" and provider.content_source == "compatible":
            budget = self.settings.live_credit_budget or 15
            if not 5 <= limit <= 10 or approved_credits > budget or self.settings.live_max_requests < 2:
                raise LiveGuardError("live_limits_rejected", "Insufficient budget or invalid /2 limit")
            estimate["server_bounded"] = True
        limits = evaluate_live_limits(
            budget_credits=None if provider.provider_id == "twscrape" else self.settings.live_credit_budget,
            max_requests=self.settings.live_max_requests,
            estimate=estimate,
            ledger={} if provider.provider_id == "twscrape" else ledger,
        )
        if not limits["allowed"]:
            raise LiveGuardError(
                "live_limits_rejected",
                "Live collection blocked by local credit/request limits: "
                + "; ".join(limits["errors"]),
            )

        now = utc_now()
        key = (str(idempotency_key).strip()[:200] if idempotency_key else "") or None
        if key and self.repo.get_live_action(key):
            raise LiveGuardError(
                "duplicate_live_request",
                "This live request submission was already processed (duplicate idempotency key). "
                "Open the stored investigation instead of submitting it again.",
            )
        reserved = key or f"live_{now.strftime('%Y%m%dT%H%M%S%f')}_{uuid.uuid4().hex[:10]}"
        cooldown = self.settings.live_cooldown_seconds
        if cooldown and cooldown > 0:
            since = (now - timedelta(seconds=cooldown)).isoformat()
            recent = self.repo.latest_live_action_for_username(
                username, since=since, exclude_key=key
            )
            if recent:
                raise LiveGuardError(
                    "live_cooldown_active",
                    f"A live collection for @{username} was started at {recent['created_at']}. "
                    f"Duplicate live requests within {cooldown}s are blocked; open the stored "
                    "investigation or wait before starting another live request.",
                )
        try:
            self.repo.save_live_action(
                reserved, None, username, provider.provider_id, now.isoformat()
            )
        except sqlite3.IntegrityError as exc:
            raise LiveGuardError(
                "duplicate_live_request",
                "Duplicate live request detected; no provider call was made.",
            ) from exc
        return max(1, int(limits["effective_max_requests"])), reserved

    def _record_live_action(
        self,
        key: str,
        investigation_id: str,
        username: str,
        provider_id: Optional[str],
    ) -> None:
        # The row is already reserved before the network call; attach the new
        # investigation ID when available. No response data is stored here.
        try:
            with self.repo.transaction() as conn:
                conn.execute(
                    "UPDATE live_action_log SET investigation_id = ?, provider = COALESCE(provider, ?) "
                    "WHERE idempotency_key = ?",
                    (investigation_id, provider_id, key),
                )
        except sqlite3.Error:
            logging.getLogger(__name__).warning("live_action_update_failed", extra={"key": key})

    # ------------------------------------------------------------------
    # Durable checkpoint compatibility
    # ------------------------------------------------------------------
    @staticmethod
    def _twscrape_budget(max_requests: Optional[int]) -> int:
        from ..providers.twscrape_collection import MAX_OPERATIONS

        raw = max_requests if max_requests is not None else MAX_OPERATIONS
        return max(1, min(int(raw), MAX_OPERATIONS))

    def _twscrape_expected_budget(self) -> int:
        limits = evaluate_live_limits(
            budget_credits=None,
            max_requests=self.settings.live_max_requests,
            estimate={},
            ledger={},
        )
        return self._twscrape_budget(int(limits["effective_max_requests"]))

    @staticmethod
    def _checkpoint_final_status(
        collection: ProviderCollection, journal: Optional[CheckpointJournal] = None
    ) -> str:
        stop = collection.error_code or collection.stop_reason
        if stop in {"rate_limited", "cancelled", "access_blocked"}:
            return "resumable"
        if stop in {"item_limit", "page_limit"}:
            return "exhausted"
        if stop == "runtime_exceeded":
            return "resumable"
        if stop == "request_budget_exhausted":
            # The collector also reports a wall-clock deadline stop with this
            # code. Resume remains safe only when unused request budget exists;
            # a genuinely spent budget is terminal.
            if (
                journal is not None
                and journal.state.requests_used < journal.state.max_requests
            ):
                return "resumable"
            return "exhausted"
        return "completed"

    def _resume_checkpoint(
        self, investigation: Investigation, provider_id: Optional[str]
    ) -> Optional[CheckpointJournal]:
        """Load and verify a resumable twscrape checkpoint before any live guard.

        Any corruption, incompatibility, pending rate-limit reset or exhausted
        budget is rejected with ``LiveGuardError`` before an idempotency key is
        reserved or a provider request can be attempted.
        """

        if provider_id != "twscrape":
            return None
        row = self.repo.latest_resumable_checkpoint(investigation.investigation_id)
        if row is None:
            return None
        try:
            journal = CheckpointJournal.load(self.repo, row["checkpoint_id"])
            journal.verify_integrity()
        except CheckpointError as exc:
            raise LiveGuardError(
                "invalid_checkpoint",
                "Stored collection checkpoint failed integrity verification; "
                "no provider request was made.",
            ) from exc
        state = journal.state
        target = investigation.target_username.casefold().lstrip("@")
        if (
            state.investigation_id != investigation.investigation_id
            or state.provider != "twscrape"
            or state.target_username != target
        ):
            raise LiveGuardError(
                "checkpoint_incompatible",
                "Stored checkpoint belongs to a different target, provider or investigation; "
                "no provider request was made.",
            )
        try:
            provider = self.router.get("twscrape")
        except ProviderError as exc:
            raise LiveGuardError(
                "checkpoint_incompatible",
                "The scoped twscrape provider is unavailable for checkpoint resume; "
                "no provider request was made.",
            ) from exc
        budget = self._twscrape_expected_budget()
        if provider.policy and provider.policy.max_requests:
            budget = min(budget, provider.policy.max_requests)
        try:
            context, fingerprint = provider.checkpoint_context(
                target,
                investigation.requested_limit,
                budget,
                dataset_limits=investigation.dataset_limits,
            )
        except ProviderError as exc:
            raise LiveGuardError(
                "checkpoint_incompatible",
                "The current approval or collector session cannot resume the stored "
                "checkpoint; no provider request was made.",
            ) from exc
        if (
            state.fingerprint != fingerprint
            or state.context != context
            or state.requested_limit != investigation.requested_limit
            or state.max_requests != budget
        ):
            raise LiveGuardError(
                "checkpoint_incompatible",
                "Checkpoint target, provider, approval scope, session configuration or "
                "limits changed; no provider request was made.",
            )
        now = utc_now()
        reset = state.rate_limit_reset
        if reset:
            reset_at = parse_iso_timestamp(reset)
            if reset_at is None:
                raise LiveGuardError(
                    "invalid_checkpoint",
                    "Checkpoint rate-limit reset timestamp is invalid; no provider request was made.",
                )
            if reset_at > now:
                raise LiveGuardError(
                    "rate_limit_wait",
                    f"Checkpoint rate limit resets at {reset}; wait before resuming. "
                    "No provider request was made.",
                )
        status_check = getattr(provider, "_pool_status", None)
        if callable(status_check):
            try:
                pool = status_check()
            except Exception:
                pool = None
            if isinstance(pool, dict) and pool.get("next_unlock_at"):
                unlock = parse_iso_timestamp(str(pool["next_unlock_at"]))
                if unlock is not None and unlock > now:
                    raise LiveGuardError(
                        "rate_limit_wait",
                        "Collector session remains rate-limited until "
                        f"{unlock.isoformat()}; wait before resuming. "
                        "No provider request was made.",
                    )
        if state.requests_used >= state.max_requests:
            raise LiveGuardError(
                "checkpoint_budget_exhausted",
                "Stored checkpoint has no remaining request budget under the approved "
                "limits; start a new investigation instead. No provider request was made.",
            )
        return journal

    def _finish_checkpoint_error(
        self, journal: CheckpointJournal, run: CollectionRun, exc: ProviderError
    ) -> None:
        """Persist a terminal or resumable checkpoint disposition for a failed call."""

        try:
            state = journal.state
            stop = state.stop_reason or exc.code
            if state.stop_reason is None:
                journal.record_stop(stop, error_code=exc.code, rate_limit_reset=state.rate_limit_reset)
            retryable = stop in {"rate_limited", "cancelled", "access_blocked"} or (
                stop == "request_budget_exhausted"
                and state.requests_used < state.max_requests
            )
            journal.finalize(
                "resumable" if retryable else "exhausted",
                run_id=run.run_id,
                error_code=exc.code,
            )
        except Exception:
            logging.getLogger(__name__).warning(
                "checkpoint_finalize_failed", extra={"run_id": run.run_id}
            )

    # ------------------------------------------------------------------
    # Collection run
    # ------------------------------------------------------------------
    def _run_collection(
        self,
        investigation: Investigation,
        *,
        provider_id: Optional[str] = None,
        max_requests: Optional[int] = None,
        request_key: str | None = None,
        resume_checkpoint: Optional[CheckpointJournal] = None,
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
                provider_id=provider_id, required=(CapabilityName.PROFILE,), prefer=CapabilityName.POSTS,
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
            journal: Optional[CheckpointJournal] = None
            try:
                collect_kwargs = {"max_requests": max_requests} if max_requests is not None else {}
                if provider.provider_id == "twscrape":
                    collect_kwargs["request_key"] = request_key
                    if resume_checkpoint is not None:
                        journal = resume_checkpoint
                        journal.begin_attempt(run.run_id)
                    else:
                        budget = self._twscrape_budget(max_requests)
                        if provider.policy and provider.policy.max_requests:
                            budget = min(budget, provider.policy.max_requests)
                        context, fingerprint = provider.checkpoint_context(
                            investigation.target_username,
                            investigation.requested_limit,
                            budget,
                            dataset_limits=investigation.dataset_limits,
                        )
                        journal = CheckpointJournal.create(
                            self.repo,
                            investigation_id=investigation.investigation_id,
                            run_id=run.run_id,
                            provider=provider.provider_id,
                            target_username=investigation.target_username,
                            requested_limit=investigation.requested_limit,
                            max_requests=budget,
                            fingerprint=fingerprint,
                            context=context,
                        )
                    collect_kwargs["checkpoint"] = journal
                if investigation.dataset_limits:
                    collect_kwargs["dataset_limits"] = dict(investigation.dataset_limits)
                    if provider.provider_id == "xfetch-api-v1":
                        collect_kwargs["credit_budget"] = self.settings.live_credit_budget
                collection = provider.collect_username(
                    investigation.target_username, limit=investigation.requested_limit, **collect_kwargs
                )
                with ExitStack() as rollback:
                    with self.repo.transaction() as conn:
                        counts = self._persist_collection(
                            investigation, provider, collection, run.run_id, conn, rollback
                        )
                        investigation, run = self._finalize_run(
                            investigation, provider, collection, run, counts, conn
                        )
                        if journal is not None:
                            journal.finalize(
                                self._checkpoint_final_status(collection, journal),
                                run_id=run.run_id,
                                error_code=collection.error_code,
                                conn=conn,
                            )
                    rollback.pop_all()
            except ProviderError as exc:
                causes[provider.provider_id] = exc
                if journal is not None:
                    self._finish_checkpoint_error(journal, run, exc)
                if exc.code in {"rate_limited", "access_blocked"}:
                    break
                continue
            except Exception as exc:  # defensive: never present unexpected failures as success
                return self._finish_unexpected_failure(investigation, run, provider.provider_id, exc)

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
                "datasets": self._uncollected(
                    investigation, next(iter(causes.values())).code,
                    "rate_limited" if any(e.code == "rate_limited" for e in causes.values()) else "failed"
                ) if causes else [],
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
    @staticmethod
    def _complete_dataset_summaries(
        investigation: Investigation, collection: ProviderCollection
    ) -> None:
        requested = investigation.dataset_limits or {}
        if not requested:
            return
        existing = {item.dataset for item in collection.datasets}
        for name in DATASET_NAMES:
            if name not in requested or name in existing:
                continue
            collection.datasets.append(DatasetSummary(
                dataset=name, status="unavailable", requested_limit=requested[name],
                error_code="not_collected",
                error_message="The selected provider did not return this requested dataset.",
            ))
            collection.partial = True
            collection.limitations.append(
                f"Requested dataset {name} was not returned by provider {collection.provider}."
            )

    def _record_dataset_pages(
        self, investigation: Investigation, provider: XProvider,
        collection: ProviderCollection, run_id: str, rollback: ExitStack, *, start_index: int,
    ) -> list[Any]:
        pages = list(collection.dataset_pages)
        if not pages:
            return []
        inv_id = investigation.investigation_id
        captures = {collection.profile_raw.capture_id}
        captures.update(page.raw.capture_id for page in collection.pages)
        if not collection.pages and collection.posts_raw is not None:
            captures.add(collection.posts_raw.capture_id)
        last_position: dict[str, int] = {}
        for position, page in enumerate(pages):
            last_position[page.dataset] = position
        expected_by_dataset: dict[str, Optional[str]] = {}
        seen_by_dataset: dict[str, set[str]] = {}
        records = []
        for offset, page in enumerate(pages):
            import_section = (page.dataset in {"tweets", "replies_authored", "source_artifact"}
                              and page.raw.request_metadata.get("import_source_sha256"))
            if not import_section and (page.dataset not in DATASET_PAGES or page.dataset == "posts"):
                raise ProviderMalformedResponse("Invalid dataset response label")
            raw = page.raw
            if not isinstance(raw, RawResponse) or not (raw.source_url or raw.endpoint):
                raise ProviderMalformedResponse("Missing source attribution")
            failed = bool(page.error_code and not page.items)
            if not failed and (not raw.body or (raw.http_status is not None and
                                               not 200 <= raw.http_status < 300)):
                raise ProviderMalformedResponse("Invalid source response")
            if raw.capture_id in captures:
                raise ProviderMalformedResponse("A response cannot be reused as an extra page")
            captures.add(raw.capture_id)
            if raw.serialization:
                collection.partial = True
                collection.limitations.append("Parsed serialization only. Original bytes unavailable.")
            expected = expected_by_dataset.get(page.dataset)
            if page.request_cursor != expected:
                raise ProviderMalformedResponse("Discontinuous dataset response sequence")
            token = page.request_cursor if page.error_code == "cursor_stalled" else page.next_cursor
            seen = seen_by_dataset.setdefault(page.dataset, set())
            if token and token in seen:
                page.error_code = page.error_code or "cursor_cycle"
            last = offset == last_position[page.dataset]
            if page.error_code and not last:
                raise ProviderMalformedResponse("Response after terminal dataset page error")
            if token:
                seen.add(token)
            expected_by_dataset[page.dataset] = token
            if page.error_code:
                collection.partial = True
            if page.partial:
                collection.partial = True
            stop_reason = page.stop_reason
            if not stop_reason:
                if page.error_code:
                    stop_reason = "page_error"
                elif token:
                    stop_reason = "requested_limit"
                elif page.partial:
                    stop_reason = "incomplete_page"
                else:
                    stop_reason = "exhausted"
            trace = PageTrace(
                run_id=run_id,
                index=start_index + offset,
                dataset=page.dataset,
                cursor_in_sha256=cursor_hash(page.request_cursor),
                cursor_out_sha256=cursor_hash(token),
                error_code=page.error_code,
                available_count=(
                    page.available_count if page.available_count is not None
                    else None if page.error_code else len(page.items)
                ),
                stop_reason=stop_reason if last else None,
            )
            if raw.entity_refs:
                refs = list(raw.entity_refs)
            elif page.dataset in {"search", "mentions", "replies"}:
                refs = [f"post:x:{item.get('id')}" for item in page.items if item.get("id")]
            else:
                refs = [f"account:x:{item.get('id')}" for item in page.items if item.get("id")]
            record = self.evidence.record_response(
                investigation_id=inv_id, provider=provider.provider_id, raw=raw, page=trace,
                persist=False, entity_refs=unique_strings(refs), missing_fields=[],
            )
            rollback.callback(self.evidence.resolve_path(record).unlink, missing_ok=True)
            if not self.evidence.verify(record).valid:
                raise EvidenceIntegrityError("Response verification failed")
            records.append(record)
        return records

    def _finalize_run(
        self, investigation: Investigation, provider: XProvider, collection: ProviderCollection,
        run: CollectionRun, counts: dict[str, int], conn: sqlite3.Connection, *, importing=False,
    ) -> tuple[Investigation, CollectionRun]:
        has_account = counts.get("accounts", 0) > 0
        has_posts = counts.get("posts", 0) > 0
        requested_datasets = investigation.dataset_limits or {}
        missing_datasets = [
            item for item in collection.datasets
            if item.dataset in requested_datasets and item.status not in DATASET_CLEAN_STATUSES
        ]
        datasets_complete = (
            all(
                any(item.dataset == name and item.status in DATASET_CLEAN_STATUSES
                    for item in collection.datasets)
                for name in requested_datasets
            )
            if requested_datasets else True
        )
        if collection.partial and collection.stop_reason and not importing:
            collection.limitations.append(f"Collection stopped at {collection.stop_reason}.")
        for item in missing_datasets:
            detail = item.error_code or item.status
            collection.limitations.append(
                f"Requested dataset {item.dataset} was not fully collected: {item.status} ({detail})."
            )
        if importing:
            status = CollectionStatus.IMPORTED
            investigation_status = InvestigationStatus.IMPORTED
            error_code = error_message = None
        elif (has_account and counts["posts"] >= 2 and counts["post_edges"]
                and not collection.partial and datasets_complete):
            status = CollectionStatus.FULL_LIVE_SUCCESS
            investigation_status = InvestigationStatus.FULL_LIVE_SUCCESS
            error_code = None
            error_message = None
        elif has_account or has_posts:
            status = CollectionStatus.PARTIAL_LIVE_SUCCESS
            investigation_status = InvestigationStatus.PARTIAL_LIVE_SUCCESS
            error_code = collection.error_code or (
                "missing_datasets" if requested_datasets and not datasets_complete
                else "partial_collection"
            )
            if requested_datasets and not datasets_complete:
                names = ", ".join(f"{item.dataset}={item.status}" for item in missing_datasets)
                error_message = (
                    "Only part of the requested live datasets was collected. "
                    f"Missing or incomplete datasets: {names or 'requested dataset absent'}. "
                    f"Retained {counts['posts']} distinct posts and "
                    f"{counts['evidence']} responses. See source and pagination limitations."
                )
            else:
                error_message = (
                    "Only part of the required live dataset was collected. "
                    f"Retained {counts['posts']} distinct posts and "
                    f"{counts['evidence']} responses. See source and pagination limitations."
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
                *([] if importing else provider.capabilities().limitations),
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
                "datasets": [item.model_dump(mode="json") for item in collection.datasets],
                "limitations": limitations,
            }
        )
        self.repo.save_collection_run(run, conn=conn)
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
            notes=investigation.notes, conn=conn,
        )
        return investigation, run

    def _persist_collection(
        self, investigation: Investigation, provider: XProvider, collection: ProviderCollection,
        run_id: str, conn: sqlite3.Connection, rollback: ExitStack, *, importing=False,
    ) -> dict[str, int]:
        inv_id = investigation.investigation_id
        self._complete_dataset_summaries(investigation, collection)
        profile_raw = collection.profile_raw
        account = collection.account.model_copy(deep=True)
        if account.protected:
            raise ProviderAccessBlocked("Protected accounts are outside scope.")
        if (collection.provider != provider.provider_id or
                (account.username or "").casefold() != investigation.target_username.casefold()):
            raise ProviderMalformedResponse("Profile identity mismatch")
        account_node = account_node_id(account.account_id, account.username)
        for previous in self.repo.list_accounts(inv_id):
            if previous.account_id and account.account_id and previous.account_id != account.account_id:
                raise ProviderMalformedResponse("Account ID changed across runs")

        pages = list(collection.pages)
        if not pages and collection.posts_raw is not None:
            pages.append(PostsFetch(raw=collection.posts_raw, posts=collection.posts,
                                    next_cursor=collection.next_cursor, partial=collection.partial))
        if collection.posts and not pages:
            raise ProviderMalformedResponse("Posts without source pages")
        responses = [profile_raw, *(p.raw for p in pages)]
        if len({raw.capture_id for raw in responses}) != len(responses):
            raise ProviderMalformedResponse("A response cannot be reused as an extra page")
        for index, raw in enumerate(responses):
            if not isinstance(raw, RawResponse) or not (raw.source_url or raw.endpoint):
                raise ProviderMalformedResponse("Missing source attribution")
            failed = index and pages[index - 1].error_code and not pages[index - 1].posts
            if not failed and (not raw.body or (raw.http_status is not None and
                                               not 200 <= raw.http_status < 300)):
                raise ProviderMalformedResponse("Invalid source response")
            if raw.serialization:
                collection.partial = True
                collection.limitations.append("Parsed serialization only. Original bytes unavailable.")
        if not pages:
            collection.partial = True
            collection.stop_reason = collection.stop_reason or "profile_only"
        profile = PageTrace(run_id=run_id, index=0)
        account.provider = provider.provider_id
        account.evidence_id = response_id(inv_id, profile.page_id)
        account.source_url = account.source_url or profile_raw.source_url
        account.collected_at = profile_raw.fetched_at
        for affiliation in account.affiliations:
            affiliation.evidence_ids = [account.evidence_id]
            affiliation.source_url = affiliation.source_url or account.source_url

        # Organizations come only from explicit affiliations or provider-declared records.
        organizations_by_id: dict[str, Organization] = {
            org.organization_id: org for org in materialize_organizations([account])
        }
        for org in collection.organizations:
            existing = organizations_by_id.get(org.organization_id)
            if existing is None:
                merged = org.model_copy(
                    update={
                        "evidence_ids": [account.evidence_id],
                        "source_urls": unique_strings(org.source_urls) or unique_strings([account.source_url]),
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
                        "evidence_ids": [account.evidence_id],
                        "source_urls": unique_strings([*existing.source_urls, *org.source_urls]),
                        "verification_status": status_value,
                    }
                )

        organizations = list(organizations_by_id.values())
        # Preserve each observation. The earliest occurrence supplies the canonical row.
        distinct: dict[str, Post] = {}
        traces = [profile]
        observations = [[]]
        expected = None
        seen = set()
        independent_last = {}
        for index, page in enumerate(pages, 1):
            independent = provider.provider_id == "twscrape" and page.dataset in {"replies", "from_target"}
            if independent:
                previous = independent_last.get(page.dataset)
                if previous is None:
                    expected = None
                    seen = set()
                else:
                    if not expected:
                        raise ProviderMalformedResponse("Missing next cursor")
                    previous.stop_reason = None
                if page.request_cursor != expected:
                    raise ProviderMalformedResponse("Invalid independent timeline sample")
            elif page.request_cursor != expected or (index > 1 and not expected):
                raise ProviderMalformedResponse("Discontinuous response sequence")
            token = page.request_cursor if page.error_code == "cursor_stalled" else page.next_cursor
            if token and token in seen:
                page.error_code = page.error_code or "cursor_cycle"
            if page.error_code and index < len(pages):
                raise ProviderMalformedResponse("Response after terminal page error")
            if token:
                seen.add(token)
            expected = token
            trace = PageTrace(
                run_id=run_id, index=index, cursor_in_sha256=cursor_hash(page.request_cursor),
                cursor_out_sha256=cursor_hash(token), source_cursor_sha256=cursor_hash(page.source_cursor),
                error_code=page.error_code,
                available_count=(page.available_count if page.available_count is not None
                                 else None if page.error_code else len(page.posts)),
            )
            if independent:
                trace.dataset = page.dataset
                independent_last[page.dataset] = trace
                trace.stop_reason = "sample_only"
            traces.append(trace)
            observed = []
            observations.append(observed)
            if page.error_code:
                collection.partial = True
                collection.error_code = page.error_code
            for post in page.posts:
                if not post.post_id.strip():
                    raise ProviderMalformedResponse("Post ID missing")
                if post.post_id not in distinct and len(distinct) >= investigation.requested_limit:
                    continue
                first = distinct.get(post.post_id)
                if first is not None:
                    author_conflict = (first.author_account_id and post.author_account_id
                                       and first.author_account_id != post.author_account_id)
                    time_conflict = (first.created_at and post.created_at
                                     and first.created_at != post.created_at)
                    if author_conflict or time_conflict:
                        collection.partial = True
                        collection.limitations.append(
                            "Conflicting author or publication time for a repeated post. "
                            "Only the first observation was attributed."
                        )
                        continue
                if post.post_id in trace.post_ids:
                    continue
                trace.post_ids.append(post.post_id)
                item = enrich_post(post).model_copy(deep=True)
                item.provider = provider.provider_id
                item.collected_at = page.raw.fetched_at
                item.evidence_id = response_id(inv_id, trace.page_id)
                item.source_url = post.source_url or post.canonical_url or page.raw.source_url
                for media in item.media:
                    media.evidence_id = item.evidence_id
                    media.source_url = media.source_url or item.source_url
                distinct.setdefault(item.post_id, item)
                observed.append(item)
        posts = list(distinct.values())
        # Preserve the captured page and each actual author. A timeline can also
        # contain context from other accounts, which cannot prove target activity.
        if not importing and any(not matches_profile_author(account, post) for post in posts):
            collection.partial = True
            collection.error_code = collection.error_code or "post_author_unconfirmed"
            collection.limitations.append(
                "Some retained posts have missing or conflicting outer-author identifiers. "
                "The timeline cannot be attributed in full to the target profile."
            )
        if pages and ((pages[-1].partial and not expected)
                      or (expected and len(posts) < investigation.requested_limit)):
            collection.partial = True
        if collection.error_code or collection.stop_reason in {"page_error", "page_limit", "cursor_cycle"}:
            collection.partial = True
        next(t for t in reversed(traces) if not t.dataset).stop_reason = collection.stop_reason or (
            "incomplete_page" if collection.partial else "requested_limit" if expected else "exhausted"
        )
        interactions = derive_interactions([account], posts)
        by_ref = {edge.support_ref(): edge for edge in interactions}
        records = []
        # Resolve only captures from this invocation. Bind the complete normalized
        # dataset manifest to the profile evidence before writing any files.
        manifest = None
        if collection.datasets:
            sources = [*responses, *(p.raw for p in collection.dataset_pages)]
            ids = {raw.capture_id: response_id(inv_id, f"{run_id}:{index}")
                   for index, raw in enumerate(sources)}
            for dataset in collection.datasets:
                for item in dataset.items:
                    captures = item.pop("captures", [])
                    if not captures or any(ref not in ids for ref in captures):
                        raise ProviderMalformedResponse("Dataset has no same-run evidence")
                    item["evidence_ids"] = [ids[ref] for ref in captures]
            manifest = sha256_bytes(canonical_json_bytes(
                [d.model_dump(mode="json") for d in collection.datasets]
            ))
        for raw, trace, items in zip(responses, traces, observations, strict=True):
            eid = response_id(inv_id, trace.page_id)
            refs = ([account_node, *(organization_node_id(org.organization_id) for org in organizations)]
                    if trace.index == 0 else [post_node_id(key) for key in trace.post_ids])
            refs.extend(media_node_id(m.media_key) for item in items for m in item.media)
            missing = (account.missing_fields if trace.index == 0 else
                       unique_strings(field for item in items for field in item.missing_fields))
            edge_sources = {}
            for edge in derive_interactions([account], items):
                if eid not in edge.evidence_ids:
                    continue
                ref = edge.support_ref()
                trace.edge_refs.append(ref)
                edge_sources[ref] = edge.source_urls
                refs.extend([edge.source_entity, edge.target_entity])
                # A duplicate ID alone never corroborates a different relationship or event time.
                if ref in by_ref:
                    primary = by_ref[ref]
                    primary.evidence_ids = unique_strings([*primary.evidence_ids, eid])
                    primary.source_urls = unique_strings([*primary.source_urls, *edge.source_urls])
            hashes = ({account_node: normalized_digest(account)} if trace.index == 0 else
                      {post_node_id(item.post_id): normalized_digest(item) for item in items})
            record = self.evidence.record_response(
                investigation_id=inv_id, provider=provider.provider_id, raw=raw, page=trace,
                persist=False, entity_refs=unique_strings(refs), missing_fields=missing,
                normalized_hashes=hashes, edge_sources=edge_sources,
                dataset_digest=manifest if trace.index == 0 else None,
            )
            rollback.callback(self.evidence.resolve_path(record).unlink, missing_ok=True)
            if not self.evidence.verify(record).valid:
                raise EvidenceIntegrityError("Response verification failed")
            records.append(record)
        records.extend(self._record_dataset_pages(
            investigation, provider, collection, run_id, rollback, start_index=len(traces)
        ))
        findings = analyze_exposure(inv_id, [account], posts, organizations)

        for record in records:
            self.repo.save_evidence(record, conn=conn)
        # Refresh observable relationships when a retained source changes.
        for post in posts:
            conn.execute("DELETE FROM interactions WHERE investigation_id=? AND source_post_id=?",
                         (inv_id, post.post_id))
        conn.execute("DELETE FROM interactions WHERE investigation_id=? AND source_entity=? "
                     "AND source_post_id IS NULL AND relationship_type IN ('verified_affiliation','declared_organization','mentions')",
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
                "evidence": len(records)}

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
        return " | ".join(parts) or "No permitted live provider is available."

    def _default_provider_label(self) -> str:
        providers = self.router.providers()
        if providers:
            return providers[0].provider_id
        return "none"

    @staticmethod
    def _uncollected(investigation, code, status):
        return [
            DatasetSummary(dataset=name, requested_limit=n, error_code=code,
                           status=status if name == "profile" else "unavailable").model_dump(mode="json")
            for name, n in investigation.dataset_limits.items()
        ]

    def _finish_blocked(
        self, investigation: Investigation, run: CollectionRun, provider_label: str, message: str
    ) -> InvestigationOutcome:
        finished = utc_now()
        run = run.model_copy(
            update={
                "provider": provider_label,
                "status": CollectionStatus.BLOCKED,
                "error_code": "access_blocked",
                "datasets": self._uncollected(investigation, "access_blocked", "unavailable"),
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
                "datasets": self._uncollected(investigation, "internal_error", "failed"),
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
