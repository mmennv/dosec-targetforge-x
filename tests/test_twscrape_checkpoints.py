"""Offline durable-checkpoint and safe-resume checks for bounded twscrape runs.

Everything here uses temporary stores and an in-memory fake twscrape module.
No live X request is made and no xfetch credit can be spent.
"""

from __future__ import annotations

import json
import shutil
import sqlite3
import threading
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from targetforge_x.api.app import create_app
from targetforge_x.application import Application
from targetforge_x.collection.checkpoints import (
    CheckpointConflict,
    CheckpointCorruption,
    CheckpointJournal,
)
from targetforge_x.collection.service import STALE_RUN_SECONDS, LiveGuardError
from targetforge_x.evidence.hashing import sha256_bytes, sha256_file
from targetforge_x.models import CapabilityName, Investigation, utc_now
from targetforge_x.providers.base import RawResponse
from targetforge_x.providers.twscrape_provider import ENV_APPROVAL, ENV_ENABLE
from tests.test_phase20_twscrape_provider import TWEET, USER, _approval
from tests.test_twscrape_collection import synthetic

FULL_CALLS = [
    "profile",
    "tweets",
    "replies_authored",
    "at_target",
    "to_target",
    "from_target",
    "about",
    "followers",
    "following",
    "verified_followers",
    "reference",
    "reference",
]


def full_raw():
    """Synthetic fixture covering every bounded twscrape operation stage."""

    raw = synthetic()
    raw["tweets"] = [{
        "data": {"items": [{**TWEET, "legacy": {**TWEET["legacy"], "quoted_status_id_str": "9001"}}]}
    }]
    handle = USER["legacy"]["screen_name"]
    raw["about"] = {
        "data": {"user": {"result": {
            **USER,
            "core": {"screen_name": handle},
            "about_profile": {
                "account_based_in": "Egypt",
                "location_accurate": True,
                "source": "profile",
                "username_changes": {"count": 0},
            },
        }}}
    }
    entries = []
    for uid in range(44, 54):
        member = {
            "__typename": "User",
            "rest_id": str(uid),
            "legacy": {"screen_name": f"member{uid}"},
        }
        entries.append({
            "entryId": f"user-{uid}",
            "content": {"itemContent": {"user_results": {"result": member}}},
        })
    for key in ("followers", "following", "verified_followers"):
        raw[key] = [{"data": {"entries": entries}}]
    reference = {**TWEET, "rest_id": "9001", "legacy": {**TWEET["legacy"], "full_text": "quoted source"}}
    replied = {**TWEET, "rest_id": "70", "legacy": {**TWEET["legacy"], "full_text": "earlier post"}}
    raw["referenced_tweets"] = {
        "9001": {"data": {"tweetResult": {"result": reference}}},
        "70": {"data": {"tweetResult": {"result": replied}}},
    }
    return raw


def checkpoint_lab(
    tmp_path, monkeypatch, raw, *, network=False, stop=None, max_requests=18,
    environment=None, lab_root=None,
):
    monkeypatch.setenv("TARGETFORGE_OFFLINE", "1")
    monkeypatch.setenv(ENV_ENABLE, "1")
    monkeypatch.delenv(ENV_APPROVAL, raising=False)
    monkeypatch.setenv("XFETCH_API_KEY", "offline-only")
    monkeypatch.setenv("TARGETFORGE_MAX_REQUESTS", str(max_requests))
    monkeypatch.setenv("TARGETFORGE_LIVE_COOLDOWN_SECONDS", "0")
    lab_root = Path(lab_root) if lab_root is not None else Path(tmp_path)
    if environment is None:
        app = Application.build(data_dir=tmp_path / "db", reports_dir=tmp_path / "reports")
    else:
        monkeypatch.setenv("TARGETFORGE_DATA_DIR", str(environment.data_dir))
        monkeypatch.setenv("TARGETFORGE_DB_PATH", str(environment.db_path))
        monkeypatch.setenv("TARGETFORGE_REPORTS_DIR", str(environment.reports_dir))
        app = environment.open_application()
    tw = app.router.get("twscrape")
    target = raw["profile"]["data"]["user"]["result"]
    handle = target.get("core", target.get("legacy"))["screen_name"]
    tw._approval = replace(
        _approval(lab_root, (handle,), list(CapabilityName)),
        about=network,
        network=frozenset(("followers", "following", "verified_followers")) if network else frozenset(),
        network_target=handle,
        network_limit=10,
    )
    state = {"stop": stop, "crashed": False, "cancelled_once": False}
    calls = []

    def maybe_cancel(key):
        if state["stop"] != "cancel" or state["cancelled_once"]:
            return
        if key != state.get("cancel_at", "tweets"):
            return
        state["cancelled_once"] = True
        assert not tw.cancel("wrong")
        assert tw.cancel(state.get("request_key", "test-key"))

    def maybe_pause(key):
        if state.get("pause_at") != key:
            return
        state["paused"].set()
        assert state["release"].wait(10), "test did not release paused transport"

    def reply(payload, status=200, headers=None):
        return SimpleNamespace(
            content=json.dumps(payload, ensure_ascii=False).encode(),
            headers=headers or {},
            status_code=status,
        )

    pool_path = lab_root / "pool.sqlite"

    class Offline:
        def __init__(self, *args, **kw):
            assert args[0] == str(pool_path)

        async def user_by_login_raw(self, name):
            calls.append("profile")
            assert name == handle
            maybe_pause("profile")
            if state["stop"] == "auth":
                return reply({}, 401)
            maybe_cancel("profile")
            return reply(raw["profile"])

        async def user_about_raw(self, name):
            calls.append("about")
            assert name == handle
            maybe_pause("about")
            maybe_cancel("about")
            return reply(raw["about"])

        async def tweet_details_raw(self, uid):
            calls.append("reference")
            maybe_pause("reference")
            maybe_cancel("reference")
            detail = raw.get("referenced_tweets", {}).get(str(uid))
            return reply(detail) if detail else None

        async def search_raw(self, q, limit, kv):
            assert kv["count"] == limit
            key = {"@" + handle: "at_target", "from:" + handle: "from_target",
                   "to:" + handle: "to_target"}[q]
            calls.append(key)
            maybe_pause(key)
            maybe_cancel(key)
            yield reply(raw["search"][key]["pages"][0])
            pytest.fail("Unexpected second page")

        def pages(key):
            async def stream(self, uid, limit, kv):
                assert kv["count"] == limit
                assert uid == int(target["rest_id"]) and 1 <= limit <= 10
                calls.append(key)
                maybe_pause(key)
                if key == "replies_authored" and state["stop"] == "limit":
                    yield reply({}, 429)
                elif key == "replies_authored" and state["stop"] == "mid_auth":
                    yield reply({}, 401)
                else:
                    maybe_cancel(key)
                    yield reply(raw[key][0])
                pytest.fail("Unexpected second page")
            return stream

        user_tweets_raw = pages("tweets")
        user_tweets_and_replies_raw = pages("replies_authored")
        followers_raw = pages("followers")
        following_raw = pages("following")
        verified_followers_raw = pages("verified_followers")

    monkeypatch.setattr(tw, "_twscrape_module", lambda: SimpleNamespace(API=Offline))
    monkeypatch.setattr(
        app.router.get("xfetch-api-v1"),
        "collect_username",
        lambda *a, **kw: pytest.fail("implicit paid collection"),
    )
    client = TestClient(create_app(app))
    return SimpleNamespace(
        app=app,
        client=client,
        calls=calls,
        handle=handle,
        state=state,
        tw=tw,
        raw=raw,
        tmp_path=tmp_path,
        environment=environment,
        lab_root=lab_root,
    )


