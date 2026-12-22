"""Durable per-operation checkpoints for bounded twscrape collections.

Raw provider bytes are stored beside the checkpoint state in SQLite inside the
same short transaction as the operation record. Resume verifies every stored
SHA-256 before replaying a completed operation, so completed network calls are
not repeated and source bytes are never lost or replaced. Pagination cursors
are recorded only as SHA-256 fingerprints when an actual cursor is returned by
the provider; no cursor token is ever invented or replayed for twscrape's
single-page bounded operations.
"""

from __future__ import annotations

import json
import uuid
from datetime import datetime
from typing import Any, Literal, Optional

from pydantic import Field

from ..evidence.hashing import sha256_bytes
from ..models.entities import TFModel, utc_now
from ..providers.base import RawResponse

RESUMABLE_STATUSES = ("active", "resumable")


class CheckpointError(RuntimeError):
    """Base error for invalid or conflicting checkpoint state."""


class CheckpointCorruption(CheckpointError):
    """Stored checkpoint bytes or metadata are inconsistent or tampered."""


class CheckpointConflict(CheckpointError):
    """An operation already exists in the checkpoint with different content."""


class CheckpointNotFound(CheckpointError):
    """No checkpoint exists for the requested identifier."""


class CheckpointOperation(TFModel):
    key: str = Field(min_length=1)
    sequence: int = Field(ge=0)
    status: Literal["completed", "terminal", "skipped"]
    dataset: Optional[str] = None
    error_code: Optional[str] = None
    stop_reason: Optional[str] = None
    response_sha256: Optional[str] = None
    response_capture_id: Optional[str] = None
    source_url: Optional[str] = None
    endpoint: Optional[str] = None
    fetched_at: Optional[datetime] = None
    available_count: Optional[int] = Field(default=None, ge=0)
    item_count: Optional[int] = Field(default=None, ge=0)
    returned_count: Optional[int] = Field(default=None, ge=0)
    pagination_mode: str = "one_page_per_operation"
    cursor_in_sha256: Optional[str] = None
    cursor_out_sha256: Optional[str] = None


class CheckpointState(TFModel):
    schema_version: int = 1
    checkpoint_id: str
    investigation_id: str
    run_id: Optional[str] = None
    finalized_run_id: Optional[str] = None
    provider: str
    target_username: str
    target_account_id: Optional[str] = None
    requested_limit: int = Field(ge=1)
    max_requests: int = Field(ge=1)
    fingerprint: str
    context: dict[str, Any] = Field(default_factory=dict)
    status: Literal["active", "resumable", "completed", "exhausted"] = "active"
    requests_used: int = Field(default=0, ge=0)
    operations: list[CheckpointOperation] = Field(default_factory=list)
    stop_reason: Optional[str] = None
    issues: dict[str, str] = Field(default_factory=dict)
    dataset_counts: dict[str, int] = Field(default_factory=dict)
    returned_counts: dict[str, int] = Field(default_factory=dict)
    rate_limit_reset: Optional[str] = None
    pending_operation: Optional[str] = None
    last_error: Optional[str] = None
    previous_stop_reason: Optional[str] = None
    resume_count: int = Field(default=0, ge=0)
    raw_retained: bool = True
    created_at: datetime = Field(default_factory=utc_now)
    updated_at: datetime = Field(default_factory=utc_now)


def _raw_response_payload(raw: RawResponse) -> str:
    return json.dumps(
        {
            "source_url": raw.source_url,
            "endpoint": raw.endpoint,
            "fetched_at": raw.fetched_at.isoformat(),
            "content_type": raw.content_type,
            "http_status": raw.http_status,
            "request_metadata": raw.request_metadata,
            "entity_refs": raw.entity_refs,
            "representation": raw.representation,
            "serialization": raw.serialization,
            "capture_id": raw.capture_id,
        },
        ensure_ascii=False,
        sort_keys=True,
        default=str,
    )


