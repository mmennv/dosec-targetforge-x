"""Synthetic identities only. Both DNS and outbound sockets are forbidden."""

import json
import sqlite3
from datetime import timedelta

import httpx
import pytest
from streamlit.testing.v1 import AppTest

from targetforge_x.application import Application
from targetforge_x.models import utc_now
from targetforge_x.network import pilot
from targetforge_x.network.analytics import analyze, build_follow_graph
from targetforge_x.network.evidence import digest, verify
from targetforge_x.network.storage import NetworkStore
from targetforge_x.providers import XFetchProvider, ProviderAccessBlocked, ProviderUpstreamDown
from tests.test_phase13_dashboard_api import DASHBOARD_APP, _page_radio
from tests.test_xfetch_provider import FakeResponse, _serve

OWNER = "9000000000000000001"
OTHER = "9000000000000000002"
FAKE = "offline-only-sentinel-not-a-key"


def laboratory(root):
    provider = XFetchProvider(api_key=FAKE, base_url="https://api.xfetch.io/v1", content_source="recent_search")
    profile = {
        "id": OWNER,
        "username": "lab18",
        "protected": False,
        "follower_count": 32,
        "following_count": 71,
    }
    post = {"id": "9000000000000000003", "author_id": OWNER, "text": "Synthetic test"}
    replies = [
        FakeResponse(200, {"data": {"user": profile, "recent_tweets": [post]}, "meta": {"request_id": "p"}}),
        FakeResponse(200, {"data": [post], "meta": {"request_id": "t"}}),
    ]
    provider._request = lambda path, params=None: _serve(provider, path, params, replies)
    app = Application.build(
        data_dir=root, db_path=root / "lab.db", reports_dir=root / "reports", extra_providers=[provider]
    )
    outcome = app.investigate("lab18", limit=1, provider_id="xfetch-api-v1")
    assert not replies
    return app, outcome.investigation.investigation_id


@pytest.fixture
def lab(tmp_path, monkeypatch):
    monkeypatch.delenv("XFETCH_API_KEY", raising=False)
    monkeypatch.delenv("XFETCH_BASE_URL", raising=False)

    def forbidden(*args, **kwargs):
        pytest.fail("Network is disabled")

    monkeypatch.setattr("socket.socket.connect", forbidden)
    monkeypatch.setattr("socket.getaddrinfo", forbidden)
    return laboratory(tmp_path)


def envelope(ids=(OTHER,), token=None, charge=2):
    meta = {"request_id": "synthetic_request", "credits": {"charged": charge, "remaining": -1}}
    if token is not None:
        meta["pagination"] = {"next_token": token}
    return {"data": [{"id": v} for v in ids], "meta": meta}


def review(monkeypatch, **changes):
    expires = utc_now() + timedelta(hours=1)

    def approved(scope):
        fields = dict(
            reference="isolated_lab",
            scope_sha256=scope,
            expires_at=expires,
            provider_permission=True,
            platform_permission=True,
            retention_permission=True,
            no_auto_topups=True,
            limit_guaranteed=True,
            maximum_charge=2,
            public_target_confirmed=True,
        )
        return pilot.Review(**(fields | changes))

    monkeypatch.setattr(pilot, "reviewed_policy", approved)


def transport(monkeypatch, body=None, status=200):
    calls = []

    def handle(request):
        calls.append(request)
        if isinstance(body, Exception):
            raise body
        return httpx.Response(
            status,
            json=body if body is not None else envelope(),
            headers={"location": "https://example.invalid/no-redirect"},
        )

    def install(**opts):
        assert opts == {"retries": 0, "trust_env": False}
        return httpx.MockTransport(handle)

    monkeypatch.setattr(httpx, "HTTPTransport", install)
    # Exercise the parser against the injected HTTP stub. conftest still denies sockets.
    monkeypatch.setattr("targetforge_x.providers.xfetch_provider.offline_block_reason", lambda _: None)
    return calls


def submit(lab, direction="followers", limit=25):
    app, iid = lab
    proposal = app.network_preflight(iid, direction, limit)
    assert not proposal.blockers
    return app.collect_network(iid, direction, limit, approval=proposal.fingerprint)


