"""Phase 13 offline validation: unified dashboard, read-only contracts and live guards.

No test in this module performs network traffic. Historical checks copy the
local production SQLite/evidence/reports into pytest's temporary directory and
replace ``XFetchProvider._request`` with a raising guard, so any attempted live
provider call fails immediately and is counted.
"""

from __future__ import annotations

import hashlib
import io
import json
import shutil
import sqlite3
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from tests.test_xfetch_provider import FakeResponse, _serve
from targetforge_x.api.app import create_app
from targetforge_x.application import Application
from targetforge_x.collection.service import LiveGuardError
from targetforge_x.credits import build_credit_ledger, estimate_collection_cost, evaluate_live_limits
from targetforge_x.providers.xfetch_provider import XFetchProvider

PROJECT_ROOT = Path(__file__).resolve().parent.parent
HIST_DB_SOURCE = PROJECT_ROOT / "data" / "targetforge_x.sqlite3"
HIST_EVIDENCE_SOURCE = PROJECT_ROOT / "data" / "evidence"
HIST_REPORTS_SOURCE = PROJECT_ROOT / "reports" / "inv_d8ed12dd86e8"
HIST_ID = "inv_d8ed12dd86e8"
DASHBOARD_APP = PROJECT_ROOT / "dashboard" / "app.py"
SENTINEL_KEY = "phase13-sentinel-key-not-a-real-credential"

EXPECTED_CLASSIFICATION = {
    "original": 0,
    "repost": 5,
    "quote": 1,
    "repost_of_quote": 4,
    "reply": 0,
}
EXPECTED_CORRECTED_EDGE_COUNTS = {
    "authored": 10,
    "mentioned_in_reposted_content": 3,
    "quotes": 5,
    "reposts": 9,
}
EXPECTED_ORIGINAL_EDGE_COUNTS = {"authored": 10, "mentions": 12, "quotes": 5}


@dataclass
class HistoricalEnv:
    app: Application
    client: TestClient
    data_dir: Path
    db_path: Path
    reports_dir: Path
    evidence_dir: Path
    net_calls: list[str] = field(default_factory=list)


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _tree_hashes(directory: Path) -> dict[str, str]:
    return {
        path.relative_to(directory).as_posix(): _sha256(path)
        for path in sorted(directory.rglob("*"))
        if path.is_file() and not any(part.startswith(".") for part in path.relative_to(directory).parts)
    }


@pytest.fixture
def historical(tmp_path, monkeypatch) -> HistoricalEnv:
    return _historical_env(tmp_path, monkeypatch, through=HIST_ID)


def _historical_env(tmp_path, monkeypatch, *, through: str | None) -> HistoricalEnv:
    if not HIST_DB_SOURCE.exists():
        pytest.skip("Historical local SQLite database is not present in this workspace")
    monkeypatch.delenv("XFETCH_API_KEY", raising=False)
    monkeypatch.delenv("TARGETFORGE_CREDIT_BUDGET", raising=False)
    monkeypatch.setenv("TARGETFORGE_MAX_REQUESTS", "2")
    monkeypatch.setenv("TARGETFORGE_LIVE_COOLDOWN_SECONDS", "5")

    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True)
    db_path = data_dir / "targetforge_x.sqlite3"
    shutil.copy2(HIST_DB_SOURCE, db_path)
    if through is not None:
        # Scope only the disposable copy to the original @jack dashboard snapshot.
        # Later investigations change the default selection and global credit ledger.
        with sqlite3.connect(db_path) as snapshot:
            snapshot.execute("PRAGMA foreign_keys = ON")
            snapshot.execute(
                "DELETE FROM investigations WHERE created_at > "
                "(SELECT created_at FROM investigations WHERE investigation_id = ?)",
                (through,),
            )
    if HIST_EVIDENCE_SOURCE.exists():
        shutil.copytree(HIST_EVIDENCE_SOURCE, data_dir / "evidence")

    reports_dir = tmp_path / "reports"
    inv_reports = reports_dir / HIST_ID
    inv_reports.mkdir(parents=True)
    if HIST_REPORTS_SOURCE.exists():
        if (HIST_REPORTS_SOURCE / "corrected").is_dir():
            shutil.copytree(HIST_REPORTS_SOURCE / "corrected", inv_reports / "corrected")
        for item in HIST_REPORTS_SOURCE.iterdir():
            if item.is_file() and not item.name.startswith("."):
                shutil.copy2(item, inv_reports / item.name)

    calls: list[str] = []

    def forbidden_request(self, path, *args, **kwargs):  # pragma: no cover - must never run
        calls.append(str(path))
        raise AssertionError(f"Unexpected live provider request attempted: {path}")

    monkeypatch.setattr(XFetchProvider, "_request", forbidden_request)

    app = Application.build(
        data_dir=data_dir, db_path=db_path, reports_dir=reports_dir
    )
    client = TestClient(create_app(app))
    return HistoricalEnv(
        app=app,
        client=client,
        data_dir=data_dir,
        db_path=db_path,
        reports_dir=reports_dir,
        evidence_dir=data_dir / "evidence",
        net_calls=calls,
    )


# ---------------------------------------------------------------------------
# 1-2. Historical DB overview, credits and read-only API contracts
# ---------------------------------------------------------------------------
def test_historical_overview_database_integrity_and_credit_ledger(historical: HistoricalEnv):
    conn = sqlite3.connect(historical.db_path)
    try:
        assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
        rows = conn.execute(
            "SELECT investigation_id, status, provider FROM investigations"
        ).fetchall()
    finally:
        conn.close()
    assert len(rows) == 3
    assert HIST_ID in {row[0] for row in rows}

    summaries = historical.app.investigation_summaries()
    assert len(summaries) == 3
    historical_summary = next(item for item in summaries if item["investigation_id"] == HIST_ID)
    assert historical_summary["report_status"] == "FULL_LIVE_SUCCESS"
    assert historical_summary["is_complete"] is True
    assert historical_summary["evidence_integrity"] == "VERIFIED"
    assert historical_summary["records_collected"] == {
        "accounts": 1,
        "posts": 10,
        "media": 0,
        "interactions": 27,
        "organizations": 0,
        "findings": 1,
        "evidence": 2,
    }

    ledger = historical.app.credit_ledger()
    assert ledger["total_verified_charged"] == 42
    assert ledger["latest_remaining"] == 937
    assert ledger["request_count"] == 2
    assert ledger["verified_request_count"] == 2
    assert ledger["balance_refreshed_by_network"] is False
    assert ledger["providers"] == ["xfetch-api-v1"]
    last = ledger["last_observation"]
    assert last["credits_remaining"] == 937
    assert last["retrieved_at"] == "2026-12-16T23:36:11.556958Z"
    assert last["provider"] == "xfetch-api-v1"
    assert last["endpoint"] == "/users/12/tweets"
    assert all(item["verified"] for item in ledger["observations"])

    listing = historical.client.get("/api/v1/investigations")
    assert listing.status_code == 200
    listed = next(
        item for item in listing.json()["investigations"]
        if item["investigation_id"] == HIST_ID
    )
    assert listed["records_collected"]["posts"] == 10
    assert listed["report_status"] == "FULL_LIVE_SUCCESS"
    assert listed["credits"] == {"total_charged": 42, "latest_remaining": 937}

    credits = historical.client.get("/api/v1/credits")
    assert credits.status_code == 200
    assert credits.json()["total_verified_charged"] == 42
    assert credits.json()["latest_remaining"] == 937
    assert credits.json()["balance_refreshed_by_network"] is False

    inv_credits = historical.client.get(f"/api/v1/investigations/{HIST_ID}/credits")
    assert inv_credits.status_code == 200
    body = inv_credits.json()
    assert body["evidence_integrity"] == "VERIFIED"
    assert body["verified_total_charged"] == 42
    assert body["latest_remaining"] == 937
    assert body["credit_usage"]["total_charged"] == 42
    assert body["credit_usage"]["latest_remaining"] == 937
    assert body["balance_refreshed_by_network"] is False
    assert [item["credits_charged"] for item in body["credit_usage"]["requests"]] == [21, 21]
    assert body["last_observation"]["credits_remaining"] == 937

    preflight = historical.client.get("/api/v1/preflight", params={"username": "@jack", "limit": 10})
    assert preflight.status_code == 200
    pf = preflight.json()
    assert pf["normalization"]["normalized_username"] == "jack"
    assert pf["normalization"]["canonical_profile_url"] == "https://x.com/jack"
    assert pf["last_known_balance"]["credits_remaining"] == 937
    assert pf["last_known_balance"]["observed_at"] == "2026-12-16T23:36:11.556958Z"
    assert pf["verified_historical_consumption"] == 42
    assert pf["balance_refreshed_by_network"] is False
    assert any(item["investigation_id"] == HIST_ID for item in pf["existing_investigations"])
    assert pf["same_username_reopen_available"] is True
    assert pf["estimate"]["label"] == "Estimate unavailable — no live request is currently permitted"
    assert pf["estimate"]["estimate_available"] is False
    assert pf["limits"]["budget_credits"] is None

    # Missing investigations and invalid preflight parameters are handled cleanly.
    for suffix in ("profiles", "posts", "analysis", "findings", "reports", "credits", "graph"):
        assert historical.client.get(f"/api/v1/investigations/inv_missing/{suffix}").status_code == 404
    assert historical.client.get("/api/v1/preflight", params={"username": "bad handle!"}).status_code == 422
    assert historical.client.get("/api/v1/preflight", params={"username": "jack", "provider_id": "nope"}).status_code == 422
    assert historical.net_calls == []


