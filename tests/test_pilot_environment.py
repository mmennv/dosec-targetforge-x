"""Isolation, online-backup and offline-guard checks for the live-pilot procedure.

Every test uses temporary databases and mocked/in-memory transports. The real
production database and evidence directory are never written or migrated here.
"""

from __future__ import annotations

import json
import os
import sqlite3
import stat
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from targetforge_x.application import Application
from targetforge_x.collection.checkpoints import CheckpointJournal
from targetforge_x.collection.service import LiveGuardError, STALE_RUN_SECONDS
from targetforge_x.evidence.hashing import sha256_file
from targetforge_x.models import ProviderStatus, utc_now
from targetforge_x.offline import ENV_OFFLINE
from targetforge_x.pilot_env import (
    CHECKPOINT_TABLES,
    MANIFEST_NAME,
    PilotEnvironment,
    PilotIsolationError,
    load_pilot_environment,
    main as pilot_main,
    prepare_pilot_environment,
    verify_pilot_environment,
)
from targetforge_x.providers.base import ProviderAccessBlocked, ProviderUnavailable
from targetforge_x.providers.twscrape_provider import ENV_ENABLE, TwscrapeProvider
from targetforge_x.providers.xfetch_provider import XFetchProvider
from tests.fixtures_provider import FixtureProvider
from tests.test_phase20_twscrape_provider import _approval
from tests.test_twscrape_checkpoints import (
    FULL_CALLS,
    checkpoint_lab,
    crash_after_record,
    evidence_snapshot,
    full_raw,
    live_action_count,
)


def _tree_hashes(root: Path) -> dict[str, str]:
    return {
        path.relative_to(root).as_posix(): sha256_file(path)
        for path in sorted(root.rglob("*"))
        if path.is_file()
    }


def _source_snapshot(tmp_path, monkeypatch):
    """Create a synthetic 'production' store with a historical investigation."""

    monkeypatch.setenv(ENV_OFFLINE, "1")
    for name in (
        "TARGETFORGE_DATA_DIR",
        "TARGETFORGE_DB_PATH",
        "TARGETFORGE_REPORTS_DIR",
        "TARGETFORGE_TWSCRAPE_ENABLED",
        "TARGETFORGE_TWSCRAPE_APPROVAL",
        "XFETCH_API_KEY",
    ):
        monkeypatch.delenv(name, raising=False)
    production = tmp_path / "production"
    data_dir = production / "data"
    app = Application.build(
        data_dir=data_dir,
        reports_dir=production / "reports",
        extra_providers=[FixtureProvider()],
    )
    outcome = app.investigate("example_org", limit=5, idempotency_key="source-fixture")
    iid = outcome.investigation.investigation_id
    report = app.report(iid)
    assert report["evidence_integrity"]["status"] == "VERIFIED"
    evidence_dir = data_dir / "evidence"
    files = _tree_hashes(evidence_dir)
    assert files
    return SimpleNamespace(
        app=app,
        iid=iid,
        data_dir=data_dir,
        db=data_dir / "targetforge_x.sqlite3",
        evidence_dir=evidence_dir,
        reports_dir=production / "reports",
        db_sha256=sha256_file(data_dir / "targetforge_x.sqlite3"),
        evidence_files=files,
        report=report,
    )


def _sqlite_table_names(db_path: Path) -> set[str]:
    with sqlite3.connect(f"{db_path.as_uri()}?mode=ro", uri=True) as db:
        return {
            row[0]
            for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }


