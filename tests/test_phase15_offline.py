"""Phase 15. Local regression cases and preflight against isolated historical copies."""

import csv
import hashlib
import io
import json
import sqlite3
from pathlib import Path
from zipfile import ZipFile

import httpx
import pytest

from dashboard.app import PAGES, _compact_urls
from targetforge_x.analysis.content import analyze_content
from targetforge_x.analysis.corrections import classify_post, corrected_graph, corrected_interactions
from targetforge_x.application import Application
from targetforge_x.collection.normalizer import validate_username
from targetforge_x.models import Account, InteractionType, Mention, Post
from targetforge_x.providers import ProviderAccessBlocked, ProviderRateLimited, ProviderUpstreamDown
from targetforge_x.providers.xfetch_provider import (
    XFetchProvider, account_from_xfetch_user, post_from_xfetch_tweet,
)
from tests.test_phase12_corrections import _pdf_text
from tests.test_phase13_dashboard_api import HIST_ID, _dashboard, _page_radio, _tree_hashes
from tests.test_phase13_dashboard_api import historical as historical
from tests.test_xfetch_provider import FakeResponse, _serve

PROVIDER = "xfetch-api-v1"
LOCAL = Account(account_id="100", username="fixture_actor", provider=PROVIDER, evidence_id="ev_local")


def post(number=1, **fields):
    return Post(post_id=str(number), provider=PROVIDER, evidence_id="ev_local",
                source_url=f"https://example.invalid/{number}", **fields)


@pytest.mark.parametrize("author", [None, "200"])
def test_unmatched_timeline_row_cannot_prove_profile_activity(author):
    item = post(author_account_id=author, text="RT @fixture_origin: sample")
    edges = corrected_interactions([LOCAL], [item])
    assert not any(e.relationship_type in {InteractionType.AUTHORED, InteractionType.REPOSTS} for e in edges)


def test_null_fields_do_not_imply_an_identity_or_classification():
    account = account_from_xfetch_user({"username": "fixture_actor"}, provider=PROVIDER)
    item = post_from_xfetch_tweet({"id": "1"}, provider=PROVIDER, account=account)
    assert account.bio is None and account.metrics == {}
    assert item.author_username is None and item.canonical_url is None
    assert item.published_at is None
    assert classify_post(item)["kind"] == "unclassified"
    assert not analyze_content([account], [item])["activity_summary"]["posts_with_timestamp"]


def test_partial_reference_notes_do_not_invent_ids():
    item = post(is_quote=True, is_retweet=True)
    result = classify_post(item)
    assert result["kind"] == "repost_of_quote"
    assert not result["explicit_quote_id"] and not result["repost_origin_username"]
    assert "ID was returned" not in " ".join(result["attribution_notes"])
    assert not corrected_interactions([LOCAL], [item])
    assert classify_post(post(reposted_post_id="2"))["repost_origin_id_available"]


def test_classification_and_activity_share_the_same_repost_rule():
    rows = [post(1, text="rt @fixture_origin: sample"), post(2, text="RT @ incomplete")]
    flags = [classify_post(row)["is_repost"] for row in rows]
    assert flags == [True, False]
    for item, flag in zip(rows, flags):
        assert analyze_content([], [item])["activity_summary"]["posts_that_are_reposts"] == int(flag)


def test_false_is_not_a_zero_metric():
    account = account_from_xfetch_user({"id": "100", "follower_count": True}, provider=PROVIDER)
    item = post_from_xfetch_tweet({
        "id": "1", "like_count": False, "reply_count": -2, "retweet_count": "NaN",
        "view_count": None, "quote_count": 0,
    }, provider=PROVIDER)
    assert account.metrics == {}
    assert item.metrics == {"quote_count": 0}
    assert set(analyze_content([], [item])["metric_summary"]) == {"quote_count"}


@pytest.mark.parametrize("value", ["أحمد", "https://x.com/a/status/1", "https://x.com//a", "https://x.com@invalid/a"])
def test_reject_invalid_target(value):
    with pytest.raises(ValueError):
        validate_username(value)


def test_no_active_non_web_source_links():
    assert "href=" not in _compact_urls(["javascript:void(0)", "data:text/plain,example"])
    assert "href=" not in _compact_urls(["https://user:pass@example.invalid"])
    assert "&quot;" in _compact_urls(['https://example.invalid/a"b'])