def crash_after_record(monkeypatch, state, key):
    original = CheckpointJournal.record_operation

    def wrapped(self, op_key, *args, **kwargs):
        result = original(self, op_key, *args, **kwargs)
        if op_key == key and not state["crashed"]:
            state["crashed"] = True
            raise RuntimeError("simulated crash after durable checkpoint commit")
        return result

    monkeypatch.setattr(CheckpointJournal, "record_operation", wrapped)


def verify_report(app, outcome):
    iid = outcome.investigation.investigation_id
    report = app.report(iid)
    assert report["evidence_integrity"]["status"] == "VERIFIED", outcome.run.error_message
    assert all(item.valid for item in app.verify_evidence(iid))
    return report, iid


def live_action_count(app):
    with app.repository.transaction() as conn:
        return conn.execute("SELECT count(*) FROM live_action_log").fetchone()[0]


def evidence_snapshot(app, investigation_id):
    snapshot = {}
    for record in app.repository.list_evidence(investigation_id):
        path = app.evidence.resolve_path(record)
        snapshot[record.evidence_id] = (str(path), sha256_file(path))
    return snapshot


def checkpoint_row(app, investigation_id):
    row = app.repository.latest_resumable_checkpoint(investigation_id)
    assert row is not None
    return row, CheckpointJournal.load(app.repository, row["checkpoint_id"])


# ---------------------------------------------------------------------------
# Durable journal primitives
# ---------------------------------------------------------------------------

def test_checkpoint_journal_is_atomic_idempotent_and_prunes(tmp_path):
    app = Application.build(data_dir=tmp_path / "data", reports_dir=tmp_path / "reports")
    inv = Investigation(target_username="example", provider="twscrape")
    app.repository.create_investigation(inv)
    raw = RawResponse(
        source_url="https://x.com/example",
        endpoint="twscrape GraphQL UserByScreenName",
        body=b'{"data":{"ok":true}}',
        http_status=200,
        request_metadata={"x-rate-limit-remaining": "5"},
    )
    journal = CheckpointJournal.create(
        app.repository,
        investigation_id=inv.investigation_id,
        run_id="run_test",
        provider="twscrape",
        target_username="example",
        requested_limit=10,
        max_requests=3,
        fingerprint="f" * 64,
        context={"schema_version": 1},
    )
    journal.reserve_request("profile")
    operation = journal.record_operation(
        "profile",
        dataset="profile",
        raw=raw,
        target_account_id="42",
        item_count=1,
        returned_count=1,
        progress={
            "issues": {},
            "dataset_counts": {"profile": 1},
            "returned_counts": {},
            "stop_reason": None,
            "rate_limit_reset": None,
        },
    )
    again = journal.record_operation(
        "profile", dataset="profile", raw=raw, target_account_id="42",
        item_count=1, returned_count=1,
    )
    assert again == operation
    assert len(journal.operations) == 1
    assert len(app.repository.list_checkpoint_response_meta(journal.checkpoint_id)) == 1

    loaded = CheckpointJournal.load(app.repository, journal.checkpoint_id)
    loaded.verify_integrity()
    restored = loaded.load_raw("profile")
    assert restored.body == raw.body
    assert restored.capture_id == raw.capture_id
    assert restored.request_metadata == raw.request_metadata

    with pytest.raises(CheckpointConflict):
        loaded.record_operation(
            "profile",
            dataset="profile",
            raw=RawResponse(source_url=raw.source_url, endpoint=raw.endpoint, body=b"different"),
        )

    loaded.reserve_request("operation:posts")
    loaded.reserve_request("operation:replies")
    with pytest.raises(CheckpointConflict):
        loaded.reserve_request("operation:mentions")

    loaded.finalize("resumable", run_id="run_test")
    resumable = CheckpointJournal.load(app.repository, journal.checkpoint_id)
    resumable.verify_integrity()
    assert resumable.state.raw_retained is True
    assert resumable.load_raw("profile").capture_id == raw.capture_id

    resumable.finalize("completed", run_id="run_test")
    assert resumable.state.raw_retained is False
    assert app.repository.list_checkpoint_response_meta(journal.checkpoint_id) == []
    completed = CheckpointJournal.load(app.repository, journal.checkpoint_id)
    completed.verify_integrity()
    assert completed.operations[0].response_sha256 == sha256_bytes(raw.body)
    assert completed.operations[0].source_url == raw.source_url
    with pytest.raises(CheckpointCorruption):
        completed.load_raw("profile")


def test_checkpoint_record_rolls_back_raw_when_state_write_fails(tmp_path, monkeypatch):
    app = Application.build(data_dir=tmp_path / "data", reports_dir=tmp_path / "reports")
    inv = Investigation(target_username="example", provider="twscrape")
    app.repository.create_investigation(inv)
    journal = CheckpointJournal.create(
        app.repository,
        investigation_id=inv.investigation_id,
        run_id="run_atomic",
        provider="twscrape",
        target_username="example",
        requested_limit=10,
        max_requests=3,
        fingerprint="a" * 64,
        context={"schema_version": 1},
    )
    journal.reserve_request("profile")
    raw = RawResponse(
        source_url="https://x.com/example",
        endpoint="twscrape GraphQL UserByScreenName",
        body=b'{"data":{"ok":true}}',
        http_status=200,
    )
    original_update = app.repository.update_checkpoint_row
    failing = {"enabled": True}

    def maybe_fail(*args, **kwargs):
        if failing["enabled"] and kwargs.get("conn") is not None:
            raise RuntimeError("simulated state write failure")
        return original_update(*args, **kwargs)

    monkeypatch.setattr(app.repository, "update_checkpoint_row", maybe_fail)
    with pytest.raises(RuntimeError):
        journal.record_operation("profile", dataset="profile", raw=raw, target_account_id="42")
    assert app.repository.list_checkpoint_response_meta(journal.checkpoint_id) == []
    reloaded = CheckpointJournal.load(app.repository, journal.checkpoint_id)
    assert reloaded.operations == []
    assert reloaded.state.target_account_id is None
    assert reloaded.state.pending_operation == "profile"

    failing["enabled"] = False
    journal.record_operation("profile", dataset="profile", raw=raw, target_account_id="42")
    journal.verify_integrity()
    assert len(app.repository.list_checkpoint_response_meta(journal.checkpoint_id)) == 1


