"""Isolated regression checks only. No network traffic or demonstration data."""

import csv
import io
import json
import zipfile
from dataclasses import replace
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from fixtures_provider import FixtureProvider
from targetforge_x.api.app import create_app
from targetforge_x.application import Application
from targetforge_x.evidence import EvidenceIntegrityError
from targetforge_x.graph import build_graph
from targetforge_x.models.entities import PageTrace
from targetforge_x.providers.base import PostsFetch, ProviderRateLimited, RawResponse
from targetforge_x.providers.scweet_adapter import SCWEET_ROWS, ScweetPayloadAdapter
from targetforge_x.reporting.builder import continuous_pages


@pytest.fixture
def isolated(tmp_path):
    provider = FixtureProvider()
    app = Application.build(data_dir=tmp_path / "data", reports_dir=tmp_path / "reports",
                            extra_providers=[provider])
    return app, provider


def pages(provider, monkeypatch, steps):
    """Use only pytest's temporary directories and the existing test-only provider."""
    iterator = iter(steps)

    def fetch(username, limit, cursor):
        step = next(iterator)
        if isinstance(step, Exception):
            raise step
        expected, token, posts = step
        assert cursor == expected
        raw = replace(provider.raw_posts, fetched_at=provider.raw_posts.fetched_at +
                      timedelta(minutes=1 if expected else 0))
        return PostsFetch(raw=raw, posts=posts, next_cursor=token, partial=bool(token))

    monkeypatch.setattr(provider, "get_posts", fetch)


def test_overlap_reconciles_edges_and_export_metadata(isolated, monkeypatch):
    app, provider = isolated
    a, b, c, _ = provider.posts()
    repeated = a.model_copy(update={"mentions": []})
    pages(provider, monkeypatch, [(None, "next", [a, b]), ("next", None, [repeated, c])])
    outcome = app.investigate("example_org", limit=3)
    inv = outcome.investigation.investigation_id
    report = app.report(inv)
    assert report["validation_context"] == "ISOLATED_SOFTWARE_TEST"
    assert report["evidence_integrity"]["all_valid"]
    assert report["coverage"]["post_occurrences"] == 4
    assert report["coverage"]["available_distinct_posts"] == 3
    _, first, second = report["evidence"]
    assert first["content_sha256"] == second["content_sha256"]
    assert first["evidence_id"] != second["evidence_id"]
    assert first["page"]["cursor_out_sha256"] == second["page"]["cursor_in_sha256"]
    edges = {e["type"]: e for e in report["graph"]["edges"]
             if e["properties"]["source_post_id"] == a.post_id}
    refs = [first["evidence_id"], second["evidence_id"]]
    assert edges["authored"]["evidence_ids"] == refs
    assert edges["mentions"]["evidence_ids"] == refs[:1]
    assert edges["authored"]["retrieved_at"] == provider.raw_posts.fetched_at.isoformat()
    assert edges["authored"]["published_at"] == a.created_at.isoformat()
    assert len(edges["authored"]["properties"]["supporting_responses"]) == 2
    outputs = app.export(inv)
    assert outputs["pdf"].read_bytes().startswith(b"%PDF")
    with zipfile.ZipFile(outputs["zip"]) as bundle:
        manifests = json.loads(bundle.read("manifest.json"))["evidence"]
        for m, r in zip(manifests, report["evidence"], strict=True):
            assert m["page_id"] == f"{r['page']['run_id']}:{r['page']['index']}"
            assert m["metadata_sha256"] == r["metadata_sha256"]
        rows = list(csv.DictReader(io.StringIO(bundle.read("csv/posts.csv").decode())))
        row = next(r for r in rows if r["post_id"] == a.post_id)
        assert json.loads(row["observed_in_json"]) == refs
        provenance = json.loads(row["source_response_json"])
        assert provenance["evidence_id"] == first["evidence_id"]
        assert provenance["page_index"] == 1 and provenance["sha256"] == first["content_sha256"]
        evidence = list(csv.DictReader(io.StringIO(bundle.read("csv/evidence.csv").decode())))
        assert json.loads(evidence[2]["page_json"]) == second["page"]
    with zipfile.ZipFile(outputs["csv"]) as tables:
        header = tables.read("csv/posts.csv").decode().splitlines()[0]
        assert header.endswith("observed_in_json,post_classification_json")


