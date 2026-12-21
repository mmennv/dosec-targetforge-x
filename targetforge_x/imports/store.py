"""Atomic, immutable local imports. The SQLite BLOBs are the original files."""

import json
import re
from dataclasses import dataclass
from datetime import datetime, timezone

from ..network.analytics import analyze, build_follow_graph
from ..network.evidence import capture, digest
from ..network.models import NetworkBundle, NetworkSnapshot
from .content import content_graph, freshness, image_info, static_image, timeline
from .schema import MAX_FILE, numeric, provisional_profile, read_rows, timestamp

LIMITS = [
    "Local x-cli v0.5.0 format. Identity, scope and collection time are supplied claims.",
    "SHA-256 verifies retained file integrity against stored digests. No independent X verification.",
    "No pagination proof. Missing rows do not establish absence. Follows do not establish affiliation.",
    "A media slot is an attachment reference. File names and reposts do not establish ownership.",
]
LISTS = {"followers", "following"}


@dataclass(frozen=True)
class Upload:
    kind: str
    name: str
    raw: bytes
    owner: str | None = None


@dataclass(frozen=True)
class Preview:
    report: dict
    files: tuple[Upload, ...]
    network: NetworkBundle | None
    seal: str


def _validate(subject, files):
    if subject is None:
        if sorted(f.kind for f in files) not in (["profile"], ["avatar", "profile"]):
            raise ValueError("Partial snapshots allow one profile and an optional local avatar only")
    else:
        numeric(subject)
        if any(f.kind == "avatar" for f in files):
            raise ValueError("Avatar uploads require an isolated partial snapshot")
    if any(not isinstance(f.raw, bytes) for f in files):
        raise ValueError("Only uploaded bytes are accepted")
    if not 1 <= len(files) <= 24 or sum(len(f.raw) for f in files) > 20 * 1024 * 1024:
        raise ValueError("Choose 1–24 files up to 20 MiB total")
    slots = set()
    for f in files:
        if not 0 < len(f.raw) <= MAX_FILE:
            raise ValueError("Expected nonempty uploaded bytes up to 5 MiB")
        if (
            not isinstance(f.name, str)
            or not re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9 _.-]{0,119}", f.name)
            or ".." in f.name
        ):
            raise ValueError("Only plain upload names are supported")
        if f.kind not in LISTS | {"profile", "timeline", "media", "photo", "avatar"}:
            raise ValueError("Unexpected import type")
        if f.kind not in {"photo","avatar"} and not f.name.lower().endswith((".json", ".jsonl")):
            raise ValueError("Expected .json or .jsonl")
        if f.kind in LISTS:
            numeric(f.owner)
        elif f.owner is not None:
            raise ValueError("Unexpected list owner")
        slot = f.kind, f.name if f.kind == "photo" else f.owner
        if slot in slots:
            raise ValueError("Duplicate file slot")
        slots.add(slot)