# ---------------------------------------------------------------------------
# Interruption after every stage and offline replay
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "crash_key",
    [
        "profile",
        "operation:posts",
        "operation:replies",
        "operation:mentions",
        "operation:received",
        "operation:from_target",
        "about",
        "followers",
        "following",
        "verified_followers",
        "reference:9001",
        "reference:70",
    ],
)
def test_interruption_after_each_stage_resumes_without_refetching_completed_ops(
    tmp_path, monkeypatch, crash_key
):
    lab = checkpoint_lab(tmp_path, monkeypatch, full_raw(), network=True)
    crash_after_record(monkeypatch, lab.state, crash_key)

    first = lab.app.collection.investigate(lab.handle, idempotency_key="test-key")
    iid = first.investigation.investigation_id
    assert first.run.error_code == "internal_error"
    calls_after_crash = list(lab.calls)
    assert calls_after_crash and len(calls_after_crash) <= len(FULL_CALLS)
    assert calls_after_crash == FULL_CALLS[:len(calls_after_crash)]

    row, journal = checkpoint_row(lab.app, iid)
    journal.verify_integrity()
    completed = [op.key for op in journal.operations if op.status == "completed"]
    assert completed
    assert crash_key in completed
    assert journal.state.status == "active"
    assert journal.state.target_account_id == USER["rest_id"]
    assert journal.state.raw_retained is True
    assert lab.app.repository.list_evidence(iid) == []

    record = lab.app.collection.recollect(iid)
    assert lab.calls[len(calls_after_crash):] == FULL_CALLS[len(calls_after_crash):]
    report, _ = verify_report(lab.app, record)
    assert record.run.error_code is None or "partial" in (record.run.error_code or "")
    groups = {item["dataset"]: item for item in report["collection"]["datasets"]}
    assert groups["own_tweets"]["collected_count"] == 2
    assert groups["about"]["collected_count"] == 1
    assert groups["referenced_tweets"]["collected_count"] == 2
    for key in ("followers", "following", "verified_followers"):
        assert groups[key]["collected_count"] == 10
    post_ids = {post["post_id"] for post in report["posts"]}
    assert len(post_ids) == len(report["posts"]) == 2

    finished = lab.app.repository.get_checkpoint_row(row["checkpoint_id"])
    final_journal = CheckpointJournal.load(lab.app.repository, row["checkpoint_id"])
    final_journal.verify_integrity()
    assert finished["status"] == "completed"
    assert final_journal.state.raw_retained is False
    assert final_journal.state.resume_count == 1
    assert final_journal.state.finalized_run_id == record.run.run_id
    assert len(final_journal.operations) == len(FULL_CALLS)
    assert lab.app.repository.list_checkpoint_response_meta(row["checkpoint_id"]) == []
    assert all(op.cursor_in_sha256 is None and op.cursor_out_sha256 is None
               for op in final_journal.operations)
    assert "test-approval" in json.dumps(final_journal.state.context)
    assert "pool.sqlite" not in json.dumps(final_journal.state.context)


def test_interrupted_running_run_recovers_stale_then_resumes_checkpoint(tmp_path, monkeypatch):
    lab = checkpoint_lab(tmp_path, monkeypatch, full_raw(), network=True)
    crash_after_record(monkeypatch, lab.state, "operation:posts")

    test_crash = RuntimeError("simulated process death while RUNNING")
    original_failure = lab.app.collection._finish_unexpected_failure

    def die_instead(*args, **kwargs):
        raise test_crash

    monkeypatch.setattr(lab.app.collection, "_finish_unexpected_failure", die_instead)
    with pytest.raises(RuntimeError, match="simulated process death"):
        lab.app.collection.investigate(lab.handle, idempotency_key="test-key")
    iid = lab.app.repository.list_investigations()[0].investigation_id
    runs = lab.app.repository.list_collection_runs(iid)
    assert len(runs) == 1
    stale = runs[0]
    assert stale.status.value == "RUNNING"
    calls_after_crash = list(lab.calls)
    assert calls_after_crash == FULL_CALLS[:2]
    actions_before = live_action_count(lab.app)
    row, journal = checkpoint_row(lab.app, iid)
    assert journal.state.status == "active"
    assert [op.key for op in journal.operations if op.status == "completed"] == [
        "profile", "operation:posts"
    ]

    # A fresh RUNNING run blocks resume without reserving another live action.
    with pytest.raises(LiveGuardError) as excinfo:
        lab.app.collection.recollect(iid)
    assert excinfo.value.code == "run_in_progress"
    assert lab.calls == calls_after_crash
    assert live_action_count(lab.app) == actions_before
    assert lab.app.repository.list_collection_runs(iid)[0].status.value == "RUNNING"

    # After the stale threshold, the old run is recovered as interrupted and
    # the durable checkpoint resumes under a new run id.
    old_started = (utc_now() - timedelta(seconds=STALE_RUN_SECONDS + 60)).isoformat()
    with lab.app.repository.transaction() as conn:
        conn.execute(
            "UPDATE collection_runs SET started_at=? WHERE run_id=?",
            (old_started, stale.run_id),
        )
    monkeypatch.setattr(lab.app.collection, "_finish_unexpected_failure", original_failure)
    resumed = lab.app.collection.recollect(iid)
    assert lab.calls[len(calls_after_crash):] == FULL_CALLS[2:]
    assert resumed.run.run_id != stale.run_id
    runs_by_id = {run.run_id: run for run in lab.app.repository.list_collection_runs(iid)}
    assert runs_by_id[stale.run_id].status.value == "FAILED"
    assert runs_by_id[stale.run_id].error_code == "interrupted"
    assert any("recovered before resume" in item for item in runs_by_id[stale.run_id].limitations)
    assert runs_by_id[stale.run_id].evidence_collected == 0
    report, _ = verify_report(lab.app, resumed)
    groups = {item["dataset"]: item for item in report["collection"]["datasets"]}
    assert groups["own_tweets"]["collected_count"] == 2
    final_journal = CheckpointJournal.load(lab.app.repository, row["checkpoint_id"])
    final_journal.verify_integrity()
    assert final_journal.state.status == "completed"
    assert final_journal.state.raw_retained is False


