"""No-network dry validation of the live-pilot checklist and its API payloads.

All tests use temporary stores, an isolated pilot snapshot, an in-memory fake
twscrape transport and blocked sockets. No live X request is made, no xfetch
credit is spent, and the real production database/evidence/reports are never
opened or written.
"""

from __future__ import annotations

import json
import os
import re
import socket
import sqlite3
import subprocess
import sys
import threading
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from targetforge_x.api.app import CollectRequest, InvestigationCreate, create_app
from targetforge_x.collection.checkpoints import CheckpointJournal
from targetforge_x.evidence.hashing import sha256_file
from targetforge_x.models import CapabilityName, utc_now
from targetforge_x.pilot_env import (
    _sha256_tree,
    prepare_pilot_environment,
    verify_pilot_environment,
)
from targetforge_x.pilot_watcher import (
    ARMED_NAME,
    OUTCOME_NAME,
    CancelTransportError,
    WatcherError,
    cancel_via_http,
    wait_for_armed,
    watch_for_cancel,
)
from tests.test_pilot_environment import _source_snapshot
from tests.test_twscrape_checkpoints import checkpoint_lab, full_raw


REPO_ROOT = Path(__file__).resolve().parents[1]
CHECKLIST = REPO_ROOT / "docs" / "live-pilot-checklist.md"
START_KEY = "pilot-start-001"
RESUME_KEY = "pilot-resume-001"
# The observed approval permits only profile/posts/replies/search, so the
# bounded run makes exactly these six one-page operations and skips the rest.
APPROVED_SCOPE_CALLS = [
    "profile",
    "tweets",
    "replies_authored",
    "at_target",
    "to_target",
    "from_target",
]


def _zsh_blocks() -> list[str]:
    text = CHECKLIST.read_text(encoding="utf-8")
    return re.findall(r"```zsh\n(.*?)```", text, flags=re.DOTALL)


def _python_heredocs() -> list[str]:
    docs: list[str] = []
    for block in _zsh_blocks():
        docs.extend(
            re.findall(r"<<'PY'[^\n]*\n(.*?)\nPY\n", block, flags=re.DOTALL)
        )
    return docs


def _doc_script(*needles: str, exclude: tuple[str, ...] = ()) -> str:
    for code in _python_heredocs():
        if all(needle in code for needle in needles) and not any(
            needle in code for needle in exclude
        ):
            return code
    raise AssertionError(f"checklist Python snippet not found for {needles!r}")


def _run_doc_script(code: str, **env_updates: str) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env.update(env_updates)
    return subprocess.run(
        [sys.executable, "-c", code],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )


def _prepared_pilot(tmp_path, monkeypatch):
    source = _source_snapshot(tmp_path, monkeypatch)
    env = prepare_pilot_environment(
        root=tmp_path / "pilot",
        source_db=source.db,
        source_evidence_dir=source.evidence_dir,
    )
    return source, env


def _checkpoint_state(
    checkpoint_id: str,
    investigation_id: str,
    status: str,
    *,
    requests_used: int = 0,
    pending_operation=None,
    stop_reason=None,
    resume_count: int = 0,
) -> dict:
    return {
        "checkpoint_id": checkpoint_id,
        "investigation_id": investigation_id,
        "run_id": "run_test",
        "provider": "twscrape",
        "target_username": "black1hp",
        "requested_limit": 10,
        "max_requests": 18,
        "fingerprint": "fp",
        "status": status,
        "requests_used": requests_used,
        "resume_count": resume_count,
        "pending_operation": pending_operation,
        "stop_reason": stop_reason,
        "last_error": stop_reason,
        "raw_retained": status in ("active", "resumable"),
        "operations": [],
    }


def _insert_checkpoint(db: Path, checkpoint_id: str, investigation_id: str, state: dict) -> None:
    now = utc_now().isoformat()
    with sqlite3.connect(db) as conn:
        conn.execute(
            "INSERT INTO collection_checkpoints "
            "(checkpoint_id, investigation_id, run_id, provider, target_username, "
            "fingerprint, status, state_json, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                checkpoint_id,
                investigation_id,
                "run_test",
                "twscrape",
                "black1hp",
                "fp",
                state["status"],
                json.dumps(state),
                now,
                now,
            ),
        )


