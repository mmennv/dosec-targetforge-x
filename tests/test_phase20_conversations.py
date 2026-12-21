"""Phase 20 tests — conversation intelligence: thread summary and graph.

All fixtures are synthetic test records. Integration checks reuse the copied
historical database from the Phase 13 fixture; no production files are read
or modified, and no network traffic is performed.
"""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from tests.test_phase13_dashboard_api import HIST_ID, HistoricalEnv

from targetforge_x.analysis.conversations import analyze_conversations
from targetforge_x.evidence.manager import metadata_digest
from targetforge_x.graph.conversations import build_conversation_graph
from targetforge_x.models import Account, EvidenceRecord, Post

# Register the Phase 13 module as a plugin (imported above first so the whole
# application/provider package graph is initialized before the pre-existing
# evidence.manager <-> providers package cycle can trigger).
pytest_plugins = ("tests.test_phase13_dashboard_api",)


def _evidence(iid: str, eid: str) -> EvidenceRecord:
    record = EvidenceRecord(
        evidence_id=eid,
        investigation_id=iid,
        provider="test-provider",
        source_url="https://fixture.invalid/x",
        endpoint="/x",
        retrieved_at=datetime.now(timezone.utc),
        content_sha256="0" * 64,
        byte_size=1,
        stored_path=f"{eid}.bin",
        representation="original_bytes",
    )
    return record.model_copy(update={"metadata_sha256": metadata_digest(record)})


TARGET = Account(
    provider="test-provider",
    account_id="1601",
    username="target",
    display_name="Target",
    evidence_id="ev_0",
    source_url="https://x.com/target",
)

POSTS = [
    Post(  # root by target
        provider="test-provider", post_id="p1", author_account_id="1601",
        author_username="target", text="root", conversation_id="c1",
        created_at=datetime(2026, 12, 1, tzinfo=timezone.utc), evidence_id="ev_1",
        source_url="https://x.com/target/status/p1",
    ),
    Post(  # reply by target to p1
        provider="test-provider", post_id="p2", author_account_id="1601",
        author_username="target", text="reply by target", conversation_id="c1",
        in_reply_to_post_id="p1",
        created_at=datetime(2026, 12, 2, tzinfo=timezone.utc), evidence_id="ev_1",
        source_url="https://x.com/target/status/p2",
    ),
    Post(  # reply by someone else to p1 (context collected in the same page)
        provider="test-provider", post_id="p3", author_account_id="9999",
        author_username="someone", text="reply by someone", conversation_id="c1",
        in_reply_to_post_id="p1",
        created_at=datetime(2026, 12, 3, tzinfo=timezone.utc), evidence_id="ev_1",
        source_url="https://x.com/someone/status/p3",
    ),
    Post(  # reply whose parent was never collected
        provider="test-provider", post_id="p4", author_account_id="1601",
        author_username="target", text="reply to uncollected parent", conversation_id="c2",
        in_reply_to_post_id="p99",
        created_at=datetime(2026, 12, 4, tzinfo=timezone.utc), evidence_id="ev_1",
        source_url="https://x.com/target/status/p4",
    ),
    Post(  # quote of p1
        provider="test-provider", post_id="p5", author_account_id="1601",
        author_username="target", text="quoting", conversation_id="c1",
        quoted_post_id="p1", is_quote=True,
        created_at=datetime(2026, 12, 5, tzinfo=timezone.utc), evidence_id="ev_1",
        source_url="https://x.com/target/status/p5",
    ),
    Post(  # repost of p2
        provider="test-provider", post_id="p6", author_account_id="9999",
        author_username="someone", text="RT @target: reply by target", conversation_id="c1",
        reposted_post_id="p2", is_retweet=True,
        created_at=datetime(2026, 12, 6, tzinfo=timezone.utc), evidence_id="ev_1",
        source_url="https://x.com/someone/status/p6",
    ),
]


