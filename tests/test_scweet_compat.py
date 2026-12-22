"""Unit tests for Scweet-adapted pure parsing and the gated adapter boundary.

All payloads are small inline dictionaries written for these tests. They are
software-validation data only (URLs use the reserved ``.invalid`` TLD where
they are not canonical X model URLs). Nothing here performs network access or
claims live X collection.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from typing import Any, Iterable

import pytest

from targetforge_x.collection.identity import (
    normalize_target_url,
    normalize_target_username,
    parse_profile_url,
)
from targetforge_x.collection.normalizer import validate_username
from targetforge_x.models import CapabilityName, Mention, ProviderStatus
from targetforge_x.providers import RawResponse
from tests.scweet_adapter import ScweetPayloadAdapter
from tests.scweet_provider import ScweetCompatibleProvider, TransportAuthorisation
from targetforge_x.providers.base import (
    ProviderAccessBlocked,
    ProviderMalformedResponse,
    ProviderNotSupported,
)
from tests.scweet_compat import (
    extract_conversation_tweets,
    extract_follow_users,
    extract_profile_tweets,
    extract_reposters_users,
    extract_search_tweets,
    extract_search_users,
    extract_tweet_lookup,
    extract_user_batch,
    parse_profile_payload,
    parse_tweet_result,
    parser_metadata,
)

FIXED_TIME = datetime(2026, 1, 15, 12, 0, 0, tzinfo=timezone.utc)


def _raw(payload: dict[str, Any], *, path: str = "/test/scweet", body: bytes | None = None) -> RawResponse:
    return RawResponse(
        source_url=f"https://fixture.invalid{path}",
        endpoint=path,
        body=body if body is not None else json.dumps(payload).encode("utf-8"),
        fetched_at=FIXED_TIME,
        http_status=200,
        content_type="application/json",
        request_metadata={"note": "inline unit-test payload; not live data"},
    )


def _profile_payload() -> dict[str, Any]:
    return {
        "data": {
            "user": {
                "result": {
                    "__typename": "User",
                    "rest_id": "1001",
                    "is_blue_verified": True,
                    "verification": {
                        "verified": True,
                        "verified_type": "Business",
                        "is_blue_verified": True,
                    },
                    "verification_info": {"is_identity_verified": True},
                    "privacy": {"protected": False},
                    "avatar": {
                        "image_url": "https://pbs.twimg.com/profile_avatar.jpg",
                        "banner_image_url": "https://pbs.twimg.com/avatar_banner.jpg",
                    },
                    "location": {"location": "Cairo, Egypt"},
                    "relationship_counts": {"followers": 9999, "following": 999},
                    "tweet_counts": {"tweets": 888, "media_tweets": 111},
                    "action_counts": {"favorites_count": 777},
                    "pinned_items": {"tweet_ids_str": ["9001"]},
                    "core": {
                        "screen_name": "core_handle",
                        "name": "Core Name",
                        "created_at": "Wed May 01 09:30:00 +0000 2020",
                    },
                    "legacy": {
                        "id_str": "1001",
                        "screen_name": "example_org",
                        "name": "Example Org",
                        "description": "Public bio for @partner_user #OSINT",
                        "location": "Cairo, Egypt",
                        "created_at": "Wed May 01 09:30:00 +0000 2020",
                        "followers_count": 1500,
                        "friends_count": 120,
                        "statuses_count": 42,
                        "favourites_count": 10,
                        "media_count": 7,
                        "listed_count": 2,
                        "verified": True,
                        "protected": False,
                        "profile_image_url_https": "https://pbs.twimg.com/profile.jpg",
                        "profile_banner_url": "https://pbs.twimg.com/banner.jpg",
                        "pinned_tweet_ids_str": ["9001"],
                        "entities": {
                            "description": {
                                "urls": [
                                    {
                                        "expanded_url": "https://example.org/about",
                                        "url": "https://t.co/about",
                                    }
                                ]
                            },
                            "url": {
                                "urls": [
                                    {
                                        "expanded_url": "https://example.org",
                                        "display_url": "example.org",
                                    }
                                ]
                            },
                        },
                    },
                }
            }
        }
    }


def _user_result(
    user_id: str = "1002",
    screen_name: str = "partner_user",
    name: str = "Partner User",
) -> dict[str, Any]:
    return {
        "rest_id": user_id,
        "legacy": {
            "id_str": user_id,
            "screen_name": screen_name,
            "name": name,
            "followers_count": 12,
            "verified": False,
        },
        "core": {"screen_name": screen_name, "name": name},
    }


def _tweet_result(
    tweet_id: str,
    *,
    text: str = "A test post",
    screen_name: str = "example_org",
    user_id: str = "1001",
    created_at: str = "Thu Jan 15 10:00:00 +0000 2026",
    typename: str = "Tweet",
    legacy_extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    legacy: dict[str, Any] = {
        "id_str": tweet_id,
        "created_at": created_at,
        "full_text": text,
        "lang": "en",
        "favorite_count": 1,
        "reply_count": 0,
        "retweet_count": 0,
        "quote_count": 0,
        "entities": {},
    }
    if legacy_extra:
        legacy.update(legacy_extra)
    return {
        "__typename": typename,
        "rest_id": tweet_id,
        "legacy": legacy,
        "core": {
            "user_results": {
                "result": {
                    "rest_id": user_id,
                    "legacy": {
                        "id_str": user_id,
                        "screen_name": screen_name,
                        "name": screen_name.title(),
                    },
                }
            }
        },
    }


def _rich_tweet_result() -> dict[str, Any]:
    return {
        "__typename": "TweetWithVisibilityResults",
        "tweet": {
            "__typename": "Tweet",
            "rest_id": "9001",
            "views": {"count": 321},
            "note_tweet": {
                "note_tweet_results": {
                    "result": {
                        "text": "Long full text https://example.org/report #OSINT @partner_user"
                    }
                }
            },
            "core": {
                "user_results": {
                    "result": {
                        "rest_id": "1001",
                        "core": {"screen_name": "example_org", "name": "Example Org"},
                        "legacy": {
                            "id_str": "1001",
                            "screen_name": "example_org",
                            "name": "Example Org",
                        },
                    }
                }
            },
            "legacy": {
                "id_str": "9001",
                "created_at": "Thu Jan 15 10:00:00 +0000 2026",
                "full_text": "short truncated",
                "lang": "en",
                "reply_count": 5,
                "favorite_count": 50,
                "retweet_count": 10,
                "quote_count": 0,
                "bookmark_count": 2,
                "conversation_id_str": "9001",
                "possibly_sensitive": False,
                "entities": {
                    "hashtags": [{"text": "OSINT"}],
                    "user_mentions": [{"id_str": "1002", "screen_name": "partner_user"}],
                    "urls": [
                        {"expanded_url": "https://example.org/report", "url": "https://t.co/r"}
                    ],
                },
                "extended_entities": {
                    "media": [
                        {
                            "id_str": "3_9001",
                            "type": "photo",
                            "media_url_https": "https://pbs.twimg.com/media/9001.jpg",
                            "original_info": {"width": 1200, "height": 800},
                            "ext_alt_text": "Chart alt",
                        },
                        {
                            "id_str": "7_9001",
                            "type": "video",
                            "media_url_https": "https://pbs.twimg.com/media/9001-thumb.jpg",
                            "original_info": {"width": 1280, "height": 720},
                            "video_info": {
                                "variants": [
                                    {
                                        "content_type": "application/x-mpegURL",
                                        "url": "https://video.twimg.com/pl.m3u8",
                                    },
                                    {
                                        "content_type": "video/mp4",
                                        "bitrate": 256000,
                                        "url": "https://video.twimg.com/low.mp4",
                                    },
                                    {
                                        "content_type": "video/mp4",
                                        "bitrate": 832000,
                                        "url": "https://video.twimg.com/high.mp4",
                                    },
                                ]
                            },
                        },
                    ]
                },
                "in_reply_to_status_id_str": "8999",
                "in_reply_to_screen_name": "other",
                "is_quote_status": True,
                "quoted_status_id_str": "8998",
            },
            "quoted_status_result": {
                "result": _tweet_result(
                    "8998",
                    text="Quoted text",
                    screen_name="partner_user",
                    user_id="1002",
                    created_at="Thu Jan 15 09:00:00 +0000 2026",
                )
            },
        },
    }


def test_identity_normalization_models_15_char_handles_and_profile_urls():
    assert validate_username("  @WHO ") == "WHO"
    assert normalize_target_username("x" * 15) == "x" * 15
    assert normalize_target_username("https://twitter.com/Example_Org") == "Example_Org"
    assert normalize_target_username("x.com/Example_Org/") == "Example_Org"
    assert validate_username("x.com/Example_Org") == "Example_Org"
    with pytest.raises(ValueError):
        validate_username("x" * 16)

    target, reason = parse_profile_url("https://x.com/i/user/12345")
    assert reason is None and target == {
        "raw_url": "https://x.com/i/user/12345",
        "user_id": "12345",
        "normalized_url": "https://x.com/i/user/12345",
    }
    target, reason = parse_profile_url("https://m.twitter.com/Example_Org")
    assert reason is None and target["username"] == "Example_Org"
    assert parse_profile_url("https://x.com/home") == (None, "reserved_path")
    assert parse_profile_url("https://x.com/Example_Org/status/1") == (None, "non_profile_path")
    assert parse_profile_url("https://example.org/Example_Org") == (None, "unsupported_host")
    assert parse_profile_url("ftp://x.com/Example_Org") == (None, "invalid_scheme")
    with pytest.raises(ValueError):
        normalize_target_username("https://x.com/i/user/12345")
    with pytest.raises(ValueError):
        normalize_target_url("https://x.com/other", "Example_Org")
    assert normalize_target_url("https://twitter.com/Example_Org", "example_org") == "https://x.com/Example_Org"
    assert normalize_target_url("https://x.com/i/user/123") == "https://x.com/i/user/123"
    assert normalize_target_url(None) is None


def test_scweet_profile_parser_maps_nested_fields_without_coercing_absent_values():
    record = parse_profile_payload(_profile_payload())
    assert record.user_id == "1001"
    assert record.username == "example_org"
    assert record.name == "Example Org"
    assert record.description == "Public bio for @partner_user #OSINT"
    assert record.location == "Cairo, Egypt"
    assert record.created_at == datetime(2020, 5, 1, 9, 30, tzinfo=timezone.utc)
    assert record.followers_count == 1500
    assert record.following_count == 120
    assert record.statuses_count == 42
    assert record.favourites_count == 10
    assert record.media_count == 7
    assert record.listed_count == 2
    assert record.verified is True
    assert record.blue_verified is True
    assert record.protected is False
    assert record.identity_verified is True
    assert record.verification_type == "Business"
    assert record.profile_image_url == "https://pbs.twimg.com/profile.jpg"
    assert record.profile_banner_url == "https://pbs.twimg.com/banner.jpg"
    assert record.url == "https://example.org"
    assert record.pinned_tweet_ids == ["9001"]
    assert record.description_urls == ["https://example.org/about"]
    assert record.missing_fields == []

    minimal = parse_profile_payload(
        {"data": {"user": {"result": {"rest_id": "5", "legacy": {"screen_name": "only"}}}}}
    )
    assert minimal.followers_count is None
    assert minimal.verified is None
    assert minimal.blue_verified is None
    assert "followers_count" in minimal.missing_fields
    assert "description" in minimal.missing_fields
    with pytest.raises(ValueError):
        parse_profile_payload({"data": {}})
    meta = parser_metadata()
    assert meta["name"] == "scweet_compat"
    assert "no network" in meta["scope"]


def test_scweet_tweet_parser_handles_wrapper_note_media_quotes_and_zero_metrics():
    record = parse_tweet_result(_rich_tweet_result())
    assert record.tweet_id == "9001"
    assert record.user.id == "1001"
    assert record.user.screen_name == "example_org"
    assert record.raw is not None
    assert record.created_at == datetime(2026, 1, 15, 10, 0, tzinfo=timezone.utc)
    assert record.timestamp == "Thu Jan 15 10:00:00 +0000 2026"
    assert record.text.startswith("Long full text")
    assert record.embedded_text == "Quoted text"
    assert record.comments == 5
    assert record.likes == 50
    assert record.retweets == 10
    assert record.quotes == 0
    assert record.bookmarks == 2
    assert record.views == 321
    assert record.lang == "en"
    assert record.hashtags == ["OSINT"]
    assert record.mentions == ["partner_user"]
    assert [(m.user_id, m.username) for m in record.mention_records] == [("1002", "partner_user")]
    assert record.urls == ["https://example.org/report"]
    assert record.media.image_links == [
        "https://pbs.twimg.com/media/9001.jpg",
        "https://pbs.twimg.com/media/9001-thumb.jpg",
    ]
    assert record.media.video_links == ["https://video.twimg.com/high.mp4"]
    assert len(record.media.items) == 2
    photo, video = record.media.items
    assert photo.media_key == "3_9001" and photo.media_type == "photo"
    assert (photo.width, photo.height) == (1200, 800)
    assert photo.alt_text == "Chart alt"
    assert photo.url == "https://pbs.twimg.com/media/9001.jpg"
    assert video.media_type == "video"
    assert video.url == "https://video.twimg.com/high.mp4"
    assert len(video.variants) == 3
    assert record.in_reply_to_tweet_id == "8999"
    assert record.in_reply_to_user == "other"
    assert record.is_quote is True and record.is_retweet is False
    assert record.quoted_tweet_id == "8998"
    assert record.quoted_tweet is not None
    assert record.quoted_tweet.tweet_id == "8998"
    assert record.quoted_tweet.text == "Quoted text"
    assert record.quoted_tweet.raw is None
    assert record.retweeted_tweet is None
    assert record.possibly_sensitive is False
    assert record.conversation_id == "9001"
    assert record.tweet_url == "https://x.com/example_org/status/9001"
    assert record.missing_fields == []

    minimal = parse_tweet_result({"legacy": {"id_str": "77"}})
    assert minimal.tweet_id == "77"
    assert minimal.likes is None
    assert minimal.text is None
    assert {"author_username", "author_user_id", "created_at", "text", "lang"} <= set(
        minimal.missing_fields
    )


def test_scweet_timeline_search_and_conversation_extractors_with_cursors():
    first = _tweet_result("9001")
    second = _tweet_result("9002", text="Second post")
    duplicate = _tweet_result("9001", text="duplicate should be removed")
    promoted = _tweet_result("9003", text="promoted")
    instructions = [
        {
            "type": "TimelineAddEntries",
            "entries": [
                {
                    "entryId": "tweet-9001",
                    "content": {
                        "itemContent": {"tweet_results": {"result": first}},
                    },
                },
                {
                    "entryId": "module-1",
                    "content": {
                        "items": [
                            {
                                "entryId": "tweet-9002",
                                "item": {
                                    "itemContent": {
                                        "tweet_results": {"result": second}
                                    }
                                },
                            },
                            {
                                "entryId": "tweet-promoted",
                                "item": {
                                    "itemContent": {
                                        "promotedMetadata": {"impressionId": "x"},
                                        "tweet_results": {"result": promoted},
                                    }
                                },
                            },
                        ]
                    },
                },
                {
                    "entryId": "tweet-9001",
                    "content": {
                        "itemContent": {"tweet_results": {"result": duplicate}},
                    },
                },
                {
                    "entryId": "cursor-bottom-1",
                    "content": {"cursorType": "Bottom", "value": "BOTTOM_CURSOR"},
                },
            ],
        }
    ]
    page = extract_profile_tweets(
        {"data": {"user": {"result": {"timeline": {"timeline": {"instructions": instructions}}}}}}
    )
    assert [record.tweet_id for record in page.records] == ["9001", "9002"]
    assert page.cursor == "BOTTOM_CURSOR"

    timeline_v2 = {
        "data": {"user": {"result": {"timeline_v2": {"timeline": {"instructions": instructions}}}}}
    }
    assert [r.tweet_id for r in extract_profile_tweets(timeline_v2).records] == ["9001", "9002"]

    search_payload = {
        "data": {
            "search_by_raw_query": {
                "search_timeline": {
                    "timeline": {"instructions": instructions}
                }
            }
        }
    }
    search_page = extract_search_tweets(search_payload)
    assert [r.tweet_id for r in search_page.records] == ["9001", "9002"]
    assert search_page.cursor == "BOTTOM_CURSOR"

    conversation_entries = [
        {
            "entryId": "tweet-8999",
            "content": {
                "itemContent": {
                    "tweet_results": {"result": _tweet_result("8999", text="Focal tweet")}
                }
            },
        },
        {
            "entryId": "tweet-9002",
            "content": {
                "itemContent": {
                    "tweet_results": {"result": _tweet_result("9002", text="Reply")}
                }
            },
        },
        {
            "entryId": "cursor-showmorethreads-1",
            "content": {"cursorType": "ShowMoreThreads", "value": "NEXT_THREAD"},
        },
    ]
    conversation = extract_conversation_tweets(
        {
            "data": {
                "threaded_conversation_with_injections_v2": {
                    "instructions": [
                        {"type": "TimelineAddEntries", "entries": conversation_entries}
                    ]
                }
            }
        },
        focal_tweet_id="8999",
    )
    assert [record.tweet_id for record in conversation.records] == ["9002"]
    assert conversation.cursor == "NEXT_THREAD"


def test_scweet_user_extractors_and_tweet_lookup_skip_deleted_or_tombstone_nodes():
    users = [
        {
            "entryId": "user-1002",
            "content": {
                "itemContent": {
                    "user_results": {"result": _user_result("1002", "partner_user")}
                }
            },
        },
        {
            "entryId": "user-dup",
            "content": {
                "itemContent": {
                    "user_results": {"result": _user_result("1002", "partner_user")}
                }
            },
        },
        {
            "entryId": "cursor-bottom-1",
            "content": {"cursorType": "Bottom", "value": "USERS_CURSOR"},
        },
    ]
    user_instructions = [{"type": "TimelineAddEntries", "entries": users}]
    follow_page = extract_follow_users(
        {
            "data": {
                "user": {
                    "result": {"timeline": {"timeline": {"instructions": user_instructions}}}
                }
            }
        }
    )
    assert [user.username for user in follow_page.records] == ["partner_user"]
    assert follow_page.cursor == "USERS_CURSOR"

    reposter_page = extract_reposters_users(
        {
            "data": {
                "retweeters_timeline": {
                    "timeline": {"instructions": user_instructions}
                }
            }
        }
    )
    assert [user.user_id for user in reposter_page.records] == ["1002"]

    search_user_page = extract_search_users(
        {
            "data": {
                "search_by_raw_query": {
                    "search_timeline": {"timeline": {"instructions": user_instructions}}
                }
            }
        }
    )
    assert [user.username for user in search_user_page.records] == ["partner_user"]

    batch = extract_user_batch(
        {
            "data": {
                "users": [
                    {"result": _user_result("1002", "partner_user")},
                    {"result": None},
                    {"result": _user_result("1003", "third_user")},
                ]
            }
        }
    )
    assert [user.user_id for user in batch] == ["1002", "1003"]

    lookup_payload = {
        "data": {
            "tweetResult": [
                {"result": _tweet_result("9001")},
                {"result": {"__typename": "TweetTombstone"}},
                {"result": None},
            ]
        }
    }
    lookup = extract_tweet_lookup(lookup_payload)
    assert [record.tweet_id for record in lookup] == ["9001"]


def test_scweet_adapter_maps_to_models_with_full_provenance_and_missing_fields():
    adapter = ScweetPayloadAdapter()
    profile_raw = _raw(_profile_payload(), path="/test/scweet/profile")
    posts_raw = _raw(
        {
            "data": {
                "user": {
                    "result": {
                        "timeline": {
                            "timeline": {
                                "instructions": [
                                    {
                                        "entries": [
                                            {
                                                "entryId": "tweet-9001",
                                                "content": {
                                                    "itemContent": {
                                                        "tweet_results": {
                                                            "result": _rich_tweet_result()
                                                        }
                                                    }
                                                },
                                            },
                                            {
                                                "entryId": "tweet-9002",
                                                "content": {
                                                    "itemContent": {
                                                        "tweet_results": {
                                                            "result": _tweet_result(
                                                                "9002",
                                                                text="Second post",
                                                                legacy_extra={
                                                                    "favorite_count": None,
                                                                    "reply_count": 2,
                                                                },
                                                            )
                                                        }
                                                    }
                                                },
                                            },
                                            {
                                                "entryId": "cursor-bottom-1",
                                                "content": {
                                                    "cursorType": "Bottom",
                                                    "value": "NEXT_PAGE",
                                                },
                                            },
                                        ]
                                    }
                                ]
                            }
                        }
                    }
                }
            }
        },
        path="/test/scweet/posts",
    )

    record, account = adapter.normalize_profile(
        profile_raw, provider="scweet-compatible-adapter", fallback_username="fallback"
    )
    assert record.username == "example_org"
    assert account.account_id == "1001"
    assert account.metrics == {
        "followers_count": 1500,
        "following_count": 120,
        "post_count": 42,
        "favourites_count": 10,
        "media_count": 7,
        "listed_count": 2,
    }
    assert account.verified is True
    assert account.blue_verified is True
    assert account.protected is False
    assert account.identity_verified is True
    assert account.pinned_post_ids == ["9001"]
    assert account.bio_urls == ["https://example.org/about"]
    assert account.source_url == "https://x.com/example_org"
    assert account.website == "https://example.org"
    assert account.evidence_id is None
    assert account.missing_fields == []

    posts = adapter.normalize_posts(
        posts_raw, provider="scweet-compatible-adapter", account=account, limit=1
    )
    assert len(posts) == 1
    post = posts[0]
    assert post.post_id == "9001"
    assert post.author_account_id == "1001"
    assert post.author_username == "example_org"
    assert post.text.startswith("Long full text")
    assert post.created_at == datetime(2026, 1, 15, 10, 0, tzinfo=timezone.utc)
    assert post.metrics == {
        "like_count": 50,
        "reply_count": 5,
        "repost_count": 10,
        "quote_count": 0,
        "bookmark_count": 2,
        "impression_count": 321,
    }
    assert post.hashtags == ["OSINT"]
    assert post.urls == ["https://example.org/report"]
    assert post.mentions == [Mention(user_id="1002", username="partner_user")]
    assert post.in_reply_to_post_id == "8999"
    assert post.quoted_post_id == "8998"
    assert post.reposted_post_id is None
    assert post.source_url == "https://x.com/example_org/status/9001"
    assert post.canonical_url == "https://x.com/example_org/status/9001"
    assert len(post.media) == 2
    assert post.media[0].alt_text == "Chart alt"
    assert post.media[1].url == "https://video.twimg.com/high.mp4"
    assert post.media[0].source_url == "https://x.com/example_org/status/9001"
    assert post.missing_fields == []

    page = adapter.parse_post_page(posts_raw, kind="profile_timeline")
    assert [record.tweet_id for record in page.records] == ["9001", "9002"]
    assert page.cursor == "NEXT_PAGE"
    assert adapter.parse_post_page(posts_raw, kind="profile_media").cursor == "NEXT_PAGE"

    collection = adapter.build_collection(
        profile_raw,
        posts_raw,
        provider="scweet-compatible-adapter",
        fallback_username="example_org",
        limit=2,
        limitations=["unit-test limitation"],
    )
    assert collection.provider == "scweet-compatible-adapter"
    assert collection.account.username == "example_org"
    assert [post.post_id for post in collection.posts] == ["9001", "9002"]
    assert collection.next_cursor == "NEXT_PAGE"
    assert any("no network" in note.lower() for note in collection.limitations)
    assert "unit-test limitation" in collection.limitations

    # Missing metrics stay absent rather than being filled with zeros.
    second = page.records[1]
    assert second.likes is None
    assert second.comments == 2
    assert "text" not in second.missing_fields

    prov = adapter.provenance(profile_raw, provider="scweet-compatible-adapter")
    assert prov.content_sha256 == hashlib.sha256(profile_raw.body).hexdigest()
    assert prov.source_url == profile_raw.source_url
    assert prov.notes and any("Offline provenance" in note for note in prov.notes)


def test_scweet_adapter_bundle_shapes_and_error_handling():
    adapter = ScweetPayloadAdapter()
    profile_raw = _raw(_profile_payload())
    bundle = adapter.normalize_bundle(profile_raw, provider="scweet-compatible-adapter")
    assert [account.username for account in bundle.accounts] == ["example_org"]
    assert "no network transport" in bundle.limitations[0].lower()

    search_payload = {
        "data": {
            "search_by_raw_query": {
                "search_timeline": {
                    "timeline": {
                        "instructions": [
                            {
                                "entries": [
                                    {
                                        "entryId": "tweet-9001",
                                        "content": {
                                            "itemContent": {
                                                "tweet_results": {
                                                    "result": _tweet_result("9001")
                                                }
                                            }
                                        },
                                    }
                                ]
                            }
                        ]
                    }
                }
            }
        }
    }
    search_bundle = adapter.normalize_bundle(_raw(search_payload), provider="p")
    assert [post.post_id for post in search_bundle.posts] == ["9001"]

    conversation_bundle = adapter.normalize_bundle(
        _raw(
            {
                "data": {
                    "threaded_conversation_with_injections_v2": {
                        "instructions": [
                            {
                                "entries": [
                                    {
                                        "entryId": "tweet-9001",
                                        "content": {
                                            "itemContent": {
                                                "tweet_results": {
                                                    "result": _tweet_result("9001")
                                                }
                                            }
                                        },
                                    }
                                ]
                            }
                        ]
                    }
                }
            }
        ),
        provider="p",
    )
    assert [post.post_id for post in conversation_bundle.posts] == ["9001"]

    lookup_bundle = adapter.normalize_bundle(
        _raw({"data": {"tweetResult": [{"result": _tweet_result("9001")}]}}),
        provider="p",
    )
    assert [post.post_id for post in lookup_bundle.posts] == ["9001"]

    user_bundle = adapter.normalize_bundle(
        _raw({"data": {"users": [{"result": _user_result()}]}}),
        provider="p",
    )
    assert [account.username for account in user_bundle.accounts] == ["partner_user"]

    with pytest.raises(ProviderMalformedResponse):
        adapter.normalize_bundle(_raw({"data": {"unexpected": True}}), provider="p")
    with pytest.raises(ProviderMalformedResponse):
        adapter.parse_profile_record(_raw({}, body=b"not-json"))
    with pytest.raises(ProviderMalformedResponse):
        adapter.parse_profile_record(_raw({"data": {}}))
    with pytest.raises(ProviderMalformedResponse):
        adapter.parse_post_page(_raw({}), kind="unsupported-kind")
    with pytest.raises(ProviderMalformedResponse):
        adapter.parse_post_page(_raw({"data": {"user": {"result": {}}}}), kind="profile_timeline")


class _NoCallTransport:
    def __init__(self, auth: TransportAuthorisation, caps: Iterable[CapabilityName] = ()) -> None:
        self.auth = auth
        self.caps = list(caps)
        self.called = False

    def authorisation(self) -> TransportAuthorisation:
        return self.auth

    def capability_names(self) -> Iterable[CapabilityName]:
        return self.caps

    def fetch_profile(self, username: str) -> RawResponse:
        self.called = True
        raise AssertionError("A blocked transport must never be called")

    def fetch_posts(self, username: str, limit: int = 10, cursor=None):
        self.called = True
        raise AssertionError("A blocked transport must never be called")


@pytest.mark.parametrize(
    "auth",
    [
        TransportAuthorisation(permitted=False, verified=True, zero_cost=True, basis="not permitted"),
        TransportAuthorisation(permitted=True, verified=False, zero_cost=True, basis="not verified"),
        TransportAuthorisation(permitted=True, verified=True, zero_cost=False, basis="not zero cost"),
    ],
)
def test_scweet_compatible_provider_never_advertises_unattested_transport(auth):
    transport = _NoCallTransport(auth, [CapabilityName.PROFILE, CapabilityName.POSTS])
    provider = ScweetCompatibleProvider(transport=transport)
    report = provider.capabilities()
    assert report.status == ProviderStatus.BLOCKED
    assert report.source_kind == "none"
    assert {cap.name for cap in report.capabilities} == set(CapabilityName)
    assert all(cap.supported is False and cap.permitted is False for cap in report.capabilities)
    assert all(cap.zero_cost is False for cap in report.capabilities)
    assert provider.health().status == ProviderStatus.BLOCKED
    with pytest.raises(ProviderAccessBlocked) as exc:
        provider.get_profile("example_org")
    assert exc.value.code == "access_blocked"
    with pytest.raises(ProviderAccessBlocked):
        provider.get_posts("example_org", limit=1)
    with pytest.raises(ProviderAccessBlocked):
        provider.get_post("9001")
    with pytest.raises(ProviderAccessBlocked):
        provider.get_supported_interactions("9001")
    assert transport.called is False

    plain = ScweetCompatibleProvider()
    assert plain.capabilities().status == ProviderStatus.BLOCKED
    assert plain.health().status == ProviderStatus.BLOCKED
    assert all(cap.supported is False for cap in plain.capabilities().capabilities)
    with pytest.raises(ProviderAccessBlocked):
        plain.get_profile("example_org")


class _PayloadTransport:
    def __init__(
        self,
        auth: TransportAuthorisation,
        caps: Iterable[CapabilityName],
        *,
        profile_payload: dict[str, Any] | None = None,
        posts_payload: dict[str, Any] | None = None,
        post_payload: dict[str, Any] | None = None,
    ) -> None:
        self.auth = auth
        self.caps = list(caps)
        self.profile_payload = profile_payload or _profile_payload()
        self.posts_payload = posts_payload or {
            "data": {
                "user": {
                    "result": {
                        "timeline": {
                            "timeline": {
                                "instructions": [
                                    {
                                        "entries": [
                                            {
                                                "entryId": "tweet-9001",
                                                "content": {
                                                    "itemContent": {
                                                        "tweet_results": {
                                                            "result": _tweet_result("9001")
                                                        }
                                                    }
                                                },
                                            },
                                            {
                                                "entryId": "cursor-bottom-1",
                                                "content": {
                                                    "cursorType": "Bottom",
                                                    "value": "PAGE_2",
                                                },
                                            },
                                        ]
                                    }
                                ]
                            }
                        }
                    }
                }
            }
        }
        self.post_payload = post_payload or {
            "data": {"tweetResult": [{"result": _tweet_result("9001")}]}
        }
        self.calls: list[str] = []

    def authorisation(self) -> TransportAuthorisation:
        return self.auth

    def capability_names(self) -> Iterable[CapabilityName]:
        return self.caps

    def fetch_profile(self, username: str) -> RawResponse:
        self.calls.append(f"profile:{username}")
        return _raw(self.profile_payload, path="/test/scweet/profile")

    def fetch_posts(self, username: str, limit: int = 10, cursor=None):
        self.calls.append(f"posts:{username}:{limit}:{cursor}")
        return _raw(self.posts_payload, path="/test/scweet/posts"), "TRANSPORT_NEXT"

    def fetch_post(self, post_id: str) -> RawResponse:
        self.calls.append(f"post:{post_id}")
        return _raw(self.post_payload, path="/test/scweet/post")


def test_scweet_compatible_provider_maps_and_gates_attested_test_transport():
    auth = TransportAuthorisation(
        permitted=True,
        verified=True,
        zero_cost=True,
        basis="In-memory unit-test transport only; no network and not live data.",
    )
    transport = _PayloadTransport(auth, list(CapabilityName))
    provider = ScweetCompatibleProvider(transport=transport)
    report = provider.capabilities()
    assert report.status == ProviderStatus.PARTIAL
    assert report.source_kind == "approved_transport + scweet_compat_adapter"
    unsupported = {cap.name for cap in report.capabilities if not cap.supported}
    assert unsupported == {CapabilityName.SEARCH, CapabilityName.REPLIES}
    assert all(cap.permitted and cap.zero_cost for cap in report.capabilities if cap.supported)
    assert provider.health().status == ProviderStatus.PARTIAL

    profile = provider.get_profile("example_org")
    assert profile.account.username == "example_org"
    assert profile.raw.source_url.endswith("/test/scweet/profile")
    posts = provider.get_posts("example_org", limit=5)
    assert [post.post_id for post in posts.posts] == ["9001"]
    assert posts.next_cursor == "TRANSPORT_NEXT"
    assert posts.partial
    assert posts.raw.request_metadata["parser"]["name"] == "scweet_compat"
    timeline = provider.normalize(posts.raw)
    assert [item.post_id for item in timeline.posts] == ["9001"] and not timeline.accounts
    stalled = provider.get_posts("example_org", limit=5, cursor=posts.next_cursor)
    assert stalled.partial and stalled.next_cursor is None
    with pytest.raises(ValueError):
        provider.get_posts("example_org", limit=-1)
    post = provider.get_post("9001")
    assert post.post.post_id == "9001"
    assert len(provider.get_supported_interactions("9001")) == 9
    assert "profile:example_org" in transport.calls
    assert "posts:example_org:5:None" in transport.calls
    assert "post:9001" in transport.calls

    bundle = provider.normalize(_raw(_profile_payload()))
    assert bundle.accounts[0].username == "example_org"
    provenance = provider.provenance(_raw(_profile_payload()))
    assert provenance.provider == provider.provider_id
    assert any("scweet_compat" in note for note in provenance.notes)


def test_scweet_compatible_provider_partial_declaration_is_marked_partial_and_gated():
    auth = TransportAuthorisation(permitted=True, verified=True, zero_cost=True, basis="unit test")
    transport = _PayloadTransport(auth, [CapabilityName.PROFILE])
    provider = ScweetCompatibleProvider(transport=transport)
    report = provider.capabilities()
    assert report.status == ProviderStatus.PARTIAL
    by_name = {cap.name: cap for cap in report.capabilities}
    assert by_name[CapabilityName.PROFILE].supported is True
    assert by_name[CapabilityName.POSTS].supported is False
    assert provider.health().status == ProviderStatus.PARTIAL
    assert provider.get_profile("example_org").account.username == "example_org"
    with pytest.raises(ProviderNotSupported):
        provider.get_posts("example_org", limit=1)
    assert "posts:example_org:1:None" not in transport.calls