@pytest.mark.parametrize("rows, expected", [([], []), (["1", "1", "2"], ["1", "2"])])
def test_page_limit_counts_distinct_posts_even_without_optional_meta(rows, expected, monkeypatch):
    provider = XFetchProvider(api_key="offline-placeholder")
    monkeypatch.setattr(provider, "_resolve_user_id", lambda _: ("100", {}))
    payload = {"data": [{"id": key, "author_id": "100"} for key in rows]}
    monkeypatch.setattr(provider, "_request", lambda path, params: _serve(
        provider, path, params, [FakeResponse(200, payload)]))
    page = provider.get_posts("fixture_actor", limit=2)
    assert [item.post_id for item in page.posts] == expected
    assert page.available_count == len(rows)
    assert not page.partial


@pytest.mark.parametrize("status, error", [(401, ProviderAccessBlocked), (429, ProviderRateLimited),
                                           (503, ProviderUpstreamDown), (None, ProviderUpstreamDown)])
def test_offline_provider_errors_and_timeout(status, error, monkeypatch, caplog):
    monkeypatch.setattr("targetforge_x.providers.xfetch_provider.time.sleep", lambda _: None)
    secret = "test-only-" + "sentinel-15"

    def unavailable(*args, **kwargs):
        if status is None:
            raise httpx.ReadTimeout("offline")
        return httpx.Response(status, json={"message": "temporarily unavailable"})

    monkeypatch.setattr(httpx.Client, "get", unavailable)
    # Exercise the parser against the injected HTTP stub. conftest still denies sockets.
    monkeypatch.setattr("targetforge_x.providers.xfetch_provider.offline_block_reason", lambda _: None)
    with pytest.raises(error) as exc:
        XFetchProvider(api_key=secret).get_profile("fixture_actor")
    assert secret not in str(exc.value) + caplog.text


def test_reflected_credential_is_not_retained(monkeypatch):
    token = "offline-only-" + "response-marker"
    monkeypatch.setattr(httpx.Client, "get", lambda *a, **kw: httpx.Response(
        401, json={"code": "invalid_api_key", "message": "Rejected " + token}))
    with pytest.raises(ProviderAccessBlocked) as exc:
        XFetchProvider(api_key=token).get_profile("fixture_actor")
    assert token not in str(exc.value)
    assert not getattr(exc.value, "response", None)


@pytest.mark.parametrize("shape", ["empty", "sparse", "dense", "incomplete"])
def test_graph_shapes_and_stable_ids(shape):
    count = {"empty": 0, "sparse": 3, "dense": 100, "incomplete": 1}[shape]
    accounts = [LOCAL] if count else []
    mentions = [Mention(username=f"fixture_{n}") for n in range(20)] if shape == "dense" else []
    items = [post(n, author_account_id="100", mentions=mentions) for n in range(count)]
    if shape == "incomplete":
        items[0].evidence_id = None
    edges = corrected_interactions(accounts, items)
    graph = corrected_graph(accounts, items, edges)
    assert len(graph["edges"]) == {"empty": 0, "sparse": 3, "dense": 2100, "incomplete": 0}[shape]
    ids = {n["id"] for n in graph["nodes"]}
    assert len(ids) == len(graph["nodes"])
    assert all(e["source"] in ids and e["target"] in ids and e["evidence_ids"] for e in graph["edges"])
    assert all(n["placeholder"] != n["collected"] for n in graph["nodes"])
    again = corrected_graph(accounts, items, reversed(edges))
    assert {e["id"] for e in graph["edges"]} == {e["id"] for e in again["edges"]}
    if not count:
        assert analyze_content([], [])["metric_summary"] == {}


def test_derived_graph_checks_investigation_and_evidence_identity(historical):
    record = historical.app.repository.list_evidence(HIST_ID)[0]
    item = post(author_account_id="100")
    edges = corrected_interactions([LOCAL], [item])
    with pytest.raises(ValueError):
        corrected_graph([LOCAL], [item], edges, investigation_id="inv_unrelated",
                        verified_evidence={"ev_local": record})
    with pytest.raises(ValueError):
        corrected_graph([LOCAL], [item], edges, investigation_id=HIST_ID, verified_evidence={})


