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
