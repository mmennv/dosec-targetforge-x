"""Phase 12 regression tests: repost/quote semantics, graph corrections,
limitations aggregation and credit accounting.

All fixtures are isolated inline payloads matching the xfetch schema; no
network access is performed. The historical-data tests read the retained
investigation (if present) read-only and regenerate reports into temporary
directories.
"""

from __future__ import annotations

import hashlib
import io
import json
import zipfile
from datetime import datetime, timezone

import pytest

from targetforge_x.analysis.corrections import (
    classify_post,
    corrected_interactions,
    credit_meta_from_body,
    extract_repost_origin,
)
from targetforge_x.models import (
    Account,
    InteractionType,
    Mention,
    Post,
)


def make_post(
    text="Hello @friend", *, author_id="12", mentions=("friend",),
    is_retweet=None, is_quote=None, reposted=None, quoted=None, reply=None,
    post_id="100",
) -> Post:
    return Post(
        post_id=post_id,
        author_account_id=author_id,
        author_username="jack" if author_id == "12" else None,
        text=text,
        created_at=datetime(2026, 12, 16, 12, 0, tzinfo=timezone.utc),
        provider="xfetch-api-v1",
        is_retweet=is_retweet,
        is_quote=is_quote,
        reposted_post_id=reposted,
        quoted_post_id=quoted,
        in_reply_to_post_id=reply,
        mentions=[Mention(username=m) for m in mentions],
        source_url=f"https://x.com/jack/status/{post_id}",
        evidence_id="ev_test",
    )


ACCOUNT = Account(
    account_id="12",
    username="jack",
    provider="xfetch-api-v1",
    source_url="https://x.com/jack",
    evidence_id="ev_test",
)


# ---------------------------------------------------------------------------
# 1-6: post classification
# ---------------------------------------------------------------------------
def test_original_post_classification():
    post = make_post("plain text", mentions=())
    result = classify_post(post)
    assert result["kind"] == "original"
    assert result["is_repost"] is False and result["is_quote"] is False


def test_explicit_repost_classification():
    post = make_post("RT @alice: hi", mentions=("alice",), reposted="999", is_retweet=True)
    result = classify_post(post)
    assert result["kind"] == "repost"
    assert result["explicit_repost_id"] is True
    assert result["repost_origin_username"] == "alice"


def test_quote_classification():
    post = make_post("quoting now", mentions=(), is_quote=True, quoted="888")
    result = classify_post(post)
    assert result["kind"] == "quote"
    assert result["explicit_quote_id"] is True
    assert result["is_repost"] is False


def test_reply_classification():
    post = make_post("a reply", mentions=(), reply="777")
    result = classify_post(post)
    assert result["kind"] == "reply"


def test_ambiguous_repost_plus_quote_metadata():
    # A repost whose content quotes another post: both are true and are NOT
    # treated as mutually exclusive.
    post = make_post(
        "RT @alice: see https://t.co/x", mentions=("alice",),
        is_retweet=True, is_quote=True, quoted="888",
    )
    result = classify_post(post)
    assert result["kind"] == "repost_of_quote"
    assert result["is_repost"] is True and result["is_quote"] is True
    assert any("reposted post ID" in note for note in result["attribution_notes"])


def test_retweet_text_without_explicit_repost_metadata():
    # The RT @ prefix is text-level evidence: classified as a repost with the
    # origin handle, but never with an invented origin post ID.
    post = make_post("RT @alice: some thoughts", mentions=("alice",), is_retweet=True)
    result = classify_post(post)
    assert result["kind"] == "repost"
    assert result["explicit_repost_id"] is False
    assert result["repost_origin_username"] == "alice"
    assert result["repost_origin_id_available"] is False


