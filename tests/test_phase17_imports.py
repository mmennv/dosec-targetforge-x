"""Only fictional export rows. No x-cli process, browser credentials or live clients."""

import io
import json
import sqlite3
import zipfile
from dataclasses import replace

import pytest
from PIL import Image

from targetforge_x.application import Application
from targetforge_x.imports.exports import exports
from targetforge_x.imports.schema import MAX_FILE
from targetforge_x.imports.store import Upload, preview, replay
from targetforge_x.network.analytics import build_follow_graph, compare
from targetforge_x.network.evidence import digest
from tests.test_phase13_dashboard_api import DASHBOARD_APP, _page_radio


def user(n, role=None):
    row = dict(
        kind="user",
        id=f"lab{n}",
        username=f"Lab{n}",
        name=f"تجربة {n}",
        rest_id=str(n),
        tier=2,
        url=f"https://x.com/lab{n}",
        metrics={"followers": 9},
    )
    if role:
        row["role"] = role
    return row


def tweet(n, **kwargs):
    return dict(
        kind="tweet",
        id=str(n),
        text="مرحبا 🌐",
        author=user(1),
        metrics={"likes": 0},
        url=f"https://x.com/Lab1/status/{n}",
        **kwargs,
    )


def file(kind, rows, owner=None):
    return Upload(kind, kind + ".json", json.dumps(rows, ensure_ascii=False).encode(), owner)


def data():
    photo = io.BytesIO()
    Image.new("RGB", (12, 9), "blue").save(photo, format="PNG")
    post = tweet(
        100,
        created_at="2025-02-03T00:10:00+02:00",
        sample=True,
        retweeted=dict(tweet(200), author=user(2), quoted=dict(tweet(300), author=user(3))),
        media=[dict(type="photo", key="3_999", url="https://pbs.twimg.com/media/demo.jpg")],
    )
    return [
        file("profile", [user(1)]),
        file("timeline", [post, post]),
        Upload("photo", "100-1.png", photo.getvalue()),
        file("followers", [user(2, "follower"), user(2, "follower"), user(4, "follower")], "1"),
        file("following", [user(2, "following")], "1"),
    ]


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    def deny(*a, **kw):
        pytest.fail("Unexpected network request")

    monkeypatch.delenv("XFETCH_API_KEY", raising=False)
    monkeypatch.setattr("socket.socket.connect", deny)


@pytest.fixture
def app(tmp_path):
    return Application.build(data_dir=tmp_path, db_path=tmp_path / "lab.db", reports_dir=tmp_path / "reports")


def test_round_trip_and_attribution(app):
    b = preview("1", data(), "2025-03-01T00:00:00Z")
    with pytest.raises(ValueError):
        app.imports.save(b)
    assert not app.imports.index()
    scope = app.imports.save(b, permitted=True)
    assert not app.repository.list_investigations()
    assert app.imports.load(*scope) == b
    r = b.report
    assert r["profile"]["name"] == "تجربة 1"
    assert len(r["posts"]) == 3 and r["freshness"]["timeline_entries"] == 1
    first, nested, quote = r["posts"]
    assert first["timeline_actor"]["rest_id"] == "1" and first["original_author"]["rest_id"] == "2"
    assert nested["quoted_post_id"] == quote["id"] and not nested["timeline_entry"]
    assert nested["published_at"] is None and first["metrics"] == {"likes": 0}
    assert (
        r["freshness"]["ranked_sample"]
        and r["freshness"]["newest_publication"] == "2025-02-02T22:10:00+00:00"
    )
    assert r["media"][0]["file"]["mime"] == "image/png" and r["media"][0]["key"] == "3_999"
    assert r["media"][0]["file"]["sha256"] == digest(data()[2].raw)
    edges = r["content_graph"]["edges"]
    assert {e["type"] for e in edges} == {"authored", "quotes", "reposts", "has_media"}
    assert all(set(e["evidence_ids"]) <= {f["evidence_id"] for f in r["evidence"]} for e in edges)
    assert next(e for e in edges if e["type"] == "has_media")["source"] == "post:100"
    with pytest.raises(sqlite3.IntegrityError):
        app.imports.save(b, permitted=True)
    assert app.imports.load(*scope) == b
    with pytest.raises(KeyError):
        app.imports.load("import_2", scope[1])
    with app.repository.transaction() as db:
        assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert not db.execute("PRAGMA foreign_key_check").fetchall()