# ---------------------------------------------------------------------------
# 3-6. Historical profile, posts, Phase 12 classification, graph, content, findings
# ---------------------------------------------------------------------------
def test_historical_profile_posts_classification_and_findings(historical: HistoricalEnv):
    base = f"/api/v1/investigations/{HIST_ID}"
    profiles = historical.client.get(f"{base}/profiles")
    assert profiles.status_code == 200
    profile_body = profiles.json()
    assert profile_body["report_status"] == "FULL_LIVE_SUCCESS"
    assert profile_body["evidence_integrity"]["status"] == "VERIFIED"
    assert len(profile_body["accounts"]) == 1
    account = profile_body["accounts"][0]
    assert account["username"] == "jack"
    assert account["account_id"] == "12"
    assert account["evidence_id"] == "ev_3186fe31be1977421f14bc1270eaf4d7"
    assert account["metrics"]["followers_count"] == 12427855

    posts_response = historical.client.get(f"{base}/posts")
    assert posts_response.status_code == 200
    posts_body = posts_response.json()
    assert len(posts_body["posts"]) == 10
    assert len({post["post_id"] for post in posts_body["posts"]}) == 10
    assert posts_body["classification_summary"] == EXPECTED_CLASSIFICATION
    assert len(posts_body["post_classifications"]) == 10
    kinds = [item["kind"] for item in posts_body["post_classifications"]]
    assert {kind: kinds.count(kind) for kind in EXPECTED_CLASSIFICATION} == EXPECTED_CLASSIFICATION
    assert posts_body["activity_summary"]["total_posts"] == 10
    assert posts_body["activity_summary"]["posts_with_explicit_repost_id"] == 0
    for post in posts_body["posts"]:
        classification = post["post_classification"]
        assert classification["explicit_repost_id"] is False
        if classification["kind"] in {"repost", "repost_of_quote"}:
            assert classification["repost_origin_id_available"] is False
            assert classification["attribution_notes"], "Repost attribution must be annotated, never fabricated"
    combined_text = " ".join(post.get("text") or "" for post in posts_body["posts"])
    assert combined_text, "Historical posts include real retained text"

    report = historical.client.get(base).json()
    analysis = historical.client.get(f"{base}/analysis")
    assert analysis.status_code == 200
    analysis_body = analysis.json()
    assert analysis_body["analysis"]["content"] == report["analysis"]["content"]
    assert analysis_body["analysis"]["corrections"] == report["analysis"]["corrections"]
    assert analysis_body["analysis"]["exposure"] == report["analysis"]["exposure"]
    corrections = analysis_body["analysis"]["corrections"]
    assert corrections["version"] == "analysis-corrections-v1"
    assert corrections["applied"] is True
    assert corrections["classification_summary"] == EXPECTED_CLASSIFICATION
    assert corrections["graph"] == {
        "node_count": 27,
        "edge_count": 27,
        "edge_counts": EXPECTED_CORRECTED_EDGE_COUNTS,
        "edge_category_counts": {"observed_interaction": 27},
    }
    assert corrections["original_graph"]["edge_counts"] == EXPECTED_ORIGINAL_EDGE_COUNTS
    assert any("repost" in note.lower() and "not" in note.lower() for note in corrections["notes"])

    content = analysis_body["analysis"]["content"]
    assert content["total_posts"] == 10
    assert content["total_accounts"] == 1
    like_values = [
        post["metrics"]["like_count"] for post in posts_body["posts"]
        if isinstance(post.get("metrics"), dict) and "like_count" in post["metrics"]
    ]
    assert content["metric_summary"]["like_count"]["sum"] == sum(like_values)
    assert content["metric_summary"]["like_count"]["posts_with_metric"] == len(like_values)
    assert content["metric_summary"]["impression_count"]["posts_with_metric"] == 10
    assert content["hashtag_counts"] == [] and content["domain_counts"] == []
    assert len(content["mention_counts"]) >= 1

    findings_response = historical.client.get(f"{base}/findings")
    assert findings_response.status_code == 200
    findings_body = findings_response.json()
    assert findings_body["classifications"] == {
        "OBSERVATION": 1,
        "POTENTIAL_EXPOSURE": 0,
        "CONFIRMED_FINDING": 0,
    }
    assert len(findings_body["findings"]) == 1
    finding = findings_body["findings"][0]
    assert finding["classification"] == "OBSERVATION"
    assert finding["title"] == "Public profile metadata is observable for @jack"
    assert "biography" in finding["description"]
    assert finding["evidence_ids"] == ["ev_3186fe31be1977421f14bc1270eaf4d7"]
    assert finding["source_urls"] == ["https://x.com/jack"]
    assert finding["analyst_review_required"] is True
    assert finding["verified_at"] is None
    assert findings_body["analyst_review"]["required"] is True
    assert historical.net_calls == []