# ---------------------------------------------------------------------------
# 7-9: author separation, mentions in reused content, graph semantics
# ---------------------------------------------------------------------------
def test_timeline_account_versus_original_author():
    # The timeline owner (jack) is the actor; the origin author is separate and
    # only known by handle at text level.
    post = make_post("RT @alice: some thoughts", mentions=("alice",), is_retweet=True)
    assert post.author_account_id == "12"
    assert extract_repost_origin(post) == "alice"
    result = classify_post(post)
    assert result["repost_origin_username"] == "alice"
    # jack is never claimed as the author of the reposted text.
    assert result["kind"] == "repost"


def test_mentions_inside_reused_content():
    post = make_post(
        "RT @alice: thanks @bob for the help", mentions=("alice", "bob"),
        is_retweet=True,
    )
    edges = corrected_interactions([ACCOUNT], [post])
    types = {(e.relationship_type, e.target_entity) for e in edges}
    assert (InteractionType.REPOSTS, "account:x:alice") in types
    assert (InteractionType.MENTIONED_IN_REPOSTED_CONTENT, "account:x:bob") in types
    assert not any(
        e.relationship_type == InteractionType.MENTIONS for e in edges
    )


def test_direct_mentions_stay_mentions_for_original_posts():
    post = make_post("Hello @bob", mentions=("bob",))
    edges = corrected_interactions([ACCOUNT], [post])
    assert any(
        e.relationship_type == InteractionType.MENTIONS and e.target_entity == "account:x:bob"
        for e in edges
    )


def test_placeholder_graph_entities_are_marked():
    post = make_post("RT @alice: hi", mentions=("alice",), is_retweet=True)
    from targetforge_x.analysis.corrections import corrected_graph

    graph = corrected_graph([ACCOUNT], [post], corrected_interactions([ACCOUNT], [post]))
    alice_node = next(n for n in graph["nodes"] if n["id"] == "account:x:alice")
    assert alice_node["placeholder"] is True
    assert alice_node["collected"] is False
    jack_node = next(n for n in graph["nodes"] if n["id"] == "account:x:12")
    assert jack_node["placeholder"] is False
    assert jack_node["collected"] is True


# ---------------------------------------------------------------------------
# 11-12: credit metadata
# ---------------------------------------------------------------------------
def test_credit_meta_extraction_from_retained_body():
    body = json.dumps(
        {"data": {"user": {"id": "12"}}, "meta": {"credits": {"charged": 21, "remaining": 958}}}
    ).encode()
    assert credit_meta_from_body(body) == {"charged": 21, "remaining": 958}


def test_missing_credit_metadata_returns_none():
    assert credit_meta_from_body(b'{"data": []}') is None
    assert credit_meta_from_body(b"not json") is None


# ---------------------------------------------------------------------------
# 10/13: blocked provider does not pollute successful-run limitations,
# and no credentials appear anywhere
# ---------------------------------------------------------------------------
def _xfetch_app(tmp_path, monkeypatch):
    from targetforge_x.application import Application
    from targetforge_x.providers import XFetchProvider

    provider = XFetchProvider(api_key="test-key-abc123", base_url="https://api.xfetch.io/v1", content_source="recent_search")

    def tweet(post_id, text):
        return {
            "id": post_id, "text": text, "author_id": "12",
            "created_at": "2026-12-16T12:00:00.000Z", "lang": "en",
            "conversation_id": post_id, "possibly_sensitive": False,
            "like_count": 1, "retweet_count": 0, "reply_count": 0, "quote_count": 0,
            "bookmark_count": 0, "is_quote_status": False,
            "entities": {"hashtags": [], "urls": [], "mentions": ["bob"]},
        }

    timeline = [
        tweet("200", "Hello @bob"),
        tweet("201", "Second post"),
    ]
    user = {
        "id": "12", "username": "jack", "name": "jack", "description": "bio",
        "created_at": "2006-03-21T20:50:14.000Z", "verified": True, "protected": False,
        "profile_image_url": "https://example.com/a.png",
        "follower_count": 100, "following_count": 2, "tweet_count": 500,
    }

    class FakeResponse:
        def __init__(self, body):
            self.status_code = 200
            self.content = json.dumps(body).encode()
            self.headers = {"content-type": "application/json"}

    from tests.test_xfetch_provider import _serve  # shared fake helper

    responses = [
        FakeResponse(
            {"data": {"user": user, "recent_tweets": timeline},
             "meta": {"request_id": "r1", "credits": {"charged": 21, "remaining": 979}}}
        ),
        FakeResponse(
            {"data": timeline, "meta": {"request_id": "r2", "credits": {"charged": 11, "remaining": 968}}}
        ),
    ]
    provider._request = lambda path, params=None: _serve(provider, path, params, responses)

    app = Application.build(
        data_dir=tmp_path / "data",
        db_path=tmp_path / "db.sqlite3",
        reports_dir=tmp_path / "reports",
        extra_providers=[provider],
    )
    outcome = app.investigate("jack", limit=2, provider_id="xfetch-api-v1")
    assert outcome.investigation.status.value == "FULL_LIVE_SUCCESS"
    return app, outcome


