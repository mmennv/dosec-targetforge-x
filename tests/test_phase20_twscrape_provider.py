"""Phase 20 tests — twscrape provider: permission gating, offline normalization
and the locked-by-default contract.

No test in this module performs network traffic. The unlocked live-capture
paths are exercised only against an in-memory fake ``twscrape`` module, so
zero provider calls are possible. Synthetic GraphQL payloads here are test
fixtures only; they are never stored as investigation data.
"""

from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from targetforge_x.models import CapabilityName, InteractionType, Mention, ProviderStatus
from targetforge_x.providers import (
    ProviderAccessBlocked,
    ProviderMalformedResponse,
    RawResponse,
)
from targetforge_x.providers.registry import build_default_router
from targetforge_x.providers.twscrape_provider import (
    ENV_APPROVAL,
    ENV_ENABLE,
    TwscrapeApproval,
    TwscrapeProvider,
    load_approval_from_env,
    normalize_raw_json,
)

USER = {
    "__typename": "User",
    "id": "VXNlcjoxNjAxNzc0ODc4MTI1OTQ4OTI4",
    "rest_id": "1601774878125948928",
    "is_blue_verified": False,
    "legacy": {
        "screen_name": "black1hp",
        "name": "Mohamed Saied",
        "description": "bio text",
        "location": "Egypt",
        "followers_count": 330,
        "friends_count": 443,
        "statuses_count": 295,
        "favourites_count": 553,
        "media_count": 37,
        "verified": False,
        "protected": False,
        "created_at": "2021-01-01T00:00:00.000Z",
        "profile_image_url_https": "https://pbs.twimg.com/profile_images/x_normal.jpg",
        "profile_banner_url": "https://pbs.twimg.com/profile_banners/x/1",
        "pinned_tweet_ids_str": ["2100473073367396849"],
        "entities": {
            "description": {
                "urls": [{"display_url": "link.com", "expanded_url": "https://link.com"}],
                "user_mentions": [{"screen_name": "team"}],
                "hashtags": [{"text": "InfoSec"}],
            },
            "url": {"urls": [{"display_url": "site.com", "expanded_url": "https://site.com"}]},
        },
    },
}

TWEET = {
    "__typename": "Tweet",
    "rest_id": "2100473073367396849",
    "core": {"user_results": {"result": USER}},
    "legacy": {
        "full_text": "hello @jack #InfoSec https://t.co/abc",
        "created_at": "2026-12-18T10:44:00.000Z",
        "conversation_id_str": "2100473073367396849",
        "lang": "en",
        "favorite_count": 12,
        "retweet_count": 3,
        "reply_count": 4,
        "quote_count": 1,
        "bookmark_count": 2,
        "possibly_sensitive": False,
        "views": {"count": 340},
        "entities": {
            "user_mentions": [{"screen_name": "jack", "id_str": "12", "name": "jack"}],
            "hashtags": [{"text": "InfoSec"}],
            "urls": [{"url": "https://t.co/abc", "expanded_url": "https://example.com/page"}],
            "media": [
                {
                    "id_str": "2133219465223368704",
                    "type": "photo",
                    "media_url_https": "https://pbs.twimg.com/media/HZ.jpg",
                    "width": 2846,
                    "height": 1344,
                    "ext_alt_text": "alt text",
                }
            ],
        },
    },
}

REPOSTED = {
    "__typename": "Tweet",
    "rest_id": "2127992718265852387",
    "core": {
        "user_results": {
            "result": {
                "__typename": "User",
                "rest_id": "9999999999999999999",
                "legacy": {
                    "screen_name": "someone",
                    "name": "Someone Else",
                    "created_at": "Wed Dec 31 16:00:00 +0000 2025",
                },
            }
        }
    },
    "legacy": {
        "full_text": "original text",
        "created_at": "2026-12-17T09:00:00.000Z",
        "conversation_id_str": "2127992718265852387",
    },
}