def test_corrected_graph_preserves_stored_media(tmp_path, monkeypatch):
    env = _historical_env(tmp_path, monkeypatch, through=None)
    iid = "inv_1547970b0c29"
    repo = env.app.repository
    if repo.get_investigation(iid) is None:
        pytest.skip("Second historical investigation is not present locally")

    stored = repo.list_interactions(iid)
    evidence = {record.evidence_id: record for record in repo.list_evidence(iid)}
    assert len(stored) == 23
    assert all(item.supported_by(iid, evidence) for item in stored)
    report = env.app.report(iid)
    assert report["evidence_integrity"]["status"] == "VERIFIED"
    original, corrected = report["graph_original"], report["graph"]
    assert original["metadata"]["edge_counts"] == {"authored": 10, "mentions": 8, "has_media": 5}
    assert original["metadata"]["edge_verification"] == "persisted_evidence_assertions"
    meta = corrected["metadata"]
    assert meta["edge_verification"] == "derived_interpretation"
    assert meta["edge_counts"] == {"authored": 10, "reposts": 9, "has_media": 5}
    assert meta["node_count"] == 25 and meta["connected_components"] == 1
    assert meta["edge_count"] == len(corrected["edges"]) == 24
    assert all(e["evidence_ids"] and set(e["evidence_ids"]) <= evidence.keys() for e in corrected["edges"])

    photos = {n["id"]: n["properties"] for n in corrected["nodes"] if n["type"] == "media"}
    edges = [e for e in corrected["edges"] if e["type"] == "has_media"]
    assert len(photos) == len(edges) == 5
    assert {e["target"] for e in edges} == photos.keys()
    saved = {e["id"]: e for e in original["edges"] if e["type"] == "has_media"}
    stored_media = [i.model_dump(mode="json") for i in stored if i.relationship_type.value == "has_media"]
    assert [i for i in report["interactions"] if i["relationship_type"] == "has_media"] == stored_media
    assert {e["id"] for e in edges} == saved.keys() == {"edge:" + i["interaction_id"] for i in stored_media}
    for edge in edges:
        props = photos[edge["target"]]
        assert props["source_user_id"] is None and props["source_status_id"] is None
        assert edge["source"] == f"post:x:{props['post_id']}"
        assert edge["target"] == f"media:x:{props['media_key']}"
        for key in ("source", "target", "source_published_at", "retrieved_at", "observed_at",
                    "evidence_ids", "source_urls"):
            assert edge[key] == saved[edge["id"]][key]
        assert edge["properties"]["supporting_responses"] == saved[edge["id"]]["properties"]["supporting_responses"]

    # The build time may change. All derived graph data must be stable across API reads.
    rebuilt = env.client.get(f"/api/v1/investigations/{iid}/graph").json()
    for key in ("nodes", "edges", "metadata"):
        assert rebuilt[key] == corrected[key]
    assert not env.net_calls


def test_dashboard_distinguishes_stored_and_selected_edge_counts(tmp_path, monkeypatch):
    env = _historical_env(tmp_path, monkeypatch, through=None)
    iid = "inv_1547970b0c29"
    if env.app.repository.get_investigation(iid) is None:
        pytest.skip("Second historical investigation is not present locally")
    at = _dashboard(env, monkeypatch)
    at.session_state["selected_investigation"] = iid
    at.session_state["page_selector"] = "Investigation Details"
    at.run()
    assert not at.exception
    details = {item.label: str(item.value) for item in at.metric}
    assert details["Stored interactions"] == "23"
    assert details["Selected graph edges"] == "24"
    _page_radio(at).set_value("Relationship Graph").run()
    for mode, count in (("corrected", "24"), ("original", "23")):
        at.radio(key=f"graph_mode_{iid}").set_value(mode).run()
        assert not at.exception
        metrics = {item.label: str(item.value) for item in at.metric}
        assert metrics["Selected graph edges"] == metrics["Observed edges in selected graph"] == count
        assert any("connected components: 1" in str(c.value) for c in at.caption)
    at.radio(key=f"graph_mode_{iid}").set_value("comparison").run()
    assert not at.exception
    comparison = at.dataframe[0].value.set_index("metric")
    for name, counts in {"edges": ["24", "23"], "edge type: has_media": ["5", "5"],
                         "edge type: reposts": ["9", "0"], "edge type: authored": ["10", "10"]}.items():
        assert comparison.loc[name, ["corrected", "original"]].tolist() == counts
    assert not env.net_calls


def test_dashboard_refreshes_warm_application_after_builder_change(tmp_path, monkeypatch):
    from targetforge_x import application, reporting
    from targetforge_x.reporting import builder

    env = _historical_env(tmp_path, monkeypatch, through=None)
    iid = "inv_1547970b0c29"
    if env.app.repository.get_investigation(iid) is None:
        pytest.skip("Second historical investigation is not present locally")
    at = _dashboard(env, monkeypatch)
    at.session_state["selected_investigation"] = iid
    at.session_state["page_selector"] = "Relationship Graph"

    # Warm the real Streamlit resource under a different source digest without
    # editing a file. The same paths and session must work after a code update.
    source = Path(builder.__file__)
    read_bytes = Path.read_bytes
    previous = source.read_bytes() + b"\n# previous revision"
    with monkeypatch.context() as warm:
        warm.setattr(Path, "read_bytes", lambda p: previous if p == source else read_bytes(p))
        warm.setattr(builder, "SOURCE_REVISION", hashlib.sha256(previous).hexdigest())
        at.run()
        assert not at.exception

    def stale(*args, **kwargs):
        raise AssertionError("Streamlit reused the old report builder")

    # A long-running server retains the function in all three import locations.
    monkeypatch.delattr(builder, "SOURCE_REVISION")
    for module in (builder, reporting, application):
        monkeypatch.setattr(module, "build_report", stale)
    at.run()
    assert not at.exception
    assert application.build_report is reporting.build_report is builder.build_report
    assert builder.build_report is not stale
    assert builder.SOURCE_REVISION == _sha256(source)
    metrics = {item.label: str(item.value) for item in at.metric}
    assert metrics["Nodes"] == "25"
    assert metrics["Selected graph edges"] == metrics["Observed edges in selected graph"] == "24"
    assert any("connected components: 1" in str(c.value) for c in at.caption)
    assert not env.net_calls


def test_historical_corrected_graph_evidence_and_attribution(historical: HistoricalEnv):
    base = f"/api/v1/investigations/{HIST_ID}"
    report = historical.client.get(base).json()
    evidence_by_id = {item["evidence_id"]: item for item in report["evidence"]}
    assert set(evidence_by_id) == {
        "ev_3186fe31be1977421f14bc1270eaf4d7",
        "ev_b60adcec5b956f24c5d6285333e50dc1",
    }

    corrected = historical.client.get(f"{base}/graph").json()
    assert corrected["metadata"]["node_count"] == 27
    assert corrected["metadata"]["edge_count"] == 27
    assert corrected["metadata"]["node_counts"] == {"account": 13, "post": 14}
    assert corrected["metadata"]["edge_counts"] == EXPECTED_CORRECTED_EDGE_COUNTS
    assert corrected["metadata"]["edge_category_counts"] == {"observed_interaction": 27}
    assert corrected["metadata"]["every_edge_has_evidence"] is True
    assert corrected["metadata"]["edge_verification"] == "derived_interpretation"
    assert corrected["metadata"]["correction"]["version"] == "analysis-corrections-v1"
    for edge in corrected["edges"]:
        assert edge["category"] == "observed_interaction"
        assert edge["verification_status"] == "OBSERVED"
        assert edge["evidence_ids"]
        assert set(edge["evidence_ids"]) <= set(evidence_by_id)
        assert edge["source_urls"]
        supporting = edge["properties"]["supporting_responses"]
        assert supporting and supporting[0]["sha256"] == evidence_by_id[supporting[0]["evidence_id"]]["content_sha256"]
        if edge["type"] == "reposts":
            assert edge["properties"]["attribution_notes"]
            assert edge["target"].startswith("account:x:")
        if edge["type"] == "mentioned_in_reposted_content":
            assert edge["properties"]["attribution_notes"]

    original = historical.client.get(f"{base}/graph", params={"mode": "original"}).json()
    assert original["metadata"]["node_count"] == 27
    assert original["metadata"]["edge_count"] == 27
    assert original["metadata"]["edge_counts"] == EXPECTED_ORIGINAL_EDGE_COUNTS
    assert original["metadata"]["edge_verification"] == "persisted_evidence_assertions"
    assert all(edge["evidence_ids"] for edge in original["edges"])

    comparison = historical.client.get(f"{base}/graph", params={"mode": "comparison"})
    assert comparison.status_code == 200
    comp = comparison.json()
    assert comp["corrections_applied"] is True
    assert comp["corrected"]["metadata"]["edge_counts"] == EXPECTED_CORRECTED_EDGE_COUNTS
    assert comp["original"]["metadata"]["edge_counts"] == EXPECTED_ORIGINAL_EDGE_COUNTS
    assert comp["corrections"]["version"] == "analysis-corrections-v1"
    assert historical.client.get(f"{base}/graph", params={"mode": "bogus"}).status_code == 422
    assert historical.net_calls == []