def test_no_investigations_all_pages(tmp_path, monkeypatch):
    from streamlit.testing.v1 import AppTest
    from tests.test_phase13_dashboard_api import DASHBOARD_APP

    monkeypatch.delenv("XFETCH_API_KEY", raising=False)
    for key, name in [("DATA_DIR", "data"), ("DB_PATH", "empty.sqlite3"), ("REPORTS_DIR", "reports")]:
        monkeypatch.setenv("TARGETFORGE_" + key, str(tmp_path / name))
    at = AppTest.from_file(str(DASHBOARD_APP), default_timeout=30).run()
    for page in PAGES:
        _page_radio(at).set_value(page).run()
        assert not at.exception and not at.get("download_button")
    with sqlite3.connect(tmp_path / "empty.sqlite3") as connection:
        assert connection.execute("SELECT count(*) FROM investigations").fetchone()[0] == 0


def test_missing_report_json_does_not_imply_original(historical, monkeypatch):
    directory = historical.reports_dir / HIST_ID
    for path in directory.rglob("*.report.json"):
        path.unlink()  # Only the disposable copy provided by the historical fixture.
    at = _dashboard(historical, monkeypatch)
    at.session_state["page_selector"] = "Reports & Export"
    at.run()
    assert not at.exception
    labels = " ".join(m.value for m in at.markdown if '<div class="tf-report-title">' in m.value)
    assert "Unclassified" in labels and ">Original<" not in labels
    assert at.get("download_button") and not historical.net_calls


def test_report_root_symlink_is_not_a_download_or_export_directory(historical, tmp_path):
    directory = historical.reports_dir / HIST_ID
    other = tmp_path / "outside"
    directory.rename(other)
    try:
        directory.symlink_to(other, target_is_directory=True)
    except OSError:
        pytest.skip("Symlinks unavailable")
    name = next(other.glob("*.report.pdf")).name
    assert historical.app.report_artifacts(HIST_ID) == []
    with pytest.raises((FileNotFoundError, ValueError)):
        historical.app.report_artifact_path(HIST_ID, name)
    with pytest.raises((OSError, ValueError)):
        historical.app.export(HIST_ID, formats=["json"])
    assert historical.client.get(f"/api/v1/investigations/{HIST_ID}/export").status_code >= 400


def test_unwritable_export_preserves_history(historical, monkeypatch):
    before = _tree_hashes(historical.reports_dir)
    original = Path.write_text

    def protected(path, *args, **kwargs):
        if path.is_relative_to(historical.reports_dir):
            raise PermissionError("read-only test directory")
        return original(path, *args, **kwargs)

    monkeypatch.setattr(Path, "write_text", protected)
    at = _dashboard(historical, monkeypatch)
    at.session_state["page_selector"] = "Reports & Export"
    at.run()
    next(b for b in at.button if b.label.startswith("Generate fresh local exports")).click().run()
    assert not at.exception and any("Export failed" in item.value for item in at.error)
    assert historical.client.get(f"/api/v1/investigations/{HIST_ID}/export").status_code == 500
    assert before == _tree_hashes(historical.reports_dir) and not historical.net_calls


def test_incomplete_page_with_conflicting_duplicates(monkeypatch):
    provider = XFetchProvider(api_key="offline-placeholder")
    monkeypatch.setattr(provider, "_resolve_user_id", lambda _: ("100", {}))
    payload = {"data": [{"id": "1", "author_id": "100"}, {"id": "1", "author_id": "200"}, {}, {"id": "2"}]}
    monkeypatch.setattr(provider, "_request", lambda path, params: _serve(
        provider, path, params, [FakeResponse(200, payload)]))
    page = provider.get_posts("fixture_actor", limit=3)
    assert page.partial and page.error_code == "incomplete_page"
    assert [p.post_id for p in page.posts] == ["1", "2"]
    assert page.posts[0].author_account_id == "100"


def test_corruption_withholds_derived_results_on_all_pages(historical, monkeypatch):
    record = historical.app.repository.list_evidence(HIST_ID)[0]
    historical.app.evidence.resolve_path(record).write_bytes(b"corrupt test copy")
    report = historical.app.report(HIST_ID)
    assert report["report_status"] == "EVIDENCE_INTEGRITY_FAILED"
    assert not report["graph"]["edges"] and not report["findings"]
    assert not report["analysis"]["content"].get("total_posts")
    at = _dashboard(historical, monkeypatch).run()
    for page in PAGES:
        _page_radio(at).set_value(page).run()
        assert not at.exception, page
    assert not historical.net_calls


