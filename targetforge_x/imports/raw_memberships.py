"""Offline, pilot-only index of restricted member evidence. Never publish member rows."""

from __future__ import annotations

import argparse
from contextlib import closing
import json
import re
import sqlite3

# Initialize the same application imports as the pilot CLI before evidence.
from ..pilot_env import (
    _reference_path,
    load_pilot_environment,
    verify_pilot_environment,
)
from ..evidence.hashing import canonical_json_bytes, sha256_bytes
from ..evidence.manager import metadata_valid
from ..offline import offline_mode
from ..reporting.gallery import public_url, published
from ..storage.database import Repository
from .twscrape_import import TwscrapeImportError, validate_artifact

OPERATIONS = {
    "followers": "Followers",
    "following": "Following",
    "verified_followers": "BlueVerifiedFollowers",
}

# The identity is scoped to one import. Mutable profile fields belong to the
# observation, so a later appearance never overwrites a previous observation.
SCHEMA = (
    """CREATE TABLE IF NOT EXISTS restricted_member_accounts (
        investigation_id TEXT NOT NULL REFERENCES investigations(investigation_id),
        account_id TEXT NOT NULL,
        PRIMARY KEY (investigation_id, account_id)
    ) WITHOUT ROWID""",
    """CREATE TABLE IF NOT EXISTS restricted_member_observations (
        investigation_id TEXT NOT NULL,
        dataset TEXT NOT NULL CHECK(dataset IN ('followers','following','verified_followers')),
        account_id TEXT NOT NULL,
        subject_id TEXT NOT NULL CHECK (account_id <> subject_id),
        source_pointer TEXT NOT NULL,
        source_evidence_id TEXT NOT NULL REFERENCES evidence(evidence_id),
        section_evidence_id TEXT NOT NULL REFERENCES evidence(evidence_id),
        collected_at TEXT NOT NULL,
        profile_json TEXT NOT NULL,
        PRIMARY KEY (investigation_id, source_pointer),
        FOREIGN KEY (investigation_id, account_id)
          REFERENCES restricted_member_accounts(investigation_id, account_id)
    ) WITHOUT ROWID""",
    """CREATE VIEW IF NOT EXISTS restricted_member_edges AS
       SELECT DISTINCT investigation_id,
          CASE WHEN dataset='following' THEN subject_id ELSE account_id END AS follower_id,
          CASE WHEN dataset='following' THEN account_id ELSE subject_id END AS followed_id
       FROM restricted_member_observations""",
)


def _require(condition):
    if not condition:
        raise TwscrapeImportError(
            "Restricted membership source, scope or index mismatch"
        )


def _id(value):
    value = str(value)
    return value if re.fullmatch(r"[1-9][0-9]{0,19}", value) else None


def _profile(user):
    def field(group, key, kind=str):
        block = user.get(group)
        val = block.get(key) if isinstance(block, dict) else None
        return val if type(val) is kind else None

    return {
        "username": field("core", "screen_name"),
        "displayname": field("core", "name"),
        "created": published(field("core", "created_at")),
        "rawDescription": field("profile_bio", "description"),
        "location": field("location", "location"),
        "profileImageUrl": public_url(field("avatar", "image_url")),
        "profileBannerUrl": public_url(field("banner", "image_url")),
        "followersCount": field("relationship_counts", "followers", int),
        "friendsCount": field("relationship_counts", "following", int),
        "statusesCount": field("tweet_counts", "tweets", int),
        "mediaCount": field("tweet_counts", "media_tweets", int),
        "favouritesCount": field("action_counts", "favorites_count", int),
        "protected": field("privacy", "protected", bool),
        "verified": field("verification", "verified", bool),
        "blue": user.get("is_blue_verified")
        if type(user.get("is_blue_verified")) is bool
        else None,
    }