def _update_checkpoint(db: Path, checkpoint_id: str, state: dict) -> None:
    with sqlite3.connect(db) as conn:
        conn.execute(
            "UPDATE collection_checkpoints SET status=?, state_json=?, updated_at=? "
            "WHERE checkpoint_id=?",
            (state["status"], json.dumps(state), utc_now().isoformat(), checkpoint_id),
        )


def _block_sockets(monkeypatch) -> None:
    def blocked(*args, **kwargs):
        raise AssertionError("network access is blocked in this dry validation")

    monkeypatch.setattr(socket.socket, "connect", blocked)
    monkeypatch.setattr(socket.socket, "connect_ex", blocked)
    monkeypatch.setattr(socket, "create_connection", blocked)
    monkeypatch.setattr(socket, "getaddrinfo", blocked)


def test_checklist_shell_commands_are_safely_quoted_and_parse():
    text = CHECKLIST.read_text(encoding="utf-8")
    blocks = _zsh_blocks()
    assert len(blocks) >= 7
    for index, block in enumerate(blocks):
        parsed = subprocess.run(
            ["zsh", "-n"], input=block, text=True, capture_output=True, timeout=20
        )
        assert parsed.returncode == 0, f"zsh block {index} syntax error: {parsed.stderr}"
        # No inline curl data payloads that could interpolate shell values.
        assert " -d " not in block
        assert " -d'" not in block
        assert ' -d"' not in block

    # Regression for the shell-quoting defect: no single/double-quoted JSON
    # body containing "$START_KEY" (literal or expanded inside a JSON string).
    assert not re.search(r"-\s*d\s+'[^']*\$START_KEY", text)
    assert not re.search(r"-\s*d\s+\"[^\"]*\$START_KEY", text)
    for request_file in (
        "start-request.json",
        "resume-request.json",
        "duplicate-request.json",
    ):
        assert f'--data-binary @"$PILOT_ROOT/{request_file}"' in text

    # Armed handshake and event-driven watcher stop conditions are documented.
    assert "pilot_watcher wait-armed" in text
    assert "pilot_watcher watch" in text
    assert "$PILOT_ROOT/watcher-armed.json" in text
    assert "cancel_sent_resumable" in text
    assert "finalized_before_cancel" in text
    assert "stopped_before_cancel" in text
    assert "baseline_not_empty" in text

    # Measured checkpoint values, not hardcoded success counts.
    assert "requests_used=6" not in text
    assert "resume_count=1" not in text
    assert "requests_used_measured" in text
    assert "resume_count_measured" in text

    # Reports and evidence isolation checks are explicit.
    assert "reports_tree_sha256" in text
    assert "evidence_tree_sha256" in text
    assert "evidence_manager_dir" in text
    assert "reports_dir" in text
    assert "prod-baseline-before.json" in text
    assert "prod-baseline-after.json" in text


def test_checklist_payload_builders_produce_valid_api_schemas(tmp_path):
    start_builder = _doc_script(
        "start-request.json", "write_text", exclude=("read_text", "watcher-outcome.json")
    )
    resume_builder = _doc_script(
        "resume-request.json", "write_text", exclude=("read_text",)
    )
    env = {
        "PILOT_ROOT": str(tmp_path),
        "START_KEY": START_KEY,
        "RESUME_KEY": RESUME_KEY,
    }
    for builder in (start_builder, resume_builder):
        result = _run_doc_script(builder, **env)
        assert result.returncode == 0, result.stderr

    start = json.loads((tmp_path / "start-request.json").read_text(encoding="utf-8"))
    assert start == {
        "username": "black1hp",
        "limit": 10,
        "provider_id": "twscrape",
        "scope": "disposable checkpoint/resume pilot",
        "idempotency_key": START_KEY,
    }
    assert "$" not in start["idempotency_key"]
    assert "dataset_limits" not in start
    assert "approved_credits" not in start

    resume = json.loads((tmp_path / "resume-request.json").read_text(encoding="utf-8"))
    duplicate = json.loads(
        (tmp_path / "duplicate-request.json").read_text(encoding="utf-8")
    )
    assert resume == {"provider_id": "twscrape", "idempotency_key": RESUME_KEY}
    assert duplicate == resume
    assert "$" not in resume["idempotency_key"]

    parsed_start = InvestigationCreate.model_validate(start)
    assert parsed_start.provider_id == "twscrape"
    assert parsed_start.limit == 10
    assert parsed_start.idempotency_key == START_KEY
    parsed_collect = CollectRequest.model_validate(resume)
    assert parsed_collect.provider_id == "twscrape"
    assert parsed_collect.idempotency_key == RESUME_KEY