def test_role_overlap_and_deduplication():
    b = preview(
        "1",
        data()
        + [
            file("followers", [user(4, "follower"), user(1, "follower")], "2"),
            file("following", [user(2, "following")], "3"),
        ],
    )
    result = b.report["network"]
    assert result["incoming"] == ["2", "4"] and result["outgoing"] == ["2"]
    assert result["mutual"] == [("1", "2")]
    assert result["shared"]["followers"][0]["members"] == ["4"]
    assert result["shared"]["following"][0]["members"] == ["2"]
    assert len(build_follow_graph(b.network, "mutual")["edges"]) == 2
    assert all(o.followed_at is None and o.observed_at is None for o in b.network.observations)
    assert all(c.status == "unknown" for c in b.network.coverage)
    assert any(len(e["evidence_ids"]) == 2 for e in b.report["follow_graph"]["edges"])


def test_partial_jsonl_and_isolation(app):
    missing = user(2, "follower")
    del missing["rest_id"]
    raw = b"\n".join(
        json.dumps(row).encode()
        for row in [
            missing,
            user(4, "follower"),
            dict(kind="error", code=5, reason="partial", target="lab1", tier=2),
        ]
    )
    b = preview("1", [Upload("followers", "rows.jsonl", raw, "1")], imported_at="2025-01-01T00:00:00Z")
    later = preview("1", [file("followers", [user(2, "follower")], "1")], imported_at="2025-01-02T00:00:00Z")
    assert b.network.coverage[0].unresolved == 1 and b.network.coverage[0].status == "partial"
    assert b.report["network"]["incoming"] == ["4"]
    assert b.report["evidence"][0]["failure_code"] == 5
    with pytest.raises(ValueError):
        compare(b.network, later.network)
    for batch in [b, later]:
        app.imports.save(batch, permitted=True)
    assert len(app.imports.index()) == 2
    assert app.imports.load(*app.imports.index()[0][:2]).report["network"]["incoming"] == ["2"]


@pytest.mark.parametrize(
    "bad",
    [
        Upload("profile", "../a.json", b"[]"),
        Upload("timeline", "/tmp/a.json", b"[]"),
        Upload("timeline", "x.json", b"x" * (MAX_FILE + 1)),
        Upload("timeline", "x.json", b"[x"),
        Upload("timeline", "x.json", b'{"id":"1","id":"1"}'),
        Upload("timeline", "t.json", b"[NaN]"),
        file("followers", [user(2, "following")], "1"),
        file("followers", [user(2)], "1"),
        file("following", [user(2, "follower")], "1"),
        file("following", [user(1, "following")], "1"),
        file("timeline", [dict(tweet(2), id=2)]),
        file("timeline", [tweet(2, created_at="2025-03-01")]),
        file("timeline", [dict(tweet(2), url="javascript:alert(1)")]),
        file("timeline", [tweet(2, media=[dict(type="photo", url="file:///path")])]),
        file("timeline", [tweet(2), dict(tweet(2), text="conflict")]),
        file("timeline", [tweet(2, quoted=tweet(2))]),
        file("profile", [dict(user(1), rest_id="0")]),
        file("profile", [dict(user(1), protected=True)]),
        file("profile", [dict(user(1), rest_id="18446744073709551616")]),
        file("profile", [dict(user(1), sources=["https://name:password@example.invalid"])]),
        file("profile", [dict(user(1), auth_token="sensitive")]),
        file("profile", [user(2)]),
        file("profile", [dict(user(1), id="other")]),
    ],
)
def test_invalid_inputs(bad):
    with pytest.raises(ValueError):
        preview("1", [bad])


def test_media_limits_and_missing(tmp_path):
    timeline = data()[1]
    r = preview("1", [timeline, file("media", [dict(type="video", key="7_1")])]).report
    assert "file" not in r["media"][0] and "post_id" not in r["media"][1]
    assert not r["network"] and r["declared_collected_at"] is None
    path = tmp_path / "100-1.png"
    path.symlink_to(tmp_path / "outside")
    for photo in (
        Upload("photo", "100-1.png", path),
        Upload("photo", "100-1.png", b"not an image"),
        replace(data()[2], name="100-2.png"),
        replace(data()[2], name="100-1.jpg"),
    ):
        with pytest.raises((TypeError, ValueError)):
            preview("1", [timeline, photo])


@pytest.mark.parametrize(
    "alter",
    [
        "UPDATE import_files SET raw=X'3132'",
        "UPDATE import_files SET normalized_sha256='x'",
        "UPDATE import_files SET metadata_sha256='x'",
        "UPDATE import_files SET content_sha256='x'",
        "UPDATE import_snapshots SET report_json='{}'",
        "DELETE FROM import_files WHERE kind='followers'",
    ],
)
def test_tampering(app, alter):
    b = preview("1", data())
    scope = app.imports.save(b, permitted=True)
    with app.repository.transaction() as db:
        db.execute(alter)
    with pytest.raises(ValueError):
        app.imports.load(*scope)
    b.report["posts"][0]["text"] = "changed"
    with pytest.raises(ValueError):
        replay(b)
    with pytest.raises(ValueError):
        exports(b)