def _verified() -> dict[str, EvidenceRecord]:
    return {
        "ev_0": _evidence("inv_test", "ev_0"),
        "ev_1": _evidence("inv_test", "ev_1"),
    }


def test_thread_summary_attributes_replies_to_their_real_authors():
    summary = analyze_conversations([TARGET], POSTS)
    assert summary["distinct_conversations"] == 2
    assert summary["collected_posts"] == 6
    assert summary["posts_with_reply_parent"] == 3
    assert summary["authored_replies_by_target"] == 2  # p2 and p4
    assert summary["replies_to_target_posts"] == 2  # p2 and p3 reply to p1
    assert summary["missing_parent_count"] == 1
    assert summary["missing_parent_refs"] == [
        {"post_id": "p4", "parent_post_id": "p99", "conversation_id": "c2"}
    ]
    threads = {t["conversation_id"]: t for t in summary["threads"]}
    c1 = threads["c1"]
    assert c1["root_post_id"] == "p1" and c1["root_collected"] is True
    assert c1["post_count"] == 5 and c1["reply_count"] == 2
    assert c1["authored_replies_by_target"] == 1
    assert c1["replies_to_target_posts"] == 2
    participants = {p["author_username"]: p for p in c1["participants"]}
    assert participants["target"]["is_target"] is True
    assert participants["someone"]["is_target"] is False
    c2 = threads["c2"]
    assert c2["root_collected"] is False and c2["root_post_id"] == "p4"
    assert summary["threads_with_uncollected_root"] == 1
    assert "never claimed" in summary["coverage_note"]


def test_empty_conversation_summary_is_honest():
    summary = analyze_conversations([], [])
    assert summary == {
        "distinct_conversations": 0,
        "collected_posts": 0,
        "posts_with_reply_parent": 0,
        "authored_replies_by_target": 0,
        "replies_to_target_posts": 0,
        "threads_with_uncollected_root": 0,
        "missing_parent_refs": [],
        "missing_parent_count": 0,
        "threads": [],
        "coverage_note": summary["coverage_note"],
    }


def test_conversation_graph_nodes_and_edges():
    graph = build_conversation_graph(
        [TARGET], POSTS, investigation_id="inv_test", verified_evidence=_verified()
    )
    metadata = graph["metadata"]
    assert metadata["graph_kind"] == "conversation"
    assert metadata["node_count"] == 9  # 2 accounts + 6 posts + 1 missing parent
    assert metadata["edge_count"] == 11  # 6 authored + 3 replied_to + 2 references
    assert metadata["placeholder_nodes"] == 2  # placeholder author + missing parent
    assert metadata["every_edge_has_evidence"] is True
    assert metadata["edge_counts"]["authored"] == 6
    assert metadata["edge_counts"]["replied_to"] == 3
    assert metadata["edge_counts"]["references"] == 2

    by_id = {node["id"]: node for node in graph["nodes"]}
    assert by_id["post:x:p99"]["placeholder"] is True
    assert "not collected" in by_id["post:x:p99"]["properties"]["note"]
    assert by_id["account:x:1601"]["collected"] is True
    assert by_id["account:x:someone"]["collected"] is False
    assert by_id["account:x:someone"]["placeholder"] is True

    edges = {(e["source"], e["target"], e["type"]): e for e in graph["edges"]}
    assert ("post:x:p2", "post:x:p1", "replied_to") in edges
    assert ("post:x:p4", "post:x:p99", "replied_to") in edges
    assert ("post:x:p5", "post:x:p1", "references") in edges
    assert edges[("post:x:p5", "post:x:p1", "references")]["properties"]["reference_kind"] == "quote"
    assert ("post:x:p6", "post:x:p2", "references") in edges
    authored = edges[("account:x:someone", "post:x:p3", "authored")]
    assert authored["evidence_ids"] == ["ev_1"]
    # The target reply edge is authored by the real recorded author, never inferred.
    assert ("account:x:1601", "post:x:p2", "authored") in edges


