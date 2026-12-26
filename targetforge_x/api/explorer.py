"""Read-only views of verified investigation data. No collector or SDK is used."""

from __future__ import annotations

import json
import re

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import JSONResponse

from ..imports.dataset_review import (
    names_access,
    request_access,
    review,
    review_packet,
    root_for,
    write_event,
)
from ..evidence.manager import EvidenceIntegrityError
from ..evidence.status import evidence_rows, retained_source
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
            basis=access.get("names_basis")
            or (
                "pinned_local_names"
                if access["request_id"] is None
                else "reviewed_receipt"
            ),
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
    try:
        doc, source = retained_source(app, inv)
    except EvidenceIntegrityError as exc:
        raise HTTPException(
            409, "Retained source or manifest failed verification."
        ) from exc
    return app, {**report, "evidence": evidence_rows(report, doc, source)}, doc, source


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
    from ..imports.raw_memberships import isolated_membership_store, restricted_summary

    snapshot = get_snapshot(request, investigation_id)
    menu = catalog(*snapshot)[0]
    summary = (
        restricted_summary(snapshot[0], investigation_id) if menu["source"] else None
    )
    app, _, doc, _ = snapshot
    local = _local_request(request)
    isolated = summary and isolated_membership_store(app)
    resolved = set()
    for entry in menu["sections"]:
        access = entry["access"]
        if not access:
            continue
        direction = access["scope"]["dataset"]
        if summary and direction in summary["datasets"]:
            entry["raw_membership_counts"] = summary["datasets"][direction]
        # data.* and raw.* share the same access metadata. Resolve once
        # per direction. No detail or export flag can be upgraded here.
        if direction in resolved:
            continue
        resolved.add(direction)
        if (
            not local
            or not isolated
            or direction not in doc["data"]
            or direction not in summary["datasets"]
        ):
            if access["inspect_names"]:
                access["missing"].append(
                    "Local offline inspection only."
                    if not local
                    else "Cannot verify the isolated membership index."
                )
            access["inspect_names"] = False
            continue
        effective = names_access(app.settings.data_dir, access["scope"], source=doc)
        access["inspect_names"] = effective is not None
        if effective and effective.get("names_basis"):
            access["names_basis"] = effective["names_basis"]
    return menu


def _local_request(request, *, allow_query=False):
    from ..offline import offline_mode

    headers = request.headers
    return not (
        not offline_mode()
        or not request.client
        or request.client.host not in ("127.0.0.1", "::1")
        or not re.fullmatch(
            r"(?:127\.0\.0\.1|localhost|\[::1\])(?::\d{1,5})?", headers.get("host", "")
        )
        or any(
            key.startswith(("forwarded", "x-forwarded", "x-real-ip")) for key in headers
        )
        or headers.get("sec-fetch-site", "same-origin") != "same-origin"
        or headers.get("origin", str(request.base_url).rstrip("/"))
        != str(request.base_url).rstrip("/")
        or (not allow_query and request.query_params)
    )


def local_only(request, *, allow_query=False):
    if not _local_request(request, allow_query=allow_query):
        raise HTTPException(403, "Local offline inspection only.")


@router.get("/names/{direction}")
def names_only(investigation_id: str, direction: str, request: Request):
    from ..imports.raw_memberships import reviewed_names

    local_only(request)
    app, report, doc, source = get_snapshot(request, investigation_id)
    if not doc or direction not in NETWORK_DATASETS or direction not in doc["data"]:
        raise HTTPException(404, "Unknown membership list.")
    scope = scope_for(investigation_id, report, source, direction)
    access = names_access(app.settings.data_dir, scope, source=doc)
    if access is None:
        raise HTTPException(403, "Documented names-only inspection required.")
    rows = reviewed_names(app, access, doc)
    if rows is None:
        raise HTTPException(409, "Cannot verify the isolated membership index.")
    if names_access(app.settings.data_dir, scope, source=doc) != access:
        raise HTTPException(403, "Inspection permission changed.")
    audit(app, access, "inspect", "names." + direction)
    return JSONResponse(
        rows, headers={**HEADERS, "Cross-Origin-Resource-Policy": "same-origin"}
    )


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
    value = values[section]
    headers = HEADERS.copy()
    if previews and (not access or not section.startswith("data.") or download):
        raise HTTPException(403, "Previews require a reviewed member table.")
    if access:
        if not access["export" if download else "inspect"]:
            raise HTTPException(403, "Documented dataset permission required")
        from ..imports.member_fields import member_rows

        direction = access["scope"]["dataset"]
        pages = doc.get("raw", {}).get(direction)
        expanded = (
            access["inspect_indexed"]
            and not download
            and not section.startswith("raw.")
        )
        if isinstance(pages, list) or expanded:
            local_only(request, allow_query=True)
        headers["Cross-Origin-Resource-Policy"] = "same-origin"
        headers["X-Review-Decision"] = access["decision_id"]
        if section.startswith("raw."):
            # A nested response can contain other accounts, including excluded members.
            value = {
                "pages": len(pages) if isinstance(pages, list) else None,
                "member_payloads": "withheld",
            }
        else:
            value = member_rows(app, access, doc, expanded=expanded)
            if value is None:
                raise HTTPException(409, "Cannot verify the isolated membership index.")
        current = review(app.settings.data_dir, access["scope"])
        if current["decision_id"] != access["decision_id"]:
            raise HTTPException(403, "Inspection permission changed.")
        audit(
            app,
            access,
            "export" if download else "inspect",
            section
            + (".indexed" if expanded else "")
            + (".previews" if previews else ""),
        )
    if previews:
        # Preserve row positions. No identifiers or preview URLs enter the shared gallery.
        return JSONResponse(
            {
                "decision_id": access["decision_id"],
                "avatars": [member_preview(row) for row in value]
                if isinstance(value, list)
                else [],
            },
            headers=headers,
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
