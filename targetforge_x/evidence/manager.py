"""Evidence storage, raw payload preservation and integrity verification."""

from __future__ import annotations

import re
from tempfile import NamedTemporaryFile
from pathlib import Path
from typing import Optional


from ..models import Account, EvidenceRecord, Post, VerificationStatus
from ..models.entities import PageTrace, TFModel
from ..providers.base import RawResponse
from ..storage.database import Repository
from .hashing import canonical_json_bytes, normalized_digest, response_id, sha256_bytes, sha256_file


class EvidenceIntegrityError(RuntimeError):
    """Stored evidence bytes do not match the evidence record."""


class EvidenceVerification(TFModel):
    evidence_id: str
    stored_path: str
    expected_sha256: str
    actual_sha256: Optional[str] = None
    expected_size: int
    actual_size: Optional[int] = None
    valid: bool
    reason: str
    metadata_valid: bool | None = None
    normalized_valid: bool | None = None
    normalized_records_checked: int = 0


def _extension_for(content_type: Optional[str]) -> str:
    if not content_type:
        return ".bin"
    lowered = content_type.lower()
    if "json" in lowered:
        return ".json"
    if "html" in lowered:
        return ".html"
    if "xml" in lowered:
        return ".xml"
    if lowered.startswith("text/"):
        return ".txt"
    return ".bin"


def metadata_digest(record: EvidenceRecord) -> str:
    data = record.model_dump(mode="json", exclude={"metadata_sha256"})
    # ``PageTrace.dataset`` was added for full-dataset collection. Older pages
    # have no dataset field; omit the None default so legacy metadata digests
    # remain byte-for-byte reproducible.
    page = data.get("page")
    if isinstance(page, dict) and page.get("dataset") is None:
        page.pop("dataset", None)
    return sha256_bytes(canonical_json_bytes(data))


def metadata_valid(record: EvidenceRecord) -> bool:
    if record.representation == "legacy_unknown":
        return record.page is None and record.metadata_sha256 is None
    if record.page and record.evidence_id != response_id(record.investigation_id, record.page.page_id):
        return False
    return record.metadata_sha256 == metadata_digest(record)


