"""SQLite persistence layer with investigation isolation and evidence linkage."""

from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable, Iterator, Optional

from ..models.entities import PageTrace
from ..network.storage import migrate_network
from ..imports.store import migrate_imports
from ..models import (
    Account,
    Affiliation,
    CollectionRun,
    EvidenceRecord,
    Finding,
    Interaction,
    Investigation,
    InvestigationStatus,
    Media,
    Mention,
    Organization,
    Post,
)

SCHEMA_SQL = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS investigations (
    investigation_id TEXT PRIMARY KEY,
    target_username TEXT NOT NULL,
    target_url TEXT,
    requested_limit INTEGER NOT NULL,
    scope TEXT,
    status TEXT NOT NULL,
    provider TEXT,
    created_at TEXT NOT NULL,
    completed_at TEXT,
    notes_json TEXT NOT NULL DEFAULT '[]'
);

CREATE TABLE IF NOT EXISTS collection_runs (
    run_id TEXT PRIMARY KEY,
    investigation_id TEXT NOT NULL REFERENCES investigations(investigation_id) ON DELETE CASCADE,
    provider TEXT,
    status TEXT NOT NULL,
    error_code TEXT,
    error_message TEXT,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    requested_limit INTEGER NOT NULL,
    accounts_collected INTEGER NOT NULL DEFAULT 0,
    posts_collected INTEGER NOT NULL DEFAULT 0,
    interactions_collected INTEGER NOT NULL DEFAULT 0,
    evidence_collected INTEGER NOT NULL DEFAULT 0,
    limitations_json TEXT NOT NULL DEFAULT '[]'
);
CREATE INDEX IF NOT EXISTS idx_runs_investigation ON collection_runs(investigation_id);

