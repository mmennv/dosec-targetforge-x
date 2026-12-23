"""Report exporters: JSON, CSV, ZIP evidence bundle and PDF."""

from __future__ import annotations

import csv
import io
import json
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from ..evidence.hashing import sha256_bytes
from ..evidence.manager import EvidenceIntegrityError, EvidenceManager
from ..models import EvidenceRecord
from .pdf import write_pdf

CSV_SPECS: dict[str, tuple[list[str], str]] = {
    "accounts.csv": (
        [
            "investigation_id", "account_id", "username", "display_name", "bio", "website", "location",
            "organization_references_json", "affiliations_json", "metrics_json", "verified",
            "verification_type", "profile_image_url", "banner_url", "blue_verified", "protected",
            "identity_verified", "pinned_post_ids_json", "bio_urls_json", "created_at", "source_url",
            "collected_at", "provider", "evidence_id", "missing_fields_json", "profile_entities_json",
            "source_response_json",
        ],
        "accounts",
    ),
    "posts.csv": (
        [
            "investigation_id", "post_id", "canonical_url", "author_account_id", "author_username",
            "text", "created_at", "collected_at", "published_at", "retrieved_at", "provider", "lang", "conversation_id",
            "hashtags_json", "urls_json", "domains_json", "mentions_json", "metrics_json",
            "in_reply_to_post_id", "quoted_post_id", "reposted_post_id",
            "possibly_sensitive", "is_quote", "is_retweet", "source_url",
            "text_source", "references_json", "evidence_id", "missing_fields_json",
            "source_response_json", "observed_in_json", "post_classification_json",
        ],
        "posts",
    ),
    "interactions.csv": (
        [
            "investigation_id", "interaction_id", "source_entity", "target_entity", "relationship_type",
            "category", "verification_status", "published_at", "observed_at", "retrieved_at", "verified_at", "source_published_at",
            "analyst_verified_at", "source_post_id", "target_post_id",
            "evidence_ids_json", "source_urls_json",
        ],
        "interactions",
    ),
    "organizations.csv": (
        [
            "investigation_id", "organization_id", "name", "domains_json", "account_ids_json",
            "verification_status", "evidence_ids_json", "source_urls_json",
        ],
        "organizations",
    ),
    "findings.csv": (
        [
            "investigation_id", "finding_id", "classification", "title", "description",
            "evidence_ids_json", "source_urls_json", "analyst_review_required", "verified_at", "recommendation",
            "limitations_json",
        ],
        "findings",
    ),
    "evidence.csv": (
        [
            "investigation_id", "evidence_id", "provider", "source_url", "endpoint", "retrieved_at",
            "http_status", "content_type", "content_sha256", "byte_size", "stored_path",
            "entity_refs_json", "missing_fields_json", "verification_status", "request_metadata_json",
            "notes_json", "page_json", "representation", "serialization", "metadata_sha256",
            "request_id", "credits_charged", "credits_remaining", "derived_credits_json",
        ],
        "evidence",
    ),
    "media.csv": (
        [
            "investigation_id", "post_id", "media_key", "media_type", "url", "preview_url", "width",
            "height", "alt_text", "source_url", "evidence_id", "duration_millis", "aspect_ratio_json",
            "source_status_id", "source_user_id", "variants_json", "source_response_json",
        ],
        "media",
    ),
}

GRAPH_NODE_COLUMNS = [
    "id", "type", "label", "observed", "collected", "placeholder", "evidence_ids_json",
    "source_urls_json", "properties_json",
]
GRAPH_EDGE_COLUMNS = [
    "id", "source", "target", "type", "category", "verification_status",
    "published_at", "observed_at", "retrieved_at", "verified_at", "source_published_at", "analyst_verified_at",
    "observed_interaction", "verified_affiliation", "evidence_ids_json", "source_urls_json",
    "properties_json",
]


