"""Offline tests with the Tier 0 metadata-only envelope. No real profiles in Git."""

import io
import json
import zipfile

import pytest
from PIL import Image
from streamlit.testing.v1 import AppTest

from targetforge_x.imports import companion as xc
from targetforge_x.imports.exports import exports
from targetforge_x.imports.store import Upload, preview
from targetforge_x.network.evidence import digest
from tests.test_phase13_dashboard_api import DASHBOARD_APP, _page_radio
from tests.test_phase19_companion import USER, authorize, line, scope

pytest_plugins = ("tests.test_phase19_companion",)

URL = "https://x.com/lab19"
PARTIAL = dict(
    kind="user",
    id="lab19",
    uri="x://user/lab19",
    username="Lab19",
    name="Example",
    description="Metadata | وصف عربي",
    profile_image="https://example.invalid/avatar.jpg",
    tier=0,
    url=URL,
    sources=[URL],
    surfaces=["s8"],
    metrics={},
    entities={},
    missed=[
        xc.PARTIAL_NOTE,
        "s2: public profile unavailable: widget has no matching profile or timeline author",
    ],
)


def profile(**updates):
    return Upload("profile", "case.json", line([{**PARTIAL, **updates}]))


def test_independent_identity_replay_and_exports(store):
    raw = profile()
    batch = preview(None, [raw])
    iid, sid = store.save(batch, permitted=True)
    r = batch.report
    assert iid.startswith("partial_lab19_") and r["subject_id"] is None and r["completeness"] == "PARTIAL"
    assert r["network"] is r["follow_graph"] is r["content_graph"] is batch.network is None
    assert not r["posts"] and not r["members"] and not r["profile"]["metrics"]
    assert "rest_id" not in r["profile"]
    (item,) = r["evidence"]
    assert item["source_url"] == URL and item["retrieved_at"] is None
    assert item["content_sha256"] == digest(raw.raw)
    assert item["normalized_sha256"] == digest(r["profile"])
    full = preview("91019", [Upload("profile", "p.jsonl", line(USER))])
    full_scope = store.save(full, permitted=True)
    assert full_scope[0] == "import_91019" and full_scope[1] != sid
    with pytest.raises(KeyError):
        store.load(full_scope[0], sid)
    loaded = store.load(iid, sid)
    assert loaded == batch and store.load(*full_scope) == full
    with store.repo.transaction() as db:
        for t in (
            "accounts",
            "investigations",
            "follow_observations",
            "network_snapshots",
            "network_attempts",
        ):
            assert db.execute("SELECT count(*) FROM " + t).fetchone()[0] == 0
    out = exports(loaded)
    assert json.loads(out["json"]) == r
    assert b"PARTIAL" in out["csv"] and "وصف عربي" in out["csv"].decode()
    assert out["pdf"].startswith(b"%PDF")
    with zipfile.ZipFile(io.BytesIO(out["zip"])) as archive:
        assert archive.read("evidence/profile/subject/case.json") == raw.raw
        assert json.loads(archive.read("manifest.json"))["canonical_report_sha256"] == batch.seal


@pytest.mark.parametrize(
    "change",
    [
        {"username": "wrong"},
        {"id": "other"},
        {"url": "https://x.com/wrong"},
        {"url": URL + "?as=someone"},
        {"url": "https://twitter.com/lab19"},
        {"sources": ["https://example.invalid/lab19"]},
        {"sources": []},
        {"sources": [URL, URL]},
        {"name": ""},
        {"rest_id": "91019"},
        {"tier": 1},
        {"surfaces": ["s2"]},
        {"protected": True},
        {"role": "follower"},
        {"profile_image": "file:///private/test.jpg"},
        {"api_key": "unsafe"},
    ],
)
def test_partial_rejects_malformed_profiles(change):
    with pytest.raises(ValueError):
        preview(None, [profile(**change)])


@pytest.mark.parametrize("kind", ["timeline", "media", "followers", "following", "photo", "profile"])
def test_no_network_or_cross_scope(kind):
    with pytest.raises(ValueError):
        preview(None, [profile(), Upload(kind, "x.json", line(USER), "91019")])
    with pytest.raises(ValueError):
        preview("91019", [profile()])
    with pytest.raises(ValueError):
        xc.Scope(handle="lab19", subject="", operation="profile", limit=1)


@pytest.mark.parametrize(
    "column", ["raw", "normalized_sha256", "content_sha256", "metadata_sha256", "report_json"]
)
def test_partial_evidence_tamper(store, column):
    ids = store.save(preview(None, [profile()]), permitted=True)
    table = "import_snapshots" if column == "report_json" else "import_files"
    with store.repo.transaction() as db:
        db.execute(
            f"UPDATE {table} SET {column}=?", (profile(name="Changed").raw if column == "raw" else "{}",)
        )
    with pytest.raises(ValueError, match="verification"):
        store.load(*ids)