def test_watcher_cancel_payload_is_collect_request_and_loopback_only(monkeypatch):
    captured: dict = {}

    class Response:
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self, limit=None):
            return b'{"cancel_requested": true}'

    def fake_urlopen(request, timeout):
        captured["url"] = request.full_url
        captured["data"] = request.data
        captured["method"] = request.get_method()
        captured["headers"] = {k.lower(): v for k, v in request.header_items()}
        captured["timeout"] = timeout
        return Response()

    monkeypatch.setattr(
        "targetforge_x.pilot_watcher.urllib.request.urlopen", fake_urlopen
    )
    result = cancel_via_http("http://127.0.0.1:8020", START_KEY)
    assert result == {"cancel_requested": True}
    assert captured["url"] == "http://127.0.0.1:8020/api/v1/collection/cancel"
    assert captured["method"] == "POST"
    assert captured["headers"]["content-type"] == "application/json"
    payload = json.loads(captured["data"].decode("utf-8"))
    assert payload == {"idempotency_key": START_KEY}
    parsed = CollectRequest.model_validate(payload)
    assert parsed.idempotency_key == START_KEY
    with pytest.raises(CancelTransportError, match="loopback"):
        cancel_via_http("http://example.com:8020", START_KEY)


def test_watcher_requires_empty_baseline_before_arming(tmp_path, monkeypatch):
    source, env = _prepared_pilot(tmp_path, monkeypatch)
    cp_id = "cp_existing"
    state = _checkpoint_state(cp_id, source.iid, "completed", requests_used=6)
    _insert_checkpoint(env.db_path, cp_id, source.iid, state)
    cancel_calls: list[str] = []

    result = watch_for_cancel(
        env.root,
        START_KEY,
        lambda key: cancel_calls.append(key) or {"cancel_requested": True},
        timeout=1,
        interval=0.005,
    )
    assert result["outcome"] == "baseline_not_empty"
    assert result["exit_code"] == 5
    assert result["baseline_checkpoints"] == 1
    assert cancel_calls == []
    assert not (env.root / ARMED_NAME).exists()
    outcome = json.loads((env.root / OUTCOME_NAME).read_text(encoding="utf-8"))
    assert outcome["outcome"] == "baseline_not_empty"
    with pytest.raises(WatcherError, match="exited before arming"):
        wait_for_armed(env.root, START_KEY, timeout=0.2, interval=0.005, check_process=False)


def test_watcher_arms_then_cancels_once_and_waits_for_resumable(tmp_path, monkeypatch):
    source, env = _prepared_pilot(tmp_path, monkeypatch)
    cancel_calls: list[str] = []
    result_box: dict = {}
    cp_id = "cp_live"
    armed_state = _checkpoint_state(
        cp_id, source.iid, "active", requests_used=1, pending_operation="profile"
    )
    settled_state = _checkpoint_state(
        cp_id,
        source.iid,
        "resumable",
        requests_used=1,
        stop_reason="cancelled",
        resume_count=0,
    )

    def cancel(key: str) -> dict:
        cancel_calls.append(key)
        _update_checkpoint(env.db_path, cp_id, settled_state)
        return {"cancel_requested": True}

    def run_watcher() -> None:
        result_box["result"] = watch_for_cancel(
            env.root,
            START_KEY,
            cancel,
            timeout=3,
            interval=0.005,
            settle_timeout=2,
        )

    thread = threading.Thread(target=run_watcher, daemon=True)
    thread.start()
    marker = wait_for_armed(
        env.root, START_KEY, timeout=2, interval=0.005, check_process=False
    )
    assert marker["root"] == str(env.root.resolve())
    assert marker["start_key"] == START_KEY
    assert marker["baseline_checkpoints"] == 0
    with pytest.raises(WatcherError, match="different start key"):
        wait_for_armed(env.root, "wrong-key", timeout=0.1, interval=0.005, check_process=False)

    _insert_checkpoint(env.db_path, cp_id, source.iid, armed_state)
    thread.join(5)
    assert not thread.is_alive()
    result = result_box["result"]
    assert cancel_calls == [START_KEY]
    assert result["outcome"] == "cancel_sent_resumable"
    assert result["exit_code"] == 0
    assert result["requests_used"] == 1
    assert result["resume_count"] == 0
    assert result["stop_reason"] == "cancelled"
    outcome = json.loads((env.root / OUTCOME_NAME).read_text(encoding="utf-8"))
    assert outcome["outcome"] == "cancel_sent_resumable"
    assert outcome["checkpoint_id"] == cp_id


