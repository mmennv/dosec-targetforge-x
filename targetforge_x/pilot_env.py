"""Prepare and verify an isolated, offline-safe pilot environment.

The production database is opened strictly read-only and snapshotted with
SQLite's online backup API. Evidence files referenced by that snapshot are
copied into a new directory tree and re-hashed; the pilot database is migrated
only inside the new root. Every writable pilot path is checked to be disjoint
from the production database and evidence paths before creation and before
opening an application on the pilot copy.

Usage::

    .venv/bin/python -m targetforge_x.pilot_env prepare --root /path/to/new-pilot
    .venv/bin/python -m targetforge_x.pilot_env verify --root /path/to/new-pilot
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import sqlite3
import sys
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any, Iterable, Optional

# Importing Application first preserves the project's existing package import
# order, so ``python -m targetforge_x.pilot_env`` also works in a fresh process
# (importing evidence.hashing alone would hit the evidence/providers cycle).
from .application import Application
from .config import PROJECT_ROOT
from .evidence.hashing import sha256_file
from .evidence.manager import metadata_valid
from .offline import ENV_OFFLINE
from .storage.database import Repository

PILOT_SCHEMA = "targetforge.pilot.environment.v1"
MANIFEST_NAME = "pilot_manifest.json"
DB_FILENAME = "targetforge_x.sqlite3"
CHECKPOINT_TABLES = ("collection_checkpoints", "collection_checkpoint_responses")
_SAFE_NAME_RE = re.compile(r"[A-Za-z0-9_-]+")


class PilotIsolationError(RuntimeError):
    """The pilot environment is unsafe, inconsistent or overlaps production."""


def _resolved(path: str | Path) -> Path:
    return Path(path).expanduser().resolve()


def _within(path: Path, root: Path) -> bool:
    return path == root or path.is_relative_to(root)


def _overlaps(left: Path, right: Path) -> bool:
    return _within(left, right) or _within(right, left)


def _project_protected_paths() -> tuple[Path, ...]:
    """Canonical repository production paths that a pilot must never overlap."""

    return (
        (PROJECT_ROOT / "data").resolve(strict=False),
        (PROJECT_ROOT / "data" / DB_FILENAME).resolve(strict=False),
        (PROJECT_ROOT / "data" / "evidence").resolve(strict=False),
        (PROJECT_ROOT / "reports").resolve(strict=False),
    )


def _sha256_tree(root: Path) -> str:
    """Fingerprint every file/symlink under an evidence directory read-only."""

    entries: list[dict[str, Any]] = []
    for path in sorted(root.rglob("*"), key=lambda item: item.relative_to(root).as_posix()):
        rel = path.relative_to(root).as_posix()
        if path.is_symlink():
            entries.append({"path": rel, "type": "symlink", "target": os.readlink(path)})
        elif path.is_file():
            entries.append(
                {
                    "path": rel,
                    "type": "file",
                    "size": path.stat().st_size,
                    "sha256": sha256_file(path),
                }
            )
    payload = json.dumps(entries, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _db_uri(db_path: Path, *, mode: str = "ro") -> str:
    return f"{db_path.as_uri()}?mode={mode}"


def _check_db(db_path: Path) -> dict[str, Any]:
    try:
        with closing(sqlite3.connect(_db_uri(db_path), uri=True, timeout=30.0)) as db:
            db.row_factory = sqlite3.Row
            integrity = db.execute("PRAGMA integrity_check").fetchone()[0]
            foreign_keys = db.execute("PRAGMA foreign_key_check").fetchall()
            version = int(db.execute("PRAGMA user_version").fetchone()[0])
            tables = {
                row[0]
                for row in db.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'table'"
                )
            }
            investigations = int(
                db.execute("SELECT count(*) FROM investigations").fetchone()[0]
            )
            evidence_rows = int(db.execute("SELECT count(*) FROM evidence").fetchone()[0])
    except (sqlite3.Error, ValueError, TypeError) as exc:
        raise PilotIsolationError(f"Database is unreadable or invalid: {db_path}: {exc}") from exc
    return {
        "integrity_check": str(integrity),
        "foreign_key_violations": len(foreign_keys),
        "user_version": version,
        "tables": tables,
        "investigations": investigations,
        "evidence_rows": evidence_rows,
    }


def _backup_database(source_db: Path, destination: Path) -> int:
    """Copy a consistent snapshot with SQLite's online backup API (source read-only)."""

    try:
        with closing(
            sqlite3.connect(_db_uri(source_db), uri=True, timeout=30.0)
        ) as source:
            source.execute("PRAGMA busy_timeout = 30000")
            integrity = source.execute("PRAGMA integrity_check").fetchone()[0]
            if str(integrity) != "ok":
                raise PilotIsolationError(
                    f"Source database failed PRAGMA integrity_check: {integrity}"
                )
            version = int(source.execute("PRAGMA user_version").fetchone()[0])
            with closing(sqlite3.connect(destination, timeout=30.0)) as target:
                source.backup(target, sleep=0.05)
                target.commit()
    except sqlite3.Error as exc:
        raise PilotIsolationError(
            f"SQLite online backup failed for {source_db}: {exc}"
        ) from exc
    return version