# ---------------------------------------------------------------------------
# Soft partial runs (429 / expired session / cancellation) resume safely
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    ("stop", "reason", "expected_prefix_calls"),
    [
        ("limit", "rate_limited", 3),
        ("mid_auth", "access_blocked", 3),
        ("cancel", "cancelled", 2),
    ],
)
def test_partial_run_resumes_replays_verified_evidence_without_duplicates(
    tmp_path, monkeypatch, stop, reason, expected_prefix_calls
):
    lab = checkpoint_lab(tmp_path, monkeypatch, full_raw(), network=True, stop=stop)
    pool_before = (tmp_path / "pool.sqlite").read_bytes()
    first = lab.app.collection.investigate(lab.handle, idempotency_key="test-key")
    iid = first.investigation.investigation_id
    assert first.run.error_code == reason
    assert len(lab.calls) == expected_prefix_calls
    report_before, _ = verify_report(lab.app, first)
    groups_before = {item["dataset"]: item for item in report_before["collection"]["datasets"]}
    assert groups_before["own_tweets"]["collected_count"] == 1

    evidence_before = evidence_snapshot(lab.app, iid)
    assert evidence_before
    earlier_evidence_ids = set(evidence_before)
    row, journal = checkpoint_row(lab.app, iid)
    assert journal.state.status == "resumable"
    assert journal.state.stop_reason == reason
    assert journal.state.raw_retained is True
    assert journal.state.target_account_id == USER["rest_id"]
    assert [op.key for op in journal.operations if op.status == "completed"] == [
        "profile", "operation:posts"
    ]
    assert journal.state.requests_used == expected_prefix_calls
    assert journal.state.dataset_counts.get("profile") == 1
    journal.verify_integrity()
    for op in journal.operations:
        if op.status == "completed":
            raw = journal.load_raw(op.key)
            assert op.response_sha256 == sha256_bytes(raw.body)
            assert raw.capture_id == op.response_capture_id
            assert op.source_url and op.endpoint
            assert op.fetched_at == raw.fetched_at

    state_json = json.dumps(journal.state.model_dump(mode="json"))
    assert "auth_token" not in state_json and "ct0" not in state_json
    assert "pool_path" not in journal.state.context["session"]
    assert str(tmp_path / "pool.sqlite") not in state_json

    lab.state["stop"] = None
    calls_before_resume = len(lab.calls)
    resumed = lab.app.collection.recollect(iid)
    assert lab.calls[calls_before_resume:] == FULL_CALLS[2:]
    assert "profile" not in lab.calls[calls_before_resume:]
    assert "tweets" not in lab.calls[calls_before_resume:]
    report_after, _ = verify_report(lab.app, resumed)
    groups = {item["dataset"]: item for item in report_after["collection"]["datasets"]}
    assert groups["own_tweets"]["collected_count"] == 2
    assert groups["about"]["collected_count"] == 1
    assert groups["referenced_tweets"]["collected_count"] == 2
    for key in ("followers", "following", "verified_followers"):
        assert groups[key]["collected_count"] == 10
    post_ids = {post["post_id"] for post in report_after["posts"]}
    assert len(post_ids) == len(report_after["posts"]) == 2

    # Historical evidence and the earlier run remain intact and verify.
    evidence_after = evidence_snapshot(lab.app, iid)
    assert earlier_evidence_ids <= set(evidence_after)
    for eid in earlier_evidence_ids:
        assert evidence_after[eid] == evidence_before[eid]
    runs = {run.run_id: run for run in lab.app.repository.list_collection_runs(iid)}
    assert runs[first.run.run_id].error_code == reason
    assert runs[resumed.run.run_id].evidence_collected == len(evidence_after) - len(evidence_before)

    final_journal = CheckpointJournal.load(lab.app.repository, row["checkpoint_id"])
    final_journal.verify_integrity()
    assert final_journal.state.status == "completed"
    assert final_journal.state.resume_count == 1
    assert final_journal.state.previous_stop_reason == reason
    assert final_journal.state.rate_limit_reset is None
    assert final_journal.state.raw_retained is False
    assert lab.app.repository.list_checkpoint_response_meta(row["checkpoint_id"]) == []
    assert (tmp_path / "pool.sqlite").read_bytes() == pool_before


def test_profile_auth_failure_checkpoint_resumes_after_session_restored(tmp_path, monkeypatch):
    lab = checkpoint_lab(tmp_path, monkeypatch, full_raw(), network=True, stop="auth")
    pool_before = (tmp_path / "pool.sqlite").read_bytes()
    first = lab.app.collection.investigate(lab.handle, idempotency_key="test-key")
    iid = first.investigation.investigation_id
    assert first.run.error_code == "access_blocked"
    assert lab.calls == ["profile"]
    row, journal = checkpoint_row(lab.app, iid)
    assert journal.state.status == "resumable"
    assert journal.state.operations == []
    assert journal.state.requests_used == 1
    assert journal.state.stop_reason == "access_blocked"
    assert lab.app.repository.list_evidence(iid) == []

    lab.state["stop"] = None
    resumed = lab.app.collection.recollect(iid)
    assert lab.calls == ["profile", *FULL_CALLS]
    report, _ = verify_report(lab.app, resumed)
    groups = {item["dataset"]: item for item in report["collection"]["datasets"]}
    assert groups["own_tweets"]["collected_count"] == 2
    assert (tmp_path / "pool.sqlite").read_bytes() == pool_before
    assert len(lab.tw._approval.targets) == 1
    final_journal = CheckpointJournal.load(lab.app.repository, row["checkpoint_id"])
    final_journal.verify_integrity()
    assert final_journal.state.status == "completed"
    assert final_journal.state.raw_retained is False


# ---------------------------------------------------------------------------
# Rate limit reset and exhausted budget guards
# ---------------------------------------------------------------------------

