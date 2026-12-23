"""Synthetic smoke test for the twscrape aggregate importer (offline)."""

import json
import tempfile
from pathlib import Path

from targetforge_x.application import Application
from targetforge_x.evidence.hashing import canonical_json_bytes, sha256_bytes


def user_row(uid, username, display, followers=10, protected=False):
    return {
        "id": int(uid), "id_str": str(uid),
        "url": f"https://x.com/{username}", "username": username,
        "displayname": display, "rawDescription": "bio text", "created": "2022-01-01T00:00:00+00:00",
        "followersCount": followers, "friendsCount": 5, "statusesCount": 20,
        "favouritesCount": 3, "listedCount": 1, "mediaCount": 2, "location": "Egypt",
        "profileImageUrl": "https://pbs.twimg.com/profile.jpg",
        "profileBannerUrl": "https://pbs.twimg.com/banner.jpg",
        "protected": protected, "verified": False, "blue": False, "blueType": None,
        "descriptionLinks": [], "pinnedIds": [], "_type": "snscrape.modules.twitter.User",
        "placeholder_author": False, "raw_extra": {"website": ""},
    }


def tweet_row(tid, uid, username, text, *, created="2026-11-01T10:00:00+00:00",
              mentions=None, hashtags=None, media=None, in_reply=None,
              reply_user=None, reply_screen=None, retweet=None, quote=None):
    row = {
        "id": int(tid), "id_str": str(tid), "url": f"https://x.com/{username}/status/{tid}",
        "date": created, "user": user_row(uid, username, "Display " + username),
        "lang": "en", "rawContent": text, "replyCount": 1, "retweetCount": 2,
        "likeCount": 3, "quoteCount": 0, "bookmarkedCount": 0,
        "conversationId": int(tid), "conversationIdStr": str(tid),
        "hashtags": hashtags or [], "cashtags": [], "mentionedUsers": mentions or [],
        "links": [], "media": media or {"photos": [], "videos": [], "animated": []},
        "viewCount": 100, "retweetedTweet": retweet, "retweetedTweetId": retweet["id"] if retweet else None,
        "retweetedTweetIdStr": retweet["id_str"] if retweet else None,
        "quotedTweet": quote, "quotedTweetId": quote["id"] if quote else None,
        "quotedTweetIdStr": quote["id_str"] if quote else None,
        "place": None, "coordinates": None,
        "inReplyToTweetId": in_reply, "inReplyToTweetIdStr": str(in_reply) if in_reply else None,
        "inReplyToUser": reply_user, "source": None, "sourceUrl": None, "sourceLabel": None,
        "card": None, "possibly_sensitive": False, "isQuoteStatus": False,
        "isTranslatable": True, "displayTextRange": [0, len(text)],
        "inReplyToScreenName": reply_screen, "editControl": {}, "voiceInfo": None,
        "article": None, "_type": "snscrape.modules.twitter.Tweet",
        "author_is_target": True, "placeholder_author": False, "raw_extra": {},
        "collected_from": ["user_tweets"],
    }
    return row