@pytest.mark.parametrize("direction", ["followers", "following"])
def test_one_page_deduplication_and_replay(lab, monkeypatch, direction):
    app, iid = lab
    raw = envelope([OTHER, OTHER], "opaque test")
    calls = transport(monkeypatch, raw)
    review(monkeypatch)
    before = app.report(iid)["graph"]["edges"]
    batch = submit(lab, direction)
    assert len(calls) == 1 and calls[0].method == "GET"
    assert str(calls[0].url) == f"https://api.xfetch.io/v1/users/{OWNER}/{direction}?mode=ids&limit=25"
    assert calls[0].headers["Authorization"] == "Bearer " + FAKE
    assert verify(batch) == batch and len(batch.observations) == 1
    assert batch.coverage[0].status == "partial" and batch.coverage[0].returned == 2
    assert all(a.username is None for a in batch.accounts)
    obs = batch.observations[0]
    expected = (OTHER, OWNER) if direction == "followers" else (OWNER, OTHER)
    assert (obs.follower_id, obs.followed_id) == expected
    assert obs.followed_at is obs.observed_at is None
    assert not analyze(batch)["mutual"]
    page = batch.pages[0]
    assert page.trace.cursor_out_sha256 == digest(b"opaque test")
    assert page.evidence.content_sha256 == digest(page.raw)
    assert page.evidence.evidence_id == obs.evidence_id
    assert json.loads(page.raw) == raw
    receipt = batch.snapshot.pilot
    assert (receipt.charged, receipt.remaining, receipt.request_id) == (2, -1, "synthetic_request")
    assert FAKE not in batch.model_dump_json()
    assert app.report(iid)["graph"]["edges"] == before
    assert len(app.verify_evidence(iid)) == 2
    store = NetworkStore(app.repository)
    assert store.load(iid, batch.snapshot.snapshot_id) == batch
    with pytest.raises(KeyError):
        store.load("inv_other", batch.snapshot.snapshot_id)
    for new_limit in (1, 25):
        plan = app.network_preflight(iid, direction, new_limit)
        assert plan.blockers
        with pytest.raises(ProviderAccessBlocked):
            app.collect_network(iid, direction, new_limit, approval=plan.fingerprint)
    assert len(calls) == 1


def test_default_denial_even_with_key(lab, monkeypatch):
    app, iid = lab
    calls = transport(monkeypatch)
    p = app.network_preflight(iid, "followers", 25)
    assert p.provider_ready and p.subject == OWNER and p.budget.maximum_possible_charge is None
    assert p.blockers and "Unbounded cost" in p.blockers
    with pytest.raises(ProviderAccessBlocked):
        app.collect_network(iid, "followers", 25, approval=p.fingerprint)
    assert not calls and not NetworkStore(app.repository).attempt(OWNER, "followers")


@pytest.mark.parametrize(
    "missing",
    [
        {"maximum_charge": None},
        {"maximum_charge": 1},
        {"maximum_charge": 3},
        {"platform_permission": False},
        {"provider_permission": False},
        {"retention_permission": False},
        {"limit_guaranteed": False},
        {"public_target_confirmed": False},
        {"no_auto_topups": False},
        {"expires_at": None},
        {"scope_sha256": "other"},
    ],
)
def test_independent_gates(lab, monkeypatch, missing):
    calls = transport(monkeypatch)
    review(monkeypatch, **missing)
    app, iid = lab
    p = app.network_preflight(iid, "followers", 25)
    assert p.blockers
    with pytest.raises(ProviderAccessBlocked):
        app.collect_network(iid, "followers", 25, approval=p.fingerprint)
    assert not calls


def test_approval_is_scoped_and_requires_credentials(lab, monkeypatch):
    app, iid = lab
    review(monkeypatch)
    calls = transport(monkeypatch)
    p = app.network_preflight(iid, "following", 25)
    for direction, count, approval in [
        ("following", 25, None),
        ("following", 20, p.fingerprint),
        ("followers", 25, p.fingerprint),
    ]:
        with pytest.raises(ProviderAccessBlocked):
            app.collect_network(iid, direction, count, approval=approval)
    provider = app.router.get("xfetch-api-v1")
    for field, value in [("_base_url", "https://example.invalid"), ("_api_key", "")]:
        with monkeypatch.context() as patch:
            patch.setattr(provider, field, value)
            with pytest.raises(ProviderAccessBlocked):
                app.collect_network(iid, "following", 25, approval=p.fingerprint)
    with app.repository.transaction() as db:
        db.execute("UPDATE accounts SET protected=1")
    assert app.network_preflight(iid, "following", 25).subject is None
    assert not calls


