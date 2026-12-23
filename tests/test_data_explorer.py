"""Only local temporary stores and TestClient. No network approvals for real subjects."""

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from targetforge_x.api.app import create_app
from targetforge_x.evidence.hashing import sha256_bytes
from targetforge_x.imports.twscrape_import import NETWORK_DATASETS, TwscrapeImportError
from tests.test_twscrape_import import build_artifact, make_app, do_import


def setup(app, artifact=None):
    result = do_import(app, artifact or build_artifact())
    iid = result["investigation_id"]
    return TestClient(create_app(app)), "/api/v1/investigations/" + iid + "/explorer"


def test_combined_and_direction_routes_do_not_release_hidden_data(tmp_path):
    app = make_app(tmp_path)
    doc = build_artifact()
    doc["data"]["followers"][0]["displayname"] = "PRIVATE_SAMPLE_SENTINEL"
    doc["raw"]["followers"]["private"] = "RAW_SAMPLE_SENTINEL"
    doc["raw"]["about"]["followed_by"] = True
    doc["raw"]["VerifiedFollowers"] = ["RAW_SAMPLE_SENTINEL"]
    doc["followers"] = ["PRIVATE_SAMPLE_SENTINEL"]
    client, url = setup(app, doc)
    menu = client.get(url).json()
    assert menu["normalized"] == 5
    assert menu["appearances"] > menu["unique"] == 5
    assert len(menu["memberships"]["2000000000000000002"]) >= 2
    for group in ("data", "raw"):
        for key in NETWORK_DATASETS:
            path = f"{url}/{group}.{key}"
            assert client.get(path, headers={"X-Approval": "true"}).status_code == 403
            assert client.get(path + "?download=1&inspect=true").status_code == 403
    for section in ("original", "raw", "raw.about", "normalized.interactions"):
        response = client.get(url + "/" + section + "?download=true")
        assert response.status_code == 200
        assert (
            "SAMPLE_SENTINEL" not in response.text
            and "followed_by" not in response.text
        )
        assert "no-store" in response.headers["cache-control"]
    whole = client.get(url + "/original").json()
    assert not set(NETWORK_DATASETS).intersection(whole["raw"])
    assert not set(NETWORK_DATASETS).intersection(whole["data"])
    assert client.get(url + "/raw.followers.0").status_code == 404
    assert client.get(url + "/raw.VerifiedFollowers").status_code == 404
    assert client.get(url + "/followers").status_code == 404
    assert client.post(url + "/review/posts").status_code == 404


def test_decisions_bind_to_source_and_do_not_inherit_collection_rights(
    tmp_path, monkeypatch
):
    app = make_app(tmp_path)
    client, url = setup(app)
    path = url + "/data.followers"
    from targetforge_x.imports.dataset_review import confirm_document

    request = client.post(
        url + "/review/followers?request_export=true",
        json={"inspect": True, "export": True},
    )
    assert request.status_code == 202
    event = request.json()
    assert client.get(path).status_code == 403
    assert event["action"] == "review_requested"
    decisions = tmp_path / "decisions.json"
    scopes = tmp_path / "legacy.json"
    monkeypatch.setenv("TARGETFORGE_DATASET_REVIEWS", str(decisions))
    now = datetime.now(timezone.utc)
    grant = dict(
        event,
        inspect=True,
        export=False,
        reviewer="Unit test",
        document_ref="TEST-ONLY",
        approved_at=(now - timedelta(minutes=1)).isoformat(),
        expires_at=(now + timedelta(minutes=5)).isoformat(),
    )
    decisions.write_text(json.dumps([grant]))
    assert client.get(path).status_code == 403
    scopes.write_text(json.dumps({"smoketest": {"followers": True, "following": True}}))
    monkeypatch.setenv("TARGETFORGE_NETWORK_AUTHORIZATION", str(scopes))
    assert client.get(path).status_code == 403
    confirm_document(
        app.settings.data_dir,
        event["receipt"],
        prompt=lambda _: "VERIFY " + event["receipt"],
    )
    assert client.get(path).json()[0]["username"] == "follower1"
    assert client.get(url + "/raw.followers").status_code == 200
    assert client.get(path + "?download=1").status_code == 403
    assert client.get(url + "/data.following").status_code == 403
    assert "follower1" not in client.get(url + "/original?download=true").text
    decisions.write_text(json.dumps([dict(grant, export=True)]))
    assert client.get(path + "?download=true").status_code == 403
    confirm_document(
        app.settings.data_dir,
        event["receipt"],
        prompt=lambda _: "VERIFY " + event["receipt"],
    )
    assert client.get(path + "?download=true").json()[0]["username"] == "follower1"
    events = [
        json.loads(p.read_bytes())
        for p in (app.settings.data_dir / "dataset-review").glob("*.json")
    ]
    assert {e["action"] for e in events} == {
        "inspect",
        "export",
        "review_requested",
        "operator_verified",
    }
    assert "follower1" not in json.dumps(events)
    for override in (
        {"source_sha256": "0" * 64},
        {"investigation_id": "inv_other"},
        {"target": "other"},
        {"expires_at": now.isoformat()},
        {"reviewer": ""},
        {"document_ref": ""},
        {"inspect": "true"},
    ):
        decisions.write_text(json.dumps([{**grant, **override}]))
        assert client.get(path).status_code == 403
    decisions.write_text("broken")
    assert client.get(path).status_code == 403