def preview(subject, uploads, collected_at=None, *, imported_at=None, companion=None):
    files = tuple(uploads)
    _validate(subject, files)
    files = tuple(sorted(files, key=lambda f: (f.owner or "", f.kind, f.name)))
    collected_at = timestamp(collected_at)
    now = timestamp(imported_at) if imported_at is not None else datetime.now(timezone.utc).isoformat()
    if collected_at and datetime.fromisoformat(collected_at) > datetime.fromisoformat(now):
        raise ValueError("Collection cannot follow import")
    identity = digest([subject, collected_at, [(f.kind, f.owner, digest(f.raw)) for f in files]])
    source_url = None
    if companion is not None:
        from .companion import Receipt
        if collected_at is not None:
            raise ValueError("Companion time must come from its receipt")
        run = Receipt.model_validate_json(json.dumps(companion))
        source_url = run.validate_output(subject, files, now)
        companion = run.model_dump(mode="json")
        identity = digest([identity, companion])
    partial = subject is None
    sid = "local_" + identity
    if partial:
        fmt, provisional = provisional_profile(next(f.raw for f in files if f.kind == "profile"))
        source_url = provisional.sources[0]
        iid = f"partial_{provisional.id}_{identity}"
    else:
        iid = "import_" + subject
    report = dict(
        schema="x-cli-import-v1",
        source="x-cli local export",
        investigation_id=iid,
        subject_id=subject,
        snapshot_id=sid,
        imported_at=now,
        declared_collected_at=collected_at,
        limitations=LIMITS.copy(),
        evidence=[],
        warnings=[],
        profile=None,
        posts=[],
        media=[],
        coverage=[],
        members=[],
        network=None,
        follow_graph=None,
        network_evidence=[],
    )
    if companion:
        report.update(source="x-cli public page companion", companion=companion)
        report["limitations"][0] = (
            "Restricted x-cli v0.5.0 web output. Times bound local execution. "
            "One public page may be ranked or incomplete. No raw HTTP capture."
        )
    lists = [f for f in files if f.kind in LISTS]
    network = None
    refs = {}
    if lists:
        instant = datetime.fromisoformat(now)
        snapshot = NetworkSnapshot(
            provider="x-cli-import",
            version="x-cli-network-v1",
            investigation_id=iid,
            snapshot_id=sid,
            subject_id=subject,
            started_at=instant,
            finished_at=instant,
            scope=tuple((f.owner, f.kind) for f in lists),
        )
        network = capture(snapshot, (f.raw for f in lists))
        report["network"] = analyze(network)
        report["follow_graph"] = build_follow_graph(network)
        report["coverage"] = [c.model_dump() for c in network.coverage]
        report["network_evidence"] = [
            dict(p.evidence.model_dump(), trace=p.trace.model_dump(mode="json")) for p in network.pages
        ]
        refs = {(p.trace.owner.account_id, p.trace.direction): p.evidence for p in network.pages}
        report["warnings"].append(
            "List owners are operator declarations. File receipt time is not a follow date."
        )
    slots, standalone = {}, []

    def receipt(f, eid, fmt, normalized, **details):
        item = dict(
            evidence_id=eid,
            name=f.name,
            kind=f.kind,
            owner=f.owner,
            format=fmt,
            schema_valid=True,
            size=len(f.raw),
            content_sha256=digest(f.raw),
            normalized_sha256=digest(normalized),
            source_url=None if f.kind == "avatar" else source_url,
            retrieved_at=companion["finished_at"] if companion else (collected_at if partial else now),
            **details,
        )
        if partial:
            item["imported_at"] = now
            if f.kind == "avatar":
                item["retrieved_at"] = None
        item["metadata_sha256"] = digest([iid, sid, collected_at, item])
        report["evidence"].append(item)

    if partial:
        report.update(
            schema="x-cli-partial-v1", completeness="PARTIAL", provisional_handle=provisional.id,
            content_graph=None, freshness=None,
            limitations=[
                "Provisional handle only. No verified numeric account ID or links to other snapshots.",
                "No posts or member lists collected. Missing counts are unknown.",
                "The hashes verify local integrity. They do not authenticate the source.",
            ],
        )
        if not companion:
            report["limitations"].append("Uploaded metadata. Capture time is unknown unless declared.")
        else:
            report["limitations"].append("The approved request ID scope does not identify this result.")
        for f in files:
            eid = "file_" + digest([sid, f.kind])
            if f.kind == "profile":
                normalized = report["profile"] = dict(
                    provisional.model_dump(exclude_none=True), evidence_id=eid
                )
                receipt(f, eid, fmt, normalized, input_rows=1, coverage="partial")
            else:
                if not provisional.profile_image:
                    raise ValueError("No profile image reference in this export")
                image = static_image(f.name, f.raw)
                report["avatar"] = dict(image, evidence_id=eid)
                report["limitations"].append("Local image supplied by the analyst. Attribution unverified.")
                receipt(f, eid, image["mime"], image)
        return Preview(report, files, None, digest(report))

    for f in files:
        if f.kind == "photo":
            continue
        eid = "file_" + digest([sid, f.kind])
        fmt, records, error = read_rows(f.raw, f.kind)
        if error or any(getattr(r, "missed", []) for r in records):
            report["warnings"].append(f"{f.name} contains a failure or missed surface. Coverage is partial.")
        if f.kind == "profile":
            if len(records) != 1 or records[0].rest_id != subject:
                raise ValueError("Profile must contain one matching numeric rest_id")
            normalized = report["profile"] = dict(records[0].model_dump(exclude_none=True), evidence_id=eid)
        elif f.kind == "timeline":
            posts, slots = timeline(records, eid)
            normalized = report["posts"] = posts
            if any(p["timeline_entry"] and (p.get("author") or {}).get("rest_id") != subject for p in posts):
                report["warnings"].append(
                    "Some actors differ from or cannot confirm the declared subject. Review attribution."
                )
        elif f.kind == "media":
            normalized = standalone = [
                dict(r.model_dump(exclude_none=True), evidence_id=eid) for r in records
            ]
            report["warnings"].append("Standalone media has no explicit post reference and stays unlinked.")
        else:
            ref = refs[f.owner, f.kind]
            eid = ref.evidence_id
            normalized = [
                dict(r.model_dump(exclude_none=True), owner=f.owner, display_name=r.name, evidence_id=eid)
                for r in records
            ]
            report["members"].extend(normalized)
        receipt(
            f,
            eid,
            fmt,
            normalized,
            input_rows=len(records),
            failure_code=error,
            coverage="partial"
            if error or any(getattr(r, "missed", []) or (f.kind in LISTS and not r.rest_id) for r in records)
            else "unknown",
        )
    for f in files:
        if f.kind == "photo":
            info = image_info(f.name, f.raw, slots)
            eid = "photo_" + digest([sid, f.name])
            slots[info["post_id"], info["position"]]["file"] = dict(info, evidence_id=eid)
            receipt(f, eid, info["mime"], info)
    report["media"] = list(slots.values()) + standalone
    report["content_graph"] = content_graph(report["posts"], report["media"])
    report["freshness"] = freshness(report["posts"])
    if report["freshness"]["ranked_sample"]:
        report["warnings"].append("Ranked sample. The newest observed date cannot establish recency on X.")
    if any(m["type"] == "photo" and "file" not in m for m in slots.values()):
        report["warnings"].append("Some photos have metadata only. No external files were requested.")
    return Preview(report, files, network, digest(report))


