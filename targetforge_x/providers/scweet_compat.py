"""Pure parsing of X GraphQL-shaped payloads, adapted from Scweet.

MIT License, Copyright (c) 2020 Altimis Teams (Scweet v5.9.0,
https://github.com/Altimis/Scweet).

Only response-shape parsing and intermediate Pydantic records were adapted from
these Scweet modules:

- ``Scweet/models.py`` (``TweetUser``, ``TweetMedia``, ``TweetRecord`` shapes).
- ``Scweet/api_engine.py`` pure parsing helpers and extractors:
  ``_extract_user_result``, ``_as_int``, ``_first_present``,
  ``_first_non_empty_str``, ``_extract_user_result_profile_fields``,
  ``_map_user_result_to_profile_record``, ``_opt_int``,
  ``_tweet_result_to_record``, ``_extract_tweets_and_cursor``,
  ``_extract_profile_tweets_and_cursor``, ``_iter_module_tweet_results``,
  ``_extract_users_and_cursor_from_instructions``,
  ``_extract_follow_user_results_from_entry``,
  ``_extract_profile_timeline_instructions``,
  ``_extract_reposters_instructions``, ``_extract_search_timeline_instructions``,
  ``_extract_tweet_lookup_results``, ``_extract_user_batch_results``,
  ``_extract_conversation_tweets_and_cursor`` and
  ``_extract_trend_items`` (structure only).

Deliberately NOT adapted or invoked: Scweet's HTTP/GraphQL client, cookie or
account-session handling, account leasing, proxies, transaction-id generation,
manifest fetching, retry/cooldown logic, database tables, queue/scheduler, CLI,
or any network transport. This module performs **no network access** and only
maps raw payloads already obtained through a permitted source. Differences from
Scweet: absent counts/booleans stay ``None`` (Scweet coerces them to ``0`` /
``False``), a ``missing_fields`` list is returned, timestamps are parsed to UTC
``datetime``, and mention/media detail is preserved for evidence-backed models.
See THIRD_PARTY_NOTICES.md.
"""

from __future__ import annotations

from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import hashlib
import json
from typing import Any, Iterable, Optional

from pydantic import BaseModel, ConfigDict, Field

_TWEET_RESULT_TYPENAMES = frozenset({"", "Tweet", "TweetWithVisibilityResults"})


class ScweetModel(BaseModel):
    """Tolerant intermediate record model (unknown future fields are ignored)."""

    model_config = ConfigDict(extra="ignore", populate_by_name=True)


class ScweetMention(ScweetModel):
    user_id: Optional[str] = None
    username: Optional[str] = None


class ScweetTweetUser(ScweetModel):
    id: Optional[str] = None
    screen_name: Optional[str] = None
    name: Optional[str] = None


class ScweetMediaItem(ScweetModel):
    duration_millis: int | None = None
    aspect_ratio: tuple[int, int] | None = None
    source_status_id: str | None = None
    source_user_id: str | None = None
    media_key: str
    media_type: str = "unknown"
    url: Optional[str] = None
    preview_url: Optional[str] = None
    width: Optional[int] = None
    height: Optional[int] = None
    variants: list[dict[str, Any]] = Field(default_factory=list)
    alt_text: Optional[str] = None


class ScweetTweetMedia(ScweetModel):
    image_links: list[str] = Field(default_factory=list)
    video_links: list[str] = Field(default_factory=list)
    items: list[ScweetMediaItem] = Field(default_factory=list)


class ScweetTweetRecord(ScweetModel):
    tweet_id: str
    user: ScweetTweetUser = Field(default_factory=ScweetTweetUser)
    timestamp: Optional[str] = None
    created_at: Optional[datetime] = None
    text: Optional[str] = None
    text_source: str | None = None
    in_reply_to_user_id: str | None = None
    explicit_quote_flag: bool | None = None
    embedded_text: Optional[str] = None
    comments: Optional[int] = None
    likes: Optional[int] = None
    retweets: Optional[int] = None
    views: Optional[int] = None
    quotes: Optional[int] = None
    bookmarks: Optional[int] = None
    lang: Optional[str] = None
    hashtags: list[str] = Field(default_factory=list)
    mentions: list[str] = Field(default_factory=list)
    mention_records: list[ScweetMention] = Field(default_factory=list)
    urls: list[str] = Field(default_factory=list)
    media: ScweetTweetMedia = Field(default_factory=ScweetTweetMedia)
    tweet_url: Optional[str] = None
    author_user_id: Optional[str] = None
    conversation_id: Optional[str] = None
    in_reply_to_tweet_id: Optional[str] = None
    in_reply_to_user: Optional[str] = None
    is_quote: bool = False
    is_retweet: bool = False
    quoted_tweet_id: Optional[str] = None
    retweeted_tweet_id: Optional[str] = None
    quoted_tweet: Optional["ScweetTweetRecord"] = None
    retweeted_tweet: Optional["ScweetTweetRecord"] = None
    possibly_sensitive: Optional[bool] = None
    missing_fields: list[str] = Field(default_factory=list)
    raw: Optional[dict[str, Any]] = None


