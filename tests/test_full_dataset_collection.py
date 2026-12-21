"""Offline tests for full xfetch username collection (five bounded datasets).

Every response below is an inline fixture; no test calls xfetch or any network.
"""

from __future__ import annotations

from typing import Any

from fastapi.testclient import TestClient

from targetforge_x.application import Application
from targetforge_x.api.app import create_app
from targetforge_x.providers import XFetchProvider
from tests.test_xfetch_provider import FakeResponse, _serve

FULL_LIMITS = {"posts": 2, "replies": 2, "followers": 2, "following": 2, "search": 2}


def _user(user_id: str, username: str) -> dict[str, Any]:
    return {
        "id": user_id,
        "username": username,
        "name": username.title(),
        "description": "Public bio",
        "created_at": "2020-01-01T00:00:00.000Z",
        "verified": False,
        "protected": False,
        "follower_count": 5,
        "following_count": 3,
        "tweet_count": 10,
    }


def _tweet(post_id: str, text: str, *, author: str = "12", **extra: Any) -> dict[str, Any]:
    return {
        "id": post_id,
        "text": text,
        "author_id": author,
        "created_at": "2026-12-16T12:00:00.000Z",
        "lang": "en",
        "conversation_id": post_id,
        "possibly_sensitive": False,
        "like_count": 1,
        "retweet_count": 0,
        "reply_count": 0,
        "quote_count": 0,
        "bookmark_count": 0,
        "view_count": 10,
        "is_quote_status": False,
        "entities": {"hashtags": [], "urls": [], "mentions": ["bob"]},
        **extra,
    }


def _ok(
    data: Any,
    *,
    charged: int = 11,
    remaining: int = 900,
    pagination: dict[str, Any] | None = None,
    **meta: Any,
) -> FakeResponse:
    merged: dict[str, Any] = {
        "request_id": "req",
        "credits": {"charged": charged, "remaining": remaining},
    }
    if pagination is not None:
        merged["pagination"] = pagination
    merged.update(meta)
    return FakeResponse(200, {"data": data, "meta": merged})


def _provider(responses: list[FakeResponse], *, key: str = "test-key") -> tuple[XFetchProvider, list[tuple[str, Any]]]:
    provider = XFetchProvider(api_key=key, base_url="https://api.xfetch.io/v1")
    calls: list[tuple[str, Any]] = []

    def mocked(path: str, params: Any = None, *args: Any, **kwargs: Any):
        calls.append((path, params))
        return _serve(provider, path, params, responses)

    provider._request = mocked
    return provider, calls


def _app(tmp_path, monkeypatch, provider: XFetchProvider, *, max_requests: str = "20") -> Application:
    monkeypatch.delenv("XFETCH_API_KEY", raising=False)
    monkeypatch.setenv("TARGETFORGE_LIVE_COOLDOWN_SECONDS", "0")
    monkeypatch.setenv("TARGETFORGE_MAX_REQUESTS", max_requests)
    monkeypatch.delenv("TARGETFORGE_CREDIT_BUDGET", raising=False)
    return Application.build(
        data_dir=tmp_path / "data",
        db_path=tmp_path / "db.sqlite3",
        reports_dir=tmp_path / "reports",
        extra_providers=[provider],
    )


def _full_responses(target_id: str = "987654321", username: str = "jack") -> list[FakeResponse]:
    return [
        _ok({"user": _user(target_id, username), "recent_tweets": []}, charged=1),
        _ok([_tweet("201", "Hello @bob", author=target_id),
             _tweet("202", "Second post", author=target_id)], remaining=880),
        _ok([_tweet("301", "A reply", author=target_id,
                    referenced_tweets=[{"type": "replied_to", "id": "200"}])], remaining=870),
        _ok([_user("41", "f1"), _user("42", "f2")], remaining=860),
        _ok([_user("51", "g1")], remaining=850),
        _ok([_tweet("401", "someone mentions jack", author="99"), _tweet("402", "jack tweets")], remaining=840),
    ]


