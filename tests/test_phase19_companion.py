"""Offline process doubles and synthetic public rows. No access to a platform."""

import json
import os
import sys
from datetime import timedelta
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from targetforge_x.application import Application
from targetforge_x.imports import companion as xc
from targetforge_x.imports.exports import exports
from targetforge_x.imports.store import preview
from targetforge_x.network.evidence import digest
from tests.test_phase13_dashboard_api import DASHBOARD_APP, _page_radio

SOURCE = "https://x.com/lab19"
META = dict(tier=0, surfaces=["s8"], sources=[SOURCE])
USER = dict(kind="user", id="lab19", username="Lab19", rest_id="91019", name="تجربة", **META)
PHOTO = dict(type="photo", url="https://example.invalid/example.jpg")
POST = dict(kind="tweet", id="801", text="اختبار فقط", author=USER, media=[PHOTO], **META)


def line(row):
    return (json.dumps(row, ensure_ascii=False) + "\n").encode()


@pytest.fixture
def store(tmp_path, monkeypatch):
    for k in ["XFETCH_API_KEY", "TARGETFORGE_XCLI_BIN", "TARGETFORGE_XCLI_REVIEW"]:
        monkeypatch.delenv(k, raising=False)
    for k, v in {
        "DATA_DIR": tmp_path,
        "DB_PATH": tmp_path / "lab.db",
        "REPORTS_DIR": tmp_path / "reports",
    }.items():
        monkeypatch.setenv("TARGETFORGE_" + k, str(v))

    def offline(*args, **kwargs):
        pytest.fail("External access forbidden")

    monkeypatch.setattr("socket.socket.connect", offline)
    monkeypatch.setattr("socket.getaddrinfo", offline)
    return Application.build().imports


def scope(op="profile", limit=1):
    return xc.Scope(handle="lab19", subject="91019", operation=op, limit=limit)


def authorize(store, monkeypatch, plan=None, **changes):
    plan = plan or scope()
    path = store.repo.db_path.parent / "mock x"
    path.write_bytes(bytes.fromhex("cffaedfe") + b"TargetForge-x-cli/0.5.0-guard2")
    path.chmod(0o500)
    monkeypatch.setenv("TARGETFORGE_XCLI_BIN", str(path))
    review = dict(
        **plan.model_dump(),
        reference="offline19",
        expires_at=(xc._now() + timedelta(hours=1)).isoformat(),
        binary_sha256=digest(path.read_bytes()),
        platform_authorized=True,
        retention_authorized=True,
        public_verified=True,
    )
    review.update(changes)
    monkeypatch.setenv("TARGETFORGE_XCLI_REVIEW", json.dumps(review))
    return digest(xc.Review.model_validate_json(json.dumps(review)).model_dump(mode="json"))


@pytest.mark.parametrize("op", ["profile", "timeline", "media"])
def test_verified_replay_and_attribution(store, monkeypatch, op):
    plan = scope(op)
    token = authorize(store, monkeypatch, plan)
    original = dict(
        POST,
        id="802",
        author=dict(USER, username="Lab20", id="lab20", rest_id="91020"),
        created_at="2021-02-03T00:00:00Z",
    )
    row = USER if op == "profile" else dict(POST, retweeted=original)
    raw = line(row) if op != "timeline" else line([row])
    calls = []

    def mock(data, target):
        calls.append(target.arguments())
        return raw

    monkeypatch.setattr(xc, "_run", mock)
    batch = xc.collect(store, plan, approval=token)
    report = batch.report
    assert report["source"] == "x-cli public page companion"
    assert "companion" in json.loads(exports(batch)["json"])
    assert report["declared_collected_at"] is None and not report["network"]
    receipt = report["evidence"][0]
    assert receipt["source_url"] == SOURCE and receipt["content_sha256"] == digest(raw)
    assert batch.files[0].raw == raw and receipt["retrieved_at"] == report["companion"]["finished_at"]
    assert len(calls) == 1 and calls[0][0] == ("user" if op == "profile" else "timeline")
    assert ("--media" in calls[0]) == (op == "media")
    assert report["snapshot_id"] != preview(plan.subject, batch.files).report["snapshot_id"]
    if op == "profile":
        assert report["profile"]["name"] == "تجربة"
    else:
        post, child = report["posts"]
        assert post["text"] == "اختبار فقط" and post["published_at"] is None
        assert post["timeline_actor"]["rest_id"] == "91019"
        assert post["original_author"]["rest_id"] == "91020" and child["published_at"].startswith("2021")
        assert report["media"][0]["post_id"] == "801"
    with pytest.raises(ValueError):
        xc.collect(store, plan, approval=token)
    assert len(calls) == 1


@pytest.mark.parametrize(
    "field", ["raw", "normalized_sha256", "metadata_sha256", "content_sha256", "report_json"]
)
def test_tampering(store, monkeypatch, field):
    token = authorize(store, monkeypatch)
    monkeypatch.setattr(xc, "_run", lambda *_: line(USER))
    xc.collect(store, scope(), approval=token)
    table = "import_snapshots" if field == "report_json" else "import_files"
    with store.repo.transaction() as db:
        db.execute(f"UPDATE {table} SET {field}=?", (b"[]" if field == "raw" else "{}",))
    with pytest.raises(ValueError):
        store.load(*store.index()[0][:2])


@pytest.mark.parametrize("operation", ["followers", "following", "search", "media --download", "auth"])
def test_reject_operations(operation):
    with pytest.raises(ValueError):
        scope(operation)


@pytest.mark.parametrize("handle", ["--guest", "a;echo", "a/b", "x\ny", "@foo", "login", "", "a" * 16])
def test_handle(handle):
    with pytest.raises(ValueError):
        xc.Scope(handle=handle, subject="91019", operation="timeline", limit=1)