ScweetTweetRecord.model_rebuild()


class ScweetUserRecord(ScweetModel):
    user_id: Optional[str] = None
    username: Optional[str] = None
    name: Optional[str] = None
    description: Optional[str] = None
    location: Optional[str] = None
    created_at: Optional[datetime] = None
    created_at_raw: Optional[str] = None
    followers_count: Optional[int] = None
    following_count: Optional[int] = None
    statuses_count: Optional[int] = None
    favourites_count: Optional[int] = None
    media_count: Optional[int] = None
    listed_count: Optional[int] = None
    verified: Optional[bool] = None
    blue_verified: Optional[bool] = None
    protected: Optional[bool] = None
    identity_verified: Optional[bool] = None
    verification_type: Optional[str] = None
    profile_image_url: Optional[str] = None
    profile_banner_url: Optional[str] = None
    url: Optional[str] = None
    pinned_tweet_ids: list[str] = Field(default_factory=list)
    description_urls: list[str] = Field(default_factory=list)
    bio_mentions: list[ScweetMention] = Field(default_factory=list)
    bio_hashtags: list[str] = Field(default_factory=list)
    bio_links: list[dict[str, str]] = Field(default_factory=list)
    website_links: list[dict[str, str]] = Field(default_factory=list)
    normal_followers_count: int | None = None
    fast_followers_count: int | None = None
    missing_fields: list[str] = Field(default_factory=list)
    raw: Optional[dict[str, Any]] = None


class ScweetTweetPage(ScweetModel):
    incomplete: bool = False
    records: list[ScweetTweetRecord] = Field(default_factory=list)
    cursor: Optional[str] = None


class ScweetUserPage(ScweetModel):
    records: list[ScweetUserRecord] = Field(default_factory=list)
    cursor: Optional[str] = None


# ---------------------------------------------------------------------------
# Primitive helpers
# ---------------------------------------------------------------------------
def _dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def _first_present(*values: Any) -> Any:
    """Return the first value that is not ``None`` (a real 0 wins)."""

    for value in values:
        if value is not None:
            return value
    return None


def _first_non_empty_str(*values: Any) -> Optional[str]:
    for value in values:
        if isinstance(value, bool) or not isinstance(value, (str, int)):
            continue
        text = str(value).strip()
        if text:
            return text
    return None


def _numeric_id(value: Any) -> Optional[str]:
    # A GraphQL node ID can be opaque. Only numeric fallback IDs are public IDs.
    raw = _first_non_empty_str(value)
    return raw if raw and raw.isascii() and raw.isdigit() else None


def _opt_int(value: Any) -> Optional[int]:
    # Counts, dimensions and durations are non-negative integers. Do not truncate floats.
    if type(value) is int:
        return value if value >= 0 else None
    if isinstance(value, str) and value.strip().isascii() and value.strip().isdigit():
        try:
            return int(value)
        except ValueError:
            pass
    return None


def _opt_bool(*values: Any) -> Optional[bool]:
    for value in values:
        if value is not None:
            if isinstance(value, bool):
                return value
            if isinstance(value, str) and value.lower() in {"true", "false"}:
                return value.lower() == "true"
    return None


def parse_x_timestamp(value: Any) -> Optional[datetime]:
    """Parse X's legacy date string or an ISO timestamp into a UTC datetime."""

    if value is None:
        return None
    if isinstance(value, datetime):
        parsed = value
        if parsed.tzinfo is None:
            return parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc)
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            seconds = float(value)
        except OverflowError:
            return None
        if seconds > 10_000_000_000:  # milliseconds
            seconds /= 1000.0
        try:
            return datetime.fromtimestamp(seconds, tz=timezone.utc)
        except Exception:
            return None
    text = str(value).strip()
    if not text:
        return None
    if text.isascii() and text.isdigit() and len(text) <= 16:
        return parse_x_timestamp(int(text))
    try:
        parsed = parsedate_to_datetime(text)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc)
    except Exception:
        pass
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc)
    except Exception:
        return None


def _nested_dict(data: Any, *path: str) -> dict[str, Any]:
    current: Any = data
    for key in path:
        if not isinstance(current, dict):
            return {}
        current = current.get(key)
    return current if isinstance(current, dict) else {}


def _nested_list(data: Any, *path: str) -> list[Any]:
    current: Any = data
    for key in path:
        if not isinstance(current, dict):
            return []
        current = current.get(key)
    return current if isinstance(current, list) else []


