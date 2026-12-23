"""Read-only, per-response projections. Never persist verification results on stored rows."""

from datetime import datetime, timezone
import hashlib
import json

from .manager import EvidenceIntegrityError


def retained_source(app, inv):
    """Read the exact imported artifact used for source comparisons."""
    if inv.status.value != "IMPORTED":
        return None, None
    iid = inv.investigation_id
    try:
        manifest = app.import_manifest(iid)
        source = manifest["source"]
        rec = app.repository.get_evidence(iid, source["evidence_id"])
        body = app.evidence.read_bytes(rec)
        digest = hashlib.sha256(body).hexdigest()
        if (
            digest != source["sha256"]
            or iid != "inv_" + digest[:24]
            or rec.investigation_id != iid
            or not rec.request_metadata.get("restricted")
        ):
            raise ValueError
        doc = json.loads(body)
        if (
            doc["metadata"]["target_username"].lstrip("@").casefold()
            != inv.target_username.casefold()
        ):
            raise ValueError
        return doc, {
            "sha256": digest,
            "evidence_id": rec.evidence_id,
            "collected_at": rec.retrieved_at.isoformat(),
            "filename": rec.request_metadata["import_source"],
        }
    except (
        OSError,
        ValueError,
        TypeError,
        AttributeError,
        KeyError,
        EvidenceIntegrityError,
    ) as exc:
        raise EvidenceIntegrityError(
            "Retained source or manifest failed verification."
        ) from exc


def result(flag):
    return "NOT_CHECKED" if flag is None else "VERIFIED" if flag is True else "FAILED"


def evidence_rows(report, doc=None, source=None):
    """Match local checks by ID. Provenance here means the retained import chain only."""
    integrity = report["evidence_integrity"]
    checks = {c["evidence_id"]: c for c in integrity["checks"]}
    rows = []
    raw = (doc or {}).get("raw") or {}
    declared = (doc or {}).get("provenance") or {}
    comparisons = {}
    if doc:
        from ..imports.twscrape_import import verify_provenance_hashes

        comparisons = {c["section"]: c for c in verify_provenance_hashes(raw, declared)}
    subqueries = [c for key, c in comparisons.items() if key.startswith("search.")]
    for row in report["evidence"]:
        eid = row["evidence_id"]
        check = checks.get(eid, {})
        actual = check.get("actual_sha256")
        file_ok = bool(
            actual
            and actual == row["content_sha256"]
            and check.get("actual_size") == row["byte_size"]
        )
        metadata_ok = check.get("metadata_valid")
        valid = bool(
            file_ok
            and check.get("valid") is True
            and metadata_ok is not False
            and check.get("normalized_valid") is not False
        )
        meta = row.get("request_metadata") or {}
        section = meta.get("section")
        imported = bool(meta.get("import_source_sha256"))
        linked = bool(source and source["sha256"] == meta.get("import_source_sha256"))
        matches = False
        provenance = "INCOMPLETE"
        detail = "No verified upstream source chain is available."
        if linked and eid == source["evidence_id"]:
            detail = "Local import anchor. The source file digest does not authenticate the original network responses."
            provenance = "LOCAL_SOURCE"
        elif imported and section == "posts":
            detail = "Derived post collection. No independent provider response digest for this combined section."
        elif linked and isinstance(section, str) and section in raw:
            # The search operation is filed under mentions_received in the source manifest.
            name = "mentions_received" if section == "search" else section
            entry = declared.get(name)
            expected = (
                entry.get("raw_payload_sha256") if isinstance(entry, dict) else None
            )
            digest = comparisons.get(section, {}).get("actual_sha256")
            matches = bool(
                valid
                and metadata_ok is True
                and digest == actual
                and meta.get("dataset") == section
            )
            if not matches or (expected and digest != expected):
                provenance = "FAILED"
                detail = "Retained section, scope or declared digest does not match."
            elif (
                not expected
                or not entry.get("operation_name")
                or not entry.get("endpoint_url")
            ):
                detail = "Source digest, operation or endpoint is missing."
            elif (
                entry["operation_name"] != row["endpoint"]
                or entry["endpoint_url"] != row["source_url"]
            ):
                provenance = "FAILED"
                detail = "Recorded endpoint differs from the imported source."
            elif section == "search" and any(not c["verified"] for c in subqueries):
                provenance = (
                    "FAILED"
                    if any(
                        not c["verified"] and not c["missing_provenance"]
                        for c in subqueries
                    )
                    else "INCOMPLETE"
                )
                detail = (
                    "A retained search page group lacks a matching declared digest."
                )
            elif integrity.get("references_valid") is True:
                provenance = "VERIFIED"
                detail = f"raw.{section} matches the retained section, endpoint and provenance.{name}.raw_payload_sha256."
        if not valid or metadata_ok is not True:
            provenance = "INCOMPLETE"
            detail = "Retained record integrity or metadata could not be established."
        http = row.get("http_status")
        retrieval = (
            "NOT_RECORDED"
            if http is None
            else "REPORTED_2XX"
            if 200 <= http < 300
            else "REPORTED_NON_2XX"
        )
        if (row.get("page") or {}).get("error_code"):
            retrieval = "PAGE_ERROR"
        current = {
            "integrity": result(valid if check else None),
            "file_integrity": result(file_ok if check else None),
            "metadata_integrity": result(metadata_ok),
            "normalized_integrity": result(check.get("normalized_valid")),
            "actual_sha256": actual,
            "reason": check.get("reason", "No matching verification check."),
            "provenance": provenance,
            "provenance_detail": detail,
            "section_matches": matches,
            "retrieval": retrieval,
            "stored_status": row.get("verification_status"),
        }
        rows.append({**row, "current_verification": current})
    checked_at = datetime.now(timezone.utc).isoformat()
    for item in rows:
        item["current_verification"]["checked_at"] = (
            checked_at if item["evidence_id"] in checks else None
        )
    return rows