def _reference_path(
    investigation_id: str, evidence_id: str, stored_path: str, *, root: Path
) -> tuple[Path, Path]:
    """Validate a stored evidence reference without following symlinks."""

    if not _SAFE_NAME_RE.fullmatch(investigation_id or ""):
        raise PilotIsolationError("Invalid investigation directory in evidence reference")
    if not evidence_id or not _SAFE_NAME_RE.fullmatch(evidence_id):
        raise PilotIsolationError("Invalid evidence identifier in evidence reference")
    relative = Path(stored_path)
    if (
        relative.is_absolute()
        or not relative.parts
        or ".." in relative.parts
        or relative.parent != Path(investigation_id)
        or relative.stem != evidence_id
    ):
        raise PilotIsolationError(f"Unsafe evidence reference: {stored_path!r}")
    root = root.resolve()
    investigation_root = root / investigation_id
    path = root / relative
    if (
        investigation_root.is_symlink()
        or path.is_symlink()
        or not _within(path.resolve(strict=False), root)
        or path.parent.resolve(strict=False) != investigation_root.resolve(strict=False)
    ):
        raise PilotIsolationError(f"Evidence reference escapes its directory: {stored_path!r}")
    return path, investigation_root


def _source_evidence_path(root: Path, investigation_id: str, evidence_id: str, stored_path: str) -> Path:
    path, investigation_root = _reference_path(investigation_id, evidence_id, stored_path, root=root)
    if not path.is_file() or not _within(path.resolve(), root.resolve()):
        raise PilotIsolationError(
            f"Evidence file is missing or outside its source directory: {stored_path}"
        )
    if not _within(path.resolve(), investigation_root.resolve()):
        raise PilotIsolationError(f"Evidence file escapes its source investigation: {stored_path}")
    return path


def _copy_evidence_files(
    *,
    source_evidence_dir: Path,
    pilot_evidence_dir: Path,
    rows: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    seen: set[str] = set()
    for row in rows:
        investigation_id = str(row["investigation_id"])
        evidence_id = str(row["evidence_id"])
        stored_path = str(row["stored_path"])
        rel = _reference_path(investigation_id, evidence_id, stored_path, root=source_evidence_dir)[0]
        relative_key = rel.relative_to(source_evidence_dir.resolve()).as_posix()
        if relative_key in seen:
            raise PilotIsolationError(f"Duplicate evidence reference: {stored_path}")
        seen.add(relative_key)
        source_path = _source_evidence_path(
            source_evidence_dir, investigation_id, evidence_id, stored_path
        )
        expected_sha = str(row["content_sha256"])
        expected_size = int(row["byte_size"])
        if source_path.stat().st_size != expected_size:
            raise PilotIsolationError(f"Evidence size mismatch for {stored_path}")
        if sha256_file(source_path) != expected_sha:
            raise PilotIsolationError(f"Evidence SHA-256 mismatch for {stored_path}")

        destination, _ = _reference_path(
            investigation_id, evidence_id, stored_path, root=pilot_evidence_dir
        )
        if destination.exists() or destination.is_symlink():
            raise PilotIsolationError(f"Refusing to overwrite pilot evidence: {relative_key}")
        destination.parent.mkdir(parents=True, exist_ok=True)
        if destination.parent.is_symlink():
            raise PilotIsolationError("Pilot evidence directory contains a symlink")
        temporary: Optional[Path] = None
        try:
            with NamedTemporaryFile(dir=destination.parent, delete=False) as tmp:
                temporary = Path(tmp.name)
            shutil.copyfile(source_path, temporary)
            os.chmod(temporary, 0o600)
            if temporary.stat().st_size != expected_size or sha256_file(temporary) != expected_sha:
                raise PilotIsolationError(f"Copied evidence failed verification: {relative_key}")
            temporary.replace(destination)
            temporary = None
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)
        entries.append(
            {
                "investigation_id": investigation_id,
                "evidence_id": evidence_id,
                "stored_path": stored_path,
                "sha256": expected_sha,
                "byte_size": expected_size,
            }
        )
    return entries


