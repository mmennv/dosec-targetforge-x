"""Offline tests for the twscrape aggregate JSON importer.

Tests use temporary stores and synthetic artifacts or an optional local snapshot. No network access is
performed and no provider is contacted; the importer is pure offline.
"""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from targetforge_x.api.app import create_app
from targetforge_x.application import Application
from targetforge_x.evidence.hashing import canonical_json_bytes, sha256_bytes
from targetforge_x.imports.twscrape_import import TwscrapeImportError


# ---------------------------------------------------------------------------
# Synthetic artifact builder
# ---------------------------------------------------------------------------
def user_row(uid, username, display, protected=False):
    return {
        "id": int(uid),
        "id_str": str(uid),
        "url": f"https://x.com/{username}",
        "username": username,
        "displayname": display,
        "rawDescription": "bio text",
        "created": "2022-01-01T00:00:00+00:00",
        "followersCount": 10,
        "friendsCount": 5,
        "statusesCount": 20,
        "favouritesCount": 3,
        "listedCount": 1,
        "mediaCount": 2,
        "location": "Egypt",
        "profileImageUrl": "https://pbs.twimg.com/profile.jpg",
        "profileBannerUrl": "https://pbs.twimg.com/banner.jpg",
        "protected": protected,
        "verified": False,
        "blue": False,
        "blueType": None,
        "descriptionLinks": [],
        "pinnedIds": [],
        "_type": "snscrape.modules.twitter.User",
        "placeholder_author": False,
        "raw_extra": {"website": ""},
    }


def tweet_row(
    tid,
    uid,
    username,
    text,
    *,
    created="2026-11-01T10:00:00+00:00",
    mentions=None,
    in_reply=None,
    reply_user=None,
    reply_screen=None,
    retweet=None,
    quote=None,
    media=None,
    target=True,
):
    return {
        "id": int(tid),
        "id_str": str(tid),
        "url": f"https://x.com/{username}/status/{tid}",
        "date": created,
        "user": user_row(uid, username, "Display " + username),
        "lang": "en",
        "rawContent": text,
        "replyCount": 1,
        "retweetCount": 2,
        "likeCount": 3,
        "quoteCount": 0,
        "bookmarkedCount": 0,
        "conversationId": int(tid),
        "conversationIdStr": str(tid),
        "hashtags": [],
        "cashtags": [],
        "mentionedUsers": mentions or [],
        "links": [],
        "media": media or {"photos": [], "videos": [], "animated": []},
        "viewCount": 100,
        "retweetedTweet": retweet,
        "retweetedTweetId": retweet["id"] if retweet else None,
        "retweetedTweetIdStr": retweet["id_str"] if retweet else None,
        "quotedTweet": quote,
        "quotedTweetId": quote["id"] if quote else None,
        "quotedTweetIdStr": quote["id_str"] if quote else None,
        "place": None,
        "coordinates": None,
        "inReplyToTweetId": in_reply,
        "inReplyToTweetIdStr": str(in_reply) if in_reply else None,
        "inReplyToUser": reply_user,
        "source": None,
        "sourceUrl": None,
        "sourceLabel": None,
        "card": None,
        "possibly_sensitive": False,
        "isQuoteStatus": False,
        "isTranslatable": True,
        "displayTextRange": [0, len(text)],
        "inReplyToScreenName": reply_screen,
        "editControl": {},
        "voiceInfo": None,
        "article": None,
        "_type": "snscrape.modules.twitter.Tweet",
        "author_is_target": target,
        "placeholder_author": False,
        "raw_extra": {},
        "collected_from": ["user_tweets"],
    }