def _members(dataset, pages, subject):
    """Only direct TimelineUser items, never nested profiles, cursors or recommendations."""
    for page_no, page in enumerate(pages):
        root = page["data"]["user"]["result"]
        if "rest_id" in root:
            _require(_id(root["rest_id"]) == subject)
        instructions = root["timeline"]["timeline"]["instructions"]
        for index, instruction in enumerate(instructions):
            if instruction.get("type") != "TimelineAddEntries":
                continue
            for pos, entry in enumerate(instruction["entries"]):
                content = entry.get("content") or {}
                item = content.get("itemContent") or {}
                if (
                    content.get("entryType") != "TimelineTimelineItem"
                    or item.get("itemType") != "TimelineUser"
                    or item.get("promotedMetadata")
                ):
                    continue
                user = (item.get("user_results") or {}).get("result") or {}
                member = _id(user.get("rest_id"))
                if user.get("__typename") != "User" or not member or member == subject:
                    continue
                if entry.get("entryId") != f"user-{member}":
                    continue
                pointer = (
                    f"/raw/{dataset}/{page_no}/data/user/result/timeline/timeline/"
                    f"instructions/{index}/entries/{pos}/content/itemContent/user_results/result"
                )
                yield member, pointer, canonical_json_bytes(_profile(user)).decode()


def _source(conn, paths, iid):
    """Bind the exact retained artifact and each raw response to their own investigation."""
    inv = conn.execute(
        "SELECT target_username FROM investigations WHERE investigation_id=? "
        "AND status='IMPORTED' AND provider='twscrape'",
        (iid,),
    ).fetchone()
    _require(inv and re.fullmatch("inv_[0-9a-f]{24}", iid))
    manifest_path = paths.reports_dir / iid / "import_manifest.json"
    _require(not manifest_path.is_symlink() and not manifest_path.parent.is_symlink())
    manifest = json.loads(manifest_path.read_bytes())
    anchor = manifest["source"]
    digest = anchor["sha256"]
    _require(
        manifest["investigation"]["investigation_id"] == iid
        and iid == "inv_" + digest[:24]
    )
    records = {}
    for row in conn.execute("SELECT * FROM evidence WHERE investigation_id=?", (iid,)):
        record = Repository._evidence(row)
        meta = record.request_metadata
        key = meta.get("dataset")
        if key not in OPERATIONS and key != "source_artifact":
            continue
        _require(
            key not in records
            and record.provider == "twscrape"
            and meta.get("restricted") is True
            and meta.get("import_source_sha256") == digest
            and record.metadata_sha256
            and metadata_valid(record)
        )
        path, _ = _reference_path(
            iid, record.evidence_id, record.stored_path, root=paths.evidence_dir
        )
        body = path.read_bytes()
        _require(
            len(body) == record.byte_size
            and sha256_bytes(body) == record.content_sha256
        )
        records[key] = (record, body)
    _require(set(records) == set(OPERATIONS) | {"source_artifact"})
    source, body = records.pop("source_artifact")
    _require(
        source.evidence_id == anchor["evidence_id"] and source.content_sha256 == digest
    )
    doc = json.loads(body)
    validated = validate_artifact(doc)
    _require(validated["target_username"] == inv[0].casefold())
    for dataset, (record, body) in records.items():
        prov = doc["provenance"][dataset]
        pages = doc["raw"][dataset]
        _require(
            record.endpoint == OPERATIONS[dataset] == prov["operation_name"]
            and record.source_url == prov["endpoint_url"]
            and record.request_metadata.get("section") == dataset
            and record.content_sha256 == prov["raw_payload_sha256"]
            and isinstance(pages, list)
            and len(pages) > 0
            and len(prov["http_statuses"]) == len(pages)
            and all(type(s) is int and 200 <= s < 300 for s in prov["http_statuses"])
            and len(pages) == prov["pages_fetched"]
            and canonical_json_bytes(pages) == body
        )
    return validated, source.evidence_id, records, doc.get("reported_totals") or {}


def _parsed(doc, direction=None):
    """Never join by handle or array position. Reject contradictory parsed identities."""
    sample, denied = {}, set()
    for dataset in OPERATIONS:
        for i, item in enumerate(doc["data"].get(dataset) or []):
            row = item if isinstance(item, dict) else {}
            ids = {_id(row[k]) for k in ("id", "id_str") if row.get(k) is not None}
            if (
                len(ids) != 1
                or None in ids
                or row.get("protected") is not False
                or row.get("placeholder_author")
            ):
                denied.update(ids)
            elif dataset == direction:
                sample.setdefault(next(iter(ids)), (i, row))
    return sample, denied