def test_full_collection_uses_dynamic_id_persists_evidence_and_reports(tmp_path, monkeypatch):
    provider, calls = _provider(_full_responses("987654321", "jack"))
    app = _app(tmp_path, monkeypatch, provider)
    outcome = app.investigate(
        "jack", limit=2, dataset_limits=dict(FULL_LIMITS), idempotency_key="full-1"
    )

    assert outcome.investigation.status.value == "FULL_LIVE_SUCCESS"
    assert outcome.run.status.value == "FULL_LIVE_SUCCESS"
    assert outcome.counts["accounts"] == 1 and outcome.counts["posts"] == 2
    assert outcome.counts["evidence"] == 6
    assert [item["dataset"] for item in outcome.run.datasets] == [
        "posts", "replies", "followers", "following", "search"
    ]
    assert all(item["status"] == "collected" for item in outcome.run.datasets)
    assert [item["collected_count"] for item in outcome.run.datasets] == [2, 1, 2, 1, 2]

    # The numeric target ID is resolved from the profile and used for every
    # endpoint; no other account ID is hardcoded.
    assert calls[0] == ("/profiles/by-username/jack", None)
    assert [path for path, _ in calls] == [
        "/profiles/by-username/jack",
        "/users/987654321/tweets",
        "/users/987654321/tweets/replies",
        "/users/987654321/followers",
        "/users/987654321/following",
        "/search/recent",
    ]
    assert calls[3][1] == {"mode": "profiles", "limit": 2}
    assert calls[4][1] == {"mode": "profiles", "limit": 2}
    assert calls[5][1] == {"query": "to:jack", "sort_order": "recency", "limit": 2}
    assert all("1601774878125948928" not in str(call) for call in calls)

    report = app.report(outcome.investigation.investigation_id)
    assert report["report_status"] == "FULL_LIVE_SUCCESS"
    assert report["is_complete"] is True
    assert report["evidence_integrity"]["status"] == "VERIFIED"
    assert report["evidence_integrity"]["verified_count"] == 6
    assert report["collection"]["datasets_requested"] == FULL_LIMITS
    assert [item["dataset"] for item in report["collection"]["datasets"]] == [
        "posts", "replies", "followers", "following", "search"
    ]
    assert report["coverage"]["retrieved_pages"] == 6
    assert report["coverage"]["dataset_pages"] == 4
    assert report["coverage"]["pages_with_errors"] == 0
    assert any("recent-only" in item and "historical" in item.lower() for item in report["limitations"])

    # Persisted dataset plan and run summaries survive an application restart.
    reopened = Application.build(
        data_dir=tmp_path / "data",
        db_path=tmp_path / "db.sqlite3",
        reports_dir=tmp_path / "reports",
        extra_providers=[provider],
    )
    stored = reopened.repository.get_investigation(outcome.investigation.investigation_id)
    assert stored.dataset_limits == FULL_LIMITS
    stored_run = reopened.repository.list_collection_runs(outcome.investigation.investigation_id)[-1]
    assert len(stored_run.datasets) == 5
    assert reopened.report(outcome.investigation.investigation_id)["report_status"] == "FULL_LIVE_SUCCESS"


def test_follower_pagination_asks_only_for_remaining_items():
    provider, calls = _provider([
        _ok({"user": _user("77", "jack"), "recent_tweets": []}, charged=1),
        _ok(
            [_user("41", "f1"), _user("42", "f2")],
            pagination={"next_token": "cursor-2"},
        ),
        _ok(
            [_user("43", "f3"), _user("42", "f2")],
            pagination={"next_token": "cursor-3"},
        ),
    ])
    collection = provider.collect_username(
        "jack", limit=3, max_requests=20, dataset_limits={"followers": 3}
    )
    summary = collection.datasets[0]
    assert summary.dataset == "followers" and summary.status == "collected"
    assert summary.collected_count == 3 and summary.stop_reason == "requested_limit"
    assert [item["id"] for item in summary.items] == ["41", "42", "43"]
    assert calls[0][0] == "/profiles/by-username/jack"
    assert calls[1] == ("/users/77/followers", {"mode": "profiles", "limit": 3})
    # The second page requests only the one remaining unique item.
    assert calls[2] == (
        "/users/77/followers",
        {"mode": "profiles", "limit": 1, "next_token": "cursor-2"},
    )


