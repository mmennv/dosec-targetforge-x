"""Offline resilience checks: error classification, session health, safe resume.

No test here performs network I/O or touches the operator's real pool.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from fixtures_provider import FixtureProvider
from targetforge_x.application import Application
from targetforge_x.collection.service import STALE_RUN_SECONDS, LiveGuardError
from targetforge_x.models import CollectionRun, CollectionStatus, InvestigationStatus, utc_now
from targetforge_x.providers import base
from targetforge_x.providers.twscrape_provider import (
    ENV_ENABLE,
    TwscrapeApproval,
    TwscrapeProvider,
)


def _exc(name: str, **attrs: object) -> Exception:
    return type(name, (Exception,), attrs)()


def _full_pool(
    tmp_path: Path,
    *,
    active: int = 1,
    proxy: str | None = None,
    locks: dict[str, str] | None = None,
) -> Path:
    tmp_path.mkdir(parents=True, exist_ok=True)
    pool = tmp_path / "pool.sqlite"
    with sqlite3.connect(pool) as db:
        db.executescript(
            """CREATE TABLE accounts(
                username TEXT PRIMARY KEY NOT NULL COLLATE NOCASE,
                password TEXT NOT NULL, email TEXT NOT NULL,
                email_password TEXT NOT NULL, user_agent TEXT NOT NULL,
                active BOOLEAN DEFAULT FALSE NOT NULL,
                locks TEXT DEFAULT '{}' NOT NULL,
                headers TEXT DEFAULT '{}' NOT NULL,
                cookies TEXT DEFAULT '{}' NOT NULL,
                proxy TEXT DEFAULT NULL,
                error_msg TEXT DEFAULT NULL,
                stats TEXT DEFAULT '{}' NOT NULL,
                last_used TEXT DEFAULT NULL,
                _tx TEXT DEFAULT NULL, mfa_code TEXT DEFAULT NULL);"""
        )
        db.execute(
            "INSERT INTO accounts (username,password,email,email_password,user_agent,"
            "active,locks,cookies,proxy) VALUES (?,?,?,?,?,?,?,?,?)",
            (
                "offline_handle",
                "_",
                "_",
                "_",
                "@chrome",
                active,
                json.dumps(locks or {}),
                json.dumps({"auth_token": "SENTINEL_TOKEN", "ct0": "SENTINEL_CT0"}),
                proxy,
            ),
        )
    pool.chmod(0o600)
    return pool


def _approval(pool: Path, targets=("black1hp",)) -> TwscrapeApproval:
    from targetforge_x.models import CapabilityName

    return TwscrapeApproval(
        reference="offline-test",
        targets=frozenset(targets),
        capabilities=frozenset(CapabilityName),
        expires_at=datetime.now(timezone.utc) + timedelta(days=30),
        pool_path=pool,
    )


# ---------------------------------------------------------------------------
# Explicit error classification
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    ("exc", "expected_type", "expected_code"),
    [
        (_exc("RateLimitError"), base.ProviderRateLimited, "rate_limited"),
        (_exc("TooManyRequests"), base.ProviderRateLimited, "rate_limited"),
        (
            _exc("HttpStatusError", response=SimpleNamespace(status_code=429)),
            base.ProviderRateLimited,
            "rate_limited",
        ),
        (_exc("GqlFeaturesOutdatedError"), base.ProviderMalformedResponse, "malformed_response"),
        (_exc("ParseError"), base.ProviderMalformedResponse, "malformed_response"),
        (_exc("UserParseError"), base.ProviderMalformedResponse, "malformed_response"),
        (_exc("XClIdParseError"), base.ProviderMalformedResponse, "malformed_response"),
        (_exc("AbortReqError"), base.ProviderUpstreamDown, "request_blocked"),
        (_exc("ApiError"), base.ProviderUpstreamDown, "x_api_error"),
        (_exc("HandledError"), base.ProviderUpstreamDown, "handled_error"),
        (
            _exc("HttpStatusError", response=SimpleNamespace(status_code=401)),
            base.ProviderAccessBlocked,
            "http_401",
        ),
        (
            _exc("HttpStatusError", response=SimpleNamespace(status_code=403)),
            base.ProviderAccessBlocked,
            "http_403",
        ),
        (
            _exc("HttpStatusError", response=SimpleNamespace(status_code=500)),
            base.ProviderUpstreamDown,
            "http_500",
        ),
        (_exc("NetworkError"), base.ProviderUpstreamDown, "transport_error"),
        (_exc("ConnectError"), base.ProviderUpstreamDown, "transport_error"),
        (TimeoutError("slow"), base.ProviderUpstreamDown, "transport_error"),
        (_exc("RuntimeError"), base.ProviderUpstreamDown, "runtime_error"),
        (_exc("KeyError"), base.ProviderMalformedResponse, "malformed_response"),
        (_exc("SomethingNew"), base.ProviderUpstreamDown, "unclassified_error"),
    ],
)
def test_error_classification_is_explicit(exc, expected_type, expected_code):
    provider = TwscrapeProvider(None)
    mapped = provider._map_error(exc)
    assert type(mapped) is expected_type
    assert mapped.code == expected_code


def test_no_account_distinguishes_locked_from_absent(tmp_path, monkeypatch):
    future = (datetime.now(timezone.utc) + timedelta(hours=1)).strftime("%Y-%m-%d %H:%M:%S")
    locked_pool = _full_pool(tmp_path / "locked", locks={"UserTweets": future})
    locked = TwscrapeProvider(_approval(locked_pool))
    mapped = locked._map_error(_exc("NoAccountError"))
    assert type(mapped) is base.ProviderRateLimited
    assert mapped.code == "rate_limited"

    absent_pool = _full_pool(tmp_path / "absent", active=0)
    absent = TwscrapeProvider(_approval(absent_pool))
    mapped = absent._map_error(_exc("NoAccountError"))
    assert type(mapped) is base.ProviderAccessBlocked
    assert mapped.code == "no_active_account"


# ---------------------------------------------------------------------------
# Sanitized session health
# ---------------------------------------------------------------------------

def test_pool_status_is_aggregate_only(tmp_path):
    future = (datetime.now(timezone.utc) + timedelta(hours=1)).strftime("%Y-%m-%d %H:%M:%S")
    pool = _full_pool(tmp_path, locks={"UserTweets": future})
    provider = TwscrapeProvider(_approval(pool))
    status = provider._pool_status()
    assert status == {
        "accounts": 1,
        "active": 1,
        "proxied": 0,
        "locked_queues": 1,
        "next_unlock_at": future,
    }
    text = json.dumps(status)
    assert "SENTINEL" not in text and "offline_handle" not in text


def test_health_reports_session_aggregates_and_lock(tmp_path, monkeypatch):
    monkeypatch.setenv(ENV_ENABLE, "1")
    monkeypatch.delenv("TWS_PROXY", raising=False)
    future = (datetime.now(timezone.utc) + timedelta(hours=1)).strftime("%Y-%m-%d %H:%M:%S")
    pool = _full_pool(tmp_path, locks={"UserTweets": future})
    provider = TwscrapeProvider(_approval(pool))
    monkeypatch.setattr(provider, "_twscrape_module", lambda: SimpleNamespace())
    health = provider.health()
    assert health.status.value == "PARTIAL"
    assert "1 account(s), 1 active, 1 locked queue(s), 0 proxied" in health.detail
    assert "no retry is attempted" in health.detail.lower()
    assert "SENTINEL" not in health.detail and "offline_handle" not in health.detail
    assert "Approval expires" in health.detail


def test_locked_pool_health_is_read_only(tmp_path, monkeypatch):
    """Health checks must not add rows, change locks, or unlock anything."""
    monkeypatch.setenv(ENV_ENABLE, "1")
    monkeypatch.delenv("TWS_PROXY", raising=False)
    future = (datetime.now(timezone.utc) + timedelta(hours=1)).strftime("%Y-%m-%d %H:%M:%S")
    pool = _full_pool(tmp_path, locks={"UserTweets": future})
    before = pool.read_bytes()
    provider = TwscrapeProvider(_approval(pool))
    monkeypatch.setattr(provider, "_twscrape_module", lambda: SimpleNamespace())
    provider.health()
    provider._pool_status()
    assert pool.read_bytes() == before


# ---------------------------------------------------------------------------
# Safe resume
# ---------------------------------------------------------------------------

def _fixture_app(tmp_path: Path) -> Application:
    return Application.build(
        data_dir=tmp_path / "data",
        reports_dir=tmp_path / "reports",
        extra_providers=(FixtureProvider(),),
    )


def _running_run(investigation_id: str, started_at: datetime) -> CollectionRun:
    return CollectionRun(
        investigation_id=investigation_id,
        provider="fixture-test-only",
        status=CollectionStatus.RUNNING,
        started_at=started_at,
        requested_limit=10,
    )


def test_resume_refuses_fresh_running_run_without_side_effects(tmp_path):
    app = _fixture_app(tmp_path)
    inv = app.investigate("example_org").investigation.investigation_id
    repo = app.repository
    running = repo.save_collection_run(_running_run(inv, utc_now()))
    before = len(repo.list_collection_runs(inv))

    with pytest.raises(LiveGuardError) as excinfo:
        app.collection.recollect(inv)
    assert excinfo.value.code == "run_in_progress"
    runs = repo.list_collection_runs(inv)
    assert len(runs) == before
    assert next(r for r in runs if r.run_id == running.run_id).status == CollectionStatus.RUNNING
    assert app.report(inv)["evidence_integrity"]["all_valid"]


def test_resume_recovers_stale_running_run_and_preserves_evidence(tmp_path):
    app = _fixture_app(tmp_path)
    first = app.investigate("example_org")
    inv = first.investigation.investigation_id
    repo = app.repository
    assert app.report(inv)["evidence_integrity"]["status"] == "VERIFIED"
    before_counts = dict(first.counts)

    stale_started = utc_now() - timedelta(seconds=STALE_RUN_SECONDS + 60)
    stale = repo.save_collection_run(_running_run(inv, stale_started))
    repo.update_investigation(inv, status=InvestigationStatus.RUNNING)

    outcome = app.collection.recollect(inv)
    assert outcome.run.status in {CollectionStatus.FULL_LIVE_SUCCESS, CollectionStatus.PARTIAL_LIVE_SUCCESS}
    runs = {run.run_id: run for run in repo.list_collection_runs(inv)}
    assert runs[stale.run_id].status == CollectionStatus.FAILED
    assert runs[stale.run_id].error_code == "interrupted"
    assert any("recovered before resume" in item for item in runs[stale.run_id].limitations)
    assert outcome.run.run_id != stale.run_id

    # Historical records and evidence remain intact.
    report = app.report(inv)
    assert report["evidence_integrity"]["all_valid"]
    for key in ("accounts", "posts", "interactions", "evidence"):
        assert outcome.counts[key] >= before_counts[key]