@pytest.mark.parametrize("limit", [0, 26, -1, True, 1.0, "25"])
def test_limit(lab, limit):
    app, iid = lab
    with pytest.raises(ValueError):
        app.network_preflight(iid, "following", limit)
    with pytest.raises(ValueError):
        app.network_preflight(iid, "both", 1)


def test_empty_unknown(lab, monkeypatch):
    review(monkeypatch)
    calls = transport(monkeypatch, envelope([], charge=1))
    b = submit(lab, limit=1)
    assert len(calls) == 1 and not b.observations
    assert b.coverage[0].status == "unknown"
    assert not build_follow_graph(b)["edges"]


@pytest.mark.parametrize(
    "status,body,outcome",
    [
        (429, {"error": {"code": "rate_limited", "message": "test", "request_id": "r429"}}, "http_error"),
        (503, {"error": {"request_id": "r503"}}, "http_error"),
        (302, {}, "invalid_response"),
        (200, envelope([OTHER, OTHER]), "over_limit"),
        (200, envelope(charge=3), "over_budget"),
        (200, envelope([OWNER]), "invalid_response"),
        (200, envelope([123]), "invalid_response"),
        (200, envelope(["invalid"]), "invalid_response"),
        (200, envelope(token=123), "invalid_response"),
        (200, {"data": []}, "invalid_response"),
        (200, envelope() | {"data": [{"id": OTHER, "username": "unexpected"}]}, "invalid_response"),
    ],
)
def test_quarantined_responses(lab, monkeypatch, status, body, outcome):
    review(monkeypatch)
    calls = transport(monkeypatch, body, status)
    b = submit(lab, limit=1)
    assert len(calls) == 1 and not b.observations
    assert b.snapshot.pilot.outcome == outcome and b.snapshot.pilot.http_status == status
    assert json.loads(b.pages[0].raw) == body
    with pytest.raises(ValueError):
        build_follow_graph(b)


def test_timeout_and_echo(lab, monkeypatch):
    app, iid = lab
    review(monkeypatch)
    store = NetworkStore(app.repository)
    for direction, reply, error, state in [
        ("followers", httpx.ReadTimeout("no reply"), ProviderUpstreamDown, "timeout"),
        ("following", {"error": FAKE}, ProviderAccessBlocked, "withheld"),
    ]:
        calls = transport(monkeypatch, reply)
        with pytest.raises(error):
            submit(lab, direction)
        assert len(calls) == 1 and not store.list_ids(iid)
        assert store.attempt(OWNER, direction)["state"] == state
        assert app.network_preflight(iid, direction, 25).blockers


@pytest.mark.parametrize(
    "sql",
    [
        "UPDATE network_pages SET raw=X'7b7d'",
        "UPDATE network_pages SET metadata_sha256='x'",
        "UPDATE network_pages SET content_sha256='x'",
        "UPDATE network_pages SET normalized_sha256='x'",
        "UPDATE network_attempts SET direction='following'",
        "DELETE FROM follow_observations",
        "UPDATE network_snapshots SET snapshot_json=replace(snapshot_json,'followers','following')",
    ],
)
def test_tamper(lab, monkeypatch, sql):
    app, iid = lab
    review(monkeypatch)
    transport(monkeypatch)
    b = submit(lab)
    with app.repository.transaction() as db:
        db.execute(sql)
    with pytest.raises(ValueError):
        NetworkStore(app.repository).load(iid, b.snapshot.snapshot_id)


def test_durable_reservation(lab, monkeypatch):
    app, iid = lab
    review(monkeypatch)
    p = app.network_preflight(iid, "followers", 25)
    store = NetworkStore(app.repository)
    store.reserve(p, utc_now())
    with pytest.raises(sqlite3.IntegrityError):
        store.reserve(p, utc_now())
    assert app.network_preflight(iid, "followers", 25).blockers