def test_rate_limit_reset_and_pool_lock_block_resume_without_side_effects(tmp_path, monkeypatch):
    lab = checkpoint_lab(tmp_path, monkeypatch, full_raw(), network=True, stop="limit")
    pool = tmp_path / "pool.sqlite"
    future = (datetime.now(timezone.utc) + timedelta(hours=1)).strftime("%Y-%m-%d %H:%M:%S")
    with sqlite3.connect(pool) as db:
        db.execute("ALTER TABLE accounts ADD COLUMN locks TEXT NOT NULL DEFAULT '{}'")
        db.execute("UPDATE accounts SET locks = ?", (json.dumps({"UserTweetsAndReplies": future}),))
    pool.chmod(0o600)

    first = lab.app.collection.investigate(lab.handle, idempotency_key="test-key")
    iid = first.investigation.investigation_id
    assert first.run.error_code == "rate_limited"
    row, journal = checkpoint_row(lab.app, iid)
    assert journal.state.status == "resumable"
    assert journal.state.rate_limit_reset is not None
    assert journal.state.rate_limit_reset > datetime.now(timezone.utc).isoformat()
    calls_before = list(lab.calls)
    actions_before = live_action_count(lab.app)
    runs_before = len(lab.app.repository.list_collection_runs(iid))
    evidence_before = evidence_snapshot(lab.app, iid)

    lab.state["stop"] = None
    with pytest.raises(LiveGuardError) as excinfo:
        lab.app.collection.recollect(iid)
    assert excinfo.value.code == "rate_limit_wait"
    assert lab.calls == calls_before
    assert live_action_count(lab.app) == actions_before
    assert len(lab.app.repository.list_collection_runs(iid)) == runs_before
    assert evidence_snapshot(lab.app, iid) == evidence_before
    unchanged = CheckpointJournal.load(lab.app.repository, row["checkpoint_id"])
    assert unchanged.state.status == "resumable"

    # Even if the recorded reset elapsed, a locked collector pool still blocks.
    past = (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat()
    elapsed = CheckpointJournal.load(lab.app.repository, row["checkpoint_id"])
    elapsed.record_stop("rate_limited", error_code="rate_limited", rate_limit_reset=past)
    with pytest.raises(LiveGuardError) as excinfo:
        lab.app.collection.recollect(iid)
    assert excinfo.value.code == "rate_limit_wait"
    assert lab.calls == calls_before
    assert live_action_count(lab.app) == actions_before

    # After the pool lock expires, resume replays completed operations offline.
    with sqlite3.connect(pool) as db:
        db.execute("UPDATE accounts SET locks = '{}'")
    pool.chmod(0o600)
    resumed = lab.app.collection.recollect(iid)
    assert lab.calls[len(calls_before):] == FULL_CALLS[2:]
    verify_report(lab.app, resumed)
    final_journal = CheckpointJournal.load(lab.app.repository, row["checkpoint_id"])
    final_journal.verify_integrity()
    assert final_journal.state.status == "completed"
    assert final_journal.state.raw_retained is False
    assert final_journal.state.resume_count == 1


def test_exhausted_checkpoint_budget_refuses_resume_without_calling_provider(tmp_path, monkeypatch):
    lab = checkpoint_lab(
        tmp_path, monkeypatch, full_raw(), network=True, stop="limit", max_requests=3
    )
    first = lab.app.collection.investigate(lab.handle, idempotency_key="test-key")
    iid = first.investigation.investigation_id
    assert first.run.error_code == "rate_limited"
    row, journal = checkpoint_row(lab.app, iid)
    assert journal.state.status == "resumable"
    assert journal.state.requests_used == journal.state.max_requests == 3
    calls_before = list(lab.calls)
    actions_before = live_action_count(lab.app)
    runs_before = len(lab.app.repository.list_collection_runs(iid))

    lab.state["stop"] = None
    with pytest.raises(LiveGuardError) as excinfo:
        lab.app.collection.recollect(iid)
    assert excinfo.value.code == "checkpoint_budget_exhausted"
    assert lab.calls == calls_before
    assert live_action_count(lab.app) == actions_before
    assert len(lab.app.repository.list_collection_runs(iid)) == runs_before


# ---------------------------------------------------------------------------
# Compatibility validation before any live guard reservation
# ---------------------------------------------------------------------------

def test_incompatible_approval_scope_session_config_and_limits_refuse_resume(
    tmp_path, monkeypatch
):
    lab = checkpoint_lab(tmp_path, monkeypatch, full_raw(), network=True)
    crash_after_record(monkeypatch, lab.state, "profile")
    first = lab.app.collection.investigate(lab.handle, idempotency_key="test-key")
    iid = first.investigation.investigation_id
    assert first.run.error_code == "internal_error"
    lab.state["crashed"] = True
    calls_before = list(lab.calls)
    actions_before = live_action_count(lab.app)
    runs_before = len(lab.app.repository.list_collection_runs(iid))
    original_approval = lab.tw._approval
    original_settings = lab.app.collection.settings

    def assert_refused(code="checkpoint_incompatible"):
        with pytest.raises(LiveGuardError) as excinfo:
            lab.app.collection.recollect(iid)
        assert excinfo.value.code == code
        assert lab.calls == calls_before
        assert live_action_count(lab.app) == actions_before
        assert len(lab.app.repository.list_collection_runs(iid)) == runs_before

    # 1. Approval expiry.
    lab.tw._approval = replace(
        original_approval, expires_at=datetime.now(timezone.utc) - timedelta(days=1)
    )
    assert_refused()
    lab.tw._approval = original_approval

    # 2. Approval capability scope changed.
    lab.tw._approval = replace(
        original_approval,
        capabilities=frozenset(c for c in original_approval.capabilities
                               if c is not CapabilityName.REPLIES),
    )
    assert_refused()
    lab.tw._approval = original_approval

    # 3. Approved target scope changed.
    lab.tw._approval = replace(original_approval, targets=frozenset(("another", lab.handle)))
    assert_refused()
    lab.tw._approval = original_approval

    # 4. Session pool aggregate configuration changed (second account added).
    pool = tmp_path / "pool.sqlite"
    with sqlite3.connect(pool) as db:
        db.execute("INSERT INTO accounts(active, proxy) VALUES (0, NULL)")
    pool.chmod(0o600)
    assert_refused()
    with sqlite3.connect(pool) as db:
        db.execute("DELETE FROM accounts WHERE active = 0")
    pool.chmod(0o600)

    # 5. Effective request limit changed between runs.
    lab.app.collection.settings = replace(original_settings, live_max_requests=10)
    assert_refused()
    lab.app.collection.settings = original_settings

    # 6. Requested post limit recorded in the checkpoint changed.
    row = lab.app.repository.latest_resumable_checkpoint(iid)
    state = json.loads(row["state_json"])
    original_limit = state["requested_limit"]
    state["requested_limit"] = 5
    with lab.app.repository.transaction() as conn:
        conn.execute(
            "UPDATE collection_checkpoints SET state_json=? WHERE checkpoint_id=?",
            (json.dumps(state), row["checkpoint_id"]),
        )
    assert_refused()

    # Restore the original checkpoint payload and prove resume then succeeds.
    with lab.app.repository.transaction() as conn:
        conn.execute(
            "UPDATE collection_checkpoints SET state_json=? WHERE checkpoint_id=?",
            (json.dumps({**state, "requested_limit": original_limit}), row["checkpoint_id"]),
        )
    resumed = lab.app.collection.recollect(iid)
    assert lab.calls[len(calls_before):] == FULL_CALLS[1:]
    verify_report(lab.app, resumed)
    final_journal = CheckpointJournal.load(lab.app.repository, row["checkpoint_id"])
    final_journal.verify_integrity()
    assert final_journal.state.status == "completed"
    assert final_journal.state.raw_retained is False


# ---------------------------------------------------------------------------
# Corrupted checkpoints are rejected before any live action or run
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "mutation",
    [
        "raw_body",
        "raw_hash",
        "delete_raw",
        "response_json",
        "state_json",
        "operation_hash",
        "column_target",
    ],
)
def test_corrupted_checkpoint_is_rejected_before_live_action(tmp_path, monkeypatch, mutation):
    lab = checkpoint_lab(tmp_path, monkeypatch, full_raw(), network=True)
    crash_after_record(monkeypatch, lab.state, "profile")
    first = lab.app.collection.investigate(lab.handle, idempotency_key="test-key")
    iid = first.investigation.investigation_id
    lab.state["crashed"] = True
    row, journal = checkpoint_row(lab.app, iid)
    checkpoint_id = row["checkpoint_id"]
    calls_before = list(lab.calls)
    actions_before = live_action_count(lab.app)
    runs_before = len(lab.app.repository.list_collection_runs(iid))
    status_before = lab.app.repository.get_investigation(iid).status

    with lab.app.repository.transaction() as conn:
        if mutation == "raw_body":
            response = conn.execute(
                "SELECT raw_body FROM collection_checkpoint_responses "
                "WHERE checkpoint_id=? AND operation='profile'",
                (checkpoint_id,),
            ).fetchone()
            body = bytes(response["raw_body"])
            tampered = bytes([body[0] ^ 1]) + body[1:]
            conn.execute(
                "UPDATE collection_checkpoint_responses SET raw_body=? "
                "WHERE checkpoint_id=? AND operation='profile'",
                (tampered, checkpoint_id),
            )
        elif mutation == "raw_hash":
            conn.execute(
                "UPDATE collection_checkpoint_responses SET raw_sha256=? "
                "WHERE checkpoint_id=? AND operation='profile'",
                ("0" * 64, checkpoint_id),
            )
        elif mutation == "delete_raw":
            conn.execute(
                "DELETE FROM collection_checkpoint_responses "
                "WHERE checkpoint_id=? AND operation='profile'",
                (checkpoint_id,),
            )
        elif mutation == "response_json":
            conn.execute(
                "UPDATE collection_checkpoint_responses SET response_json='{broken' "
                "WHERE checkpoint_id=? AND operation='profile'",
                (checkpoint_id,),
            )
        elif mutation == "state_json":
            conn.execute(
                "UPDATE collection_checkpoints SET state_json='{broken' WHERE checkpoint_id=?",
                (checkpoint_id,),
            )
        elif mutation == "operation_hash":
            state = json.loads(row["state_json"])
            state["operations"][0]["response_sha256"] = "0" * 64
            conn.execute(
                "UPDATE collection_checkpoints SET state_json=? WHERE checkpoint_id=?",
                (json.dumps(state), checkpoint_id),
            )
        elif mutation == "column_target":
            conn.execute(
                "UPDATE collection_checkpoints SET target_username='someone_else' "
                "WHERE checkpoint_id=?",
                (checkpoint_id,),
            )

    with pytest.raises(LiveGuardError) as excinfo:
        lab.app.collection.recollect(iid)
    assert excinfo.value.code == "invalid_checkpoint"
    assert lab.calls == calls_before
    assert live_action_count(lab.app) == actions_before
    assert len(lab.app.repository.list_collection_runs(iid)) == runs_before
    assert lab.app.repository.get_investigation(iid).status == status_before
    assert lab.app.repository.list_evidence(iid) == []