def test_historical_preflight(historical):
    """Check the demo source independently of the JSON export's own counts."""
    with sqlite3.connect(historical.db_path) as db:
        assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        assert not db.execute("PRAGMA foreign_key_check").fetchall()
    app = historical.app
    report = app.report(HIST_ID)
    assert report["report_status"] == "FULL_LIVE_SUCCESS"
    checks = report["evidence_integrity"]["checks"]
    assert len(checks) == 2
    assert all(c["valid"] and c["metadata_valid"] and c["normalized_valid"] for c in checks)
    records = app.repository.list_evidence(HIST_ID)
    bodies = {r.endpoint: json.loads(app.evidence.read_bytes(r)) for r in records}
    user = bodies["/profiles/by-username/jack"]["data"]["user"]
    assert user["username"] == report["accounts"][0]["username"] == "jack"
    timeline = bodies["/users/12/tweets"]
    assert timeline["meta"]["credits"]["remaining"] == app.credit_ledger()["latest_remaining"] == 937
    limit = report["investigation"]["requested_limit"]
    source = {str(row["id"]): row for row in timeline["data"][:limit]}
    assert len(source) == len(report["posts"]) == limit == 10
    assert set(source) == {p["post_id"] for p in report["posts"]}
    for item in report["posts"]:
        raw = source[item["post_id"]]
        assert item["text"] == raw["text"]
        assert item["author_account_id"] == str(raw["author_id"]) == str(user["id"])
        assert item["quoted_post_id"] == raw.get("quoted_tweet_id")
        assert item["post_classification"]["is_repost"] == raw["text"].startswith("RT @")
        assert item["post_classification"]["is_quote"] == raw["is_quote_status"]
    by_id = {r.evidence_id: r for r in records}
    for key in ["graph", "graph_original"]:
        graph = report[key]
        nodes = {node["id"]: node for node in graph["nodes"]}
        assert len(nodes) == len(graph["nodes"]) == len(graph["edges"]) == 27
        assert all(n["type"] in {"post", "account"} and n["id"].startswith(n["type"] + ":")
                   and n["collected"] != n["placeholder"] for n in nodes.values())
        for edge in graph["edges"]:
            assert edge["source"] in nodes and edge["target"] in nodes
            assert edge["verification_status"] == "OBSERVED"
            refs = edge["properties"]["supporting_responses"]
            assert refs and {r["evidence_id"] for r in refs} == set(edge["evidence_ids"])
            for ref in refs:
                record = by_id[ref["evidence_id"]]
                assert record.investigation_id == HIST_ID and record.endpoint == ref["endpoint"]
                assert record.content_sha256 == ref["sha256"]
                assert record.retrieved_at.isoformat().replace("+00:00", "Z") == ref["retrieved_at"].replace("+00:00", "Z")
    assert not historical.net_calls


def test_archived_report_preflight(historical):
    """Cross-check all historical formats without generating or extracting files."""
    current = historical.app.report(HIST_ID)
    evidence = {r.evidence_id: r for r in historical.app.repository.list_evidence(HIST_ID)}
    directory = historical.reports_dir / HIST_ID
    versions = list(directory.rglob("*.report.json"))
    assert versions, "Historical JSON reports are missing"
    seen = set()
    for path in versions:
        saved = json.loads(path.read_bytes())
        assert saved["investigation"]["investigation_id"] == HIST_ID
        assert saved["report_id"] in path.name
        corrected = bool(saved["analysis"].get("corrections", {}).get("applied"))
        seen.add(corrected)
        graph = current["graph" if corrected else "graph_original"]
        assert {e["id"] for e in saved["graph"]["edges"]} == {e["id"] for e in graph["edges"]}
        assert {e["evidence_id"] for e in saved["evidence"]} == set(evidence)
        pdf = path.with_suffix(".pdf")
        text = _pdf_text(pdf)
        assert saved["report_id"] in text and HIST_ID in text and all(ref in text for ref in evidence)
        if corrected:
            assert saved["analysis"]["corrections"]["classification_summary"] == (
                current["analysis"]["corrections"]["classification_summary"]
            )
            assert "reposts: 9" in text and "937" in text
        stem = path.name.removesuffix(".report.json")
        with ZipFile(path.with_name(stem + ".bundle.zip")) as bundle, ZipFile(
            path.with_name(stem + ".csv.zip")
        ) as tables:
            assert bundle.testzip() is None and tables.testzip() is None
            manifest = json.loads(bundle.read("manifest.json"))
            assert manifest["report_id"] == saved["report_id"] and manifest["investigation_id"] == HIST_ID
            assert json.loads(bundle.read("report.json")) == saved
            assert json.loads(bundle.read("graph.json")) == saved["graph"]
            assert set(bundle.namelist()) == {"manifest.json", *(f["path"] for f in manifest["files"])}
            for entry in manifest["files"]:
                raw = bundle.read(entry["path"])
                assert len(raw) == entry["byte_size"] and hashlib.sha256(raw).hexdigest() == entry["sha256"]
            assert {r["evidence_id"] for r in manifest["evidence"]} == set(evidence)
            for entry in manifest["evidence"]:
                record = evidence[entry["evidence_id"]]
                assert entry["metadata_sha256"] == record.metadata_sha256
                assert bundle.read(entry["zip_path"]) == historical.app.evidence.read_bytes(record)
            for name in tables.namelist():
                if name.endswith(".csv"):
                    assert tables.read(name) == bundle.read(name)
            edges = csv.DictReader(io.StringIO(tables.read("csv/graph_edges.csv").decode()))
            assert {row["id"] for row in edges} == {edge["id"] for edge in graph["edges"]}
            posts = list(csv.DictReader(io.StringIO(tables.read("csv/posts.csv").decode())))
            assert len(posts) == 10
            if corrected:
                classes = {p["post_id"]: p["post_classification"]["kind"] for p in current["posts"]}
                assert {p["post_id"]: json.loads(p["post_classification_json"])["kind"] for p in posts} == classes
    assert seen == {True, False}, "Both original and corrected report versions are required"
    assert not historical.net_calls