def test_successful_xfetch_report_has_no_blocked_limitations(tmp_path, monkeypatch):
    app, outcome = _xfetch_app(tmp_path, monkeypatch)
    report = app.report(outcome.investigation.investigation_id)
    assert report["report_status"] == "FULL_LIVE_SUCCESS"
    assert not any("LIVE USERNAME COLLECTION: BLOCKED" in str(item) for item in report["limitations"])
    # The inactive fallback provider stays visible in diagnostics only.
    blocked_health = [
        item for item in report["source_attribution"]["provider_health"]
        if item["provider_id"] == "x-live-blocked"
    ]
    assert blocked_health and blocked_health[0]["status"] == "BLOCKED"
    # Honest xfetch warnings remain present.
    joined = " ".join(report["limitations"])
    assert "third-party X-data relay" in joined
    assert "X authorization" in joined or "X-platform authorization" in joined


def test_no_credentials_in_evidence_or_report(tmp_path, monkeypatch):
    app, outcome = _xfetch_app(tmp_path, monkeypatch)
    report = app.report(outcome.investigation.investigation_id)
    dumped = json.dumps(report, ensure_ascii=False)
    assert "test-key-abc123" not in dumped
    evidence = report["evidence"]
    for item in evidence:
        assert "test-key-abc123" not in json.dumps(item)
    # Exports must not leak the key either.
    outputs = app.export(outcome.investigation.investigation_id)
    with zipfile.ZipFile(outputs["csv"]) as archive:
        for name in archive.namelist():
            assert b"test-key-abc123" not in archive.read(name)
    assert "test-key-abc123" not in outputs["json"].read_text()


def test_credit_accounting_persisted_and_reported(tmp_path, monkeypatch):
    app, outcome = _xfetch_app(tmp_path, monkeypatch)
    report = app.report(outcome.investigation.investigation_id)
    usage = report["collection"]["credit_usage"]
    charged = [item for item in usage["requests"] if item["credits_charged"] is not None]
    assert sum(item["credits_charged"] for item in charged) == 32
    assert usage["latest_remaining"] == 968
    # request_metadata carries the explicit figures for new runs.
    evidence = report["evidence"]
    metadata = evidence[0]["request_metadata"]
    assert metadata["credits_charged"] == 21 and metadata["credits_remaining"] == 979
    assert metadata["request_id"] == "r1"


