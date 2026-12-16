"""Minimal in-memory inputs for parser tests. No transport or production data."""

import csv
import io
import json
from datetime import datetime, timezone

import pytest

from targetforge_x.collection.normalizer import derive_interactions
from targetforge_x.evidence.hashing import normalized_digest
from targetforge_x.models import InteractionType, Mention, Post
from targetforge_x.providers.base import ProviderUpstreamDown, RawResponse
from targetforge_x.providers.scweet_adapter import ScweetPayloadAdapter
from targetforge_x.providers.scweet_compat import extract_profile_tweets, parse_tweet_result, parse_user_result
from targetforge_x.reporting.exporters import build_csv_files


def post(node):
    return ScweetPayloadAdapter().post_from_tweet(parse_tweet_result(node), provider="unit")


def test_explicit_bio_entities_and_profile_identity():
    data = parse_user_result({
        "id": "opaque", "core": {"name": "Display", "screen_name": "handle"},
        "profile_bio": {"entities": {"description": {
            "urls": [{"url": "short", "expanded_url": "expanded"}],
            "hashtags": [{"text": "label"}],
            "user_mentions": [{"id_str": "8", "screen_name": "mentioned"}],
        }}},
        "legacy": {"id_str": "7", "url": "alias", "protected": False,
                   "normal_followers_count": 0, "fast_followers_count": "3",
                   "entities": {"url": {"urls": [{"url": "alias", "expanded_url": "site"}]}}},
    })
    account = ScweetPayloadAdapter().account_from_user(data, provider="unit", evidence_id="ev")
    assert (account.account_id, account.username, account.display_name) == ("7", "handle", "Display")
    assert account.verified is None and account.protected is False
    assert account.metrics == {"normal_followers_count": 0, "fast_followers_count": 3}
    assert account.profile_entities.website_links[0]["url"] == "alias" and account.website == "site"
    assert account.profile_entities.bio_links[0]["url"] == "short"
    assert account.bio_urls == ["expanded"] and account.profile_entities.bio_hashtags == ["label"]
    assert account.profile_entities.bio_mentions == [Mention(user_id="8", username="mentioned")]
    edge, = derive_interactions([account], [])
    assert edge.relationship_type == InteractionType.MENTIONS
    assert edge.source_entity == "account:x:7" and edge.target_entity == "account:x:8"
    assert edge.source_post_id is edge.observed_at is edge.published_at is None
    assert edge.evidence_ids == ["ev"] and edge.retrieved_at == account.collected_at
    account.evidence_id = None
    assert not derive_interactions([account], [])


def test_missing_username_and_unstructured_text_do_not_create_identity():
    profile = parse_user_result({"rest_id": "7", "legacy": {"description": "@text #text"}},
                                fallback_username="request")
    account = ScweetPayloadAdapter().account_from_user(profile, provider="unit", fallback_username="request")
    assert account.username is None and "username" in account.missing_fields
    assert not account.profile_entities.bio_mentions and not account.profile_entities.bio_hashtags


@pytest.mark.parametrize("invalid", [-1, "2.0", 4.5, True, {}, " "])
def test_invalid_counters_are_unknown(invalid):
    p = post({"rest_id": "1", "legacy": {"favorite_count": invalid, "reply_count": "0"}})
    assert "likes" in p.missing_fields and p.metrics == {"reply_count": 0}


def test_note_entities_replace_preview_even_with_empty_lists():
    node = {"rest_id": "1", "legacy": {"full_text": "preview", "entities": {
        "hashtags": [{"text": "preview"}], "urls": [{"url": "preview"}],
        "user_mentions": [{"screen_name": "preview"}],
    }}, "note_tweet": {"note_tweet_results": {"result": {
        "text": "  line 1\nline 2 ", "entity_set": {"hashtags": [{"text": "note"}]},
    }}}}
    p = post(node)
    assert p.text == "  line 1\nline 2 " and p.text_source == "note_tweet"
    assert p.hashtags == ["note"] and p.urls == p.mentions == []


def test_extended_text_and_source_entities():
    p = post({"rest_id": "3", "legacy": {"text": "preview", "extended_tweet": {
        "full_text": "full", "entities": {"urls": [{"expanded_url": "expanded"}],
                                          "user_mentions": [{"id": 9}]}}}})
    assert p.text == "full" and p.text_source == "extended_tweet"
    assert p.mentions == [Mention(user_id="9")] and p.urls == ["expanded"]


def test_references_preserve_wrapper_author_and_child_publication_separately():
    p = post({"tweet": {"rest_id": "4", "legacy": {
        "user_id_str": "40", "conversation_id_str": "1", "in_reply_to_status_id_str": "2",
        "in_reply_to_user_id_str": "20",
        "retweeted_status_result": {"result": {"tweet": {
            "rest_id": "3", "legacy": {"user_id_str": "30", "created_at": "2024-01-01T10:00:00Z"},
        }}},
    }, "quoted_status_result": {"result": {"rest_id": "5", "legacy": {"user_id_str": "50"}}}}})
    assert p.author_account_id == "40" and p.published_at is None and p.conversation_id == "1"
    refs = {r.kind: r for r in p.references}
    assert [(r.post_id, r.author_account_id) for r in p.references] == [("2", "20"), ("5", "50"), ("3", "30")]
    assert refs["repost"].published_at == datetime(2024, 1, 1, 10, tzinfo=timezone.utc)
    assert refs["reply"].published_at is refs["quote"].published_at is None
    assert Post.model_validate_json(p.model_dump_json()) == p
    p.evidence_id, p.source_url = "ev", "https://example.invalid/source"
    edges = derive_interactions([], [p])
    assert len(edges) == 4
    assert all(e.observed_at is None and e.evidence_ids == ["ev"] for e in edges)
    assert [e.source_entity for e in edges if e.relationship_type == InteractionType.AUTHORED] == ["account:x:40"]