# ---------------------------------------------------------------------------
# 7-8. Evidence verification and immutable historical files
# ---------------------------------------------------------------------------
def test_historical_evidence_verification_and_downloads(historical: HistoricalEnv):
    base = f"/api/v1/investigations/{HIST_ID}"
    evidence_files_before = _tree_hashes(historical.evidence_dir)
    reports_before = _tree_hashes(historical.reports_dir)

    evidence = historical.client.get(f"{base}/evidence").json()
    integrity = evidence["integrity"]
    assert integrity["status"] == "VERIFIED"
    assert integrity["all_valid"] is True
    assert integrity["references_valid"] is True
    assert integrity["evidence_count"] == 2
    assert integrity["verified_count"] == 2
    assert len(evidence["evidence"]) == 2
    for item in evidence["evidence"]:
        assert item["representation"] == "original_bytes"
        assert item["http_status"] == 200
        assert item["provider"] == "xfetch-api-v1"
        stored = historical.evidence_dir / item["stored_path"]
        assert _sha256(stored) == item["content_sha256"]
        assert stored.stat().st_size == item["byte_size"]

    first = evidence["evidence"][0]
    raw = historical.client.get(f"{base}/evidence/{first['evidence_id']}")
    assert raw.status_code == 200
    assert hashlib.sha256(raw.content).hexdigest() == first["content_sha256"]
    assert historical.client.get(f"{base}/evidence/ev_missing").status_code == 404

    verify = historical.client.post(f"{base}/evidence/verify")
    assert verify.status_code == 200
    assert verify.json()["status"] == "VERIFIED"
    assert verify.json()["all_valid"] is True
    assert verify.json()["evidence_count"] == 2
    assert historical.app.report(HIST_ID)["evidence_integrity"]["status"] == "VERIFIED"

    assert _tree_hashes(historical.evidence_dir) == evidence_files_before
    assert _tree_hashes(historical.reports_dir) == reports_before
    assert historical.net_calls == []


# ---------------------------------------------------------------------------
# 9-10. Existing report artifacts, downloads and explicit local regeneration
# ---------------------------------------------------------------------------
def test_historical_report_artifacts_downloads_and_local_regeneration(historical: HistoricalEnv):
    base = f"/api/v1/investigations/{HIST_ID}"
    files_before = _tree_hashes(historical.reports_dir)
    listing = historical.client.get(f"{base}/reports")
    assert listing.status_code == 200
    assert listing.json()["regenerated"] is False
    artifacts = listing.json()["artifacts"]
    deliverables = [item for item in artifacts if item["deliverable"]]
    formats = {item["format"] for item in deliverables}
    assert {"json", "pdf", "csv_zip", "bundle_zip"} <= formats
    assert any(item.get("archived_under") == "corrected" for item in deliverables)
    assert all(item["report_id"] for item in deliverables)
    assert _tree_hashes(historical.reports_dir) == files_before

    def download(fmt: str, *, archived: bool = False) -> bytes:
        candidates = [
            item for item in deliverables
            if item["format"] == fmt and (item.get("archived_under") == "corrected") == archived
        ]
        assert candidates, f"No existing {fmt} artifact"
        target = sorted(candidates, key=lambda item: item["relative_path"])[-1]
        response = historical.client.get(f"{base}/reports/{target['relative_path']}")
        assert response.status_code == 200, target["relative_path"]
        return response.content

    json_bytes = download("json")
    json_report = json.loads(json_bytes)
    assert json_report["investigation"]["investigation_id"] == HIST_ID
    assert json_report["report_status"] == "FULL_LIVE_SUCCESS"
    assert json_report["report_id"].startswith("rep_")

    csv_bytes = download("csv_zip")
    with zipfile.ZipFile(io.BytesIO(csv_bytes)) as archive:
        names = set(archive.namelist())
        assert {"csv/posts.csv", "csv/evidence.csv", "csv/findings.csv", "csv/graph_edges.csv"} <= names
        import csv
        post_rows = list(csv.DictReader(io.StringIO(archive.read("csv/posts.csv").decode("utf-8"))))
        assert len(post_rows) == 10
        assert all(row["post_id"] for row in post_rows)

    pdf_bytes = download("pdf")
    assert pdf_bytes.startswith(b"%PDF")

    bundle_bytes = download("bundle_zip")
    with zipfile.ZipFile(io.BytesIO(bundle_bytes)) as archive:
        names = set(archive.namelist())
        assert {"manifest.json", "report.json", "graph.json", "ids.json"} <= names
        manifest = json.loads(archive.read("manifest.json"))
        assert manifest["investigation_id"] == HIST_ID
        assert len(manifest["evidence"]) == 2
        for entry in manifest["evidence"]:
            assert entry["verified"] is True
            assert entry["zip_path"] in names
            assert hashlib.sha256(archive.read(entry["zip_path"])).hexdigest() == entry["content_sha256"]
    # Downloading existing artifacts never regenerates or mutates them.
    assert _tree_hashes(historical.reports_dir) == files_before

    # API export writes fresh files; all four formats are downloadable.
    exported = {}
    for fmt in ("json", "csv", "zip", "pdf"):
        response = historical.client.get(f"{base}/export", params={"format": fmt})
        assert response.status_code == 200, fmt
        exported[fmt] = response.content
    assert json.loads(exported["json"])["report_status"] == "FULL_LIVE_SUCCESS"
    with zipfile.ZipFile(io.BytesIO(exported["csv"])) as archive:
        assert "csv/posts.csv" in archive.namelist()
    with zipfile.ZipFile(io.BytesIO(exported["zip"])) as archive:
        assert {"manifest.json", "report.json"} <= set(archive.namelist())
    assert exported["pdf"].startswith(b"%PDF")
    # Old versions remain byte-identical.
    for rel, digest in files_before.items():
        assert _sha256(historical.reports_dir / rel) == digest

    # Explicit local regeneration into an isolated directory.
    fresh_dir = historical.reports_dir.parent / "fresh_exports"
    outputs = historical.app.export(HIST_ID, formats=["json", "csv", "zip", "pdf"], out_dir=fresh_dir)
    assert set(outputs) == {"json", "csv", "zip", "pdf"}
    assert all(Path(path).exists() for path in outputs.values())
    assert json.loads(Path(outputs["json"]).read_text(encoding="utf-8"))["report_id"] not in {
        item["report_id"] for item in deliverables
    }
    with zipfile.ZipFile(outputs["zip"]) as archive:
        assert "manifest.json" in archive.namelist()
    assert Path(outputs["pdf"]).read_bytes().startswith(b"%PDF")
    assert historical.net_calls == []

    # Path traversal and missing artifact files are rejected.
    assert historical.client.get(f"{base}/reports/..%2F..%2Fdata%2Ftargetforge_x.sqlite3").status_code in {400, 404}
    assert historical.client.get(f"{base}/reports/missing.json").status_code == 404