def test_missing_credit_metadata_is_not_invented(tmp_path, monkeypatch):
    from targetforge_x.application import Application
    from targetforge_x.providers import XFetchProvider
    from tests.test_xfetch_provider import _serve

    provider = XFetchProvider(api_key="k", base_url="https://api.xfetch.io/v1", content_source="recent_search")

    def tweet(post_id):
        return {
            "id": post_id, "text": f"post {post_id}", "author_id": "12",
            "created_at": "2026-12-16T12:00:00.000Z", "lang": "en",
            "conversation_id": post_id, "possibly_sensitive": False,
            "like_count": 0, "retweet_count": 0, "reply_count": 0, "quote_count": 0,
            "bookmark_count": 0, "is_quote_status": False,
            "entities": {"hashtags": [], "urls": [], "mentions": []},
        }

    user = {
        "id": "12", "username": "jack", "name": "jack", "description": "bio",
        "created_at": "2006-03-21T20:50:14.000Z", "verified": True, "protected": False,
        "profile_image_url": "https://example.com/a.png",
        "follower_count": 100, "following_count": 2, "tweet_count": 500,
    }

    class FakeResponse:
        def __init__(self, body):
            self.status_code = 200
            self.content = json.dumps(body).encode()
            self.headers = {"content-type": "application/json"}

    # meta.credits absent from every response.
    responses = [
        FakeResponse({"data": {"user": user, "recent_tweets": [tweet("1")]},
                      "meta": {"request_id": "r1"}}),
        FakeResponse({"data": [tweet("1"), tweet("2")], "meta": {"request_id": "r2"}}),
    ]
    provider._request = lambda path, params=None: _serve(provider, path, params, responses)
    app = Application.build(
        data_dir=tmp_path / "data",
        db_path=tmp_path / "db.sqlite3",
        reports_dir=tmp_path / "reports",
        extra_providers=[provider],
    )
    outcome = app.investigate("jack", limit=2, provider_id="xfetch-api-v1")
    assert outcome.investigation.status.value == "FULL_LIVE_SUCCESS"
    report = app.report(outcome.investigation.investigation_id)
    usage = report["collection"]["credit_usage"]
    # No credit figure is invented when metadata is absent.
    assert usage["total_charged"] is None
    assert usage["latest_remaining"] is None
    assert all(item["credits_charged"] is None for item in usage["requests"])
    assert all(item.get("derived_credits") is None for item in report["evidence"])


# ---------------------------------------------------------------------------
# 14-17: historical investigation regeneration (read-only, no network)
# ---------------------------------------------------------------------------
HISTORICAL_DB = "data/targetforge_x.sqlite3"
HISTORICAL_INV = "inv_d8ed12dd86e8"


def _historical_app(tmp_path, monkeypatch):
    from pathlib import Path

    from targetforge_x.application import Application

    monkeypatch.delenv("XFETCH_API_KEY", raising=False)
    db = Path(HISTORICAL_DB)
    if not db.exists():
        pytest.skip("historical investigation data not present locally")
    import shutil

    data = tmp_path / "history"
    shutil.copytree(db.parent / "evidence", data / "evidence")
    snapshot = shutil.copy2(db, data / db.name)
    return Application.build(data_dir=data, db_path=snapshot, reports_dir=tmp_path)


def test_historical_report_regeneration_without_network(tmp_path, monkeypatch):
    app = _historical_app(tmp_path, monkeypatch)
    report = app.report(HISTORICAL_INV)
    assert report["report_status"] == "FULL_LIVE_SUCCESS"
    corrections = report["analysis"]["corrections"]
    assert corrections["applied"] is True
    assert corrections["classification_summary"] == {
        "original": 0, "repost": 5, "quote": 1, "repost_of_quote": 4, "reply": 0,
    }
    edges = report["graph"]["metadata"]["edge_counts"]
    assert edges["reposts"] == 9
    assert edges["mentioned_in_reposted_content"] == 3
    assert "mentions" not in edges
    assert edges["authored"] == 10 and edges["quotes"] == 5
    assert report["graph"]["metadata"]["edge_verification"] == "derived_interpretation"
    activity = report["analysis"]["content"]["activity_summary"]
    assert activity["posts_that_are_reposts"] == 9
    assert activity["posts_that_quote"] == 5
    assert activity["posts_that_are_replies"] == 0
    assert activity["reposts_without_explicit_origin_id"] == 9
    assert not any("BLOCKED" in str(item) for item in report["limitations"])
    usage = report["collection"]["credit_usage"]
    assert usage["total_charged"] == 42
    assert usage["latest_remaining"] == 937


