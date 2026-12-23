"""Shared offline direction policy, independent of the provider and importer stacks."""

from __future__ import annotations

import json
from pathlib import Path

NETWORK_DATASETS = ("followers", "following", "verified_followers")


class TwscrapeImportError(ValueError):
    """The artifact is malformed or its identity/provenance cannot be trusted."""


def load_network_authorization(path: str | Path | None) -> dict[str, dict[str, bool]]:
    """Load a scoped network authorization document (no network, no secrets).

    Expected shape: ``{"black1hp": {"followers": true, ...}}``.
    """

    if not path:
        return {}
    source = Path(path).expanduser().resolve()
    try:
        payload = json.loads(source.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise TwscrapeImportError(
            f"Network authorization file could not be read: {exc}"
        ) from exc
    if not isinstance(payload, dict):
        raise TwscrapeImportError("Network authorization must be a JSON object")
    normalized: dict[str, dict[str, bool]] = {}
    for username, scopes in payload.items():
        if not isinstance(username, str) or not username.strip():
            continue
        if not isinstance(scopes, dict):
            raise TwscrapeImportError("Network authorization scopes must be objects")
        clean: dict[str, bool] = {}
        for dataset, allowed in scopes.items():
            if dataset not in NETWORK_DATASETS:
                continue
            if not isinstance(allowed, bool):
                raise TwscrapeImportError(
                    f"Network authorization for {dataset} must be a boolean"
                )
            clean[dataset] = allowed
        if username.casefold() in normalized:
            raise TwscrapeImportError("Ambiguous target authorization")
        normalized[username.casefold()] = clean
    return normalized


def network_authorized(
    authorization: dict[str, dict[str, bool]] | None,
    username: str,
    dataset: str,
) -> bool:
    scopes = (authorization or {}).get((username or "").casefold(), {})
    return scopes.get(dataset) is True
