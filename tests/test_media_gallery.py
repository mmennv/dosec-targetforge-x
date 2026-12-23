"""Synthetic documents in isolated stores. No remote media is retrieved."""

import json

import pytest

from tests.test_data_explorer import build_artifact, make_app, setup
from targetforge_x.reporting.gallery import build_gallery, media_properties, public_url

IMAGE = "https://pbs.twimg.com/media/photo.jpg"
MP4 = "https://video.twimg.com/ext_tw_video/123/vid/clip.mp4?tag=1"


def test_import_gallery_graph_export_and_preservation(tmp_path):
    app = make_app(tmp_path)
    doc = build_artifact()
    photo = {
        "id_str": "2094459401721544704",
        "url": IMAGE,
        "altText": "صورة",
        "width": 800,
    }
    for row in doc["data"]["tweets"]:
        row["media"]["photos"] = [photo]
    for direction in ("followers", "following", "verified_followers"):
        doc["data"][direction][0]["profileImageUrl"] = (
            "https://pbs.twimg.com/profile_images/PRIVATE.jpg"
        )
    client, explorer = setup(app, doc)
    base = explorer.removesuffix("/explorer")
    iid = base.split("/")[-1]
    before = app.report(iid)
    response = client.get(base + "/media-gallery")
    assert response.status_code == 200
    gallery = response.json()
    assert gallery["integrity"] == "VERIFIED"
    assert gallery["counts"]["photo"] == 1
    item = next(i for i in gallery["items"] if i["kind"] == "photo")
    assert item["stored"] and item["preview"] == IMAGE
    assert {p["id"] for p in item["posts"]} == {
        r["id_str"] for r in doc["data"]["tweets"]
    }
    assert item["media_id"] == photo["id_str"]
    graph = client.get(base + "/graph?mode=corrected").json()
    assert {
        n["properties"]["media_key"] for n in graph["nodes"] if n["type"] == "media"
    } == {item["media_id"]}
    assert gallery["relationships"] == 2
    assert set(item["evidence_ids"]) <= {e["evidence_id"] for e in before["evidence"]}
    assert "صورة" in response.text
    export = client.get(base + "/media-gallery?download=true")
    assert (
        "PRIVATE" not in export.text and "no-store" in export.headers["cache-control"]
    )
    assert "attachment" in export.headers["content-disposition"]
    downloaded = export.json()
    # Each request performs its own checks, so only the verification time can differ.
    for response_body in (downloaded, gallery):
        for record in response_body["evidence"].values():
            assert record["current_verification"].pop("checked_at")
    assert downloaded == gallery
    for direction in ("followers", "following", "verified_followers"):
        assert client.get(explorer + "/data." + direction).status_code == 403
    assert before["evidence"] == app.report(iid)["evidence"]
    assert all(c.valid for c in app.verify_evidence(iid))
    assert (
        client.get("/api/v1/investigations/inv_unknown/media-gallery").status_code
        == 404
    )


def test_gallery_fails_closed_if_source_changes(tmp_path):
    app = make_app(tmp_path)
    client, url = setup(app)
    iid = url.split("/")[-2]
    record = next(
        e
        for e in app.repository.list_evidence(iid)
        if e.request_metadata["dataset"] == "source_artifact"
    )
    app.evidence.resolve_path(record).write_bytes(b"{}")
    for suffix in ("", "?download=true"):
        assert (
            client.get(
                url.removesuffix("/explorer") + "/media-gallery" + suffix
            ).status_code
            == 409
        )


@pytest.mark.parametrize(
    "url",
    [
        None,
        "",
        "https://pbs.twimg.com.evil/media/a",
        "https://user:pass@pbs.twimg.com/media/test.jpg",
        IMAGE + "?Expires=1&Signature=HIDDEN",
        IMAGE + "?name=a&name=b",
        IMAGE + "#auth",
        "http://pbs.twimg.com/media/abc.jpg",
        "file:///etc/passwd",
        "https://pbs.twimg.com/media/../x",
        "https://127.0.0.1/media/x",
        "https://x.com/i/api/media/private",
    ],
)
def test_untrusted_or_expired_location_never_rendered(url):
    assert public_url(url) is None
    assert media_properties({"url": url}, "photo")["preview"] is None


