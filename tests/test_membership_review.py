"""Stored membership review never needs a provider or real member records."""

import json
import sys
from datetime import datetime, timedelta, timezone

import pytest

from targetforge_x.imports.dataset_review import main, confirm_document
from targetforge_x.imports.network_permissions import NETWORK_DATASETS
from tests.test_data_explorer import setup, make_app, build_artifact


@pytest.mark.parametrize("direction", NETWORK_DATASETS)
def test_receipt_and_review_scope(tmp_path, monkeypatch, direction, capsys):
    app = make_app(tmp_path)
    doc = build_artifact()
    doc["data"][direction][0]["displayname"] = "TEST MEMBER ONLY"
    avatar = "https://pbs.twimg.com/profile_images/123/synthetic_normal.jpg"
    doc["data"][direction][0]["profileImageUrl"] = avatar
    client, url = setup(app, doc)
    dataset = url + "/data." + direction
    raw = url + "/raw." + direction
    previews = dataset + "?previews=true"
    request_url = url + "/review/" + direction

    def access():
        return next(
            x["access"]
            for x in client.get(url).json()["sections"]
            if x["key"] == "data." + direction
        )

    assert access()["stage"] == "request"
    req = client.post(request_url).json()
    receipt = req["receipt"]
    assert access()["stage"] == "documents"
    pending = access()
    assert any("not configured" in x for x in pending["missing"])
    assert any(f"@smoketest / {direction}" in x for x in pending["missing"])
    assert any("document_ref" in x for x in pending["missing"])
    packet = client.get(request_url + "/" + receipt)
    assert packet.status_code == 200
    assert packet.json()["scope"] == access()["scope"]
    assert packet.json()["requested_access"] == ["inspect"]
    assert pending["basis_requirement"] in packet.json()["reviewer_instructions"]
    assert "inspect this stored sample" in pending["basis_requirement"]
    assert "no-store" in packet.headers["cache-control"]
    assert "attachment" in packet.headers["content-disposition"]
    assert "TEST MEMBER ONLY" not in packet.text
    assert not {"inspect", "export", "document_ref", "reviewer"}.intersection(
        packet.json()
    )
    assert client.get(request_url + "/" + ("a" * 32)).status_code == 404
    for other in NETWORK_DATASETS:
        if other != direction:
            assert (
                client.get(url + "/review/" + other + "/" + receipt).status_code == 404
            )
    assert client.get(dataset).status_code == 403
    assert client.get(raw).status_code == 403
    assert client.get(previews).status_code == 403
    decisions = tmp_path / "decisions.json"
    grants = tmp_path / "directions.json"
    monkeypatch.setenv("TARGETFORGE_NETWORK_AUTHORIZATION", str(grants))
    monkeypatch.setenv("TARGETFORGE_DATASET_REVIEWS", str(decisions))
    monkeypatch.setenv("TARGETFORGE_DATA_DIR", str(app.settings.data_dir))
    monkeypatch.setattr(sys, "argv", ["dataset_review", "--check", receipt])
    with pytest.raises(SystemExit):
        main()
    assert "unreadable" in capsys.readouterr().err
    grants.write_text(json.dumps({"smoketest": {direction: True}}))
    decisions.write_text(json.dumps([packet.json()]))
    assert client.get(dataset).status_code == 403
    now = datetime.now(timezone.utc)
    grant = dict(
        **packet.json()["scope"],
        receipt=receipt,
        inspect=True,
        export=False,
        reviewer="Test only",
        document_ref="Synthetic decision",
        approved_at=now.isoformat(),
        expires_at=(now + timedelta(minutes=2)).isoformat(),
    )
    for rows in (
        [grant, grant],
        [dict(grant, export=True)],
        [dict(grant, source_sha256="0" * 64)],
    ):
        decisions.write_text(json.dumps(rows))
        assert client.get(dataset).status_code == 403
        assert access()["stage"] == "documents"
    decisions.write_text(json.dumps([grant]))
    root = app.settings.data_dir / "dataset-review"
    before = {f.name: f.read_bytes() for f in root.iterdir()}
    main()
    assert "verification is pending" in capsys.readouterr().out
    assert before == {f.name: f.read_bytes() for f in root.iterdir()}
    assert access()["stage"] == "operator_verification"
    assert client.get(dataset).status_code == 403
    confirm_document(
        app.settings.data_dir, receipt, prompt=lambda _: "VERIFY " + receipt
    )
    main()
    assert "verification recorded" in capsys.readouterr().out
    assert access()["stage"] == "verified"
    assert client.get(dataset).json()[0]["displayname"] == "TEST MEMBER ONLY"
    assert client.get(raw).status_code == 200
    preview = client.get(previews)
    assert preview.json() == {
        "decision_id": access()["decision_id"],
        "avatars": [avatar],
    }
    assert "no-store" in preview.headers["cache-control"]
    assert client.get(previews + "&download=true").status_code == 403
    assert client.get(raw + "?previews=true").status_code == 403
    assert client.get(url + "/data.profile?previews=true").status_code == 403
    events = [json.loads(p.read_bytes()) for p in root.glob("*.json")]
    assert any(
        e.get("section") == f"data.{direction}.previews" and e["action"] == "inspect"
        for e in events
    )
    assert avatar not in json.dumps(events)
    for path in (dataset, raw):
        assert client.get(path + "?download=true").status_code == 403
    for other in NETWORK_DATASETS:
        if other != direction:
            assert client.get(url + "/data." + other).status_code == 403
    for path in (
        "/network",
        "/graph",
        "/report",
        "/explorer/original",
        "/explorer/raw",
        "/dataset-exports/full_investigation",
        "/media-gallery",
    ):
        res = client.get(url.removesuffix("/explorer") + path)
        assert res.status_code == 200
        assert "TEST MEMBER ONLY" not in res.text
        assert avatar not in res.text
    grants.write_text("{}")
    assert client.get(dataset).status_code == 403
    assert client.get(raw).status_code == 403
    assert client.get(previews).status_code == 403
    assert all(record.valid for record in app.verify_evidence(url.split("/")[-2]))


def test_member_images_are_scoped_to_public_unsigned_avatar_paths():
    from targetforge_x.api.explorer import member_preview

    image = "https://pbs.twimg.com/profile_images/123/avatar.jpg"
    row = {"profileImageUrl": image, "protected": False}
    assert member_preview(row) == image
    for changes in (
        {"protected": True},
        {"protected": None},
        {"placeholder_author": True},
        {"profileImageUrl": image + "?Signature=private"},
        {"profileImageUrl": "https://pbs.twimg.com/media/other.jpg"},
        {"profileImageUrl": "https://example.org/profile_images/id.png"},
    ):
        assert member_preview({**row, **changes}) is None
    assert member_preview({"profileImageUrl": image}) is None
    assert member_preview(None) is None