def build_artifact():
    target_id = "1600000000000000001"
    other_id = "1600000000000000002"
    mention_id = "1600000000000000003"

    profile_row = user_row(target_id, "smoketest", "Smoke Tester")
    about_row = {"screen_name": "smoketest", "name": "Smoke Tester",
                 "rest_id": int(target_id), "account_based_in": "Egypt",
                 "location_accurate": True, "affiliate_username": None,
                 "source": "App", "username_changes": 1,
                 "username_last_changed_at": 1700000000000,
                 "is_identity_verified": False, "verified_since_msec": None,
                 "raw_extra": {}}

    retweeted = tweet_row("2000000000000000001", other_id, "otheruser", "origin post")
    del retweeted["author_is_target"]
    post1 = tweet_row("2000000000000000002", target_id, "smoketest", "plain post",
                      hashtags=["Security"], retweet=None)
    post1["retweetedTweet"] = None
    post2 = tweet_row("2000000000000000003", target_id, "smoketest", "RT @otheruser: origin post",
                      retweet=retweeted, created="2026-11-02T10:00:00+00:00")
    post2["author_is_target"] = True
    reply = tweet_row(
        "2000000000000000004", target_id, "smoketest", "@otheruser reply text",
        in_reply="2000000000000000001", reply_user=user_row(other_id, "otheruser", "Other User"),
        reply_screen="otheruser", created="2026-11-03T10:00:00+00:00")
    mention_row = tweet_row(
        "2000000000000000005", mention_id, "thirduser", "@smoketest mentioning the target",
        mentions=[{"id": int(target_id), "id_str": target_id, "username": "smoketest"}],
        created="2026-11-04T10:00:00+00:00")
    mention_row["author_is_target"] = False

    followers = [user_row("1600000000000000010", "follower1", "F One")]
    following = [user_row("1600000000000000011", "followed1", "F Two")]
    verified = [user_row("1600000000000000012", "blue1", "Blue One")]

    raw_profile = {"data": {"user": {"result": {"rest_id": target_id}}}}
    raw_about = {"data": {"user": {"result": {"rest_id": target_id}}}}
    raw_followers = {"data": {"user": {"result": {"rest_id": target_id, "timeline": {"entries": []}}}}}
    raw_following = dict(raw_followers)
    raw_verified = dict(raw_followers)
    raw_tweets = {"data": {"user": {"result": {"rest_id": target_id, "timeline": {"entries": []}}}}}
    raw_replies = dict(raw_tweets)
    raw_search = {"to_target": {"query": "to:smoketest", "pages": []},
                  "from_target": {"query": "from:smoketest", "pages": []}}
    raw_referenced = {"2000000000000000001": {"data": {"tweetResult": {}}}}

    provenance = {
        "profile": {"operation_name": "UserByScreenName", "query_id": "q1",
                    "endpoint_url": "https://x.com/i/api/graphql/q1/UserByScreenName",
                    "pages_fetched": 1, "items_parsed": 1, "http_statuses": [200],
                    "stop_reason": "single_object",
                    "raw_payload_sha256": sha256_bytes(canonical_json_bytes(raw_profile))},
        "about": {"operation_name": "AboutAccountQuery", "query_id": "q2",
                  "endpoint_url": "https://x.com/i/api/graphql/q2/AboutAccountQuery",
                  "pages_fetched": 1, "items_parsed": 1, "http_statuses": [200],
                  "stop_reason": "single_object",
                  "raw_payload_sha256": sha256_bytes(canonical_json_bytes(raw_about))},
        "followers": {"operation_name": "Followers", "query_id": "q3",
                      "endpoint_url": "https://x.com/i/api/graphql/q3/Followers",
                      "pages_fetched": 1, "items_parsed": 1, "http_statuses": [200],
                      "stop_reason": "limit_reached",
                      "raw_payload_sha256": sha256_bytes(canonical_json_bytes(raw_followers))},
        "following": {"operation_name": "Following", "query_id": "q4",
                      "endpoint_url": "https://x.com/i/api/graphql/q4/Following",
                      "pages_fetched": 1, "items_parsed": 1, "http_statuses": [200],
                      "stop_reason": "limit_reached",
                      "raw_payload_sha256": sha256_bytes(canonical_json_bytes(raw_following))},
        "verified_followers": {"operation_name": "BlueVerifiedFollowers", "query_id": "q5",
                               "endpoint_url": "https://x.com/i/api/graphql/q5/BlueVerifiedFollowers",
                               "pages_fetched": 1, "items_parsed": 1, "http_statuses": [200],
                               "stop_reason": "limit_reached",
                               "raw_payload_sha256": sha256_bytes(canonical_json_bytes(raw_verified))},
        "tweets": {"operation_name": "UserTweets", "query_id": "q6",
                   "endpoint_url": "https://x.com/i/api/graphql/q6/UserTweets",
                   "pages_fetched": 1, "items_parsed": 10, "http_statuses": [200],
                   "stop_reason": "limit_reached",
                   "raw_payload_sha256": sha256_bytes(canonical_json_bytes(raw_tweets))},
        "replies_authored": {"operation_name": "UserTweetsAndReplies", "query_id": "q7",
                             "endpoint_url": "https://x.com/i/api/graphql/q7/UserTweetsAndReplies",
                             "pages_fetched": 1, "items_parsed": 10, "http_statuses": [200],
                             "stop_reason": "limit_reached",
                             "raw_payload_sha256": sha256_bytes(canonical_json_bytes(raw_replies))},
        "mentions_received": {"operation_name": "SearchTimeline", "query_id": "q8",
                              "endpoint_url": "https://x.com/i/api/graphql/q8/SearchTimeline",
                              "pages_fetched": 2, "items_parsed": 2, "http_statuses": [200, 200],
                              "stop_reason": "limit_reached",
                              "raw_payload_sha256": sha256_bytes(canonical_json_bytes(raw_search)),
                              "subqueries": {
                                  "to_target": {"query": "to:smoketest", "pages_fetched": 1,
                                                "items_parsed": 1, "stop_reason": "limit_reached",
                                                "raw_payload_sha256": sha256_bytes(canonical_json_bytes(raw_search["to_target"]))},
                                  "from_target": {"query": "from:smoketest", "pages_fetched": 1,
                                                  "items_parsed": 1, "stop_reason": "limit_reached",
                                                  "raw_payload_sha256": sha256_bytes(canonical_json_bytes(raw_search["from_target"]))},
                              }},
        "referenced_tweets": {"operation_name": "TweetDetail", "query_id": "q9",
                              "endpoint_url": "https://x.com/i/api/graphql/q9/TweetDetail",
                              "pages_fetched": 1, "items_parsed": 1, "http_statuses": [200],
                              "stop_reason": "cursor_exhausted",
                              "raw_payload_sha256": sha256_bytes(canonical_json_bytes(raw_referenced))},
    }

    artifact = {
        "metadata": {
            "tool": "twscrape", "version": "0.21.1", "target_username": "smoketest",
            "target_user_id": target_id,
            "collected_at_utc": "2026-11-10T08:00:00.000000+00:00",
            "collection_started_utc": "2026-11-10T08:00:00.000000+00:00",
            "collection_completed_utc": "2026-11-10T08:00:30.000000+00:00",
            "telemetry_disabled": True,
            "limits": {"tweets_and_replies": 10, "followers_and_following": 10, "search_per_query": 10},
        },
        "reported_totals": {"followers": {"reported_profile_count": 10, "collected_count": 1,
                                          "stop_reason": "limit_reached"}},
        "collection_status": {"profile": {"status": "success", "count": 1, "stop_reason": "single_object"}},
        "provenance": provenance,
        "data": {
            "profile": profile_row, "about": about_row,
            "followers": followers, "following": following, "verified_followers": verified,
            "tweets": [post1, post2],
            "replies_authored": [reply],
            "own_tweets": [post1, post2, reply],
            "context_tweets": [],
            "mentions_received": [mention_row],
            "search_from_target": [post1, post2, reply],
            "search_merged": [post1, post2, reply, mention_row],
            "resolved_referenced_tweets": [retweeted],
            "unavailable_referenced_tweets": [],
        },
        "raw": {
            "profile": raw_profile, "about": raw_about, "followers": raw_followers,
            "following": raw_following, "verified_followers": raw_verified,
            "tweets": raw_tweets, "replies_authored": raw_replies,
            "search": raw_search, "referenced_tweets": raw_referenced,
        },
        "errors": [],
    }
    return artifact