def test_historical_evidence_hashes_stable_and_match(tmp_path, monkeypatch):
    app = _historical_app(tmp_path, monkeypatch)
    evidence = app.repository.list_evidence(HISTORICAL_INV)
    assert len(evidence) == 2
    for record in evidence:
        path = app.evidence.resolve_path(record)
        actual = hashlib.sha256(path.read_bytes()).hexdigest()
        assert actual == record.content_sha256
    report = app.report(HISTORICAL_INV)
    assert report["evidence_integrity"]["status"] == "VERIFIED"
    assert all(item["valid"] for item in report["evidence_integrity"]["checks"])


def test_historical_exports_counts_match(tmp_path, monkeypatch):
    import csv as csv_module

    app = _historical_app(tmp_path, monkeypatch)
    outputs = app.export(HISTORICAL_INV, out_dir=tmp_path)
    # JSON, CSV ZIP and PDF produced.
    assert outputs["json"].exists()
    assert outputs["csv"].exists()
    assert outputs["zip"].exists()
    assert outputs["pdf"].exists()
    json_payload = json.loads(outputs["json"].read_text())
    assert json_payload["analysis"]["corrections"]["applied"] is True
    with zipfile.ZipFile(outputs["csv"]) as archive:
        interactions = list(csv_module.DictReader(
            io.StringIO(archive.read("csv/interactions.csv").decode())))
        # header + 27 corrected edges
        assert len(interactions) == 27
        edges = list(csv_module.DictReader(
            io.StringIO(archive.read("csv/graph_edges.csv").decode())))
        assert len(edges) == 27
        posts_header = archive.read("csv/posts.csv").decode().splitlines()[0]
        assert "post_classification_json" in posts_header
        posts = list(csv_module.DictReader(
            io.StringIO(archive.read("csv/posts.csv").decode())))
        assert len(posts) == 10
        evidence_rows = list(csv_module.DictReader(
            io.StringIO(archive.read("csv/evidence.csv").decode())))
        assert len(evidence_rows) == 2
        assert {int(row["credits_charged"]) for row in evidence_rows} == {21}
        assert int(evidence_rows[-1]["credits_remaining"]) == 937
    # PDF contains corrected counts and no blocked-status contradiction.
    text = _pdf_text(outputs["pdf"])
    assert "reposts: 9" in text
    assert "mentioned_in_reposted_content" in text or "mentioned_in_reposted" in text
    assert "LIVE USERNAME COLLECTION: BLOCKED" not in text


def test_historical_no_fabricated_findings_or_affiliations(tmp_path, monkeypatch):
    app = _historical_app(tmp_path, monkeypatch)
    report = app.report(HISTORICAL_INV)
    assert len(report["findings"]) == 1
    assert report["findings"][0]["classification"] == "OBSERVATION"
    assert report["organizations"] == []
    assert all(
        interaction["relationship_type"]
        in {"authored", "reposts", "quotes", "mentioned_in_reposted_content"}
        for interaction in report["interactions"]
    )


def _pdf_text(path):
    import base64
    import re
    import zlib

    data = path.read_bytes()
    streams = re.findall(rb"stream\r?\n(.*?)endstream", data, re.DOTALL)
    texts = []
    for raw in streams:
        blob = raw[:-len(b"\r\n")] if raw.endswith(b"\r\n") else raw.rstrip(b"\n")
        decoded = None
        if blob.startswith(b"G"):
            try:
                decoded = base64.a85decode(blob, adobe=True)
            except ValueError:
                decoded = None
        if decoded is None:
            try:
                decoded = zlib.decompress(blob)
            except zlib.error:
                continue
        try:
            decoded = zlib.decompress(decoded)
        except zlib.error:
            pass
        if b"Tj" in decoded or b"TJ" in decoded:
            texts.append(decoded)
    joined = b"\n".join(texts).decode("latin-1", errors="replace")
    strings_found = re.findall(r"\(([^()\\]*(?:\\.[^()\\]*)*)\)\s*Tj", joined)
    return " ".join(strings_found)
