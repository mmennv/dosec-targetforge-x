"""Offline only. Only /v1 limits are hypothetical. No provider requests."""

import httpx
import pytest
from fastapi.testclient import TestClient

from targetforge_x.api.app import create_app
from targetforge_x.providers import XFetchProvider
from targetforge_x.providers.base import ProviderAccessBlocked
from targetforge_x.providers.xfetch_provider import TIMELINE_MAX_ITEMS, timeline_maximum
from tests.test_full_dataset_collection import _app, _ok, _tweet, _user
from tests.test_xfetch_provider import FakeResponse, _serve


def _lab(tmp_path, monkeypatch, responses):
    provider = XFetchProvider(content_source="timeline", api_key="offline-timeline", base_url="https://api.xfetch.io/v1")
    calls = []

    def request(path, params=None):
        calls.append((path, params))
        return _serve(provider, path, params, responses)

    monkeypatch.setattr(provider, "_request", request)
    app = _app(tmp_path, monkeypatch, provider)
    return app, provider, calls


def test_no_contract_blocks_before_lookup_or_any_fallback(tmp_path, monkeypatch):
    app, provider, calls = _lab(tmp_path, monkeypatch, [])
    client = TestClient(create_app(app))
    plan = client.get("/api/v1/preflight", params={"provider_id": "xfetch-api-v1", "username": "jack"}).json()
    assert not plan["live_start_possible"]
    assert plan["collection_plan"]["search_mode"] == "disabled"
    assert plan["collection_plan"]["max_credits_at_published_rates"] is None
    for scope in (None, {"posts": 1}, {"posts": 1, "replies": 1}):
        with pytest.raises(ProviderAccessBlocked, match="no documented maximum"):
            provider.collect_username("jack", limit=1, dataset_limits=scope, credit_budget=999)
    outcome = client.post("/api/v1/investigations", json={"provider_id": "xfetch-api-v1", "approved_credits": 12, "username": "jack"}).json()
    assert outcome["run"]["status"] == "BLOCKED"
    assert not outcome["run"]["evidence_collected"]
    assert calls == []


def test_flat_profile_alone_is_still_available(tmp_path, monkeypatch):
    _, provider, calls = _lab(tmp_path, monkeypatch, [_ok(_user("12", "Jack"), charged=1)])
    profile = provider.get_profile("jack")
    assert profile.account.account_id == "12"
    assert calls == [("/users/by-username/jack", None)]


def test_direct_replies_filter_mixed_timeline_before_limit(tmp_path, monkeypatch):
    _, provider, calls = _lab(tmp_path, monkeypatch, [_ok([
        _tweet("20", "ordinary"),
        _tweet("21", "incoming", author="22", in_reply_to_user_id="12"),
        _tweet("22", "reply", in_reply_to_user_id="22"),
    ], charged=4)])
    provider._profile_ids["jack"] = "12"
    page = provider.get_replies("jack", limit=1)
    assert calls == [("/users/12/tweets/replies", {})]
    assert [p.post_id for p in page.posts] == ["22"]
    assert page.partial