def build_artifact(username="smoketest", *, corrupt_section=None, protected=False):
    target_id = "1600000000000000001"
    other_id = "1600000000000000002"
    mention_id = "1600000000000000003"

    profile_row = user_row(target_id, username, "Smoke Tester", protected=protected)
    about_row = {
        "screen_name": username,
        "name": "Smoke Tester",
        "rest_id": int(target_id),
        "account_based_in": "Egypt",
        "location_accurate": True,
        "affiliate_username": None,
        "source": "App",
        "username_changes": 1,
        "username_last_changed_at": 1700000000000,
        "is_identity_verified": False,
        "verified_since_msec": None,
        "raw_extra": {},
    }
    retweeted = tweet_row("2000000000000000001", other_id, "otheruser", "origin post")
    plain = tweet_row("2000000000000000002", target_id, username, "plain post")
    plain["hashtags"] = ["Security"]
    repost = tweet_row(
        "2000000000000000003",
        target_id,
        username,
        "RT @otheruser: origin post",
        retweet=retweeted,
        created="2026-11-02T10:00:00+00:00",
    )
    reply = tweet_row(
        "2000000000000000004",
        target_id,
        username,
        "@otheruser reply text",
        in_reply="2000000000000000001",
        reply_user=user_row(other_id, "otheruser", "Other User"),
        reply_screen="otheruser",
        created="2026-11-03T10:00:00+00:00",
    )
    incoming = tweet_row(
        "2000000000000000005",
        mention_id,
        "thirduser",
        f"@{username} mentioning the target",
        mentions=[{"id": int(target_id), "id_str": target_id, "username": username}],
        created="2026-11-04T10:00:00+00:00",
        target=False,
    )

    followers = [user_row("1600000000000000010", "follower1", "F One")]
    following = [user_row("1600000000000000011", "followed1", "F Two")]
    verified = [user_row("1600000000000000012", "blue1", "Blue One")]

    raw_profile = {"data": {"user": {"result": {"rest_id": target_id}}}}
    raw_about = dict(raw_profile)
    raw_followers = {
        "data": {
            "user": {"result": {"rest_id": target_id, "timeline": {"entries": []}}}
        }
    }
    raw_following = dict(raw_followers)
    raw_verified = dict(raw_followers)
    raw_tweets = dict(raw_followers)
    raw_replies = dict(raw_followers)
    raw_search = {
        "to_target": {"query": f"to:{username}", "pages": []},
        "from_target": {"query": f"from:{username}", "pages": []},
    }
    raw_referenced = {"2000000000000000001": {"data": {"tweetResult": {}}}}

    def sha(value):
        return sha256_bytes(canonical_json_bytes(value))

    provenance = {
        "profile": {
            "operation_name": "UserByScreenName",
            "query_id": "q1",
            "endpoint_url": "https://x.com/i/api/graphql/q1/UserByScreenName",
            "pages_fetched": 1,
            "items_parsed": 1,
            "http_statuses": [200],
            "stop_reason": "single_object",
            "raw_payload_sha256": sha(raw_profile),
        },
        "about": {
            "operation_name": "AboutAccountQuery",
            "query_id": "q2",
            "endpoint_url": "https://x.com/i/api/graphql/q2/AboutAccountQuery",
            "pages_fetched": 1,
            "items_parsed": 1,
            "http_statuses": [200],
            "stop_reason": "single_object",
            "raw_payload_sha256": sha(raw_about),
        },
        "followers": {
            "operation_name": "Followers",
            "query_id": "q3",
            "endpoint_url": "https://x.com/i/api/graphql/q3/Followers",
            "pages_fetched": 1,
            "items_parsed": 1,
            "http_statuses": [200],
            "stop_reason": "limit_reached",
            "raw_payload_sha256": sha(raw_followers),
        },
        "following": {
            "operation_name": "Following",
            "query_id": "q4",
            "endpoint_url": "https://x.com/i/api/graphql/q4/Following",
            "pages_fetched": 1,
            "items_parsed": 1,
            "http_statuses": [200],
            "stop_reason": "limit_reached",
            "raw_payload_sha256": sha(raw_following),
        },
        "verified_followers": {
            "operation_name": "BlueVerifiedFollowers",
            "query_id": "q5",
            "endpoint_url": "https://x.com/i/api/graphql/q5/BlueVerifiedFollowers",
            "pages_fetched": 1,
            "items_parsed": 1,
            "http_statuses": [200],
            "stop_reason": "limit_reached",
            "raw_payload_sha256": sha(raw_verified),
        },
        "tweets": {
            "operation_name": "UserTweets",
            "query_id": "q6",
            "endpoint_url": "https://x.com/i/api/graphql/q6/UserTweets",
            "pages_fetched": 1,
            "items_parsed": 10,
            "http_statuses": [200],
            "stop_reason": "limit_reached",
            "raw_payload_sha256": sha(raw_tweets),
        },
        "replies_authored": {
            "operation_name": "UserTweetsAndReplies",
            "query_id": "q7",
            "endpoint_url": "https://x.com/i/api/graphql/q7/UserTweetsAndReplies",
            "pages_fetched": 1,
            "items_parsed": 10,
            "http_statuses": [200],
            "stop_reason": "limit_reached",
            "raw_payload_sha256": sha(raw_replies),
        },
        "mentions_received": {
            "operation_name": "SearchTimeline",
            "query_id": "q8",
            "endpoint_url": "https://x.com/i/api/graphql/q8/SearchTimeline",
            "pages_fetched": 2,
            "items_parsed": 2,
            "http_statuses": [200, 200],
            "stop_reason": "limit_reached",
            "raw_payload_sha256": sha(raw_search),
            "subqueries": {
                key: {
                    "query": value["query"],
                    "pages_fetched": 1,
                    "items_parsed": 1,
                    "stop_reason": "limit_reached",
                    "raw_payload_sha256": sha(value["pages"]),
                }
                for key, value in raw_search.items()
            },
        },
        "referenced_tweets": {
            "operation_name": "TweetDetail",
            "query_id": "q9",
            "endpoint_url": "https://x.com/i/api/graphql/q9/TweetDetail",
            "pages_fetched": 1,
            "items_parsed": 1,
            "http_statuses": [200],
            "stop_reason": "cursor_exhausted",
            "raw_payload_sha256": sha(raw_referenced),
        },
    }
    if corrupt_section and corrupt_section in provenance:
        provenance[corrupt_section]["raw_payload_sha256"] = "0" * 64

    return {
        "metadata": {
            "tool": "twscrape",
            "version": "0.21.1",
            "target_username": username,
            "target_user_id": target_id,
            "collected_at_utc": "2026-11-10T08:00:00.000000+00:00",
            "collection_started_utc": "2026-11-10T08:00:00.000000+00:00",
            "collection_completed_utc": "2026-11-10T08:00:30.000000+00:00",
            "telemetry_disabled": True,
            "limits": {
                "tweets_and_replies": 10,
                "followers_and_following": 10,
                "search_per_query": 10,
            },
        },
        "reported_totals": {
            "followers": {
                "reported_profile_count": 10,
                "collected_count": 1,
                "stop_reason": "limit_reached",
            }
        },
        "collection_status": {
            "profile": {"status": "success", "count": 1, "stop_reason": "single_object"}
        },
        "provenance": provenance,
        "data": {
            "profile": profile_row,
            "about": about_row,
            "followers": followers,
            "following": following,
            "verified_followers": verified,
            "tweets": [plain, repost],
            "replies_authored": [reply],
            "own_tweets": [plain, repost, reply],
            "context_tweets": [],
            "mentions_received": [incoming],
            "search_from_target": [plain, repost, reply],
            "search_merged": [plain, repost, reply, incoming],
            "resolved_referenced_tweets": [retweeted],
            "unavailable_referenced_tweets": [],
        },
        "raw": {
            "profile": raw_profile,
            "about": raw_about,
            "followers": raw_followers,
            "following": raw_following,
            "verified_followers": raw_verified,
            "tweets": raw_tweets,
            "replies_authored": raw_replies,
            "search": raw_search,
            "referenced_tweets": raw_referenced,
        },
        "errors": [],
    }