@pytest.mark.parametrize("kind", ["cycle", "timeout", "rate_limit"])
def test_partial_sequence_preserves_only_received_responses(isolated, monkeypatch, kind):
    app, provider = isolated
    a, b, *_ = provider.posts()
    steps = [(None, "a", [a]), ("a", "b", [b])]
    if kind == "cycle":
        steps.append(("b", "a", []))
        error = "cursor_cycle"
    elif kind == "rate_limit":
        exc = ProviderRateLimited()
        exc.response = replace(provider.raw_posts, http_status=429, body=b"")
        steps.append(exc)
        error = "rate_limited"
    else:
        steps.append(TimeoutError())
        error = "transport_error"
    pages(provider, monkeypatch, steps)
    outcome = app.investigate("example_org", limit=4)
    report = app.report(outcome.investigation.investigation_id)
    assert report["evidence_integrity"]["all_valid"] and not report["is_complete"]
    coverage = report["coverage"]
    assert coverage["partial"] and coverage["latest_error"] == error
    assert coverage["retrieved_pages"] == (3 if kind == "timeout" else 4)
    assert coverage["available_distinct_posts"] == 2
    assert coverage["pages_with_errors"] == (0 if kind == "timeout" else 1)
    if kind == "rate_limit":
        assert report["evidence"][-1]["http_status"] == 429
        assert not report["evidence"][-1]["entity_refs"]


@pytest.mark.parametrize("change", ["author", "published"])
def test_contradictory_post_does_not_corroborate(isolated, monkeypatch, change):
    app, provider = isolated
    a, b, *_ = provider.posts()
    update = ({"author_account_id": "other"} if change == "author" else
              {"created_at": a.created_at + timedelta(days=1)})
    pages(provider, monkeypatch, [(None, "next", [a]), ("next", None, [a.model_copy(update=update), b])])
    report = app.report(app.investigate("example_org").investigation.investigation_id)
    assert report["coverage"]["partial"]
    assert report["evidence_integrity"]["all_valid"]
    item = next(p for p in report["posts"] if p["post_id"] == a.post_id)
    assert item["observed_in"] == [item["evidence_id"]]
    assert all(len(e["evidence_ids"]) == 1 for e in report["interactions"])


def test_cross_investigation_writes_are_rejected(isolated):
    app, _ = isolated
    repo = app.repository
    inv, other = [app.investigate("example_org").investigation.investigation_id for _ in range(2)]
    post = repo.list_posts(inv)[0]
    media = next(p for p in repo.list_posts(inv) if p.media)
    for write, item in [
        (repo.save_post, post), (repo.save_account, repo.list_accounts(inv)[0]),
        (repo.save_organization, repo.list_organizations(inv)[0]),
        (repo.save_interaction, repo.list_interactions(inv)[0]),
        (repo.replace_findings, repo.list_findings(inv)),
    ]:
        with pytest.raises(ValueError):
            write(other, item)
    with pytest.raises(ValueError):
        repo.save_media(other, media.post_id, media.media[0])
    assert app.report(other)["evidence_integrity"]["all_valid"]


def test_edge_retrieval_time_and_api_integrity(isolated):
    app, _ = isolated
    inv = app.investigate("example_org").investigation.investigation_id
    repo = app.repository
    edge = next(e for e in repo.list_interactions(inv) if e.source_post_id)
    edge.retrieved_at += timedelta(hours=1)
    evidence = {r.evidence_id: r for r in repo.list_evidence(inv)}
    with pytest.raises(ValueError):
        build_graph([], [], [edge], [], investigation_id=inv, verified_evidence=evidence)
    with pytest.raises(ValueError):
        repo.save_interaction(inv, edge)
    with repo.transaction() as conn:
        conn.execute("UPDATE interactions SET retrieved_at=? WHERE investigation_id=?",
                     (edge.retrieved_at.isoformat(), inv))
    assert app.report(inv)["coverage"]["derived_results_withheld"]
    with TestClient(create_app(app)) as client:
        verify = client.post(f"/api/v1/investigations/{inv}/evidence/verify").json()
        assert verify["status"] == "FAILED" and not verify["references_valid"]
    with pytest.raises(EvidenceIntegrityError):
        app.export(inv, formats=["zip"])


def test_normalized_data_change_with_intact_raw_bytes(isolated):
    app, _ = isolated
    inv = app.investigate("example_org").investigation.investigation_id
    initial = app.report(inv)
    assert initial["coverage"]["pages_with_normalized_hashes"] == len(initial["evidence"]) > 0
    assert initial["evidence_integrity"]["all_valid"]
    with app.repository.transaction() as conn:
        conn.execute("UPDATE posts SET text=text || '!' WHERE investigation_id=?", (inv,))
    result = app.report(inv)
    assert result["evidence_integrity"]["status"] == "FAILED"
    assert result["coverage"]["derived_results_withheld"]
    assert not result["graph"]["edges"] and not result["findings"]
    with pytest.raises(EvidenceIntegrityError):
        app.export(inv, formats=["zip"])


