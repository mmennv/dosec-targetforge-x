"""Versioned dataset JSON exports for dashboard download.

Every export carries explicit provenance, coverage, missing-data and
restriction handling. Restricted follow-direction details are never emitted
without the corresponding authorization; they are reported as restricted with
the original evidence retained server-side.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ..config import SCHEMA_VERSION

DATASET_EXPORT_NAMES = (
    "full_investigation",
    "profile",
    "posts",
    "replies",
    "mentions",
    "available_interactions",
    "authorized_followers",
    "authorized_following",
    "graph_nodes_edges",
    "analytics",
    "evidence_manifest",
)


def _frame(
    report: dict[str, Any],
    name: str,
    payload: Any,
    *,
    import_manifest: dict[str, Any] | None = None,
) -> dict[str, Any]:
    investigation = report.get("investigation", {})
    collection = report.get("collection", {})
    datasets = collection.get("datasets") or []
    restricted = sorted(
        item["dataset"] for item in datasets if item.get("status") == "restricted"
    )
    unavailable = [
        item for item in datasets if item.get("dataset") == "unavailable_references"
    ]
    return {
        "schema_version": "targetforge.dataset_export.v1",
        "targetforge_schema_version": SCHEMA_VERSION,
        "dataset": name,
        "investigation_id": investigation.get("investigation_id"),
        "target_username": report.get("scope", {}).get("target_username"),
        "report_status": report.get("report_status"),
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "provenance": {
            "provider": investigation.get("provider"),
            "data_policy": report.get("source_attribution", {}).get("data_policy"),
            "import": import_manifest.get("source") if import_manifest else None,
            "collected_at_utc": (
                import_manifest.get("collection", {}).get("collected_at_utc")
                if import_manifest
                else None
            ),
        },
        "coverage": report.get("coverage"),
        "restricted": restricted,
        "unavailable_references": [
            {
                "id": item.get("id"),
                "referenced_by": item.get("referenced_by"),
                "reason": item.get("reason"),
            }
            for dataset in unavailable
            for item in (dataset.get("items") or [])
        ],
        "missing_or_restricted": {
            "policy": (
                "Missing values are never converted to zero or fabricated. Restricted "
                "follow-direction details are withheld until an explicit scoped network "
                "review authorization covers them; the raw artifact remains retained."
            ),
            "restricted_datasets": restricted,
        },
        "data": payload,
    }


def build_dataset_exports(
    report: dict[str, Any],
    *,
    import_manifest: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Return dataset name -> export JSON structure (no files written)."""

    collection = report.get("collection", {})
    datasets = collection.get("datasets") or []
    by_name = {item.get("dataset"): item for item in datasets if isinstance(item, dict)}

    def authorized_items(name: str) -> list[dict[str, Any]]:
        dataset = by_name.get(name) or {}
        if dataset.get("status") == "restricted":
            return []
        return list(dataset.get("items") or [])

    posts = report.get("posts") or []
    replies = [
        {
            "post_id": post.get("post_id"),
            "author_account_id": post.get("author_account_id"),
            "author_username": post.get("author_username"),
            "in_reply_to_post_id": post.get("in_reply_to_post_id"),
            "created_at": post.get("created_at"),
            "text": post.get("text"),
            "evidence_id": post.get("evidence_id"),
        }
        for post in posts
        if post.get("in_reply_to_post_id")
    ]
    mentions = [
        {
            "post_id": post.get("post_id"),
            "author_account_id": post.get("author_account_id"),
            "author_username": post.get("author_username"),
            "mentions": post.get("mentions") or [],
            "created_at": post.get("created_at"),
            "evidence_id": post.get("evidence_id"),
        }
        for post in posts
        if (post.get("mentions") or [])
    ]
    return {
        "full_investigation": _frame(
            report, "full_investigation", report, import_manifest=import_manifest
        ),
        "profile": _frame(
            report,
            "profile",
            {
                "primary_account": report.get("primary_account"),
                "about": (by_name.get("about") or {}).get("items") or [],
                "accounts": report.get("accounts") or [],
                "organizations": report.get("organizations") or [],
            },
            import_manifest=import_manifest,
        ),
        "posts": _frame(
            report,
            "posts",
            {
                "count": len(posts),
                "posts": posts,
            },
            import_manifest=import_manifest,
        ),
        "replies": _frame(
            report,
            "replies",
            {
                "count": len(replies),
                "replies": replies,
                "dataset_items": (by_name.get("replies") or {}).get("items") or [],
            },
            import_manifest=import_manifest,
        ),
        "mentions": _frame(
            report,
            "mentions",
            {
                "count": len(mentions),
                "mentions": mentions,
                "dataset_items": (by_name.get("mentions") or {}).get("items") or [],
            },
            import_manifest=import_manifest,
        ),
        "available_interactions": _frame(
            report,
            "available_interactions",
            {
                "count": len(report.get("interactions") or []),
                "interactions": report.get("interactions") or [],
            },
            import_manifest=import_manifest,
        ),
        "authorized_followers": _frame(
            report,
            "authorized_followers",
            {
                "authorized": (by_name.get("followers") or {}).get("status")
                in {"completed", "partial", "collected", "empty"},
                "count": len(authorized_items("followers")),
                "followers": authorized_items("followers"),
            },
            import_manifest=import_manifest,
        ),
        "authorized_following": _frame(
            report,
            "authorized_following",
            {
                "authorized": (by_name.get("following") or {}).get("status")
                in {"completed", "partial", "collected", "empty"},
                "count": len(authorized_items("following")),
                "following": authorized_items("following"),
            },
            import_manifest=import_manifest,
        ),
        "graph_nodes_edges": _frame(
            report,
            "graph_nodes_edges",
            {
                "graph": report.get("graph"),
            },
            import_manifest=import_manifest,
        ),
        "analytics": _frame(
            report,
            "analytics",
            {
                "content": (report.get("analysis") or {}).get("content"),
                "exposure": (report.get("analysis") or {}).get("exposure"),
                "corrections": (report.get("analysis") or {}).get("corrections"),
                "activity_summary": (report.get("analysis") or {})
                .get("content", {})
                .get("activity_summary"),
                "findings": report.get("findings") or [],
                "coverage": report.get("coverage"),
            },
            import_manifest=import_manifest,
        ),
        "evidence_manifest": _frame(
            report,
            "evidence_manifest",
            {
                "integrity": report.get("evidence_integrity"),
                "evidence": report.get("evidence") or [],
                "import_manifest": import_manifest,
            },
            import_manifest=import_manifest,
        ),
    }


def write_dataset_exports(
    report: dict[str, Any],
    out_dir: str | Path,
    *,
    import_manifest: dict[str, Any] | None = None,
    names: tuple[str, ...] = DATASET_EXPORT_NAMES,
) -> dict[str, Path]:
    """Write dataset export JSON files into a directory and return their paths."""

    directory = Path(out_dir)
    directory.mkdir(parents=True, exist_ok=True)
    exports = build_dataset_exports(report, import_manifest=import_manifest)
    paths: dict[str, Path] = {}
    for name in names:
        if name not in exports:
            raise KeyError(name)
        target = directory / f"{name}.json"
        target.write_text(
            json.dumps(exports[name], indent=2, ensure_ascii=False), encoding="utf-8"
        )
        paths[name] = target
    return paths