def test_prepare_uses_online_backup_migrates_only_pilot_and_isolates_paths(
    tmp_path, monkeypatch
):
    source = _source_snapshot(tmp_path, monkeypatch)

    # Make the synthetic production copy match the historical schema and keep a
    # live WAL connection open so a naive file copy would miss committed data.
    with sqlite3.connect(source.db) as db:
        db.execute("DROP TABLE collection_checkpoint_responses")
        db.execute("DROP TABLE collection_checkpoints")
        db.execute("PRAGMA user_version = 7")
        db.commit()
    witness = sqlite3.connect(source.db)
    try:
        witness.execute("PRAGMA journal_mode=WAL")
        witness.execute("PRAGMA wal_autocheckpoint=0")
        with sqlite3.connect(source.db) as writer:
            writer.execute("PRAGMA wal_autocheckpoint=0")
            writer.execute(
                "UPDATE investigations SET notes_json=? WHERE investigation_id=?",
                (json.dumps(["committed-in-wal"]), source.iid),
            )
            writer.commit()
        assert Path(str(source.db) + "-wal").exists()
        source.db_sha256 = sha256_file(source.db)

        # Unsafe roots must be rejected before creating anything.
        for unsafe in (
            source.data_dir / "pilot",
            source.evidence_dir / "pilot",
            source.data_dir,
            source.db.parent,
        ):
            with pytest.raises(PilotIsolationError):
                prepare_pilot_environment(
                    root=unsafe,
                    source_db=source.db,
                    source_evidence_dir=source.evidence_dir,
                )
            if unsafe != source.data_dir and unsafe != source.db.parent:
                assert not unsafe.exists()

        pilot_root = tmp_path / "pilot"
        env = prepare_pilot_environment(
            root=pilot_root,
            source_db=source.db,
            source_evidence_dir=source.evidence_dir,
        )
        manifest = json.loads((pilot_root / MANIFEST_NAME).read_text())
        assert manifest["schema"] == "targetforge.pilot.environment.v1"
        assert manifest["offline_only"] is True
        assert manifest["live_collection_started"] is False
        assert manifest["source"]["backup_api"] == "sqlite3.Connection.backup"
        assert manifest["source"]["source_mode"] == "ro"
        assert manifest["source"]["source_db_unchanged"] is True
        assert manifest["source"]["source_evidence_unchanged"] is True
        assert manifest["pilot"]["checkpoint_tables"] == list(CHECKPOINT_TABLES)
        assert manifest["pilot"]["db_user_version"] == 8
        assert manifest["pilot"]["counts"]["evidence_files_copied"] == len(source.evidence_files)

        # WAL-only committed change is present in the online-backup snapshot.
        with sqlite3.connect(f"{env.db_path.as_uri()}?mode=ro", uri=True) as db:
            notes = db.execute(
                "SELECT notes_json FROM investigations WHERE investigation_id=?",
                (source.iid,),
            ).fetchone()[0]
        assert "committed-in-wal" in notes

        # Migration happened only in the pilot copy.
        assert set(CHECKPOINT_TABLES) <= _sqlite_table_names(env.db_path)
        source_tables = _sqlite_table_names(source.db)
        assert not (set(CHECKPOINT_TABLES) & source_tables)
        with sqlite3.connect(f"{source.db.as_uri()}?mode=ro", uri=True) as db:
            assert db.execute("PRAGMA user_version").fetchone()[0] == 7

        assert env.data_dir == pilot_root / "data"
        assert env.evidence_dir == pilot_root / "data" / "evidence"
        assert env.reports_dir == pilot_root / "reports"
        assert env.manifest_path == pilot_root / MANIFEST_NAME
        assert stat.S_IMODE(pilot_root.stat().st_mode) == 0o700
        assert stat.S_IMODE(env.db_path.stat().st_mode) == 0o600
        assert stat.S_IMODE(env.manifest_path.stat().st_mode) == 0o600
        assert _tree_hashes(env.evidence_dir) == source.evidence_files

        verified = verify_pilot_environment(env)
        assert verified["ok"] is True
        assert verified["isolation"] == "verified"
        assert verified["integrity_check"] == "ok"
        assert verified["evidence_rows"] == verified["evidence_valid"] == len(source.evidence_files)
        assert verified["investigations"] == 1
        assert load_pilot_environment(pilot_root) == env
        report = env.open_application().report(source.iid)
        assert report["evidence_integrity"]["status"] == "VERIFIED"

        # Production database and evidence stayed byte-identical.
        assert sha256_file(source.db) == source.db_sha256
        assert _tree_hashes(source.evidence_dir) == source.evidence_files
    finally:
        witness.close()


