"""Phase 3 regression tests. Only isolated temporary stores are used."""

import sqlite3
from datetime import datetime, timezone

import pytest
from fixtures_provider import FixtureProvider, ProfileOnlyProvider
from targetforge_x.application import Application
from targetforge_x.collection.normalizer import derive_interactions
from targetforge_x.evidence.manager import EvidenceIntegrityError
from targetforge_x.models import CapabilityName, Interaction, Post
from targetforge_x.providers.base import (
    ProviderAccessBlocked,
    ProviderMalformedResponse,
    ProviderRateLimited,
    ProviderUpstreamDown,
    RawResponse,
)
from targetforge_x.providers.routing import ProviderRouter
from targetforge_x.providers.scweet_adapter import (
    ScweetPayloadAdapter,
    decode_json_object,
)
from targetforge_x.providers.scweet_compat import parse_tweet_result, parse_user_result
from targetforge_x.reporting.exporters import _csv_text
from targetforge_x.storage.database import Repository


def isolated(tmp_path, *providers):
    return Application.build(
        data_dir=tmp_path / "data",
        reports_dir=tmp_path / "reports",
        extra_providers=providers,
    )


@pytest.mark.parametrize(
    "target",
    [
        "@@WHO",
        "https://user@x.com/WHO",
        "x.com//WHO",
        "https://x.com:8000/WHO",
        "https://[bad",
        "home",
        "x.com/WHO/status/1",
        "x.com/WHO;extra",
    ],
)
def test_malformed_targets_do_not_create_rows(tmp_path, target):
    app = isolated(tmp_path)
    with pytest.raises(ValueError):
        app.investigate(target)
    assert not app.repository.list_investigations()


@pytest.mark.parametrize(
    ("status", "error"),
    [
        (403, ProviderAccessBlocked),
        (429, ProviderRateLimited),
        (503, ProviderUpstreamDown),
        (200, ProviderMalformedResponse),
    ],
)
def test_typed_decode_errors(status, error):
    with pytest.raises(error):
        decode_json_object(
            RawResponse(
                "https://fixture.invalid",
                "test",
                b'{"errors":[{}]}',
                http_status=status,
            )
        )


def test_parser_preserves_source_identity_and_false():
    user = parse_user_result(
        {"rest_id": "1", "legacy": {"verified": "false", "protected": "unknown"}}
    )
    assert user.verified is False and user.protected is None
    record = parse_tweet_result(
        {
            "rest_id": "2",
            "legacy": {"possibly_sensitive": False},
            "core": {"user_results": {"result": {"rest_id": "1"}}},
        }
    )
    post = ScweetPayloadAdapter().post_from_tweet(record, provider="test")
    assert post.author_account_id == "1"
    assert post.possibly_sensitive is False
    assert post.published_at is None and post.is_quote is None


def test_timestamp_round_trip_and_unknown_publication():
    now = datetime.now(timezone.utc)
    post = Post(
        post_id="1",
        provider="test",
        author_account_id="2",
        retrieved_at=now,
        evidence_id="ev_1",
        source_url="https://fixture.invalid",
    )
    assert Post.model_validate_json(post.model_dump_json()) == post
    edge = derive_interactions([], [post])[0]
    assert edge.published_at is edge.observed_at is edge.verified_at is None
    assert edge.retrieved_at == now
    assert Interaction.model_validate_json(edge.model_dump_json()) == edge
    assert not derive_interactions([], [post.model_copy(update={"source_url": None})])


@pytest.mark.parametrize("flag", ["documented", "zero_cost", "permitted", "supported"])
def test_route_requires_all_flags(flag):
    class Restricted(FixtureProvider):
        def capabilities(self):
            caps = super().capabilities()
            for cap in caps.capabilities:
                if cap.name == CapabilityName.PROFILE:
                    setattr(cap, flag, False)
            return caps

    assert not ProviderRouter([Restricted()]).available_permitted(
        capability_name=CapabilityName.PROFILE
    )