def test_cycle_cannot_be_reported_as_exhausted():
    group = [PageTrace(run_id="r", index=0),
             PageTrace(run_id="r", index=1, cursor_out_sha256="a"),
             PageTrace(run_id="r", index=2, cursor_in_sha256="a", cursor_out_sha256="b"),
             PageTrace(run_id="r", index=3, cursor_in_sha256="b", cursor_out_sha256="a",
                       stop_reason="exhausted")]
    assert not continuous_pages(group)
    group[-1].stop_reason = "cursor_cycle"
    assert continuous_pages(group)


def test_parsed_row_duplicates_are_removed_before_limit():
    data = [{"raw": {"rest_id": key}} for key in ("1", "1", "2")]
    raw = RawResponse("", "parser-unit-check", json.dumps(data).encode(),
                      representation="parsed_serialization", serialization=SCWEET_ROWS)
    page = ScweetPayloadAdapter().normalize_page(raw, provider="test", limit=2)
    assert [p.post_id for p in page.posts] == ["1", "2"]
    assert all(p.published_at is None for p in page.posts)



@pytest.mark.parametrize("value", ["{", "[]", '{"post_ids":"invalid"}', '{"index":42}'])
def test_corrupt_page_metadata_fails_closed(isolated, value):
    app, _ = isolated
    inv = app.investigate("example_org").investigation.investigation_id
    with app.repository.transaction() as conn:
        conn.execute("UPDATE evidence SET page_json=? WHERE investigation_id=? AND page_index=1",
                     (value, inv))
    report = app.report(inv)
    assert report["evidence_integrity"]["status"] == "FAILED"
    assert not report["graph"]["edges"] and not report["findings"]
    assert not report["is_complete"]
    with pytest.raises(EvidenceIntegrityError):
        app.export(inv, formats=["zip"])


def test_missing_previous_run_evidence_is_detected(isolated):
    app, _ = isolated
    first = app.investigate("example_org")
    inv = first.investigation.investigation_id
    app.collection.recollect(inv)
    assert app.report(inv)["evidence_integrity"]["all_valid"]
    with app.repository.transaction() as conn:
        conn.execute("DELETE FROM evidence WHERE run_id=?", (first.run.run_id,))
    assert app.report(inv)["evidence_integrity"]["status"] == "FAILED"


def test_incomplete_timeline_cannot_look_exhausted():
    from targetforge_x.providers.scweet_compat import extract_profile_tweets

    entries = [{"entryId": "tweet-1", "content": {"itemContent": {}}}]
    timeline = {"timeline": {"instructions": [{"entries": entries}]}}
    page = extract_profile_tweets({"data": {"user": {"result": {"timeline_v2": timeline}}}})
    assert page.incomplete and not page.records and not page.cursor


def test_parsed_bytes_never_upgrade_to_original(isolated):
    app, provider = isolated
    provider.raw_posts = replace(provider.raw_posts, representation="parsed_serialization",
                                 serialization="utf-8 JSON")
    inv = app.investigate("example_org").investigation.investigation_id
    result = app.report(inv)
    assert result["coverage"]["partial"] and not result["is_complete"]
    assert result["evidence_integrity"]["all_valid"]
    assert result["evidence"][-1]["verification_status"] == "UNVERIFIED"
    with zipfile.ZipFile(app.export(inv, formats=["zip"])["zip"]) as bundle:
        entry = json.loads(bundle.read("manifest.json"))["evidence"][-1]
        assert entry["representation"] == "parsed_serialization"
        assert entry["serialization"] == "utf-8 JSON"
        assert bundle.read(entry["zip_path"]) == provider.raw_posts.body


def _nested_post():
    from targetforge_x.providers.scweet_compat import parse_tweet_result

    # Two reference hops, a deeper branch and an ancestor ID repeated on another branch.
    quoted = {"rest_id": "3", "legacy": {"user_id_str": "30", "quoted_status_id_str": "4",
                                         "created_at": "2025-01-02T04:00:00+02:00"}}
    original = {"rest_id": "2", "legacy": {"user_id_str": "20", "in_reply_to_status_id_str": "5",
                "retweeted_status_id_str": "1"}, "quoted_status_result": {"result": {"tweet": quoted}}}
    node = {"rest_id": "1", "legacy": {"user_id_str": "10",
            "retweeted_status_result": {"result": original}}}
    return ScweetPayloadAdapter().post_from_tweet(parse_tweet_result(node), provider="unit")


