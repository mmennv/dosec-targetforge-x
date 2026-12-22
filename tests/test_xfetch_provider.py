"""Tests for the xfetch provider: gating, mapping, pagination and errors.

These tests use isolated inline payloads matching the documented xfetch schema.
They do NOT establish live collection and never call the network.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone

import pytest

from targetforge_x.models import (
    CapabilityName,
    InteractionType,
    ProviderStatus,
)
from targetforge_x.providers import (
    ProviderAccessBlocked,
    ProviderNotFound,
    ProviderRateLimited,
    ProviderUpstreamDown,
    RawResponse,
    XFetchProvider,
    account_from_xfetch_user,
    post_from_xfetch_tweet,
)
from targetforge_x.providers.registry import build_default_router
from targetforge_x.providers.xfetch_provider import configured_api_key

USER_PAYLOAD = {
    "id": "783214",
    "username": "xfetch",
    "name": "xfetch",
    "description": "Self-serve X/Twitter data API.",
    "created_at": "2024-01-01T00:00:00.000Z",
    "verified": False,
    "protected": False,
    "is_blue_verified": True,
    "profile_image_url": "https://example.com/avatar.png",
    "banner_url": "https://example.com/banner.png",
    "follower_count": 12000,
    "following_count": 18,
    "tweet_count": 240,
    "media_count": 33,
    "favorites_count": 90,
    "status": "active",
}

TWEET_PAYLOAD = {
    "id": "1234567890123456789",
    "text": "Hello @friend, check #xfetch https://t.co/x",
    "author_id": "783214",
    "created_at": "2026-05-23T12:00:00.000Z",
    "lang": "en",
    "conversation_id": "1234567890123456789",
    "possibly_sensitive": False,
    "like_count": 5,
    "retweet_count": 1,
    "reply_count": 0,
    "quote_count": 2,
    "bookmark_count": 0,
    "view_count": 100,
    "is_quote_status": False,
    "entities": {
        "hashtags": ["xfetch"],
        "urls": ["https://t.co/x"],
        "mentions": ["friend"],
    },
    "media": [
        {"type": "photo", "url": "https://example.com/m.jpg", "media_key": "3_1", "width": 100, "height": 80},
    ],
    "referenced_tweets": [{"type": "replied_to", "id": "111"}],
}

REPOST_PAYLOAD = {
    "id": "2222",
    "text": "RT @dwarkesh_sp: some thoughts",
    "author_id": "783214",
    "created_at": "2026-12-16T19:45:47.000Z",
    "lang": "en",
    "conversation_id": "2222",
    "possibly_sensitive": False,
    "like_count": 0,
    "retweet_count": 225,
    "reply_count": 0,
    "quote_count": 0,
    "bookmark_count": 0,
    "view_count": 485262,
    "is_quote_status": False,
    "entities": {"hashtags": [], "urls": [], "mentions": ["dwarkesh_sp"]},
}

QUOTE_PAYLOAD = {
    "id": "3333",
    "text": "Quoting the launch.",
    "author_id": "783214",
    "created_at": "2026-05-23T12:00:00.000Z",
    "lang": "en",
    "conversation_id": "3333",
    "possibly_sensitive": False,
    "like_count": 3,
    "retweet_count": 0,
    "reply_count": 0,
    "quote_count": 0,
    "bookmark_count": 0,
    "view_count": 40,
    "is_quote_status": True,
    "quoted_tweet_id": "4444",
    "entities": {"hashtags": [], "urls": [], "mentions": []},
}


class FakeResponse:
    def __init__(self, status_code, body, content_type="application/json", headers=None):
        self.status_code = status_code
        self._body = body
        self.headers = headers or {"content-type": content_type}

    @property
    def content(self):
        return json.dumps(self._body).encode("utf-8") if not isinstance(self._body, bytes) else self._body


def test_no_key_is_blocked_and_raises():
    provider = XFetchProvider(api_key="")
    report = provider.capabilities()
    assert report.status == ProviderStatus.BLOCKED
    assert all(not c.supported for c in report.capabilities)
    with pytest.raises(ProviderAccessBlocked):
        provider.get_profile("WHO")
    assert provider.health().status == ProviderStatus.BLOCKED
    assert "XFETCH_API_KEY" in provider.health().blocked_reason


def test_capabilities_with_key():
    provider = XFetchProvider(api_key="k")
    report = provider.capabilities()
    assert report.status == ProviderStatus.AVAILABLE
    allowed = {c.name for c in report.capabilities if c.supported and c.permitted and c.documented}
    assert all(not c.zero_cost for c in report.capabilities)
    assert {CapabilityName.PROFILE, CapabilityName.POSTS, CapabilityName.POST_LOOKUP} <= allowed
    assert report.source_kind == "third_party_api_xfetch"


def test_account_mapping():
    account = account_from_xfetch_user(
        USER_PAYLOAD, provider="xfetch-api-v1", collected_at=datetime(2026, 1, 1, tzinfo=timezone.utc)
    )
    assert account.account_id == "783214"
    assert account.username == "xfetch"
    assert account.display_name == "xfetch"
    assert account.blue_verified is True
    assert account.verified is False
    assert account.protected is False
    assert account.metrics["followers_count"] == 12000
    assert account.metrics["post_count"] == 240
    assert account.source_url == "https://x.com/xfetch"
    assert account.created_at == datetime(2024, 1, 1, tzinfo=timezone.utc)


def test_post_mapping_with_account_hint():
    account = account_from_xfetch_user(USER_PAYLOAD, provider="xfetch-api-v1")
    post = post_from_xfetch_tweet(TWEET_PAYLOAD, provider="xfetch-api-v1", account=account)
    assert post.post_id == "1234567890123456789"
    assert post.author_account_id == "783214"
    assert post.author_username == "xfetch"
    assert post.canonical_url == "https://x.com/xfetch/status/1234567890123456789"
    assert post.source_url == post.canonical_url
    assert post.in_reply_to_post_id == "111"
    assert post.metrics["like_count"] == 5
    assert post.metrics["impression_count"] == 100
    assert post.hashtags == ["xfetch"]
    assert post.mentions == [m for m in post.mentions if m.username == "friend"]
    assert len(post.media) == 1
    assert post.media[0].media_type == "photo"
    assert post.media[0].media_key == "3_1"
    assert post.is_retweet is None
    assert post.created_at == datetime(2026, 5, 23, 12, 0, tzinfo=timezone.utc)


def test_repost_mapping_keeps_timeline_owner_as_author():
    account = account_from_xfetch_user(USER_PAYLOAD, provider="xfetch-api-v1")
    post = post_from_xfetch_tweet(REPOST_PAYLOAD, provider="xfetch-api-v1", account=account)
    assert post.is_retweet is True
    # The timeline owner is the outer author (the retweeter); the original author
    # is only visible through the text mention and is NOT fabricated as a field.
    assert post.author_account_id == "783214"
    assert post.author_username == "xfetch"
    assert post.reposted_post_id is None  # not exposed by this endpoint; stays missing, never invented


def test_quote_mapping():
    post = post_from_xfetch_tweet(QUOTE_PAYLOAD, provider="xfetch-api-v1")
    assert post.is_quote is True
    assert post.quoted_post_id == "4444"
    assert post.canonical_url is None
    assert "canonical_url" in post.missing_fields


def test_profile_fetch_uses_exact_bytes():
    provider = XFetchProvider(api_key="k", base_url="https://api.xfetch.io/v1", content_source="recent_search")
    responses = [FakeResponse(200, {"data": {"user": USER_PAYLOAD, "recent_tweets": [TWEET_PAYLOAD]}, "meta": {"request_id": "req_1", "credits": {"charged": 21, "remaining": 979}}})]
    provider._request = lambda path, params=None: _serve(provider, path, params, responses)
    fetch = provider.get_profile("xfetch")
    assert fetch.raw.body == json.dumps({"data": {"user": USER_PAYLOAD, "recent_tweets": [TWEET_PAYLOAD]}, "meta": {"request_id": "req_1", "credits": {"charged": 21, "remaining": 979}}}).encode()
    assert fetch.raw.source_url == "https://api.xfetch.io/v1/profiles/by-username/xfetch"
    assert fetch.raw.endpoint == "/profiles/by-username/xfetch"
    assert fetch.raw.http_status == 200
    assert fetch.raw.content_type == "application/json"
    assert fetch.raw.fetched_at is not None
    assert fetch.raw.request_metadata["request_id"] == "req_1"
    assert fetch.raw.request_metadata["credits_charged"] == 21
    assert fetch.raw.request_metadata["credits_remaining"] == 979
    assert fetch.account.username == "xfetch"


def test_posts_fetch_pagination_and_prerequisite_lookup():
    provider = XFetchProvider(api_key="k", base_url="https://api.xfetch.io/v1")
    responses = [
        # 1) username -> id resolution via the verified aggregate endpoint
        FakeResponse(200, {"data": {"user": USER_PAYLOAD}, "meta": {"request_id": "req_0"}}),
        # 2) first timeline page
        FakeResponse(
            200,
            {
                "data": [TWEET_PAYLOAD, QUOTE_PAYLOAD],
                "meta": {"request_id": "req_1", "pagination": {"next_token": "tok_2"}},
            },
        ),
    ]
    provider._request = lambda path, params=None: _serve(provider, path, params, responses)
    page = provider.get_posts("xfetch", limit=2)
    assert len(page.posts) == 2
    assert page.next_cursor == "tok_2"
    assert page.available_count == 2
    assert page.partial is False  # limit satisfied within the page
    assert page.raw.request_metadata["prerequisite_lookup"]["content_sha256"]
    # second call reuses the cached id and passes the cursor through
    responses.append(
        FakeResponse(200, {"data": [], "meta": {"request_id": "req_2"}})
    )
    page2 = provider.get_posts("xfetch", limit=2, cursor="tok_2")
    assert page2.request_cursor == "tok_2"
    assert page2.raw.source_url == "https://api.xfetch.io/v1/users/783214/tweets?next_token=tok_2"
    assert page2.next_cursor is None
    assert page2.partial is False


def test_posts_fallback_to_aggregate_when_timeline_unavailable():
    provider = XFetchProvider(api_key="k", base_url="https://api.xfetch.io/v1")
    responses = [
        # id resolution (aggregate)
        FakeResponse(200, {"data": {"user": USER_PAYLOAD}, "meta": {"request_id": "req_0"}}),
        # timeline endpoint not available for this key
        FakeResponse(404, {"code": "endpoint_not_found", "message": "gone"}),
        # fallback aggregate page with 2 recent tweets
        FakeResponse(
            200,
            {"data": {"user": USER_PAYLOAD, "recent_tweets": [TWEET_PAYLOAD, dict(QUOTE_PAYLOAD)]},
             "meta": {"request_id": "req_2"}},
        ),
    ]
    provider._request = lambda path, params=None: _serve(provider, path, params, responses)
    page = provider.get_posts("xfetch", limit=10)
    assert len(page.posts) == 2
    assert page.next_cursor is None
    assert page.partial is False
    assert page.raw.request_metadata["aggregate_fallback"] is True
    assert page.raw.source_url == "https://api.xfetch.io/v1/profiles/by-username/xfetch"


def test_error_mapping():
    provider = XFetchProvider(api_key="k", base_url="https://api.xfetch.io/v1")
    cases = [
        (FakeResponse(401, {"code": "invalid_api_key", "message": "bad"}), "invalid_api_key", ProviderAccessBlocked),
        (FakeResponse(402, {"code": "insufficient_credits", "message": "no"}), "insufficient_credits", ProviderAccessBlocked),
        (FakeResponse(429, {"code": "rate_limited", "message": "slow"}), "rate_limited", ProviderRateLimited),
        (FakeResponse(503, {"code": "service_unavailable", "message": "down"}), "upstream_down", ProviderUpstreamDown),
        (FakeResponse(404, {"code": "endpoint_not_found", "message": "gone"}), "not_found", ProviderNotFound),
    ]
    for response, expected_code, expected_type in cases:
        provider._request = lambda path, params=None, r=response: _serve_error(provider, path, params, r)
        with pytest.raises(expected_type) as excinfo:
            provider.get_profile("WHO")
        assert excinfo.value.code == expected_code
        assert excinfo.value.response is not None
        assert excinfo.value.response.body  # error bytes preserved on the exception


def test_normalize_bundle_shapes():
    provider = XFetchProvider(api_key="k")
    raw_user = RawResponse(
        source_url="https://api.xfetch.io/v1/users/by-username/xfetch",
        endpoint="/users/by-username/xfetch",
        body=json.dumps({"data": USER_PAYLOAD}).encode(),
        http_status=200,
    )
    bundle = provider.normalize(raw_user)
    assert len(bundle.accounts) == 1 and bundle.accounts[0].username == "xfetch"
    raw_timeline = RawResponse(
        source_url="https://api.xfetch.io/v1/users/783214/tweets",
        endpoint="/users/783214/tweets",
        body=json.dumps({"data": [TWEET_PAYLOAD]}).encode(),
        http_status=200,
    )
    bundle2 = provider.normalize(raw_timeline)
    assert len(bundle2.posts) == 1 and bundle2.posts[0].post_id == "1234567890123456789"


def test_provenance_hashes_exact_bytes():
    provider = XFetchProvider(api_key="k")
    body = b'{"data":{}}'
    raw = RawResponse(source_url="https://u", endpoint="/p", body=body, http_status=200)
    provenance = provider.provenance(raw)
    assert provenance.provider == "xfetch-api-v1"
    assert provenance.content_sha256
    assert "Third-party relay" in " ".join(provenance.notes)


def test_default_router_without_key_stays_blocked(monkeypatch):
    monkeypatch.delenv("XFETCH_API_KEY", raising=False)
    monkeypatch.delenv("TARGETFORGE_TWSCRAPE_ENABLED", raising=False)
    monkeypatch.delenv("TARGETFORGE_TWSCRAPE_APPROVAL", raising=False)
    assert configured_api_key() is False
    router = build_default_router()
    assert [p.provider_id for p in router.providers()] == ["x-live-blocked", "twscrape"]
    assert router.available_permitted() == []


def test_default_router_with_key_registers_xfetch(monkeypatch):
    monkeypatch.setenv("XFETCH_API_KEY", "k")
    assert configured_api_key() is True
    router = build_default_router()
    ids = [p.provider_id for p in router.providers()]
    assert "x-live-blocked" in ids
    assert "xfetch-api-v1" in ids
    monkeypatch.delenv("XFETCH_API_KEY")


def test_supported_interactions_are_explicit_only():
    provider = XFetchProvider(api_key="k")
    interactions = provider.get_supported_interactions("1")
    assert InteractionType.MENTIONS in interactions
    assert InteractionType.AUTHORED in interactions
    # No inferred private relationships are advertised.
    for kind in interactions:
        assert kind in {
            InteractionType.AUTHORED, InteractionType.MENTIONS, InteractionType.REPLIES_TO,
            InteractionType.QUOTES, InteractionType.REPOSTS, InteractionType.LINKS_TO,
            InteractionType.HAS_MEDIA,
        }


def test_end_to_end_pipeline_with_live_shaped_provider(tmp_path):
    """The xfetch provider plugs into the full pipeline unchanged.

    This is an isolated software test (inline payloads, temp dirs); it does not
    establish live collection.
    """

    from targetforge_x.application import Application

    provider = XFetchProvider(api_key="k", base_url="https://api.xfetch.io/v1", content_source="recent_search")
    timeline_tweet = dict(TWEET_PAYLOAD)
    timeline_tweet["referenced_tweets"] = []  # a plain authored post
    responses = [
        FakeResponse(
            200,
            {"data": {"user": USER_PAYLOAD, "recent_tweets": []},
             "meta": {"request_id": "req_0", "credits": {"charged": 21, "remaining": 979}}},
        ),
        FakeResponse(
            200,
            {"data": [timeline_tweet, dict(QUOTE_PAYLOAD)], "meta": {"request_id": "req_1"}},
        ),
    ]
    provider._request = lambda path, params=None: _serve(provider, path, params, responses)

    app = Application.build(
        data_dir=tmp_path / "data",
        db_path=tmp_path / "db.sqlite3",
        reports_dir=tmp_path / "reports",
        extra_providers=[provider],
    )
    outcome = app.investigate("xfetch", limit=2, provider_id="xfetch-api-v1")
    assert outcome.investigation.status.value == "FULL_LIVE_SUCCESS"
    assert outcome.counts["accounts"] == 1
    assert outcome.counts["posts"] == 2
    report = app.report(outcome.investigation.investigation_id)
    assert report["report_status"] == "FULL_LIVE_SUCCESS"
    assert report["graph"]["metadata"]["node_count"] >= 2
    assert report["graph"]["metadata"]["every_edge_has_evidence"] is True
    # Exercise the correction even in checkouts without the historical SQLite files.
    for view in ("graph_original", "graph"):
        media = [edge for edge in report[view]["edges"] if edge["type"] == "has_media"]
        assert [(e["source"], e["target"]) for e in media] == [
            (f"post:x:{timeline_tweet['id']}", "media:x:3_1")
        ]
        assert report[view]["metadata"]["edge_counts"]["quotes"] == 1
    evidence = report["evidence"]
    assert len(evidence) == 2
    for record in evidence:
        assert record["content_sha256"]
        assert record["source_url"].startswith("https://api.xfetch.io/v1")


# ---------------------------------------------------------------------------
# Fake request helper (used above)
# ---------------------------------------------------------------------------
def _serve(provider, path, params, responses):
    response = responses.pop(0)
    url = f"{provider._base_url}{path}"
    if params:
        url += "?" + "&".join(f"{key}={value}" for key, value in params.items())
    raw = RawResponse(
        source_url=url,
        endpoint=path,
        body=response.content,
        fetched_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
        content_type=response.headers.get("content-type"),
        http_status=response.status_code,
        request_metadata={"provider": provider.provider_id},
    )
    body = json.loads(response.content.decode("utf-8"))
    if not 200 <= response.status_code < 300:
        from targetforge_x.providers.xfetch_provider import _error_for

        raise _error_for(raw, body)
    if isinstance(body, dict) and isinstance(body.get("meta"), dict):
        if body["meta"].get("request_id"):
            raw.request_metadata["request_id"] = str(body["meta"]["request_id"])
        credits = body["meta"].get("credits")
        if isinstance(credits, dict):
            if credits.get("charged") is not None:
                raw.request_metadata["credits_charged"] = credits["charged"]
            if credits.get("remaining") is not None:
                raw.request_metadata["credits_remaining"] = credits["remaining"]
    return raw


def _serve_error(provider, path, params, response):
    raw = RawResponse(
        source_url=f"{provider._base_url}{path}",
        endpoint=path,
        body=response.content,
        fetched_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
        content_type=response.headers.get("content-type"),
        http_status=response.status_code,
        request_metadata={"provider": provider.provider_id},
    )
    body = json.loads(response.content.decode("utf-8"))
    from targetforge_x.providers.xfetch_provider import _error_for

    raise _error_for(raw, body)