def main():
    artifact = build_artifact()
    source = json.dumps(artifact, ensure_ascii=False).encode("utf-8")
    sha = sha256_bytes(source)
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        application = Application.build(data_dir=root / "data", reports_dir=root / "reports")
        result = application.import_twscrape_aggregate(
            source, filename="smoketest_live.json", expected_sha256=sha,
        )
        print("RESULT:", json.dumps({k: v for k, v in result.items() if k != "manifest"},
                                    indent=1, ensure_ascii=False, default=str))
        inv_id = result["investigation_id"]
        report = application.report(inv_id)
        print("REPORT STATUS:", report["report_status"], "| complete:", report["is_complete"])
        print("COUNTS:", report["collection"]["records_collected"])
        print("DATASETS:", [(d["dataset"], d["status"], d["collected_count"]) for d in report["collection"]["datasets"]])
        print("EVIDENCE INTEGRITY:", report["evidence_integrity"]["status"])
        print("POSTS:", [(p["post_id"], p["author_username"], p["is_retweet"]) for p in report["posts"]])
        print("GRAPH:", report["graph"]["metadata"]["node_count"], "nodes,",
              report["graph"]["metadata"]["edge_count"], "edges")
        print("RESTRICTED:", result.get("restricted"))
        print("LIMITATIONS:", report["limitations"][:6])
        # idempotent replay
        again = application.import_twscrape_aggregate(source, filename="smoketest_live.json")
        print("REPLAY:", again.get("idempotent_replay"), again.get("investigation_id") == inv_id)
        # dataset exports
        exports = application.dataset_exports(inv_id)
        print("EXPORTS:", sorted(exports.keys()))
        # restricted evidence gating
        for record in application.repository.list_evidence(inv_id):
            if (record.request_metadata or {}).get("restricted"):
                print("RESTRICTED EVIDENCE:", record.evidence_id, record.request_metadata.get("dataset"),
                      "| download allowed:", application.evidence_download_allowed(inv_id, record.evidence_id))


if __name__ == "__main__":
    main()