def test_nested_reference_scope_and_timestamps(isolated, monkeypatch):
    from targetforge_x.models import Mention

    app, provider = isolated
    account = provider.account()
    account.profile_entities.bio_mentions = [Mention(user_id="50")]
    monkeypatch.setattr(provider, "account", lambda: account)
    pages(provider, monkeypatch, [(None, None, [_nested_post()])])
    inv = app.investigate("example_org").investigation.investigation_id
    with TestClient(create_app(app)) as client:
        report = client.get(f"/api/v1/investigations/{inv}/report").json()
    assert report["validation_context"] == "ISOLATED_SOFTWARE_TEST"
    assert report["evidence_integrity"]["all_valid"]
    p, = report["posts"]
    assert p["author_account_id"] == "10" and p["published_at"] is None and p["retrieved_at"]
    assert p["quoted_post_id"] is p["in_reply_to_post_id"] is None
    refs = {r["kind"]: r for r in p["references"]}
    assert set(refs) == {"quote", "repost", "reply"}
    assert [(r["post_id"], r["via_post_id"]) for r in p["references"]] == [
        ("2", None), ("5", "2"), ("3", "2"),
    ]
    assert refs["repost"]["author_account_id"] == "20" and refs["repost"]["published_at"] is None
    assert refs["quote"]["author_account_id"] == "30"
    assert refs["quote"]["published_at"] == "2025-01-02T02:00:00Z"
    activity = report["analysis"]["content"]["activity_summary"]
    assert activity["posts_that_are_reposts"] == 1
    assert activity["posts_that_quote"] == activity["posts_that_are_replies"] == 0
    assert activity["earliest_post_at"] is activity["latest_post_at"] is None
    node = next(n for n in report["graph"]["nodes"] if n["id"] == "post:x:1")
    assert node["properties"]["references"] == p["references"]
    edges = report["graph"]["edges"]
    assert not any(e["type"] in {"quotes", "replies_to"} for e in edges)
    authored, = (e for e in edges if e["type"] == "authored")
    assert authored["source"] == "account:x:10" and authored["published_at"] is None
    bio, = (e for e in edges if e["target"] == "account:x:50")
    assert bio["type"] == "mentions" and bio["observed_interaction"] and not bio["verified_affiliation"]
    assert bio["evidence_ids"] == [report["primary_account"]["evidence_id"]]
    assert bio["observed_at"] is bio["published_at"] is None and bio["retrieved_at"]
    with zipfile.ZipFile(app.export(inv)["zip"]) as bundle:
        row, = csv.DictReader(io.StringIO(bundle.read("csv/posts.csv").decode()))
        assert json.loads(row["references_json"]) == p["references"]


def test_circular_source_never_links_post_to_itself():
    from targetforge_x.providers.scweet_compat import parse_tweet_result

    node = {"rest_id": "1", "legacy": {"in_reply_to_status_id_str": "1"}}
    node["quoted_status_result"] = {"result": node}
    p = ScweetPayloadAdapter().post_from_tweet(parse_tweet_result(node), provider="unit")
    assert not p.references and p.quoted_post_id is p.in_reply_to_post_id is None


def test_reference_digest_compatible_with_phase6():
    from targetforge_x.evidence.hashing import canonical_json_bytes, normalized_digest, sha256_bytes
    from targetforge_x.models import Post, PostReference

    p = Post(post_id="1", provider="unit", references=[PostReference(post_id="2", kind="quote")])
    previous = p.model_dump(mode="json")
    previous["references"][0].pop("via_post_id", None)
    assert normalized_digest(p) == sha256_bytes(canonical_json_bytes(previous))