def _apply_progress(update: dict[str, Any], progress: Optional[dict[str, Any]]) -> None:
    if not progress:
        return
    if "issues" in progress and isinstance(progress["issues"], dict):
        update["issues"] = {str(k): str(v) for k, v in progress["issues"].items()}
    if "dataset_counts" in progress and isinstance(progress["dataset_counts"], dict):
        update["dataset_counts"] = {
            str(k): max(0, int(v)) for k, v in progress["dataset_counts"].items()
        }
    if "returned_counts" in progress and isinstance(progress["returned_counts"], dict):
        update["returned_counts"] = {
            str(k): max(0, int(v)) for k, v in progress["returned_counts"].items()
        }
    if "stop_reason" in progress:
        update["stop_reason"] = progress["stop_reason"]
    if "rate_limit_reset" in progress:
        update["rate_limit_reset"] = progress["rate_limit_reset"]


class CheckpointJournal:
    """Repository-backed operation journal used by the twscrape collector."""

    def __init__(self, repo: Any, state: CheckpointState) -> None:
        self.repo = repo
        self.state = state
        self._operations = {op.key: op for op in state.operations}

    # -- construction / loading ----------------------------------------
    @classmethod
    def create(
        cls,
        repo: Any,
        *,
        investigation_id: str,
        run_id: Optional[str],
        provider: str,
        target_username: str,
        requested_limit: int,
        max_requests: int,
        fingerprint: str,
        context: dict[str, Any],
    ) -> "CheckpointJournal":
        now = utc_now()
        state = CheckpointState(
            checkpoint_id=f"cp_{uuid.uuid4().hex[:20]}",
            investigation_id=investigation_id,
            run_id=run_id,
            provider=provider,
            target_username=target_username.casefold().lstrip("@"),
            requested_limit=requested_limit,
            max_requests=max_requests,
            fingerprint=fingerprint,
            context=context,
            status="active",
            created_at=now,
            updated_at=now,
        )
        journal = cls(repo, state)
        journal._save(create=True)
        return journal

    @classmethod
    def load(cls, repo: Any, checkpoint_id: str) -> "CheckpointJournal":
        row = repo.get_checkpoint_row(checkpoint_id)
        if row is None:
            raise CheckpointNotFound(f"Checkpoint {checkpoint_id} not found")
        try:
            state = CheckpointState.model_validate_json(row["state_json"])
        except (ValueError, TypeError) as exc:
            raise CheckpointCorruption("Stored checkpoint state is not valid JSON") from exc
        if (
            state.checkpoint_id != row["checkpoint_id"]
            or state.investigation_id != row["investigation_id"]
            or state.provider != row["provider"]
            or state.target_username != str(row["target_username"]).casefold().lstrip("@")
            or state.fingerprint != row["fingerprint"]
            or state.status != row["status"]
            or (state.run_id or None) != (row["run_id"] or None)
        ):
            raise CheckpointCorruption("Checkpoint columns disagree with stored state")
        return cls(repo, state)

    @property
    def checkpoint_id(self) -> str:
        return self.state.checkpoint_id

    @property
    def operations(self) -> list[CheckpointOperation]:
        return list(self.state.operations)

    def get_operation(self, key: str) -> Optional[CheckpointOperation]:
        return self._operations.get(key)

    # -- persistence helpers -------------------------------------------
    def _save(self, *, create: bool = False, conn: Any = None) -> None:
        self.state.updated_at = utc_now()
        serialized = self.state.model_dump_json()
        kwargs = {
            "checkpoint_id": self.state.checkpoint_id,
            "investigation_id": self.state.investigation_id,
            "run_id": self.state.run_id,
            "provider": self.state.provider,
            "target_username": self.state.target_username,
            "fingerprint": self.state.fingerprint,
            "status": self.state.status,
            "state_json": serialized,
            "created_at": self.state.created_at.isoformat(),
            "updated_at": self.state.updated_at.isoformat(),
        }
        if create:
            self.repo.insert_checkpoint_row(**kwargs, conn=conn)
        else:
            self.repo.update_checkpoint_row(**kwargs, conn=conn)

    def _replace_state(self, new_state: CheckpointState, *, conn: Any = None,
                       save: bool = True) -> None:
        if save:
            new_state.updated_at = utc_now()
            if conn is not None:
                self._save_state_with_conn(new_state, conn)
            else:
                with self.repo.transaction() as c:
                    self._save_state_with_conn(new_state, c)
        self.state = new_state
        self._operations = {op.key: op for op in new_state.operations}

    def _save_state_with_conn(self, state: CheckpointState, conn: Any) -> None:
        self.repo.update_checkpoint_row(
            checkpoint_id=state.checkpoint_id,
            investigation_id=state.investigation_id,
            run_id=state.run_id,
            provider=state.provider,
            target_username=state.target_username,
            fingerprint=state.fingerprint,
            status=state.status,
            state_json=state.model_dump_json(),
            created_at=state.created_at.isoformat(),
            updated_at=state.updated_at.isoformat(),
            conn=conn,
        )

    # -- raw response access -------------------------------------------
    def _response_row(self, key: str) -> dict[str, Any]:
        row = self.repo.get_checkpoint_response_row(self.state.checkpoint_id, key)
        if row is None:
            raise CheckpointCorruption(f"Missing stored response for operation {key}")
        return row

    def load_raw(self, key: str) -> RawResponse:
        operation = self.get_operation(key)
        if operation is None or operation.status != "completed" or not operation.response_sha256:
            raise CheckpointCorruption(f"Operation {key} has no completed response")
        if not self.state.raw_retained:
            raise CheckpointCorruption("Stored raw responses were pruned after finalization")
        row = self._response_row(key)
        try:
            body = bytes(row["raw_body"])
        except (TypeError, ValueError) as exc:
            raise CheckpointCorruption(f"Stored response body for {key} is unreadable") from exc
        if (
            row["raw_sha256"] != operation.response_sha256
            or int(row["byte_size"]) != len(body)
            or sha256_bytes(body) != operation.response_sha256
        ):
            raise CheckpointCorruption(f"Stored response hash mismatch for operation {key}")
        try:
            meta = json.loads(row["response_json"])
        except (TypeError, ValueError) as exc:
            raise CheckpointCorruption(f"Stored response metadata for {key} is invalid") from exc
        if not isinstance(meta, dict):
            raise CheckpointCorruption(f"Stored response metadata for {key} is invalid")
        try:
            raw = RawResponse(
                source_url=str(meta["source_url"]),
                endpoint=str(meta["endpoint"]),
                body=body,
                fetched_at=datetime.fromisoformat(str(meta["fetched_at"])),
                content_type=meta.get("content_type"),
                http_status=meta.get("http_status"),
                request_metadata=dict(meta.get("request_metadata") or {}),
                entity_refs=list(meta.get("entity_refs") or []),
                representation=meta.get("representation") or "original_bytes",
                serialization=meta.get("serialization"),
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise CheckpointCorruption(f"Stored response metadata for {key} is invalid") from exc
        capture_id = meta.get("capture_id") or operation.response_capture_id
        if not capture_id or (
            operation.response_capture_id and capture_id != operation.response_capture_id
        ):
            raise CheckpointCorruption(f"Stored response capture identity mismatch for {key}")
        raw.capture_id = str(capture_id)
        if (
            (operation.source_url and raw.source_url != operation.source_url)
            or (operation.endpoint and raw.endpoint != operation.endpoint)
            or (operation.fetched_at and raw.fetched_at != operation.fetched_at)
        ):
            raise CheckpointCorruption(f"Stored response attribution mismatch for {key}")
        return raw

    def verify_integrity(self) -> None:
        """Validate state consistency and every stored raw response hash."""
        if self.state.schema_version != 1:
            raise CheckpointCorruption("Unsupported checkpoint schema version")
        if self.state.requests_used > self.state.max_requests:
            raise CheckpointCorruption("Checkpoint request count exceeds its limit")
        seen: set[str] = set()
        completed = 0
        for index, operation in enumerate(self.state.operations):
            if operation.key in seen or operation.sequence != index:
                raise CheckpointCorruption("Checkpoint operation sequence is inconsistent")
            seen.add(operation.key)
            if operation.status == "completed":
                completed += 1
                if not operation.response_sha256:
                    raise CheckpointCorruption("Completed operation is missing a response hash")
                if not self.state.raw_retained:
                    continue
                raw = self.load_raw(operation.key)
                if operation.response_capture_id and raw.capture_id != operation.response_capture_id:
                    raise CheckpointCorruption("Stored response capture identity mismatch")
            elif operation.response_sha256 is not None:
                raise CheckpointCorruption("Non-completed operation unexpectedly claims a response")
        stored = self.repo.list_checkpoint_response_meta(self.state.checkpoint_id)
        if not self.state.raw_retained:
            if stored:
                raise CheckpointCorruption("Raw response rows remain after finalization pruning")
        else:
            if len(stored) != completed:
                raise CheckpointCorruption("Stored raw response count disagrees with checkpoint state")
            by_key = {operation.key: operation for operation in self.state.operations}
            for row in stored:
                operation = by_key.get(row["operation"])
                if (
                    operation is None
                    or operation.status != "completed"
                    or row["raw_sha256"] != operation.response_sha256
                ):
                    raise CheckpointCorruption("Stored raw response metadata disagrees with its operation")
        if any(op.key == "profile" and op.status == "completed" for op in self.state.operations):
            if not self.state.target_account_id:
                raise CheckpointCorruption("Completed profile checkpoint is missing target identity")

    # -- journal operations --------------------------------------------
    def reserve_request(self, key: str) -> None:
        """Count a network attempt before it is sent so budgets cannot reset."""
        if self.state.requests_used >= self.state.max_requests:
            raise CheckpointConflict("Request budget exhausted in checkpoint")
        update = {
            "requests_used": self.state.requests_used + 1,
            "pending_operation": key,
        }
        self._replace_state(self.state.model_copy(update=update), save=True)

    def record_operation(
        self,
        key: str,
        *,
        status: str = "completed",
        dataset: Optional[str] = None,
        raw: Optional[RawResponse] = None,
        error_code: Optional[str] = None,
        stop_reason: Optional[str] = None,
        progress: Optional[dict[str, Any]] = None,
        target_account_id: Optional[str] = None,
        available_count: Optional[int] = None,
        item_count: Optional[int] = None,
        returned_count: Optional[int] = None,
        cursor_in_sha256: Optional[str] = None,
        cursor_out_sha256: Optional[str] = None,
    ) -> CheckpointOperation:
        existing = self.get_operation(key)
        if existing is not None:
            same = (
                existing.status == status
                and existing.error_code == error_code
                and existing.dataset == dataset
                and (
                    (raw is not None and existing.response_sha256 == sha256_bytes(bytes(raw.body)))
                    or (raw is None and existing.response_sha256 is None)
                )
            )
            if same:
                return existing
            raise CheckpointConflict(f"Checkpoint operation {key} already exists with different data")
        if status == "completed":
            if raw is None:
                raise CheckpointConflict("Completed checkpoint operation requires raw bytes")
        elif raw is not None:
            raise CheckpointConflict("Only completed checkpoint operations may carry raw bytes")
        raw_sha = sha256_bytes(bytes(raw.body)) if raw is not None else None
        operation = CheckpointOperation(
            key=key,
            sequence=len(self.state.operations),
            status=status,
            dataset=dataset,
            error_code=error_code,
            stop_reason=stop_reason,
            response_sha256=raw_sha,
            response_capture_id=raw.capture_id if raw is not None else None,
            source_url=raw.source_url if raw is not None else None,
            endpoint=raw.endpoint if raw is not None else None,
            fetched_at=raw.fetched_at if raw is not None else None,
            available_count=available_count,
            item_count=item_count,
            returned_count=returned_count,
            cursor_in_sha256=cursor_in_sha256,
            cursor_out_sha256=cursor_out_sha256,
        )
        update: dict[str, Any] = {
            "operations": [*self.state.operations, operation],
            "pending_operation": None,
        }
        if target_account_id:
            if self.state.target_account_id and self.state.target_account_id != target_account_id:
                raise CheckpointConflict("Checkpoint target identity changed")
            update["target_account_id"] = target_account_id
        _apply_progress(update, progress)
        new_state = self.state.model_copy(update=update)
        new_state.updated_at = utc_now()
        try:
            with self.repo.transaction() as conn:
                if raw is not None:
                    self.repo.put_checkpoint_response_row(
                        checkpoint_id=self.state.checkpoint_id,
                        operation=key,
                        raw_sha256=raw_sha,
                        byte_size=len(raw.body),
                        raw_body=bytes(raw.body),
                        response_json=_raw_response_payload(raw),
                        created_at=utc_now().isoformat(),
                        conn=conn,
                    )
                self._save_state_with_conn(new_state, conn)
        except ValueError as exc:
            raise CheckpointConflict(str(exc)) from exc
        self.state = new_state
        self._operations = {op.key: op for op in new_state.operations}
        return operation

    def record_stop(
        self,
        stop_reason: str,
        *,
        error_code: Optional[str] = None,
        rate_limit_reset: Optional[str] = None,
        progress: Optional[dict[str, Any]] = None,
    ) -> None:
        update: dict[str, Any] = {
            "stop_reason": stop_reason,
            "pending_operation": None,
        }
        if error_code is not None:
            update["last_error"] = error_code
        if rate_limit_reset is not None:
            update["rate_limit_reset"] = rate_limit_reset
        _apply_progress(update, progress)
        new_state = self.state.model_copy(update=update)
        if (
            new_state.stop_reason == self.state.stop_reason
            and new_state.last_error == self.state.last_error
            and new_state.rate_limit_reset == self.state.rate_limit_reset
            and new_state.issues == self.state.issues
            and new_state.dataset_counts == self.state.dataset_counts
            and new_state.returned_counts == self.state.returned_counts
            and new_state.pending_operation is None
            and self.state.pending_operation is None
        ):
            return
        self._replace_state(new_state, save=True)

    def update_progress(self, progress: dict[str, Any]) -> None:
        update: dict[str, Any] = {}
        _apply_progress(update, progress)
        new_state = self.state.model_copy(update=update)
        if all(getattr(new_state, key) == getattr(self.state, key) for key in update):
            return
        self._replace_state(new_state, save=True)

    def begin_attempt(self, run_id: str) -> None:
        """Prepare the checkpoint for a new deliberate resume attempt."""
        if self.state.status not in RESUMABLE_STATUSES:
            raise CheckpointConflict(f"Checkpoint status {self.state.status} is not resumable")
        update: dict[str, Any] = {
            "run_id": run_id,
            "status": "active",
            "stop_reason": None,
            "rate_limit_reset": None,
            "pending_operation": None,
            "last_error": None,
            "resume_count": self.state.resume_count + 1,
        }
        if self.state.stop_reason:
            update["previous_stop_reason"] = self.state.stop_reason
        new_state = self.state.model_copy(update=update)
        with self.repo.transaction() as conn:
            self._replace_state(new_state, conn=conn, save=True)

    def finalize(
        self,
        status: str,
        *,
        run_id: str,
        error_code: Optional[str] = None,
        conn: Any = None,
    ) -> None:
        if status not in {"completed", "resumable", "exhausted"}:
            raise CheckpointConflict(f"Invalid final checkpoint status: {status}")
        update: dict[str, Any] = {
            "status": status,
            "finalized_run_id": run_id,
            "pending_operation": None,
        }
        if error_code is not None:
            update["last_error"] = error_code
        prune_raw = status in {"completed", "exhausted"}
        if prune_raw:
            update["raw_retained"] = False
        new_state = self.state.model_copy(update=update)
        if conn is not None:
            if prune_raw:
                self.repo.delete_checkpoint_responses(self.state.checkpoint_id, conn=conn)
            self._replace_state(new_state, conn=conn, save=True)
        else:
            with self.repo.transaction() as c:
                if prune_raw:
                    self.repo.delete_checkpoint_responses(self.state.checkpoint_id, conn=c)
                self._replace_state(new_state, conn=c, save=True)