def test_video_gif_variants_and_poster_only():
    thumb = "https://pbs.twimg.com/ext_tw_video_thumb/123/img/a.jpg"
    video = media_properties(
        {
            "media_url_https": thumb,
            "video_info": {
                "variants": [
                    {"url": MP4, "content_type": "video/mp4"},
                    {"url": MP4},
                    {"url": MP4 + "&Signature=secret"},
                    {"url": MP4, "content_type": "application/x-mpegURL"},
                ]
            },
        },
        "video",
    )
    assert video["playback"] == [MP4] and video["thumbnail_url"] == thumb
    assert video["original_url"] == MP4
    assert media_properties({"videoUrl": MP4}, "animated")["original_url"] == MP4
    assert media_properties({"url": thumb}, "video")["playback"] == []
    assert (
        media_properties({"videoUrl": MP4, "thumbUrl": thumb}, "gif")["kind"]
        == "animated_gif"
    )
    assert media_properties({"videoUrl": MP4, "thumbUrl": thumb}, "animated")[
        "playback"
    ] == [MP4]
    assert media_properties(
        {"url": "https://pbs.twimg.com/media/anim.gif"}, "animated_gif"
    )["preview"].endswith(".gif")


def test_nested_observations_are_scoped_and_redacted():
    report = {
        "investigation": {"investigation_id": "local"},
        "evidence_integrity": {"status": "VERIFIED"},
        "media": [],
        "posts": [],
        "graph": {"edges": []},
        "evidence": [
            {"evidence_id": "src", "request_metadata": {"restricted": True}},
            {"evidence_id": "ev", "request_metadata": {"section": "tweets"}},
        ],
    }
    source = {"evidence_id": "src", "sha256": "test"}
    private = {
        "avatar": {"image_url": "https://pbs.twimg.com/profile_images/HIDDEN.jpg"}
    }

    def post(pid, row):
        return {
            "rest_id": pid,
            "legacy": {"full_text": "post", "entities": {"media": [row]}},
        }

    outer = post(
        "123",
        {
            "type": "photo",
            "id_str": "99",
            "media_url_https": IMAGE,
            "user_results": private,
            "session": "HIDDEN",
            "signature": "HIDDEN",
            "verified_followers": [private],
        },
    )
    outer["quoted_status_result"] = post("456", {"type": "photo", "id_str": "100"})
    blocked = post(
        "567",
        {
            "type": "photo",
            "id_str": "23",
            "media_url_https": IMAGE + "HIDDEN",
            "ext_media_availability": {"status": "Unavailable"},
        },
    )
    signed = post(
        "678",
        {"type": "photo", "id_str": "25", "media_url_https": IMAGE + "?sig=HIDDEN"},
    )
    doc = {
        "data": {"following": [private]},
        "raw": {
            "tweets": [outer, blocked, signed, {"protected": True, **private}],
            "followers": [private],
            "profile": {"verified_followers": [private]},
        },
    }
    result = build_gallery(report, doc, source)
    assert "HIDDEN" not in json.dumps(result)
    items = {i["media_id"]: i for i in result["items"]}
    assert set(items) == {"99", "100", "23", "25"}
    assert items["99"]["posts"][0]["id"] == "123"
    assert items["100"]["posts"][0]["id"] == "456"
    assert items["100"]["posts"][0]["created_at"] is None
    assert items["100"]["status"] == "metadata_only"
    assert items["23"]["status"] == "restricted"
    assert items["25"]["status"] == "withheld"
    # A section name without a corresponding verified section digest is insufficient.
    assert items["99"]["evidence_ids"] == ["src"]
    assert not result["relationships"]