def make_app(tmp_path):
    return Application.build(
        data_dir=tmp_path / "data", reports_dir=tmp_path / "reports"
    )


def do_import(app, artifact, *, expected_sha256=True, authorization=None):
    source = json.dumps(artifact, ensure_ascii=False).encode("utf-8")
    return app.import_twscrape_aggregate(
        source,
        filename="synthetic_live.json",
        expected_sha256=sha256_bytes(source) if expected_sha256 else "0" * 64,
        network_authorization=authorization,
    )


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------
def test_import_creates_partial_success_with_verified_evidence(tmp_path):
    app = make_app(tmp_path)
    result = do_import(app, build_artifact())
    assert result["status"] == "IMPORTED"
    assert result["counts"] == {
        "accounts": 1,
        "posts": 5,
        "interactions": 8,
        "evidence": 11,
    }
    assert result["restricted"] == ["followers", "following", "verified_followers"]

    report = app.report(result["investigation_id"])
    assert report["report_status"] == "IMPORTED"
    assert report["is_complete"] is False
    assert report["evidence_integrity"]["status"] == "VERIFIED"
    assert all(check.valid for check in app.verify_evidence(result["investigation_id"]))
    assert report["collection"]["records_collected"]["posts"] == 5
    datasets = {d["dataset"]: d for d in report["collection"]["datasets"]}
    assert datasets["followers"]["status"] == "restricted"
    assert datasets["followers"]["items"] == []
    assert datasets["unavailable_references"]["status"] == "empty"
    assert report["graph"]["metadata"]["node_count"] >= 8
    assert report["graph"]["metadata"]["edge_count"] == 8