# ---------------------------------------------------------------------------
# User parsing
# ---------------------------------------------------------------------------
def extract_user_result(payload: Any) -> Optional[dict[str, Any]]:
    """Extract ``data.user.result`` from a profile payload (Scweet structure)."""

    if not isinstance(payload, dict):
        return None
    result = _nested_dict(payload, "data", "user", "result")
    return result or None


def _links(node: dict[str, Any]) -> list[dict[str, str]]:
    rows = []
    for item in _list(node.get("urls")):
        if not isinstance(item, dict):
            continue
        fields = {key: item[key] for key in ("url", "expanded_url", "display_url")
                  if isinstance(item.get(key), str) and item[key].strip()}
        if (fields.get("expanded_url") or fields.get("url")) and fields not in rows:
            rows.append(fields)
    return rows


def _explicit_entities(node: dict[str, Any]) -> tuple[list[str], list[ScweetMention]]:
    tags = [item["text"] for item in _list(node.get("hashtags"))
            if isinstance(item, dict) and isinstance(item.get("text"), str) and item["text"].strip()]
    mentions = []
    seen = set()
    for row in _list(node.get("user_mentions")):
        if not isinstance(row, dict):
            continue
        uid = _first_non_empty_str(row.get("id_str"), row.get("user_id"), row.get("id"))
        handle = _first_non_empty_str(row.get("screen_name"), row.get("username"))
        key = (uid, None if uid else (handle or "").casefold())
        if (uid or handle) and key not in seen:
            mentions.append(ScweetMention(user_id=uid, username=handle))
            seen.add(key)
    return tags, mentions


def parse_user_result(user_result: Any, *, fallback_username: str = "") -> ScweetUserRecord:
    """Map an X user result node into a Scweet-compatible intermediate record."""

    user = user_result if isinstance(user_result, dict) else {}
    legacy = _dict(user.get("legacy"))
    core = _dict(user.get("core"))
    verification = _dict(user.get("verification"))
    privacy = _dict(user.get("privacy"))
    avatar = _dict(user.get("avatar"))
    location_node = _dict(user.get("location"))
    profile_bio = _dict(user.get("profile_bio"))
    entities = _dict(legacy.get("entities"))
    bio = _dict(profile_bio.get("entities"))
    relationship_counts = _dict(user.get("relationship_counts"))
    tweet_counts = _dict(user.get("tweet_counts"))
    action_counts = _dict(user.get("action_counts"))
    banner = _dict(user.get("banner"))
    website = _dict(user.get("website"))
    pinned_items = _dict(user.get("pinned_items"))
    verification_info = _dict(user.get("verification_info"))

    pinned_tweet_ids = [
        str(value)
        for value in (
            _list(legacy.get("pinned_tweet_ids_str"))
            or _list(pinned_items.get("tweet_ids_str"))
        )
        if value not in (None, "")
    ]
    description_node = _dict(entities.get("description")) or _dict(bio.get("description")) or bio
    bio_hashtags, bio_mentions = _explicit_entities(description_node)
    bio_links = _links(description_node)
    description_urls = [row.get("expanded_url") or row["url"] for row in bio_links]
    website_links = _links(_dict(entities.get("url"))) or _links(_dict(bio.get("url")))
    short_url = _first_non_empty_str(legacy.get("url"), website.get("url"))
    matching = next((link for link in website_links if link.get("url") == short_url), None)
    if matching is None and not short_url and website_links:
        matching = website_links[0]
    url_value = _first_non_empty_str((matching or {}).get("expanded_url"), short_url,
                                     (matching or {}).get("url"))

    created_at_raw = _first_non_empty_str(legacy.get("created_at"), core.get("created_at"))
    record = ScweetUserRecord(
        user_id=_first_non_empty_str(
            user.get("rest_id"), legacy.get("id_str"), _numeric_id(user.get("id"))
        ),
        username=_first_non_empty_str(
            legacy.get("screen_name"), core.get("screen_name")
        ),
        name=_first_non_empty_str(legacy.get("name"), core.get("name")),
        description=_first_non_empty_str(
            legacy.get("description"), profile_bio.get("description")
        ),
        location=_first_non_empty_str(legacy.get("location"), location_node.get("location")),
        created_at=parse_x_timestamp(created_at_raw),
        created_at_raw=created_at_raw,
        followers_count=_opt_int(
            _first_present(legacy.get("followers_count"), relationship_counts.get("followers"))
        ),
        following_count=_opt_int(
            _first_present(legacy.get("friends_count"), relationship_counts.get("following"))
        ),
        statuses_count=_opt_int(
            _first_present(legacy.get("statuses_count"), tweet_counts.get("tweets"))
        ),
        favourites_count=_opt_int(
            _first_present(legacy.get("favourites_count"), action_counts.get("favorites_count"))
        ),
        media_count=_opt_int(
            _first_present(legacy.get("media_count"), tweet_counts.get("media_tweets"))
        ),
        listed_count=_opt_int(legacy.get("listed_count")),
        verified=_opt_bool(legacy.get("verified"), verification.get("verified")),
        blue_verified=_opt_bool(user.get("is_blue_verified"), verification.get("is_blue_verified")),
        protected=_opt_bool(legacy.get("protected"), privacy.get("protected")),
        identity_verified=_opt_bool(verification_info.get("is_identity_verified")),
        verification_type=_first_non_empty_str(
            verification.get("verified_type"), legacy.get("verified_type")
        ),
        profile_image_url=_first_non_empty_str(
            legacy.get("profile_image_url_https"),
            legacy.get("profile_image_url"),
            avatar.get("image_url"),
        ),
        profile_banner_url=_first_non_empty_str(
            legacy.get("profile_banner_url"),
            avatar.get("banner_image_url"),
            banner.get("image_url"),
        ),
        url=url_value,
        pinned_tweet_ids=pinned_tweet_ids,
        description_urls=description_urls,
        bio_hashtags=bio_hashtags, bio_mentions=bio_mentions,
        bio_links=bio_links, website_links=website_links,
        normal_followers_count=_opt_int(legacy.get("normal_followers_count")),
        fast_followers_count=_opt_int(legacy.get("fast_followers_count")),
        raw=user,
    )

    missing: list[str] = []
    for field_name in (
        "user_id",
        "username",
        "name",
        "description",
        "location",
        "created_at",
        "followers_count",
        "following_count",
        "statuses_count",
        "favourites_count",
        "media_count",
        "listed_count",
        "verified",
        "blue_verified", "protected", "identity_verified", "verification_type", "profile_banner_url",
        "profile_image_url",
        "url",
    ):
        if getattr(record, field_name) is None:
            missing.append(field_name)
    return record.model_copy(update={"missing_fields": missing})


