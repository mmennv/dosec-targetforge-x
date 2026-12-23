"""Offline bounded-pagination policy tests.

Pure evaluation plus integration with the fake twscrape harness. No live X
request is made and no provider is contacted.
"""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from targetforge_x.providers.base import (
    PaginationPolicy,
    evaluate_pagination_policy,
)
from targetforge_x.providers.twscrape_collection import collect


def test_pagination_policy_model_bounds():
    with pytest.raises(ValidationError):
        PaginationPolicy(overall_item_limit=0)
    with pytest.raises(ValidationError):
        PaginationPolicy(max_requests=0)
    with pytest.raises(ValidationError):
        PaginationPolicy(max_pages=0)
    with pytest.raises(ValidationError):
        PaginationPolicy(max_retries=6)
    with pytest.raises(ValidationError):
        PaginationPolicy(max_runtime_seconds=0)
    with pytest.raises(ValidationError):
        PaginationPolicy(deferral_seconds=0)
    policy = PaginationPolicy(
        per_dataset_limits={"posts": 5, "followers": 3},
        overall_item_limit=40,
        max_requests=12,
        max_runtime_seconds=90,
        max_retries=2,
    )
    assert policy.safe_cursors_only is True
    assert policy.incremental_checkpoints is True
    assert policy.deferral_on_429 is True


def test_evaluate_pagination_policy_allowed():
    policy = PaginationPolicy(
        max_requests=10,
        max_pages=5,
        max_runtime_seconds=60,
        overall_item_limit=50,
        per_dataset_limits={"posts": 4},
    )
    result = evaluate_pagination_policy(
        policy,
        requests_used=4,
        pages_fetched=2,
        elapsed_seconds=10.0,
        distinct_items=12,
    )
    assert result["allowed"] is True
    assert result["stop_reason"] is None
    assert result["requests_remaining"] == 6
    assert result["pages_remaining"] == 3
    assert result["items_remaining"] == 38
    assert result["dataset_caps"] == {"posts": 4}


def test_evaluate_pagination_policy_request_budget():
    policy = PaginationPolicy(max_requests=4)
    result = evaluate_pagination_policy(
        policy, requests_used=4, pages_fetched=0, elapsed_seconds=0.0, distinct_items=0
    )
    assert result["allowed"] is False
    assert result["stop_reason"] == "request_budget_exhausted"
    assert result["requests_remaining"] == 0


def test_evaluate_pagination_policy_page_limit():
    policy = PaginationPolicy(max_pages=3)
    result = evaluate_pagination_policy(
        policy, requests_used=1, pages_fetched=3, elapsed_seconds=0.0, distinct_items=1
    )
    assert result["stop_reason"] == "page_limit"
    assert result["pages_remaining"] == 0


def test_evaluate_pagination_policy_runtime_exceeded():
    policy = PaginationPolicy(max_runtime_seconds=30)
    result = evaluate_pagination_policy(
        policy, requests_used=1, pages_fetched=1, elapsed_seconds=31.0, distinct_items=1
    )
    assert result["stop_reason"] == "runtime_exceeded"
    assert result["runtime_remaining_seconds"] == 0.0


def test_evaluate_pagination_policy_item_limit():
    policy = PaginationPolicy(overall_item_limit=10)
    result = evaluate_pagination_policy(
        policy, requests_used=1, pages_fetched=1, elapsed_seconds=1.0, distinct_items=10
    )
    assert result["stop_reason"] == "item_limit"
    assert result["items_remaining"] == 0


def test_evaluate_pagination_policy_optional_bounds_absent():
    policy = PaginationPolicy()
    result = evaluate_pagination_policy(
        policy,
        requests_used=999,
        pages_fetched=5,
        elapsed_seconds=9999.0,
        distinct_items=9999,
    )
    assert result["allowed"] is True
    assert result["requests_remaining"] is None
    assert result["runtime_remaining_seconds"] is None
    assert result["items_remaining"] is None
    assert result["pages_remaining"] == 15