def _read_evidence_rows(db_path: Path) -> list[dict[str, Any]]:
    try:
        with closing(sqlite3.connect(_db_uri(db_path), uri=True, timeout=30.0)) as db:
            db.row_factory = sqlite3.Row
            rows = db.execute(
                "SELECT investigation_id, evidence_id, stored_path, content_sha256, byte_size "
                "FROM evidence ORDER BY investigation_id, evidence_id, stored_path"
            ).fetchall()
    except sqlite3.Error as exc:
        raise PilotIsolationError(f"Cannot read evidence references from {db_path}: {exc}") from exc
    return [dict(row) for row in rows]


def _write_manifest(path: Path, payload: dict[str, Any]) -> None:
    temporary: Optional[Path] = None
    try:
        with NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=path.parent, delete=False
        ) as tmp:
            temporary = Path(tmp.name)
            json.dump(payload, tmp, indent=2, sort_keys=True)
            tmp.write("\n")
        os.chmod(temporary, 0o600)
        temporary.replace(path)
        temporary = None
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


@dataclass(frozen=True)
class PilotEnvironment:
    """Paths and production guards for one isolated pilot copy."""

    root: Path
    data_dir: Path
    db_path: Path
    evidence_dir: Path
    reports_dir: Path
    manifest_path: Path
    source_db: Path
    source_evidence_dir: Path
    protected_paths: tuple[Path, ...]

    @property
    def writable_paths(self) -> tuple[Path, ...]:
        return (
            self.root,
            self.data_dir,
            self.db_path,
            self.evidence_dir,
            self.reports_dir,
            self.manifest_path,
        )

    def assert_isolated(self, *, require_existing: bool = True) -> None:
        """Fail if any pilot write path can touch production DB or evidence paths."""

        root = self.root.resolve()
        expected = {
            "root": root,
            "data_dir": root / "data",
            "db_path": root / "data" / DB_FILENAME,
            "evidence_dir": root / "data" / "evidence",
            "reports_dir": root / "reports",
            "manifest_path": root / MANIFEST_NAME,
        }
        actual = {
            "root": self.root,
            "data_dir": self.data_dir,
            "db_path": self.db_path,
            "evidence_dir": self.evidence_dir,
            "reports_dir": self.reports_dir,
            "manifest_path": self.manifest_path,
        }
        for name, path in actual.items():
            if path.resolve(strict=False) != expected[name]:
                raise PilotIsolationError(f"Pilot path is not the canonical isolated path: {name}")
            if path.is_symlink():
                raise PilotIsolationError(f"Pilot path must not be a symlink: {name}")
            if name in {"root", "data_dir", "evidence_dir", "reports_dir"} and path.exists():
                if not path.is_dir():
                    raise PilotIsolationError(f"Pilot path is not a directory: {name}")
            if name in {"db_path", "manifest_path"} and path.exists() and not path.is_file():
                raise PilotIsolationError(f"Pilot path is not a regular file: {name}")
        if require_existing:
            for name in ("root", "data_dir", "evidence_dir", "reports_dir"):
                if not actual[name].is_dir():
                    raise PilotIsolationError(f"Pilot path is missing: {name}")
            for name in ("db_path", "manifest_path"):
                if not actual[name].is_file():
                    raise PilotIsolationError(f"Pilot path is missing: {name}")

        declared_protected = {
            path.resolve(strict=False) for path in self.protected_paths
        }
        required = {
            self.source_db.resolve(strict=False),
            self.source_db.parent.resolve(strict=False),
            self.source_evidence_dir.resolve(strict=False),
        }
        if not required.issubset(declared_protected):
            raise PilotIsolationError("Production protection paths are incomplete")
        # Always protect the repository's own production paths too, even if a
        # manifest or caller omitted them.
        protected = declared_protected | set(_project_protected_paths())
        for writable in self.writable_paths:
            resolved_writable = writable.resolve(strict=False)
            for protected_path in (*protected, self.source_db.resolve(strict=False),
                                   self.source_evidence_dir.resolve(strict=False)):
                if _overlaps(resolved_writable, protected_path):
                    raise PilotIsolationError(
                        f"Pilot writable path overlaps production path: {writable} <-> {protected_path}"
                    )
                if resolved_writable.is_file() and protected_path.is_file():
                    try:
                        if os.path.samefile(resolved_writable, protected_path):
                            raise PilotIsolationError(
                                f"Pilot file is the same inode as production: {writable}"
                            )
                    except OSError:
                        pass

    def open_application(self, *, extra_providers: Iterable[Any] = ()) -> Any:
        """Build an Application only after revalidating pilot path isolation."""

        self.assert_isolated()
        return Application.build(
            data_dir=self.data_dir,
            db_path=self.db_path,
            reports_dir=self.reports_dir,
            extra_providers=tuple(extra_providers),
        )