def test_watcher_records_terminal_before_cancel_without_sending_cancel(tmp_path, monkeypatch):
    source, env = _prepared_pilot(tmp_path, monkeypatch)
    cancel_calls: list[str] = []
    result_box: dict = {}

    def run_watcher() -> None:
        result_box["result"] = watch_for_cancel(
            env.root,
            START_KEY,
            lambda key: cancel_calls.append(key) or {"cancel_requested": True},
            timeout=2,
            interval=0.005,
            settle_timeout=1,
        )

    thread = threading.Thread(target=run_watcher, daemon=True)
    thread.start()
    wait_for_armed(env.root, START_KEY, timeout=2, interval=0.005, check_process=False)
    cp_id = "cp_done"
    _insert_checkpoint(
        env.db_path,
        cp_id,
        source.iid,
        _checkpoint_state(cp_id, source.iid, "completed", requests_used=6),
    )
    thread.join(5)
    assert not thread.is_alive()
    result = result_box["result"]
    assert cancel_calls == []
    assert result["outcome"] == "finalized_before_cancel"
    assert result["exit_code"] == 3
    assert result["checkpoint_status"] == "completed"
    assert result["requests_used"] == 6


def test_watcher_handles_cancel_accepted_but_run_finalizes_or_cancel_rejected(
    tmp_path, monkeypatch
):
    source, env = _prepared_pilot(tmp_path, monkeypatch)

    # Case 1: cancel accepted during the last operation, but the run completes
    # before another cancellation boundary is observed.
    cp_id = "cp_complete_race"
    active = _checkpoint_state(
        cp_id, source.iid, "active", requests_used=1, pending_operation="profile"
    )
    completed = _checkpoint_state(cp_id, source.iid, "completed", requests_used=6)
    calls: list[str] = []
    box: dict = {}

    def cancel_then_complete(key: str) -> dict:
        calls.append(key)
        _update_checkpoint(env.db_path, cp_id, completed)
        return {"cancel_requested": True}

    def run_watcher() -> None:
        box["result"] = watch_for_cancel(
            env.root,
            START_KEY,
            cancel_then_complete,
            timeout=3,
            interval=0.005,
            settle_timeout=2,
        )

    thread = threading.Thread(target=run_watcher, daemon=True)
    thread.start()
    wait_for_armed(env.root, START_KEY, timeout=2, interval=0.005, check_process=False)
    _insert_checkpoint(env.db_path, cp_id, source.iid, active)
    thread.join(5)
    assert not thread.is_alive()
    assert calls == [START_KEY]
    result = box["result"]
    assert result["outcome"] == "finalized_before_cancel"
    assert result["exit_code"] == 3
    assert result["checkpoint_status"] == "completed"

    # Case 2: cancel is rejected while the run stays active; no retry occurs.
    root2 = tmp_path / "pilot2"
    env2 = prepare_pilot_environment(
        root=root2,
        source_db=source.db,
        source_evidence_dir=source.evidence_dir,
    )
    cp_id2 = "cp_rejected"
    active2 = _checkpoint_state(
        cp_id2, source.iid, "active", requests_used=1, pending_operation="profile"
    )
    calls2: list[str] = []
    box2: dict = {}

    def rejected(key: str) -> dict:
        calls2.append(key)
        return {"cancel_requested": False}

    def run_watcher2() -> None:
        box2["result"] = watch_for_cancel(
            env2.root,
            START_KEY,
            rejected,
            timeout=3,
            interval=0.005,
            settle_timeout=2,
        )

    thread2 = threading.Thread(target=run_watcher2, daemon=True)
    thread2.start()
    wait_for_armed(env2.root, START_KEY, timeout=2, interval=0.005, check_process=False)
    _insert_checkpoint(env2.db_path, cp_id2, source.iid, active2)
    thread2.join(5)
    assert not thread2.is_alive()
    assert calls2 == [START_KEY]
    result2 = box2["result"]
    assert result2["outcome"] == "cancel_rejected"
    assert result2["exit_code"] == 2
    assert result2["pending_operation"] == "profile"