class EvidenceManager:
    """Writes raw provider bytes and verifies them against stored SHA-256 hashes."""

    def __init__(self, evidence_dir: str | Path, repository: Repository) -> None:
        self.evidence_dir = Path(evidence_dir).expanduser().resolve()
        self.evidence_dir.mkdir(parents=True, exist_ok=True)
        self.repo = repository

    def _safe_relative_path(self, investigation_id: str, evidence_id: str, extension: str) -> str:
        return f"{investigation_id}/{evidence_id}{extension}"

    def resolve_path(self, record: EvidenceRecord) -> Path:
        return self._checked_path(record.investigation_id, record.evidence_id, record.stored_path)

    def _checked_path(self, investigation_id: str, evidence_id: str, relative: str) -> Path:
        if not re.fullmatch(r"[A-Za-z0-9_-]+", investigation_id):
            raise EvidenceIntegrityError("Invalid investigation directory")
        root = self.evidence_dir / investigation_id
        path = self.evidence_dir / relative
        if (path.parent != root or path.stem != evidence_id or Path(relative).is_absolute()
                or root.is_symlink() or path.is_symlink() or path.resolve().parent != root):
            raise EvidenceIntegrityError("Invalid evidence path")
        return path

    def record_response(
        self,
        *,
        investigation_id: str,
        provider: str,
        raw: RawResponse,
        entity_refs: Optional[list[str]] = None,
        missing_fields: Optional[list[str]] = None,
        verification_status: VerificationStatus = VerificationStatus.OBSERVED,
        notes: Optional[list[str]] = None,
        endpoint: Optional[str] = None,
        page: PageTrace | None = None,
        normalized_hashes: dict[str, str] | None = None,
        dataset_digest: str | None = None,
        edge_sources: dict[str, list[str]] | None = None,
        persist: bool = True,
    ) -> EvidenceRecord:
        if not isinstance(raw.body, (bytes, bytearray)):
            raise TypeError("RawResponse.body must be bytes")
        body = bytes(raw.body)
        content_sha = sha256_bytes(body)
        evidence_id = response_id(investigation_id, page.page_id if page else raw.capture_id)
        existing = self.repo.get_evidence(investigation_id, evidence_id)
        if existing is not None:
            if page or existing.content_sha256 != content_sha:
                raise EvidenceIntegrityError("Duplicate response ordinal")
            if not self.verify(existing).valid:
                raise EvidenceIntegrityError("Retained evidence failed verification")
            return existing

        if not (raw.source_url or raw.endpoint):
            raise ValueError("A source URL or operation is required")
        if raw.serialization:
            verification_status = VerificationStatus.UNVERIFIED
            notes = [*(notes or []), "Only serialized parsed data retained. Original network bytes unavailable."]
        if page and page.error_code:
            verification_status = VerificationStatus.UNVERIFIED
        extension = _extension_for(raw.serialization or raw.content_type)
        rel_path = self._safe_relative_path(investigation_id, evidence_id, extension)
        target = self._checked_path(investigation_id, evidence_id, rel_path)
        target.parent.mkdir(parents=True, exist_ok=True)

        record = EvidenceRecord(
            evidence_id=evidence_id,
            investigation_id=investigation_id,
            provider=provider,
            source_url=raw.source_url,
            endpoint=endpoint or raw.endpoint,
            retrieved_at=raw.fetched_at,
            representation=raw.representation,
            serialization=raw.serialization,
            page=page,
            http_status=raw.http_status,
            content_type=raw.content_type,
            content_sha256=content_sha,
            byte_size=len(body),
            stored_path=rel_path,
            entity_refs=list(raw.entity_refs) if entity_refs is None else entity_refs,
            missing_fields=missing_fields or [],
            verification_status=verification_status,
            request_metadata={
                key: value for key, value in raw.request_metadata.items()
                if key in {
                    "parser", "limit", "kind", "page", "fixture", "test_only",
                    # Provider source-accounting metadata (never credentials):
                    "request_id", "attempts", "credits_charged", "credits_remaining",
                    "prerequisite_lookup", "aggregate_fallback", "dataset",
                    "follower_mode", "search_query", "search_sort_order",
                    # Offline aggregate-import provenance and restriction gating:
                    "restricted", "import_source", "import_source_sha256", "section",
                }
            },
            notes=notes or [],
        )
        if dataset_digest is not None:
            record.request_metadata["datasets_sha256_v1"] = dataset_digest
        if normalized_hashes is not None:
            # Only the collection service may supply these, never transport metadata.
            record.request_metadata["normalized_sha256_v1"] = normalized_hashes
        if edge_sources is not None:
            record.request_metadata["edge_sources_v1"] = edge_sources
        record.metadata_sha256 = metadata_digest(record)
        if target.exists():
            raise EvidenceIntegrityError("Refusing to overwrite an existing evidence file")
        with NamedTemporaryFile(dir=target.parent, delete=False) as tmp:
            tmp.write(body)
        Path(tmp.name).replace(target)
        if persist:
            try:
                self.repo.save_evidence(record)
            except Exception:
                target.unlink(missing_ok=True)
                raise
        return record

    def read_bytes(self, record: EvidenceRecord) -> bytes:
        data = self.resolve_path(record).read_bytes()
        if not metadata_valid(record) or len(data) != record.byte_size or sha256_bytes(data) != record.content_sha256:
            raise EvidenceIntegrityError("Evidence integrity check failed")
        return data

    def verify(self, record: EvidenceRecord) -> EvidenceVerification:
        try:
            path = self.resolve_path(record)
            actual_size = path.stat().st_size
            actual_sha = sha256_file(path)
        except (OSError, RuntimeError, ValueError):
            return EvidenceVerification(
                evidence_id=record.evidence_id,
                stored_path=record.stored_path,
                expected_sha256=record.content_sha256,
                actual_sha256=None,
                expected_size=record.byte_size,
                actual_size=None,
                valid=False,
                reason="Stored evidence file is missing, unreadable or outside its permitted path",
            )
        if not metadata_valid(record):
            return EvidenceVerification(
                evidence_id=record.evidence_id, stored_path=record.stored_path,
                expected_sha256=record.content_sha256, actual_sha256=actual_sha,
                expected_size=record.byte_size, actual_size=actual_size,
                valid=False, reason="Response metadata SHA-256 mismatch",
            )
        if actual_sha != record.content_sha256:
            return EvidenceVerification(
                evidence_id=record.evidence_id,
                stored_path=record.stored_path,
                expected_sha256=record.content_sha256,
                actual_sha256=actual_sha,
                expected_size=record.byte_size,
                actual_size=actual_size,
                valid=False,
                reason="SHA-256 mismatch",
            )
        if actual_size != record.byte_size:
            return EvidenceVerification(
                evidence_id=record.evidence_id,
                stored_path=record.stored_path,
                expected_sha256=record.content_sha256,
                actual_sha256=actual_sha,
                expected_size=record.byte_size,
                actual_size=actual_size,
                valid=False,
                reason="Byte size mismatch",
            )
        return EvidenceVerification(
            evidence_id=record.evidence_id,
            stored_path=record.stored_path,
            expected_sha256=record.content_sha256,
            actual_sha256=actual_sha,
            expected_size=record.byte_size,
            actual_size=actual_size,
            valid=True,
            reason="SHA-256 and byte size match",
        )

    def verify_retained(
        self, investigation_id: str, evidence: list[EvidenceRecord],
    ) -> tuple[list[Account], list[Post], list[EvidenceVerification]]:
        """Check the exact rows used for reporting against their originating pages."""
        from ..collection.normalizer import account_node_id, post_node_id

        try:
            accounts = self.repo.list_accounts(investigation_id)
        except (ValueError, TypeError, OverflowError):
            accounts = None
        try:
            posts = self.repo.list_posts(investigation_id)
        except (ValueError, TypeError, OverflowError):
            posts = None
        # Only one normalized row is retained per identity. A later duplicate
        # still has captured bytes and hashed metadata, but no second DB row.
        retained: dict[str, dict[str, str]] = {}
        keys = set()
        for item in [*(accounts or []), *(posts or [])]:
            key = (post_node_id(item.post_id) if isinstance(item, Post)
                   else account_node_id(item.account_id, item.username))
            if item.evidence_id and key:
                retained.setdefault(item.evidence_id, {})[key] = normalized_digest(item)
                keys.add(key)
        checks = []
        manifests = {
            run.run_id: sha256_bytes(canonical_json_bytes(run.datasets))
            for run in self.repo.list_collection_runs(investigation_id)
        }
        for record in evidence:
            check = self.verify(record)
            checks.append(check)
            if record.representation != "legacy_unknown":
                check.metadata_valid = metadata_valid(record)
            if not check.valid:
                continue
            manifest = record.request_metadata.get("datasets_sha256_v1")
            if manifest is not None and (not record.page or manifests.get(record.page.run_id) != manifest):
                check.valid = check.normalized_valid = False
                check.reason = "Normalized dataset manifest SHA-256 mismatch"
                continue
            unreadable = record.page and (accounts is None if record.page.index == 0 else posts is None)
            expected = record.request_metadata.get("normalized_sha256_v1")
            actual = retained.get(record.evidence_id, {})
            if unreadable:
                check.valid = check.normalized_valid = False
                check.reason = "Normalized rows could not be decoded"
            elif expected is not None:
                check.normalized_records_checked = len(actual)
                if (not isinstance(expected, dict) or not expected.keys() <= keys
                        or any(expected.get(key) != digest for key, digest in actual.items())):
                    check.valid = check.normalized_valid = False
                    check.reason = "Missing normalized row or normalized SHA-256 mismatch"
                elif actual:
                    check.normalized_valid = True
                    check.reason = "Content, metadata and retained normalized SHA-256 hashes match"
        return accounts or [], posts or [], checks

    def verify_all(self, investigation_id: str) -> list[EvidenceVerification]:
        return self.verify_retained(investigation_id, self.repo.list_evidence(investigation_id))[2]