PROFILE_BYTES = json.dumps({"data": {"user": {"result": USER}}}).encode()
TIMELINE_BYTES = json.dumps(
    {
        "data": {
            "user": {
                "result": {
                    **USER,
                    "timeline_v2": {
                        "timeline": {
                            "instructions": [
                                {
                                    "type": "TimelineAddEntries",
                                    "entries": [
                                        {
                                            "entryId": "tweet-2100473073367396849",
                                            "content": {
                                                "itemContent": {
                                                    "tweet_results": {"result": TWEET}
                                                }
                                            },
                                        },
                                        {
                                            "entryId": "tweet-2127992718265852387",
                                            "content": {
                                                "itemContent": {
                                                    "tweet_results": {
                                                        "result": {
                                                            "__typename": "Tweet",
                                                            "rest_id": "2111575237640720526",
                                                            "core": {
                                                                "user_results": {"result": USER}
                                                            },
                                                            "legacy": {
                                                                "full_text": "RT @someone: original text",
                                                                "created_at": "2026-12-17T09:01:00.000Z",
                                                                "conversation_id_str": "2111575237640720526",
                                                                "retweeted_status_result": {
                                                                    "result": REPOSTED
                                                                },
                                                            },
                                                        }
                                                    }
                                                }
                                            },
                                        },
                                    ],
                                }
                            ]
                        }
                    },
                }
            }
        }
    }
).encode()
DETAIL_BYTES = json.dumps(
    {
        "data": {
            "threaded_conversation_with_injections_v2": {
                "instructions": [
                    {
                        "type": "TimelineAddEntries",
                        "entries": [
                            {
                                "entryId": "tweet-2100473073367396849",
                                "content": {
                                    "itemContent": {"tweet_results": {"result": TWEET}}
                                },
                            }
                        ],
                    }
                ]
            }
        }
    }
).encode()
PLACEHOLDER_BYTES = json.dumps(
    {
        "data": {
            "user": {
                "result": {
                    **USER,
                    "timeline_v2": {
                        "timeline": {
                            "instructions": [
                                {
                                    "type": "TimelineAddEntries",
                                    "entries": [
                                        {
                                            "entryId": "tweet-1",
                                            "content": {
                                                "itemContent": {
                                                    "tweet_results": {
                                                        "result": {
                                                            "__typename": "Tweet",
                                                            "rest_id": "1",
                                                            "core": {
                                                                "user_results": {
                                                                    "result": {
                                                                        "__typename": "User",
                                                                        "rest_id": "-1",
                                                                        "legacy": {
                                                                            "screen_name": "deleted_author"
                                                                        },
                                                                    }
                                                                }
                                                            },
                                                            "legacy": {
                                                                "full_text": "from a stub",
                                                                "created_at": "2026-12-17T09:02:00.000Z",
                                                                "conversation_id_str": "1",
                                                            },
                                                        }
                                                    }
                                                }
                                            },
                                        }
                                    ],
                                }
                            ]
                        }
                    },
                }
            }
        }
    }
).encode()


def _approval(tmp_path: Path, targets=("black1hp",), capabilities=("profile", "posts")) -> TwscrapeApproval:
    pool = tmp_path / "pool.sqlite"
    import sqlite3
    with sqlite3.connect(pool) as db:
        db.executescript("CREATE TABLE accounts(active INTEGER, proxy TEXT); INSERT INTO accounts VALUES(1,NULL);")
    pool.chmod(0o600)
    return TwscrapeApproval(
        reference="test-approval",
        targets=frozenset(targets),
        capabilities=frozenset(CapabilityName(c) for c in capabilities),
        expires_at=datetime.now(timezone.utc) + timedelta(days=30),
        pool_path=pool,
    )


def _install_fake_twscrape(monkeypatch) -> None:
    class FakeResponse:
        def __init__(self, body: bytes, status: int = 200, headers=None, url: str = ""):
            self.content = body
            self.status_code = status
            self.headers = headers or {}
            self.url = url

    class NoAccountError(Exception):
        pass

    class FakeAPI:
        def __init__(self, pool, raise_when_no_account=True, wait_timeout=None, wait_interval=None):
            self.pool = pool
            if not Path(pool).exists():
                raise NoAccountError("no pool")

        async def user_by_login_raw(self, login):
            return FakeResponse(
                PROFILE_BYTES,
                headers={
                    "content-type": "application/json",
                    "x-rate-limit-remaining": "99",
                    "authorization": "Bearer never-copied",
                    "cookie": "auth_token=never-copied",
                },
                url="https://x.com/i/api/graphql/AMIBMjtxEEATh4z8V9GtRg/UserByScreenName?variables=%7B%22screen_name%22%3A%22x%22%7D",
            )

        async def tweet_details_raw(self, twid):
            return FakeResponse(DETAIL_BYTES, headers={"content-type": "application/json"})

        async def user_tweets_raw(self, uid, limit=-1, kv=None):
            yield FakeResponse(TIMELINE_BYTES, headers={"content-type": "application/json"})

    fake = type("twscrape", (), {"API": FakeAPI, "NoAccountError": NoAccountError})()
    monkeypatch.setitem(sys.modules, "twscrape", fake)
    monkeypatch.setattr(TwscrapeProvider, "_twscrape_module", lambda self: fake)