def test_wrapped_quote_false_and_missing_are_distinct():
    assert post({"tweet": {"rest_id": "1", "legacy": {"is_quote_status": False}}}).is_quote is False
    assert post({"tweet": {"rest_id": "1"}}).is_quote is None


def test_video_and_attachment_provenance():
    media = {"id_str": "8", "type": "video", "media_url_https": "poster", "ext_alt_text": "label",
             "source_status_id_str": "4", "source_user_id_str": "9", "url": "attachment",
             "video_info": {"duration_millis": 1234, "aspect_ratio": [16, 9], "variants": [
                 {"content_type": "application/x-mpegURL", "url": "playlist"},
             ]}}
    p = post({"rest_id": "1", "legacy": {"extended_entities": {"media": [media]},
              "entities": {"urls": [{"url": "attachment"}, {"url": "external"}]}}})
    item, = p.media
    assert item.preview_url == "poster" and item.url is None and p.canonical_url is None
    assert p.urls == ["external"] and item.alt_text == "label"
    assert (item.source_user_id, item.source_status_id) == ("9", "4")
    assert item.duration_millis == 1234 and item.aspect_ratio == (16, 9)
    tables = build_csv_files({"investigation": {"investigation_id": "unit"},
                              "media": [item.model_dump(mode="json")]})
    row, = csv.DictReader(io.StringIO(tables["media.csv"]))
    assert json.loads(row["aspect_ratio_json"]) == [16, 9]
    assert json.loads(row["variants_json"]) == item.variants
    original = normalized_digest(p)
    item.duration_millis += 1
    assert normalized_digest(p) != original


def timeline(*entries):
    return {"data": {"user": {"result": {"timeline_v2": {"timeline": {
        "instructions": [{"entries": list(entries)}]}}}}}}


def test_forward_cursor_ambiguity_and_reverse_cursor():
    previous = {"content": {"cursorType": "Previous", "value": "back"}}
    assert extract_profile_tweets(timeline(previous)).cursor is None
    assert extract_profile_tweets(timeline({"content": {"cursorType": "Bottom", "value": "  "}})).incomplete
    cursors = [{"content": {"cursorType": "Bottom", "value": key}} for key in ("a", "b")]
    assert extract_profile_tweets(timeline(*cursors)).incomplete


def test_partial_result_keeps_valid_rows_and_serialization():
    data = timeline({"entryId": "tweet-1", "content": {"itemContent": {
        "tweet_results": {"result": {"rest_id": "1"}}}}})
    data["errors"] = [{"message": "incomplete"}]
    raw = RawResponse("", "unit", json.dumps(data).encode(), representation="parsed_serialization",
                      serialization="UTF-8 JSON")
    page = ScweetPayloadAdapter().normalize_page(raw, provider="unit", limit=5)
    assert page.error_code == "incomplete_page" and page.partial
    assert [p.post_id for p in page.posts] == ["1"]
    assert page.raw.body == raw.body and page.raw.representation == "parsed_serialization"


def test_timeout_classification_keeps_response():
    raw = RawResponse("", "unit", b"", http_status=408)
    with pytest.raises(ProviderUpstreamDown) as caught:
        ScweetPayloadAdapter().normalize_page(raw, provider="unit", limit=5)
    assert caught.value.code == "request_timeout" and caught.value.response is raw



def test_repeated_attachment_and_sqlite_digest_roundtrip(tmp_path):
    from targetforge_x.models import Investigation
    from targetforge_x.storage import Repository

    video = {"id_str": "8", "type": "video", "source_user_id_str": "7",
             "video_info": {"aspect_ratio": [1, 1], "duration_millis": 0}}
    p = post({"rest_id": "1", "legacy": {"extended_entities": {"media": [video, video]},
              "full_text": "text", "in_reply_to_status_id_str": "2"}})
    assert len(p.media) == 1 and "media_identity" not in p.missing_fields
    profile = parse_user_result({"rest_id": "7", "legacy": {"entities": {"description": {
        "user_mentions": [{"id_str": "4"}], "hashtags": [{"text": "label"}],
    }}}})
    account = ScweetPayloadAdapter().account_from_user(profile, provider="unit")
    repo = Repository(tmp_path / "unit.sqlite")
    key = repo.create_investigation(Investigation(target_username="unit")).investigation_id
    repo.save_post(key, p)
    repo.save_account(key, account)
    assert normalized_digest(repo.list_posts(key)[0]) == normalized_digest(p)
    assert normalized_digest(repo.list_accounts(key)[0]) == normalized_digest(account)


def test_author_fallback_must_match_known_identity():
    record = parse_tweet_result({"rest_id": "1", "legacy": {"user_id_str": "2"}})
    p = ScweetPayloadAdapter().post_from_tweet(record, provider="unit", author_account_id="4",
                                               author_username="other")
    assert p.author_account_id == "2" and p.author_username is None and p.canonical_url is None
    assert parse_user_result({"id": "opaque", "core": {"screen_name": "known"}}).user_id is None


@pytest.mark.parametrize("entry", [
    None,
    {"entryId": "tweet-1", "content": {"itemContent": {"tweet_results": {
        "result": {"__typename": "TweetWithVisibilityResults"}}}}},
    {"content": {"items": [{"entryId": "tweet-1", "item": {"itemContent": {}}}]}},
    {"content": {"items": "invalid"}},
])
def test_broken_entries_are_partial_without_fabricating_a_post(entry):
    page = extract_profile_tweets(timeline(entry))
    assert page.incomplete and not page.records
    assert not extract_profile_tweets(timeline()).incomplete
