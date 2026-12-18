"""Additive network storage. No writes to legacy evidence or interactions."""
import sqlite3

from .evidence import capture, digest, verify
from .models import NetworkBundle, NetworkSnapshot

_SCHEMA = (
    """CREATE TABLE IF NOT EXISTS network_attempts (
        subject_id TEXT NOT NULL, direction TEXT NOT NULL CHECK(direction IN ('followers','following')),
        investigation_id TEXT NOT NULL REFERENCES investigations(investigation_id) ON DELETE CASCADE,
        consent_sha256 TEXT NOT NULL UNIQUE, started_at TEXT NOT NULL,
        requested_limit INTEGER NOT NULL CHECK(requested_limit BETWEEN 1 AND 25),
        max_charge INTEGER NOT NULL CHECK(max_charge BETWEEN 1 AND 2),
        state TEXT NOT NULL CHECK(state IN ('reserved','timeout','transport_error','withheld','recorded')),
        snapshot_id TEXT UNIQUE, PRIMARY KEY(subject_id,direction),
        FOREIGN KEY(investigation_id,snapshot_id) REFERENCES network_snapshots
    )""",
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

    def attempt(self, subject, direction):
        with self.repo.transaction() as db:
            row = db.execute("SELECT * FROM network_attempts WHERE subject_id=? AND direction=?",
                             (subject, direction)).fetchone()
            return dict(row) if row else None

    def reserve(self, plan, started):
        # Commit before dispatch. Even a crash or timeout must not make this slot reusable.
        with self.repo.transaction() as db:
            db.execute("INSERT INTO network_attempts VALUES(?,?,?,?,?,?,?,'reserved',NULL)",
                       (plan.subject, plan.direction, plan.iid, plan.fingerprint, started.isoformat(),
                        plan.limit, plan.budget.maximum_possible_charge))

    def failed(self, fingerprint, state):
        if state not in {"timeout", "transport_error", "withheld"}:
            raise ValueError("Invalid terminal attempt state")
        with self.repo.transaction() as db:
            db.execute("UPDATE network_attempts SET state=? WHERE consent_sha256=? AND state='reserved'",
                       (state, fingerprint))

    @staticmethod
    def _check_binding(db, s):
        receipt = s.pilot
        row = db.execute(
            """SELECT 1 FROM network_attempts t JOIN accounts a ON a.investigation_id=t.investigation_id
               JOIN evidence e ON e.investigation_id=a.investigation_id AND e.evidence_id=a.evidence_id
               WHERE t.investigation_id=? AND t.subject_id=? AND t.direction=? AND t.snapshot_id=?
               AND t.state='recorded' AND t.consent_sha256=? AND t.started_at=?
               AND t.requested_limit=? AND t.max_charge=? AND a.account_id=t.subject_id
               AND a.protected=0 AND a.provider='xfetch-api-v1' AND e.provider=a.provider
               AND e.evidence_id=? AND e.content_sha256=?""",
            (s.investigation_id, s.subject_id, s.scope[0][1], s.snapshot_id,
             receipt.consent_sha256, s.started_at.isoformat(), receipt.limit, receipt.max_charge,
             receipt.profile_evidence_id, receipt.profile_content_sha256),
        ).fetchone()
        if not row:
            raise ValueError("Pilot does not match its approved attempt and profile")

    def save(self, bundle: NetworkBundle) -> None:
        bundle = verify(bundle)
        s = bundle.snapshot
        if s.provider == "x-cli-import":
            raise ValueError("Use the offline import store for file-backed snapshots")
        with self.repo.transaction() as db:
            db.execute("INSERT INTO network_snapshots VALUES(?,?,?,?)",
                       (s.investigation_id, s.snapshot_id, s.model_dump_json(), _manifest(bundle)))
            for table, rows in _rows(bundle):
                if rows:
                    params = ",".join("?" for _ in rows[0])
                    db.executemany(f"INSERT INTO {table} VALUES({params})", rows)

            if s.pilot:
                changed = db.execute(
                    "UPDATE network_attempts SET state='recorded',snapshot_id=? "
                    "WHERE consent_sha256=? AND state='reserved'",
                    (s.snapshot_id, s.pilot.consent_sha256),
                )
                if changed.rowcount != 1:
                    raise ValueError("Missing or spent reservation")
                self._check_binding(db, s)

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
            if snapshot.pilot:
                self._check_binding(db, snapshot)
            pages = db.execute("SELECT * FROM network_pages" + where, scope).fetchall()
            bundle = capture(snapshot, (r["raw"] for r in pages))
            if _manifest(bundle) != row[1]:
                raise ValueError("Network manifest or page evidence mismatch")
            for table, expected in _rows(bundle):
                actual = pages if table == "network_pages" else db.execute(f"SELECT * FROM {table}" + where, scope)
                if {tuple(r) for r in actual} != set(expected):
                    raise ValueError(f"Network integrity failure in {table}")
            return bundle