def migrate_imports(db):
    db.execute("""CREATE TABLE IF NOT EXISTS import_snapshots(
        investigation_id TEXT NOT NULL, snapshot_id TEXT NOT NULL, imported_at TEXT NOT NULL,
        collected_at TEXT, report_json TEXT NOT NULL, manifest_sha256 TEXT NOT NULL,
        PRIMARY KEY(investigation_id, snapshot_id))""")
    db.execute("""CREATE TABLE IF NOT EXISTS import_files(
        investigation_id TEXT NOT NULL, snapshot_id TEXT NOT NULL, evidence_id TEXT NOT NULL,
        kind TEXT NOT NULL, owner TEXT, name TEXT NOT NULL, raw BLOB NOT NULL,
        content_sha256 TEXT NOT NULL, normalized_sha256 TEXT NOT NULL, metadata_sha256 TEXT NOT NULL,
        PRIMARY KEY(investigation_id, snapshot_id, evidence_id),
        FOREIGN KEY(investigation_id, snapshot_id) REFERENCES import_snapshots)""")


def _file_rows(batch):
    by_slot = {(f.kind, f.owner, f.name): f for f in batch.files}
    for r in batch.report["evidence"]:
        f = by_slot[r["kind"], r["owner"], r["name"]]
        yield (
            r["evidence_id"],
            f.kind,
            f.owner,
            f.name,
            f.raw,
            r["content_sha256"],
            r["normalized_sha256"],
            r["metadata_sha256"],
        )


def replay(batch):
    r = batch.report
    rebuilt = preview(r["subject_id"], batch.files, r["declared_collected_at"], imported_at=r["imported_at"],
                      companion=r.get("companion"))
    if rebuilt != batch or digest(r) != batch.seal:
        raise ValueError("Import integrity check failed")
    return rebuilt


class ImportStore:
    def __init__(self, repository):
        self.repo = repository

    def save(self, batch, *, permitted=False):
        if permitted is not True:
            raise ValueError("Permission to import the files is required")
        batch = replay(batch)
        r = batch.report
        scope = r["investigation_id"], r["snapshot_id"]
        with self.repo.transaction() as db:
            db.execute(
                "INSERT INTO import_snapshots VALUES (?,?,?,?,?,?)",
                (*scope, r["imported_at"], r["declared_collected_at"], json.dumps(r), batch.seal),
            )
            db.executemany(
                "INSERT INTO import_files VALUES (?,?,?,?,?,?,?,?,?,?)",
                ((*scope, *row) for row in _file_rows(batch)),
            )
        return scope

    def index(self):
        with self.repo.transaction() as db:
            return [
                tuple(r)
                for r in db.execute(
                    "SELECT investigation_id,snapshot_id,imported_at FROM import_snapshots ORDER BY imported_at DESC"
                )
            ]

    def load(self, iid, sid):
        scope = iid, sid
        with self.repo.transaction() as db:
            db.execute("BEGIN")
            row = db.execute(
                "SELECT * FROM import_snapshots WHERE investigation_id=? AND snapshot_id=?", scope
            ).fetchone()
            if row is None:
                raise KeyError(sid)
            stored = [
                tuple(r)[2:]
                for r in db.execute(
                    "SELECT * FROM import_files WHERE investigation_id=? AND snapshot_id=?", scope
                )
            ]
        try:
            retained = json.loads(row["report_json"])
            batch = preview(
                None if iid.startswith("partial_") else iid.removeprefix("import_"),
                [Upload(k, n, b, o) for _, k, o, n, b, *_ in stored],
                row["collected_at"],
                imported_at=row["imported_at"],
                companion=retained.get("companion"),
            )
            r = batch.report
            if (
                scope != (r["investigation_id"], r["snapshot_id"])
                or row["manifest_sha256"] != batch.seal
                or digest(retained) != batch.seal
                or set(stored) != set(_file_rows(batch))
            ):
                raise ValueError("Integrity mismatch")
        except (ValueError, TypeError, KeyError, RecursionError, AttributeError):
            raise ValueError("Import evidence failed verification") from None
        return batch