def parse_profile_payload(payload: Any, *, fallback_username: str = "") -> ScweetUserRecord:
    user_result = extract_user_result(payload)
    if user_result is None:
        raise ValueError("Payload does not contain data.user.result")
    return parse_user_result(user_result, fallback_username=fallback_username)


# ---------------------------------------------------------------------------
# Tweet/media parsing
# ---------------------------------------------------------------------------
def _aspect_ratio(value: Any) -> tuple[int, int] | None:
    # Adapted from Twikit Video and AnimatedGif (MIT, see THIRD_PARTY_NOTICES.md).
    if isinstance(value, (list, tuple)) and len(value) == 2:
        width, height = map(_opt_int, value)
        if width and height:
            return width, height
    return None


def _extract_media(legacy: dict[str, Any], tweet_id: str) -> ScweetTweetMedia:
    entities = _dict(legacy.get("entities"))
    raw_media = _list(_dict(legacy.get("extended_entities")).get("media")) or _list(
        entities.get("media")
    )
    image_links: list[str] = []
    video_links: list[str] = []
    items: list[ScweetMediaItem] = []
    seen: set[str] = set()
    for media in raw_media:
        if not isinstance(media, dict):
            continue
        media_url = media.get("media_url_https") or media.get("media_url")

        video = _dict(media.get("video_info"))
        best_url: Optional[str] = None
        best_rate = -1
        variants_out: list[dict[str, Any]] = []
        for variant in _list(video.get("variants")):
            if not isinstance(variant, dict):
                continue
            variants_out.append(dict(variant))
            # An m3u8 playlist is a stream index, not a file a user can save.
            if variant.get("content_type") != "video/mp4":
                continue
            variant_url = variant.get("url")
            if not isinstance(variant_url, str) or not variant_url:
                continue
            rate = _opt_int(variant.get("bitrate")) or 0
            if rate > best_rate:
                best_url, best_rate = variant_url, rate

        media_key = _first_non_empty_str(media.get("id_str"), media.get("media_key"))
        if not media_key:
            # Local attachment key, never presented as an upstream ID. Position is unstable.
            if not media_url and not variants_out:
                continue
            seed = json.dumps([tweet_id, media_url, variants_out], sort_keys=True).encode()
            media_key = "local:" + hashlib.sha256(seed).hexdigest()
        if media_key in seen:
            continue
        seen.add(media_key)
        if isinstance(media_url, str) and media_url:
            image_links.append(media_url)
        if best_url:
            video_links.append(best_url)
        media_type = _first_non_empty_str(media.get("type")) or "unknown"
        preview_url = media_url if isinstance(media_url, str) and media_url else None
        items.append(
            ScweetMediaItem(
                media_key=media_key,
                media_type=media_type,
                url=best_url if media_type in {"video", "animated_gif"} or video else preview_url,
                duration_millis=_opt_int(video.get("duration_millis")),
                aspect_ratio=_aspect_ratio(video.get("aspect_ratio")),
                source_status_id=_first_non_empty_str(media.get("source_status_id_str")),
                source_user_id=_first_non_empty_str(media.get("source_user_id_str")),
                preview_url=preview_url,
                width=_opt_int(_first_present(media.get("original_info", {}).get("width") if isinstance(media.get("original_info"), dict) else None, media.get("width"))),
                height=_opt_int(_first_present(media.get("original_info", {}).get("height") if isinstance(media.get("original_info"), dict) else None, media.get("height"))),
                variants=variants_out,
                alt_text=_first_non_empty_str(media.get("ext_alt_text")),
            )
        )
    return ScweetTweetMedia(image_links=image_links, video_links=video_links, items=items)