def test_checklist_dry_run_isolated_pilot_preflight_cancel_resume_verify(
    tmp_path, monkeypatch
):
    _block_sockets(monkeypatch)
    source, env = _prepared_pilot(tmp_path, monkeypatch)
    source_reports_before = _sha256_tree(source.reports_dir)
    source_evidence_before = _sha256_tree(source.evidence_dir)
    offline_lab = env.root / "offline_lab"
    offline_lab.mkdir(mode=0o700)
    lab = checkpoint_lab(
        tmp_path,
        monkeypatch,
        full_raw(),
        network=False,
        max_requests=18,
        environment=env,
        lab_root=offline_lab,
    )
    # Match the observed pilot environment exactly: no xfetch registration,
    # observed approval scope/expiry and one active non-proxied pool account.
    lab.app.router._providers.pop("xfetch-api-v1", None)
    monkeypatch.delenv("XFETCH_API_KEY", raising=False)
    pool_path = lab.tw._approval.pool_path
    with sqlite3.connect(pool_path) as pool_db:
        pool_db.execute("ALTER TABLE accounts ADD COLUMN locks TEXT DEFAULT '[]'")
        pool_db.execute("UPDATE accounts SET locks='[]'")
    pool_path.chmod(0o600)
    caps = frozenset({
        CapabilityName.PROFILE,
        CapabilityName.POSTS,
        CapabilityName.REPLIES,
        CapabilityName.SEARCH,
    })
    lab.tw._approval = replace(
        lab.tw._approval,
        capabilities=caps,
        about=False,
        network=frozenset(),
        network_target="",
        network_limit=0,
        expires_at=datetime(2026, 12, 31, 23, 59, 59, tzinfo=timezone.utc),
    )
    assert lab.app.settings.db_path == env.db_path
    assert lab.app.settings.data_dir == env.data_dir
    assert lab.app.settings.reports_dir == env.reports_dir
    assert lab.app.settings.evidence_dir == env.evidence_dir
    assert lab.app.evidence.evidence_dir == env.evidence_dir
    assert lab.app.repository.db_path == env.db_path

    # Shell A baseline artifact: historical investigation IDs and empty checkpoints.
    with sqlite3.connect(f"{env.db_path.as_uri()}?mode=ro", uri=True) as conn:
        baseline_ids = [
            row[0]
            for row in conn.execute(
                "SELECT investigation_id FROM investigations ORDER BY investigation_id"
            )
        ]
        assert conn.execute("SELECT count(*) FROM collection_checkpoints").fetchone()[0] == 0
    (env.root / "baseline-investigation-ids.json").write_text(
        json.dumps({"investigation_ids": baseline_ids, "checkpoint_rows": 0}, indent=2)
        + "\n",
        encoding="utf-8",
    )
    assert source.iid in baseline_ids

    client = TestClient(create_app(lab.app))
    canceller = TestClient(create_app(lab.app))

    # Shell C preflight files and documentation verifier.
    health = client.get("/health")
    capabilities = client.get("/api/v1/capabilities")
    preflight = client.get(
        "/api/v1/preflight",
        params={"username": lab.handle, "limit": 10, "provider_id": "twscrape"},
    )
    assert health.status_code == capabilities.status_code == preflight.status_code == 200
    (env.root / "health.json").write_text(health.text, encoding="utf-8")
    (env.root / "capabilities.json").write_text(capabilities.text, encoding="utf-8")
    (env.root / "preflight.json").write_text(preflight.text, encoding="utf-8")
    preflight_check = _doc_script(
        "provider_ids =", "preflight.json", "collection_plan", exclude=("write_text",)
    )
    result = _run_doc_script(preflight_check, PILOT_ROOT=str(env.root))
    assert result.returncode == 0, result.stderr + result.stdout

    # Build the start payload with the checklist's own Python snippet.
    start_builder = _doc_script(
        "start-request.json", "write_text", exclude=("read_text", "watcher-outcome.json")
    )
    result = _run_doc_script(
        start_builder,
        PILOT_ROOT=str(env.root),
        START_KEY=START_KEY,
        RESUME_KEY=RESUME_KEY,
    )
    assert result.returncode == 0, result.stderr
    start_payload = json.loads(
        (env.root / "start-request.json").read_text(encoding="utf-8")
    )
    assert start_payload["idempotency_key"] == START_KEY

    # Arm the real watcher first and require the armed handshake before start.
    watcher_box: dict = {}
    cancel_callback_calls: list[str] = []
    cancel_callback_fired = threading.Event()

    def cancel_via_testclient(key: str) -> dict:
        cancel_callback_calls.append(key)
        cancel_callback_fired.set()
        response = canceller.post(
            "/api/v1/collection/cancel", json={"idempotency_key": key}
        )
        assert response.status_code == 200
        return response.json()

    def run_watcher() -> None:
        watcher_box["result"] = watch_for_cancel(
            env.root,
            START_KEY,
            cancel_via_testclient,
            timeout=10,
            interval=0.005,
            settle_timeout=5,
        )

    watcher_thread = threading.Thread(target=run_watcher, daemon=True)
    watcher_thread.start()
    marker = wait_for_armed(
        env.root, START_KEY, timeout=3, interval=0.005, check_process=False
    )
    assert marker["start_key"] == START_KEY

    paused = threading.Event()
    release = threading.Event()
    lab.state.update(pause_at="profile", paused=paused, release=release)
    start_box: dict = {}

    def run_start() -> None:
        try:
            start_box["response"] = client.post(
                "/api/v1/investigations", json=start_payload
            )
        except BaseException as exc:  # surfaced after join
            start_box["error"] = exc

    start_thread = threading.Thread(target=run_start, daemon=True)
    start_thread.start()
    assert paused.wait(10), "profile request never paused for deterministic cancel"
    assert cancel_callback_fired.wait(10), "watcher did not trigger cancellation"
    release.set()
    start_thread.join(15)
    watcher_thread.join(10)
    assert not start_thread.is_alive()
    assert not watcher_thread.is_alive()
    assert "error" not in start_box, start_box.get("error")
    start_response = start_box["response"]
    assert start_response.status_code == 201, start_response.text
    (env.root / "start-cancel-response.json").write_text(
        start_response.text, encoding="utf-8"
    )
    watcher_result = watcher_box["result"]
    assert cancel_callback_calls == [START_KEY]
    assert watcher_result["outcome"] == "cancel_sent_resumable"
    assert watcher_result["exit_code"] == 0
    assert watcher_result["stop_reason"] == "cancelled"

    # Execute the checklist's post-start checker; it writes pilot-state.json.
    post_start_check = _doc_script(
        "baseline-investigation-ids.json",
        "watcher-outcome.json",
        "pilot-state.json",
        exclude=("write_text(json.dumps(payload",),
    )
    result = _run_doc_script(
        post_start_check,
        PILOT_ROOT=str(env.root),
        START_KEY=START_KEY,
    )
    assert result.returncode == 0, result.stderr + result.stdout
    pilot_state = json.loads(
        (env.root / "pilot-state.json").read_text(encoding="utf-8")
    )
    iid = pilot_state["investigation_id"]
    assert iid not in baseline_ids
    assert iid != "inv_57976bc6baa6"
    assert lab.calls == ["profile"]
    after_cancel = CheckpointJournal.load(lab.app.repository, pilot_state["checkpoint_id"])
    after_cancel.verify_integrity()
    assert after_cancel.state.status == "resumable"
    assert after_cancel.state.requests_used == pilot_state["cancel_requests_used_measured"]
    assert after_cancel.state.resume_count == 0
    assert after_cancel.state.stop_reason == "cancelled"
    assert after_cancel.state.raw_retained is True

    # Shell R: build resume/duplicate payloads with the checklist snippet.
    resume_builder = _doc_script(
        "resume-request.json", "write_text", exclude=("read_text",)
    )
    result = _run_doc_script(
        resume_builder,
        PILOT_ROOT=str(env.root),
        RESUME_KEY=RESUME_KEY,
    )
    assert result.returncode == 0, result.stderr
    resume_payload = json.loads(
        (env.root / "resume-request.json").read_text(encoding="utf-8")
    )
    duplicate_payload = json.loads(
        (env.root / "duplicate-request.json").read_text(encoding="utf-8")
    )
    assert resume_payload == {"provider_id": "twscrape", "idempotency_key": RESUME_KEY}
    assert duplicate_payload == resume_payload

    lab.state.update(pause_at=None, paused=None, release=None)
    resume = client.post(
        f"/api/v1/investigations/{iid}/collect", json=resume_payload
    )
    assert resume.status_code == 200, resume.text
    (env.root / "resume-response.json").write_text(resume.text, encoding="utf-8")
    assert lab.calls == APPROVED_SCOPE_CALLS

    checkpoint_snapshot = _doc_script(
        "CHECKPOINT_AFTER_RESUME", "checkpoint-after-resume.json"
    )
    result = _run_doc_script(
        checkpoint_snapshot,
        PILOT_ROOT=str(env.root),
        INV_ID=iid,
    )
    assert result.returncode == 0, result.stderr + result.stdout

    duplicate = client.post(
        f"/api/v1/investigations/{iid}/collect", json=duplicate_payload
    )
    assert duplicate.status_code == 409
    assert duplicate.json()["detail"]["code"] == "duplicate_live_request"
    (env.root / "duplicate-response.json").write_text(
        duplicate.text, encoding="utf-8"
    )
    assert lab.calls == APPROVED_SCOPE_CALLS

    evidence = client.post(f"/api/v1/investigations/{iid}/evidence/verify")
    assert evidence.status_code == 200
    (env.root / "evidence-verify.json").write_text(evidence.text, encoding="utf-8")

    report = client.get(f"/api/v1/investigations/{iid}")
    assert report.status_code == 200
    (env.root / "report.json").write_text(report.text, encoding="utf-8")

    exported = client.get(
        f"/api/v1/investigations/{iid}/export", params={"format": "json"}
    )
    assert exported.status_code == 200
    (env.root / "export-report.json").write_bytes(exported.content)

    final_check = _doc_script(
        "pilot_report_artifacts",
        "evidence-verify.json",
        "pilot-state.json",
        exclude=("CHECKPOINT_AFTER_RESUME",),
    )
    result = _run_doc_script(final_check, PILOT_ROOT=str(env.root))
    assert result.returncode == 0, result.stderr + result.stdout
    final_summary = json.loads(result.stdout)
    assert final_summary["investigation_id"] == iid
    assert final_summary["investigation_status"] == "PARTIAL_LIVE_SUCCESS"
    assert final_summary["report_status"] == "PARTIAL_LIVE_SUCCESS"
    assert final_summary["evidence_integrity"] == "VERIFIED"
    assert final_summary["checkpoint_status"] == "completed"
    assert final_summary["raw_retained"] is False
    assert isinstance(final_summary["requests_used_measured"], int)
    assert isinstance(final_summary["resume_count_measured"], int)
    assert 1 <= final_summary["requests_used_measured"] <= 6
    assert 1 <= final_summary["resume_count_measured"] <= 1
    assert final_summary["pilot_report_artifacts"]
    assert all(
        not str(item).startswith("/") for item in final_summary["pilot_report_artifacts"]
    )

    final_journal = CheckpointJournal.load(lab.app.repository, pilot_state["checkpoint_id"])
    final_journal.verify_integrity()
    assert final_journal.state.status == "completed"
    assert final_journal.state.raw_retained is False
    assert lab.app.repository.list_checkpoint_response_meta(
        pilot_state["checkpoint_id"]
    ) == []
    assert lab.calls == APPROVED_SCOPE_CALLS
    assert len(lab.app.repository.list_collection_runs(iid)) == 2

    # Pilot outputs are under env.root; production DB/evidence/reports untouched.
    assert lab.app.settings.reports_dir == env.reports_dir
    assert lab.app.settings.evidence_dir == env.evidence_dir
    assert any(path.is_file() for path in env.reports_dir.rglob("*"))
    verified = verify_pilot_environment(env)
    assert verified["ok"] is True
    assert verified["evidence_rows"] == verified["evidence_valid"]
    assert env.open_application().report(iid)["evidence_integrity"]["status"] == "VERIFIED"
    assert env.db_path.exists()
    assert sha256_file(source.db) == source.db_sha256
    assert _sha256_tree(source.evidence_dir) == source_evidence_before
    assert _sha256_tree(source.reports_dir) == source_reports_before