def test_import_deduplicates_posts_and_preserves_timestamps(tmp_path):
    app = make_app(tmp_path)
    base = do_import(app, build_artifact())
    base_duplicates = base["manifest"]["counts"]["duplicates"]["posts"]
    artifact = build_artifact()
    # Duplicate a post across another section: zero-field-difference rows.
    duplicate = dict(artifact["data"]["tweets"][0])
    artifact["data"]["search_merged"].append(duplicate)
    result = do_import(app, artifact)
    report = app.report(result["investigation_id"])
    assert len(report["posts"]) == 5  # still five unique posts
    manifest = result["manifest"]
    assert manifest["counts"]["duplicates"]["posts"] == base_duplicates + 1
    # Timestamps preserved: post publication and evidence retrieval time.
    by_id = {post["post_id"]: post for post in report["posts"]}
    from datetime import datetime

    assert (
        datetime.fromisoformat(by_id["2000000000000000002"]["created_at"]).isoformat()
        == "2026-11-01T10:00:00+00:00"
    )
    evidence = {row["evidence_id"]: row for row in report["evidence"]}
    post_row = by_id["2000000000000000002"]
    assert (
        datetime.fromisoformat(
            evidence[post_row["evidence_id"]]["retrieved_at"]
        ).isoformat()
        == "2026-11-10T08:00:00+00:00"
    )
    assert report["collection"]["records_collected"]["posts"] == 5


def test_import_idempotent_replay(tmp_path):
    app = make_app(tmp_path)
    first = do_import(app, build_artifact())
    second = do_import(app, build_artifact())
    assert second["idempotent_replay"] is True
    assert second["investigation_id"] == first["investigation_id"]
    assert len(app.repository.list_investigations()) == 1


def test_import_sha256_mismatch_raises(tmp_path):
    app = make_app(tmp_path)
    with pytest.raises(TwscrapeImportError, match="SHA-256 mismatch"):
        do_import(app, build_artifact(), expected_sha256=False)


def test_import_validation_errors(tmp_path):
    app = make_app(tmp_path)
    with pytest.raises(TwscrapeImportError, match="valid JSON"):
        app.import_twscrape_aggregate(b"not json", filename="x.json")
    artifact = build_artifact()
    artifact["metadata"]["tool"] = "other"
    with pytest.raises(TwscrapeImportError, match="Unsupported source tool"):
        do_import(app, artifact)
    artifact = build_artifact()
    artifact["metadata"]["target_username"] = "someoneelse"
    with pytest.raises(TwscrapeImportError, match="identity mismatch"):
        do_import(app, artifact)
    artifact = build_artifact(protected=True)
    with pytest.raises(TwscrapeImportError, match="public profiles"):
        do_import(app, artifact)


