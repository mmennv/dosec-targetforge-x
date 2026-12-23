"""Verification UI contract. Only synthetic files inside the test store are mutated."""

from datetime import datetime
import hashlib

import pytest
from tests.test_data_explorer import setup, make_app, build_artifact
from targetforge_x.evidence.hashing import canonical_json_bytes, sha256_bytes
from targetforge_x.evidence.status import evidence_rows
from targetforge_x.reporting.gallery import build_gallery


def get_search(rows):
    return next(e for e in rows if e["endpoint"] == "SearchTimeline")


def example():
    doc = build_artifact()
    doc["raw"]["search"]["to_target"]["pages"] = [
        {
            "user": {
                "rest_id": "12345",
                "core": {"screen_name": "test_actor"},
                "avatar": {
                    "image_url": "https://pbs.twimg.com/profile_images/12345/example.jpg"
                },
            }
        }
    ]
    declared = doc["provenance"]["mentions_received"]
    declared["raw_payload_sha256"] = sha256_bytes(
        canonical_json_bytes(doc["raw"]["search"])
    )
    declared["subqueries"]["to_target"]["raw_payload_sha256"] = sha256_bytes(
        canonical_json_bytes(doc["raw"]["search"]["to_target"]["pages"])
    )
    return doc


def test_source_match_and_current_status_across_views(tmp_path):
    app = make_app(tmp_path)
    doc = example()
    client, url = setup(app, doc)
    base = url.removesuffix("/explorer")
    iid = base.split("/")[-1]
    before = app.report(iid)
    row = get_search(client.get(url + "/normalized.evidence").json())
    eid = row["evidence_id"]
    rec = app.repository.get_evidence(iid, eid)
    digest = hashlib.sha256(app.evidence.resolve_path(rec).read_bytes()).hexdigest()
    assert row["verification_status"] == "UNVERIFIED"
    status = row["current_verification"]
    assert status["stored_status"] == "UNVERIFIED"
    assert status["actual_sha256"] == digest == rec.content_sha256
    assert (
        status["file_integrity"]
        == status["metadata_integrity"]
        == status["integrity"]
        == "VERIFIED"
    )
    assert status["normalized_integrity"] == "NOT_CHECKED"
    assert status["provenance"] == "VERIFIED" and status["retrieval"] == "REPORTED_2XX"
    gallery = client.get(base + "/media-gallery").json()
    item = next(
        i
        for i in gallery["items"]
        if i["original_url"] and "example.jpg" in i["original_url"]
    )
    assert item["evidence_ids"] == [eid]
    (obs,) = item["observations"]
    assert obs["account_id"] == "12345" and obs["username"] == "test_actor"
    assert obs["path"] == "raw.search.to_target.pages[0].user.avatar.image_url"
    assert (
        obs["source_pointer"] == "/raw/search/to_target/pages/0/user/avatar/image_url"
    )
    assert obs["relationship"] == "response_field"
    records = client.get(base + "/evidence").json()
    for check in (
        status,
        gallery["evidence"][eid]["current_verification"],
        get_search(records["evidence"])["current_verification"],
        client.post(base + "/evidence/verify").json()["records"][eid],
    ):
        assert datetime.fromisoformat(check["checked_at"]).tzinfo is not None
        assert {**check, "checked_at": None} == {**status, "checked_at": None}
    assert before["evidence"] == app.report(iid)["evidence"]
    assert app.evidence.resolve_path(rec).is_relative_to(tmp_path)
    assert (
        hashlib.sha256(app.evidence.resolve_path(rec).read_bytes()).hexdigest()
        == digest
    )


@pytest.mark.parametrize("mode", ["missing", "hash"])
def test_reported_http_200_cannot_override_file_failure(tmp_path, mode):
    app = make_app(tmp_path)
    client, url = setup(app, example())
    base = url.removesuffix("/explorer")
    iid = base.split("/")[-1]
    record = next(
        e for e in app.repository.list_evidence(iid) if e.endpoint == "SearchTimeline"
    )
    path = app.evidence.resolve_path(record)
    if mode == "missing":
        path.unlink()
    else:
        body = path.read_bytes()
        path.write_bytes(b"!" + body[1:])
    row = get_search(client.get(base + "/evidence").json()["evidence"])
    assert row["http_status"] == 200
    status = row["current_verification"]
    assert status["integrity"] == status["file_integrity"] == "FAILED"
    assert status["provenance"] != "VERIFIED"
    assert status["actual_sha256"] != record.content_sha256
    assert ("missing" if mode == "missing" else "mismatch") in status["reason"]
    assert client.get(base + "/media-gallery").status_code == 409
    assert client.get(url + "/normalized.evidence").status_code == 409


@pytest.mark.parametrize("expected", ["INCOMPLETE", "FAILED", "SUBQUERY"])
def test_independent_source_provenance(tmp_path, expected):
    doc = example()
    entry = doc["provenance"]["mentions_received"]
    if expected == "INCOMPLETE":
        del entry["raw_payload_sha256"]
    elif expected == "FAILED":
        entry["raw_payload_sha256"] = "0" * 64
    else:
        entry["subqueries"]["to_target"]["raw_payload_sha256"] = "1" * 64
    client, url = setup(make_app(tmp_path), doc)
    status = get_search(client.get(url + "/normalized.evidence").json())[
        "current_verification"
    ]
    assert status["integrity"] == "VERIFIED"
    assert status["provenance"] == ("FAILED" if expected == "SUBQUERY" else expected)


def test_unchecked_or_wrong_section_never_gets_a_verified_badge(tmp_path):
    app = make_app(tmp_path)
    doc = example()
    _, url = setup(app, doc)
    iid = url.split("/")[-2]
    report = app.report(iid)
    source = app.import_manifest(iid)["source"]
    search = get_search(report["evidence"])
    report["evidence_integrity"]["checks"] = []
    report["evidence"] = evidence_rows(report, doc, source)
    status = get_search(report["evidence"])["current_verification"]
    assert status["integrity"] == "NOT_CHECKED" and status["checked_at"] is None
    assert status["provenance"] != "VERIFIED"
    report = app.report(iid)
    get_search(report["evidence"])["request_metadata"]["section"] = "about"
    report["evidence"] = evidence_rows(report, doc, source)
    g = build_gallery(report, doc, source)
    assert search["evidence_id"] not in g["evidence"]
    row = next(
        i
        for i in g["items"]
        if i["original_url"] and "example.jpg" in i["original_url"]
    )
    assert row["evidence_ids"] == [source["evidence_id"]]