def test_recent_search_uses_three_base_queries_without_historical_chunks(tmp_path, monkeypatch):
    provider, calls = _provider([
        _ok({"user": _user("12", "jack"), "recent_tweets": []}, charged=1),
        _ok([_tweet("201", "post one"), _tweet("202", "post two")]),
        _ok([], remaining=880),  # replies
        _ok([], remaining=870),  # followers
        _ok([], remaining=860),  # following
        _ok([_tweet("401", "to jack", author="99")], remaining=850),
        _ok([_tweet("402", "@jack mention", author="98")], remaining=840),
        _ok([_tweet("403", "from jack")], remaining=830),
    ])
    app = _app(tmp_path, monkeypatch, provider)
    outcome = app.investigate(
        "jack",
        limit=3,
        dataset_limits={"posts": 3, "replies": 3, "followers": 3, "following": 3, "search": 3},
        idempotency_key="search-1",
    )
    assert outcome.run.status.value == "FULL_LIVE_SUCCESS"
    search_calls = [params for path, params in calls if path == "/search/recent"]
    assert [params["query"] for params in search_calls] == ["to:jack", "@jack", "from:jack"]
    assert all(params["sort_order"] == "recency" for params in search_calls)
    assert all("since:" not in params["query"] and "until:" not in params["query"]
               for params in search_calls)
    assert len(search_calls) == 3
    assert calls.index(("/search/recent", search_calls[0])) > calls.index(
        ("/users/12/following", {"mode": "profiles", "limit": 3})
    )
    search = next(item for item in outcome.run.datasets if item["dataset"] == "search")
    assert search["status"] == "collected" and search["collected_count"] == 3
    assert search["mode"] == "recent_only"
    assert search["query"] == "to:jack | @jack | from:jack"
    report = app.report(outcome.investigation.investigation_id)
    assert report["is_complete"] is True
    assert any("historical monthly search chunks are disabled" in item for item in report["limitations"])


def test_rate_limit_stops_all_remaining_datasets_without_retry(tmp_path, monkeypatch):
    provider, calls = _provider([
        _ok({"user": _user("12", "jack"), "recent_tweets": []}, charged=1),
        FakeResponse(429, {"code": "rate_limited", "message": "slow down"}),
    ])
    app = _app(tmp_path, monkeypatch, provider)
    outcome = app.investigate(
        "jack", limit=2, dataset_limits=dict(FULL_LIMITS), idempotency_key="rate-1"
    )
    assert len(calls) == 2  # profile + one rate-limited request; no retry, no other dataset
    assert outcome.investigation.status.value == "PARTIAL_LIVE_SUCCESS"
    assert outcome.run.status.value == "PARTIAL_LIVE_SUCCESS"
    assert outcome.run.error_code == "rate_limited"
    statuses = {item["dataset"]: item for item in outcome.run.datasets}
    assert statuses["posts"]["status"] == "failed"
    assert statuses["posts"]["error_code"] == "rate_limited"
    for name in ("replies", "followers", "following", "search"):
        assert statuses[name]["status"] == "skipped"
        assert statuses[name]["error_code"] == "rate_limited"
        assert statuses[name]["collected_count"] == 0
    report = app.report(outcome.investigation.investigation_id)
    assert report["report_status"] == "PARTIAL_LIVE_SUCCESS"
    assert report["is_complete"] is False
    assert report["evidence_integrity"]["status"] == "VERIFIED"
    assert any("rate_limited" in item for item in report["limitations"])
    assert outcome.counts["posts"] == 0