def prepare_pilot_environment(
    *,
    root: str | Path,
    source_db: str | Path,
    source_evidence_dir: str | Path,
    protected_paths: Iterable[str | Path] = (),
) -> PilotEnvironment:
    """Create a new isolated pilot root from a read-only production snapshot."""

    resolved_root = _resolved(root)
    resolved_source_db = _resolved(source_db)
    resolved_source_evidence = _resolved(source_evidence_dir)
    if not resolved_source_db.is_file():
        raise PilotIsolationError(f"Source database does not exist: {resolved_source_db}")
    if not resolved_source_evidence.is_dir():
        raise PilotIsolationError(f"Source evidence directory does not exist: {resolved_source_evidence}")
    if resolved_root.exists():
        raise PilotIsolationError(
            f"Pilot root already exists; choose a fresh directory: {resolved_root}"
        )
    protected = tuple(
        sorted(
            {
                resolved_source_db.parent,
                resolved_source_db,
                resolved_source_evidence,
                *(_resolved(path) for path in protected_paths),
                *_project_protected_paths(),
            },
            key=str,
        )
    )
    environment = PilotEnvironment(
        root=resolved_root,
        data_dir=resolved_root / "data",
        db_path=resolved_root / "data" / DB_FILENAME,
        evidence_dir=resolved_root / "data" / "evidence",
        reports_dir=resolved_root / "reports",
        manifest_path=resolved_root / MANIFEST_NAME,
        source_db=resolved_source_db,
        source_evidence_dir=resolved_source_evidence,
        protected_paths=protected,
    )
    environment.assert_isolated(require_existing=False)

    source_db_before = sha256_file(resolved_source_db)
    source_evidence_before = _sha256_tree(resolved_source_evidence)
    created = False
    try:
        resolved_root.mkdir(mode=0o700, parents=True, exist_ok=False)
        created = True
        for directory in (
            environment.data_dir,
            environment.evidence_dir,
            environment.reports_dir,
        ):
            directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        os.chmod(resolved_root, 0o700)

        snapshot_version = _backup_database(resolved_source_db, environment.db_path)
        os.chmod(environment.db_path, 0o600)
        # Migrate ONLY the pilot copy. Repository never receives the source path.
        Repository(environment.db_path)

        evidence_rows = _read_evidence_rows(environment.db_path)
        copied = _copy_evidence_files(
            source_evidence_dir=resolved_source_evidence,
            pilot_evidence_dir=environment.evidence_dir,
            rows=evidence_rows,
        )
        source_db_after = sha256_file(resolved_source_db)
        source_evidence_after = _sha256_tree(resolved_source_evidence)
        db_check = _check_db(environment.db_path)
        if db_check["integrity_check"] != "ok":
            raise PilotIsolationError("Pilot snapshot failed PRAGMA integrity_check")
        if db_check["foreign_key_violations"]:
            raise PilotIsolationError("Pilot snapshot has foreign key violations")
        missing_tables = sorted(set(CHECKPOINT_TABLES) - set(db_check["tables"]))
        if missing_tables:
            raise PilotIsolationError(
                f"Pilot database is missing checkpoint tables after migration: {missing_tables}"
            )

        manifest = {
            "schema": PILOT_SCHEMA,
            "created_at": datetime.now(timezone.utc).isoformat(),
            "offline_only": True,
            "live_collection_started": False,
            "isolation_verified": True,
            "paths": {
                "root": str(environment.root),
                "data_dir": str(environment.data_dir),
                "db": str(environment.db_path),
                "evidence_dir": str(environment.evidence_dir),
                "reports_dir": str(environment.reports_dir),
            },
            "source": {
                "db": str(resolved_source_db),
                "evidence_dir": str(resolved_source_evidence),
                "protected_paths": [str(path) for path in protected],
                "backup_api": "sqlite3.Connection.backup",
                "source_mode": "ro",
                "snapshot_user_version": snapshot_version,
                "source_db_sha256_before": source_db_before,
                "source_db_sha256_after": source_db_after,
                "source_db_unchanged": source_db_before == source_db_after,
                "source_evidence_tree_sha256_before": source_evidence_before,
                "source_evidence_tree_sha256_after": source_evidence_after,
                "source_evidence_unchanged": source_evidence_before == source_evidence_after,
            },
            "pilot": {
                "db_sha256": sha256_file(environment.db_path),
                "db_user_version": db_check["user_version"],
                "integrity_check": db_check["integrity_check"],
                "foreign_key_violations": db_check["foreign_key_violations"],
                "checkpoint_tables": list(CHECKPOINT_TABLES),
                "counts": {
                    "investigations": db_check["investigations"],
                    "evidence_rows": db_check["evidence_rows"],
                    "evidence_files_copied": len(copied),
                },
                "evidence": copied,
            },
            "offline_guard": {
                "environment_variable": ENV_OFFLINE,
                "required_value_for_offline_tests": "1",
            },
        }
        _write_manifest(environment.manifest_path, manifest)
        environment.assert_isolated()
        verified = verify_pilot_environment(environment)
        if verified["evidence_valid"] != len(copied):
            raise PilotIsolationError("Copied evidence failed post-copy verification")
        return environment
    except Exception:
        if created:
            shutil.rmtree(resolved_root, ignore_errors=True)
        raise


