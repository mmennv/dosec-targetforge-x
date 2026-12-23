"""Read-only views of verified investigation data. No collector or SDK is used."""

from __future__ import annotations

import hashlib
import json
import os
import re
import uuid
from datetime import datetime, timezone
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request, Response

from ..config import PROJECT_ROOT
from ..evidence.manager import EvidenceIntegrityError
from ..imports.twscrape_import import (
    NETWORK_DATASETS,
    POST_SECTIONS,
    load_network_authorization,
    network_authorized,
)
from ..imports.privacy import clean, private_section
from ..offline import offline_mode

router = APIRouter(prefix="/api/v1/investigations/{investigation_id}/explorer")
HEADERS = {"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"}


def stamp():
    return datetime.now(timezone.utc)


def review(scope):
    """Two server-controlled checks. Neither a client nor the source can grant rights."""
    missing = []
    try:
        grants = load_network_authorization(
            os.getenv("TARGETFORGE_NETWORK_AUTHORIZATION")
        )
    except (OSError, ValueError):
        grants = {}
    if not network_authorized(grants, scope["target"], scope["dataset"]):
        missing.append(
            "TARGETFORGE_NETWORK_AUTHORIZATION must cover this account and direction."
        )
    approved = None
    try:
        path = Path(os.environ["TARGETFORGE_DATASET_REVIEWS"]).expanduser()
        if not path.is_file() or path.is_symlink():
            raise ValueError
        rows = json.loads(path.read_bytes())
        if not isinstance(rows, list):
            raise ValueError
        matches = [
            r
            for r in rows
            if isinstance(r, dict) and all(r.get(k) == v for k, v in scope.items())
        ]
        if len(matches) == 1:
            grant = matches[0]
            start, end = (
                datetime.fromisoformat(grant[k]) for k in ("approved_at", "expires_at")
            )
            if (
                grant.get("inspect") is True
                and start <= stamp() < end
                and all(
                    isinstance(grant.get(k), str) and grant[k].strip()
                    for k in ("reviewer", "document_ref")
                )
            ):
                approved = grant
    except (OSError, KeyError, ValueError, TypeError):
        pass
    if not approved:
        missing.append(
            "A current documented inspection decision in TARGETFORGE_DATASET_REVIEWS "
            "must match this investigation, target, source SHA-256 and dataset."
        )
    inspect = not missing
    export = inspect and approved.get("export") is True
    if not export:
        missing.append("Copy and download require separate export approval.")
    return {
        "inspect": inspect,
        "export": export,
        "missing": missing,
        "scope": scope,
        "expires_at": approved["expires_at"] if inspect else None,
        "decision_id": hashlib.sha256(
            json.dumps(approved, sort_keys=True).encode()
        ).hexdigest()
        if inspect
        else None,
    }


def audit(app, access, action):
    """One exclusive-create receipt per request or grant use. No payloads or secrets."""
    root = app.settings.data_dir / "dataset-review"
    if (
        not offline_mode()
        or root.resolve().is_relative_to(PROJECT_ROOT)
        or root.is_symlink()
    ):
        raise HTTPException(403, "Review actions require isolated offline storage.")
    receipt = uuid.uuid4().hex
    event = dict(
        access["scope"],
        action=action,
        receipt=receipt,
        at=stamp().isoformat(),
        decision_id=access["decision_id"],
    )
    try:
        root.mkdir(mode=0o700, exist_ok=True)
        with (root / (receipt + ".json")).open("x") as file:
            json.dump(event, file)
    except OSError as exc:
        raise HTTPException(503, "Cannot record a local review receipt.") from exc
    return event


def get_snapshot(request, iid):
    app = request.app.state.application
    inv = app.repository.get_investigation(iid)
    if not inv:
        raise HTTPException(404, "Unknown investigation")
    report = app.report(iid)
    if report["evidence_integrity"]["status"] not in {
        "VERIFIED",
        "NOT_APPLICABLE_NO_EVIDENCE",
    }:
        raise HTTPException(409, "Evidence could not be verified.")
    if inv.status.value != "IMPORTED":
        return app, report, None, None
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
    except (
        OSError,
        ValueError,
        TypeError,
        AttributeError,
        KeyError,
        EvidenceIntegrityError,
    ) as exc:
        raise HTTPException(
            409, "Retained source or manifest failed verification."
        ) from exc
    return (
        app,
        report,
        doc,
        {
            "sha256": digest,
            "evidence_id": rec.evidence_id,
            "collected_at": rec.retrieved_at.isoformat(),
            "filename": rec.request_metadata["import_source"],
        },
    )


def scope_for(iid, report, source, name):
    return {
        "investigation_id": iid,
        "target": report["investigation"]["target_username"],
        "source_sha256": source["sha256"],
        "dataset": name,
    }