def test_request_budget_skips_unfetched_datasets_honestly(tmp_path, monkeypatch):
    provider, calls = _provider([
        _ok({"user": _user("12", "jack"), "recent_tweets": []}, charged=1),
        _ok([_tweet("201", "one"), _tweet("202", "two")]),
    ])
    app = _app(tmp_path, monkeypatch, provider, max_requests="2")
    outcome = app.investigate(
        "jack", limit=2, dataset_limits=dict(FULL_LIMITS), idempotency_key="budget-1"
    )
    assert len(calls) == 2
    assert outcome.investigation.status.value == "PARTIAL_LIVE_SUCCESS"
    statuses = {item["dataset"]: item for item in outcome.run.datasets}
    assert statuses["posts"]["status"] == "collected"
    for name in ("replies", "followers", "following", "search"):
        assert statuses[name]["status"] == "skipped"
        assert statuses[name]["error_code"] == "request_budget_exhausted"
        assert statuses[name]["error_message"]
    report = app.report(outcome.investigation.investigation_id)
    assert report["report_status"] == "PARTIAL_LIVE_SUCCESS"
    assert report["is_complete"] is False
    assert report["coverage"]["retrieved_pages"] == 2
    assert any("request limit of 2" in item.lower() for item in report["limitations"])


def test_empty_datasets_are_recorded_as_empty_not_failed(tmp_path, monkeypatch):
    provider, calls = _provider([
        _ok({"user": _user("12", "jack"), "recent_tweets": []}, charged=1),
        _ok([_tweet("201", "one"), _tweet("202", "two")], remaining=880),
        _ok([], remaining=870),
        _ok([], remaining=860),
        _ok([], remaining=850),
        _ok([], remaining=840),
        _ok([], remaining=830),
        _ok([], remaining=820),
    ])
    app = _app(tmp_path, monkeypatch, provider)
    outcome = app.investigate(
        "jack", limit=2, dataset_limits=dict(FULL_LIMITS), idempotency_key="empty-1"
    )
    assert len(calls) == 8  # profile, posts, replies, followers, following, 3 base searches
    assert outcome.run.status.value == "FULL_LIVE_SUCCESS"
    statuses = {item["dataset"]: item for item in outcome.run.datasets}
    assert statuses["posts"]["status"] == "collected"
    for name in ("replies", "followers", "following", "search"):
        assert statuses[name]["status"] == "empty"
        assert statuses[name]["collected_count"] == 0
        assert statuses[name]["stop_reason"] == "exhausted"
    report = app.report(outcome.investigation.investigation_id)
    assert report["report_status"] == "FULL_LIVE_SUCCESS"
    assert report["is_complete"] is True
    assert report["evidence_integrity"]["status"] == "VERIFIED"
    assert report["coverage"]["retrieved_pages"] == 8


def test_default_collection_remains_profile_and_posts_only():
    provider, calls = _provider([
        _ok({"user": _user("12", "jack"), "recent_tweets": []}, charged=1),
        _ok([_tweet("201", "one"), _tweet("202", "two")]),
    ])
    collection = provider.collect_username("jack", limit=2, max_requests=20)
    assert len(calls) == 2
    assert collection.datasets == []
    assert collection.dataset_limits == {}
    assert len(collection.posts) == 2


def test_api_dataset_limits_pass_through_and_invalid_values_are_rejected(tmp_path, monkeypatch):
    provider, calls = _provider(_full_responses())
    app = _app(tmp_path, monkeypatch, provider)
    client = TestClient(create_app(app))

    invalid = client.post(
        "/api/v1/investigations",
        json={"username": "jack", "limit": 2, "dataset_limits": {"unknown": 2}},
    )
    assert invalid.status_code == 422
    assert calls == []

    zero = client.post(
        "/api/v1/investigations",
        json={"username": "jack", "limit": 2, "dataset_limits": {"posts": 0}},
    )
    assert zero.status_code == 422
    assert calls == []

    created = client.post(
        "/api/v1/investigations",
        json={
            "username": "jack",
            "limit": 2,
            "dataset_limits": FULL_LIMITS,
            "idempotency_key": "api-full-1",
        },
    )
    assert created.status_code == 201
    body = created.json()
    assert body["investigation"]["dataset_limits"] == FULL_LIMITS
    assert body["run"]["status"] == "FULL_LIVE_SUCCESS"
    assert [item["dataset"] for item in body["run"]["datasets"]] == [
        "posts", "replies", "followers", "following", "search"
    ]
    assert len(calls) == 6