def _json_text(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def _as_json_text(value: Any) -> str:
    if isinstance(value, str):
        return value
    return _json_text(value)


def _csv_text(fieldnames: list[str], rows: Iterable[dict[str, Any]]) -> str:
    buffer = io.StringIO(newline="")
    writer = csv.DictWriter(buffer, fieldnames=fieldnames, extrasaction="ignore")
    writer.writeheader()
    for row in rows:
        writer.writerow({
            key: "'" + value if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")) else value
            for key, value in row.items()
        })
    return buffer.getvalue()


def build_csv_files(report: dict[str, Any]) -> dict[str, str]:
    """Return CSV filename -> text for every export table (header-only when empty)."""

    investigation_id = report["investigation"]["investigation_id"]
    files: dict[str, str] = {}

    def dumped(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return [
            {**item, "investigation_id": investigation_id,
             "source_response_json": _json_text(item.get("source_response"))}
            for item in items
        ]

    accounts_rows = [
        {
            **row,
            "organization_references_json": _json_text(row.get("organization_references", [])),
            "affiliations_json": _json_text(row.get("affiliations", [])),
            "metrics_json": _json_text(row.get("metrics", {})),
            "pinned_post_ids_json": _json_text(row.get("pinned_post_ids", [])),
            "bio_urls_json": _json_text(row.get("bio_urls", [])),
            "profile_entities_json": _json_text(row.get("profile_entities", {})),
            "missing_fields_json": _json_text(row.get("missing_fields", [])),
        }
        for row in dumped(report.get("accounts", []))
    ]
    files["accounts.csv"] = _csv_text(CSV_SPECS["accounts.csv"][0], accounts_rows)

    posts_rows = [
        {
            **row,
            "observed_in_json": _json_text(row.get("observed_in", [])),
            "references_json": _json_text(row.get("references", [])),
            "hashtags_json": _json_text(row.get("hashtags", [])),
            "urls_json": _json_text(row.get("urls", [])),
            "domains_json": _json_text(row.get("domains", [])),
            "mentions_json": _json_text(row.get("mentions", [])),
            "metrics_json": _json_text(row.get("metrics", {})),
            "missing_fields_json": _json_text(row.get("missing_fields", [])),
            "post_classification_json": _json_text(row.get("post_classification")),
        }
        for row in dumped(report.get("posts", []))
    ]
    files["posts.csv"] = _csv_text(CSV_SPECS["posts.csv"][0], posts_rows)

    edge_category = {
        edge["id"]: edge.get("category", "observed_interaction")
        for edge in report.get("graph", {}).get("edges", [])
    }
    interactions_rows = []
    for row in dumped(report.get("interactions", [])):
        # Graph edge IDs are derived deterministically from the interaction ID.
        cat = edge_category.get(f"edge:{row['interaction_id']}", "observed_interaction")
        interactions_rows.append(
            {
                **row,
                "category": cat,
                "evidence_ids_json": _json_text(row.get("evidence_ids", [])),
                "source_urls_json": _json_text(row.get("source_urls", [])),
            }
        )
    files["interactions.csv"] = _csv_text(CSV_SPECS["interactions.csv"][0], interactions_rows)

    org_rows = [
        {
            **row,
            "domains_json": _json_text(row.get("domains", [])),
            "account_ids_json": _json_text(row.get("account_ids", [])),
            "evidence_ids_json": _json_text(row.get("evidence_ids", [])),
            "source_urls_json": _json_text(row.get("source_urls", [])),
        }
        for row in dumped(report.get("organizations", []))
    ]
    files["organizations.csv"] = _csv_text(CSV_SPECS["organizations.csv"][0], org_rows)

    finding_rows = [
        {
            **row,
            "evidence_ids_json": _json_text(row.get("evidence_ids", [])),
            "source_urls_json": _json_text(row.get("source_urls", [])),
            "limitations_json": _json_text(row.get("limitations", [])),
        }
        for row in dumped(report.get("findings", []))
    ]
    files["findings.csv"] = _csv_text(CSV_SPECS["findings.csv"][0], finding_rows)

    evidence_rows = []
    for row in dumped(report.get("evidence", [])):
        metadata = row.get("request_metadata") or {}
        derived = row.get("derived_credits") or {}
        evidence_rows.append(
            {
                **row,
                "entity_refs_json": _json_text(row.get("entity_refs", [])),
                "missing_fields_json": _json_text(row.get("missing_fields", [])),
                "request_metadata_json": _json_text(metadata),
                "notes_json": _json_text(row.get("notes", [])),
                "page_json": _json_text(row.get("page")),
                "request_id": metadata.get("request_id"),
                "credits_charged": metadata.get("credits_charged", derived.get("charged")),
                "credits_remaining": metadata.get("credits_remaining", derived.get("remaining")),
                "derived_credits_json": _json_text(row.get("derived_credits")),
            }
        )
    files["evidence.csv"] = _csv_text(CSV_SPECS["evidence.csv"][0], evidence_rows)

    media_rows = [
        {**row, "aspect_ratio_json": _json_text(row.get("aspect_ratio")),
         "variants_json": _json_text(row.get("variants", []))}
        for row in dumped(report.get("media", []))
    ]
    files["media.csv"] = _csv_text(CSV_SPECS["media.csv"][0], media_rows)

    graph = report.get("graph", {})
    node_rows = [
        {
            **node,
            "evidence_ids_json": _json_text(node.get("evidence_ids", [])),
            "source_urls_json": _json_text(node.get("source_urls", [])),
            "properties_json": _json_text(node.get("properties", {})),
        }
        for node in graph.get("nodes", [])
    ]
    edge_rows = [
        {
            **edge,
            "evidence_ids_json": _json_text(edge.get("evidence_ids", [])),
            "source_urls_json": _json_text(edge.get("source_urls", [])),
            "properties_json": _json_text(edge.get("properties", {})),
        }
        for edge in graph.get("edges", [])
    ]
    files["graph_nodes.csv"] = _csv_text(GRAPH_NODE_COLUMNS, node_rows)
    files["graph_edges.csv"] = _csv_text(GRAPH_EDGE_COLUMNS, edge_rows)
    collection = report.get("collection", {})
    if collection.get("datasets"):
        files["datasets.csv"] = _csv_text(
            ["investigation_id", "dataset", "status", "count", "error_code", "item_json"],
            (dict(investigation_id=investigation_id, dataset=d["dataset"], status=d["status"],
                  count=d["collected_count"], error_code=d.get("error_code"),
                  item_json=_json_text(item) if item else "")
             for d in collection["datasets"] for item in (d.get("items") or [None])),
        )
    return files


def write_json(report: dict[str, Any], path: str | Path) -> Path:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    return target


def write_csv_exports(report: dict[str, Any], out_dir: str | Path) -> dict[str, Path]:
    directory = Path(out_dir)
    directory.mkdir(parents=True, exist_ok=True)
    paths: dict[str, Path] = {}
    for name, text in build_csv_files(report).items():
        path = directory / name
        path.write_text(text, encoding="utf-8")
        paths[name] = path
    return paths


def _zip_csv_files(files: dict[str, str], target: Path, report: dict[str, Any]) -> None:
    with zipfile.ZipFile(target, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, text in files.items():
            archive.writestr(f"csv/{name}", text.encode("utf-8"))
        archive.writestr(
            "csv/README.txt",
            (
                f"DoSec TargetForge | {report['investigation']['investigation_id']} | {report['report_status']}\n"
                f"Provider {report['investigation']['provider']} | Complete {report['is_complete']}\n"
                "Empty tables contain only headers because no live records were collected.\n"
            ).encode("utf-8"),
        )


def write_csv_zip(report: dict[str, Any], out_zip: str | Path) -> Path:
    target = Path(out_zip)
    target.parent.mkdir(parents=True, exist_ok=True)
    _zip_csv_files(build_csv_files(report), target, report)
    return target


def write_zip(report: dict[str, Any], evidence_manager: EvidenceManager, out_zip: str | Path) -> Path:
    """Write a ZIP evidence bundle with report, graph, CSVs, raw evidence and manifest."""

    target = Path(out_zip)
    target.parent.mkdir(parents=True, exist_ok=True)
    if report.get("evidence_integrity", {}).get("status") == "FAILED":
        raise EvidenceIntegrityError("Refusing to bundle evidence with failed integrity checks")
    csv_files = build_csv_files(report)
    report_json = json.dumps(report, indent=2, ensure_ascii=False).encode("utf-8")
    graph_json = json.dumps(report.get("graph", {}), indent=2, ensure_ascii=False).encode("utf-8")

    investigation = report["investigation"]
    ids = {
        "schema_version": report["schema_version"],
        "report_id": report["report_id"],
        "investigation_id": investigation["investigation_id"],
        "target_username": investigation["target_username"],
        "evidence_ids": [item["evidence_id"] for item in report.get("evidence", [])],
        "account_ids": [item.get("account_id") for item in report.get("accounts", [])],
        "post_ids": [item["post_id"] for item in report.get("posts", [])],
        "interaction_ids": [item["interaction_id"] for item in report.get("interactions", [])],
        "finding_ids": [item["finding_id"] for item in report.get("findings", [])],
        "organization_ids": [item["organization_id"] for item in report.get("organizations", [])],
        "media_keys": [item["media_key"] for item in report.get("media", [])],
    }
    ids_json = json.dumps(ids, indent=2, ensure_ascii=False).encode("utf-8")

    files: dict[str, bytes] = {
        "report.json": report_json,
        "graph.json": graph_json,
        "ids.json": ids_json,
        **{f"csv/{name}": text.encode("utf-8") for name, text in csv_files.items()},
    }

    evidence_entries: list[dict[str, Any]] = []
    for item in report.get("evidence", []):
        record = EvidenceRecord.model_validate({
            key: value for key, value in item.items()
            if key not in {"derived_credits"}
        })
        if record.investigation_id != investigation["investigation_id"]:
            raise EvidenceIntegrityError("Cannot bundle evidence from another investigation")
        verification = evidence_manager.verify(record)
        if not verification.valid:
            raise EvidenceIntegrityError(
                f"Refusing to bundle evidence {record.evidence_id}: {verification.reason}"
            )
        if record.request_metadata.get("restricted"):
            raise EvidenceIntegrityError("Restricted source material cannot be bundled")
        raw = evidence_manager.read_bytes(record)
        suffix = Path(record.stored_path).suffix or ".bin"
        zip_path = f"evidence/{record.evidence_id}{suffix}"
        files[zip_path] = raw
        evidence_entries.append(
            {
                "evidence_id": record.evidence_id,
                "zip_path": zip_path,
                "page_id": record.page.page_id if record.page else None,
                "metadata_sha256": record.metadata_sha256,
                "representation": record.representation,
                "serialization": record.serialization,
                "stored_path": record.stored_path,
                "content_sha256": record.content_sha256,
                "byte_size": record.byte_size,
                "verified": verification.valid,
            }
        )

    readme = (
        "DoSec TargetForge — X OSINT evidence bundle\n"
        f"Investigation: {investigation['investigation_id']}\n"
        f"Target: @{investigation['target_username']}\n"
        f"Report status: {report.get('report_status')}\n"
        f"Schema: {report.get('schema_version')}\n\n"
        "Contents:\n"
        "- report.json: versioned integration report\n"
        "- graph.json: evidence-linked relationship graph\n"
        "- csv/*.csv: tabular exports (headers only when no live records exist)\n"
        "- evidence/*: retained bytes as labelled in manifest.json. Parsed data lacks original network bytes\n"
        "- ids.json: entity and evidence identifiers\n"
        "- manifest.json: SHA-256 and byte size for every bundled file\n\n"
        "If report_status is BLOCKED, no live records or raw evidence exist and no findings are claimed.\n"
    ).encode("utf-8")
    files["README.txt"] = readme

    manifest = {
        "schema_version": report["schema_version"],
        "report_id": report["report_id"],
        "investigation_id": investigation["investigation_id"],
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "report_status": report.get("report_status"),
        "is_complete": report.get("is_complete"),
        "files": [
            {
                "path": path,
                "sha256": sha256_bytes(content),
                "byte_size": len(content),
            }
            for path, content in sorted(files.items())
        ],
        "evidence": evidence_entries,
    }
    manifest_bytes = json.dumps(manifest, indent=2, ensure_ascii=False).encode("utf-8")

    with zipfile.ZipFile(target, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for path, content in files.items():
            archive.writestr(path, content)
        archive.writestr("manifest.json", manifest_bytes)
    return target


def export_formats(
    report: dict[str, Any],
    evidence_manager: EvidenceManager,
    out_dir: str | Path,
    formats: Iterable[str] = ("json", "csv", "zip", "pdf"),
) -> dict[str, Path]:
    directory = Path(out_dir)
    directory.mkdir(parents=True, exist_ok=True)
    investigation_id = report["investigation"]["investigation_id"]
    report_id = report["report_id"]
    stem = f"{investigation_id}_{report_id}"
    outputs: dict[str, Path] = {}
    wanted = [fmt.casefold() for fmt in formats]
    if "json" in wanted:
        outputs["json"] = write_json(report, directory / f"{stem}.report.json")
    if "csv" in wanted:
        outputs["csv"] = write_csv_zip(report, directory / f"{stem}.csv.zip")
    if "zip" in wanted:
        outputs["zip"] = write_zip(report, evidence_manager, directory / f"{stem}.bundle.zip")
    if "pdf" in wanted:
        outputs["pdf"] = write_pdf(report, directory / f"{stem}.report.pdf")
    return outputs