# ---------------------------------------------------------------------------
# Registry defaults and the locked contract
# ---------------------------------------------------------------------------
def test_default_registry_registers_twscrape_but_never_selects_it(monkeypatch):
    monkeypatch.delenv("XFETCH_API_KEY", raising=False)
    monkeypatch.delenv(ENV_ENABLE, raising=False)
    monkeypatch.delenv(ENV_APPROVAL, raising=False)
    router = build_default_router()
    assert [p.provider_id for p in router.providers()] == ["x-live-blocked", "twscrape"]
    assert router.available_permitted() == []
    health = router.get("twscrape").health()
    assert health.status == ProviderStatus.BLOCKED
    assert "not independently authorized" in health.detail


def test_locked_capability_report_is_honest():
    provider = TwscrapeProvider()
    report = provider.capabilities()
    assert report.status == ProviderStatus.BLOCKED
    assert report.source_kind == "account_pool"
    caps = {cap.name: cap for cap in report.capabilities}
    assert caps[CapabilityName.PROFILE].supported is True
    assert caps[CapabilityName.POSTS].supported is True
    assert caps[CapabilityName.SEARCH].supported is True
    assert all(cap.permitted is False for cap in report.capabilities)
    assert all(cap.documented is True for cap in report.capabilities)
    assert all(cap.zero_cost is True for cap in report.capabilities)
    for cap in report.capabilities:
        if cap.supported:
            assert "NOT live-tested" in cap.reason


def test_locked_collection_methods_refuse():
    provider = TwscrapeProvider()
    for operation in (
        lambda: provider.get_profile("black1hp"),
        lambda: provider.get_posts("black1hp"),
        lambda: provider.get_post("1"),
        lambda: provider.get_supported_interactions("1"),
        lambda: provider.collect_username("black1hp"),
    ):
        with pytest.raises(ProviderAccessBlocked):
            operation()


# ---------------------------------------------------------------------------
# Offline normalization over raw GraphQL JSON
# ---------------------------------------------------------------------------
def test_normalize_profile_payload():
    raw = RawResponse(source_url="https://x.com/black1hp", endpoint="twscrape GraphQL UserByScreenName", body=PROFILE_BYTES)
    bundle = normalize_raw_json(
        PROFILE_BYTES, provider="twscrape", fetched_at=raw.fetched_at, source_url=raw.source_url
    )
    assert len(bundle.accounts) == 1
    account = bundle.accounts[0]
    assert account.account_id == "1601774878125948928"
    assert account.username == "black1hp"
    assert account.display_name == "Mohamed Saied"
    assert account.metrics == {
        "followers_count": 330,
        "following_count": 443,
        "post_count": 295,
        "favourites_count": 553,
        "media_count": 37,
    }
    assert account.protected is False and account.verified is False and account.blue_verified is False
    assert account.website == "https://site.com"
    assert account.bio_urls == ["https://link.com"]
    assert account.pinned_post_ids == ["2100473073367396849"]
    assert account.source_url == "https://x.com/black1hp"
    assert not account.missing_fields