def test_prepare_fails_on_unsafe_or_corrupt_evidence_without_partial_root(
    tmp_path, monkeypatch
):
    source = _source_snapshot(tmp_path, monkeypatch)
    first = next(iter(source.evidence_files))
    (source.evidence_dir / first).write_bytes(b"tampered")
    pilot_root = tmp_path / "pilot-bad"
    with pytest.raises(PilotIsolationError, match="size mismatch|SHA-256 mismatch"):
        prepare_pilot_environment(
            root=pilot_root,
            source_db=source.db,
            source_evidence_dir=source.evidence_dir,
        )
    assert not pilot_root.exists()

    # Directly tampering with an isolated pilot's evidence invalidates verify.
    clean_source = _source_snapshot(tmp_path / "clean", monkeypatch)
    clean_root = tmp_path / "pilot-clean"
    env = prepare_pilot_environment(
        root=clean_root,
        source_db=clean_source.db,
        source_evidence_dir=clean_source.evidence_dir,
    )
    report = verify_pilot_environment(env)
    assert report["ok"] is True
    copied_file = next(path for path in env.evidence_dir.rglob("*") if path.is_file())
    source_file = clean_source.evidence_dir / copied_file.relative_to(env.evidence_dir)
    assert source_file.is_file()

    # Replacing a pilot file with a hard link to production is refused too.
    copied_file.unlink()
    os.link(source_file, copied_file)
    with pytest.raises(PilotIsolationError, match="hard link"):
        verify_pilot_environment(env)
    copied_file.unlink()
    copied_file.write_bytes(source_file.read_bytes())
    assert verify_pilot_environment(env)["ok"] is True

    copied_file.write_bytes(b"tampered-after-copy")
    with pytest.raises(PilotIsolationError, match="size mismatch|SHA-256 mismatch"):
        verify_pilot_environment(env)
    # Pilot tampering must not affect the clean source.
    assert sha256_file(clean_source.db) == clean_source.db_sha256
    assert _tree_hashes(clean_source.evidence_dir) == clean_source.evidence_files


def test_pilot_environment_rejects_tampered_manifest_and_symlink_escape(
    tmp_path, monkeypatch
):
    source = _source_snapshot(tmp_path, monkeypatch)
    env = prepare_pilot_environment(
        root=tmp_path / "pilot",
        source_db=source.db,
        source_evidence_dir=source.evidence_dir,
    )
    original_manifest = env.manifest_path.read_text()
    payload = json.loads(original_manifest)
    payload["paths"]["reports_dir"] = str(source.reports_dir)
    env.manifest_path.write_text(json.dumps(payload))
    with pytest.raises(PilotIsolationError, match="canonical isolated root"):
        load_pilot_environment(env.root)
    env.manifest_path.write_text(original_manifest)

    env.reports_dir.rmdir()
    env.reports_dir.symlink_to(source.reports_dir, target_is_directory=True)
    with pytest.raises(PilotIsolationError, match="canonical isolated path|symlink"):
        load_pilot_environment(env.root)
    with pytest.raises(PilotIsolationError, match="canonical isolated path|symlink"):
        verify_pilot_environment(env)
    assert sha256_file(source.db) == source.db_sha256
    assert _tree_hashes(source.evidence_dir) == source.evidence_files


def test_pilot_environment_cli_prepare_and_verify(tmp_path, monkeypatch, capsys):
    source = _source_snapshot(tmp_path, monkeypatch)
    root = tmp_path / "cli-pilot"
    assert pilot_main([
        "prepare",
        "--root", str(root),
        "--source-db", str(source.db),
        "--source-evidence", str(source.evidence_dir),
    ]) == 0
    prepared = json.loads(capsys.readouterr().out)
    assert prepared["prepared"] == str(root.resolve())
    assert prepared["db_path"] == str(root.resolve() / "data" / "targetforge_x.sqlite3")
    assert (root / MANIFEST_NAME).is_file()

    assert pilot_main(["verify", "--root", str(root)]) == 0
    verified = json.loads(capsys.readouterr().out)
    assert verified["ok"] is True
    assert verified["isolation"] == "verified"
    assert verified["evidence_valid"] == len(source.evidence_files)
    assert str(source.db) in verified["protected_paths"]

    assert pilot_main(["verify", "--root", str(tmp_path / "missing")]) == 1
    assert "pilot environment error" in capsys.readouterr().err
    assert sha256_file(source.db) == source.db_sha256
    assert _tree_hashes(source.evidence_dir) == source.evidence_files