-- Durable per-operation checkpoints for bounded collections. Raw provider
-- bytes are stored separately and verified against the recorded SHA-256
-- before any completed operation is replayed. No credentials are stored.
CREATE TABLE IF NOT EXISTS collection_checkpoints (
    checkpoint_id TEXT PRIMARY KEY,
    investigation_id TEXT NOT NULL REFERENCES investigations(investigation_id) ON DELETE CASCADE,
    run_id TEXT,
    provider TEXT NOT NULL,
    target_username TEXT NOT NULL,
    fingerprint TEXT NOT NULL,
    status TEXT NOT NULL,
    state_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_checkpoints_investigation
    ON collection_checkpoints(investigation_id, updated_at);
CREATE TABLE IF NOT EXISTS collection_checkpoint_responses (
    checkpoint_id TEXT NOT NULL REFERENCES collection_checkpoints(checkpoint_id) ON DELETE CASCADE,
    operation TEXT NOT NULL,
    raw_sha256 TEXT NOT NULL,
    byte_size INTEGER NOT NULL,
    raw_body BLOB NOT NULL,
    response_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (checkpoint_id, operation)
);

CREATE TABLE IF NOT EXISTS evidence (
    evidence_id TEXT PRIMARY KEY,
    investigation_id TEXT NOT NULL REFERENCES investigations(investigation_id) ON DELETE CASCADE,
    provider TEXT NOT NULL,
    source_url TEXT NOT NULL,
    endpoint TEXT NOT NULL,
    retrieved_at TEXT NOT NULL,
    http_status INTEGER,
    content_type TEXT,
    content_sha256 TEXT NOT NULL,
    byte_size INTEGER NOT NULL,
    stored_path TEXT NOT NULL,
    entity_refs_json TEXT NOT NULL DEFAULT '[]',
    missing_fields_json TEXT NOT NULL DEFAULT '[]',
    verification_status TEXT NOT NULL,
    request_metadata_json TEXT NOT NULL DEFAULT '{}',
    notes_json TEXT NOT NULL DEFAULT '[]'
);
CREATE INDEX IF NOT EXISTS idx_evidence_investigation ON evidence(investigation_id);

CREATE TABLE IF NOT EXISTS accounts (
    investigation_id TEXT NOT NULL REFERENCES investigations(investigation_id) ON DELETE CASCADE,
    record_key TEXT NOT NULL,
    platform TEXT NOT NULL DEFAULT 'x',
    account_id TEXT,
    username TEXT,
    display_name TEXT,
    bio TEXT,
    website TEXT,
    location TEXT,
    organization_references_json TEXT NOT NULL DEFAULT '[]',
    affiliations_json TEXT NOT NULL DEFAULT '[]',
    metrics_json TEXT NOT NULL DEFAULT '{}',
    verified INTEGER,
    verification_type TEXT,
    profile_image_url TEXT,
    banner_url TEXT,
    created_at TEXT,
    source_url TEXT,
    collected_at TEXT NOT NULL,
    provider TEXT NOT NULL,
    evidence_id TEXT REFERENCES evidence(evidence_id) ON DELETE SET NULL,
    missing_fields_json TEXT NOT NULL DEFAULT '[]',
    blue_verified INTEGER,
    protected INTEGER,
    identity_verified INTEGER,
    pinned_post_ids_json TEXT NOT NULL DEFAULT '[]',
    bio_urls_json TEXT NOT NULL DEFAULT '[]',
    PRIMARY KEY (investigation_id, record_key)
);

CREATE TABLE IF NOT EXISTS posts (
    investigation_id TEXT NOT NULL REFERENCES investigations(investigation_id) ON DELETE CASCADE,
    post_id TEXT NOT NULL,
    canonical_url TEXT,
    author_account_id TEXT,
    author_username TEXT,
    text TEXT,
    created_at TEXT,
    collected_at TEXT NOT NULL,
    provider TEXT NOT NULL,
    lang TEXT,
    conversation_id TEXT,
    hashtags_json TEXT NOT NULL DEFAULT '[]',
    urls_json TEXT NOT NULL DEFAULT '[]',
    domains_json TEXT NOT NULL DEFAULT '[]',
    mentions_json TEXT NOT NULL DEFAULT '[]',
    metrics_json TEXT NOT NULL DEFAULT '{}',
    in_reply_to_post_id TEXT,
    quoted_post_id TEXT,
    reposted_post_id TEXT,
    possibly_sensitive INTEGER,
    is_quote INTEGER,
    is_retweet INTEGER,
    source_url TEXT,
    evidence_id TEXT REFERENCES evidence(evidence_id) ON DELETE SET NULL,
    missing_fields_json TEXT NOT NULL DEFAULT '[]',
    PRIMARY KEY (investigation_id, post_id)
);

CREATE TABLE IF NOT EXISTS media (
    investigation_id TEXT NOT NULL REFERENCES investigations(investigation_id) ON DELETE CASCADE,
    post_id TEXT NOT NULL,
    media_key TEXT NOT NULL,
    media_type TEXT NOT NULL,
    url TEXT,
    preview_url TEXT,
    width INTEGER,
    height INTEGER,
    variants_json TEXT NOT NULL DEFAULT '[]',
    alt_text TEXT,
    source_url TEXT,
    evidence_id TEXT REFERENCES evidence(evidence_id) ON DELETE SET NULL,
    PRIMARY KEY (investigation_id, post_id, media_key),
    FOREIGN KEY (investigation_id, post_id) REFERENCES posts(investigation_id, post_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS organizations (
    investigation_id TEXT NOT NULL REFERENCES investigations(investigation_id) ON DELETE CASCADE,
    organization_id TEXT NOT NULL,
    name TEXT NOT NULL,
    domains_json TEXT NOT NULL DEFAULT '[]',
    account_ids_json TEXT NOT NULL DEFAULT '[]',
    evidence_ids_json TEXT NOT NULL DEFAULT '[]',
    verification_status TEXT NOT NULL,
    source_urls_json TEXT NOT NULL DEFAULT '[]',
    PRIMARY KEY (investigation_id, organization_id)
);

CREATE TABLE IF NOT EXISTS interactions (
    investigation_id TEXT NOT NULL REFERENCES investigations(investigation_id) ON DELETE CASCADE,
    interaction_id TEXT NOT NULL,
    source_entity TEXT NOT NULL,
    target_entity TEXT NOT NULL,
    relationship_type TEXT NOT NULL,
    source_post_id TEXT,
    target_post_id TEXT,
    evidence_ids_json TEXT NOT NULL DEFAULT '[]',
    source_urls_json TEXT NOT NULL DEFAULT '[]',
    verification_status TEXT NOT NULL,
    source_published_at TEXT,
    retrieved_at TEXT,
    analyst_verified_at TEXT,
    PRIMARY KEY (investigation_id, interaction_id)
);

CREATE TABLE IF NOT EXISTS findings (
    investigation_id TEXT NOT NULL REFERENCES investigations(investigation_id) ON DELETE CASCADE,
    finding_id TEXT NOT NULL,
    classification TEXT NOT NULL,
    title TEXT NOT NULL,
    description TEXT NOT NULL,
    evidence_ids_json TEXT NOT NULL DEFAULT '[]',
    source_urls_json TEXT NOT NULL DEFAULT '[]',
    analyst_review_required INTEGER NOT NULL DEFAULT 1,
    recommendation TEXT,
    limitations_json TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL,
    PRIMARY KEY (investigation_id, finding_id)
);

-- Local guard log for deliberate live starts: prevents accidental repeat
-- submissions with the same idempotency key and supports a short cooldown.
-- Contains no credentials and no provider response data.
CREATE TABLE IF NOT EXISTS live_action_log (
    idempotency_key TEXT PRIMARY KEY,
    investigation_id TEXT,
    target_username TEXT NOT NULL,
    provider TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_live_action_username
    ON live_action_log(target_username, created_at);
"""


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def _loads(value: Optional[str], default: Any) -> Any:
    if not value:
        return default
    return json.loads(value)


def _iso(value: Optional[datetime]) -> Optional[str]:
    return value.isoformat() if value is not None else None


def _dt(value: Optional[str]) -> Optional[datetime]:
    return datetime.fromisoformat(value) if value else None


# Columns added after the initial Phase 1 schema. ``initialize`` applies these
# idempotently with ALTER TABLE so an existing local database keeps its rows.
_COLUMN_MIGRATIONS: dict[str, dict[str, str]] = {
    "evidence": {
        "run_id": "TEXT REFERENCES collection_runs(run_id)",
        "page_index": "INTEGER CHECK(page_index >= 0)",
        "page_json": "TEXT",
        "representation": "TEXT NOT NULL DEFAULT 'legacy_unknown'",
        "serialization": "TEXT",
        "metadata_sha256": "TEXT",
    },
    "accounts": {
        "blue_verified": "INTEGER",
        "protected": "INTEGER",
        "identity_verified": "INTEGER",
        "pinned_post_ids_json": "TEXT NOT NULL DEFAULT '[]'",
        "bio_urls_json": "TEXT NOT NULL DEFAULT '[]'",
        "profile_entities_json": "TEXT NOT NULL DEFAULT '{}'",
    },
    "findings": {"verified_at": "TEXT"},
    "investigations": {"dataset_limits_json": "TEXT NOT NULL DEFAULT '{}'"},
    "collection_runs": {"datasets_json": "TEXT NOT NULL DEFAULT '[]'"},
    "posts": {
        "text_source": "TEXT",
        "references_json": "TEXT NOT NULL DEFAULT '[]'",
        "published_at": "TEXT GENERATED ALWAYS AS (created_at) VIRTUAL",
        "retrieved_at": "TEXT GENERATED ALWAYS AS (collected_at) VIRTUAL",
        "possibly_sensitive": "INTEGER",
        "is_quote": "INTEGER",
        "is_retweet": "INTEGER",
    },
    "media": {
        "alt_text": "TEXT", "duration_millis": "INTEGER", "aspect_ratio_json": "TEXT",
        "source_user_id": "TEXT", "source_status_id": "TEXT",
    },
    "interactions": {
        "source_published_at": "TEXT",
        "retrieved_at": "TEXT",
        "analyst_verified_at": "TEXT",
        "observed_at": "TEXT",
        "published_at": "TEXT GENERATED ALWAYS AS (source_published_at) VIRTUAL",
        "verified_at": "TEXT GENERATED ALWAYS AS (analyst_verified_at) VIRTUAL",
    },
}


def account_record_key(account: Account) -> str:
    if account.account_id:
        return f"id:{account.account_id}"
    if account.username:
        return f"username:{account.username.casefold()}"
    raise ValueError("Account requires account_id or username for storage")


def _check_evidence_scope(
    conn: sqlite3.Connection, investigation_id: str, refs: Iterable[str | None],
) -> None:
    """Single-column SQLite foreign keys cannot enforce investigation ownership."""
    for ref in set(refs):
        if ref is not None and not conn.execute(
            "SELECT 1 FROM evidence WHERE investigation_id=? AND evidence_id=?",
            (investigation_id, ref),
        ).fetchone():
            raise ValueError("Evidence outside investigation")


class Repository:
    """Thin SQLite repository. Each operation opens a short-lived connection."""

    def __init__(self, db_path: str | Path) -> None:
        self.db_path = Path(db_path).expanduser().resolve()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.initialize()

    def _open(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=30.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        return conn

    def initialize(self) -> None:
        conn = self._open()
        try:
            conn.executescript(SCHEMA_SQL)
            conn.execute("BEGIN IMMEDIATE")
            self._apply_migrations(conn)
            conn.commit()
        finally:
            conn.close()

    @staticmethod
    def _apply_migrations(conn: sqlite3.Connection) -> None:
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        if version < 3:
            # Earlier releases mixed collection and event time. Preserve the
            # original column for audit without presenting it as an event.
            names = {row[1] for row in conn.execute("PRAGMA table_info(interactions)")}
            if "observed_at" in names and "legacy_observed_at" not in names:
                conn.execute("ALTER TABLE interactions RENAME COLUMN observed_at TO legacy_observed_at")
        for table, columns in _COLUMN_MIGRATIONS.items():
            existing = {
                row[1] for row in conn.execute(f"PRAGMA table_xinfo({table})").fetchall()
            }
            for column, definition in columns.items():
                if column not in existing:
                    conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")

        conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_response_order "
                     "ON evidence(run_id, page_index) WHERE run_id IS NOT NULL")
        migrate_network(conn)
        migrate_imports(conn)
        if version < 8:
            conn.execute("PRAGMA user_version = 8")

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        conn = self._open()
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    # ------------------------------------------------------------------
    # Investigations
    # ------------------------------------------------------------------
    def create_investigation(self, inv: Investigation, *, conn: Optional[sqlite3.Connection] = None) -> Investigation:
        def _do(c: sqlite3.Connection) -> None:
            c.execute(
                """INSERT INTO investigations
                   (investigation_id, target_username, target_url, requested_limit, dataset_limits_json,
                    scope, status, provider, created_at, completed_at, notes_json)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    inv.investigation_id, inv.target_username, inv.target_url, inv.requested_limit,
                    _json(inv.dataset_limits), inv.scope, inv.status.value, inv.provider,
                    _iso(inv.created_at), _iso(inv.completed_at), _json(inv.notes),
                ),
            )

        if conn is not None:
            _do(conn)
        else:
            with self.transaction() as c:
                _do(c)
        return inv

    def get_investigation(self, investigation_id: str) -> Optional[Investigation]:
        with self.transaction() as conn:
            row = conn.execute(
                "SELECT * FROM investigations WHERE investigation_id = ?", (investigation_id,)
            ).fetchone()
        return self._investigation(row) if row else None

    def list_investigations(self) -> list[Investigation]:
        with self.transaction() as conn:
            rows = conn.execute("SELECT * FROM investigations ORDER BY created_at DESC").fetchall()
        return [self._investigation(row) for row in rows]

    def update_investigation(
        self,
        investigation_id: str,
        *,
        status: Optional[InvestigationStatus] = None,
        provider: Optional[str] = None,
        completed_at: Optional[datetime] = None,
        notes: Optional[list[str]] = None,
        conn: Optional[sqlite3.Connection] = None,
    ) -> None:
        if conn is None:
            inv = self.get_investigation(investigation_id)
        else:
            row = conn.execute("SELECT * FROM investigations WHERE investigation_id = ?",
                               (investigation_id,)).fetchone()
            inv = self._investigation(row) if row else None
        if inv is None:
            raise KeyError(investigation_id)
        new_status = status or inv.status
        new_provider = provider if provider is not None else inv.provider
        new_completed = completed_at if completed_at is not None else inv.completed_at
        new_notes = notes if notes is not None else inv.notes
        sql = (
            "UPDATE investigations SET status = ?, provider = ?, completed_at = ?, notes_json = ? "
            "WHERE investigation_id = ?"
        )
        params = (new_status.value, new_provider, _iso(new_completed), _json(new_notes), investigation_id)

        def _do(c: sqlite3.Connection) -> None:
            c.execute(sql, params)

        if conn is not None:
            _do(conn)
        else:
            with self.transaction() as c:
                _do(c)

    @staticmethod
    def _investigation(row: sqlite3.Row) -> Investigation:
        return Investigation(
            investigation_id=row["investigation_id"],
            target_username=row["target_username"],
            target_url=row["target_url"],
            requested_limit=row["requested_limit"],
            dataset_limits=_loads(row["dataset_limits_json"], {}) if "dataset_limits_json" in row.keys() else {},
            scope=row["scope"],
            status=InvestigationStatus(row["status"]),
            provider=row["provider"],
            created_at=_dt(row["created_at"]),
            completed_at=_dt(row["completed_at"]),
            notes=_loads(row["notes_json"], []),
        )

    # ------------------------------------------------------------------
    # Collection runs
    # ------------------------------------------------------------------
    def save_collection_run(self, run: CollectionRun, *, conn: Optional[sqlite3.Connection] = None) -> CollectionRun:
        def _do(c: sqlite3.Connection) -> None:
            if c.execute(
                "SELECT 1 FROM collection_runs WHERE run_id=? AND investigation_id<>?",
                (run.run_id, run.investigation_id),
            ).fetchone():
                raise ValueError("Collection run outside investigation")
            c.execute(
                """INSERT INTO collection_runs
                   (run_id, investigation_id, provider, status, error_code, error_message, started_at,
                    finished_at, requested_limit, accounts_collected, posts_collected,
                    interactions_collected, evidence_collected, datasets_json, limitations_json)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(run_id) DO UPDATE SET
                    provider=excluded.provider, status=excluded.status, error_code=excluded.error_code,
                    error_message=excluded.error_message, finished_at=excluded.finished_at,
                    accounts_collected=excluded.accounts_collected, posts_collected=excluded.posts_collected,
                    interactions_collected=excluded.interactions_collected,
                    evidence_collected=excluded.evidence_collected, datasets_json=excluded.datasets_json,
                    limitations_json=excluded.limitations_json""",
                (
                    run.run_id, run.investigation_id, run.provider, run.status.value, run.error_code,
                    run.error_message, _iso(run.started_at), _iso(run.finished_at), run.requested_limit,
                    run.accounts_collected, run.posts_collected, run.interactions_collected,
                    run.evidence_collected, _json(run.datasets), _json(run.limitations),
                ),
            )

        if conn is not None:
            _do(conn)
        else:
            with self.transaction() as c:
                _do(c)
        return run

    def list_collection_runs(self, investigation_id: str) -> list[CollectionRun]:
        with self.transaction() as conn:
            rows = conn.execute(
                "SELECT * FROM collection_runs WHERE investigation_id = ? ORDER BY started_at ASC",
                (investigation_id,),
            ).fetchall()
        return [self._collection_run(row) for row in rows]

    @staticmethod
    def _collection_run(row: sqlite3.Row) -> CollectionRun:
        from ..models import CollectionStatus

        return CollectionRun(
            run_id=row["run_id"],
            investigation_id=row["investigation_id"],
            provider=row["provider"],
            status=CollectionStatus(row["status"]),
            error_code=row["error_code"],
            error_message=row["error_message"],
            started_at=_dt(row["started_at"]),
            finished_at=_dt(row["finished_at"]),
            requested_limit=row["requested_limit"],
            accounts_collected=row["accounts_collected"],
            posts_collected=row["posts_collected"],
            interactions_collected=row["interactions_collected"],
            evidence_collected=row["evidence_collected"],
            datasets=_loads(row["datasets_json"], []) if "datasets_json" in row.keys() else [],
            limitations=_loads(row["limitations_json"], []),
        )

    # ------------------------------------------------------------------
    # Durable collection checkpoints
    # ------------------------------------------------------------------
    def insert_checkpoint_row(
        self,
        *,
        checkpoint_id: str,
        investigation_id: str,
        run_id: Optional[str],
        provider: str,
        target_username: str,
        fingerprint: str,
        status: str,
        state_json: str,
        created_at: str,
        updated_at: str,
        conn: Optional[sqlite3.Connection] = None,
    ) -> None:
        def _do(c: sqlite3.Connection) -> None:
            c.execute(
                """INSERT INTO collection_checkpoints
                   (checkpoint_id, investigation_id, run_id, provider, target_username,
                    fingerprint, status, state_json, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    checkpoint_id, investigation_id, run_id, provider, target_username,
                    fingerprint, status, state_json, created_at, updated_at,
                ),
            )

        if conn is not None:
            _do(conn)
        else:
            with self.transaction() as c:
                _do(c)

    def update_checkpoint_row(
        self,
        *,
        checkpoint_id: str,
        investigation_id: str,
        run_id: Optional[str],
        provider: str,
        target_username: str,
        fingerprint: str,
        status: str,
        state_json: str,
        created_at: str,
        updated_at: str,
        conn: Optional[sqlite3.Connection] = None,
    ) -> None:
        def _do(c: sqlite3.Connection) -> None:
            cur = c.execute(
                """UPDATE collection_checkpoints
                   SET run_id=?, status=?, state_json=?, updated_at=?
                   WHERE checkpoint_id=? AND investigation_id=? AND provider=?
                     AND target_username=? AND fingerprint=?""",
                (
                    run_id, status, state_json, updated_at, checkpoint_id,
                    investigation_id, provider, target_username, fingerprint,
                ),
            )
            if cur.rowcount != 1:
                raise ValueError("Checkpoint update did not match exactly one stored row")

        if conn is not None:
            _do(conn)
        else:
            with self.transaction() as c:
                _do(c)

    def get_checkpoint_row(self, checkpoint_id: str) -> Optional[dict[str, Any]]:
        with self.transaction() as conn:
            row = conn.execute(
                "SELECT * FROM collection_checkpoints WHERE checkpoint_id = ?",
                (checkpoint_id,),
            ).fetchone()
        return dict(row) if row else None

    def list_checkpoints(self, investigation_id: str) -> list[dict[str, Any]]:
        with self.transaction() as conn:
            rows = conn.execute(
                "SELECT * FROM collection_checkpoints WHERE investigation_id = ? "
                "ORDER BY created_at ASC, checkpoint_id ASC",
                (investigation_id,),
            ).fetchall()
        return [dict(row) for row in rows]

    def latest_resumable_checkpoint(self, investigation_id: str) -> Optional[dict[str, Any]]:
        with self.transaction() as conn:
            row = conn.execute(
                "SELECT * FROM collection_checkpoints WHERE investigation_id = ? "
                "AND status IN ('active', 'resumable') "
                "ORDER BY updated_at DESC, created_at DESC, checkpoint_id DESC LIMIT 1",
                (investigation_id,),
            ).fetchone()
        return dict(row) if row else None

    def put_checkpoint_response_row(
        self,
        *,
        checkpoint_id: str,
        operation: str,
        raw_sha256: str,
        byte_size: int,
        raw_body: bytes,
        response_json: str,
        created_at: str,
        conn: Optional[sqlite3.Connection] = None,
    ) -> None:
        def _do(c: sqlite3.Connection) -> None:
            existing = c.execute(
                "SELECT raw_sha256, byte_size, raw_body FROM collection_checkpoint_responses "
                "WHERE checkpoint_id=? AND operation=?",
                (checkpoint_id, operation),
            ).fetchone()
            if existing is not None:
                if (
                    existing["raw_sha256"] != raw_sha256
                    or int(existing["byte_size"]) != byte_size
                    or bytes(existing["raw_body"]) != raw_body
                ):
                    raise ValueError("Checkpoint response already exists with different bytes")
                return
            c.execute(
                """INSERT INTO collection_checkpoint_responses
                   (checkpoint_id, operation, raw_sha256, byte_size, raw_body,
                    response_json, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (checkpoint_id, operation, raw_sha256, byte_size, raw_body,
                 response_json, created_at),
            )

        if conn is not None:
            _do(conn)
        else:
            with self.transaction() as c:
                _do(c)

    def get_checkpoint_response_row(
        self, checkpoint_id: str, operation: str
    ) -> Optional[dict[str, Any]]:
        with self.transaction() as conn:
            row = conn.execute(
                "SELECT * FROM collection_checkpoint_responses "
                "WHERE checkpoint_id=? AND operation=?",
                (checkpoint_id, operation),
            ).fetchone()
        return dict(row) if row else None

    def list_checkpoint_response_meta(self, checkpoint_id: str) -> list[dict[str, Any]]:
        with self.transaction() as conn:
            rows = conn.execute(
                "SELECT operation, raw_sha256, byte_size, created_at "
                "FROM collection_checkpoint_responses WHERE checkpoint_id=? ORDER BY operation",
                (checkpoint_id,),
            ).fetchall()
        return [dict(row) for row in rows]

    def delete_checkpoint_responses(
        self, checkpoint_id: str, *, conn: Optional[sqlite3.Connection] = None
    ) -> None:
        def _do(c: sqlite3.Connection) -> None:
            c.execute(
                "DELETE FROM collection_checkpoint_responses WHERE checkpoint_id = ?",
                (checkpoint_id,),
            )

        if conn is not None:
            _do(conn)
        else:
            with self.transaction() as c:
                _do(c)

    # ------------------------------------------------------------------
    # Evidence
    # ------------------------------------------------------------------
    def save_evidence(self, record: EvidenceRecord, *, conn: Optional[sqlite3.Connection] = None) -> EvidenceRecord:
        def _do(c: sqlite3.Connection) -> None:
            page = record.page
            if page and not c.execute(
                "SELECT 1 FROM collection_runs WHERE run_id=? AND investigation_id=?",
                (page.run_id, record.investigation_id),
            ).fetchone():
                raise ValueError("Evidence run outside investigation")
            c.execute(
                """INSERT INTO evidence
                   (evidence_id, investigation_id, provider, source_url, endpoint, retrieved_at,
                    http_status, content_type, content_sha256, byte_size, stored_path,
                    entity_refs_json, missing_fields_json, verification_status,
                    request_metadata_json, notes_json, run_id, page_index, page_json,
                    representation, serialization, metadata_sha256)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    record.evidence_id, record.investigation_id, record.provider, record.source_url,
                    record.endpoint, _iso(record.retrieved_at), record.http_status, record.content_type,
                    record.content_sha256, record.byte_size, record.stored_path,
                    _json(record.entity_refs), _json(record.missing_fields),
                    record.verification_status.value, _json(record.request_metadata), _json(record.notes),
                    page.run_id if page else None, page.index if page else None,
                    page.model_dump_json(exclude={"run_id", "index"}) if page else None,
                    record.representation, record.serialization, record.metadata_sha256,
                ),
            )

        if conn is not None:
            _do(conn)
        else:
            with self.transaction() as c:
                _do(c)
        return record

    def get_evidence(self, investigation_id: str, evidence_id: str) -> Optional[EvidenceRecord]:
        with self.transaction() as conn:
            row = conn.execute(
                "SELECT * FROM evidence WHERE investigation_id = ? AND evidence_id = ?",
                (investigation_id, evidence_id),
            ).fetchone()
        return self._evidence(row) if row else None

    def list_evidence(self, investigation_id: str) -> list[EvidenceRecord]:
        with self.transaction() as conn:
            rows = conn.execute(
                """SELECT e.* FROM evidence e LEFT JOIN collection_runs r ON e.run_id=r.run_id
                   WHERE e.investigation_id = ?
                   ORDER BY COALESCE(r.started_at,e.retrieved_at), e.run_id, e.page_index, e.evidence_id""",
                (investigation_id,),
            ).fetchall()
        return [self._evidence(row) for row in rows]

    @staticmethod
    def _evidence(row: sqlite3.Row) -> EvidenceRecord:
        from ..models import VerificationStatus

        page = None
        if row["run_id"] is not None:
            try:
                page = PageTrace(run_id=row["run_id"], index=row["page_index"],
                                 **json.loads(row["page_json"]))
            except (TypeError, ValueError):
                # Preserve the row for review. Without its original trace the
                # stored metadata digest will fail, so no edges can use it.
                page = None
        try:
            metadata = json.loads(row["request_metadata_json"])
            if not isinstance(metadata, dict):
                raise ValueError("Invalid response metadata")
            metadata_sha256 = row["metadata_sha256"]
        except (ValueError, TypeError):
            # Retain the page for diagnostics. A broken metadata blob must
            # never be treated as an older capture without normalized hashes.
            metadata, metadata_sha256 = {}, None
        return EvidenceRecord(
            page=page,
            representation=row["representation"],
            serialization=row["serialization"],
            metadata_sha256=metadata_sha256,
            evidence_id=row["evidence_id"],
            investigation_id=row["investigation_id"],
            provider=row["provider"],
            source_url=row["source_url"],
            endpoint=row["endpoint"],
            retrieved_at=_dt(row["retrieved_at"]),
            http_status=row["http_status"],
            content_type=row["content_type"],
            content_sha256=row["content_sha256"],
            byte_size=row["byte_size"],
            stored_path=row["stored_path"],
            entity_refs=_loads(row["entity_refs_json"], []),
            missing_fields=_loads(row["missing_fields_json"], []),
            verification_status=VerificationStatus(row["verification_status"]),
            request_metadata=metadata,
            notes=_loads(row["notes_json"], []),
        )

    # ------------------------------------------------------------------
    # Accounts
    # ------------------------------------------------------------------
    def save_account(self, investigation_id: str, account: Account, *, conn: Optional[sqlite3.Connection] = None) -> None:
        key = account_record_key(account)
        affiliations = [a.model_dump(mode="json") for a in account.affiliations]
        verified = None if account.verified is None else int(account.verified)
        blue_verified = None if account.blue_verified is None else int(account.blue_verified)
        protected = None if account.protected is None else int(account.protected)
        identity_verified = (
            None if account.identity_verified is None else int(account.identity_verified)
        )

        def _do(c: sqlite3.Connection) -> None:
            _check_evidence_scope(c, investigation_id, [account.evidence_id, *(
                ref for affiliation in account.affiliations for ref in affiliation.evidence_ids
            )])
            c.execute(
                """INSERT INTO accounts
                   (investigation_id, record_key, platform, account_id, username, display_name, bio,
                    website, location, organization_references_json, affiliations_json, metrics_json,
                    verified, verification_type, profile_image_url, banner_url, created_at,
                    source_url, collected_at, provider, evidence_id, missing_fields_json,
                    blue_verified, protected, identity_verified, pinned_post_ids_json, bio_urls_json,
                    profile_entities_json)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(investigation_id, record_key) DO UPDATE SET
                    platform=excluded.platform, account_id=excluded.account_id, username=excluded.username,
                    display_name=excluded.display_name, bio=excluded.bio, website=excluded.website,
                    location=excluded.location,
                    organization_references_json=excluded.organization_references_json,
                    affiliations_json=excluded.affiliations_json, metrics_json=excluded.metrics_json,
                    verified=excluded.verified, verification_type=excluded.verification_type,
                    profile_image_url=excluded.profile_image_url, banner_url=excluded.banner_url,
                    created_at=excluded.created_at, source_url=excluded.source_url,
                    collected_at=excluded.collected_at, provider=excluded.provider,
                    evidence_id=excluded.evidence_id, missing_fields_json=excluded.missing_fields_json,
                    blue_verified=excluded.blue_verified, protected=excluded.protected,
                    identity_verified=excluded.identity_verified,
                    pinned_post_ids_json=excluded.pinned_post_ids_json,
                    bio_urls_json=excluded.bio_urls_json,
                    profile_entities_json=excluded.profile_entities_json""",
                (
                    investigation_id, key, account.platform, account.account_id, account.username,
                    account.display_name, account.bio, account.website, account.location,
                    _json(account.organization_references), _json(affiliations), _json(account.metrics),
                    verified, account.verification_type, account.profile_image_url, account.banner_url,
                    _iso(account.created_at), account.source_url, _iso(account.collected_at),
                    account.provider, account.evidence_id, _json(account.missing_fields),
                    blue_verified, protected, identity_verified, _json(account.pinned_post_ids),
                    _json(account.bio_urls),
                    account.profile_entities.model_dump_json(),
                ),
            )

        if conn is not None:
            _do(conn)
        else:
            with self.transaction() as c:
                _do(c)

    def list_accounts(self, investigation_id: str) -> list[Account]:
        with self.transaction() as conn:
            rows = conn.execute(
                "SELECT * FROM accounts WHERE investigation_id = ? ORDER BY collected_at ASC, record_key ASC",
                (investigation_id,),
            ).fetchall()
        accounts = []
        for row in rows:
            accounts.append(
                Account(
                    platform="x",
                    account_id=row["account_id"],
                    username=row["username"],
                    display_name=row["display_name"],
                    bio=row["bio"],
                    website=row["website"],
                    location=row["location"],
                    organization_references=_loads(row["organization_references_json"], []),
                    affiliations=[Affiliation.model_validate(item) for item in _loads(row["affiliations_json"], [])],
                    metrics=_loads(row["metrics_json"], {}),
                    verified=None if row["verified"] is None else bool(row["verified"]),
                    verification_type=row["verification_type"],
                    profile_image_url=row["profile_image_url"],
                    banner_url=row["banner_url"],
                    created_at=_dt(row["created_at"]),
                    source_url=row["source_url"],
                    collected_at=_dt(row["collected_at"]),
                    provider=row["provider"],
                    evidence_id=row["evidence_id"],
                    missing_fields=_loads(row["missing_fields_json"], []),
                    blue_verified=None if row["blue_verified"] is None else bool(row["blue_verified"]),
                    protected=None if row["protected"] is None else bool(row["protected"]),
                    identity_verified=(
                        None if row["identity_verified"] is None else bool(row["identity_verified"])
                    ),
                    pinned_post_ids=_loads(row["pinned_post_ids_json"], []),
                    bio_urls=_loads(row["bio_urls_json"], []),
                    profile_entities=_loads(row["profile_entities_json"], {}),
                )
            )
        return accounts

    # ------------------------------------------------------------------
    # Posts and media
    # ------------------------------------------------------------------
    def save_post(self, investigation_id: str, post: Post, *, conn: Optional[sqlite3.Connection] = None) -> None:
        mentions = [m.model_dump(mode="json") for m in post.mentions]

        def _do(c: sqlite3.Connection) -> None:
            _check_evidence_scope(c, investigation_id, [post.evidence_id])
            c.execute(
                """INSERT INTO posts
                   (investigation_id, post_id, canonical_url, author_account_id, author_username, text,
                    created_at, collected_at, provider, lang, conversation_id, hashtags_json,
                    urls_json, domains_json, mentions_json, metrics_json, in_reply_to_post_id,
                    quoted_post_id, reposted_post_id, possibly_sensitive, is_quote, is_retweet,
                    source_url, evidence_id, missing_fields_json,
                    text_source, references_json)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(investigation_id, post_id) DO UPDATE SET
                    canonical_url=excluded.canonical_url, author_account_id=excluded.author_account_id,
                    author_username=excluded.author_username, text=excluded.text,
                    created_at=excluded.created_at, collected_at=excluded.collected_at,
                    provider=excluded.provider, lang=excluded.lang, conversation_id=excluded.conversation_id,
                    hashtags_json=excluded.hashtags_json, urls_json=excluded.urls_json,
                    domains_json=excluded.domains_json, mentions_json=excluded.mentions_json,
                    metrics_json=excluded.metrics_json, in_reply_to_post_id=excluded.in_reply_to_post_id,
                    quoted_post_id=excluded.quoted_post_id, reposted_post_id=excluded.reposted_post_id,
                    possibly_sensitive=excluded.possibly_sensitive, is_quote=excluded.is_quote,
                    is_retweet=excluded.is_retweet,
                    source_url=excluded.source_url, evidence_id=excluded.evidence_id,
                    missing_fields_json=excluded.missing_fields_json,
                    text_source=excluded.text_source,
                    references_json=excluded.references_json""",
                (
                    investigation_id, post.post_id, post.canonical_url, post.author_account_id,
                    post.author_username, post.text, _iso(post.created_at), _iso(post.collected_at),
                    post.provider, post.lang, post.conversation_id, _json(post.hashtags),
                    _json(post.urls), _json(post.domains), _json(mentions), _json(post.metrics),
                    post.in_reply_to_post_id, post.quoted_post_id, post.reposted_post_id,
                    None if post.possibly_sensitive is None else int(post.possibly_sensitive),
                    None if post.is_quote is None else int(post.is_quote),
                    None if post.is_retweet is None else int(post.is_retweet),
                    post.source_url, post.evidence_id, _json(post.missing_fields),
                    post.text_source, _json([r.model_dump(mode="json") for r in post.references]),
                ),
            )
            c.execute("DELETE FROM media WHERE investigation_id=? AND post_id=?",
                      (investigation_id, post.post_id))
            for media in post.media:
                self.save_media(investigation_id, post.post_id, media, conn=c)

        if conn is not None:
            _do(conn)
        else:
            with self.transaction() as c:
                _do(c)

    def save_media(
        self, investigation_id: str, post_id: str, media: Media, *, conn: Optional[sqlite3.Connection] = None
    ) -> None:
        def _do(c: sqlite3.Connection) -> None:
            _check_evidence_scope(c, investigation_id, [media.evidence_id])
            c.execute(
                """INSERT INTO media
                   (investigation_id, post_id, media_key, media_type, url, preview_url, width, height,
                    variants_json, alt_text, source_url, evidence_id,
                    duration_millis, aspect_ratio_json, source_status_id, source_user_id)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(investigation_id, post_id, media_key) DO UPDATE SET
                    media_type=excluded.media_type, url=excluded.url, preview_url=excluded.preview_url,
                    width=excluded.width, height=excluded.height, variants_json=excluded.variants_json,
                    alt_text=excluded.alt_text,
                    source_url=excluded.source_url, evidence_id=excluded.evidence_id,
                    duration_millis=excluded.duration_millis,
                    aspect_ratio_json=excluded.aspect_ratio_json,
                    source_status_id=excluded.source_status_id,
                    source_user_id=excluded.source_user_id""",
                (
                    investigation_id, post_id, media.media_key, media.media_type, media.url,
                    media.preview_url, media.width, media.height, _json(media.variants),
                    media.alt_text, media.source_url, media.evidence_id,
                    media.duration_millis, _json(media.aspect_ratio), media.source_status_id, media.source_user_id,
                ),
            )

        if conn is not None:
            _do(conn)
        else:
            with self.transaction() as c:
                _do(c)

    def list_posts(self, investigation_id: str) -> list[Post]:
        with self.transaction() as conn:
            rows = conn.execute(
                "SELECT * FROM posts WHERE investigation_id = ? ORDER BY COALESCE(created_at, '') ASC, post_id ASC",
                (investigation_id,),
            ).fetchall()
            media_rows = conn.execute(
                "SELECT * FROM media WHERE investigation_id = ? ORDER BY post_id ASC, media_key ASC",
                (investigation_id,),
            ).fetchall()
        media_by_post: dict[str, list[Media]] = {}
        for row in media_rows:
            media_by_post.setdefault(row["post_id"], []).append(
                Media(
                    media_key=row["media_key"],
                    media_type=row["media_type"],
                    url=row["url"],
                    preview_url=row["preview_url"],
                    width=row["width"],
                    height=row["height"],
                    variants=_loads(row["variants_json"], []),
                    duration_millis=row["duration_millis"], aspect_ratio=_loads(row["aspect_ratio_json"], None),
                    source_status_id=row["source_status_id"], source_user_id=row["source_user_id"],
                    alt_text=row["alt_text"],
                    source_url=row["source_url"],
                    evidence_id=row["evidence_id"],
                )
            )
        return [self._post(row, media_by_post.get(row["post_id"], [])) for row in rows]

    @staticmethod
    def _post(row: sqlite3.Row, media: list[Media]) -> Post:
        return Post(
            post_id=row["post_id"],
            canonical_url=row["canonical_url"],
            author_account_id=row["author_account_id"],
            author_username=row["author_username"],
            text=row["text"],
            text_source=row["text_source"], references=_loads(row["references_json"], []),
            created_at=_dt(row["created_at"]),
            collected_at=_dt(row["collected_at"]),
            provider=row["provider"],
            lang=row["lang"],
            conversation_id=row["conversation_id"],
            hashtags=_loads(row["hashtags_json"], []),
            urls=_loads(row["urls_json"], []),
            domains=_loads(row["domains_json"], []),
            mentions=[Mention.model_validate(item) for item in _loads(row["mentions_json"], [])],
            media=media,
            metrics=_loads(row["metrics_json"], {}),
            in_reply_to_post_id=row["in_reply_to_post_id"],
            quoted_post_id=row["quoted_post_id"],
            reposted_post_id=row["reposted_post_id"],
            possibly_sensitive=(
                None if row["possibly_sensitive"] is None else bool(row["possibly_sensitive"])
            ),
            is_quote=None if row["is_quote"] is None else bool(row["is_quote"]),
            is_retweet=None if row["is_retweet"] is None else bool(row["is_retweet"]),
            source_url=row["source_url"],
            evidence_id=row["evidence_id"],
            missing_fields=_loads(row["missing_fields_json"], []),
        )

    def list_media(self, investigation_id: str) -> list[Media]:
        return [media for post in self.list_posts(investigation_id) for media in post.media]

    # ------------------------------------------------------------------
    # Organizations, interactions, findings
    # ------------------------------------------------------------------
    def save_organization(
        self, investigation_id: str, org: Organization, *, conn: Optional[sqlite3.Connection] = None
    ) -> None:
        def _do(c: sqlite3.Connection) -> None:
            _check_evidence_scope(c, investigation_id, org.evidence_ids)
            c.execute(
                """INSERT INTO organizations
                   (investigation_id, organization_id, name, domains_json, account_ids_json,
                    evidence_ids_json, verification_status, source_urls_json)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(investigation_id, organization_id) DO UPDATE SET
                    name=excluded.name, domains_json=excluded.domains_json,
                    account_ids_json=excluded.account_ids_json, evidence_ids_json=excluded.evidence_ids_json,
                    verification_status=excluded.verification_status, source_urls_json=excluded.source_urls_json""",
                (
                    investigation_id, org.organization_id, org.name, _json(org.domains),
                    _json(org.account_ids), _json(org.evidence_ids), org.verification_status.value,
                    _json(org.source_urls),
                ),
            )

        if conn is not None:
            _do(conn)
        else:
            with self.transaction() as c:
                _do(c)

    def list_organizations(self, investigation_id: str) -> list[Organization]:
        from ..models import VerificationStatus

        with self.transaction() as conn:
            rows = conn.execute(
                "SELECT * FROM organizations WHERE investigation_id = ? ORDER BY organization_id ASC",
                (investigation_id,),
            ).fetchall()
        return [
            Organization(
                organization_id=row["organization_id"],
                name=row["name"],
                domains=_loads(row["domains_json"], []),
                account_ids=_loads(row["account_ids_json"], []),
                evidence_ids=_loads(row["evidence_ids_json"], []),
                verification_status=VerificationStatus(row["verification_status"]),
                source_urls=_loads(row["source_urls_json"], []),
            )
            for row in rows
        ]

    def save_interaction(
        self, investigation_id: str, interaction: Interaction, *, conn: Optional[sqlite3.Connection] = None
    ) -> None:
        def _do(c: sqlite3.Connection) -> None:
            if not interaction.source_urls or not interaction.evidence_ids:
                raise ValueError("Interaction requires evidence and a source URL")
            evidence = {}
            for ref in interaction.evidence_ids:
                row = c.execute(
                    "SELECT * FROM evidence WHERE investigation_id=? AND evidence_id=?",
                    (investigation_id, ref),
                ).fetchone()
                if not row:
                    raise ValueError("Interaction evidence outside investigation")
                evidence[ref] = self._evidence(row)
            if not interaction.supported_by(investigation_id, evidence):
                raise ValueError("Response does not support this interaction")
            c.execute(
                """INSERT INTO interactions
                   (investigation_id, interaction_id, source_entity, target_entity, relationship_type,
                    source_post_id, target_post_id, evidence_ids_json, source_urls_json,
                    verification_status, source_published_at, retrieved_at, analyst_verified_at, observed_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(investigation_id, interaction_id) DO UPDATE SET
                    source_entity=excluded.source_entity, target_entity=excluded.target_entity,
                    relationship_type=excluded.relationship_type, source_post_id=excluded.source_post_id,
                    target_post_id=excluded.target_post_id, evidence_ids_json=excluded.evidence_ids_json,
                    source_urls_json=excluded.source_urls_json,
                    verification_status=excluded.verification_status,
                    source_published_at=excluded.source_published_at,
                    retrieved_at=excluded.retrieved_at,
                    analyst_verified_at=excluded.analyst_verified_at, observed_at=excluded.observed_at""",
                (
                    investigation_id, interaction.interaction_id, interaction.source_entity,
                    interaction.target_entity, interaction.relationship_type.value,
                    interaction.source_post_id, interaction.target_post_id,
                    _json(interaction.evidence_ids), _json(interaction.source_urls),
                    interaction.verification_status.value,
                    _iso(interaction.source_published_at),
                    _iso(interaction.retrieved_at),
                    _iso(interaction.analyst_verified_at), _iso(interaction.observed_at),
                ),
            )

        if conn is not None:
            _do(conn)
        else:
            with self.transaction() as c:
                _do(c)

    def list_interactions(self, investigation_id: str) -> list[Interaction]:
        from ..models import VerificationStatus

        with self.transaction() as conn:
            rows = conn.execute(
                "SELECT * FROM interactions WHERE investigation_id = ? ORDER BY interaction_id ASC",
                (investigation_id,),
            ).fetchall()
        return [
            Interaction(
                interaction_id=row["interaction_id"],
                source_entity=row["source_entity"],
                target_entity=row["target_entity"],
                relationship_type=row["relationship_type"],
                source_post_id=row["source_post_id"],
                target_post_id=row["target_post_id"],
                evidence_ids=_loads(row["evidence_ids_json"], []),
                source_urls=_loads(row["source_urls_json"], []),
                verification_status=VerificationStatus(row["verification_status"]),
                source_published_at=_dt(row["source_published_at"]),
                retrieved_at=_dt(row["retrieved_at"]),
                analyst_verified_at=_dt(row["analyst_verified_at"]), observed_at=_dt(row["observed_at"]),
            )
            for row in rows
        ]

    def replace_findings(
        self, investigation_id: str, findings: list[Finding], *, conn: Optional[sqlite3.Connection] = None
    ) -> None:
        def _do(c: sqlite3.Connection) -> None:
            for finding in findings:
                if finding.investigation_id != investigation_id:
                    raise ValueError("Finding outside investigation")
                _check_evidence_scope(c, investigation_id, finding.evidence_ids)
            c.execute("DELETE FROM findings WHERE investigation_id = ?", (investigation_id,))
            for finding in findings:
                c.execute(
                    """INSERT INTO findings
                       (investigation_id, finding_id, classification, title, description,
                        evidence_ids_json, source_urls_json, analyst_review_required,
                        recommendation, limitations_json, created_at, verified_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        investigation_id, finding.finding_id, finding.classification.value,
                        finding.title, finding.description, _json(finding.evidence_ids),
                        _json(finding.source_urls), int(finding.analyst_review_required),
                        finding.recommendation, _json(finding.limitations), _iso(finding.created_at), _iso(finding.verified_at),
                    ),
                )

        if conn is not None:
            _do(conn)
        else:
            with self.transaction() as c:
                _do(c)

    def list_findings(self, investigation_id: str) -> list[Finding]:
        from ..models import FindingClassification

        with self.transaction() as conn:
            rows = conn.execute(
                "SELECT * FROM findings WHERE investigation_id = ? ORDER BY classification ASC, finding_id ASC",
                (investigation_id,),
            ).fetchall()
        return [
            Finding(
                finding_id=row["finding_id"],
                investigation_id=row["investigation_id"],
                classification=FindingClassification(row["classification"]),
                title=row["title"],
                description=row["description"],
                evidence_ids=_loads(row["evidence_ids_json"], []),
                source_urls=_loads(row["source_urls_json"], []),
                analyst_review_required=bool(row["analyst_review_required"]),
                recommendation=row["recommendation"],
                limitations=_loads(row["limitations_json"], []),
                created_at=_dt(row["created_at"]), verified_at=_dt(row["verified_at"]),
            )
            for row in rows
        ]

    def delete_investigation(self, investigation_id: str) -> bool:
        with self.transaction() as conn:
            cur = conn.execute(
                "DELETE FROM investigations WHERE investigation_id = ?", (investigation_id,)
            )
            return cur.rowcount > 0

    def counts(self, investigation_id: str) -> dict[str, int]:
        with self.transaction() as conn:
            return {
                "accounts": conn.execute(
                    "SELECT COUNT(*) FROM accounts WHERE investigation_id = ?", (investigation_id,)
                ).fetchone()[0],
                "posts": conn.execute(
                    "SELECT COUNT(*) FROM posts WHERE investigation_id = ?", (investigation_id,)
                ).fetchone()[0],
                "media": conn.execute(
                    "SELECT COUNT(*) FROM media WHERE investigation_id = ?", (investigation_id,)
                ).fetchone()[0],
                "interactions": conn.execute(
                    "SELECT COUNT(*) FROM interactions WHERE investigation_id = ?", (investigation_id,)
                ).fetchone()[0],
                "organizations": conn.execute(
                    "SELECT COUNT(*) FROM organizations WHERE investigation_id = ?", (investigation_id,)
                ).fetchone()[0],
                "findings": conn.execute(
                    "SELECT COUNT(*) FROM findings WHERE investigation_id = ?", (investigation_id,)
                ).fetchone()[0],
                "evidence": conn.execute(
                    "SELECT COUNT(*) FROM evidence WHERE investigation_id = ?", (investigation_id,)
                ).fetchone()[0],
            }

    # ------------------------------------------------------------------
    # Live-start guard log (local only; no credentials or payloads)
    # ------------------------------------------------------------------
    def get_live_action(self, idempotency_key: str) -> Optional[dict[str, Any]]:
        with self.transaction() as conn:
            row = conn.execute(
                "SELECT * FROM live_action_log WHERE idempotency_key = ?",
                (idempotency_key,),
            ).fetchone()
        return dict(row) if row else None

    def save_live_action(
        self,
        idempotency_key: str,
        investigation_id: Optional[str],
        target_username: str,
        provider: Optional[str],
        created_at: str,
    ) -> None:
        with self.transaction() as conn:
            conn.execute(
                """INSERT INTO live_action_log
                   (idempotency_key, investigation_id, target_username, provider, created_at)
                   VALUES (?, ?, ?, ?, ?)""",
                (
                    idempotency_key,
                    investigation_id,
                    target_username.casefold(),
                    provider,
                    created_at,
                ),
            )

    def latest_live_action_for_username(
        self,
        target_username: str,
        *,
        since: Optional[str] = None,
        exclude_key: Optional[str] = None,
    ) -> Optional[dict[str, Any]]:
        sql = "SELECT * FROM live_action_log WHERE target_username = ?"
        params: list[Any] = [target_username.casefold()]
        if since is not None:
            sql += " AND created_at >= ?"
            params.append(since)
        if exclude_key:
            sql += " AND idempotency_key != ?"
            params.append(exclude_key)
        sql += " ORDER BY created_at DESC LIMIT 1"
        with self.transaction() as conn:
            row = conn.execute(sql, params).fetchone()
        return dict(row) if row else None
