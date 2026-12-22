"""Historical x-cli receipt validation, no executable or network."""
import json
from datetime import datetime, timedelta, timezone
import pytest

from targetforge_x.application import Application
from targetforge_x.imports import companion as xc
from targetforge_x.imports.exports import exports
from targetforge_x.imports.store import preview, Upload
from targetforge_x.network.evidence import digest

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


def review_for(plan, **changes):
    fields = dict(**plan.model_dump(), reference="offline19",
                  expires_at=datetime.now(timezone.utc)+timedelta(hours=1),
                  binary_sha256="a"*64, platform_authorized=True,
                  retention_authorized=True, public_verified=True)
    fields.update(changes)
    return xc.Review(**fields)


def replay(store, plan, raw, *, subject="91019", **changes):
    now = datetime.now(timezone.utc)
    receipt = xc.Receipt(version=xc.VERSION, review=review_for(plan, **changes),
                         started_at=now, finished_at=now)
    upload = Upload("profile" if plan.operation == "profile" else "timeline", plan.operation+".jsonl", raw)
    batch = preview(subject, [upload], companion=receipt.model_dump(mode="json"))
    return store.load(*store.save(batch, permitted=True))


@pytest.mark.parametrize("op", ["profile", "timeline", "media"])
def test_verified_replay_and_attribution(store, monkeypatch, op):
    plan = scope(op)
    original = dict(
        POST,
        id="802",
        author=dict(USER, username="Lab20", id="lab20", rest_id="91020"),
        created_at="2021-02-03T00:00:00Z",
    )
    row = USER if op == "profile" else dict(POST, retweeted=original)
    raw = line(row) if op != "timeline" else line([row])
    batch = replay(store, plan, raw)
    report = batch.report
    assert report["source"] == "x-cli public page companion"
    assert "companion" in json.loads(exports(batch)["json"])
    assert report["declared_collected_at"] is None and not report["network"]
    receipt = report["evidence"][0]
    assert receipt["source_url"] == SOURCE and receipt["content_sha256"] == digest(raw)
    assert batch.files[0].raw == raw and receipt["retrieved_at"] == report["companion"]["finished_at"]
    assert report["snapshot_id"] != preview(plan.subject, batch.files).report["snapshot_id"]
    if op == "profile":
        assert report["profile"]["name"] == "تجربة"
    else:
        post, child = report["posts"]
        assert post["text"] == "اختبار فقط" and post["published_at"] is None
        assert post["timeline_actor"]["rest_id"] == "91019"
        assert post["original_author"]["rest_id"] == "91020" and child["published_at"].startswith("2021")
        assert report["media"][0]["post_id"] == "801"
@pytest.mark.parametrize(
    "field", ["raw", "normalized_sha256", "metadata_sha256", "content_sha256", "report_json"]
)
def test_tampering(store, monkeypatch, field):
    replay(store, scope(), line(USER))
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
        {"binary_sha256": "invalid"},
        {"expires_at": datetime(2000,1,1,tzinfo=timezone.utc)},
        {"handle": "other"},
        {"subject": "9"},
        {"operation": "timeline"},
    ],
)
def test_denied(store, monkeypatch, changes):
    with pytest.raises(ValueError):
        replay(store, scope(), line(USER), **changes)


def test_invalid_limits():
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
    with pytest.raises(ValueError):
        replay(store, scope(), raw)
    assert not store.index()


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
    with pytest.raises(ValueError):
        replay(store, plan, line(post))
    assert not store.index()