def load_pilot_environment(root: str | Path) -> PilotEnvironment:
    """Load a prepared pilot manifest and revalidate its canonical paths."""

    resolved_root = _resolved(root)
    manifest_path = resolved_root / MANIFEST_NAME
    try:
        payload = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise PilotIsolationError(f"Cannot read pilot manifest: {manifest_path}: {exc}") from exc
    if not isinstance(payload, dict) or payload.get("schema") != PILOT_SCHEMA:
        raise PilotIsolationError("Unsupported or invalid pilot manifest schema")
    paths = payload.get("paths")
    source = payload.get("source")
    if not isinstance(paths, dict) or not isinstance(source, dict):
        raise PilotIsolationError("Pilot manifest is missing paths or source metadata")
    expected_paths = {
        "root": str(resolved_root),
        "data_dir": str(resolved_root / "data"),
        "db": str(resolved_root / "data" / DB_FILENAME),
        "evidence_dir": str(resolved_root / "data" / "evidence"),
        "reports_dir": str(resolved_root / "reports"),
    }
    if {key: str(value) for key, value in paths.items()} != expected_paths:
        raise PilotIsolationError("Pilot manifest paths do not match the canonical isolated root")
    raw_protected = source.get("protected_paths", [])
    if not isinstance(raw_protected, list) or not all(
        isinstance(item, str) and item for item in raw_protected
    ):
        raise PilotIsolationError("Pilot manifest protected paths are invalid")
    try:
        source_db = _resolved(source["db"])
        source_evidence = _resolved(source["evidence_dir"])
        protected = tuple(_resolved(path) for path in raw_protected)
    except (KeyError, TypeError) as exc:
        raise PilotIsolationError("Pilot manifest source paths are invalid") from exc
    protected = tuple(
        sorted({*protected, *_project_protected_paths()}, key=str)
    )
    environment = PilotEnvironment(
        root=resolved_root,
        data_dir=resolved_root / "data",
        db_path=resolved_root / "data" / DB_FILENAME,
        evidence_dir=resolved_root / "data" / "evidence",
        reports_dir=resolved_root / "reports",
        manifest_path=manifest_path,
        source_db=source_db,
        source_evidence_dir=source_evidence,
        protected_paths=protected,
    )
    environment.assert_isolated()
    return environment