def test_corrupted_checkpoint_api_returns_conflict_without_network(tmp_path, monkeypatch):
    lab = checkpoint_lab(tmp_path, monkeypatch, full_raw(), network=True)
    crash_after_record(monkeypatch, lab.state, "profile")
    first = lab.app.collection.investigate(lab.handle, idempotency_key="test-key")
    iid = first.investigation.investigation_id
    lab.state["crashed"] = True
    row = lab.app.repository.latest_resumable_checkpoint(iid)
    with lab.app.repository.transaction() as conn:
        conn.execute(
            "DELETE FROM collection_checkpoint_responses WHERE checkpoint_id=?",
            (row["checkpoint_id"],),
        )
    calls_before = list(lab.calls)
    response = lab.client.post(f"/api/v1/investigations/{iid}/collect", json={})
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "invalid_checkpoint"
    assert lab.calls == calls_before


# ---------------------------------------------------------------------------
# Empty pages and no invented cursors
# ---------------------------------------------------------------------------

def test_empty_pages_are_durable_completed_operations_without_invented_cursors(tmp_path, monkeypatch):
    raw = full_raw()
    raw["tweets"] = [{"data": {"items": []}}]
    raw["replies_authored"] = [{"data": {"items": []}}]
    for key in ("at_target", "to_target", "from_target"):
        raw["search"][key]["pages"] = [{"data": {"items": []}}]
    for key in ("followers", "following", "verified_followers"):
        raw[key] = [{"data": {"entries": []}}]
    raw.pop("referenced_tweets", None)
    expected = [
        "profile", "tweets", "replies_authored", "at_target", "to_target",
        "from_target", "about", "followers", "following", "verified_followers",
    ]

    lab = checkpoint_lab(tmp_path, monkeypatch, raw, network=True)
    crash_after_record(monkeypatch, lab.state, "operation:posts")
    first = lab.app.collection.investigate(lab.handle, idempotency_key="test-key")
    iid = first.investigation.investigation_id
    assert first.run.error_code == "internal_error"
    calls_after_crash = list(lab.calls)
    assert calls_after_crash == expected[:2]
    row, journal = checkpoint_row(lab.app, iid)
    assert [op.key for op in journal.operations] == ["profile", "operation:posts"]
    assert journal.load_raw("operation:posts").body == json.dumps(
        raw["tweets"][0], ensure_ascii=False
    ).encode()

    resumed = lab.app.collection.recollect(iid)
    assert lab.calls[len(calls_after_crash):] == expected[len(calls_after_crash):]
    report, _ = verify_report(lab.app, resumed)
    groups = {item["dataset"]: item for item in report["collection"]["datasets"]}
    assert groups["own_tweets"]["collected_count"] == 0
    assert groups["about"]["collected_count"] == 1
    for key in ("followers", "following", "verified_followers"):
        assert groups[key]["collected_count"] == 0
    final_journal = CheckpointJournal.load(lab.app.repository, row["checkpoint_id"])
    final_journal.verify_integrity()
    assert final_journal.state.status == "completed"
    assert final_journal.state.raw_retained is False
    assert final_journal.state.dataset_counts["own_tweets"] == 0
    assert final_journal.state.dataset_counts["followers"] == 0
    assert final_journal.state.returned_counts["followers"] == 0
    assert all(op.cursor_in_sha256 is None and op.cursor_out_sha256 is None
               for op in final_journal.operations)
    persisted = json.loads(lab.app.repository.get_checkpoint_row(row["checkpoint_id"])["state_json"])
    assert "cursor_token" not in json.dumps(persisted)
    assert all("next_cursor" not in op and "request_cursor" not in op
               for op in persisted["operations"])


# ---------------------------------------------------------------------------
# End-to-end pilot: multiple interruptions, API cancel/resume, cumulative budget
# ---------------------------------------------------------------------------

