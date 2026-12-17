"""Additive v6 network storage. No writes to legacy evidence or interactions."""
import sqlite3

from .evidence import capture, digest, verify
from .models import NetworkBundle, NetworkSnapshot

_SCHEMA = (
    """CREATE TABLE IF NOT EXISTS network_snapshots (
        investigation_id TEXT NOT NULL REFERENCES investigations(investigation_id) ON DELETE CASCADE,
        snapshot_id TEXT NOT NULL, snapshot_json TEXT NOT NULL, manifest_sha256 TEXT NOT NULL,
        PRIMARY KEY (investigation_id, snapshot_id)
    )""",
    """CREATE TABLE IF NOT EXISTS network_accounts (
        investigation_id TEXT NOT NULL, snapshot_id TEXT NOT NULL,
        account_id TEXT NOT NULL, username TEXT,
        PRIMARY KEY (investigation_id, snapshot_id, account_id),
        FOREIGN KEY (investigation_id, snapshot_id)
            REFERENCES network_snapshots ON DELETE CASCADE
    )""",
    """CREATE TABLE IF NOT EXISTS network_pages (
        investigation_id TEXT NOT NULL, snapshot_id TEXT NOT NULL, evidence_id TEXT NOT NULL UNIQUE,
        owner_id TEXT NOT NULL, direction TEXT NOT NULL CHECK(direction IN ('followers','following')),
        page_index INTEGER NOT NULL CHECK(page_index > 0),
        trace_json TEXT NOT NULL, raw BLOB NOT NULL, content_sha256 TEXT NOT NULL,
        metadata_sha256 TEXT NOT NULL, normalized_sha256 TEXT NOT NULL,
        PRIMARY KEY (investigation_id, snapshot_id, evidence_id),
        UNIQUE (investigation_id, snapshot_id, owner_id, direction, page_index),
        FOREIGN KEY (investigation_id, snapshot_id, owner_id)
            REFERENCES network_accounts ON DELETE CASCADE
    )""",
    """CREATE TABLE IF NOT EXISTS follow_observations (
        investigation_id TEXT NOT NULL, snapshot_id TEXT NOT NULL, evidence_id TEXT NOT NULL,
        follower_id TEXT NOT NULL, followed_id TEXT NOT NULL, retrieved_at TEXT NOT NULL,
        observed_at TEXT, followed_at TEXT, CHECK(follower_id <> followed_id),
        PRIMARY KEY (investigation_id, snapshot_id, evidence_id, follower_id, followed_id),
        FOREIGN KEY (investigation_id, snapshot_id, evidence_id) REFERENCES network_pages ON DELETE CASCADE,
        FOREIGN KEY (investigation_id, snapshot_id, follower_id) REFERENCES network_accounts ON DELETE CASCADE,
        FOREIGN KEY (investigation_id, snapshot_id, followed_id) REFERENCES network_accounts ON DELETE CASCADE
    )""",
    """CREATE INDEX IF NOT EXISTS idx_network_incoming
       ON follow_observations(investigation_id, snapshot_id, followed_id, follower_id)""",
    """CREATE INDEX IF NOT EXISTS idx_network_outgoing
       ON follow_observations(investigation_id, snapshot_id, follower_id, followed_id)""",
)


def migrate_network(conn: sqlite3.Connection) -> None:
    for statement in _SCHEMA:
        conn.execute(statement)


def _rows(bundle: NetworkBundle):
    scope = bundle.snapshot.investigation_id, bundle.snapshot.snapshot_id
    yield "network_accounts", [
        (*scope, a.account_id, a.username) for a in bundle.accounts
    ]
    yield "network_pages", [
        (*scope, p.evidence.evidence_id, p.trace.owner.account_id, p.trace.direction, p.trace.index,
         p.trace.model_dump_json(), p.raw, p.evidence.content_sha256, p.evidence.metadata_sha256,
         p.evidence.normalized_sha256) for p in bundle.pages
    ]
    yield "follow_observations", [
        (*scope, o.evidence_id, o.follower_id, o.followed_id, o.retrieved_at.isoformat(),
         o.observed_at.isoformat() if o.observed_at else None,
         o.followed_at.isoformat() if o.followed_at else None) for o in bundle.observations
    ]


def _manifest(bundle):
    return digest([bundle.snapshot.model_dump(mode="json"),
                   [p.evidence.metadata_sha256 for p in bundle.pages],
                   [item.model_dump(mode="json") for item in bundle.coverage]])


class NetworkStore:
    def __init__(self, repository):
        self.repo = repository

    def save(self, bundle: NetworkBundle) -> None:
        bundle = verify(bundle)
        s = bundle.snapshot
        if s.provider != "synthetic-v1":
            raise ValueError("Use the offline import store for file-backed snapshots")
        with self.repo.transaction() as db:
            db.execute("INSERT INTO network_snapshots VALUES(?,?,?,?)",
                       (s.investigation_id, s.snapshot_id, s.model_dump_json(), _manifest(bundle)))
            for table, rows in _rows(bundle):
                if rows:
                    params = ",".join("?" for _ in rows[0])
                    db.executemany(f"INSERT INTO {table} VALUES({params})", rows)

    def list_ids(self, investigation_id: str) -> list[str]:
        with self.repo.transaction() as db:
            # A server already running before v6 may still have a read-only v5 database.
            if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='network_snapshots'").fetchone():
                return []
            return [r[0] for r in db.execute(
                "SELECT snapshot_id FROM network_snapshots WHERE investigation_id=? ORDER BY snapshot_id",
                (investigation_id,),
            )]

    def load(self, investigation_id: str, snapshot_id: str) -> NetworkBundle:
        scope = investigation_id, snapshot_id
        where = " WHERE investigation_id=? AND snapshot_id=?"
        with self.repo.transaction() as db:
            db.execute("BEGIN")
            row = db.execute("SELECT snapshot_json,manifest_sha256 FROM network_snapshots" + where, scope).fetchone()
            if row is None:
                raise KeyError(snapshot_id)
            snapshot = NetworkSnapshot.model_validate_json(row[0])
            if (snapshot.investigation_id, snapshot.snapshot_id) != scope:
                raise ValueError("Network snapshot scope mismatch")
            pages = db.execute("SELECT * FROM network_pages" + where, scope).fetchall()
            bundle = capture(snapshot, (r["raw"] for r in pages))
            if _manifest(bundle) != row[1]:
                raise ValueError("Network manifest or page evidence mismatch")
            for table, expected in _rows(bundle):
                actual = pages if table == "network_pages" else db.execute(f"SELECT * FROM {table}" + where, scope)
                if {tuple(r) for r in actual} != set(expected):
                    raise ValueError(f"Network integrity failure in {table}")
            return bundle