def _tweet_result_to_record(
    tweet_result_raw: Any, *, entry_id: str = "", remaining: int = 2,
    ancestors: frozenset[str] = frozenset(),
) -> ScweetTweetRecord:
    raw_node = tweet_result_raw if isinstance(tweet_result_raw, dict) else {}
    tweet_result = raw_node.get("tweet") if isinstance(raw_node.get("tweet"), dict) else raw_node
    legacy = _dict(tweet_result.get("legacy"))
    user_result = _nested_dict(tweet_result, "core", "user_results", "result")
    if not user_result:
        user_result = _nested_dict(tweet_result, "user_results", "result")
    user_legacy = _dict(user_result.get("legacy"))
    user_core = _dict(user_result.get("core"))

    screen_name = _first_non_empty_str(user_legacy.get("screen_name"), user_core.get("screen_name"))
    user_name = _first_non_empty_str(user_legacy.get("name"), user_core.get("name"))
    author_user_id = _first_non_empty_str(
        user_result.get("rest_id"), user_legacy.get("id_str"), legacy.get("user_id_str"),
        _numeric_id(user_result.get("id"))
    )

    tweet_id = _first_non_empty_str(
        legacy.get("id_str"), tweet_result.get("rest_id"), entry_id[6:] if entry_id.startswith("tweet-") and entry_id[6:].isdigit() else None
    ) or ""

    note = _nested_dict(tweet_result, "note_tweet", "note_tweet_results", "result")
    extended = _dict(legacy.get("extended_tweet")) or _dict(tweet_result.get("extended_tweet"))
    # Adapted from Twikit Tweet.full_text, hashtags and urls (MIT).
    # Preserve the selected text verbatim, including line breaks and whitespace.
    text = text_source = None
    entities = _dict(legacy.get("entities"))
    for source, candidate, entity_set in (
        ("note_tweet", note.get("text"), note.get("entity_set")),
        ("extended_tweet", extended.get("full_text"), extended.get("entities")),
        ("full_text", legacy.get("full_text"), None),
        ("text", legacy.get("text"), None),
    ):
        if isinstance(candidate, str) and candidate.strip():
            text, text_source = candidate, source
            if isinstance(entity_set, dict):
                entities = entity_set
            break
    timestamp = _first_non_empty_str(legacy.get("created_at"))
    created_at = parse_x_timestamp(timestamp)

    media_fields = {**legacy, **extended} if text_source == "extended_tweet" else legacy
    media = _extract_media(media_fields, tweet_id)

    quoted_raw = _dict(tweet_result.get("quoted_status_result")).get("result")
    retweeted_raw = _dict(legacy.get("retweeted_status_result")).get("result")
    quoted_node = quoted_raw if isinstance(quoted_raw, dict) and quoted_raw else None
    retweeted_node = retweeted_raw if isinstance(retweeted_raw, dict) and retweeted_raw else None

    hashtags, mention_records = _explicit_entities(entities)
    mention_names = [m.username for m in mention_records if m.username]
    attachment_links = {
        item.get(key) for group in ("entities", "extended_entities")
        for item in _list(_dict(media_fields.get(group)).get("media"))
        if isinstance(item, dict) for key in ("url", "expanded_url", "media_url_https", "media_url")
        if isinstance(item.get(key), str)
    }
    urls = [row.get("expanded_url") or row["url"] for row in _links(entities)
            if row.get("url") not in attachment_links and row.get("expanded_url") not in attachment_links]

    # Follow only inline nodes. A repost of a quote needs two hops. Limit each
    # path independently so a shared target in separate branches remains valid.
    path = ancestors | {tweet_id}

    def embedded(node: dict[str, Any] | None) -> ScweetTweetRecord | None:
        if not node or not remaining:
            return None
        inner = _dict(node.get("tweet")) or node
        key = _first_non_empty_str(_dict(inner.get("legacy")).get("id_str"), inner.get("rest_id"))
        if key and key in path:
            return None
        return _tweet_result_to_record(node, remaining=remaining - 1, ancestors=path)

    quoted_tweet = embedded(quoted_node)
    retweeted_tweet = embedded(retweeted_node)
    quoted_tweet_id = _first_non_empty_str(
        quoted_tweet.tweet_id if quoted_tweet else None, legacy.get("quoted_status_id_str"),
    )
    retweeted_tweet_id = _first_non_empty_str(
        retweeted_tweet.tweet_id if retweeted_tweet else None, legacy.get("retweeted_status_id_str"),
    )
    tweet_url = (
        f"https://x.com/{screen_name}/status/{tweet_id}"
        if screen_name and tweet_id
        else None
    )
    possibly_sensitive = (
        _opt_bool(legacy.get("possibly_sensitive"))
        if "possibly_sensitive" in legacy and legacy.get("possibly_sensitive") is not None
        else None
    )

    record = ScweetTweetRecord(
        tweet_id=tweet_id,
        user=ScweetTweetUser(id=author_user_id, screen_name=screen_name, name=user_name),
        timestamp=timestamp,
        created_at=created_at,
        text=text,
        text_source=text_source,
        embedded_text=next((child.text for child in (quoted_tweet, retweeted_tweet)
                            if child and child.text), None),
        explicit_quote_flag=_opt_bool(legacy.get("is_quote_status")),
        in_reply_to_user_id=_first_non_empty_str(legacy.get("in_reply_to_user_id_str"),
                                                 legacy.get("in_reply_to_user_id")),
        comments=_opt_int(legacy.get("reply_count")),
        likes=_opt_int(legacy.get("favorite_count")),
        retweets=_opt_int(legacy.get("retweet_count")),
        views=_opt_int(_dict(tweet_result.get("views")).get("count")),
        quotes=_opt_int(legacy.get("quote_count")),
        bookmarks=_opt_int(legacy.get("bookmark_count")),
        lang=_first_non_empty_str(legacy.get("lang")),
        hashtags=hashtags,
        mentions=mention_names,
        mention_records=mention_records,
        urls=urls,
        media=media,
        tweet_url=tweet_url,
        author_user_id=author_user_id,
        conversation_id=_first_non_empty_str(
            legacy.get("conversation_id_str"), tweet_result.get("conversation_id_str"),
            legacy.get("conversation_id")
        ),
        in_reply_to_tweet_id=_first_non_empty_str(
            legacy.get("in_reply_to_status_id_str"), legacy.get("in_reply_to_tweet_id"),
            legacy.get("in_reply_to_status_id")
        ),
        in_reply_to_user=_first_non_empty_str(legacy.get("in_reply_to_screen_name")),
        is_quote=bool(_opt_bool(legacy.get("is_quote_status")) or quoted_tweet_id or quoted_node),
        is_retweet=retweeted_node is not None or bool(legacy.get("retweeted_status_id_str")),
        quoted_tweet_id=quoted_tweet_id,
        retweeted_tweet_id=retweeted_tweet_id,
        quoted_tweet=quoted_tweet,
        retweeted_tweet=retweeted_tweet,
        possibly_sensitive=possibly_sensitive,
        raw=None if ancestors else raw_node,
    )
    missing: list[str] = []
    if not record.tweet_id:
        missing.append("tweet_id")
    raw_media = (_list(_dict(media_fields.get("extended_entities")).get("media"))
                 or _list(_dict(media_fields.get("entities")).get("media")))
    if any(not isinstance(m, dict) or not _first_non_empty_str(m.get("id_str"), m.get("media_key"))
           for m in raw_media):
        missing.append("media_identity")
    if not screen_name:
        missing.append("author_username")
    if not author_user_id:
        missing.append("author_user_id")
    if record.created_at is None:
        missing.append("created_at")
    if record.text is None:
        missing.append("text")
    if record.lang is None:
        missing.append("lang")
    for metric in ("likes", "comments", "retweets", "quotes", "bookmarks", "views"):
        if getattr(record, metric) is None:
            missing.append(metric)
    return record.model_copy(update={"missing_fields": missing})