def test_normalize_timeline_payload_maps_posts_and_authors():
    bundle = normalize_raw_json(
        TIMELINE_BYTES,
        provider="twscrape",
        fetched_at=datetime.now(timezone.utc),
        source_url="https://x.com/black1hp",
    )
    account_ids = {a.account_id for a in bundle.accounts}
    assert account_ids == {"1601774878125948928", "9999999999999999999"}
    posts = {p.post_id: p for p in bundle.posts}
    assert set(posts) == {"2100473073367396849", "2111575237640720526"}
    authored = posts["2100473073367396849"]
    assert authored.author_username == "black1hp"
    assert authored.text == "hello @jack #InfoSec https://t.co/abc"
    assert authored.text_source == "full_text"
    assert authored.metrics == {
        "like_count": 12,
        "repost_count": 3,
        "reply_count": 4,
        "quote_count": 1,
        "bookmark_count": 2,
        "impression_count": 340,
    }
    assert authored.hashtags == ["InfoSec"]
    assert authored.urls == ["https://example.com/page"]
    assert authored.domains == ["example.com"]
    assert authored.mentions == [Mention(user_id="12", username="jack")]
    assert len(authored.media) == 1
    assert authored.media[0].media_key == "2133219465223368704"
    assert authored.media[0].media_type == "photo"
    assert authored.media[0].alt_text == "alt text"
    assert authored.is_retweet is None and authored.is_quote is None

    repost = posts["2111575237640720526"]
    assert repost.is_retweet is True
    assert repost.reposted_post_id == "2127992718265852387"
    assert repost.text == "RT @someone: original text"
    assert len(repost.references) == 1
    reference = repost.references[0]
    assert reference.kind == "repost"
    assert reference.post_id == "2127992718265852387"
    assert reference.author_username == "someone"
    assert reference.author_account_id == "9999999999999999999"
    assert reference.published_at is not None  # legacy "Wed Dec 31 ..." parsed


def test_normalize_tweet_detail_payload():
    bundle = normalize_raw_json(
        DETAIL_BYTES,
        provider="twscrape",
        fetched_at=datetime.now(timezone.utc),
        source_url="https://x.com/i/web/status/2100473073367396849",
    )
    assert [p.post_id for p in bundle.posts] == ["2100473073367396849"]
    assert bundle.posts[0].author_username == "black1hp"


def test_normalize_placeholder_author_is_not_fabricated():
    bundle = normalize_raw_json(
        PLACEHOLDER_BYTES,
        provider="twscrape",
        fetched_at=datetime.now(timezone.utc),
        source_url="https://x.com/black1hp",
    )
    # The stub author (rest_id "-1") is never turned into an Account.
    assert [a.account_id for a in bundle.accounts] == ["1601774878125948928"]
    post = bundle.posts[0]
    assert post.author_account_id is None
    assert post.author_username == "deleted_author"
    assert "author_account_id" in post.missing_fields


def test_normalize_rejects_malformed_payloads():
    with pytest.raises(ProviderMalformedResponse):
        normalize_raw_json(
            b"not json", provider="twscrape", fetched_at=datetime.now(timezone.utc), source_url=None
        )
    with pytest.raises(ProviderMalformedResponse):
        normalize_raw_json(
            b'["a","list"]', provider="twscrape", fetched_at=datetime.now(timezone.utc), source_url=None
        )


def test_provenance_notes_and_hash():
    provider = TwscrapeProvider()
    raw = RawResponse(
        source_url="https://x.com/black1hp",
        endpoint="twscrape GraphQL UserByScreenName",
        body=PROFILE_BYTES,
    )
    provenance = provider.provenance(raw)
    assert provenance.provider == "twscrape"
    assert provenance.content_sha256 == raw.sha256
    assert any("inferred from payload shape" in note for note in provenance.notes)
    assert any("must be independently authorized" in note for note in provenance.notes)


# ---------------------------------------------------------------------------
# Approval loading and the unlock gate
# ---------------------------------------------------------------------------
def test_approval_loading_from_env(tmp_path, monkeypatch):
    approval_path = tmp_path / "approval.json"
    approval_path.write_text(
        json.dumps(
            {
                "reference": "supervisor-2026-12",
                "targets": ["@black1hp"],
                "capabilities": ["profile", "posts"],
                "expires_at": "2027-01-31T23:59:59+00:00",
                "pool_path": str(tmp_path / "pool.sqlite"),
            }
        )
    )
    monkeypatch.setenv(ENV_APPROVAL, str(approval_path))
    loaded = load_approval_from_env()
    assert loaded is not None
    assert loaded.reference == "supervisor-2026-12"
    assert loaded.covers("black1hp") and loaded.covers("@black1hp")
    assert loaded.capabilities == {CapabilityName.PROFILE, CapabilityName.POSTS}
    assert not loaded.expired()