def test_multi_resume_pilot_preserves_budget_history_and_outputs(tmp_path, monkeypatch):
    """Isolated DB: crash, cancel, crash again, then finish with one call per operation."""

    lab = checkpoint_lab(tmp_path, monkeypatch, full_raw(), network=True)
    original = CheckpointJournal.record_operation
    crash_keys = ["operation:posts"]

    def wrapped(self, op_key, *args, **kwargs):
        result = original(self, op_key, *args, **kwargs)
        if op_key in crash_keys:
            crash_keys.remove(op_key)
            raise RuntimeError("simulated crash between bounded operations")
        return result

    monkeypatch.setattr(CheckpointJournal, "record_operation", wrapped)

    first = lab.app.collection.investigate(lab.handle, idempotency_key="pilot-start")
    iid = first.investigation.investigation_id
    assert first.run.error_code == "internal_error"
    assert lab.calls == FULL_CALLS[:2]
    row, journal = checkpoint_row(lab.app, iid)
    assert journal.state.status == "active"
    assert journal.state.requests_used == 2
    assert [op.key for op in journal.operations if op.status == "completed"] == [
        "profile", "operation:posts"
    ]
    assert lab.app.repository.list_evidence(iid) == []

    # Resume 1 (API): stop after at_target so a verified partial run is persisted.
    lab.state.update(
        stop="cancel", cancel_at="at_target", cancelled_once=False,
        request_key="pilot-resume-1",
    )
    response = lab.client.post(
        f"/api/v1/investigations/{iid}/collect",
        json={"idempotency_key": "pilot-resume-1"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["run"]["error_code"] == "cancelled"
    assert lab.calls == FULL_CALLS[:4]
    partial_report = lab.app.report(iid)
    assert partial_report["evidence_integrity"]["status"] == "VERIFIED"
    evidence_after_cancel = evidence_snapshot(lab.app, iid)
    assert evidence_after_cancel
    journal = CheckpointJournal.load(lab.app.repository, row["checkpoint_id"])
    journal.verify_integrity()
    assert journal.state.status == "resumable"
    assert journal.state.requests_used == 4
    assert journal.state.resume_count == 1
    assert journal.state.stop_reason == "cancelled"
    runs_after_cancel = {run.run_id: run for run in lab.app.repository.list_collection_runs(iid)}
    assert len(runs_after_cancel) == 2

    # Resume 2 (API): crash after completing to_target; prior evidence stays intact.
    lab.state.update(stop=None, cancel_at=None)
    crash_keys.append("operation:received")
    response = lab.client.post(
        f"/api/v1/investigations/{iid}/collect",
        json={"idempotency_key": "pilot-resume-2"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["run"]["error_code"] == "internal_error"
    assert lab.calls == FULL_CALLS[:5]
    assert evidence_snapshot(lab.app, iid) == evidence_after_cancel
    journal = CheckpointJournal.load(lab.app.repository, row["checkpoint_id"])
    journal.verify_integrity()
    assert journal.state.status == "active"
    assert journal.state.requests_used == 5
    assert journal.state.resume_count == 2

    # Resume 3 (API): finish; completed operations are replayed offline.
    response = lab.client.post(
        f"/api/v1/investigations/{iid}/collect",
        json={"idempotency_key": "pilot-resume-3"},
    )
    assert response.status_code == 200, response.text
    final = response.json()
    assert final["investigation"]["status"] == "FULL_LIVE_SUCCESS"
    assert final["run"]["error_code"] is None
    assert lab.calls == FULL_CALLS
    assert len(lab.calls) == 12

    # Every operation called exactly once; cumulative budget persisted across all resumes.
    journal = CheckpointJournal.load(lab.app.repository, row["checkpoint_id"])
    journal.verify_integrity()
    assert journal.state.status == "completed"
    assert journal.state.requests_used == 12
    assert journal.state.max_requests == 18
    assert journal.state.resume_count == 3
    assert journal.state.raw_retained is False
    assert len(journal.operations) == len(FULL_CALLS)
    assert lab.app.repository.list_checkpoint_response_meta(row["checkpoint_id"]) == []

    # Evidence from the earlier cancelled run is byte-identical and still verifies.
    report = lab.app.report(iid)
    assert report["evidence_integrity"]["status"] == "VERIFIED"
    assert all(item.valid for item in lab.app.verify_evidence(iid))
    evidence_after = evidence_snapshot(lab.app, iid)
    for evidence_id, snapshot in evidence_after_cancel.items():
        assert evidence_after.get(evidence_id) == snapshot
    evidence_ids = set(evidence_after)

    # Datasets and normalized records match the replayed collection.
    groups = {item["dataset"]: item for item in report["collection"]["datasets"]}
    assert groups["profile"]["collected_count"] == 1
    assert groups["own_tweets"]["collected_count"] == 2
    assert groups["about"]["collected_count"] == 1
    assert groups["referenced_tweets"]["collected_count"] == 2
    for name in ("followers", "following", "verified_followers"):
        assert groups[name]["collected_count"] == 10
    posts = lab.app.repository.list_posts(iid)
    accounts = lab.app.repository.list_accounts(iid)
    assert len(accounts) == 1 and accounts[0].username == USER["legacy"]["screen_name"]
    assert len(posts) == len({post.post_id for post in posts}) == 2
    assert {post.post_id for post in posts} == {
        p["post_id"] for p in report["posts"]
    }
    assert all(account.evidence_id in evidence_ids for account in accounts)
    assert all(post.evidence_id in evidence_ids for post in posts)
    assert all(interaction.evidence_ids and set(interaction.evidence_ids) <= evidence_ids
               for interaction in lab.app.repository.list_interactions(iid))

    # Graph and sample graph are evidence-linked and exposed read-only through the API.
    graph = report["graph"]
    assert graph["metadata"]["every_edge_has_evidence"] is True
    assert graph["metadata"]["edge_count"] > 0
    assert all(edge["evidence_ids"] and set(edge["evidence_ids"]) <= evidence_ids
               for edge in graph["edges"])
    sample = report["collection"]["sample_graph"]
    assert sample is not None and sample["metadata"]["edge_count"] > 0
    assert all(edge["evidence_ids"] and set(edge["evidence_ids"]) <= evidence_ids
               for edge in sample["edges"])
    api_graph = lab.client.get(f"/api/v1/investigations/{iid}/graph?mode=original")
    assert api_graph.status_code == 200
    assert api_graph.json()["metadata"]["node_count"] == graph["metadata"]["node_count"]
    assert api_graph.json()["metadata"]["edge_count"] == graph["metadata"]["edge_count"]

    # Run history is append-only: the cancelled and crashed runs remain unchanged.
    runs = {run.run_id: run for run in lab.app.repository.list_collection_runs(iid)}
    assert len(runs) == 4
    assert runs[first.run.run_id].status.value == "FAILED"
    assert runs[first.run.run_id].error_code == "internal_error"
    for run_id, run in runs_after_cancel.items():
        assert runs[run_id].model_dump() == run.model_dump()


def test_api_cancel_of_resumed_collection_and_cumulative_budget(tmp_path, monkeypatch):
    """Cancel a resumed collection via FastAPI; budget remains spent across resumes."""

    lab = checkpoint_lab(tmp_path, monkeypatch, full_raw(), network=True, max_requests=4)
    original = CheckpointJournal.record_operation

    def wrapped(self, op_key, *args, **kwargs):
        result = original(self, op_key, *args, **kwargs)
        if op_key == "operation:posts" and not lab.state["crashed"]:
            lab.state["crashed"] = True
            raise RuntimeError("simulated crash between bounded operations")
        return result

    monkeypatch.setattr(CheckpointJournal, "record_operation", wrapped)
    first = lab.app.collection.investigate(lab.handle, idempotency_key="pilot-budget-start")
    iid = first.investigation.investigation_id
    assert first.run.error_code == "internal_error"
    assert lab.calls == FULL_CALLS[:2]
    row, journal = checkpoint_row(lab.app, iid)
    assert journal.state.requests_used == 2
    assert journal.state.max_requests == 4

    paused = threading.Event()
    release = threading.Event()
    lab.state.update(pause_at="at_target", paused=paused, release=release)
    result = {}

    def run_resume():
        try:
            result["response"] = lab.client.post(
                f"/api/v1/investigations/{iid}/collect",
                json={"idempotency_key": "pilot-budget-resume"},
            )
        except BaseException as exc:  # surfaced after the thread joins
            result["error"] = exc

    thread = threading.Thread(target=run_resume, daemon=True)
    thread.start()
    try:
        assert paused.wait(10), "resumed collection never reached at_target"
        assert lab.calls == FULL_CALLS[:4]
        canceller = TestClient(create_app(lab.app))
        wrong = canceller.post(
            "/api/v1/collection/cancel", json={"idempotency_key": "not-this-run"}
        )
        assert wrong.status_code == 200 and wrong.json() == {"cancel_requested": False}
        cancelled = canceller.post(
            "/api/v1/collection/cancel", json={"idempotency_key": "pilot-budget-resume"}
        )
        assert cancelled.status_code == 200
        assert cancelled.json() == {"cancel_requested": True}
    finally:
        release.set()
        thread.join(15)
    assert not thread.is_alive()
    assert "error" not in result, result.get("error")
    response = result["response"]
    assert response.status_code == 200, response.text
    outcome = response.json()
    assert outcome["run"]["error_code"] == "cancelled"
    assert outcome["run"]["status"] == "PARTIAL_LIVE_SUCCESS"
    assert lab.calls == FULL_CALLS[:4]

    journal = CheckpointJournal.load(lab.app.repository, row["checkpoint_id"])
    journal.verify_integrity()
    assert journal.state.status == "resumable"
    assert journal.state.requests_used == journal.state.max_requests == 4
    assert journal.state.resume_count == 1

    # The already-spent cumulative budget refuses another resume before any live guard.
    calls_before = list(lab.calls)
    actions_before = live_action_count(lab.app)
    runs_before = len(lab.app.repository.list_collection_runs(iid))
    response = lab.client.post(
        f"/api/v1/investigations/{iid}/collect",
        json={"idempotency_key": "pilot-budget-over"},
    )
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "checkpoint_budget_exhausted"
    assert lab.calls == calls_before
    assert live_action_count(lab.app) == actions_before
    assert len(lab.app.repository.list_collection_runs(iid)) == runs_before
    unchanged = CheckpointJournal.load(lab.app.repository, row["checkpoint_id"])
    unchanged.verify_integrity()
    assert unchanged.state.status == "resumable"
    assert unchanged.state.requests_used == 4


def test_isolated_copy_of_real_history_resumes_without_rewriting_records(tmp_path, monkeypatch):
    """Copy real DB/evidence, migrate the copy, resume with mocked transport only."""

    data_dir = Path(__file__).resolve().parent.parent / "data"
    source_db = data_dir / "targetforge_x.sqlite3"
    source_evidence = data_dir / "evidence"
    if not source_db.is_file() or not source_evidence.is_dir():
        pytest.skip("local historical data snapshot is not present")
    original_hash = sha256_file(source_db)
    real_evidence_hashes = {
        str(path.relative_to(source_evidence)): sha256_file(path)
        for path in source_evidence.rglob("*") if path.is_file()
    }
    copied_data = tmp_path / "db"
    shutil.copytree(source_evidence, copied_data / "evidence")
    shutil.copy2(source_db, copied_data / "targetforge_x.sqlite3")
    copied_db = copied_data / "targetforge_x.sqlite3"
    with sqlite3.connect(f"file:{copied_db}?mode=ro", uri=True) as db:
        db.row_factory = sqlite3.Row
        row = db.execute(
            "SELECT investigation_id FROM investigations "
            "WHERE investigation_id = 'inv_57976bc6baa6' AND provider = 'twscrape'"
        ).fetchone()
        if row is None:
            row = db.execute(
                "SELECT investigation_id FROM investigations "
                "WHERE provider = 'twscrape' AND target_username = 'black1hp' "
                "ORDER BY created_at LIMIT 1"
            ).fetchone()
        if row is None:
            pytest.skip("no stored twscrape investigation for black1hp in local snapshot")
        iid = row["investigation_id"]

    lab = checkpoint_lab(tmp_path, monkeypatch, full_raw(), network=True)
    with sqlite3.connect(f"file:{copied_db}?mode=ro", uri=True) as db:
        tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"collection_checkpoints", "collection_checkpoint_responses"} <= tables
    assert sha256_file(source_db) == original_hash

    report_before = lab.app.report(iid)
    assert report_before["evidence_integrity"]["status"] == "VERIFIED"
    old_evidence = evidence_snapshot(lab.app, iid)
    assert old_evidence
    with sqlite3.connect(f"file:{copied_db}?mode=ro", uri=True) as db:
        db.row_factory = sqlite3.Row
        old_evidence_rows = {
            item["evidence_id"]: dict(item)
            for item in db.execute("SELECT * FROM evidence WHERE investigation_id = ?", (iid,))
        }
        old_run_rows = {
            item["run_id"]: dict(item)
            for item in db.execute("SELECT * FROM collection_runs WHERE investigation_id = ?", (iid,))
        }

    outcome = lab.app.collection.recollect(iid)
    assert outcome.run.error_code is None
    assert lab.calls == FULL_CALLS
    report_after = lab.app.report(iid)
    assert report_after["evidence_integrity"]["status"] == "VERIFIED"
    assert all(item.valid for item in lab.app.verify_evidence(iid))
    after_evidence = evidence_snapshot(lab.app, iid)
    for evidence_id, snapshot in old_evidence.items():
        assert after_evidence[evidence_id] == snapshot
    with sqlite3.connect(f"file:{copied_db}?mode=ro", uri=True) as db:
        db.row_factory = sqlite3.Row
        new_evidence_rows = {
            item["evidence_id"]: dict(item)
            for item in db.execute("SELECT * FROM evidence WHERE investigation_id = ?", (iid,))
        }
        new_run_rows = {
            item["run_id"]: dict(item)
            for item in db.execute("SELECT * FROM collection_runs WHERE investigation_id = ?", (iid,))
        }
    for evidence_id, old_row in old_evidence_rows.items():
        assert new_evidence_rows[evidence_id] == old_row
    for run_id, old_run in old_run_rows.items():
        assert new_run_rows[run_id] == old_run
    assert len(new_run_rows) == len(old_run_rows) + 1
    checkpoints = lab.app.repository.list_checkpoints(iid)
    assert len(checkpoints) == 1 and checkpoints[0]["status"] == "completed"
    assert lab.app.repository.latest_resumable_checkpoint(iid) is None
    assert lab.app.repository.list_checkpoint_response_meta(checkpoints[0]["checkpoint_id"]) == []
    # The snapshot source DB and real evidence directory were never migrated or modified.
    assert sha256_file(source_db) == original_hash
    assert {
        str(path.relative_to(source_evidence)): sha256_file(path)
        for path in source_evidence.rglob("*") if path.is_file()
    } == real_evidence_hashes