def test_import_provenance_mismatch_recorded_as_warning(tmp_path):
    app = make_app(tmp_path)
    result = do_import(app, build_artifact(corrupt_section="tweets"))
    checks = result["manifest"]["verification"]["provenance"]
    by_section = {check["section"]: check for check in checks}
    assert by_section["tweets"]["verified"] is False
    assert any(
        "provenance hashes do not match" in warning for warning in result["warnings"]
    )


def test_restricted_datasets_release_with_authorization(tmp_path):
    app = make_app(tmp_path)
    authorization = {"smoketest": {"followers": True}}
    result = do_import(app, build_artifact(), authorization=authorization)
    report = app.report(result["investigation_id"])
    assert not next(d for d in report["collection"]["datasets"] if d["dataset"] == "followers")["items"]
    run = app.repository.list_collection_runs(result["investigation_id"])[0]
    datasets = {d["dataset"]: d for d in run.datasets}
    assert datasets["followers"]["status"] == "completed"
    assert [item["username"] for item in datasets["followers"]["items"]] == [
        "follower1"
    ]
    assert datasets["following"]["status"] == "restricted"
    assert all(item["evidence_ids"] for item in datasets["followers"]["items"])


def test_second_import_does_not_touch_earlier_investigation(tmp_path):
    app = make_app(tmp_path)
    first = do_import(app, build_artifact("smoketest"))
    second = do_import(app, build_artifact("othertest"))
    assert first["investigation_id"] != second["investigation_id"]
    report = app.report(first["investigation_id"])
    assert report["report_status"] == "IMPORTED"
    assert len(report["posts"]) == 5
    assert (
        app.report(second["investigation_id"])["scope"]["target_username"]
        == "othertest"
    )


def test_dataset_exports(tmp_path):
    app = make_app(tmp_path)
    result = do_import(app, build_artifact())
    exports = app.dataset_exports(result["investigation_id"])
    required = {
        "full_investigation",
        "profile",
        "posts",
        "replies",
        "mentions",
        "available_interactions",
        "authorized_followers",
        "authorized_following",
        "graph_nodes_edges",
        "analytics",
        "evidence_manifest",
    }
    assert required <= set(exports)
    followers = json.loads(exports["authorized_followers"].read_text(encoding="utf-8"))
    assert followers["data"]["authorized"] is False
    assert followers["data"]["followers"] == []
    assert "followers" in followers["restricted"]
    posts = json.loads(exports["posts"].read_text(encoding="utf-8"))
    assert posts["data"]["count"] == 5
    assert posts["provenance"]["import"]["sha256"]