def test_dashboard_reset_and_no_navigation_requests(lab, monkeypatch, tmp_path):
    _, iid = lab
    for k, value in [
        ("DATA_DIR", tmp_path),
        ("DB_PATH", tmp_path / "lab.db"),
        ("REPORTS_DIR", tmp_path / "reports"),
    ]:
        monkeypatch.setenv("TARGETFORGE_" + k, str(value))
    monkeypatch.setenv("XFETCH_API_KEY", FAKE)
    calls = transport(monkeypatch)
    at = AppTest.from_file(str(DASHBOARD_APP), default_timeout=30).run()
    _page_radio(at).set_value("Network Intelligence").run()
    key = "network_source_" + iid
    at.radio(key=key).set_value("Live Followers").run()
    assert not at.exception and at.button(key="pilot_submit").disabled
    assert at.checkbox(key="pilot_consent").disabled
    review(monkeypatch)
    at.run()
    at.checkbox(key="pilot_consent").check().run()
    assert not at.button(key="pilot_submit").disabled
    at.number_input(key="pilot_ids").set_value(12).run()
    assert not at.checkbox(key="pilot_consent").value
    at.checkbox(key="pilot_consent").check().run()
    at.radio(key=key).set_value("Live Following").run()
    assert not at.checkbox(key="pilot_consent").value
    at.checkbox(key="pilot_consent").check().run()
    _page_radio(at).set_value("Overview").run()
    _page_radio(at).set_value("Network Intelligence").run()
    at.radio(key=key).set_value("Live Following").run()
    assert not at.checkbox(key="pilot_consent").value
    assert not calls
    at.checkbox(key="pilot_consent").check().run()
    at.button(key="pilot_submit").click().run()
    at.run()
    assert not at.exception and len(calls) == 1 and at.button(key="pilot_submit").disabled
    at.radio(key=key).set_value("Stored investigation").run()
    assert not at.exception and any("1 directed edges" in c.value for c in at.caption)
    assert len(calls) == 1


def test_separate_snapshots_and_accounting(lab, monkeypatch):
    from targetforge_x.network.models import NetworkBudget

    app, iid = lab
    review(monkeypatch)
    calls = transport(monkeypatch)
    incoming = submit(lab, "followers")
    outgoing = submit(lab, "following")
    assert incoming.snapshot.snapshot_id != outgoing.snapshot.snapshot_id
    assert incoming.pages[0].evidence.evidence_id != outgoing.pages[0].evidence.evidence_id
    assert len(NetworkStore(app.repository).list_ids(iid)) == len(calls) == 2
    for batch in (incoming, outgoing):
        assert not analyze(batch)["mutual"]
        budget = NetworkBudget.for_response(batch)
        assert budget.logical_operations == budget.http_attempts == budget.pages == 1
        assert budget.recorded_credits == 2
    # Same raw IDs do not authorize swapping direction or scope.
    with pytest.raises(ValueError):
        verify(incoming.model_copy(update={"snapshot": outgoing.snapshot}))
    with pytest.raises(ValueError):
        verify(
            incoming.model_copy(
                update={
                    "snapshot": incoming.snapshot.model_copy(
                        update={"investigation_id": "inv_somewhere_else"}
                    )
                }
            )
        )


def test_missing_provider_and_idempotent_migration(lab, monkeypatch, tmp_path):
    app, iid = lab
    original = app.repository.db_path
    with sqlite3.connect(original) as db:
        db.execute("DROP TABLE network_attempts")
        db.execute("PRAGMA user_version=7")
    for _ in range(2):
        app = Application.build(data_dir=tmp_path, db_path=original, reports_dir=tmp_path / "reports")
    calls = transport(monkeypatch)
    review(monkeypatch)
    plan = app.network_preflight(iid, "followers", 1)
    assert not plan.provider_ready and plan.blockers
    with pytest.raises(ProviderAccessBlocked):
        app.collect_network(iid, "followers", 1, approval=plan.fingerprint)
    assert not calls
    with sqlite3.connect(original) as db:
        assert db.execute("PRAGMA user_version").fetchone() == (8,)
        assert not db.execute("PRAGMA foreign_key_check").fetchall()
        assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)