@pytest.mark.parametrize("empty", [True, False])
def test_missing_optional_fields_end_to_end(tmp_path, monkeypatch, empty):
    # Isolated test of a minimal profile and timeline. Never use as demo data.
    monkeypatch.delenv("XFETCH_API_KEY", raising=False)
    provider = XFetchProvider(api_key="offline-test-only", content_source="recent_search")
    rows = [] if empty else [
        {"id": "1", "author_id": "100"},
        {"id": "2", "author_id": "200", "text": "<em>plain text</em>"},
    ]
    responses = [
        FakeResponse(200, {"data": {"user": {"id": "100", "username": "fixture_actor"}}}),
        FakeResponse(200, {"data": rows}),
    ]
    monkeypatch.setattr(provider, "_request", lambda path, params=None: _serve(provider, path, params, responses))
    app = Application.build(data_dir=tmp_path / "data", db_path=tmp_path / "local.sqlite3",
                            reports_dir=tmp_path / "reports", extra_providers=[provider])
    result = app.investigate("fixture_actor", limit=2, provider_id="xfetch-api-v1")
    assert not responses and result.investigation.status.value == "PARTIAL_LIVE_SUCCESS"
    report = app.report(result.investigation.investigation_id)
    assert not report["is_complete"] and len(report["posts"]) == len(rows)
    assert report["evidence_integrity"]["status"] == "VERIFIED"
    assert not report["analysis"]["content"]["metric_summary"]
    assert all(item["published_at"] is None for item in report["posts"])
    at = _dashboard(app.settings, monkeypatch).run()
    _page_radio(at).set_value("Profile & Posts").run()
    assert not at.exception and any("No public metrics" in c.value for c in at.caption)
    if rows:
        labels = " ".join(m.value for m in at.markdown)
        assert "Account ID 200" in labels and "&lt;em&gt;" in labels
        assert report["analysis"]["corrections"]["classification_summary"]["unclassified"] == 1
        assert not any(e["target"] == "post:x:2" for e in report["graph"]["edges"])
    for page in ("Content Intelligence", "Relationship Graph", "Evidence & Provenance", "Reports & Export"):
        _page_radio(at).set_value(page).run()
        assert not at.exception


@pytest.mark.parametrize("raw_id", [False, {}, "  "])
def test_invalid_reference_ids_are_not_stringified(raw_id):
    item = post_from_xfetch_tweet({
        "id": "99", "author_id": raw_id, "quoted_tweet_id": raw_id,
        "referenced_tweets": [{"type": "replied_to", "id": raw_id}, {"type": "retweeted", "id": raw_id}],
    }, provider=PROVIDER)
    assert item.author_account_id is None and item.quoted_post_id is None
    assert item.reposted_post_id is None and item.in_reply_to_post_id is None
    assert classify_post(item)["kind"] == "unclassified"
