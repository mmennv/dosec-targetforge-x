"""Offline tests for full xfetch username collection (seven bounded datasets).

Every response below is an inline fixture; no test calls xfetch or any network.
"""

from __future__ import annotations

from typing import Any

from fastapi.testclient import TestClient

from targetforge_x.application import Application
from targetforge_x.api.app import create_app
from targetforge_x.providers import XFetchProvider
from tests.test_xfetch_provider import FakeResponse, _serve

FULL_LIMITS = {
    "profile": 1,
    "posts": 2,
    "replies": 2,
    "followers": 2,
    "following": 2,
    "mentions": 2,
    "media": 2,
}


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


def _tweet(
    post_id: str, text: str, *, author: str = "12", **extra: Any
) -> dict[str, Any]:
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


def _provider(
    responses: list[FakeResponse], *, key: str = "test-key"
) -> tuple[XFetchProvider, list[tuple[str, Any]]]:
    provider = XFetchProvider(api_key=key, base_url="https://api.xfetch.io/v1", content_source="recent_search")
    calls: list[tuple[str, Any]] = []

    def mocked(path: str, params: Any = None, *args: Any, **kwargs: Any):
        calls.append((path, params))
        return _serve(provider, path, params, responses)

    provider._request = mocked
    return provider, calls


def _app(
    tmp_path, monkeypatch, provider: XFetchProvider, *, max_requests: str = "20"
) -> Application:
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


def _full_responses():
    return [
        _ok(_user("987654321", "jack"), charged=1),
        _ok(
            [
                _tweet(
                    "201",
                    "Hello @bob",
                    author="987654321",
                    media=[{"type": "photo", "url": "https://example.org/a.jpg"}],
                    referenced_tweets=[{"type": "replied_to", "id": "198"}],
                ),
                _tweet("202", "RT @bob: news", author="987654321"),
            ],
            charged=3,
        ),
        _ok(
            [
                _tweet(
                    "301",
                    "reply",
                    author="99",
                    in_reply_to_user_id="987654321",
                    entities={"mentions": ["jack"]},
                    conversation_id="200",
                    referenced_tweets=[{"type": "replied_to", "id": "201"}],
                ),
                _tweet("302", "not a reply", author="77", entities={"mentions": []}),
            ],
            charged=3,
        ),
        _ok([{"id": "41"}, {"id": "42"}], charged=2),
        _ok([_user("42", "f2"), _user("41", "f1")], charged=3),
        _ok([{"id": "51"}], charged=2),
        _ok([_user("51", "g1")], charged=2),
    ]


def _review(monkeypatch):
    from datetime import timedelta
    from targetforge_x.models import utc_now
    from targetforge_x.network import pilot

    def review(scope):
        return pilot.Review(
            reference="offline",
            expires_at=utc_now() + timedelta(hours=1),
            scope_sha256=scope,
            provider_permission=True,
            platform_permission=True,
            public_target_confirmed=True,
            retention_permission=True,
            no_auto_topups=True,
            limit_guaranteed=True,
            maximum_charge=next(costs),
        )

    costs = iter([2, 3, 2, 2])
    monkeypatch.setattr(pilot, "reviewed_policy", review)


def _run(tmp_path, monkeypatch, responses, max_requests="7"):
    provider, calls = _provider(responses)
    app = _app(tmp_path, monkeypatch, provider, max_requests=max_requests)
    result = app.investigate("jack", limit=2, provider_id="xfetch-api-v1", dataset_limits=FULL_LIMITS)
    return app, calls, result, {row["dataset"]: row for row in result.run.datasets}