@pytest.mark.parametrize(
    "changes",
    [
        {"platform_authorized": False},
        {"retention_authorized": False},
        {"public_verified": False},
        {"binary_sha256": "0" * 64},
        {"expires_at": "2000-01-01T00:00:00Z"},
        {"handle": "other"},
        {"subject": "9"},
        {"operation": "timeline"},
    ],
)
def test_denied(store, monkeypatch, changes):
    token = authorize(store, monkeypatch, **changes)
    monkeypatch.setattr(xc, "_run", lambda *_: pytest.fail("must not dispatch"))
    with pytest.raises(ValueError):
        xc.collect(store, scope(), approval=token)


def test_missing_unsafe_and_unconfirmed(store, monkeypatch):
    with pytest.raises(ValueError):
        xc.preflight(store, scope())
    token = authorize(store, monkeypatch)
    with pytest.raises(ValueError):
        xc.collect(store, scope(), approval="")
    with pytest.raises(ValueError):
        xc.collect(store, scope("timeline"), approval=token)
    binary = Path(os.environ["TARGETFORGE_XCLI_BIN"])
    for mode in (0o600, 0o777):
        binary.chmod(mode)
        with pytest.raises(ValueError):
            xc.preflight(store, scope())
    binary.unlink()
    with pytest.raises(ValueError):
        xc.preflight(store, scope())
    for n in (0, 11, True):
        with pytest.raises(ValueError):
            scope("timeline", n)


@pytest.mark.parametrize(
    "raw",
    [
        b"",
        b"{",
        b"[]",
        line(USER) * 2,
        line(dict(USER, protected=True)),
        line(dict(USER, rest_id="91")),
        line(dict(USER, tier=1)),
        line(dict(USER, surfaces=["s1"])),
        line(dict(USER, sources=["https://example.invalid/other"])),
        line(dict(USER, cookies="unsafe")),
        line(USER) + line(dict(kind="error", reason="error", code=5)),
    ],
)
def test_invalid_or_partial(store, monkeypatch, raw):
    token = authorize(store, monkeypatch)
    monkeypatch.setattr(xc, "_run", lambda *_: raw)
    with pytest.raises(ValueError):
        xc.collect(store, scope(), approval=token)
    assert not store.index()
    with pytest.raises(ValueError):
        xc.preflight(store, scope())


@pytest.mark.parametrize(
    "post",
    [
        dict(POST, author=None),
        dict(POST, author=dict(USER, rest_id="5")),
        dict(POST, media=[]),
        dict(POST, quoted=dict(POST, id="899", tier=2)),
    ],
)
def test_media_contract(store, monkeypatch, post):
    plan = scope("media")
    token = authorize(store, monkeypatch, plan)
    monkeypatch.setattr(xc, "_run", lambda *_: line(post))
    with pytest.raises(ValueError):
        xc.collect(store, plan, approval=token)
    assert not store.index()


def child(code):
    return (f"#!{Path(sys.executable).resolve()} -I\nimport os,sys,time\n" + code + "\n").encode()


def test_isolated_process(monkeypatch):
    monkeypatch.setenv("XFETCH_API_KEY", "offline-sentinel")
    result = xc._run(
        child(
            "assert os.getcwd()==os.path.realpath(os.environ['HOME'])\n"
            "assert 'XFETCH_API_KEY' not in os.environ and 'PATH' not in os.environ\n"
            "assert sys.stdin.read()==''\nprint(' '.join(sys.argv[1:]))"
        ),
        scope("media", 2),
    )
    assert (
        result.strip()
        == b"timeline --media lab19 --tier web --no-cache --retries 0 --timeout 8s --limit 2 -o jsonl"
    )


@pytest.mark.parametrize(
    "code,reason",
    [
        ("time.sleep(4)", "timed out"),
        ("print('partial');sys.exit(5)", "failed"),
        ("os.write(1,b'a'*501)", "limit"),
        ("os.write(2,b'z'*501)", "limit"),
    ],
)
def test_bounded_child(monkeypatch, code, reason):
    monkeypatch.setattr(xc, "TIMEOUT", 0.7)
    monkeypatch.setattr(xc, "MAX_STDERR", 500)
    monkeypatch.setattr(xc, "MAX_FILE", 500)
    with pytest.raises(ValueError, match=reason):
        xc._run(child(code), scope())


def test_dashboard(store, monkeypatch):
    calls = []

    def run(data, target):
        calls.append(target)
        return line(USER)

    monkeypatch.setattr(xc, "_run", run)
    at = AppTest.from_file(str(DASHBOARD_APP), default_timeout=30).run()
    _page_radio(at).set_value("New Investigation").run()
    at.toggle(key="companion_open").set_value(True).run()
    at.text_input(key="xc_handle").set_value("@Lab19")
    at.text_input(key="xc_subject").set_value("91019").run()
    assert at.button(key="xc_run").disabled
    authorize(store, monkeypatch)
    at.run()
    at.checkbox(key="xc_permit").check().run()
    assert not at.button(key="xc_run").disabled
    at.selectbox(key="xc_operation").set_value("media").run()
    at.selectbox(key="xc_operation").set_value("profile").run()
    assert not at.checkbox(key="xc_permit").value and not calls
    at.checkbox(key="xc_permit").check().run()
    at.button(key="xc_run").click().run()
    at.run()
    assert not at.exception and at.button(key="xc_run").disabled and calls == [scope()]
    assert len(store.index()) == 1
    _page_radio(at).set_value("Profile & Posts").run()
    at.toggle(key="local_Profile & Posts").set_value(True).run()
    assert not at.exception and len(calls) == 1
    assert any("Public page companion" in c.value for c in at.caption)