def test_collect_rejects_invalid_policy(tmp_path, monkeypatch):
    from tests.test_twscrape_collection import lab, synthetic

    app, _client, _calls, handle = lab(tmp_path, monkeypatch, synthetic())
    tw = app.router.get("twscrape")
    with pytest.raises(ValueError, match="Invalid pagination policy"):
        collect(tw, handle, 10, 4, policy="not-a-policy")


def test_collect_applies_per_dataset_caps_and_request_budget(tmp_path, monkeypatch):
    from tests.test_twscrape_collection import lab, synthetic

    app, _client, calls, handle = lab(tmp_path, monkeypatch, synthetic())
    tw = app.router.get("twscrape")
    policy = PaginationPolicy(
        per_dataset_limits={"replies": 1, "posts": 1}, max_requests=4
    )
    collection = tw.collect_username(
        handle, 10, max_requests=4, request_key="test-key", policy=policy
    )
    groups = {item.dataset: item for item in collection.datasets}
    # The replies operation was capped at one row (the plain tweet), so the
    # authored reply never entered; only the received reply found via search
    # remains.
    assert groups["replies"].collected_count == 1
    assert all(item["direction"] == "received" for item in groups["replies"].items)
    assert groups["posts"].collected_count == 1
    # Request budget: profile + 3 remaining operations; the later ops stop.
    assert collection.partial is True
    assert collection.stop_reason == "request_budget_exhausted"
    assert calls == ["profile", "tweets", "replies_authored", "at_target"]


def test_collect_without_policy_keeps_default_behavior(tmp_path, monkeypatch):
    from tests.test_twscrape_collection import lab, synthetic

    app, _client, calls, handle = lab(tmp_path, monkeypatch, synthetic())
    tw = app.router.get("twscrape")
    collection = tw.collect_username(handle, 10, max_requests=6, request_key="test-key")
    groups = {item.dataset: item for item in collection.datasets}
    # Without the cap the replies dataset contains the authored reply and the
    # received reply from the same batch.
    assert groups["replies"].collected_count == 2
    assert "profile" in calls


def test_checkpointed_pages_deduplicate_and_stop_on_cursor_cycle(tmp_path, monkeypatch):
    import json
    from tests.test_twscrape_collection import lab, synthetic, TWEET
    from targetforge_x.providers.base import RawResponse

    app, _, calls, handle = lab(tmp_path, monkeypatch, synthetic())
    tw = app.router.get("twscrape")
    tw.policy = PaginationPolicy(pages_per_source=3, max_pages=3, per_dataset_limits={"posts": 5})

    def page(operation, argument, limit, source_url, *, cursor=None):
        assert operation == "user_tweets_raw"
        calls.append((limit, cursor))
        items = [TWEET] if cursor is None else [TWEET, {**TWEET, "rest_id": "73"}]
        body = {"data": {"items": items, "entries": [{"cursorType": "Bottom", "value": "opaque-next-page"}]}}
        return RawResponse(source_url=source_url, endpoint=operation, http_status=200,
                           body=json.dumps(body).encode(), content_type="application/json")

    monkeypatch.setattr(tw, "_fetch_page", page)
    result = app.investigate(handle, limit=10, provider_id="twscrape", idempotency_key="pages-test")
    assert calls == ["profile", (5, None), (4, "opaque-next-page")]
    assert result.run.error_code == "page_limit"
    report = app.report(result.investigation.investigation_id)
    assert len(report["posts"]) == 2
    assert len(report["evidence"]) == 3
    assert report["evidence_integrity"]["status"] == "VERIFIED"
    assert "opaque-next-page" not in json.dumps(report)
    assert next(row for row in report["collection"]["datasets"] if row["dataset"] == "posts")["stop_reason"] == "cursor_cycle"