def test_import_api_and_gating(tmp_path):
    app = make_app(tmp_path)
    source = json.dumps(build_artifact(), ensure_ascii=False).encode("utf-8")
    client = TestClient(create_app(app))
    response = client.post(
        "/api/v1/imports/twscrape",
        content=source,
        headers={"X-Filename": "synthetic_live.json", "X-Sha256": sha256_bytes(source)},
    )
    assert response.status_code == 201
    body = response.json()
    investigation_id = body["investigation_id"]

    manifest = client.get(f"/api/v1/investigations/{investigation_id}/import-manifest")
    assert manifest.status_code == 200
    assert manifest.json()["source"]["filename"] == "synthetic_live.json"

    listing = client.get(f"/api/v1/investigations/{investigation_id}/dataset-exports")
    assert listing.status_code == 200
    names = {item["name"] for item in listing.json()["datasets"]}
    assert "posts" in names and "evidence_manifest" in names

    download = client.get(
        f"/api/v1/investigations/{investigation_id}/dataset-exports/posts"
    )
    assert download.status_code == 200
    assert download.json()["dataset"] == "posts"

    missing = client.get(
        f"/api/v1/investigations/{investigation_id}/dataset-exports/nope"
    )
    assert missing.status_code == 404

    # Restricted evidence is gated without authorization.
    record = next(
        item
        for item in app.repository.list_evidence(investigation_id)
        if (item.request_metadata or {}).get("restricted")
    )
    gated = client.get(
        f"/api/v1/investigations/{investigation_id}/evidence/{record.evidence_id}"
    )
    assert gated.status_code == 403
    assert gated.json()["detail"]["code"] == "restricted_evidence"

    # Non-restricted evidence downloads normally.
    plain_record = next(
        item
        for item in app.repository.list_evidence(investigation_id)
        if not (item.request_metadata or {}).get("restricted")
    )
    opened = client.get(
        f"/api/v1/investigations/{investigation_id}/evidence/{plain_record.evidence_id}"
    )
    assert opened.status_code == 200

    verify = client.post(f"/api/v1/investigations/{investigation_id}/evidence/verify")
    assert verify.status_code == 200
    assert verify.json()["status"] == "VERIFIED"

    report = client.get(f"/api/v1/investigations/{investigation_id}/report")
    assert report.status_code == 200
    assert report.json()["report_status"] == "IMPORTED"


def test_raw_evidence_stays_private_despite_legacy_inspection_scope(tmp_path, monkeypatch):
    app = make_app(tmp_path)
    result = do_import(app, build_artifact())
    investigation_id = result["investigation_id"]
    record = next(
        item
        for item in app.repository.list_evidence(investigation_id)
        if (item.request_metadata or {}).get("dataset") == "followers"
    )
    assert app.evidence_download_allowed(investigation_id, record.evidence_id) == (
        False,
        app.evidence_download_allowed(investigation_id, record.evidence_id)[1],
    )

    auth_file = tmp_path / "network-authorization.json"
    auth_file.write_text(
        json.dumps({"smoketest": {"followers": True}}), encoding="utf-8"
    )
    monkeypatch.setenv("TARGETFORGE_NETWORK_AUTHORIZATION", str(auth_file))
    allowed, reason = app.evidence_download_allowed(
        investigation_id, record.evidence_id
    )
    assert not allowed and "Restricted" in reason


def test_replay_via_api_returns_existing_investigation(tmp_path):
    app = make_app(tmp_path)
    source = json.dumps(build_artifact(), ensure_ascii=False).encode("utf-8")
    client = TestClient(create_app(app))
    first = client.post(
        "/api/v1/imports/twscrape",
        content=source,
        headers={"X-Filename": "synthetic_live.json", "X-Sha256": sha256_bytes(source)},
    ).json()
    second = client.post(
        "/api/v1/imports/twscrape",
        content=source,
        headers={"X-Filename": "synthetic_live.json"},
    ).json()
    assert second["investigation_id"] == first["investigation_id"]
    assert second["idempotent_replay"] is True