def test_local_avatar_verification(store):
    buf = io.BytesIO()
    Image.new("RGB", (8, 8)).save(buf, "PNG")
    pic = Upload("avatar", "avatar.png", buf.getvalue())
    batch = preview(None, [profile(), pic])
    assert store.load(*store.save(batch, permitted=True)) == batch
    assert batch.report["avatar"]["sha256"] == digest(pic.raw)
    assert batch.report["evidence"][0]["source_url"] is None
    with pytest.raises(ValueError):
        preview(None, [profile(), Upload("avatar", "avatar.jpg", b"not an image")])


def test_approved_guard2_partial_is_not_numeric(store, monkeypatch):
    token = authorize(store, monkeypatch)
    raw = line(dict(PARTIAL, missed=[xc.PARTIAL_NOTE]))
    monkeypatch.setattr(xc, "_run", lambda *_: raw)
    batch = xc.collect(store, scope(), approval=token)
    assert batch.report["subject_id"] is None and batch.network is None
    assert batch.report["companion"]["version"] == "0.5.0-guard2"
    assert batch.report["completeness"] == "PARTIAL"
    assert batch.report["evidence"][0]["format"] == "jsonl"
    assert batch.files[0].raw == raw
    assert store.load(*store.index()[0][:2]) == batch
    with pytest.raises(ValueError):
        xc.collect(store, scope(), approval=token)


def test_legacy_full_receipt_replay_and_guard2_origin(store, monkeypatch):
    authorize(store, monkeypatch)
    review = xc.preflight(store, scope())
    now = xc._now()
    receipt = xc.Receipt(
        version="0.5.0-guard1", review=review, started_at=now, finished_at=now
    ).model_dump(mode="json")
    batch = preview("91019", [Upload("profile", "profile.jsonl", line(USER))], companion=receipt)
    assert store.load(*store.save(batch, permitted=True)) == batch
    for version, missed in [
        ("0.5.0-guard1", [xc.PARTIAL_NOTE]),
        ("0.5.0-guard2", []),
        ("0.5.0-guard2", ["unknown"]),
    ]:
        with pytest.raises(ValueError):
            preview(
                None,
                [Upload("profile", "profile.jsonl", line(dict(PARTIAL, missed=missed)))],
                companion=dict(receipt, version=version),
            )


@pytest.mark.parametrize(
    "code,reason,message",
    [
        (1, "public profile unavailable: HTTP 403 Forbidden", "Access restricted"),
        (1, "public profile unavailable: HTTP 404 Not Found", "Inconclusive"),
        (1, "no identity", "Inconclusive"),
        (4, "", "Access restricted"),
        (5, "", "Rate limited"),
        (6, "", "reported not found"),
        (8, "", "Network"),
    ],
)
def test_classification(code, reason, message):
    assert message in str(xc._failure(code, line(dict(kind="error", reason=reason, code=code))))


def test_partial_app(store, monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("No live or companion actions during local review")

    monkeypatch.setattr(xc, "_run", forbidden)
    monkeypatch.setattr(xc, "preflight", forbidden)
    at = AppTest.from_file(str(DASHBOARD_APP), default_timeout=30).run()
    at.toggle(key="local_upload").set_value(True).run()
    at.toggle(key="partial_upload").set_value(True).run()
    assert not any(t.key == "local_subject" for t in at.text_input)
    at.file_uploader(key="partial_json").set_value(
        ("profile.json", profile().raw, "application/json")
    ).run()
    next(b for b in at.button if b.label.startswith("Validate")).click().run()
    assert not at.exception and not at.error and not store.index()
    assert any("وصف عربي" in t.value for t in at.text)
    assert any("PARTIAL" in w.value for w in at.warning)
    assert not at.get("imgs")
    assert next(b for b in at.button if b.label.startswith("Save")).disabled
    at.checkbox[0].check().run()
    next(b for b in at.button if b.label.startswith("Save")).click().run()
    at.run()
    assert len(store.index()) == 1
    for page in [
        "Network Intelligence",
        "Relationship Graph",
        "Profile & Posts",
        "Evidence & Provenance",
        "Reports & Export",
    ]:
        _page_radio(at).set_value(page).run()
        if page == "Network Intelligence":
            at.radio(key="network_source_None").set_value("Local imports").run()
        else:
            at.toggle(key="local_" + page).set_value(True).run()
        assert not at.exception and not at.error
        assert any("Numeric Account ID: Unknown" in t.value for t in at.text)
        assert any("Posts: Not collected" in t.value for t in at.text)
        if page in ("Relationship Graph", "Network Intelligence"):
            assert any("No graph available" in i.value for i in at.info)
    next(t for t in at.toggle if t.label == "Prepare downloads").set_value(True).run()
    assert not at.exception and len(at.get("download_button")) == 4