def test_partial_profile_never_requests_timeline(tmp_path):
    class Profile(ProfileOnlyProvider):
        def get_posts(self, *args, **kwargs):
            pytest.fail("unsupported timeline requested")

    result = isolated(tmp_path, Profile()).investigate("example_org")
    assert result.counts["evidence"] == 1
    assert result.run.status.value == "PARTIAL_LIVE_SUCCESS"


def test_partial_run_cannot_borrow_old_posts(tmp_path):
    app = isolated(tmp_path, FixtureProvider(), ProfileOnlyProvider())
    inv = app.investigate("example_org").investigation.investigation_id
    result = app.collection.recollect(inv, provider_id=ProfileOnlyProvider.provider_id)
    assert result.run.posts_collected == 0
    assert result.counts["posts"] > 0
    assert not app.report(inv)["is_complete"]


def test_single_post_is_partial(tmp_path):
    app = isolated(tmp_path, FixtureProvider())
    result = app.investigate("example_org", limit=1)
    assert result.run.status.value == "PARTIAL_LIVE_SUCCESS"


def test_legacy_ambiguous_time_is_preserved_separately(tmp_path):
    app = isolated(tmp_path, FixtureProvider())
    inv = app.investigate("example_org").investigation.investigation_id
    with sqlite3.connect(app.settings.db_path) as conn:
        conn.execute("PRAGMA user_version=0")
        conn.execute("UPDATE interactions SET observed_at=retrieved_at")
    repo = Repository(app.settings.db_path)
    assert all(item.observed_at is None for item in repo.list_interactions(inv))
    with repo.transaction() as conn:
        assert (
            conn.execute(
                "SELECT COUNT(legacy_observed_at) FROM interactions"
            ).fetchone()[0]
            > 0
        )
        assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert not conn.execute("PRAGMA foreign_key_check").fetchall()
        assert conn.execute(
            "SELECT published_at=created_at FROM posts LIMIT 1"
        ).fetchone()[0]


def test_mismatched_evidence_is_withheld(tmp_path):
    app = isolated(tmp_path, FixtureProvider())
    inv = app.investigate("example_org").investigation.investigation_id
    other = app.investigate("example_org").investigation.investigation_id
    edge = app.repository.list_interactions(inv)[0]
    with pytest.raises(ValueError):
        app.repository.save_interaction(other, edge)
    first = app.repository.list_evidence(inv)[0]
    second = app.repository.list_evidence(other)[0]
    with pytest.raises(EvidenceIntegrityError):
        app.evidence.resolve_path(
            first.model_copy(update={"stored_path": second.stored_path})
        )
    with app.repository.transaction() as conn:
        conn.execute(
            "UPDATE interactions SET evidence_ids_json=? WHERE investigation_id=?",
            ('["ev_unknown"]', inv),
        )
    report = app.report(inv)
    assert not report["graph"]["edges"] and not report["findings"]
    assert report["report_status"] == "EVIDENCE_INTEGRITY_FAILED"
    assert app.report(other)["is_complete"]


def test_csv_formula_escape():
    assert "'=1+1" in _csv_text(["value"], [{"value": "=1+1"}])


def test_rate_limit_stops_fallback(tmp_path):
    class Limited(FixtureProvider):
        provider_id = "limited-test"

        def get_profile(self, username):
            raise ProviderRateLimited("No retries")

    app = isolated(tmp_path, Limited(), FixtureProvider())
    result = app.investigate("example_org")
    assert result.run.error_code == "rate_limited"
    assert not result.counts["evidence"]


def test_failed_transaction_does_not_commit_evidence(tmp_path, monkeypatch):
    app = isolated(tmp_path, FixtureProvider())

    def fail(*args, **kwargs):
        raise RuntimeError("failure")

    monkeypatch.setattr(app.repository, "save_account", fail)
    result = app.investigate("example_org")
    assert result.run.status.value == "FAILED"
    assert not any(result.counts.values())