# ---------------------------------------------------------------------------
# 11. No secrets and no provider calls, even with an active key in the environment
# ---------------------------------------------------------------------------
def test_no_secret_leakage_and_no_live_requests_with_configured_key(historical: HistoricalEnv, monkeypatch):
    monkeypatch.setenv("XFETCH_API_KEY", SENTINEL_KEY)
    app = Application.build(
        data_dir=historical.data_dir,
        db_path=historical.db_path,
        reports_dir=historical.reports_dir,
    )
    client = TestClient(create_app(app))
    base = f"/api/v1/investigations/{HIST_ID}"
    responses = [
        client.get("/health"),
        client.get("/api/v1/capabilities"),
        client.get("/api/v1/investigations"),
        client.get("/api/v1/credits"),
        client.get(f"{base}"),
        client.get(f"{base}/profiles"),
        client.get(f"{base}/posts"),
        client.get(f"{base}/analysis"),
        client.get(f"{base}/findings"),
        client.get(f"{base}/graph", params={"mode": "comparison"}),
        client.get(f"{base}/evidence"),
        client.get(f"{base}/reports"),
        client.get(f"{base}/credits"),
        client.get("/api/v1/preflight", params={"provider_id": "xfetch-api-v1", "username": "jack", "limit": 10}),
    ]
    for response in responses:
        assert response.status_code == 200
        assert SENTINEL_KEY not in response.text
        assert "Bearer " not in response.text
    preflight = responses[-1].json()
    assert preflight["live_start_possible"] is True
    assert preflight["live_start_will_spend_credits"] is True
    assert preflight["collection_plan"]["timeline_blocker"] is None
    assert preflight["estimate"]["status"] == "bounded"
    assert preflight["estimate"]["estimate_available"] is True
    assert preflight["estimate"]["depends_on_returned_items"] is True
    assert preflight["estimate"]["minimum_credits"] == 2
    assert preflight["estimate"]["maximum_credits"] == 12
    assert preflight["estimate"]["reference_observation"]["credits_charged"] == 21
    xfetch_option = next(item for item in preflight["providers"] if item["provider_id"] == "xfetch-api-v1")
    assert xfetch_option["status"] == "AVAILABLE"
    assert preflight["last_known_balance"]["credits_remaining"] == 937
    assert preflight["limits"]["exact_cap_enforceable"]

    out_dir = historical.reports_dir.parent / "secret_scan_exports"
    outputs = app.export(HIST_ID, formats=["json", "csv", "zip", "pdf"], out_dir=out_dir)
    for path in outputs.values():
        assert SENTINEL_KEY.encode() not in Path(path).read_bytes()
    for entry in _tree_hashes(historical.reports_dir):
        assert SENTINEL_KEY.encode() not in (historical.reports_dir / entry).read_bytes()
    for entry in _tree_hashes(historical.evidence_dir):
        assert SENTINEL_KEY.encode() not in (historical.evidence_dir / entry).read_bytes()
    assert historical.net_calls == []


# ---------------------------------------------------------------------------
# 12-15. Streamlit dashboard: real data, selection persistence, rerun safety,
# explicit regeneration, no network calls
# ---------------------------------------------------------------------------
def _dashboard(historical: HistoricalEnv, monkeypatch):
    from streamlit.testing.v1 import AppTest

    monkeypatch.setenv("TARGETFORGE_DATA_DIR", str(historical.data_dir))
    monkeypatch.setenv("TARGETFORGE_DB_PATH", str(historical.db_path))
    monkeypatch.setenv("TARGETFORGE_REPORTS_DIR", str(historical.reports_dir))
    return AppTest.from_file(str(DASHBOARD_APP), default_timeout=40)


def _page_radio(at):
    return next(r for r in at.radio if "Content Intelligence" in r.options)


def test_dashboard_all_pages_use_real_historical_data_and_reruns_never_hit_network(historical: HistoricalEnv, monkeypatch):
    at = _dashboard(historical, monkeypatch)
    at.run()
    assert not at.exception
    assert at.session_state["selected_investigation"] == HIST_ID
    assert at.session_state["page_selector"] == "Overview"
    metrics = {item.label: str(item.value) for item in at.metric}
    assert metrics["Investigations"] == "3"
    assert metrics["Full live successes"] == "1"
    assert metrics["Evidence-verified"] == "1"
    assert metrics["Last known credits"] == "937"
    assert historical.net_calls == []

    # Page navigation keeps the selected investigation.
    _page_radio(at).set_value("Investigation Details").run()
    assert not at.exception
    assert at.session_state["selected_investigation"] == HIST_ID
    assert at.session_state["page_selector"] == "Investigation Details"
    details_metrics = {item.label: str(item.value) for item in at.metric}
    assert details_metrics["Accounts"] == "1"
    assert details_metrics["Posts"] == "10"
    assert details_metrics["Stored interactions"] == "27"
    assert details_metrics["Evidence"] == "2"
    assert details_metrics["Graph nodes"] == "27"
    assert details_metrics["Selected graph edges"] == "27"

    # Profile & Posts: profile and real 10 posts with Phase 12 classifications.
    _page_radio(at).set_value("Profile & Posts").run()
    assert not at.exception
    rendered = " ".join(str(item.value) for item in at.markdown)
    assert "@jack" in rendered
    post_metrics = {item.label: str(item.value) for item in at.metric}
    assert post_metrics["Posts"] == "10"
    assert post_metrics["Repost"] == "5"
    assert post_metrics["Quote"] == "1"
    assert post_metrics["Repost of quote"] == "4"
    assert post_metrics["Original"] == "0"
    assert post_metrics["Reply"] == "0"
    assert not at.exception

    # Relationship Graph: corrected default, original and comparison modes.
    _page_radio(at).set_value("Relationship Graph").run()
    assert not at.exception
    graph_metrics = {item.label: str(item.value) for item in at.metric}
    assert graph_metrics["Nodes"] == "27"
    assert graph_metrics["Selected graph edges"] == "27"
    assert graph_metrics["Observed edges in selected graph"] == "27"
    graph_radio = next(r for r in at.radio if "Original stored derivation" in r.options)
    graph_radio.set_value("original").run()
    assert not at.exception
    assert any("persisted_evidence_assertions" in str(c.value) for c in at.caption)
    graph_radio = next(r for r in at.radio if "Original stored derivation" in r.options)
    graph_radio.set_value("comparison").run()
    assert not at.exception
    comparison = at.dataframe[0].value.set_index("metric")
    assert comparison.loc["nodes", "corrected"] == "27"
    assert comparison.loc["edge verification", "original"] == "persisted_evidence_assertions"
    assert comparison.loc["every edge has evidence", "corrected"] == "true"
    graph_radio = next(r for r in at.radio if "Original stored derivation" in r.options)
    graph_radio.set_value("corrected").run()
    assert not at.exception

    # Content Intelligence derived from the same report.
    _page_radio(at).set_value("Content Intelligence").run()
    assert not at.exception
    content_metrics = {item.label: str(item.value) for item in at.metric}
    assert content_metrics["Posts analysed"] == "10"
    assert content_metrics["Quotes"] == "1"
    assert content_metrics["Reposts"] == "5"
    assert content_metrics["Reposts of quotes"] == "4"

    # Findings & Exposure: exactly the single OBSERVATION.
    _page_radio(at).set_value("Findings & Exposure").run()
    assert not at.exception
    finding_metrics = {item.label: str(item.value) for item in at.metric}
    assert finding_metrics["OBSERVATION"] == "1"
    assert finding_metrics["POTENTIAL_EXPOSURE"] == "0"
    assert finding_metrics["CONFIRMED_FINDING"] == "0"
    findings_text = " ".join(str(item.value) for item in at.markdown)
    assert "Public profile metadata is observable for @jack" in findings_text
    assert "OBSERVATION" in findings_text

    # Evidence & Provenance: local re-verification button works, no network.
    evidence_before = _tree_hashes(historical.evidence_dir)
    _page_radio(at).set_value("Evidence & Provenance").run()
    assert not at.exception
    verify_button = next(b for b in at.button if b.label.startswith("Re-verify stored evidence"))
    verify_button.click().run()
    assert not at.exception
    assert any("verified locally" in str(item.value) or "verified" in str(item.value).lower() for item in at.success)
    assert _tree_hashes(historical.evidence_dir) == evidence_before
    assert historical.net_calls == []

    # Selection persists across a page change and changing investigation.
    at.sidebar.selectbox[0].set_value("inv_f9ae340ecf23").run()
    assert not at.exception
    assert at.session_state["selected_investigation"] == "inv_f9ae340ecf23"
    _page_radio(at).set_value("Overview").run()
    assert not at.exception
    assert at.session_state["selected_investigation"] == "inv_f9ae340ecf23"
    blocked_metrics = {item.label: str(item.value) for item in at.metric}
    assert blocked_metrics["Last known credits"] == "937"
    # A blocked investigation still renders honest empty states without exceptions.
    _page_radio(at).set_value("Profile & Posts").run()
    assert not at.exception
    assert any("No live profile record" in str(item.value) for item in at.info)
    _page_radio(at).set_value("Relationship Graph").run()
    assert not at.exception
    # Switch back to the historical investigation and re-run twice: zero network.
    at.sidebar.selectbox[0].set_value(HIST_ID).run()
    assert not at.exception
    counts_before = {s["investigation_id"]: s["records_collected"] for s in historical.app.investigation_summaries()}
    for _ in range(2):
        at.run()
        assert not at.exception
    counts_after = {s["investigation_id"]: s["records_collected"] for s in historical.app.investigation_summaries()}
    assert counts_before == counts_after
    assert historical.net_calls == []