def test_exports():
    b = preview("1", data())
    files = exports(b)
    assert json.loads(files["json"])["posts"][0]["text"] == "مرحبا 🌐"
    assert b"follow_edge" in files["csv"] and files["pdf"].startswith(b"%PDF")
    with zipfile.ZipFile(io.BytesIO(files["zip"])) as archive:
        assert archive.read("evidence/photo/subject/100-1.png") == data()[2].raw
        assert archive.read("analysis.json") == files["json"]


def test_streamlit_import_to_exports(tmp_path, monkeypatch):
    from streamlit.testing.v1 import AppTest

    for key, val in [
        ("DATA_DIR", tmp_path),
        ("DB_PATH", tmp_path / "ui.db"),
        ("REPORTS_DIR", tmp_path / "reports"),
    ]:
        monkeypatch.setenv("TARGETFORGE_" + key, str(val))
    at = AppTest.from_file(str(DASHBOARD_APP), default_timeout=30).run()
    at.toggle(key="local_upload").set_value(True).run()
    at.text_input(key="local_subject").set_value("1")
    for f in data():
        widget = next(el for el in at.file_uploader if el.label.lower().startswith(f.kind))
        widget.set_value((f.name, f.raw, "image/png" if f.kind == "photo" else "application/json"))
    at.run()
    next(btn for btn in at.button if btn.label == "Validate and preview").click().run()
    assert not at.exception and not at.error
    assert any(btn.disabled for btn in at.button if btn.label.startswith("Save"))
    at.checkbox[0].check().run()
    next(btn for btn in at.button if btn.label.startswith("Save")).click().run()
    assert not at.exception and at.success
    _page_radio(at).set_value("Network Intelligence").run()
    at.radio(key="network_source_None").set_value("Local imports").run()
    assert not at.exception and any("3 directed edges" in c.value for c in at.caption)
    for mode, count in (("Incoming", 2), ("Outgoing", 1), ("Mutual", 2)):
        next(r for r in at.radio if r.label == "Graph filter").set_value(mode).run()
        assert any(f"{count} directed edges" in c.value for c in at.caption)
    for page in ("Profile & Posts", "Relationship Graph", "Evidence & Provenance", "Reports & Export"):
        _page_radio(at).set_value(page).run()
        at.toggle(key="local_" + page).set_value(True).run()
        assert not at.exception and not at.error
    next(t for t in at.toggle if t.label == "Prepare downloads").set_value(True).run()
    assert not at.exception and len(at.get("download_button")) == 4


def test_sparse_jsonl_and_unattributed_retweet():
    record = {
        "kind": "tweet",
        "id": "100",
        "text": "إعادة نشر",
        "is_retweet": True,
        "tier": 0,
        "missed": ["s2"],
        "uri": "x://tweet/100",
    }
    raw = (json.dumps(record) + "\n" + json.dumps(tweet(101)) + "\n").encode()
    batch = preview("1", [Upload("timeline", "timeline.jsonl", raw)])
    post = batch.report["posts"][0]
    assert post["original_author"] is post["timeline_actor"] is post["published_at"] is None
    assert batch.report["evidence"][0]["coverage"] == "partial"
    assert not any(e["type"] == "reposts" for e in batch.report["content_graph"]["edges"])


def test_list_file_and_projection_references():
    r = preview("1", data()).report
    receipts = {e["evidence_id"]: e for e in r["evidence"]}
    for page in r["network_evidence"]:
        receipt = receipts[page["evidence_id"]]
        assert receipt["content_sha256"] == page["content_sha256"]
        assert receipt["owner"] == page["trace"]["owner"]["account_id"]
        assert receipt["kind"] == page["trace"]["direction"]
        assert receipt["coverage"] == "unknown"
    assert r["members"][0]["display_name"] == "تجربة 2"


@pytest.mark.parametrize(
    "row",
    [
        tweet(1, media=[dict(type="photo", url="http://127.0.0.1/image")]),
        dict(tweet(1), url="https://x.com/path/1"),
        dict(tweet(1), uri="x://tweet/2"),
        dict(tweet(1), id="1e2"),
        dict(tweet(1), metrics={"likes": -1}),
    ],
)
def test_unsafe_or_inconsistent_source_fields(row):
    with pytest.raises(ValueError):
        preview("1", [file("timeline", [row])])


def test_file_order_and_disjoint_snapshots():
    records = [tweet(1, created_at="2025-04-10T00:00:00Z"), tweet(2, created_at="2025-04-11T00:00:00Z")]
    b = preview("1", [file("timeline", records)])
    assert b.report["freshness"]["file_order"] == "ascending"
    assert b.report["freshness"]["newest_publication"].startswith("2025-04-11")
    assert [p["id"] for p in b.report["posts"]] == ["1", "2"]
    with pytest.raises(ValueError):
        preview("1", data(), "2026-01-01T00:00:00Z", imported_at="2025-01-01T00:00:00Z")
