"""Evidence storage, raw payload preservation and integrity verification."""

from __future__ import annotations

import re
from tempfile import NamedTemporaryFile
from pathlib import Path
from typing import Optional


from ..models import EvidenceRecord, VerificationStatus, utc_now
from ..models.entities import TFModel
from ..providers.base import RawResponse
from ..storage.database import Repository
from .hashing import evidence_id_for, sha256_bytes, sha256_file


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
        persist: bool = True,
    ) -> EvidenceRecord:
        if not isinstance(raw.body, (bytes, bytearray)):
            raise TypeError("RawResponse.body must be bytes")
        body = bytes(raw.body)
        content_sha = sha256_bytes(body)
        evidence_id = evidence_id_for(investigation_id, raw.source_url, content_sha)
        existing = self.repo.get_evidence(investigation_id, evidence_id)
        if existing is not None:
            if not self.verify(existing).valid:
                raise EvidenceIntegrityError("Retained evidence failed verification")
            return existing

        extension = _extension_for(raw.content_type)
        rel_path = self._safe_relative_path(investigation_id, evidence_id, extension)
        target = self._checked_path(investigation_id, evidence_id, rel_path)
        target.parent.mkdir(parents=True, exist_ok=True)

        if target.exists():
            if sha256_file(target) != content_sha:
                raise EvidenceIntegrityError(
                    f"Existing evidence file {rel_path} does not match the new payload hash"
                )
        else:
            with NamedTemporaryFile(dir=target.parent, delete=False) as tmp:
                tmp.write(body)
            Path(tmp.name).replace(target)

        record = EvidenceRecord(
            evidence_id=evidence_id,
            investigation_id=investigation_id,
            provider=provider,
            source_url=raw.source_url,
            endpoint=endpoint or raw.endpoint,
            retrieved_at=raw.fetched_at or utc_now(),
            http_status=raw.http_status,
            content_type=raw.content_type,
            content_sha256=content_sha,
            byte_size=len(body),
            stored_path=rel_path,
            entity_refs=entity_refs or list(raw.entity_refs),
            missing_fields=missing_fields or [],
            verification_status=verification_status,
            request_metadata={
                key: value for key, value in raw.request_metadata.items()
                if key in {"parser", "limit", "kind", "page", "fixture", "test_only"}
            },
            notes=notes or [],
        )
        if persist:
            self.repo.save_evidence(record)
        return record

    def read_bytes(self, record: EvidenceRecord) -> bytes:
        data = self.resolve_path(record).read_bytes()
        if len(data) != record.byte_size or sha256_bytes(data) != record.content_sha256:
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

    def verify_all(self, investigation_id: str) -> list[EvidenceVerification]:
        return [self.verify(record) for record in self.repo.list_evidence(investigation_id)]