def catalog(app, report, doc, source):
    iid = report["investigation"]["investigation_id"]
    data = doc["data"] if doc else {}
    sections, values, memberships = [], {}, {}
    for section in POST_SECTIONS:
        for index, row in enumerate(data.get(section) or []):
            if isinstance(row, dict) and (pid := row.get("id_str") or row.get("id")):
                memberships.setdefault(str(pid), []).append([section, index])

    def add(key, value, group, direction=None, unit=None):
        if direction is None and private_section(key.split(".", 1)[-1]):
            return
        access = (
            review(scope_for(iid, report, source, direction)) if direction else None
        )
        state = (
            "unavailable"
            if value is None
            else "empty"
            if value in ([], {})
            else "available"
        )
        if access and not access["inspect"]:
            state = "restricted"
        count = (
            len(value)
            if isinstance(value, list)
            else (1 if value and key in ("data.profile", "data.about") else None)
        )
        sections.append(
            dict(
                key=key,
                group=group,
                count=count,
                status=state,
                access=access,
                unit=unit or ("records" if count is not None else "object"),
            )
        )
        values[key] = value

    if doc:
        for key, value in data.items():
            add(
                "data." + key,
                value,
                "Collected",
                key if key in NETWORK_DATASETS else None,
            )
        for key, value in doc.items():
            if key not in {"data", "raw"} and "." not in key:
                add(key, value, "Source")
        add("raw", doc.get("raw"), "Raw payloads")
        for key, value in (doc.get("raw") or {}).items():
            add(
                "raw." + key,
                value,
                "Raw payloads",
                key if key in NETWORK_DATASETS else None,
                "pages" if isinstance(value, list) else "object",
            )
        add("original", doc, "Source")
    for key in ("accounts", "posts", "media", "interactions", "evidence"):
        add("normalized." + key, report.get(key), "Normalized")
    for item in report["collection"]["datasets"]:
        name = item["dataset"]
        if name in (
            "mentions",
            "replies",
            "context_tweets",
            "referenced_tweets",
            "about",
        ):
            add(
                "normalized." + name,
                item["items"]
                if item["status"] not in {"restricted", "unavailable", "failed"}
                else None,
                "Normalized",
            )
    add("normalized.analytics", report["analysis"]["content"], "Normalized")
    return {
        "sections": sections,
        "source": source,
        "memberships": memberships,
        "appearances": sum(map(len, memberships.values())),
        "unique": len(memberships),
        "normalized": len(report["posts"]),
        "target": report["investigation"]["target_username"],
        "integrity": report["evidence_integrity"]["status"],
    }, values


@router.get("")
def index(investigation_id: str, request: Request, response: Response):
    response.headers.update(HEADERS)
    return catalog(*get_snapshot(request, investigation_id))[0]


@router.post("/review/{direction}", status_code=202)
def request_review(
    investigation_id: str, direction: str, request: Request, response: Response
):
    response.headers.update(HEADERS)
    app, report, doc, source = get_snapshot(request, investigation_id)
    if not doc or direction not in NETWORK_DATASETS or direction not in doc["data"]:
        raise HTTPException(404, "No such network dataset")
    scope = scope_for(investigation_id, report, source, direction)
    return audit(app, review(scope), "review_requested")


@router.get("/{section}")
def dataset(
    investigation_id: str, section: str, request: Request, download: bool = False
):
    app, report, doc, source = get_snapshot(request, investigation_id)
    menu, values = catalog(app, report, doc, source)
    entry = next((item for item in menu["sections"] if item["key"] == section), None)
    if entry is None or entry["status"] == "unavailable":
        raise HTTPException(404, "Section not available")
    access = entry["access"]
    if access:
        if not access["export" if download else "inspect"]:
            raise HTTPException(403, "Documented dataset permission required")
        audit(app, access, "export" if download else "inspect")
    value = values[section]
    # Composite views never include member lists. Each direction has its own reviewed route.
    if section in ("original", "raw"):

        def omit_members(group):
            return {k: clean(v) for k, v in group.items() if not private_section(k)}

        value = (
            omit_members(value)
            if section == "raw"
            else {
                k: omit_members(v)
                if k in {"raw", "data"}
                else clean(
                    v,
                    summary=k
                    in {
                        "provenance",
                        "reported_totals",
                        "collection_status",
                        "metadata",
                    },
                )
                for k, v in value.items()
                if not private_section(k)
            }
        )
    else:
        value = clean(
            value,
            summary=section
            in {"provenance", "reported_totals", "collection_status", "metadata"},
        )
    headers = HEADERS.copy()
    if download:
        name = re.sub("[^a-zA-Z0-9_.-]", "_", section)
        headers["Content-Disposition"] = (
            f'attachment; filename="{investigation_id}-{name}.json"'
        )
    return Response(
        json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False),
        media_type="application/json",
        headers=headers,
    )