def test_approval_loading_requires_valid_file(tmp_path, monkeypatch):
    approval_path = tmp_path / "approval.json"
    approval_path.write_text(json.dumps({"reference": "x", "targets": ["a"], "capabilities": ["nope"]}))
    monkeypatch.setenv(ENV_APPROVAL, str(approval_path))
    with pytest.raises(ValueError, match="unknown capability"):
        load_approval_from_env()
    approval_path.write_text("{ not json")
    with pytest.raises(ValueError, match="unreadable|Expecting"):
        load_approval_from_env()


def test_approval_alone_does_not_unlock(tmp_path, monkeypatch):
    monkeypatch.delenv(ENV_ENABLE, raising=False)
    provider = TwscrapeProvider(_approval(tmp_path))
    assert provider.health().status == ProviderStatus.BLOCKED
    assert provider.capabilities().status == ProviderStatus.BLOCKED
    with pytest.raises(ProviderAccessBlocked):
        provider.get_profile("black1hp")


def test_expired_approval_stays_blocked(tmp_path, monkeypatch):
    monkeypatch.setenv(ENV_ENABLE, "1")
    approval = _approval(tmp_path)
    expired = TwscrapeApproval(
        reference=approval.reference,
        targets=approval.targets,
        capabilities=approval.capabilities,
        expires_at=datetime.now(timezone.utc) - timedelta(minutes=1),
        pool_path=approval.pool_path,
    )
    provider = TwscrapeProvider(expired)
    assert provider.health().status == ProviderStatus.BLOCKED
    with pytest.raises(ProviderAccessBlocked):
        provider.get_profile("black1hp")


def test_target_outside_approval_scope_is_blocked(tmp_path, monkeypatch):
    monkeypatch.setenv(ENV_ENABLE, "1")
    provider = TwscrapeProvider(_approval(tmp_path, targets=("black1hp",)))
    with pytest.raises(ProviderAccessBlocked, match="outside"):
        provider.get_profile("someone-else")


def test_health_unavailable_when_twscrape_not_installed(tmp_path, monkeypatch):
    monkeypatch.setenv(ENV_ENABLE, "1")
    monkeypatch.setitem(sys.modules, "twscrape", None)  # force ImportError
    monkeypatch.setattr("targetforge_x.providers.twscrape_provider.offline_block_reason", lambda _: None)
    provider = TwscrapeProvider(_approval(tmp_path))
    health = provider.health()
    assert health.status == ProviderStatus.UNAVAILABLE
    assert ".venv-twscrape" in health.detail


def test_health_unavailable_when_pool_missing(tmp_path, monkeypatch):
    monkeypatch.setenv(ENV_ENABLE, "1")
    approval = _approval(tmp_path)
    missing_pool = TwscrapeApproval(
        reference=approval.reference,
        targets=approval.targets,
        capabilities=approval.capabilities,
        expires_at=approval.expires_at,
        pool_path=tmp_path / "does-not-exist.sqlite",
    )
    _install_fake_twscrape(monkeypatch)
    provider = TwscrapeProvider(missing_pool)
    health = provider.health()
    assert health.status == ProviderStatus.UNAVAILABLE
    assert "does not exist" in health.detail


# ---------------------------------------------------------------------------
# Unlocked capture paths against a fake twscrape module (zero network)
# ---------------------------------------------------------------------------
def test_unlocked_profile_capture_uses_exact_bytes_and_drops_secrets(tmp_path, monkeypatch):
    monkeypatch.setenv(ENV_ENABLE, "1")
    _install_fake_twscrape(monkeypatch)
    provider = TwscrapeProvider(_approval(tmp_path))
    health = provider.health()
    assert health.status == ProviderStatus.PARTIAL
    fetch = provider.get_profile("black1hp")
    assert fetch.raw.body == PROFILE_BYTES
    assert fetch.account.account_id == "1601774878125948928"
    assert fetch.account.username == "black1hp"
    metadata = json.dumps(fetch.raw.request_metadata)
    assert "Bearer never-copied" not in metadata
    assert "auth_token" not in metadata
    assert "never-copied" not in fetch.raw.body.decode()
    assert fetch.raw.endpoint == "twscrape GraphQL UserByScreenName"
    assert fetch.raw.request_metadata["graphql_path"] == "/i/api/graphql/AMIBMjtxEEATh4z8V9GtRg/UserByScreenName"