def test_dashboard_reports_downloads_and_explicit_regeneration_only(historical: HistoricalEnv, monkeypatch):
    at = _dashboard(historical, monkeypatch)
    at.session_state["page_selector"] = "Reports & Export"
    at.run()
    assert not at.exception
    assert at.session_state["selected_investigation"] == HIST_ID
    labels = [button.label for button in at.get("download_button")]
    assert any("JSON report" in label for label in labels)
    assert any("CSV tables (ZIP)" in label for label in labels)
    assert any("PDF report" in label for label in labels)
    assert any("Evidence bundle (ZIP)" in label for label in labels)
    files_before = _tree_hashes(historical.reports_dir)
    # Reruns never regenerate reports automatically.
    at.run()
    assert not at.exception
    assert _tree_hashes(historical.reports_dir) == files_before
    assert historical.net_calls == []

    # Explicit button click regenerates new versions locally, preserving old ones.
    regen = next(b for b in at.button if b.label.startswith("Generate fresh local exports"))
    regen.click().run()
    assert not at.exception
    files_after = _tree_hashes(historical.reports_dir)
    assert len(files_after) == len(files_before) + 4
    for relative, digest in files_before.items():
        assert files_after[relative] == digest
    new_files = sorted(set(files_after) - set(files_before))
    assert any(name.endswith(".report.json") for name in new_files)
    assert any(name.endswith(".csv.zip") for name in new_files)
    assert any(name.endswith(".report.pdf") for name in new_files)
    assert any(name.endswith(".bundle.zip") for name in new_files)
    assert any("Generated 4 local export" in str(item.value) for item in at.success)
    assert historical.net_calls == []


def test_dashboard_new_investigation_preflight_reopen_and_no_live_start(historical: HistoricalEnv, monkeypatch):
    at = _dashboard(historical, monkeypatch)
    at.session_state["page_selector"] = "New Investigation"
    at.run()
    assert not at.exception
    investigations_before = len(historical.app.repository.list_investigations())
    at.text_input[0].set_value("@jack").run()
    assert not at.exception
    # Normalization, scope, credit warning, last-known balance and existing results.
    all_text = " ".join(
        str(item.value) for item in [*at.markdown, *at.caption, *at.warning, *at.info, *at.metric]
    )
    assert "@jack" in all_text
    assert "https://x.com/jack" in all_text
    assert "Estimate unavailable" in all_text
    assert "937" in all_text
    assert any("Stored results already exist for @jack" in str(i.value) for i in at.subheader)
    open_buttons = [b for b in at.button if b.label.startswith("Open stored (0 credits)")]
    assert len(open_buttons) == 3
    # No investigation or provider call was created merely by rendering/rerunning.
    assert len(historical.app.repository.list_investigations()) == investigations_before
    assert historical.net_calls == []
    files_before = _tree_hashes(historical.reports_dir)
    at.run()
    assert not at.exception
    assert _tree_hashes(historical.reports_dir) == files_before

    # Reopening stored results navigates to details and spends no credits/network.
    open_buttons = [b for b in at.button if b.label.startswith("Open stored (0 credits)")]
    open_buttons[0].click().run()
    assert not at.exception
    assert at.session_state["page_selector"] == "Investigation Details"
    assert at.session_state["selected_investigation"] in {
        "inv_d8ed12dd86e8", "inv_30f67b2328ff", "inv_f9ae340ecf23"
    }
    assert len(historical.app.repository.list_investigations()) == investigations_before
    assert historical.net_calls == []


def test_dashboard_over_budget_timeline_blocks_even_with_key(historical: HistoricalEnv, monkeypatch):
    monkeypatch.setenv("TARGETFORGE_CREDIT_BUDGET", "11")
    monkeypatch.setenv("XFETCH_API_KEY", SENTINEL_KEY)
    at = _dashboard(historical, monkeypatch)
    at.session_state["page_selector"] = "New Investigation"
    at.run()
    at.selectbox(key="new_provider").set_value("xfetch-api-v1").run()
    at.text_input(key="new_username").set_value("jack").run()
    assert not at.exception
    assert any("exceeds the remaining credit budget" in w.value for w in at.warning)
    assert not any(w.key == "new_live_confirm" for w in at.checkbox)
    assert historical.net_calls == []