def verify_pilot_environment(environment: PilotEnvironment) -> dict[str, Any]:
    """Read-only verification of isolation, DB integrity and evidence hashes."""

    environment.assert_isolated()
    db_check = _check_db(environment.db_path)
    if db_check["integrity_check"] != "ok":
        raise PilotIsolationError("Pilot database failed PRAGMA integrity_check")
    if db_check["foreign_key_violations"]:
        raise PilotIsolationError("Pilot database has foreign key violations")
    missing_tables = sorted(set(CHECKPOINT_TABLES) - set(db_check["tables"]))
    if missing_tables:
        raise PilotIsolationError(f"Pilot database is missing checkpoint tables: {missing_tables}")

    try:
        with closing(
            sqlite3.connect(_db_uri(environment.db_path), uri=True, timeout=30.0)
        ) as db:
            db.row_factory = sqlite3.Row
            rows = db.execute(
                "SELECT * FROM evidence ORDER BY investigation_id, evidence_id, stored_path"
            ).fetchall()
    except sqlite3.Error as exc:
        raise PilotIsolationError(f"Cannot read pilot evidence rows: {exc}") from exc

    for row in rows:
        record = Repository._evidence(row)
        path, _ = _reference_path(
            record.investigation_id,
            record.evidence_id,
            record.stored_path,
            root=environment.evidence_dir,
        )
        if not path.is_file() or path.is_symlink():
            raise PilotIsolationError(f"Pilot evidence file is missing: {record.stored_path}")
        if not metadata_valid(record):
            raise PilotIsolationError(f"Pilot evidence metadata digest mismatch: {record.evidence_id}")
        if path.stat().st_size != record.byte_size:
            raise PilotIsolationError(f"Pilot evidence size mismatch: {record.evidence_id}")
        if sha256_file(path) != record.content_sha256:
            raise PilotIsolationError(f"Pilot evidence SHA-256 mismatch: {record.evidence_id}")
        source_path = environment.source_evidence_dir / record.stored_path
        if source_path.is_file():
            try:
                if os.path.samefile(path, source_path):
                    raise PilotIsolationError(
                        f"Pilot evidence is a hard link to production: {record.evidence_id}"
                    )
            except OSError:
                pass

    return {
        "ok": True,
        "root": str(environment.root),
        "isolation": "verified",
        "db_path": str(environment.db_path),
        "db_user_version": db_check["user_version"],
        "integrity_check": db_check["integrity_check"],
        "foreign_key_violations": 0,
        "checkpoint_tables": list(CHECKPOINT_TABLES),
        "investigations": db_check["investigations"],
        "evidence_rows": len(rows),
        "evidence_valid": len(rows),
        "protected_paths": [str(path) for path in environment.protected_paths],
        "offline_guard_environment_variable": ENV_OFFLINE,
    }


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Prepare or verify an isolated TargetForge pilot environment (read-only source)."
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    prepare = subparsers.add_parser("prepare", help="Snapshot production into a new pilot root")
    prepare.add_argument("--root", required=True, help="New, non-existing pilot root directory")
    prepare.add_argument(
        "--source-db",
        default=str(PROJECT_ROOT / "data" / DB_FILENAME),
        help="Production SQLite database (opened read-only)",
    )
    prepare.add_argument(
        "--source-evidence",
        default=None,
        help="Production evidence directory (default: <source-db parent>/evidence)",
    )
    prepare.add_argument(
        "--protect",
        action="append",
        default=[],
        help="Additional production path that pilot paths must not overlap",
    )

    verify = subparsers.add_parser("verify", help="Verify an existing pilot root read-only")
    verify.add_argument("--root", required=True)

    args = parser.parse_args(argv)
    try:
        if args.command == "prepare":
            source_db = Path(args.source_db).expanduser()
            source_evidence = (
                Path(args.source_evidence).expanduser()
                if args.source_evidence
                else source_db.resolve().parent / "evidence"
            )
            environment = prepare_pilot_environment(
                root=args.root,
                source_db=source_db,
                source_evidence_dir=source_evidence,
                protected_paths=args.protect,
            )
            print(
                json.dumps(
                    {
                        "prepared": str(environment.root),
                        "manifest": str(environment.manifest_path),
                        "db_path": str(environment.db_path),
                        "evidence_dir": str(environment.evidence_dir),
                        "reports_dir": str(environment.reports_dir),
                    },
                    indent=2,
                )
            )
            return 0
        environment = load_pilot_environment(args.root)
        print(json.dumps(verify_pilot_environment(environment), indent=2))
        return 0
    except (PilotIsolationError, OSError) as exc:
        print(f"pilot environment error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