def test_pilot_module_entrypoint_imports_in_fresh_interpreter():
    import subprocess
    import sys

    repo = Path(__file__).resolve().parents[1]
    result = subprocess.run(
        [sys.executable, "-m", "targetforge_x.pilot_env", "--help"],
        cwd=repo,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 0, result.stderr
    assert "prepare" in result.stdout and "verify" in result.stdout


def test_isolated_pilot_mock_transport_checkpoint_cancel_stale_resume_dedup(
    tmp_path, monkeypatch
):
    source = _source_snapshot(tmp_path, monkeypatch)
    env = prepare_pilot_environment(
        root=tmp_path / "pilot",
        source_db=source.db,
        source_evidence_dir=source.evidence_dir,
    )
    offline_lab = env.root / "offline_lab"
    offline_lab.mkdir(mode=0o700)
    lab = checkpoint_lab(
        tmp_path,
        monkeypatch,
        full_raw(),
        network=True,
        environment=env,
        lab_root=offline_lab,
    )
    assert lab.app.settings.db_path == env.db_path
    assert lab.app.evidence.evidence_dir == env.evidence_dir
    assert lab.app.settings.reports_dir == env.reports_dir
    historical_report = lab.app.report(source.iid)
    assert historical_report["evidence_integrity"]["status"] == "VERIFIED"

    # 1) Start a NEW disposable investigation and simulate process death while RUNNING.
    crash_after_record(monkeypatch, lab.state, "operation:posts")
    original_failure = lab.app.collection._finish_unexpected_failure

    def die_while_running(*args, **kwargs):
        raise RuntimeError("simulated process death while RUNNING")

    monkeypatch.setattr(lab.app.collection, "_finish_unexpected_failure", die_while_running)
    with pytest.raises(RuntimeError, match="simulated process death"):
        lab.app.collection.investigate(lab.handle, limit=10, idempotency_key="pilot-new-start")
    new_inv = next(
        inv
        for inv in lab.app.repository.list_investigations()
        if inv.investigation_id != source.iid and inv.target_username == lab.handle
    )
    iid = new_inv.investigation_id
    assert iid != source.iid
    stale = lab.app.repository.list_collection_runs(iid)[0]
    assert stale.status.value == "RUNNING"
    assert lab.calls == FULL_CALLS[:2]
    row = lab.app.repository.latest_resumable_checkpoint(iid)
    assert row is not None and row["status"] == "active"
    journal = CheckpointJournal.load(lab.app.repository, row["checkpoint_id"])
    journal.verify_integrity()
    assert journal.state.requests_used == 2
    assert [op.key for op in journal.operations if op.status == "completed"] == [
        "profile",
        "operation:posts",
    ]
    assert lab.app.repository.list_evidence(iid) == []

    # 2) Fresh RUNNING state blocks resume and reserves no live action.
    actions_before = live_action_count(lab.app)
    calls_after_crash = list(lab.calls)
    with pytest.raises(LiveGuardError) as excinfo:
        lab.app.collection.recollect(iid, idempotency_key="pilot-too-early")
    assert excinfo.value.code == "run_in_progress"
    assert lab.calls == calls_after_crash
    assert live_action_count(lab.app) == actions_before

    # 3) Age the interrupted run; resume recovers it as stale, then cancel via API.
    with lab.app.repository.transaction() as conn:
        conn.execute(
            "UPDATE collection_runs SET started_at=? WHERE run_id=?",
            ((utc_now() - timedelta(seconds=STALE_RUN_SECONDS + 60)).isoformat(), stale.run_id),
        )
    monkeypatch.setattr(lab.app.collection, "_finish_unexpected_failure", original_failure)
    lab.state.update(
        stop="cancel",
        cancel_at="at_target",
        cancelled_once=False,
        request_key="pilot-resume-cancel",
    )
    response = lab.client.post(
        f"/api/v1/investigations/{iid}/collect",
        json={"provider_id": "twscrape", "idempotency_key": "pilot-resume-cancel"},
    )
    assert response.status_code == 200, response.text
    cancelled = response.json()
    assert cancelled["run"]["error_code"] == "cancelled"
    assert cancelled["run"]["run_id"] != stale.run_id
    assert lab.calls == FULL_CALLS[:4]
    runs = {run.run_id: run for run in lab.app.repository.list_collection_runs(iid)}
    assert runs[stale.run_id].status.value == "FAILED"
    assert runs[stale.run_id].error_code == "interrupted"
    assert any("recovered before resume" in item for item in runs[stale.run_id].limitations)
    journal = CheckpointJournal.load(lab.app.repository, row["checkpoint_id"])
    journal.verify_integrity()
    assert journal.state.status == "resumable"
    assert journal.state.requests_used == 4
    assert journal.state.resume_count == 1
    assert journal.state.stop_reason == "cancelled"

    partial_report = lab.app.report(iid)
    assert partial_report["evidence_integrity"]["status"] == "VERIFIED"
    assert all(item.valid for item in lab.app.verify_evidence(iid))
    groups = {item["dataset"]: item for item in partial_report["collection"]["datasets"]}
    assert groups["own_tweets"]["collected_count"] == 2
    partial_posts = lab.app.repository.list_posts(iid)
    partial_post_ids = {post.post_id for post in partial_posts}
    assert len(partial_posts) == len(partial_post_ids) == 2
    evidence_before = evidence_snapshot(lab.app, iid)
    assert evidence_before
    partial_evidence_ids = set(evidence_before)
    assert len(partial_evidence_ids) == len(lab.app.repository.list_evidence(iid))

    # 4) Resume again with a new idempotency key; only remaining ops hit transport.
    lab.state.update(stop=None, cancel_at=None)
    response = lab.client.post(
        f"/api/v1/investigations/{iid}/collect",
        json={"provider_id": "twscrape", "idempotency_key": "pilot-resume-final"},
    )
    assert response.status_code == 200, response.text
    finished = response.json()
    assert finished["investigation"]["status"] == "FULL_LIVE_SUCCESS"
    assert finished["run"]["error_code"] is None
    assert lab.calls == FULL_CALLS
    assert len(lab.calls) == 12
    final_journal = CheckpointJournal.load(lab.app.repository, row["checkpoint_id"])
    final_journal.verify_integrity()
    assert final_journal.state.status == "completed"
    assert final_journal.state.requests_used == 12
    assert final_journal.state.max_requests == 18
    assert final_journal.state.requested_limit == 10
    assert final_journal.state.resume_count == 2
    assert final_journal.state.raw_retained is False
    assert lab.app.repository.list_checkpoint_response_meta(row["checkpoint_id"]) == []

    # Replayed operations and normalized records are deduplicated.
    report = lab.app.report(iid)
    assert report["evidence_integrity"]["status"] == "VERIFIED"
    assert all(item.valid for item in lab.app.verify_evidence(iid))
    groups = {item["dataset"]: item for item in report["collection"]["datasets"]}
    assert groups["own_tweets"]["collected_count"] == 2
    assert groups["about"]["collected_count"] == 1
    posts = lab.app.repository.list_posts(iid)
    accounts = lab.app.repository.list_accounts(iid)
    assert len(posts) == len({post.post_id for post in posts}) == 2
    assert {post.post_id for post in posts} == partial_post_ids
    assert len(accounts) == 1
    evidence_after = evidence_snapshot(lab.app, iid)
    assert partial_evidence_ids <= set(evidence_after)
    for evidence_id, snapshot in evidence_before.items():
        assert evidence_after[evidence_id] == snapshot
    assert all(item.valid for item in lab.app.verify_evidence(iid))
    interactions = lab.app.repository.list_interactions(iid)
    assert interactions and all(
        item.evidence_ids and set(item.evidence_ids) <= set(evidence_after)
        for item in interactions
    )

    # Duplicate idempotency key is rejected without provider calls or live actions.
    calls_before = list(lab.calls)
    actions_before = live_action_count(lab.app)
    duplicate = lab.client.post(
        f"/api/v1/investigations/{iid}/collect",
        json={"provider_id": "twscrape", "idempotency_key": "pilot-resume-final"},
    )
    assert duplicate.status_code == 409
    assert duplicate.json()["detail"]["code"] == "duplicate_live_request"
    assert lab.calls == calls_before
    assert live_action_count(lab.app) == actions_before

    # Isolated pilot now contains both historical and new evidence, all valid.
    verified = verify_pilot_environment(env)
    assert verified["ok"] is True
    assert verified["evidence_rows"] == verified["evidence_valid"] == (
        len(source.evidence_files) + len(evidence_after)
    )
    assert env.open_application().report(source.iid)["evidence_integrity"]["status"] == "VERIFIED"

    # Production database/evidence were never touched by pilot activity.
    assert sha256_file(source.db) == source.db_sha256
    assert _tree_hashes(source.evidence_dir) == source.evidence_files
    with pytest.raises(PilotIsolationError):
        PilotEnvironment(
            root=env.root,
            data_dir=env.data_dir,
            db_path=env.db_path,
            evidence_dir=source.evidence_dir,
            reports_dir=env.reports_dir,
            manifest_path=env.manifest_path,
            source_db=source.db,
            source_evidence_dir=source.evidence_dir,
            protected_paths=env.protected_paths,
        ).assert_isolated()


def test_offline_mode_blocks_live_twscrape_and_xfetch_transports(tmp_path, monkeypatch):
    monkeypatch.setenv(ENV_OFFLINE, "1")
    monkeypatch.setenv(ENV_ENABLE, "1")
    monkeypatch.delenv("TARGETFORGE_TWSCRAPE_APPROVAL", raising=False)
    monkeypatch.delenv("XFETCH_API_KEY", raising=False)

    approval = _approval(tmp_path)
    twscrape = TwscrapeProvider(approval)
    with pytest.raises(ProviderUnavailable) as twscrape_error:
        twscrape._twscrape_module()
    assert twscrape_error.value.code == "offline_mode"
    assert twscrape.health().status == ProviderStatus.UNAVAILABLE
    assert "Offline mode" in twscrape.health().detail

    def unexpected_client(*args, **kwargs):
        pytest.fail("httpx.Client must not be constructed in offline mode")

    monkeypatch.setattr(httpx, "Client", unexpected_client)
    xfetch = XFetchProvider(
        api_key="offline-sentinel-not-a-key",
        base_url="https://api.xfetch.io/v1",
    )
    with pytest.raises(ProviderAccessBlocked) as xfetch_error:
        xfetch._request("/profiles/by-username/example_org")
    assert xfetch_error.value.code == "offline_mode"
    with pytest.raises(ProviderAccessBlocked) as follows_error:
        xfetch.collect_follow_ids(None, "inv_missing", "followers", 10, approval="not-used")
    assert follows_error.value.code == "offline_mode"
    with pytest.raises(ProviderAccessBlocked) as bounded_error:
        xfetch.collect_username(
            "example_org", limit=5, dataset_limits={"posts": 5}, credit_budget=7
        )
    assert bounded_error.value.code == "offline_mode"

    app = Application.build(data_dir=tmp_path / "app" / "data", reports_dir=tmp_path / "app" / "reports")
    tw = app.router.get("twscrape")
    tw._approval = _approval(
        tmp_path / "app", targets=("offline_target",), capabilities=("profile", "posts")
    )
    monkeypatch.setenv("TARGETFORGE_MAX_REQUESTS", "18")
    monkeypatch.setenv("TARGETFORGE_LIVE_COOLDOWN_SECONDS", "0")
    outcome = app.investigate("offline_target", limit=3, provider_id="twscrape", idempotency_key="offline-attempt")
    assert outcome.run.status.value == "BLOCKED"
    assert outcome.run.error_code == "access_blocked"
    assert "Offline mode" in outcome.run.error_message
    assert app.repository.list_evidence(outcome.investigation.investigation_id) == []
    assert not (tmp_path / "app" / "data" / "evidence" / outcome.investigation.investigation_id).exists()