def _eligible(observations, denied=()):
    """Index first occurrences, withholding uncertain identities across this snapshot."""
    first = {direction: {} for direction in OPERATIONS}
    protected, unknown = set(), set()
    for row in sorted(
        observations,
        key=lambda r: tuple(int(n) for n in r[4].split("/") if n.isdecimal()),
    ):
        direction, member = row[1:3]
        profile = json.loads(row[-1])
        if profile.get("protected") is True:
            protected.add(member)
        elif profile.get("protected") is not False:
            unknown.add(member)
        first[direction].setdefault(member, row)

    counts, eligible = {}, {}
    for direction, members in first.items():
        eligible[direction] = []
        for member, row in members.items():
            profile = json.loads(row[-1])
            if member in protected or member in unknown or member in denied:
                continue
            name, handle = profile["displayname"], profile["username"]
            # Free text may contain contact details even in a display name.
            if (
                not re.fullmatch(r"[A-Za-z0-9_]{1,15}", handle or "")
                or not (name or "").strip()
                or re.search(r"[@＠]|(?:\d[\s.()+-]*){7,}|https?://", name, re.I)
            ):
                continue
            eligible[direction].append(row)
        counts[direction] = {
            "protected": len(protected.intersection(members)),
            "unknown_privacy": len((unknown - protected).intersection(members)),
            "name_candidates": len(eligible[direction]),
        }
    return counts, eligible


def _name_subset(observations, *, reviewed_direction=None, denied=()):
    counts, eligible = _eligible(observations, denied)
    names = []
    for row in eligible.get(reviewed_direction, []):
        profile = json.loads(row[-1])
        names.append({"name": profile["displayname"], "username": profile["username"]})
    return counts, names


def _project(conn, paths, iid):
    data, anchor, records, totals = _source(conn, paths, iid)
    subject = _id(data["target_user_id"])
    _require(subject)
    accounts, observations, edges, datasets = set(), set(), set(), {}
    for dataset, (record, _) in records.items():
        members = set()
        appearances = 0
        for member, pointer, profile in _members(
            dataset, data["raw"][dataset], subject
        ):
            appearances += 1
            members.add(member)
            accounts.add((iid, member))
            edges.add(
                (subject, member) if dataset == "following" else (member, subject)
            )
            observations.add(
                (
                    iid,
                    dataset,
                    member,
                    subject,
                    pointer,
                    anchor,
                    record.evidence_id,
                    data["collected_at"].isoformat(),
                    profile,
                )
            )
        parsed = data["data"].get(dataset) or []
        _require(all(_id(r.get("id_str") or r.get("id")) in members for r in parsed))
        total = totals.get(dataset, {}).get("reported_profile_count")
        datasets[dataset] = {
            "reported_total": total if type(total) is int and total >= 0 else None,
            "parsed": len(parsed),
            "appearances": appearances,
            "normalized": len(members),
            "coverage": "partial" if members else "empty",
        }
    counts, _ = _eligible(observations, _parsed(data)[1])
    for direction, dataset_counts in datasets.items():
        dataset_counts.update(counts[direction])
    summary = {
        "datasets": datasets,
        "unique_accounts": len(accounts),
        "observations": len(observations),
        "directed_edges": len(edges),
        "incoming": sum(b == subject for _, b in edges),
        "outgoing": sum(a == subject for a, _ in edges),
    }
    return accounts, observations, edges, summary


def _matches(conn, iid, projection):
    accounts, observations, edges, _ = projection

    def rows(query):
        return {tuple(r) for r in conn.execute(query, (iid,))}

    return (
        rows("SELECT * FROM restricted_member_accounts WHERE investigation_id=?")
        == accounts
        and rows(
            "SELECT * FROM restricted_member_observations WHERE investigation_id=?"
        )
        == observations
        and rows(
            "SELECT follower_id, followed_id FROM restricted_member_edges WHERE investigation_id=?"
        )
        == edges
    )


def _indexed(conn, iid):
    return bool(
        conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='restricted_member_accounts'"
        ).fetchone()
        and conn.execute(
            "SELECT 1 FROM restricted_member_accounts WHERE investigation_id=? LIMIT 1",
            (iid,),
        ).fetchone()
    )