def parse_tweet_result(tweet_result_raw: Any, *, entry_id: str = "", nest: bool = True) -> ScweetTweetRecord:
    return _tweet_result_to_record(tweet_result_raw, entry_id=entry_id, remaining=2 if nest else 0)


# ---------------------------------------------------------------------------
# Timeline / instruction traversal
# ---------------------------------------------------------------------------
def _iter_instruction_entries(instructions: Iterable[Any]) -> Iterable[dict[str, Any]]:
    # An empty marker lets timeline parsing distinguish corruption from exhaustion.
    for instruction in instructions:
        if not isinstance(instruction, dict):
            yield {}
            continue
        if "entries" in instruction:
            entries = instruction["entries"]
            if isinstance(entries, list):
                for entry in entries:
                    yield _dict(entry)
            else:
                yield {}
        if "entry" in instruction:
            yield _dict(instruction["entry"])


def _cursor_from_entry(entry: dict[str, Any]) -> tuple[Optional[str], Optional[str]]:
    entry_id = str(entry.get("entryId") or "")
    content = _dict(entry.get("content"))
    value = content.get("value")
    cursor_type = str(content.get("cursorType") or "").strip().lower()
    if not isinstance(value, str) or not value.strip():
        return None, None
    bottom = bool(
        entry_id.startswith("cursor-bottom-") or cursor_type in {"bottom", "showmorethreads"}
    )
    if cursor_type in {"top", "previous"} or entry_id.startswith(("cursor-top-", "cursor-previous-")):
        return None, None
    generic = entry_id.startswith("cursor-") or bool(cursor_type)
    return (value if bottom else None, value if generic else None)


