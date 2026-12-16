"""SHA-256 hashing helpers for evidence integrity."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: str | Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def canonical_json_bytes(value: Any) -> bytes:
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")


def evidence_id_for(investigation_id: str, source_url: str, content_sha256: str) -> str:
    """Deterministic evidence ID: deduplicates identical raw payloads per investigation."""

    seed = f"{investigation_id}\n{source_url}\n{content_sha256}".encode("utf-8")
    return "ev_" + hashlib.sha256(seed).hexdigest()[:16]


def cursor_hash(cursor: str | None) -> str | None:
    return sha256_bytes(cursor.encode("utf-8")) if cursor else None


def response_id(investigation_id: str, page_id: str) -> str:
    """Two occurrences of identical bytes are distinct evidence."""
    return "ev_" + sha256_bytes(canonical_json_bytes([investigation_id, page_id]))[:32]


def normalized_digest(entity: Any) -> str:
    """Bind an account or post including its embedded entities to its page.

    SQLite returns media by key, independently of source array order. The
    original bytes retain source ordering and have their own digest.
    """
    fields = entity.model_dump(mode="json")
    if "media" in fields:
        fields["media"].sort(key=lambda item: item["media_key"])
    # Version 1 predates nested references. Preserve its exact direct-reference
    # encoding, while binding the intermediate post ID whenever present.
    for ref in fields.get("references", []):
        if ref.get("via_post_id") is None:
            ref.pop("via_post_id", None)
    return sha256_bytes(canonical_json_bytes(fields))