def _verified_index(app, iid):
    if not offline_mode():
        return None
    try:
        with closing(
            sqlite3.connect(app.repository.db_path.as_uri() + "?mode=ro", uri=True)
        ) as conn:
            conn.row_factory = sqlite3.Row
            conn.execute("BEGIN")
            if not _indexed(conn, iid):
                return None
            projection = _project(conn, app.settings, iid)
            return projection if _matches(conn, iid, projection) else None
    except (
        OSError,
        ValueError,
        TypeError,
        AttributeError,
        KeyError,
        RuntimeError,
        sqlite3.Error,
    ):
        return None


def restricted_summary(app, iid):
    """Public surface contains only counts recomputed from a matching private index."""
    projection = _verified_index(app, iid)
    return projection[3] if projection else None


def _reviewed_index(app, scope):
    iid, direction = scope["investigation_id"], scope["dataset"]
    if direction not in OPERATIONS:
        return None
    try:
        pilot = load_pilot_environment(app.settings.data_dir.parent)
        if (
            pilot.db_path != app.repository.db_path
            or pilot.reports_dir != app.settings.reports_dir
        ):
            return None
    except (ValueError, OSError, RuntimeError):
        return None
    return _verified_index(app, iid)


def reviewed_names(app, access, doc):
    """Project one reviewed direction without carrying identifiers to the client."""
    if access.get("inspect_names") is not True:
        return None
    projection = _reviewed_index(app, access["scope"])
    if not projection:
        return None
    _, names = _name_subset(
        projection[1],
        reviewed_direction=access["scope"]["dataset"],
        denied=_parsed(doc)[1],
    )
    return names


def reviewed_observations(app, access, *, names_only=False):
    """Only for internal projection. Never serialize the observation tuples directly."""
    if names_only:
        if access.get("projection") != "indexed_names":
            return None
    elif access.get("inspect") is not True:
        return None
    projection = _reviewed_index(app, access["scope"])
    if not projection:
        return None
    return _eligible(projection[1])[1][access["scope"]["dataset"]]


def reconcile(pilot_root, iid, *, apply=False):
    """Explicit reconciliation only. No collection run, approval or historical row is updated."""
    if not offline_mode():
        raise TwscrapeImportError("Requires TARGETFORGE_OFFLINE=1")
    pilot = load_pilot_environment(pilot_root)
    verify_pilot_environment(pilot)
    mode = "rw" if apply else "ro"
    with (
        closing(
            sqlite3.connect(pilot.db_path.as_uri() + "?mode=" + mode, uri=True)
        ) as conn,
        conn,
    ):
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("BEGIN IMMEDIATE" if apply else "BEGIN")
        projection = _project(conn, pilot, iid)
        accounts, observations, _, summary = projection
        _require(accounts)
        if _indexed(conn, iid):
            _require(_matches(conn, iid, projection))
            return {"result": "unchanged", **summary}
        if not apply:
            return {"result": "preview", **summary}
        for statement in SCHEMA:
            conn.execute(statement)
        conn.executemany(
            "INSERT INTO restricted_member_accounts VALUES (?,?)", sorted(accounts)
        )
        conn.executemany(
            "INSERT INTO restricted_member_observations VALUES (?,?,?,?,?,?,?,?,?)",
            sorted(observations),
        )
        _require(_matches(conn, iid, projection))
        _require(conn.execute("PRAGMA foreign_key_check").fetchone() is None)
        _require(conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok")
        return {"result": "inserted", **summary}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pilot", required=True)
    parser.add_argument("--investigation", required=True)
    parser.add_argument(
        "--apply", action="store_true", help="Persist the verified restricted index"
    )
    args = parser.parse_args()
    try:
        print(
            json.dumps(
                reconcile(args.pilot, args.investigation, apply=args.apply), indent=2
            )
        )
    except (
        OSError,
        ValueError,
        TypeError,
        AttributeError,
        KeyError,
        RuntimeError,
        sqlite3.Error,
    ):
        parser.error(
            "Reconciliation refused. Check isolation, evidence, source and stored index."
        )