def test_dashboard_live_start_requires_explicit_confirmation(historical: HistoricalEnv, monkeypatch):
    monkeypatch.setenv("XFETCH_API_KEY", SENTINEL_KEY)
    at = _dashboard(historical, monkeypatch)
    at.session_state["page_selector"] = "New Investigation"
    at.run()
    at.selectbox(key="new_provider").set_value("xfetch-api-v1").run()
    at.text_input[0].set_value("jack").run()
    assert not at.exception
    submit = next(b for b in at.button if b.label.startswith("Start live investigation"))
    assert submit.disabled is True, "Live submission must stay disabled until explicitly confirmed"
    checkbox = at.checkbox[0]
    assert checkbox.value is False
    checkbox.check().run()
    assert not at.exception
    submit = next(b for b in at.button if b.label.startswith("Start live investigation"))
    assert submit.disabled is False
    # Rendering the enabled form without clicking it still performs no provider call.
    assert historical.net_calls == []
    rendered_text = " ".join(str(item.value) for item in [*at.markdown, *at.caption, *at.warning, *at.info])
    assert SENTINEL_KEY not in rendered_text


# ---------------------------------------------------------------------------
# 16-18. Live guards: duplicates, cooldown, request limits and credit budgets
# ---------------------------------------------------------------------------
def _mock_live_app(tmp_path, monkeypatch, *, cooldown: str = "60", max_requests: str = "2",
                   budget: str | None = None):
    monkeypatch.delenv("XFETCH_API_KEY", raising=False)
    monkeypatch.setenv("TARGETFORGE_LIVE_COOLDOWN_SECONDS", cooldown)
    monkeypatch.setenv("TARGETFORGE_MAX_REQUESTS", max_requests)
    if budget is None:
        monkeypatch.delenv("TARGETFORGE_CREDIT_BUDGET", raising=False)
    else:
        monkeypatch.setenv("TARGETFORGE_CREDIT_BUDGET", budget)
    provider = XFetchProvider(api_key="phase13-mock-key", base_url="https://api.xfetch.io/v1", content_source="recent_search")

    def tweet(post_id: str, text: str) -> dict[str, Any]:
        return {
            "id": post_id,
            "text": text,
            "author_id": "12",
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
        }

    timeline = [tweet("200", "Hello @bob"), tweet("201", "Second post")]
    user = {
        "id": "12", "username": "jack", "name": "jack", "description": "bio",
        "created_at": "2006-03-21T20:50:14.000Z", "verified": True, "protected": False,
        "follower_count": 100, "following_count": 2, "tweet_count": 500,
    }
    responses = [
        FakeResponse(200, {"data": {"user": user, "recent_tweets": timeline},
                           "meta": {"request_id": "r1", "credits": {"charged": 21, "remaining": 979}}}),
        FakeResponse(200, {"data": timeline, "meta": {"request_id": "r2", "credits": {"charged": 11, "remaining": 968}}}),
    ]
    calls: list[tuple[str, Any]] = []

    def mocked_request(path: str, params: Any = None, *args: Any, **kwargs: Any):
        calls.append((path, params))
        if path.startswith("/users/by-username/"):
            responses[:] = [
                FakeResponse(200, {"data": data, "meta": {"credits": {"charged": cost, "remaining": 100}}})
                for data, cost in [(user, 1), (timeline, 3), ([], 1)]
            ]
        return _serve(provider, path, params, responses)

    provider._request = mocked_request
    app = Application.build(
        data_dir=tmp_path / "data",
        db_path=tmp_path / "db.sqlite3",
        reports_dir=tmp_path / "reports",
        extra_providers=[provider],
    )
    return app, provider, calls


def test_live_guard_blocks_duplicate_idempotency_and_cooldown(tmp_path, monkeypatch):
    app, provider, calls = _mock_live_app(tmp_path, monkeypatch)
    outcome = app.investigate("jack", limit=2, provider_id="xfetch-api-v1", idempotency_key="form-submit-1")
    assert outcome.investigation.status.value == "FULL_LIVE_SUCCESS"
    assert len(calls) == 2
    assert len(app.repository.list_investigations()) == 1

    with pytest.raises(LiveGuardError) as duplicate:
        app.investigate("jack", limit=2, provider_id="xfetch-api-v1", idempotency_key="form-submit-1")
    assert duplicate.value.code == "duplicate_live_request"
    assert len(calls) == 2
    assert len(app.repository.list_investigations()) == 1

    with pytest.raises(LiveGuardError) as cooldown:
        app.investigate("jack", limit=2, provider_id="xfetch-api-v1", idempotency_key="different-key-2")
    assert cooldown.value.code == "live_cooldown_active"
    assert len(calls) == 2
    assert len(app.repository.list_investigations()) == 1

    with pytest.raises(LiveGuardError) as recollect_guard:
        app.collection.recollect(outcome.investigation.investigation_id, idempotency_key="recollect-1")
    assert recollect_guard.value.code == "live_cooldown_active"
    assert len(calls) == 2


def test_live_guard_api_returns_conflict_without_provider_call(tmp_path, monkeypatch):
    app, provider, calls = _mock_live_app(tmp_path, monkeypatch)
    client = TestClient(create_app(app))
    created = client.post(
        "/api/v1/investigations",
        json={"provider_id": "xfetch-api-v1", "approved_credits": 12, "username": "jack", "limit": 2, "idempotency_key": "api-submit-1"},
    )
    assert created.status_code == 201
    inv_id = created.json()["investigation"]["investigation_id"]
    assert len(calls) == 2

    duplicate = client.post(
        "/api/v1/investigations",
        json={"provider_id": "xfetch-api-v1", "approved_credits": 12, "username": "jack", "limit": 2, "idempotency_key": "api-submit-1"},
    )
    assert duplicate.status_code == 409
    assert duplicate.json()["detail"]["code"] == "duplicate_live_request"
    assert len(calls) == 2

    cooldown = client.post(
        "/api/v1/investigations",
        json={"provider_id": "xfetch-api-v1", "approved_credits": 12, "username": "jack", "limit": 2, "idempotency_key": "api-submit-2"},
    )
    assert cooldown.status_code == 409
    assert cooldown.json()["detail"]["code"] == "live_cooldown_active"
    assert len(calls) == 2
    assert len(app.repository.list_investigations()) == 1

    recollect = client.post(
        f"/api/v1/investigations/{inv_id}/collect",
        json={"idempotency_key": "api-collect-1"},
    )
    assert recollect.status_code == 409
    assert recollect.json()["detail"]["code"] == "live_cooldown_active"
    assert len(calls) == 2


def test_live_guard_enforces_budget_limit_before_any_request(tmp_path, monkeypatch):
    app, provider, calls = _mock_live_app(tmp_path, monkeypatch, budget="1")
    with pytest.raises(LiveGuardError) as rejected:
        app.investigate("jack", limit=2, provider_id="xfetch-api-v1", idempotency_key="budget-1")
    assert rejected.value.code == "live_limits_rejected"
    assert calls == []
    assert app.repository.list_investigations() == []

    client = TestClient(create_app(app))
    response = client.post(
        "/api/v1/investigations",
        json={"provider_id": "xfetch-api-v1", "approved_credits": 12, "username": "jack", "limit": 2, "idempotency_key": "budget-2"},
    )
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "live_limits_rejected"
    assert calls == []
    assert app.repository.list_investigations() == []

    # Configurable budget of 2 is accepted but flagged as not an exact cap for item-priced calls.
    monkeypatch.setenv("TARGETFORGE_CREDIT_BUDGET", "2")
    monkeypatch.setenv("TARGETFORGE_LIVE_COOLDOWN_SECONDS", "0")
    app2 = Application.build(
        data_dir=tmp_path / "data",
        db_path=tmp_path / "db.sqlite3",
        reports_dir=tmp_path / "reports",
        extra_providers=[provider],
    )
    preflight = app2.credit_preflight("jack", limit=2, provider_id="xfetch-api-v1")
    assert preflight["limits"]["budget_credits"] == 2
    assert preflight["limits"]["allowed"] is True
    assert preflight["limits"]["exact_cap_enforceable"] is False
    assert any("cannot be enforced as an exact cap" in w for w in preflight["limits"]["warnings"])