def test_unlocked_posts_requires_profile_first(tmp_path, monkeypatch):
    monkeypatch.setenv(ENV_ENABLE, "1")
    _install_fake_twscrape(monkeypatch)
    provider = TwscrapeProvider(_approval(tmp_path))
    with pytest.raises(ProviderAccessBlocked, match="preceding get_profile"):
        provider.get_posts("black1hp")
    provider.get_profile("black1hp")
    page = provider.get_posts("black1hp", limit=1)
    assert [p.post_id for p in page.posts] == ["2100473073367396849"]
    assert page.available_count == 2
    assert page.partial is True


def test_unlocked_post_detail(tmp_path, monkeypatch):
    monkeypatch.setenv(ENV_ENABLE, "1")
    _install_fake_twscrape(monkeypatch)
    provider = TwscrapeProvider(_approval(tmp_path, capabilities=("profile","posts","post_lookup")))
    with pytest.raises(ProviderAccessBlocked):
        provider.get_post("2100473073367396849")
    provider.get_profile("black1hp")
    provider.get_posts("black1hp")
    fetch = provider.get_post("2100473073367396849")
    assert fetch.post.post_id == "2100473073367396849"
    assert fetch.post.author_username == "black1hp"


def test_no_active_account_is_mapped_to_access_blocked(tmp_path, monkeypatch):
    monkeypatch.setenv(ENV_ENABLE, "1")

    class FakeAPI:
        def __init__(self, pool, raise_when_no_account=True, wait_timeout=None, wait_interval=None):
            raise type("NoAccountError", (Exception,), {})("pool empty")

    fake = type("twscrape", (), {"API": FakeAPI})()
    monkeypatch.setitem(sys.modules, "twscrape", fake)
    monkeypatch.setattr(TwscrapeProvider, "_twscrape_module", lambda self: fake)
    provider = TwscrapeProvider(_approval(tmp_path))
    with pytest.raises(ProviderAccessBlocked, match="no active account"):
        provider.get_profile("black1hp")


def test_unlocked_provider_is_selectable_only_with_full_unlock(tmp_path, monkeypatch):
    monkeypatch.setenv(ENV_ENABLE, "1")
    _install_fake_twscrape(monkeypatch)
    approval_path = tmp_path / "approval.json"
    approval_path.write_text(
        json.dumps(
            {
                "reference": "test",
                "targets": ["black1hp"],
                "capabilities": ["profile", "posts"],
                "expires_at": (datetime.now(timezone.utc) + timedelta(days=1)).isoformat(),
                "pool_path": str(tmp_path / "pool.sqlite"),
            }
        )
    )
    _approval(tmp_path)
    monkeypatch.setenv(ENV_APPROVAL, str(approval_path))
    router = build_default_router()
    selected = router.available_permitted(capability_name=CapabilityName.PROFILE)
    assert [p.provider_id for p in selected] == ["twscrape"]
    report = router.get("twscrape").capabilities()
    permitted = {c.name for c in report.capabilities if c.permitted}
    assert permitted == {CapabilityName.PROFILE, CapabilityName.POSTS}
    assert report.status == ProviderStatus.PARTIAL


def test_supported_interactions_are_explicit_only(tmp_path, monkeypatch):
    monkeypatch.setenv(ENV_ENABLE, "1")
    _install_fake_twscrape(monkeypatch)
    provider = TwscrapeProvider(_approval(tmp_path))
    kinds = provider.get_supported_interactions("1")
    assert InteractionType.MENTIONS in kinds
    assert InteractionType.AUTHORED in kinds
    for kind in kinds:
        assert kind in {
            InteractionType.AUTHORED,
            InteractionType.MENTIONS,
            InteractionType.REPLIES_TO,
            InteractionType.QUOTES,
            InteractionType.REPOSTS,
            InteractionType.LINKS_TO,
            InteractionType.HAS_MEDIA,
        }
