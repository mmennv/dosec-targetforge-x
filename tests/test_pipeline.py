"""End-to-end pipeline tests using a test-only fixture provider.

These tests validate the software path. They are not live collection evidence.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from targetforge_x.application import Application
from targetforge_x.graph import edge_has_required_metadata
from targetforge_x.models import InvestigationStatus

from fixtures_provider import FixtureProvider, ProfileOnlyProvider


def _app(tmp_path: Path, provider) -> Application:
    return Application.build(
        data_dir=tmp_path / "data",
        reports_dir=tmp_path / "reports",
        extra_providers=[provider],
    )


def test_full_pipeline_persists_normalizes_graph_and_findings(tmp_path):
    app = _app(tmp_path, FixtureProvider())
    outcome = app.investigate("example_org", limit=10, target_url="https://x.com/example_org", scope="unit test")
    assert outcome.investigation.status == InvestigationStatus.FULL_LIVE_SUCCESS
    assert outcome.run.status.value == "FULL_LIVE_SUCCESS"
    assert outcome.counts == {
        "accounts": 1,
        "posts": 4,
        "media": 2,
        "interactions": 20,
        "organizations": 3,
        "findings": 5,
        "evidence": 2,
    }

    report = app.report(outcome.investigation.investigation_id)
    assert report["schema_version"] == "targetforge.x.integration.v1"
    assert report["report_status"] == "FULL_LIVE_SUCCESS"
    assert report["is_complete"] is True
    assert report["evidence_integrity"]["status"] == "VERIFIED"
    assert report["evidence_integrity"]["verified_count"] == 2

    account = report["primary_account"]
    assert account["account_id"] == "1001"
    assert account["username"] == "example_org"
    assert account["bio"].startswith("Public bio")
    assert account["metrics"]["followers_count"] == 1500
    assert account["verified"] is True
    assert account["evidence_id"].startswith("ev_")
    assert account["source_url"] == "https://x.com/example_org"
    profile_evidence = [item for item in report["evidence"] if item["endpoint"] == "/test/profile"][0]
    assert profile_evidence["source_url"] == "https://fixture.invalid/example_org/profile"

    # Evidence files exist, are hashed, and verification passes.
    evidence_items = report["evidence"]
    assert len(evidence_items) == 2
    for item in evidence_items:
        assert item["content_sha256"] == item["content_sha256"].lower()
        assert len(item["content_sha256"]) == 64
        path = app.evidence.evidence_dir / item["stored_path"]
        assert path.exists()
        assert path.stat().st_size == item["byte_size"]
    verification = app.verify_evidence(outcome.investigation.investigation_id)
    assert len(verification) == 2 and all(item.valid for item in verification)

    # Posts preserve missing fields and derive domains/URLs without inventing data.
    posts = {post["post_id"]: post for post in report["posts"]}
    assert set(posts) == {"9001", "9002", "9003", "9004"}
    assert posts["9002"]["in_reply_to_post_id"] == "8999"
    assert posts["9002"]["quoted_post_id"] == "8998"
    assert posts["9002"]["domains"] == ["t.co"]
    assert posts["9002"]["missing_fields"] == ["bookmark_count"]
    assert posts["9004"]["metrics"] == {}
    assert posts["9004"]["missing_fields"] == ["lang"]
    assert posts["9001"]["media"][0]["media_key"] == "3_9001"
    assert posts["9003"]["media"][0]["media_type"] == "video"
    # Provider-set evidence IDs are replaced by the actual recorded evidence ID.
    posts_evidence = [item for item in evidence_items if item["endpoint"] == "/test/posts"][0]
    assert {post["evidence_id"] for post in posts.values()} == {posts_evidence["evidence_id"]}

    graph = report["graph"]
    metadata = graph["metadata"]
    assert metadata["node_count"] == 21
    assert metadata["edge_count"] == 20
    assert metadata["every_edge_has_evidence"] is True
    assert metadata["edge_evidence_is_distinct_from_affiliation"] is True
    assert set(metadata["node_counts"]) == {"account", "post", "organization", "domain", "url", "media"}
    assert set(metadata["edge_counts"]) == {
        "authored", "mentions", "replies_to", "quotes", "reposts", "links_to",
        "has_media", "declared_organization", "verified_affiliation",
    }
    assert metadata["edge_category_counts"] == {
        "declared_affiliation": 1,
        "observed_interaction": 18,
        "verified_affiliation": 1,
    }
    assert graph["edges"]
    assert all(edge_has_required_metadata(edge) for edge in graph["edges"])
    assert all(edge["evidence_ids"] and edge["source_urls"] for edge in graph["edges"])

    edges_by_type = {}
    for edge in graph["edges"]:
        edges_by_type.setdefault(edge["type"], []).append(edge)
    assert edges_by_type["verified_affiliation"][0]["category"] == "verified_affiliation"
    assert edges_by_type["verified_affiliation"][0]["verification_status"] == "VERIFIED"
    assert edges_by_type["verified_affiliation"][0]["observed_interaction"] is False
    assert edges_by_type["declared_organization"][0]["category"] == "declared_affiliation"
    assert edges_by_type["declared_organization"][0]["verification_status"] == "DECLARED"
    assert all(edge["observed_interaction"] is True for edge in edges_by_type["authored"])
    # Unverified affiliation must not produce a graph edge.
    assert not any("org_unverified" in edge["target"] for edge in graph["edges"])

    nodes = {node["id"]: node for node in graph["nodes"]}
    assert nodes["post:x:8999"]["placeholder"] is True
    assert nodes["post:x:8999"]["observed"] is False
    assert nodes["post:x:9001"]["observed"] is True
    assert nodes["post:x:9001"]["evidence_ids"] == [posts_evidence["evidence_id"]]
    assert nodes["account:x:partner_user"]["placeholder"] is True
    assert nodes["account:x:1001"]["properties"]["verified"] is True

    # Analysis and exposure classifications are explicit and conservative.
    content = report["analysis"]["content"]
    assert content["total_posts"] == 4
    assert content["hashtag_counts"][0] == {"hashtag": "security", "count": 2}
    assert content["activity_summary"]["posts_with_links"] == 3
    assert content["activity_summary"]["posts_that_are_replies"] == 1
    assert content["activity_summary"]["posts_that_quote"] == 1
    assert content["activity_summary"]["posts_that_are_reposts"] == 1
    assert content["metric_summary"]["like_count"] == {
        "posts_with_metric": 3, "sum": 78, "min": 8, "max": 50,
    }
    assert content["media_summary"]["attachments"] == 2
    classes = report["analysis"]["exposure"]["classifications"]
    assert classes == {"OBSERVATION": 4, "POTENTIAL_EXPOSURE": 1, "CONFIRMED_FINDING": 0}
    findings = report["findings"]
    assert len(findings) == 5
    assert all(finding["analyst_review_required"] is True for finding in findings)
    assert all(finding["evidence_ids"] for finding in findings)
    assert all(finding["classification"] in {"OBSERVATION", "POTENTIAL_EXPOSURE", "CONFIRMED_FINDING"} for finding in findings)
    assert not any("score" in finding["title"].casefold() or "ranking" in finding["title"].casefold() for finding in findings)
    external = [finding for finding in findings if finding["classification"] == "POTENTIAL_EXPOSURE"]
    assert len(external) == 1
    assert "t.co" in external[0]["description"]
    assert "external.example" in external[0]["description"]
    assert "not proof" in external[0]["description"].lower()

    # A new run retains its own response occurrences, without duplicating entities.
    second = app.collection.recollect(outcome.investigation.investigation_id)
    assert second.run.status.value == "FULL_LIVE_SUCCESS"
    assert second.counts == {**outcome.counts, "evidence": 4}
    assert second.run.evidence_collected == 2
    with app.repository.transaction() as conn:
        assert conn.execute("SELECT COUNT(*) FROM evidence").fetchone()[0] == 4
        assert conn.execute("SELECT COUNT(DISTINCT run_id) FROM evidence").fetchone()[0] == 2
        assert conn.execute("SELECT COUNT(*) FROM interactions").fetchone()[0] == 20
        assert conn.execute("SELECT COUNT(*) FROM findings").fetchone()[0] == 5


def test_partial_collection_is_not_marked_complete(tmp_path):
    app = _app(tmp_path, ProfileOnlyProvider())
    outcome = app.investigate("example_org", limit=5)
    assert outcome.investigation.status == InvestigationStatus.PARTIAL_LIVE_SUCCESS
    assert outcome.run.status.value == "PARTIAL_LIVE_SUCCESS"
    assert outcome.run.error_code == "partial_collection"
    assert outcome.counts["accounts"] == 1
    assert outcome.counts["posts"] == 0
    report = app.report(outcome.investigation.investigation_id)
    assert report["report_status"] == "PARTIAL_LIVE_SUCCESS"
    assert report["is_complete"] is False
    assert report["posts"] == []
    assert report["graph"]["metadata"]["edge_count"] == 2  # affiliation edges only
    assert any("Only part of the required live dataset" in item for item in report["limitations"])


def test_tampering_with_evidence_breaks_integrity_and_completion(tmp_path):
    app = _app(tmp_path, FixtureProvider())
    outcome = app.investigate("example_org", limit=10)
    inv_id = outcome.investigation.investigation_id
    records = app.repository.list_evidence(inv_id)
    target = app.evidence.resolve_path(records[0])
    target.write_bytes(target.read_bytes() + b"tampered")

    checks = app.verify_evidence(inv_id)
    assert len(checks) == 2
    assert checks[0].valid is False
    assert checks[0].reason == "SHA-256 mismatch"
    assert checks[1].valid is True
    report = app.report(inv_id)
    assert report["evidence_integrity"]["status"] == "FAILED"
    assert report["report_status"] == "EVIDENCE_INTEGRITY_FAILED"
    assert report["coverage"]["latest_target_authored_posts"] is None
    assert report["is_complete"] is False
    assert any("failed SHA-256" in item for item in report["limitations"])


def test_missing_evidence_file_is_detected(tmp_path):
    app = _app(tmp_path, FixtureProvider())
    outcome = app.investigate("example_org", limit=10)
    inv_id = outcome.investigation.investigation_id
    record = app.repository.list_evidence(inv_id)[0]
    app.evidence.resolve_path(record).unlink()
    verification = app.verify_evidence(inv_id)
    assert verification[0].valid is False
    assert "missing" in verification[0].reason.lower()


def test_limit_bounds_posts_from_provider(tmp_path):
    app = _app(tmp_path, FixtureProvider())
    outcome = app.investigate("example_org", limit=2)
    assert outcome.counts["posts"] == 2
    assert outcome.counts["evidence"] == 2
    report = app.report(outcome.investigation.investigation_id)
    assert [post["post_id"] for post in report["posts"]] == ["9001", "9002"]
    assert report["is_complete"] is True


def test_username_route_prefers_one_provider_with_both_capabilities(tmp_path):
    app = Application.build(data_dir=tmp_path / "data", reports_dir=tmp_path / "reports",
                            extra_providers=[ProfileOnlyProvider(), FixtureProvider()])
    result = app.investigate("example_org", limit=2)
    assert result.run.provider == FixtureProvider.provider_id
    assert result.run.posts_collected == 2
    pinned = app.investigate("example_org", provider_id=ProfileOnlyProvider.provider_id)
    assert pinned.run.provider == ProfileOnlyProvider.provider_id and not pinned.run.posts_collected


@pytest.mark.parametrize(("author_id", "handle"), [
    ("other", "example_org"), ("1001", "different"), (None, None), ("other", "different"),
])
def test_outer_author_mismatch_cannot_complete_collection(tmp_path, monkeypatch, author_id, handle):
    from targetforge_x.models import PostReference

    provider = FixtureProvider()
    app = _app(tmp_path, provider)
    first, second = provider.posts()[:2]
    second.author_account_id, second.author_username = author_id, handle
    second.references = [PostReference(kind="quote", post_id=second.quoted_post_id, author_account_id="1001")]
    monkeypatch.setattr(provider, "posts", lambda: [first, second])
    result = app.investigate("example_org", limit=2)
    assert result.investigation.status == InvestigationStatus.PARTIAL_LIVE_SUCCESS
    assert result.run.error_code == "post_author_unconfirmed"
    inv = result.investigation.investigation_id
    report = app.report(inv)
    assert report["validation_context"] == "ISOLATED_SOFTWARE_TEST"
    assert report["evidence_integrity"]["all_valid"] and not report["is_complete"]
    assert report["coverage"]["latest_target_authored_posts"] == 1
    assert report["coverage"]["latest_unconfirmed_author_posts"] == 1

    # Earlier releases could store a completed status. Recheck attribution at read time.
    with app.repository.transaction() as conn:
        conn.execute("UPDATE investigations SET status='FULL_LIVE_SUCCESS' WHERE investigation_id=?", (inv,))
        conn.execute("UPDATE collection_runs SET status='FULL_LIVE_SUCCESS' WHERE investigation_id=?", (inv,))
    assert not app.report(inv)["is_complete"]


def test_stable_id_or_case_insensitive_handle_matches_outer_author(tmp_path, monkeypatch):
    provider = FixtureProvider()
    app = _app(tmp_path, provider)
    first, second = provider.posts()[:2]
    first.author_username = None
    second.author_account_id, second.author_username = None, "Example_ORG"
    monkeypatch.setattr(provider, "posts", lambda: [first, second])
    result = app.investigate("example_org", limit=2)
    report = app.report(result.investigation.investigation_id)
    assert report["is_complete"] and report["coverage"]["latest_target_authored_posts"] == 2