def _iter_module_tweet_results(content: dict[str, Any]) -> Iterable[tuple[str, dict[str, Any]]]:
    for node in _list(content.get("items")):
        if not isinstance(node, dict):
            yield "", {}
            continue
        item_obj = node.get("item") if isinstance(node.get("item"), dict) else node
        item_content = _dict(item_obj.get("itemContent"))
        if item_content.get("promotedMetadata"):
            continue
        tweet_result = _nested_dict(item_content, "tweet_results", "result")
        entry_id = str(node.get("entryId") or "")
        if not tweet_result and not entry_id.startswith("tweet-") and "tweet_results" not in item_content:
            continue
        yield entry_id, tweet_result


def dedupe_tweets(records: Iterable[ScweetTweetRecord]) -> list[ScweetTweetRecord]:
    seen: set[str] = set()
    out: list[ScweetTweetRecord] = []
    for record in records:
        key = record.tweet_id
        if not key or key in seen:
            continue
        seen.add(key)
        out.append(record)
    return out


def _extract_tweets_from_instructions(instructions: Iterable[Any]) -> ScweetTweetPage:
    records: list[ScweetTweetRecord] = []
    incomplete = False

    def add_result(key: str, result: dict[str, Any]) -> None:
        nonlocal incomplete
        node = _dict(result.get("tweet")) or result
        if (str(result.get("__typename") or "") not in _TWEET_RESULT_TYPENAMES
                or not (node.get("rest_id") or _dict(node.get("legacy")))):
            incomplete = True
            return
        records.append(parse_tweet_result(result, entry_id=key))

    bottom_cursor: Optional[str] = None
    fallback_cursor: Optional[str] = None
    for entry in _iter_instruction_entries(instructions):
        entry_id = str(entry.get("entryId") or "")
        content = _dict(entry.get("content"))
        bottom, generic = _cursor_from_entry(entry)
        if bottom:
            if bottom_cursor and bottom_cursor != bottom:
                incomplete = True
            bottom_cursor = bottom
        elif (entry_id.startswith("cursor-bottom-") or
              str(content.get("cursorType")).strip().lower() in {"bottom", "showmorethreads"}):
            incomplete = True
        if generic and fallback_cursor is None:
            fallback_cursor = generic

        if not content or ("items" in content and not isinstance(content["items"], list)):
            incomplete = True
        for module_entry_id, module_result in _iter_module_tweet_results(content):
            add_result(module_entry_id, module_result)

        if not entry_id.startswith("tweet-"):
            continue
        item_content = _dict(content.get("itemContent"))
        tweet_result = _nested_dict(item_content, "tweet_results", "result")
        add_result(entry_id, tweet_result)

    return ScweetTweetPage(
        records=dedupe_tweets(records), cursor=bottom_cursor or fallback_cursor,
        incomplete=incomplete or any(not record.tweet_id for record in records),
    )


def _profile_instructions(payload: dict[str, Any]) -> list[Any]:
    instructions = _nested_list(
        payload, "data", "user", "result", "timeline", "timeline", "instructions"
    )
    if not instructions:
        instructions = _nested_list(
            payload, "data", "user", "result", "timeline_v2", "timeline", "instructions"
        )
    return instructions


def extract_profile_tweets(payload: Any) -> ScweetTweetPage:
    if not isinstance(payload, dict):
        return ScweetTweetPage()
    return _extract_tweets_from_instructions(_profile_instructions(payload))


def extract_search_tweets(payload: Any) -> ScweetTweetPage:
    if not isinstance(payload, dict):
        return ScweetTweetPage()
    instructions = _nested_list(
        payload,
        "data",
        "search_by_raw_query",
        "search_timeline",
        "timeline",
        "instructions",
    )
    return _extract_tweets_from_instructions(instructions)