def test_username_only_full_flow(tmp_path, monkeypatch):
    _review(monkeypatch)
    provider, calls = _provider(_full_responses())
    app = _app(tmp_path, monkeypatch, provider)
    client = TestClient(create_app(app))
    result = client.post("/api/v1/investigations", json={"provider_id": "xfetch-api-v1", "approved_credits": 12, "username": "@jack"})
    assert result.status_code == 201
    body = result.json()
    assert body["run"]["status"] == "FULL_LIVE_SUCCESS", body["run"]
    iid = body["investigation"]["investigation_id"]
    assert calls == [
        ("/users/by-username/jack", None),
        (
            "/search/recent",
            {"query": "from:jack", "sort_order": "recency", "limit": 10},
        ),
        ("/search/recent", {"query": "@jack", "sort_order": "recency", "limit": 10}),
        ("/users/987654321/followers", {"mode": "ids", "limit": 10}),
        ("/users", {"ids": "41,42"}),
        ("/users/987654321/following", {"mode": "ids", "limit": 10}),
        ("/users", {"ids": "51"}),
    ]
    base = f"/api/v1/investigations/{iid}"
    report = client.get(base + "/report").json()
    assert report["is_complete"], report["limitations"]
    assert report["evidence_integrity"]["verified_count"] == 7
    assert report["collection"]["credit_usage"]["total_charged"] == 16
    datasets = {row["dataset"]: row for row in report["collection"]["datasets"]}
    assert list(datasets) == list(FULL_LIMITS)
    assert [d["collected_count"] for d in datasets.values()] == [1, 2, 2, 2, 1, 2, 1]
    assert all(d["status"] == "completed" for d in datasets.values())
    assert [i["username"] for i in datasets["followers"]["items"]] == ["f1", "f2"]
    assert datasets["followers"]["items"][0]["target_id"] == "987654321"
    assert datasets["following"]["items"][0]["source_id"] == "987654321"
    assert [i["direction"] for i in datasets["mentions"]["items"]] == [
        "outgoing",
        "incoming",
    ]
    replies = datasets["replies"]["items"]
    assert [i["direction"] for i in replies] == ["authored", "received"]
    assert (
        replies[1]["in_reply_to_post_id"] == "201"
        and replies[1]["conversation_id"] == "200"
    )
    assert datasets["media"]["items"][0]["post_id"] == "201"
    assert datasets["posts"]["items"][1]["is_repost"]
    assert {p["post_id"] for p in report["posts"]} == {"201", "202"}
    assert report["graph"]["metadata"]["edge_counts"]["has_media"] == 1
    ids = {record["evidence_id"] for record in report["evidence"]}
    for d in datasets.values():
        for item in d["items"]:
            assert item["evidence_ids"] and set(item["evidence_ids"]) <= ids
    assert len(datasets["followers"]["items"][0]["evidence_ids"]) == 2
    graph = client.get(base + "/network").json()["sample_graph"]
    assert graph["metadata"]["edge_counts"] == {
        "follows": 3,
        "mentions": 2,
        "replies_to": 1,
    }
    assert all(set(e["evidence_ids"]) <= ids for e in graph["edges"])
    from targetforge_x.reporting.exporters import build_csv_files

    assert "received" in build_csv_files(report)["datasets.csv"]
    assert all(check.valid for check in app.verify_evidence(iid))
    assert len(calls) == 7
    with app.repository.transaction() as conn:
        conn.execute(
            "UPDATE collection_runs SET datasets_json='[]' WHERE investigation_id=?",
            (iid,),
        )
    assert not all(check.valid for check in app.verify_evidence(iid))
    assert app.report(iid)["report_status"] == "EVIDENCE_INTEGRITY_FAILED"


def test_no_unreviewed_lists_and_no_unrelated_rows(tmp_path, monkeypatch):
    responses = _full_responses()[:3]
    responses[1]._body["data"][1]["author_id"] = "23"
    responses[2]._body["data"][0].pop("in_reply_to_user_id")
    app, calls, result, rows = _run(tmp_path, monkeypatch, responses)
    assert len(calls) == 3
    assert result.run.status.value == "PARTIAL_LIVE_SUCCESS"
    assert rows["posts"]["collected_count"] == 1
    assert rows["replies"]["collected_count"] == 1
    for key in ("followers", "following"):
        assert rows[key]["status"] == "unavailable"
        assert rows[key]["error_code"] == "review_required"
    assert (
        app.report(result.investigation.investigation_id)["evidence_integrity"][
            "status"
        ]
        == "VERIFIED"
    )


def test_cursor_unresolved_ids_and_no_second_page(tmp_path, monkeypatch):
    _review(monkeypatch)
    responses = _full_responses()
    responses[3]._body["meta"]["pagination"] = {"next_token": "opaque"}
    responses[4]._body["data"][0] = _user("999", "wrong")
    app, calls, result, rows = _run(tmp_path, monkeypatch, responses)
    assert len(calls) == 7 and "opaque" not in str(calls)
    assert rows["followers"]["status"] == "partial"
    assert rows["followers"]["items"][1]["username"] is None
    assert "wrong" not in str(rows)
    assert (
        app.report(result.investigation.investigation_id)["evidence_integrity"][
            "status"
        ]
        == "VERIFIED"
    )


