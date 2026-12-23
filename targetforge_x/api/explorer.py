"""Read-only views of verified investigation data. No collector or SDK is used."""

from __future__ import annotations

import hashlib
import json
import re

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import JSONResponse

from ..imports.dataset_review import (
    request_access,
    review,
    review_packet,
    root_for,
    write_event,
)
from ..evidence.manager import EvidenceIntegrityError
from ..imports.twscrape_import import (
    NETWORK_DATASETS,
    POST_SECTIONS,
)
from ..imports.privacy import clean, private_section

router = APIRouter(prefix="/api/v1/investigations/{investigation_id}/explorer")
HEADERS = {"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"}


def audit(app, access, action, section):
    try:
        write_event(
            root_for(app.settings.data_dir),
            access["scope"],
            action,
            decision_id=access["decision_id"],
            request_id=access["request_id"],
            section=section,
        )
    except (OSError, ValueError) as exc:
        raise HTTPException(503, "Cannot record a local review receipt.") from exc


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
    decisions = {}
    if doc:
        decisions = {
            key: review(app.settings.data_dir, scope_for(iid, report, source, key))
            for key in NETWORK_DATASETS
            if key in data or key in doc.get("raw", {})
        }
    for section in POST_SECTIONS:
        for index, row in enumerate(data.get(section) or []):
            if isinstance(row, dict) and (pid := row.get("id_str") or row.get("id")):
                memberships.setdefault(str(pid), []).append([section, index])

    def add(key, value, group, direction=None, unit=None):
        if direction is None and private_section(key.split(".", 1)[-1]):
            return
        access = decisions.get(direction)
        reported_total = None
        if direction:
            totals = doc.get("reported_totals") or {}
            entry = totals.get(direction) if isinstance(totals, dict) else None
            if isinstance(entry, dict):
                reported_total = entry.get("reported_profile_count")
            if type(reported_total) is not int or reported_total < 0:
                metric = {
                    "followers": "followers_count",
                    "following": "following_count",
                }.get(direction)
                reported_total = (
                    (report.get("primary_account") or {}).get("metrics", {}).get(metric)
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
                reported_total=reported_total,
                sample_size=len(data[direction])
                if isinstance(data.get(direction), list)
                else None,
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
    investigation_id: str,
    direction: str,
    request: Request,
    response: Response,
    request_export: bool = False,
):
    response.headers.update(HEADERS)
    app, report, doc, source = get_snapshot(request, investigation_id)
    if not doc or direction not in NETWORK_DATASETS or direction not in doc["data"]:
        raise HTTPException(404, "No such network dataset")
    scope = scope_for(investigation_id, report, source, direction)
    try:
        return request_access(app.settings.data_dir, scope, request_export)
    except ValueError as exc:
        raise HTTPException(403, "Review requires isolated offline storage.") from exc
    except OSError as exc:
        raise HTTPException(503, "Cannot record a local review request.") from exc


@router.get("/review/{direction}/{receipt}")
def download_review_request(
    investigation_id: str,
    direction: str,
    receipt: str,
    request: Request,
    response: Response,
):
    app, report, doc, source = get_snapshot(request, investigation_id)
    if not doc or direction not in NETWORK_DATASETS or direction not in doc["data"]:
        raise HTTPException(404, "No such network dataset")
    scope = scope_for(investigation_id, report, source, direction)
    try:
        packet = review_packet(app.settings.data_dir, scope, receipt)
    except (ValueError, OSError, KeyError, TypeError) as exc:
        raise HTTPException(404, "No matching local review request.") from exc
    response.headers.update(HEADERS)
    response.headers["Content-Disposition"] = (
        f'attachment; filename="review-{direction}-{receipt}.json"'
    )
    return packet


def member_preview(row):
    """Return a retained public profile image location. Never resolve a remote URL."""
    from ..reporting.gallery import public_url

    if (
        not isinstance(row, dict)
        or row.get("protected") is not False
        or row.get("placeholder_author")
    ):
        return None
    url = public_url(row.get("profileImageUrl") or row.get("profile_image_url_https"))
    if url and url.startswith(
        (
            "https://pbs.twimg.com/profile_images/",
            "https://abs.twimg.com/sticky/default_profile_images/",
        )
    ):
        return url
    return None


@router.get("/{section}")
def dataset(
    investigation_id: str,
    section: str,
    request: Request,
    download: bool = False,
    previews: bool = False,
):
    app, report, doc, source = get_snapshot(request, investigation_id)
    menu, values = catalog(app, report, doc, source)
    entry = next((item for item in menu["sections"] if item["key"] == section), None)
    if entry is None or entry["status"] == "unavailable":
        raise HTTPException(404, "Section not available")
    access = entry["access"]
    if previews and (not access or not section.startswith("data.") or download):
        raise HTTPException(403, "Previews require a reviewed member table.")
    if access:
        if not access["export" if download else "inspect"]:
            raise HTTPException(403, "Documented dataset permission required")
        audit(
            app,
            access,
            "export" if download else "inspect",
            section + ".previews" if previews else section,
        )
    value = values[section]
    if previews:
        # Preserve row positions. No identifiers or preview URLs enter the shared gallery.
        return JSONResponse(
            {
                "decision_id": access["decision_id"],
                "avatars": [member_preview(row) for row in value]
                if isinstance(value, list)
                else [],
            },
            headers=HEADERS,
        )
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