def test_transport_blocks_direct_unbounded_calls(monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("No HTTP allowed")

    monkeypatch.setattr(httpx.Client, "get", forbidden)
    # Exercise the parser against the injected HTTP stub. conftest still denies sockets.
    monkeypatch.setattr("targetforge_x.providers.xfetch_provider.offline_block_reason", lambda _: None)
    provider = XFetchProvider(api_key="offline-only")
    provider._profile_ids["jack"] = "12"
    for method in (provider.get_posts, provider.get_replies):
        with pytest.raises(ProviderAccessBlocked, match="no documented maximum"):
            method("jack", limit=1)


@pytest.mark.parametrize("maximum", [0, True, 14, 20])
def test_reserve_profile_plus_whole_page_even_for_one_retained_row(tmp_path, monkeypatch, maximum):
    _, provider, calls = _lab(tmp_path, monkeypatch, [])
    monkeypatch.setitem(TIMELINE_MAX_ITEMS, "tweets", maximum)
    if maximum == 14:
        assert timeline_maximum("tweets") == 14  # standalone numeric ID, no profile cost
    with pytest.raises(ProviderAccessBlocked):
        provider.collect_username("jack", limit=1, dataset_limits={"posts": 1})
    assert not calls


def test_http_boundary_uses_no_undocumented_limits_or_cursor(monkeypatch):
    monkeypatch.setitem(TIMELINE_MAX_ITEMS, "tweets/replies", 4)
    provider = XFetchProvider(content_source="timeline", api_key="offline-http-only", base_url="https://api.xfetch.io/v1")
    calls = []
    responses = [
        _ok(_user("12", "tweets"), charged=1),
        _ok([_tweet("31", "hello")], charged=2, pagination={"next_token": "sample"}),
    ]

    def offline_get(self, url, **kwargs):
        calls.append(url)
        return responses.pop(0)

    monkeypatch.setattr(httpx.Client, "get", offline_get)
    # Exercise the parser against the injected HTTP stub. conftest still denies sockets.
    monkeypatch.setattr("targetforge_x.providers.xfetch_provider.offline_block_reason", lambda _: None)
    result = provider.collect_username("tweets", limit=1)
    assert [p.post_id for p in result.posts] == ["31"]
    assert calls == [
        "https://api.xfetch.io/v1/users/by-username/tweets",
        "https://api.xfetch.io/v1/users/12/tweets/replies",
    ]


def test_mixed_timeline_attribution_and_evidence(tmp_path, monkeypatch):
    monkeypatch.setitem(TIMELINE_MAX_ITEMS, "tweets/replies", 10)
    reply = _tweet("201", "رد", conversation_id="111", in_reply_to_user_id="33",
                   referenced_tweets=[{"type": "replied_to", "id": "199"}],
                   entities={"mentions": ["@bob", "Bob"]},
                   media=[{"type": "video", "url": "https://example.org/movie.mp4"}])
    rows = [
        _tweet("200", "ordinary", conversation_id="100", entities={"mentions": []},
               media=[{"type": "photo", "url": "https://example.org/a.jpg"}]),
        reply, reply,
        _tweet("202", "quote", referenced_tweets=[{"type": "quoted", "id": "66"}],
               entities={"mentions": []}),
        _tweet("203", "reply by recipient", in_reply_to_user_id="44", entities={"mentions": []}),
        _tweet("204", "RT @other: sample", referenced_tweets=[{"type": "retweeted", "id": "77"}]),
        _tweet("205", "reply by parent", referenced_tweets=[{"type": "replied_to", "id": "11"}],
               entities={"mentions": []}),
        _tweet("206", "@jack incoming", author="88", in_reply_to_user_id="12"),
        _tweet("207", "missing author", author=None),
    ]
    responses = [_ok(_user("12", "Jack"), charged=1), _ok(rows, charged=10)]
    raw = responses[1].content
    app, _, calls = _lab(tmp_path, monkeypatch, responses)
    client = TestClient(create_app(app))
    response = client.post("/api/v1/investigations", json={"provider_id": "xfetch-api-v1", "approved_credits": 12, "username": "@jack"}).json()
    iid = response["investigation"]["investigation_id"]
    assert calls == [("/users/by-username/jack", None), ("/users/12/tweets/replies", None)]
    report = app.report(iid)
    assert report["evidence_integrity"]["status"] == "VERIFIED"
    assert report["report_status"] == "PARTIAL_LIVE_SUCCESS"
    assert report["collection"]["credit_usage"]["total_charged"] == 11
    data = {d["dataset"]: d for d in report["collection"]["datasets"]}
    assert data["posts"]["error_code"] == "incomplete_page"
    assert [i["id"] for i in data["posts"]["items"]] == ["200", "202", "204"]
    assert data["posts"]["items"][2]["is_repost"] is True
    replies = data["replies"]["items"]
    assert [i["id"] for i in replies] == ["201", "203", "205"]
    assert all(i["direction"] == "authored" and i["author_id"] == "12" for i in replies)
    assert replies[0]["in_reply_to_post_id"] == "199" and replies[0]["conversation_id"] == "111"
    assert replies[1]["in_reply_to_post_id"] is None
    assert replies[2]["in_reply_to_user_id"] is None
    assert [(i["post_id"], i["type"]) for i in data["media"]["items"]] == [
        ("200", "photo"), ("201", "video")
    ]
    assert [(i["direction"], i["mentioned_username"]) for i in data["mentions"]["items"]] == [
        ("outgoing", "bob")
    ]
    for name in ("followers", "following"):
        assert data[name]["error_code"] == "review_required"
    assert {p["author_account_id"] for p in report["posts"]} == {"12"}
    assert len(report["posts"]) == 6
    page = next(r for r in app.repository.list_evidence(iid) if r.page.index == 1)
    assert app.evidence.read_bytes(page) == raw
    assert all(i["evidence_ids"] == [page.evidence_id] for name in ("posts", "replies", "mentions", "media")
               for i in data[name]["items"])
    assert all(c.valid for c in app.verify_evidence(iid))


def test_posts_only_bills_whole_page_and_retains_selected_rows(tmp_path, monkeypatch):
    monkeypatch.setitem(TIMELINE_MAX_ITEMS, "tweets", 13)
    tweets = [_tweet(str(100 + n), "example") for n in range(13)]
    app, _, calls = _lab(tmp_path, monkeypatch, [
        _ok(_user("12", "jack"), charged=1),
        _ok(tweets, charged=14, pagination={"next_token": "opaque"}),
    ])
    result = app.investigate("jack", limit=2, provider_id="xfetch-api-v1", dataset_limits={"posts": 2})
    assert calls == [("/users/by-username/jack", None), ("/users/12/tweets", None)]
    report = app.report(result.investigation.investigation_id)
    assert report["collection"]["credit_usage"]["total_charged"] == 15
    assert len(report["posts"]) == 2
    posts = next(d for d in result.run.datasets if d["dataset"] == "posts")
    assert posts["returned_count"] == 13 and posts["collected_count"] == 2
    assert not report["is_complete"]


@pytest.mark.parametrize("status", [404, 429])
def test_timeline_no_retry_or_aggregate_fallback(tmp_path, monkeypatch, status):
    monkeypatch.setitem(TIMELINE_MAX_ITEMS, "tweets", 5)
    app, _, calls = _lab(tmp_path, monkeypatch, [
        _ok(_user("12", "jack"), charged=1),
        FakeResponse(status, {"error": {"code": "endpoint_not_found" if status == 404 else "rate_limited"}}),
    ])
    result = app.investigate("jack", limit=2, provider_id="xfetch-api-v1", dataset_limits={"posts": 2})
    assert len(calls) == 2
    assert result.run.posts_collected == 0
    assert result.run.error_code == ("rate_limited" if status == 429 else "not_found")


def test_empty_timeline_cursor_is_not_a_limit_hit(tmp_path, monkeypatch):
    monkeypatch.setitem(TIMELINE_MAX_ITEMS, "tweets/replies", 5)
    app, _, calls = _lab(tmp_path, monkeypatch, [
        _ok(_user("12", "jack"), charged=1), _ok([], charged=1, pagination={"next_token": "opaque"})
    ])
    result = app.investigate("jack", limit=2, provider_id="xfetch-api-v1", dataset_limits={"posts": 2, "replies": 2})
    assert len(calls) == 2
    assert all(d["stop_reason"] == "empty_page_with_cursor" for d in result.run.datasets if d["dataset"] != "profile")
    assert app.report(result.investigation.investigation_id)["coverage"]["pagination_stop"] == "empty_page_with_cursor"


def test_compatible_timeline_server_limit_receipt_and_evidence(tmp_path, monkeypatch):
    provider = XFetchProvider(api_key="offline-compat", base_url="https://api.xfetch.io/v1")
    app = _app(tmp_path, monkeypatch, provider)
    client = TestClient(create_app(app))
    calls = []
    rows = [
        {"id": "31", "text": "أهلاً", "author_id": "12", "created_at": "2026-12-16T12:00:00Z",
         "public_metrics": {"like_count": 15}, "entities": {"mentions": ["alice"]}},
        _tweet("32", "wrong author", author="42"),
        _tweet("33", "no author", author=None),
    ]
    result = httpx.Response(
        200, json={"data": rows, "meta": {"result_count": 3, "next_token": "opaque"}},
        headers={"x-request-id": "req_1", "x-credits-charged": "4", "x-credits-remaining": "77",
                 "x-ignore": "offline-only"},
    )

    def offline_get(self, url, **kwargs):
        calls.append(url)
        if len(calls) == 1:
            return _ok(_user("12", "jack"), charged=1)
        assert len(calls) == 2
        return result

    plan = client.get("/api/v1/preflight", params={"provider_id": "xfetch-api-v1", "username": "jack"}).json()
    assert plan["live_start_possible"] and not calls
    monkeypatch.setattr(httpx.Client, "get", offline_get)
    # Exercise the parser against the injected HTTP stub. conftest still denies sockets.
    monkeypatch.setattr("targetforge_x.providers.xfetch_provider.offline_block_reason", lambda _: None)
    assert plan["collection_plan"]["max_credits_at_published_rates"] == 12
    assert plan["collection_plan"]["max_requests"] == 2
    outcome = client.post("/api/v1/investigations", json={"provider_id": "xfetch-api-v1", "approved_credits": 12, "username": "jack"}).json()
    assert calls == ["https://api.xfetch.io/v1/users/by-username/jack",
                     "https://api.xfetch.io/2/users/12/tweets?max_results=10"]
    iid = outcome["investigation"]["investigation_id"]
    report = app.report(iid)
    assert report["evidence_integrity"]["status"] == "VERIFIED"
    assert report["collection"]["credit_usage"]["total_charged"] == 5
    assert report["collection"]["credit_usage"]["latest_remaining"] == 77
    assert [p["post_id"] for p in report["posts"]] == ["31"]
    assert report["posts"][0]["metrics"]["like_count"] == 15
    data = {d["dataset"]: d for d in report["collection"]["datasets"]}
    assert data["mentions"]["items"][0]["mentioned_username"] == "alice"
    assert data["media"]["status"] == "unavailable"
    assert data["posts"]["error_code"] == "incomplete_page"
    assert all(data[k]["error_code"] == "review_required" for k in ("followers", "following"))
    page = next(r for r in app.repository.list_evidence(iid) if r.page.index == 1)
    assert page.page.cursor_out_sha256 and app.evidence.read_bytes(page) == result.content
    assert page.request_metadata["request_id"] == "req_1" and "x-ignore" not in page.request_metadata
    assert all(check.valid for check in app.verify_evidence(iid))


@pytest.mark.parametrize("limit,budget", [(4, 15), (10, 11), (5, 6)])
def test_compatible_blocks_before_any_request(monkeypatch, limit, budget):
    provider = XFetchProvider(api_key="offline-compat")
    monkeypatch.setattr(provider, "_request", lambda *a, **kw: pytest.fail("Unexpected request"))
    with pytest.raises(ProviderAccessBlocked):
        provider.collect_username("jack", limit=limit, credit_budget=budget)


@pytest.mark.parametrize("params", [None, {}, {"limit": 10}, {"max_results": 11},
                                    {"max_results": 10, "next_token": "extra"}])
def test_compatible_no_unbounded_or_followup_http(monkeypatch, params):
    monkeypatch.setattr(httpx.Client, "get", lambda *a, **kw: pytest.fail("Unexpected request"))
    with pytest.raises(ProviderAccessBlocked):
        XFetchProvider(api_key="offline-compat")._request("/2/users/12/tweets", params=params)


@pytest.mark.parametrize("status,expected", [(429, "rate_limited"), (404, "not_found"), (200, "over_limit")])
def test_compatible_one_attempt_no_fallback(monkeypatch, status, expected):
    provider = XFetchProvider(api_key="offline-compat")
    calls = []

    def offline_get(self, url, **kwargs):
        calls.append(url)
        if len(calls) == 1:
            return _ok(_user("12", "jack"), charged=1)
        return httpx.Response(status, json={"data": [_tweet(str(n), "test") for n in range(1, 7)]},
                              headers={"x-credits-charged": "6", "x-credits-remaining": "40"})

    monkeypatch.setattr(httpx.Client, "get", offline_get)
    # Exercise the parser against the injected HTTP stub. conftest still denies sockets.
    monkeypatch.setattr("targetforge_x.providers.xfetch_provider.offline_block_reason", lambda _: None)
    outcome = provider.collect_username("jack", limit=5)
    assert len(calls) == 2 and calls[-1].endswith("/2/users/12/tweets?max_results=5")
    assert not outcome.posts and outcome.error_code == expected


def test_compatible_verified_id_only_one_request_no_profile_or_cursor(monkeypatch):
    from targetforge_x.models import Account
    from targetforge_x.providers.xfetch_bounded import Budget, NAMES, _timeline

    provider = XFetchProvider(api_key="offline-compat")
    account = Account(account_id="12", username="jack", protected=False, provider=provider.provider_id)
    calls = []

    def offline_get(self, url, **kwargs):
        calls.append(url)
        return httpx.Response(
            200, json={"data": [_tweet("31", "post")], "meta": {"next_token": "opaque"}},
            headers={"x-credits-charged": "2", "x-credits-remaining": "70"},
        )

    monkeypatch.setattr(httpx.Client, "get", offline_get)
    # Exercise the parser against the injected HTTP stub. conftest still denies sockets.
    monkeypatch.setattr("targetforge_x.providers.xfetch_provider.offline_block_reason", lambda _: None)
    pages = []
    budget = Budget(provider, requests=1, credits=11)
    posts, reason = _timeline(budget, account, "tweets", 10, pages, {key: [] for key in NAMES})
    assert calls == ["https://api.xfetch.io/2/users/12/tweets?max_results=10"]
    assert budget.requests == budget.credits == 0
    assert [post.post_id for post in posts] == ["31"] and reason == "next_page"
    assert pages[0].raw.request_metadata["credits_charged"] == 2