def test_rate_limit_stops_all_remaining_datasets_without_retry(tmp_path, monkeypatch):
    error = FakeResponse(429, {"error": {"code": "rate_limited", "message": "stop"}})
    app, calls, result, rows = _run(
        tmp_path, monkeypatch, [_full_responses()[0], error]
    )
    assert len(calls) == 2 and result.run.error_code == "rate_limited"
    assert rows["posts"]["status"] == "rate_limited"
    assert rows["following"]["status"] == "unavailable"
    report = app.report(result.investigation.investigation_id)
    assert (
        not report["is_complete"]
        and report["evidence_integrity"]["status"] == "VERIFIED"
    )


def test_request_budget_skips_unfetched_datasets_honestly(tmp_path, monkeypatch):
    _review(monkeypatch)
    _, calls, result, rows = _run(tmp_path, monkeypatch, _full_responses(), "2")
    assert len(calls) == 2 and result.run.status.value == "PARTIAL_LIVE_SUCCESS"
    assert rows["posts"]["status"] == "completed"
    assert rows["mentions"]["status"] == "partial"
    assert rows["followers"]["error_code"] == "request_budget_exhausted"


def test_empty_datasets_are_recorded_as_empty_not_failed(tmp_path, monkeypatch):
    _, calls, result, rows = _run(
        tmp_path,
        monkeypatch,
        [_full_responses()[0], _ok([], charged=1), _ok([], charged=1)],
    )
    assert len(calls) == 3 and result.run.posts_collected == 0
    assert all(
        rows[k]["status"] == "empty" for k in ("posts", "replies", "mentions", "media")
    )


def test_empty_search_pages_with_cursors_are_not_limit_hits(tmp_path, monkeypatch):
    app, calls, result, rows = _run(
        tmp_path,
        monkeypatch,
        [
            _full_responses()[0],
            _ok([], charged=1, pagination={"next_token": "opaque-out"}),
            _ok([], charged=1, pagination={"next_token": "opaque-in"}),
        ],
    )
    assert len(calls) == 3
    assert [params["query"] for _, params in calls[1:]] == ["from:jack", "@jack"]
    assert all("next_token" not in params for _, params in calls[1:])
    assert result.run.status.value == "PARTIAL_LIVE_SUCCESS"
    assert result.run.error_code == "missing_datasets"
    for key in ("posts", "replies", "mentions", "media"):
        assert rows[key]["status"] == "partial"
        assert rows[key]["collected_count"] == rows[key]["returned_count"] == 0
        assert rows[key]["stop_reason"] == "empty_page_with_cursor"
        assert rows[key]["error_code"] is None
    iid = result.investigation.investigation_id
    report = app.report(iid)
    assert report["evidence_integrity"]["status"] == "VERIFIED"
    assert report["collection"]["credit_usage"]["total_charged"] == 3
    assert report["coverage"]["pagination_stop"] == "empty_page_with_cursor"
    assert sum("Empty search page" in note for note in report["limitations"]) == 2
    pages = [r.page for r in app.repository.list_evidence(iid) if r.page.index]
    assert len(pages) == 2
    assert all(p.stop_reason == "empty_page_with_cursor" and p.available_count == 0 for p in pages)
    assert all(p.cursor_out_sha256 and not p.cursor_in_sha256 for p in pages)
    assert len({p.cursor_out_sha256 for p in pages}) == 2


def test_cursor_does_not_mask_filtered_authors(tmp_path, monkeypatch):
    app, calls, result, rows = _run(
        tmp_path,
        monkeypatch,
        [
            _full_responses()[0],
            _ok([_tweet("801", "other"), _tweet("802", "other")],
                charged=3, pagination={"next_token": "opaque-out"}),
            _ok([], charged=1, pagination={"next_token": "opaque-in"}),
        ],
    )
    assert len(calls) == 3 and result.run.error_code == "incomplete_page"
    assert rows["posts"]["returned_count"] == 2 and rows["posts"]["collected_count"] == 0
    assert rows["mentions"]["stop_reason"] == "incomplete_page"
    report = app.report(result.investigation.investigation_id)
    assert report["coverage"]["pagination_stop"] == "incomplete_page"
    assert sum("Empty search page" in note for note in report["limitations"]) == 1