def extract_conversation_tweets(payload: Any, *, focal_tweet_id: str = "") -> ScweetTweetPage:
    if not isinstance(payload, dict):
        return ScweetTweetPage()
    instructions = _nested_list(
        payload,
        "data",
        "threaded_conversation_with_injections_v2",
        "instructions",
    )
    page = _extract_tweets_from_instructions(instructions)
    focal = str(focal_tweet_id or "").strip()
    if focal:
        page = page.model_copy(
            update={"records": [record for record in page.records if record.tweet_id != focal]}
        )
    return page


def extract_tweet_lookup(payload: Any) -> list[ScweetTweetRecord]:
    if not isinstance(payload, dict):
        return []
    rows = _nested_list(payload, "data", "tweetResult")
    out: list[ScweetTweetRecord] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        # A deleted tweet answers a row without a tweet node: no record, no error.
        result = row.get("result")
        if not isinstance(result, dict) or not result:
            continue
        if str(result.get("__typename") or "") not in _TWEET_RESULT_TYPENAMES:
            continue
        out.append(parse_tweet_result(result, entry_id=f"tweet-{result.get('rest_id') or ''}"))
    return dedupe_tweets(out)


# ---------------------------------------------------------------------------
# Followers / following / reposters / search-users / user batches
# ---------------------------------------------------------------------------
def _extract_follow_user_results_from_entry(entry: dict[str, Any]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    content = entry.get("content") if isinstance(entry, dict) else None
    if not isinstance(content, dict):
        return out

    def _append_from_item(item: Any) -> None:
        if not isinstance(item, dict):
            return
        item_content = item.get("itemContent") if isinstance(item.get("itemContent"), dict) else item
        user_result = _nested_dict(item_content, "user_results", "result")
        if user_result:
            out.append(user_result)

    _append_from_item(content.get("itemContent"))
    if isinstance(content.get("item"), dict):
        _append_from_item(_dict(content.get("item")).get("itemContent"))

    for node in _list(content.get("items")):
        if not isinstance(node, dict):
            continue
        item_obj = node.get("item") if isinstance(node.get("item"), dict) else node
        if isinstance(item_obj, dict):
            _append_from_item(item_obj.get("itemContent"))
        _append_from_item(node.get("itemContent"))
    return out


def _extract_users_from_instructions(instructions: Iterable[Any]) -> ScweetUserPage:
    users: list[ScweetUserRecord] = []
    bottom_cursor: Optional[str] = None
    fallback_cursor: Optional[str] = None
    for entry in _iter_instruction_entries(instructions):
        bottom, generic = _cursor_from_entry(entry)
        if bottom:
            bottom_cursor = bottom
        if generic and fallback_cursor is None:
            fallback_cursor = generic
        for user_result in _extract_follow_user_results_from_entry(entry):
            users.append(parse_user_result(user_result))
    deduped: list[ScweetUserRecord] = []
    seen: set[str] = set()
    for user in users:
        key = f"id:{user.user_id}" if user.user_id else f"username:{(user.username or '').casefold()}"
        if key in seen or key in {"id:", "username:"}:
            continue
        seen.add(key)
        deduped.append(user)
    return ScweetUserPage(records=deduped, cursor=bottom_cursor or fallback_cursor)


def extract_follow_users(payload: Any) -> ScweetUserPage:
    if not isinstance(payload, dict):
        return ScweetUserPage()
    return _extract_users_from_instructions(_profile_instructions(payload))


def extract_reposters_users(payload: Any) -> ScweetUserPage:
    if not isinstance(payload, dict):
        return ScweetUserPage()
    instructions = _nested_list(
        payload, "data", "retweeters_timeline", "timeline", "instructions"
    )
    return _extract_users_from_instructions(instructions)


def extract_search_users(payload: Any) -> ScweetUserPage:
    if not isinstance(payload, dict):
        return ScweetUserPage()
    instructions = _nested_list(
        payload,
        "data",
        "search_by_raw_query",
        "search_timeline",
        "timeline",
        "instructions",
    )
    return _extract_users_from_instructions(instructions)


def extract_user_batch(payload: Any) -> list[ScweetUserRecord]:
    if not isinstance(payload, dict):
        return []
    records: list[ScweetUserRecord] = []
    for row in _nested_list(payload, "data", "users"):
        if not isinstance(row, dict):
            continue
        result = row.get("result")
        if isinstance(result, dict) and result:
            records.append(parse_user_result(result))
    return records


def parser_metadata() -> dict[str, str]:
    """Describe the adapted parser without implying any live transport."""

    return {
        "name": "scweet_compat",
        "version": "5.9.0-adapted.5",
        "adapted_from": "Scweet v5.9.0 (MIT, Copyright (c) 2020 Altimis Teams)",
        "scope": "pure response-shape parsing only; no network, cookies, auth or GraphQL transport",
        "source_modules": "Scweet/models.py; Scweet/api_engine.py (pure parsing helpers)",
    }