def test_conversation_graph_requires_verified_evidence():
    with pytest.raises(ValueError, match="verified investigation evidence"):
        build_conversation_graph([TARGET], POSTS)
    with pytest.raises(ValueError, match="unknown evidence"):
        build_conversation_graph(
            [TARGET], POSTS, investigation_id="inv_test", verified_evidence={}
        )


def test_historical_conversation_bundle_uses_only_collected_rows(historical: HistoricalEnv):
    body = historical.client.get(f"/api/v1/investigations/{HIST_ID}/conversations")
    assert body.status_code == 200
    bundle = body.json()
    assert bundle["report_status"] == "FULL_LIVE_SUCCESS"
    summary = bundle["summary"]
    # jack's 10 collected posts have no stored parent references.
    assert summary["collected_posts"] == 10
    assert summary["posts_with_reply_parent"] == 0
    assert summary["authored_replies_by_target"] == 0
    assert summary["missing_parent_count"] == 0
    assert summary["distinct_conversations"] == 10
    graph = bundle["graph"]
    assert graph["metadata"]["edge_counts"]["authored"] == 10
    # Placeholder nodes exist exactly for quote/repost targets that were not
    # themselves collected — never for anything else.
    posts = historical.client.get(f"/api/v1/investigations/{HIST_ID}/posts").json()["posts"]
    collected = {post["post_id"] for post in posts}
    missing_targets = {
        post.get("quoted_post_id") or post.get("reposted_post_id")
        for post in posts
        if (post.get("quoted_post_id") or post.get("reposted_post_id"))
        and (post.get("quoted_post_id") or post.get("reposted_post_id")) not in collected
    }
    assert graph["metadata"]["placeholder_nodes"] == len(missing_targets)
    assert graph["metadata"]["every_edge_has_evidence"] is True
    assert "never claimed" in graph["metadata"]["coverage_note"]
    assert historical.net_calls == []


def test_historical_black1hp_conversation_bundle(tmp_path, monkeypatch):
    # inv_86836b7c0e75 was created after the @jack snapshot; use the full copy.
    from tests.test_phase13_dashboard_api import _historical_env

    black = "inv_86836b7c0e75"
    env = _historical_env(tmp_path, monkeypatch, through=None)
    body = env.client.get(f"/api/v1/investigations/{black}/conversations")
    assert body.status_code == 200
    bundle = body.json()
    assert bundle["summary"]["collected_posts"] == 10
    assert bundle["summary"]["distinct_conversations"] == 10
    assert bundle["graph"]["metadata"]["edge_counts"]["authored"] == 10
    assert env.net_calls == []


def test_historical_missing_investigation_is_404(historical: HistoricalEnv):
    assert (
        historical.client.get("/api/v1/investigations/inv_missing/conversations").status_code
        == 404
    )
    assert historical.net_calls == []


def test_network_bundles_endpoint_is_read_only_and_honest(historical: HistoricalEnv):
    body = historical.client.get(f"/api/v1/investigations/{HIST_ID}/network")
    assert body.status_code == 200
    bundle = body.json()
    assert bundle["has_snapshots"] is False
    assert bundle["snapshots"] == [] and bundle["comparison"] is None
    assert "BLOCKED" in bundle["live_status"]
    assert historical.net_calls == []


def test_network_preflight_endpoint_returns_blockers_without_collection(
    historical: HistoricalEnv,
):
    response = historical.client.get(
        f"/api/v1/investigations/{HIST_ID}/network/preflight",
        params={"direction": "followers", "limit": 10},
    )
    assert response.status_code == 200
    proposal = response.json()
    assert proposal["direction"] == "followers"
    assert proposal["provider_ready"] is False
    assert proposal["review"]["reference"] is None
    assert proposal["blockers"], "The blocked pilot must report its blockers"
    assert historical.net_calls == []

    assert (
        historical.client.get(
            f"/api/v1/investigations/{HIST_ID}/network/preflight",
            params={"direction": "sideways", "limit": 10},
        ).status_code
        == 422
    )
    assert historical.net_calls == []