def test_import_permission_does_not_leak_through_graph_reports_or_evidence(tmp_path):
    app = make_app(tmp_path)
    iid = do_import(
        app, build_artifact(), authorization={"smoketest": {"followers": True}}
    )["investigation_id"]
    client = TestClient(create_app(app))
    base = "/api/v1/investigations/" + iid
    record = next(
        e
        for e in app.repository.list_evidence(iid)
        if e.request_metadata["dataset"] == "followers"
    )
    for path in (
        "/report",
        "/network",
        "/graph",
        "/dataset-exports/full_investigation",
        "/dataset-exports/authorized_followers",
        "/explorer/original",
        "/posts",
    ):
        response = client.get(base + path)
        assert response.status_code == 200 and "follower1" not in response.text
    assert client.get(base + "/evidence/" + record.evidence_id).status_code == 403
    assert client.get(base + "/reports/import_manifest.json").status_code == 403


def test_tamper_with_file_or_manifest_blocks_explorer(tmp_path):
    app = make_app(tmp_path)
    client, url = setup(app)
    iid = url.split("/")[-2]
    record = next(
        e
        for e in app.repository.list_evidence(iid)
        if e.request_metadata["dataset"] == "source_artifact"
    )
    app.evidence.resolve_path(record).write_bytes(b"{}")
    assert client.get(url).status_code == 409
    assert client.get(url + "/data.profile?download=true").status_code == 409


@pytest.mark.parametrize(
    "field", ["sessionToken", "account_pool", "apiKey", "authToken", "cookie"]
)
def test_nested_credential_fields_refused(tmp_path, field):
    app = make_app(tmp_path)
    artifact = build_artifact()
    artifact["data"]["profile"]["raw_extra"][field] = "unit-test"
    with pytest.raises(TwscrapeImportError):
        do_import(app, artifact)
    assert not app.repository.list_investigations()


def test_exact_retained_source_sections_and_normalized_ids(tmp_path):
    path = (
        Path.home() / "Documents/TargetForge-twscrape-test/results/black1hp_live.json"
    )
    if not path.is_file() or sha256_bytes(path.read_bytes()) != (
        "dbe7282ee8758bb18997cbf3bc067837b7b886c513c8435accddc89ad1c83948"
    ):
        pytest.skip("Optional private snapshot not available")
    app = make_app(tmp_path)
    source = path.read_bytes()
    iid = app.import_twscrape_aggregate(source, filename=path.name)["investigation_id"]
    doc = json.loads(source)
    client = TestClient(create_app(app))
    url = "/api/v1/investigations/" + iid + "/explorer"
    menu = client.get(url).json()
    assert menu["source"]["sha256"] == sha256_bytes(source)
    assert (menu["appearances"], menu["unique"], menu["normalized"]) == (93, 42, 42)
    sections = {s["key"]: s for s in menu["sections"]}
    assert sections["metadata"]["count"] is None
    assert sections["errors"]["count"] == 0
    for group in ("raw", "data"):
        for key in doc[group]:
            section = group + "." + key
            assert section in sections
            if key in NETWORK_DATASETS:
                assert sections[section]["status"] == "restricted"
                assert client.get(url + "/" + section).status_code == 403
            elif group == "data":
                assert (
                    client.get(url + "/" + section + "?download=true").json()
                    == doc[group][key]
                )
    for key in (
        "metadata",
        "provenance",
        "reported_totals",
        "collection_status",
        "errors",
    ):
        assert client.get(url + "/" + key).json() == doc[key]
    assert set(menu["memberships"]) == {
        p["post_id"] for p in client.get(url + "/normalized.posts").json()
    }
    assert len(client.get(url + "/normalized.interactions").json()) == 108
    assert len(app.repository.list_investigations()) == 1