def test_short_nonempty_page_with_cursor_remains_distinct(tmp_path, monkeypatch):
    app, calls, result, rows = _run(
        tmp_path,
        monkeypatch,
        [
            _full_responses()[0],
            _ok([_tweet("803", "target", author="987654321")],
                charged=2, pagination={"next_token": "opaque-out"}),
            _ok([], charged=1),
        ],
    )
    assert len(calls) == 3 and rows["posts"]["collected_count"] == 1
    assert rows["posts"]["stop_reason"] == "next_page"
    report = app.report(result.investigation.investigation_id)
    assert report["coverage"]["pagination_stop"] == "next_page"
    assert not any("Empty search page" in note for note in report["limitations"])


def test_identity_failure_no_second_call(tmp_path, monkeypatch):
    for uid, handle in [("0", "jack"), ("12", "other")]:
        _, calls, result, rows = _run(
            tmp_path / uid, monkeypatch, [_ok(_user(uid, handle), charged=1)]
        )
        assert len(calls) == 1 and result.run.status.value == "FAILED"
        assert rows["profile"]["status"] == "failed"


def test_oversized_page_and_missing_credit_receipt_stop(tmp_path, monkeypatch):
    responses = _full_responses()
    responses[1]._body["data"].append(_tweet("999", "extra"))
    _, calls, result, rows = _run(tmp_path, monkeypatch, responses)
    assert len(calls) == 2 and rows["posts"]["collected_count"] == 0
    assert result.run.error_code == "over_limit"
    responses = _full_responses()
    del responses[0]._body["meta"]["credits"]
    _, calls, result, rows = _run(tmp_path / "missing", monkeypatch, responses)
    assert len(calls) == 1 and result.run.error_code == "missing_credit_receipt"


def test_budget_and_origin_fail_closed():
    provider, calls = _provider(_full_responses())
    collection = provider.collect_username(
        "jack", limit=2, dataset_limits=FULL_LIMITS, credit_budget=3
    )
    assert len(calls) == 1 and collection.partial
    provider._base_url = "https://example.invalid/v1"
    from targetforge_x.providers.base import ProviderAccessBlocked
    import pytest

    with pytest.raises(ProviderAccessBlocked):
        provider.collect_username("jack", dataset_limits=FULL_LIMITS)
    assert len(calls) == 1


def test_default_collection_remains_profile_and_posts_only():
    provider, calls = _provider(
        [
            _ok({"user": _user("12", "jack"), "recent_tweets": []}, charged=1),
            _ok([_tweet("201", "one"), _tweet("202", "two")]),
        ]
    )
    collection = provider.collect_username("jack", limit=2, max_requests=20)
    assert len(calls) == 2
    assert collection.datasets == []
    assert collection.dataset_limits == {}
    assert len(collection.posts) == 2


def test_api_dataset_limits_pass_through_and_invalid_values_are_rejected(
    tmp_path, monkeypatch
):
    provider, calls = _provider(_full_responses())
    app = _app(tmp_path, monkeypatch, provider)
    _review(monkeypatch)
    client = TestClient(create_app(app))

    invalid = client.post(
        "/api/v1/investigations",
        json={"provider_id": "xfetch-api-v1", "approved_credits": 12, "username": "jack", "limit": 2, "dataset_limits": {"unknown": 2}},
    )
    assert invalid.status_code == 422
    assert calls == []

    zero = client.post(
        "/api/v1/investigations",
        json={"provider_id": "xfetch-api-v1", "approved_credits": 12, "username": "jack", "limit": 2, "dataset_limits": {"posts": 0}},
    )
    assert zero.status_code == 422
    assert calls == []

    created = client.post(
        "/api/v1/investigations",
        json={
            "username": "jack", "provider_id": "xfetch-api-v1",
            "limit": 2,
            "dataset_limits": FULL_LIMITS,
            "idempotency_key": "api-full-1",
        },
    )
    assert created.status_code == 201
    body = created.json()
    assert body["investigation"]["dataset_limits"] == FULL_LIMITS
    assert body["run"]["status"] == "FULL_LIVE_SUCCESS"
    assert [item["dataset"] for item in body["run"]["datasets"]] == list(FULL_LIMITS)
    assert len(calls) == 7