@pytest.mark.parametrize("value", ['[{"kind":"quote","post_id":"42"}]', "{", '[{"kind":"invalid"}]'])
def test_normalized_verification_agrees_across_interfaces(isolated, value, capsys):
    from targetforge_x import cli

    app, _ = isolated
    inv = app.investigate("example_org").investigation.investigation_id
    with app.repository.transaction() as conn:
        conn.execute("UPDATE posts SET references_json=? WHERE investigation_id=?", (value, inv))
    checks = app.verify_evidence(inv)
    assert not checks[1].valid and checks[1].normalized_valid is False
    assert checks[1].actual_sha256 == checks[1].expected_sha256
    with TestClient(create_app(app)) as client:
        response = client.post(f"/api/v1/investigations/{inv}/evidence/verify")
        assert response.status_code == 200 and response.json()["status"] == "FAILED"
        assert response.json()["checks"][1]["normalized_valid"] is False
    rc = cli.main(["verify-evidence", "--investigation-id", inv, "--data-dir", str(app.settings.data_dir),
                   "--reports-dir", str(app.settings.reports_dir), "--json"])
    assert rc == 1 and json.loads(capsys.readouterr().out)["status"] == "FAILED"
    assert not app.report(inv)["graph"]["edges"]


def test_unrelated_url_and_deleted_edge_invalidate_graph(isolated):
    app, _ = isolated
    inv = app.investigate("example_org").investigation.investigation_id
    edge = next(e for e in app.repository.list_interactions(inv) if e.source_post_id)
    with app.repository.transaction() as conn:
        conn.execute("UPDATE interactions SET source_urls_json=? WHERE interaction_id=?",
                     ('["https://unrelated.invalid"]', edge.interaction_id))
    assert app.report(inv)["evidence_integrity"]["status"] == "FAILED"
    with app.repository.transaction() as conn:
        conn.execute("DELETE FROM interactions WHERE interaction_id=?", (edge.interaction_id,))
    assert app.report(inv)["evidence_integrity"]["status"] == "FAILED"


def test_removing_only_corroborating_page_invalidates_graph(isolated, monkeypatch):
    app, provider = isolated
    a, b, c, _ = provider.posts()
    pages(provider, monkeypatch, [(None, "next", [a, b]), ("next", None, [a, c])])
    inv = app.investigate("example_org", limit=3).investigation.investigation_id
    assert app.report(inv)["evidence_integrity"]["all_valid"]
    edge = next(e for e in app.repository.list_interactions(inv) if len(e.evidence_ids) == 2)
    with app.repository.transaction() as conn:
        conn.execute("UPDATE interactions SET evidence_ids_json=? WHERE investigation_id=? AND interaction_id=?",
                     (json.dumps(edge.evidence_ids[:1]), inv, edge.interaction_id))
    report = app.report(inv)
    assert report["evidence_integrity"]["status"] == "FAILED" and not report["graph"]["edges"]


@pytest.mark.parametrize("layer", ["content", "metadata", "broken_json", "normalized"])
def test_failure_identifies_affected_layer(isolated, layer):
    app, _ = isolated
    inv = app.investigate("example_org").investigation.investigation_id
    profile, timeline = app.verify_evidence(inv)
    assert profile.metadata_valid and profile.normalized_valid and profile.normalized_records_checked == 1
    assert timeline.normalized_valid and timeline.normalized_records_checked > 0
    if layer == "content":
        record = app.repository.list_evidence(inv)[0]
        path = app.evidence.resolve_path(record)
        path.write_bytes(path.read_bytes() + b" ")
    else:
        with app.repository.transaction() as conn:
            if layer == "normalized":
                conn.execute("UPDATE accounts SET bio='changed' WHERE investigation_id=?", (inv,))
            else:
                conn.execute("UPDATE evidence SET request_metadata_json=? WHERE investigation_id=? AND page_index=0",
                             ("{" if layer == "broken_json" else "{}", inv))
    report = app.report(inv)
    check, other = report["evidence_integrity"]["checks"]
    assert report["evidence_integrity"]["status"] == "FAILED" and not report["graph"]["edges"]
    assert not check["valid"] and other["valid"]
    assert (check["expected_sha256"] != check["actual_sha256"]) == (layer == "content")
    assert check["metadata_valid"] == (layer not in {"metadata", "broken_json"})
    assert (check["normalized_valid"] is False) == (layer == "normalized")


def test_graph_rejects_altered_or_foreign_evidence(isolated):
    app, _ = isolated
    inv, foreign = [app.investigate("example_org").investigation.investigation_id for _ in range(2)]
    edge = next(e for e in app.repository.list_interactions(inv) if e.source_post_id)
    record = app.repository.get_evidence(inv, edge.evidence_ids[0])
    for field, value in (("investigation_id", foreign), ("source_url", "https://wrong.invalid")):
        edited = record.model_copy(update={field: value})
        with pytest.raises(ValueError):
            build_graph([], [], [edge], [], investigation_id=inv, verified_evidence={record.evidence_id: edited})