def test_local_retained_aggregate_end_to_end(tmp_path):
    from pathlib import Path
    from targetforge_x.imports.twscrape_import import POST_SECTIONS

    path = Path.home() / "Documents/TargetForge-twscrape-test/results/black1hp_live.json"
    if not path.is_file():
        pytest.skip("Private local aggregate is intentionally excluded from Git")
    source = path.read_bytes()
    if sha256_bytes(source) != "dbe7282ee8758bb18997cbf3bc067837b7b886c513c8435accddc89ad1c83948":
        pytest.skip("Different snapshot")
    doc = json.loads(source)
    ids = [str(row["id"]) for name in POST_SECTIONS for row in doc["data"][name]]
    assert len(ids) == 93 and len(set(ids)) == 42
    app = make_app(tmp_path)
    client = TestClient(create_app(app))
    headers = {"X-Filename": path.name, "X-Sha256": sha256_bytes(source)}
    url = "/api/v1/imports/twscrape"
    result = client.post(url, content=source, headers=headers).json()
    iid = result["investigation_id"]
    replay = client.post(url, content=source, headers=headers).json()
    assert replay["investigation_id"] == iid and replay["idempotent_replay"]
    base = "/api/v1/investigations/" + iid
    assert client.post(base + "/collect").status_code == 409
    assert client.get(base + "/export?format=zip").status_code == 409
    manifest = client.get(base + "/import-manifest").json()
    assert manifest["verification"]["source_sha256_verified"]
    assert all(item["verified"] for item in manifest["verification"]["provenance"])
    assert manifest["collection"]["collected_at_utc"] == doc["metadata"]["collected_at_utc"]
    records = {item.evidence_id: item for item in app.repository.list_evidence(iid)}
    assert len(records) == 11 and all(app.evidence.verify(item).valid for item in records.values())
    eid = manifest["source"]["evidence_id"]
    assert app.evidence.read_bytes(records[eid]) == source
    assert client.get(base + "/evidence/" + eid).status_code == 403
    report = client.get(base + "/report").json()
    assert report["report_status"] == "IMPORTED"
    assert {post["post_id"] for post in report["posts"]} == set(ids)
    assert app.posts(iid)["classification_summary"] == {"original": 16, "reply": 24, "repost": 2}
    assert report["coverage"]["latest_target_authored_posts"] == 22
    assert len(report["graph"]["nodes"]) == 72
    assert len(report["graph"]["edges"]) == len(report["interactions"]) == 108
    stored = {item["interaction_id"]: item for item in report["interactions"]}
    assert {edge["properties"]["interaction_id"] for edge in report["graph"]["edges"]} == stored.keys()
    for edge in report["graph"]["edges"]:
        item = stored[edge["properties"]["interaction_id"]]
        assert (edge["source"], edge["target"], edge["type"]) == (
            item["source_entity"], item["target_entity"], item["relationship_type"]
        )
        assert edge["evidence_ids"] and set(edge["evidence_ids"]) == set(item["evidence_ids"]) <= records.keys()
    export = client.get(base + "/dataset-exports/posts").json()
    assert export["data"]["posts"] == report["posts"]
    assert set(export["restricted"]) == {"followers", "following", "verified_followers"}


@pytest.mark.parametrize("embedded", [True, False])
def test_import_quote_links_only_explicit_post_ids(tmp_path, embedded):
    app = make_app(tmp_path)
    artifact = build_artifact()
    original = artifact["data"]["tweets"][1]["retweetedTweet"]
    quote = tweet_row("2000000000000000006", "1600000000000000001", "smoketest",
                      "تعليق", quote=original if embedded else None)
    if not embedded:
        quote["quotedTweetId"] = original["id"]
    artifact["data"]["tweets"].append(quote)
    artifact["data"]["search_merged"].append(quote)
    result = do_import(app, artifact)
    report = app.report(result["investigation_id"])
    quotes = [i for i in report["interactions"] if i["relationship_type"] == "quotes"]
    assert [(q["source_post_id"], q["target_post_id"]) for q in quotes] == [(quote["id_str"], original["id_str"])]
    assert report["graph"]["metadata"]["edge_counts"]["quotes"] == 1
    assert report["evidence_integrity"]["status"] == "VERIFIED"


def test_reject_secret_fields_and_protect_existing_manifest(tmp_path):
    app = make_app(tmp_path)
    artifact = build_artifact()
    artifact["metadata"]["authorization"] = "test-placeholder"
    with pytest.raises(TwscrapeImportError):
        do_import(app, artifact)
    del artifact["metadata"]["authorization"]
    digest = sha256_bytes(json.dumps(artifact, ensure_ascii=False).encode())
    path = tmp_path / "reports" / ("inv_" + digest[:24]) / "import_manifest.json"
    path.parent.mkdir(parents=True)
    path.write_bytes(b"existing")
    with pytest.raises(TwscrapeImportError):
        do_import(app, artifact)
    assert path.read_bytes() == b"existing"
    assert not app.repository.list_investigations()