def test_live_guard_request_limit_bounds_provider_requests(tmp_path, monkeypatch):
    app, provider, calls = _mock_live_app(tmp_path, monkeypatch, cooldown="0", max_requests="1")
    outcome = app.investigate("jack", limit=2, provider_id="xfetch-api-v1", idempotency_key="limit-1")
    assert outcome.investigation.status.value == "PARTIAL_LIVE_SUCCESS"
    assert outcome.counts["accounts"] == 1
    assert outcome.counts["posts"] == 0
    assert len(calls) == 1
    assert calls[0][0] == "/profiles/by-username/jack"
    assert any("Request limit of 1" in item for item in outcome.run.limitations)


# ---------------------------------------------------------------------------
# 19. Pure credit estimation / ledger logic
# ---------------------------------------------------------------------------
def test_credit_estimate_is_explicit_when_unknown_and_zero_when_blocked_or_fixture():
    ledger = {
        "observations": [
            {"provider": "xfetch-api-v1", "credits_charged": 21, "credits_remaining": 958,
             "retrieved_at": "2026-12-16T23:36:10Z", "verified": True}
        ]
    }
    live = estimate_collection_cost(
        "xfetch-api-v1", limit=10, provider_status="AVAILABLE", eligible=True,
        source_kind="third_party_api_xfetch", ledger=ledger,
    )
    assert live["label"] == "Estimate unavailable"
    assert live["estimate_available"] is False
    assert live["depends_on_returned_items"] is True
    assert live["minimum_credits"] is None and live["maximum_credits"] is None
    assert live["reference_observation"]["credits_charged"] == 21

    blocked = estimate_collection_cost("xfetch-api-v1", limit=10, eligible=False, source_kind="none")
    assert blocked["status"] == "not_available" and "Estimate unavailable" in blocked["label"]

    fixture = estimate_collection_cost(
        "fixture-test-only", limit=4, provider_status="AVAILABLE", eligible=True,
        source_kind="test_fixture_only",
    )
    assert fixture["status"] == "zero_cost" and fixture["minimum_credits"] == 0

    other = estimate_collection_cost(
        "other-live", limit=4, provider_status="AVAILABLE", eligible=True,
        source_kind="third_party_api_other",
    )
    assert other["label"] == "Estimate unavailable" and other["depends_on_returned_items"] is True

    bad = evaluate_live_limits(budget_credits=1, max_requests=2, estimate=live, ledger={})
    assert bad["allowed"] is False and any("at least 2" in error for error in bad["errors"])
    low_balance = evaluate_live_limits(
        budget_credits=None, max_requests=2, estimate=live,
        ledger={"latest_remaining": 1},
    )
    assert low_balance["allowed"] is False and any("below 2" in error for error in low_balance["errors"])
    reduced = evaluate_live_limits(
        budget_credits=None, max_requests=5, estimate=fixture, ledger={"latest_remaining": 3},
    )
    assert reduced["allowed"] is True
    assert reduced["effective_max_requests"] == 3
    assert any("reduced to 3" in warning for warning in reduced["warnings"])

    # A report whose evidence integrity is not VERIFIED contributes no verified totals.
    unverified = build_credit_ledger([
        {
            "investigation": {"investigation_id": "inv_x", "provider": "xfetch-api-v1"},
            "evidence_integrity": {"status": "FAILED"},
            "evidence": [{"evidence_id": "ev_1", "provider": "xfetch-api-v1"}],
            "collection": {"credit_usage": {"requests": [{
                "evidence_id": "ev_1", "endpoint": "/x", "credits_charged": 21,
                "credits_remaining": 10, "retrieved_at": "2026-01-01T00:00:00Z",
                "credits_source": "retained_response_meta", "credits_explicit": False,
            }]}},
        }
    ])
    assert unverified["total_verified_charged"] is None
    assert unverified["latest_remaining"] is None
    assert unverified["observations"][0]["verified"] is False


def test_dashboard_fresh_confirmation_for_changed_request(historical: HistoricalEnv, monkeypatch):
    monkeypatch.setenv("XFETCH_API_KEY", SENTINEL_KEY)
    at = _dashboard(historical, monkeypatch)
    at.session_state["page_selector"] = "New Investigation"
    at.run()
    at.selectbox(key="new_provider").set_value("xfetch-api-v1").run()
    at.text_input(key="new_username").set_value("https://x.com/jack").run()
    assert any("<b>Input</b>" in m.value and ">https://x.com/jack</span>" in m.value
               and ">@jack</span>" in m.value for m in at.markdown)
    for widget_key, value in (("new_limit", 8), ("new_scope", "Review"), ("new_username", "jack2")):
        at.checkbox(key="new_live_confirm").check().run()
        assert not next(b for b in at.button if b.label.startswith("Start live investigation")).disabled
        widget = next(w for w in [*at.number_input, *at.text_area, *at.text_input] if w.key == widget_key)
        widget.set_value(value).run()
        assert not at.exception
        assert not at.checkbox(key="new_live_confirm").value
        assert next(b for b in at.button if b.label.startswith("Start live investigation")).disabled
    at.checkbox(key="new_live_confirm").check().run()
    at.selectbox(key="new_provider").set_value("x-live-blocked").run()
    assert not at.exception
    assert not any(w.key == "new_live_confirm" for w in at.checkbox)
    at.selectbox(key="new_provider").set_value("xfetch-api-v1").run()
    assert not at.exception
    assert not at.checkbox(key="new_live_confirm").value
    assert historical.net_calls == []


def test_dashboard_blocked_provider_and_invalid_input(historical: HistoricalEnv, monkeypatch):
    monkeypatch.delenv("XFETCH_API_KEY", raising=False)
    at = _dashboard(historical, monkeypatch)
    at.session_state["page_selector"] = "New Investigation"
    at.run()
    at.text_input(key="new_username").set_value("https://x.com/jack").run()
    assert not at.exception
    assert at.selectbox(key="new_provider").value is None  # "Auto — first permitted provider"
    assert any(option.startswith("twscrape") for option in at.selectbox(key="new_provider").options)
    assert not any(w.key == "new_live_confirm" for w in at.checkbox)
    assert any("<b>Input</b>" in m.value and m.value.count("https://x.com/jack") == 2 for m in at.markdown)
    assert any(b.label.startswith("Open stored (0 credits)") for b in at.button)
    at.text_input(key="new_username").set_value("invalid handle").run()
    assert not at.exception and at.error
    assert not any(b.label.startswith(("Open stored", "Start live", "Record investigation")) for b in at.button)
    assert historical.net_calls == []


def test_dashboard_filters_use_corrected_post_kinds(historical: HistoricalEnv, monkeypatch):
    at = _dashboard(historical, monkeypatch)
    at.session_state["page_selector"] = "Profile & Posts"
    at.run()
    for kind, count in (("repost", 5), ("quote", 1), ("repost_of_quote", 4), ("All", 10)):
        at.selectbox(key=f"post_kind_{HIST_ID}").set_value(kind).run()
        assert not at.exception
        assert any(f"Showing {count} of 10" in c.value for c in at.caption)
    at.text_input(key=f"post_query_{HIST_ID}").set_value("no-matching-post-expected").run()
    assert any("Showing 0 of 10" in c.value for c in at.caption)
    assert historical.net_calls == []