def test_transport_uses_exact_documented_params_and_stops_on_429(tmp_path, monkeypatch):
    import httpx

    key = "test-only-credential-echo-check"
    provider = XFetchProvider(api_key=key, content_source="recent_search")
    app = _app(tmp_path, monkeypatch, provider)
    calls = []

    def get(client, url, **kwargs):
        assert kwargs["headers"] == {"Authorization": f"Bearer {key}"}
        calls.append(httpx.URL(url))
        if len(calls) == 1:
            return httpx.Response(200, json=_full_responses()[0]._body)
        return httpx.Response(
            429,
            headers={"Retry-After": "60"},
            json={"error": {"code": "rate_limited", "message": "wait"}},
        )

    monkeypatch.setattr(httpx.Client, "get", get)
    # Exercise the parser against the injected HTTP stub. conftest still denies sockets.
    monkeypatch.setattr("targetforge_x.providers.xfetch_provider.offline_block_reason", lambda _: None)
    result = app.investigate("jack", limit=2, provider_id="xfetch-api-v1", dataset_limits=FULL_LIMITS)
    assert len(calls) == 2
    assert calls[1].params.multi_items() == [
        ("query", "from:jack"),
        ("limit", "2"),
        ("sort_order", "recency"),
    ]
    report = app.report(result.investigation.investigation_id)
    assert result.run.error_code == "rate_limited"
    assert key not in str(report)
    assert report["evidence_integrity"]["verified_count"] == 2


def test_rates_at_profile_and_no_reuse_after_success(tmp_path, monkeypatch):
    responses = _full_responses()[:3] + [
        FakeResponse(429, {"error": {"code": "rate_limited", "message": "wait"}})
    ]
    app, calls, result, _ = _run(tmp_path, monkeypatch, responses)
    second = app.investigate("jack", limit=2, provider_id="xfetch-api-v1", dataset_limits=FULL_LIMITS)
    assert len(calls) == 4 and result.run.posts_collected == 2
    assert second.run.datasets[0]["status"] == "rate_limited"
    assert (
        second.investigation.investigation_id != result.investigation.investigation_id
    )
    assert not second.run.posts_collected and not second.run.evidence_collected
    assert not app.report(second.investigation.investigation_id)["posts"]


def test_sample_caps_and_sparse_fields(tmp_path, monkeypatch):
    responses = _full_responses()[:3]
    del responses[0]._body["data"]["follower_count"]
    first = responses[1]._body["data"][0]
    first["entities"]["mentions"] = ["bob", "carol", "dave"]
    first["media"] = [
        {"type": "video", "url": f"https://example.org/{i}"} for i in range(4)
    ]
    del first["created_at"]
    app, calls, result, rows = _run(tmp_path, monkeypatch, responses)
    assert len(calls) == 3
    assert rows["profile"]["status"] == "partial"
    assert rows["posts"]["items"][0]["created_at"] is None
    assert rows["media"]["status"] == "partial"
    assert rows["media"]["collected_count"] == 2
    assert len(app.report(result.investigation.investigation_id)["media"]) == 2
    assert {item["direction"] for item in rows["mentions"]["items"]} == {
        "outgoing",
        "incoming",
    }


def test_low_budget_and_no_unbounded_profile_mode(tmp_path, monkeypatch):
    import pytest
    from targetforge_x.providers.base import ProviderAccessBlocked

    provider, calls = _provider([])
    with pytest.raises(ProviderAccessBlocked):
        provider.get_followers("jack", mode="profiles")
    client = TestClient(create_app(_app(tmp_path, monkeypatch, provider)))
    for payload in (
        {"limit": 11},
        {"dataset_limits": {"followers": True}},
        {"dataset_limits": {"media": 11}},
    ):
        assert (
            client.post(
                "/api/v1/investigations", json={"provider_id": "xfetch-api-v1", "approved_credits": 12, "username": "jack", **payload}
            ).status_code
            == 422
        )
    assert calls == []
