"""Approval checks use synthetic data in isolated temporary stores only."""

import json
from datetime import datetime, timedelta, timezone

import pytest

from targetforge_x.imports.dataset_review import confirm_document
from targetforge_x.imports.network_permissions import NETWORK_DATASETS
from tests.test_data_explorer import setup
from tests.test_twscrape_import import build_artifact, make_app, user_row


def case(tmp_path, monkeypatch, direction, *, request_export=False):
    app = make_app(tmp_path)
    doc = build_artifact()
    doc["data"][direction] = [
        user_row(str(1710000000000000000 + i), f"sample{i}", f"حساب {i}")
        for i in range(10)
    ]
    client, url = setup(app, doc)
    response = client.post(
        f"{url}/review/{direction}", params={"request_export": request_export}
    )
    assert response.status_code == 202
    event = response.json()
    receipt = event["receipt"]
    scopes = tmp_path / "test-scopes.json"
    scopes.write_text(
        json.dumps({"smoketest": {key: True for key in NETWORK_DATASETS}})
    )
    decisions = tmp_path / "test-decisions.json"
    monkeypatch.setenv("TARGETFORGE_NETWORK_AUTHORIZATION", str(scopes))
    monkeypatch.setenv("TARGETFORGE_DATASET_REVIEWS", str(decisions))
    now = datetime.now(timezone.utc)
    grant = {
        k: event[k]
        for k in ("investigation_id", "target", "receipt", "source_sha256", "dataset")
    }
    grant.update(
        reviewer="Test reviewer",
        document_ref="SYNTHETIC-TEST",
        inspect=True,
        export=request_export,
        approved_at=(now - timedelta(seconds=10)).isoformat(),
        expires_at=(now + timedelta(hours=1)).isoformat(),
    )
    decisions.write_text(json.dumps([grant]))
    return app, client, url, receipt, decisions, grant


@pytest.mark.parametrize("direction", NETWORK_DATASETS)
def test_bound_decision_and_revocation(tmp_path, monkeypatch, direction):
    app, client, url, receipt, decisions, grant = case(tmp_path, monkeypatch, direction)
    path = f"{url}/data.{direction}"
    raw = f"{url}/raw.{direction}"
    assert client.get(path).status_code == client.get(raw).status_code == 403
    with pytest.raises(ValueError, match="cancelled"):
        confirm_document(app.settings.data_dir, receipt, prompt=lambda _: "no")
    assert client.get(path).status_code == 403
    event = confirm_document(
        app.settings.data_dir, receipt, prompt=lambda _: "VERIFY " + receipt
    )
    assert event["action"] == "operator_verified" and event["request_id"] == receipt
    sections = {row["key"]: row for row in client.get(url).json()["sections"]}
    meta = sections["data." + direction]
    assert meta["access"]["request"]["receipt"] == receipt
    assert meta["sample_size"] == meta["count"] == 10
    assert (
        meta["reported_total"]
        == {"followers": 10, "following": 5, "verified_followers": None}[direction]
    )
    assert client.get(raw).status_code == 200
    rows = client.get(path).json()
    assert [x["username"] for x in rows] == [f"sample{i}" for i in range(10)]
    assert (
        rows[9]["displayname"] == "حساب 9"
        and rows[9]["id_str"] == "1710000000000000009"
    )
    for endpoint in (path, raw):
        assert client.get(endpoint + "?download=true").status_code == 403
    for key in set(NETWORK_DATASETS) - {direction}:
        assert client.get(url + "/data." + key).status_code == 403
    for suffix in ("/original", "/raw", "/normalized.interactions"):
        assert "sample9" not in client.get(url + suffix).text
    base = url.removesuffix("/explorer")
    for suffix in (
        "/network",
        "/graph",
        "/report",
        "/dataset-exports/full_investigation",
    ):
        assert "sample9" not in client.get(base + suffix).text
    decisions.write_text(json.dumps([dict(grant, export=True)]))
    with pytest.raises(ValueError, match="viewing only"):
        confirm_document(
            app.settings.data_dir, receipt, prompt=lambda _: "VERIFY " + receipt
        )
    assert client.get(path).status_code == 403
    decisions.write_text(json.dumps([grant]))
    monkeypatch.delenv("TARGETFORGE_NETWORK_AUTHORIZATION")
    assert client.get(path).status_code == 403


def test_receipt_replay_and_ambiguity_denied(tmp_path, monkeypatch):
    app, client, url, receipt, decisions, grant = case(
        tmp_path, monkeypatch, "followers", request_export=True
    )
    other = client.post(url + "/review/following?request_export=true").json()["receipt"]
    for document in (
        [grant, grant],
        [dict(grant, receipt=other)],
        [dict(grant, receipt="../bad")],
        [dict(grant, export="true")],
        [{k: v for k, v in grant.items() if k != "export"}],
        [dict(grant, approved_at="2020-05-06")],
    ):
        decisions.write_text(json.dumps(document))
        with pytest.raises(ValueError):
            confirm_document(
                app.settings.data_dir, receipt, prompt=lambda _: "VERIFY " + receipt
            )
        assert client.get(url + "/data.followers").status_code == 403
    decisions.write_text(json.dumps([grant]))

    def change(_):
        decisions.write_text(json.dumps([dict(grant, document_ref="CHANGED")]))
        return "VERIFY " + receipt

    with pytest.raises(ValueError, match="changed"):
        confirm_document(app.settings.data_dir, receipt, prompt=change)
    assert client.get(url + "/data.followers").status_code == 403


def test_local_inspection_requires_consistent_confirmation_until_expiry(
    tmp_path, monkeypatch
):
    from targetforge_x.imports import dataset_review

    app, client, url, receipt, decisions, grant = case(
        tmp_path, monkeypatch, "following"
    )
    root = app.settings.data_dir / "dataset-review"
    event = confirm_document(
        app.settings.data_dir, receipt, prompt=lambda _: "VERIFY " + receipt
    )
    path = url + "/data.following"
    proof = root / ("verified-" + event["decision_id"] + ".json")
    # The reviewer reference is local. No platform-specific certificate or live permission.
    assert client.get(path).status_code == 200
    assert client.get(path + "?download=true").status_code == 403
    for change in (
        {"inspect": False},
        {"export": True},
        {"expires_at": grant["approved_at"]},
        {"at": grant["expires_at"]},
        {"at": None},
    ):
        proof.write_text(json.dumps({**event, **change}))
        assert client.get(path).status_code == 403
    proof.write_text(json.dumps(event))
    end = datetime.fromisoformat(grant["expires_at"])
    monkeypatch.setattr(dataset_review, "now", lambda: end - timedelta(microseconds=1))
    assert client.get(path).status_code == 200
    monkeypatch.setattr(dataset_review, "now", lambda: end)
    for route in (
        path,
        path + "?previews=true",
        url + "/raw.following",
        path + "?download=true",
    ):
        assert client.get(route).status_code == 403
    entry = next(
        s for s in client.get(url).json()["sections"] if s["key"] == "data.following"
    )
    assert not entry["access"]["inspect"]
    assert any("expired" in msg for msg in entry["access"]["missing"])
    events = [json.loads(f.read_bytes()) for f in root.glob("*.json")]
    inspections = [r for r in events if r["action"] == "inspect"]
    assert len(inspections) == 2
    for logged in inspections:
        assert logged["request_id"] == receipt
        assert logged["decision_id"] == event["decision_id"]
        assert logged["section"] == "data.following"
        assert logged["source_sha256"] == grant["source_sha256"]
    assert not any(row["action"] == "export" for row in events)
    assert "sample0" not in json.dumps(events)
