"""Offline twscrape aggregate JSON importer.

Imports a single twscrape ``aggregate`` JSON artifact (profile, about, network
samples, timeline/search rows and the retained raw GraphQL payload sections)
into a NEW isolated investigation. No network access is performed and no
provider is contacted. The source file is never modified.

Design rules:

- Every retained evidence body is the canonical-JSON serialization of a source
  ``raw`` section (or of the exact flattened rows consumed). The source tool did
  not retain original network bytes, so every record is honestly labelled
  ``parsed_serialization`` and its provenance hash is verified where the source
  recorded one.
- Normalized entities are built ONLY from the ``data`` flattened rows. Raw
  payloads index extra embedded/recommended records and never feed entities.
- Followers/following/verified-followers details stay restricted unless an
  explicit scoped network authorization covers the target; the raw artifact is
  still retained and its evidence download is gated.
- Imports are idempotent per source SHA-256: replaying the same artifact returns
  the already created investigation instead of writing a second one.
"""

from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

from ..evidence.hashing import canonical_json_bytes, sha256_bytes
from ..models import Account, Media, Mention, Post, PostReference, utc_now
from ..providers.base import (
    DatasetPage,
    DatasetSummary,
    PostsFetch,
    ProviderCollection,
    RawResponse,
)
from ..providers.twscrape_provider import RT_PREFIX_RE

IMPORT_SCHEMA_VERSION = "targetforge.twscrape_import.v1"
SERIALIZATION_LABEL = "canonical-json"
PARSER_LABEL = "twscrape-aggregate-import-v1"

NETWORK_DATASETS = ("followers", "following", "verified_followers")

POST_SECTIONS = (
    "tweets",
    "replies_authored",
    "mentions_received",
    "search_from_target",
    "search_merged",
    "own_tweets",
    "context_tweets",
    "resolved_referenced_tweets",
)

# Flattened sections backed by a dedicated retained raw payload.
RAW_BACKED_SECTIONS = {
    "tweets": "tweets",
    "replies_authored": "replies_authored",
    "mentions_received": "search",
    "search_from_target": "search",
    "search_merged": "search",
    "resolved_referenced_tweets": "referenced_tweets",
}

DATASET_NAMES = (
    "profile",
    "about",
    "posts",
    "replies",
    "own_tweets",
    "context_tweets",
    "mentions",
    "media",
    "followers",
    "following",
    "verified_followers",
    "referenced_tweets",
    "unavailable_references",
    "search",
)


class TwscrapeImportError(ValueError):
    """The artifact is malformed or its identity/provenance cannot be trusted."""


def _parse_ts(value: Any) -> Optional[datetime]:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def _decimal_id(value: Any) -> Optional[str]:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return str(value)
    if isinstance(value, str) and value.strip() and value.strip().isdigit():
        return value.strip()
    return None


# ---------------------------------------------------------------------------
# Network authorization (offline, scoped, explicit)
# ---------------------------------------------------------------------------
def load_network_authorization(path: str | Path | None) -> dict[str, dict[str, bool]]:
    """Load a scoped network authorization document (no network, no secrets).

    Expected shape: ``{"black1hp": {"followers": true, ...}}``.
    """

    if not path:
        return {}
    source = Path(path).expanduser().resolve()
    try:
        payload = json.loads(source.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise TwscrapeImportError(
            f"Network authorization file could not be read: {exc}"
        ) from exc
    if not isinstance(payload, dict):
        raise TwscrapeImportError("Network authorization must be a JSON object")
    normalized: dict[str, dict[str, bool]] = {}
    for username, scopes in payload.items():
        if not isinstance(username, str) or not username.strip():
            continue
        if not isinstance(scopes, dict):
            raise TwscrapeImportError("Network authorization scopes must be objects")
        clean: dict[str, bool] = {}
        for dataset, allowed in scopes.items():
            if dataset not in NETWORK_DATASETS:
                continue
            if not isinstance(allowed, bool):
                raise TwscrapeImportError(
                    f"Network authorization for {dataset} must be a boolean"
                )
            clean[dataset] = allowed
        normalized[username.casefold()] = clean
    return normalized


def network_authorized(
    authorization: dict[str, dict[str, bool]] | None,
    username: str,
    dataset: str,
) -> bool:
    scopes = (authorization or {}).get((username or "").casefold(), {})
    return scopes.get(dataset) is True


# ---------------------------------------------------------------------------
# Flattened-row mappers (snscrape/twscrape field shapes)
# ---------------------------------------------------------------------------
def map_account(user_row: dict[str, Any], *, collected_at: datetime) -> Account:
    """Map a flattened snscrape User row into an ``Account``."""

    account_id = _decimal_id(user_row.get("id_str")) or _decimal_id(user_row.get("id"))
    username = (user_row.get("username") or "").strip() or None
    raw_extra = (
        user_row.get("raw_extra") if isinstance(user_row.get("raw_extra"), dict) else {}
    )
    website = raw_extra.get("website")
    if not isinstance(website, str) or not website.strip():
        website = None
    metrics: dict[str, int] = {}
    for source, target in (
        ("followersCount", "followers_count"),
        ("friendsCount", "following_count"),
        ("statusesCount", "post_count"),
        ("favouritesCount", "favourites_count"),
        ("mediaCount", "media_count"),
    ):
        value = user_row.get(source)
        if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
            metrics[target] = value
    missing = [
        field
        for field, value in (("username", username), ("account_id", account_id))
        if value is None
    ]
    bio_links: list[dict[str, str]] = []
    bio_urls: list[str] = []
    for item in user_row.get("descriptionLinks") or []:
        if not isinstance(item, dict):
            continue
        expanded = item.get("url") or item.get("tcourl")
        if not isinstance(expanded, str) or not expanded:
            continue
        bio_urls.append(expanded)
        bio_links.append({"url": expanded, "text": str(item.get("text") or "")})
    pinned = [
        str(item) for item in (user_row.get("pinnedIds") or []) if item is not None
    ]
    return Account(
        account_id=account_id,
        username=username,
        display_name=user_row.get("displayname") or None,
        bio=user_row.get("rawDescription") or None,
        website=website,
        location=user_row.get("location") or None,
        metrics=metrics,
        verified=user_row.get("verified")
        if isinstance(user_row.get("verified"), bool)
        else None,
        verification_type=user_row.get("blueType")
        if isinstance(user_row.get("blueType"), str) and user_row.get("blueType")
        else None,
        profile_image_url=user_row.get("profileImageUrl") or None,
        banner_url=user_row.get("profileBannerUrl") or None,
        blue_verified=user_row.get("blue")
        if isinstance(user_row.get("blue"), bool)
        else None,
        protected=user_row.get("protected")
        if isinstance(user_row.get("protected"), bool)
        else None,
        pinned_post_ids=pinned,
        bio_urls=bio_urls,
        profile_entities={
            "bio_mentions": [],
            "bio_hashtags": [],
            "bio_links": bio_links,
            "website_links": [],
        },
        created_at=_parse_ts(user_row.get("created")),
        source_url=f"https://x.com/{username}" if username else None,
        collected_at=collected_at,
        provider="twscrape",
        missing_fields=missing,
    )


def map_media(media_dict: dict[str, Any] | None) -> list[Media]:
    """Map a flattened ``media`` object (photos/videos/animated) into media rows."""

    if not isinstance(media_dict, dict):
        return []
    result: list[Media] = []
    for kind, media_type in (
        ("photos", "photo"),
        ("videos", "video"),
        ("animated", "animated_gif"),
    ):
        for item in media_dict.get(kind) or []:
            if not isinstance(item, dict):
                continue
            key = _decimal_id(item.get("id_str")) or _decimal_id(item.get("id"))
            url = item.get("url")
            if not isinstance(url, str) or not url:
                continue
            if key is None:
                key = "flattened:" + sha256_bytes(url.encode("utf-8"))[:16]
            result.append(
                Media(
                    media_key=key,
                    media_type=media_type,
                    url=url,
                    preview_url=item.get("thumbUrl") or item.get("previewUrl") or None,
                    width=item.get("width")
                    if isinstance(item.get("width"), int)
                    else None,
                    height=item.get("height")
                    if isinstance(item.get("height"), int)
                    else None,
                    alt_text=item.get("altText") or None,
                    duration_millis=item.get("duration")
                    if isinstance(item.get("duration"), int)
                    and item.get("duration") >= 0
                    else None,
                    source_status_id=_decimal_id(item.get("sourceTweetIdStr")),
                    source_user_id=_decimal_id(item.get("sourceUserIdStr")),
                )
            )
    return result


def map_post(row: dict[str, Any], *, collected_at: datetime) -> Optional[Post]:
    """Map a flattened snscrape Tweet row into a ``Post`` (no raw payload reads)."""

    post_id = _decimal_id(row.get("id_str")) or _decimal_id(row.get("id"))
    if post_id is None:
        return None
    user = row.get("user") if isinstance(row.get("user"), dict) else {}
    if user.get("protected") is True:
        return None
    author_id = _decimal_id(user.get("id_str")) or _decimal_id(user.get("id"))
    author_username = (user.get("username") or "").strip() or None

    retweeted = (
        row.get("retweetedTweet")
        if isinstance(row.get("retweetedTweet"), dict)
        else None
    )
    quoted = (
        row.get("quotedTweet") if isinstance(row.get("quotedTweet"), dict) else None
    )
    in_reply_to_post_id = _decimal_id(row.get("inReplyToTweetIdStr")) or _decimal_id(
        row.get("inReplyToTweetId")
    )
    in_reply_to_user = (
        row.get("inReplyToUser") if isinstance(row.get("inReplyToUser"), dict) else {}
    )
    reposted_post_id: Optional[str] = None
    quoted_post_id: Optional[str] = None
    references: list[PostReference] = []
    if retweeted is not None:
        retweet_id = _decimal_id(retweeted.get("id_str")) or _decimal_id(
            retweeted.get("id")
        )
        retweet_user = (
            retweeted.get("user") if isinstance(retweeted.get("user"), dict) else {}
        )
        if retweet_id:
            reposted_post_id = retweet_id
            references.append(
                PostReference(
                    kind="repost",
                    post_id=retweet_id,
                    author_account_id=_decimal_id(retweet_user.get("id_str"))
                    or _decimal_id(retweet_user.get("id")),
                    author_username=(retweet_user.get("username") or "").strip()
                    or None,
                    published_at=_parse_ts(retweeted.get("date")),
                )
            )
    if quoted is not None:
        quote_id = _decimal_id(quoted.get("id_str")) or _decimal_id(quoted.get("id"))
        quote_user = quoted.get("user") if isinstance(quoted.get("user"), dict) else {}
        if quote_id:
            quoted_post_id = quote_id
            references.append(
                PostReference(
                    kind="quote",
                    post_id=quote_id,
                    author_account_id=_decimal_id(quote_user.get("id_str"))
                    or _decimal_id(quote_user.get("id")),
                    author_username=(quote_user.get("username") or "").strip() or None,
                    published_at=_parse_ts(quoted.get("date")),
                )
            )
    if not quoted_post_id:
        quoted_post_id = _decimal_id(row.get("quotedTweetIdStr")) or _decimal_id(row.get("quotedTweetId"))
        if quoted_post_id:
            references.append(PostReference(kind="quote", post_id=quoted_post_id))
    if not reposted_post_id:
        reposted_post_id = _decimal_id(row.get("retweetedTweetIdStr")) or _decimal_id(row.get("retweetedTweetId"))
        if reposted_post_id:
            references.append(PostReference(kind="repost", post_id=reposted_post_id))
    if in_reply_to_post_id:
        references.append(
            PostReference(
                kind="reply",
                post_id=in_reply_to_post_id,
                author_username=row.get("inReplyToScreenName") or None,
                author_account_id=_decimal_id(in_reply_to_user.get("id_str"))
                or _decimal_id(in_reply_to_user.get("id")),
            )
        )

    mentions = [
        Mention(
            user_id=_decimal_id(item.get("id_str")) or _decimal_id(item.get("id")),
            username=(item.get("username") or "").strip() or None,
        )
        for item in (row.get("mentionedUsers") or [])
        if isinstance(item, dict)
    ]

    metrics: dict[str, int] = {}
    for source, target in (
        ("replyCount", "reply_count"),
        ("retweetCount", "repost_count"),
        ("likeCount", "like_count"),
        ("quoteCount", "quote_count"),
        ("bookmarkedCount", "bookmark_count"),
    ):
        value = row.get(source)
        if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
            metrics[target] = value
    views = row.get("viewCount")
    if isinstance(views, int) and not isinstance(views, bool) and views >= 0:
        metrics["impression_count"] = views

    text = row.get("rawContent")
    text = text if isinstance(text, str) else None
    is_quote = (
        True
        if quoted_post_id
        else (
            row.get("isQuoteStatus")
            if isinstance(row.get("isQuoteStatus"), bool)
            else None
        )
    )
    is_retweet: Optional[bool] = (
        True if reposted_post_id else (bool(text and RT_PREFIX_RE.match(text)) or None)
    )

    missing: list[str] = []
    if author_username is None:
        missing.append("author_username")
    if author_id is None:
        missing.append("author_account_id")
    canonical = (
        f"https://x.com/{author_username}/status/{post_id}"
        if author_username and post_id
        else row.get("url")
    )
    if canonical is None:
        missing.append("canonical_url")
    urls: list[str] = []
    for item in row.get("links") or []:
        if isinstance(item, str) and item.strip():
            urls.append(item.strip())
    return Post(
        post_id=post_id,
        canonical_url=canonical,
        author_account_id=author_id,
        author_username=author_username,
        text=text,
        references=references,
        created_at=_parse_ts(row.get("date")),
        collected_at=collected_at,
        provider="twscrape",
        lang=row.get("lang") or None,
        conversation_id=str(row["conversationIdStr"])
        if row.get("conversationIdStr") is not None
        else None,
        hashtags=[
            str(item).lstrip("#")
            for item in (row.get("hashtags") or [])
            if str(item).strip()
        ],
        urls=urls,
        mentions=mentions,
        media=map_media(row.get("media")),
        metrics=metrics,
        in_reply_to_post_id=in_reply_to_post_id,
        quoted_post_id=quoted_post_id,
        reposted_post_id=reposted_post_id,
        possibly_sensitive=row.get("possibly_sensitive")
        if isinstance(row.get("possibly_sensitive"), bool)
        else None,
        is_quote=is_quote,
        is_retweet=is_retweet,
        source_url=canonical,
        missing_fields=missing,
    )


def post_row_mirror(post: Post, *, source: str) -> dict[str, Any]:
    """Mirror the live collector's per-dataset post row shape."""

    return dict(
        id=post.post_id,
        post_id=post.post_id,
        author_id=post.author_account_id,
        author_username=post.author_username,
        text=post.text,
        created_at=post.created_at.isoformat() if post.created_at else None,
        conversation_id=post.conversation_id,
        in_reply_to_post_id=post.in_reply_to_post_id,
        quoted_post_id=post.quoted_post_id,
        reposted_post_id=post.reposted_post_id,
        source=source,
    )


# ---------------------------------------------------------------------------
# Artifact validation
# ---------------------------------------------------------------------------
def validate_artifact(document: dict[str, Any]) -> dict[str, Any]:
    """Validate the aggregate document and return its verified parts."""

    metadata = document.get("metadata")
    data = document.get("data")
    raw = document.get("raw")
    provenance = document.get("provenance")
    if (
        not isinstance(metadata, dict)
        or not isinstance(data, dict)
        or not isinstance(raw, dict)
    ):
        raise TwscrapeImportError(
            "Artifact must contain metadata, data and raw objects"
        )
    if not isinstance(provenance, dict):
        raise TwscrapeImportError("Artifact must contain a provenance object")
    tool = metadata.get("tool")
    if tool != "twscrape":
        raise TwscrapeImportError(f"Unsupported source tool: {tool!r}")
    target_username = (
        (metadata.get("target_username") or "").strip().casefold().lstrip("@")
    )
    if not re.fullmatch(r"[a-z0-9_]{1,15}", target_username):
        raise TwscrapeImportError("Artifact metadata has no target username")
    profile = data.get("profile")
    if not isinstance(profile, dict):
        raise TwscrapeImportError("Artifact data has no profile row")
    profile_id = _decimal_id(profile.get("id_str")) or _decimal_id(profile.get("id"))
    profile_username = (profile.get("username") or "").strip().casefold()
    if profile_username != target_username:
        raise TwscrapeImportError(
            f"Profile identity mismatch: metadata target {target_username!r} vs row {profile_username!r}"
        )
    declared_id = _decimal_id(metadata.get("target_user_id"))
    if declared_id and profile_id and declared_id != profile_id:
        raise TwscrapeImportError("Profile user ID does not match artifact metadata")
    if profile_id is None:
        raise TwscrapeImportError("Profile row has no usable user ID")
    if not isinstance(raw.get("profile"), dict):
        raise TwscrapeImportError("Missing source profile")
    root = raw["profile"].get("data", {}).get("user", {}).get("result", {})
    if _decimal_id(root.get("rest_id")) != profile_id:
        raise TwscrapeImportError("Raw profile identity mismatch")
    about = data.get("about") or {}
    if about.get("rest_id") and _decimal_id(about["rest_id"]) != profile_id:
        raise TwscrapeImportError("About identity mismatch")
    if profile.get("protected") is not False or (root.get("privacy") or {}).get("protected") is True:
        raise TwscrapeImportError("Only confirmed public profiles may be imported")
    for section in POST_SECTIONS:
        rows = data.get(section)
        if rows is not None and not isinstance(rows, list):
            raise TwscrapeImportError(f"Data section {section} is not a list")
    for section in ("followers", "following", "verified_followers"):
        rows = data.get(section)
        if rows is not None and not isinstance(rows, list):
            raise TwscrapeImportError(f"Data section {section} is not a list")
    collected_at = _parse_ts(metadata.get("collected_at_utc"))
    if collected_at is None or collected_at.tzinfo is None:
        raise TwscrapeImportError(
            "Artifact metadata has no usable collection timestamp"
        )
    return {
        "metadata": metadata,
        "data": data,
        "raw": raw,
        "provenance": provenance,
        "target_username": target_username,
        "target_user_id": profile_id,
        "collected_at": collected_at,
    }


def verify_provenance_hashes(
    raw: dict[str, Any], provenance: dict[str, Any]
) -> list[dict[str, Any]]:
    """Verify canonical-JSON SHA-256 of each raw section against provenance."""

    checks: list[dict[str, Any]] = []
    for section in (
        "profile",
        "about",
        "followers",
        "following",
        "verified_followers",
        "tweets",
        "replies_authored",
        "referenced_tweets",
    ):
        entry = provenance.get(section)
        expected = entry.get("raw_payload_sha256") if isinstance(entry, dict) else None
        actual = None
        if section in raw:
            actual = sha256_bytes(canonical_json_bytes(raw[section]))
        checks.append(
            {
                "section": section,
                "expected_sha256": expected,
                "actual_sha256": actual,
                "verified": bool(expected and actual and expected == actual),
                "missing_raw": section not in raw,
                "missing_provenance": not expected,
            }
        )
    search = raw.get("search")
    search_entry = provenance.get("mentions_received")
    checks.append(
        {
            "section": "search",
            "expected_sha256": search_entry.get("raw_payload_sha256")
            if isinstance(search_entry, dict)
            else None,
            "actual_sha256": sha256_bytes(canonical_json_bytes(search))
            if isinstance(search, dict)
            else None,
            "verified": bool(
                isinstance(search, dict)
                and isinstance(search_entry, dict)
                and sha256_bytes(canonical_json_bytes(search))
                == search_entry.get("raw_payload_sha256")
            ),
            "missing_raw": not isinstance(search, dict),
            "missing_provenance": not isinstance(search_entry, dict),
        }
    )
    if isinstance(search, dict) and isinstance(search_entry, dict):
        subqueries = (
            search_entry.get("subqueries")
            if isinstance(search_entry.get("subqueries"), dict)
            else {}
        )
        for key, value in search.items():
            expected = (
                subqueries.get(key, {}).get("raw_payload_sha256")
                if isinstance(subqueries.get(key, {}), dict)
                else None
            )
            # The recorded subquery hash covers the canonical serialization of
            # its retained ``pages`` list, not the query label wrapper.
            covered = value.get("pages") if isinstance(value, dict) else None
            checks.append(
                {
                    "section": f"search.{key}",
                    "expected_sha256": expected,
                    "actual_sha256": sha256_bytes(canonical_json_bytes(covered))
                    if covered is not None
                    else None,
                    "verified": bool(
                        expected
                        and covered is not None
                        and sha256_bytes(canonical_json_bytes(covered)) == expected
                    ),
                    "missing_raw": covered is None,
                    "missing_provenance": not expected,
                }
            )
    return checks


# ---------------------------------------------------------------------------
# Import orchestration
# ---------------------------------------------------------------------------
def _raw_for_section(
    section: str,
    body: bytes,
    *,
    endpoint: str,
    source_url: str,
    dataset: str,
    limit: int,
    filename: str,
    source_sha256: str,
    collected_at: datetime,
    http_status: Optional[int],
    entity_refs: list[str],
    restricted: bool = False,
) -> RawResponse:
    metadata: dict[str, Any] = {
        "parser": PARSER_LABEL,
        "dataset": dataset,
        "import_source": filename,
        "import_source_sha256": source_sha256,
        "limit": int(limit),
        "section": section,
    }
    if restricted:
        metadata["restricted"] = True
    return RawResponse(
        source_url=source_url,
        endpoint=endpoint,
        body=body,
        fetched_at=collected_at,
        content_type="application/json",
        http_status=http_status,
        request_metadata=metadata,
        entity_refs=list(entity_refs),
        representation="parsed_serialization",
        serialization=SERIALIZATION_LABEL,
    )


def _dataset_item(row: dict[str, Any], capture_id: str) -> dict[str, Any]:
    return {**row, "captures": [capture_id]}


def build_import_collection(
    document: dict[str, Any],
    *,
    filename: str,
    source_sha256: str,
    authorization: dict[str, dict[str, bool]] | None,
) -> tuple[ProviderCollection, dict[str, Any]]:
    """Map a validated artifact into a ``ProviderCollection`` plus import stats."""

    validated = validate_artifact(document)
    metadata = validated["metadata"]
    data = validated["data"]
    raw = validated["raw"]
    provenance = validated["provenance"]
    target_username = validated["target_username"]
    target_id = validated["target_user_id"]
    collected_at = validated["collected_at"]
    warnings: list[str] = []
    errors: list[str] = []

    provenance_checks = verify_provenance_hashes(raw, provenance)
    if not all(check["verified"] for check in provenance_checks):
        warnings.append(
            "One or more raw-section provenance hashes do not match the canonical "
            "serialization retained in the artifact. The import proceeds and the "
            "mismatch is recorded in the manifest."
        )

    limits = metadata.get("limits") if isinstance(metadata.get("limits"), dict) else {}
    account = map_account(data["profile"], collected_at=collected_at)

    # Deduplicate posts by stable X post ID across every data section.
    posts: dict[str, Post] = {}
    sections_by_post: dict[str, list[str]] = {}
    source_rows = {}
    duplicate_rows = 0
    conflicting_rows = 0
    skipped_rows = 0
    for section in POST_SECTIONS:
        for row in data.get(section) or []:
            if not isinstance(row, dict):
                skipped_rows += 1
                continue
            post = map_post(row, collected_at=collected_at)
            if post is None:
                skipped_rows += 1
                warnings.append(f"Skipped un-mappable post row in section {section}")
                continue
            first = posts.get(post.post_id)
            if first is not None:
                duplicate_rows += 1
                author_conflict = (
                    first.author_account_id
                    and post.author_account_id
                    and first.author_account_id != post.author_account_id
                )
                time_conflict = (
                    first.created_at
                    and post.created_at
                    and first.created_at != post.created_at
                )
                if author_conflict or time_conflict:
                    conflicting_rows += 1
                    warnings.append(
                        f"Conflicting author or publication time for repeated post {post.post_id}; "
                        "only the first observation was retained."
                    )
                else:
                    sections_by_post[post.post_id].append(section)
                continue
            source_rows[post.post_id] = row
            posts[post.post_id] = post
            sections_by_post[post.post_id] = [section]

    unique_posts = list(posts.values())
    own_posts = [post for post in unique_posts if post.author_account_id == target_id]

    # ------------------------------------------------------------------
    # Raw responses (evidence bodies). ``captures`` reference these by ID.
    # ------------------------------------------------------------------
    provenance_entry = lambda section: provenance.get(section) or {}  # noqa: E731

    def last_http_status(section: str) -> Optional[int]:
        statuses = provenance_entry(section).get("http_statuses")
        if isinstance(statuses, list) and statuses:
            value = statuses[-1]
            return value if isinstance(value, int) and 200 <= value < 300 else None
        return None

    profile_raw = _raw_for_section(
        "profile",
        canonical_json_bytes(raw["profile"]),
        endpoint=str(
            provenance_entry("profile").get("operation_name") or "UserByScreenName"
        ),
        source_url=str(
            provenance_entry("profile").get("endpoint_url")
            or f"https://x.com/{target_username}"
        ),
        dataset="profile",
        limit=1,
        filename=filename,
        source_sha256=source_sha256,
        collected_at=collected_at,
        http_status=last_http_status("profile"),
        entity_refs=[f"account:x:{target_id}"],
    )

    # One posts page holds every unique post; its body is the exact consumed rows.
    posts_body_rows = list(source_rows.values())
    posts_body = canonical_json_bytes(
        {
            "schema_version": IMPORT_SCHEMA_VERSION,
            "parser": PARSER_LABEL,
            "posts": posts_body_rows,
        }
    )
    posts_raw = _raw_for_section(
        "posts",
        posts_body,
        endpoint="twscrape-aggregate-import:posts",
        source_url=f"https://x.com/{target_username}",
        dataset="posts",
        limit=len(unique_posts),
        filename=filename,
        source_sha256=source_sha256,
        collected_at=collected_at,
        http_status=None,
        entity_refs=[],
    )

    # Dedicated dataset pages for retained raw sections (provenance-verifiable).
    dataset_pages: list[DatasetPage] = []
    raw_entries: list[tuple[str, str, int]] = [
        ("about", "about", 1),
        ("followers", "followers", 10),
        ("following", "following", 10),
        ("verified_followers", "verified_followers", 10),
        ("tweets", "tweets", 10),
        ("replies_authored", "replies_authored", 10),
        ("referenced_tweets", "referenced_tweets", 8),
        ("search", "search", 10),
    ]
    for label, section, default_limit in raw_entries:
        payload = raw.get(section)
        if payload is None:
            warnings.append(
                f"Raw section {section} is missing; no evidence retained for it"
            )
            continue
        entry = provenance_entry(
            "mentions_received" if section == "search" else section
        )
        items: list[dict[str, Any]] = []
        entity_refs: list[str] = []
        available_count: Optional[int] = None
        if section == "about":
            about_row = data.get("about") or {}
            items = [about_row]
            entity_refs = [f"account:x:{target_id}"]
            available_count = 1
        elif section == "tweets":
            section_ids = [
                row.get("id_str") or row.get("id")
                for row in (data.get("tweets") or [])
                if isinstance(row, dict)
            ]
            items = [{"id": str(pid)} for pid in section_ids]
            entity_refs = [f"post:x:{pid}" for pid in section_ids]
            available_count = len(section_ids)
        elif section == "replies_authored":
            section_ids = [
                row.get("id_str") or row.get("id")
                for row in (data.get("replies_authored") or [])
                if isinstance(row, dict)
            ]
            items = [{"id": str(pid)} for pid in section_ids]
            entity_refs = [f"post:x:{pid}" for pid in section_ids]
            available_count = len(section_ids)
        elif section == "referenced_tweets":
            ref_map = raw.get("referenced_tweets") or {}
            section_ids = list(ref_map.keys())
            items = [{"id": str(pid)} for pid in section_ids]
            entity_refs = [f"post:x:{pid}" for pid in section_ids]
            available_count = len(section_ids)
        elif section == "search":
            search_raw = raw.get("search") or {}
            for key, value in search_raw.items():
                if not isinstance(value, dict):
                    continue
                items.append({"id": str(key), "query": value.get("query")})
            available_count = len(items)
        restricted = section in NETWORK_DATASETS and not network_authorized(
            authorization, target_username, section
        )
        dataset_pages.append(
            DatasetPage(
                dataset=label,
                raw=_raw_for_section(
                    section,
                    canonical_json_bytes(payload),
                    endpoint=str(entry.get("operation_name") or f"twscrape:{section}"),
                    source_url=str(
                        entry.get("endpoint_url") or f"https://x.com/{target_username}"
                    ),
                    dataset=label,
                    limit=int(entry.get("items_parsed") or default_limit),
                    filename=filename,
                    source_sha256=source_sha256,
                    collected_at=collected_at,
                    http_status=last_http_status(
                        "mentions_received" if section == "search" else section
                    ),
                    entity_refs=entity_refs,
                    restricted=restricted,
                ),
                items=items,
                available_count=int(
                    entry.get("items_parsed") or available_count or len(items)
                ),
                stop_reason=str(entry.get("stop_reason") or "imported_sample"),
            )
        )

    # ------------------------------------------------------------------
    # Dataset summaries (mirrors the live collector's shapes)
    # ------------------------------------------------------------------
    datasets: list[DatasetSummary] = []
    capture_by_label = {page.dataset: page.raw.capture_id for page in dataset_pages}
    posts_capture = posts_raw.capture_id

    def add_dataset(
        name,
        status,
        items,
        *,
        requested_limit,
        stop_reason=None,
        error_code=None,
        error_message=None,
    ):
        datasets.append(
            DatasetSummary(
                dataset=name,
                status=status,
                requested_limit=requested_limit,
                collected_count=len(items),
                returned_count=len(items),
                stop_reason=stop_reason,
                error_code=error_code,
                error_message=error_message,
                mode="twscrape aggregate import (offline)",
                items=items,
            )
        )

    add_dataset(
        "profile",
        "completed",
        [
            _dataset_item(
                {
                    "id": target_id,
                    "username": account.username,
                    "name": account.display_name,
                    "biography": account.bio,
                    "metrics": account.metrics,
                },
                profile_raw.capture_id,
            )
        ],
        requested_limit=1,
        stop_reason=str(
            provenance_entry("profile").get("stop_reason") or "single_object"
        ),
    )

    about_row = data.get("about") or {}
    about_item = {"id": target_id}
    for key in (
        "account_based_in",
        "location_accurate",
        "affiliate_username",
        "source",
        "username_changes",
        "username_last_changed_at",
        "is_identity_verified",
        "verified_since_msec",
    ):
        if key in about_row:
            about_item[key] = about_row[key]
    add_dataset(
        "about",
        "completed" if about_row and "about" in capture_by_label else "unavailable",
        [_dataset_item(about_item, capture_by_label["about"])] if about_row and "about" in capture_by_label else [],
        requested_limit=1,
        stop_reason="single_object",
    )

    own_non_replies = [post for post in own_posts if not post.in_reply_to_post_id]
    add_dataset(
        "posts",
        "completed" if own_non_replies else "empty",
        [
            _dataset_item(post_row_mirror(post, source="posts"), posts_capture)
            for post in own_non_replies
        ],
        requested_limit=int(limits.get("tweets_and_replies", 10)),
        stop_reason=str(
            provenance_entry("tweets").get("stop_reason") or "imported_sample"
        ),
    )

    reply_items: list[dict[str, Any]] = []
    for post in unique_posts:
        own = post.author_account_id == target_id
        for ref in post.references:
            if ref.kind == "reply" and (own or ref.author_account_id == target_id):
                reply_items.append(
                    _dataset_item(
                        dict(
                            post_row_mirror(post, source=post.post_id),
                            direction="authored" if own else "received",
                            in_reply_to_user_id=ref.author_account_id,
                        ),
                        posts_capture,
                    )
                )
    add_dataset(
        "replies",
        "completed" if reply_items else "empty",
        reply_items,
        requested_limit=int(limits.get("tweets_and_replies", 10)),
        stop_reason="imported_sample",
    )

    add_dataset(
        "own_tweets",
        "completed" if own_posts else "empty",
        [
            _dataset_item(post_row_mirror(post, source="own_tweets"), posts_capture)
            for post in own_posts
        ],
        requested_limit=int(limits.get("tweets_and_replies", 10)),
        stop_reason="imported_sample",
    )

    context_posts = [
        post
        for post in unique_posts
        if post.author_account_id != target_id
        and (
            "tweets" in sections_by_post[post.post_id]
            or "replies_authored" in sections_by_post[post.post_id]
        )
    ]
    add_dataset(
        "context_tweets",
        "completed" if context_posts else "empty",
        [
            _dataset_item(post_row_mirror(post, source="context_tweets"), posts_capture)
            for post in context_posts
        ],
        requested_limit=int(limits.get("tweets_and_replies", 10)),
        stop_reason="imported_sample",
    )

    mention_items: list[dict[str, Any]] = []
    for post in unique_posts:
        own = post.author_account_id == target_id
        if post.is_retweet:
            continue
        for mention in post.mentions:
            handle = mention.username
            if not handle:
                continue
            if not own and not (
                mention.user_id == target_id
                or (
                    not mention.user_id
                    and handle.casefold() == target_username.casefold()
                )
            ):
                continue
            mention_items.append(
                _dataset_item(
                    dict(
                        post_row_mirror(post, source=post.post_id),
                        direction="outgoing" if own else "incoming",
                        mentioned_username=handle,
                        mentioned_id=mention.user_id,
                    ),
                    posts_capture,
                )
            )
    add_dataset(
        "mentions",
        "completed" if mention_items else "empty",
        mention_items,
        requested_limit=int(limits.get("search_per_query", 10)),
        stop_reason=str(
            provenance_entry("mentions_received").get("stop_reason") or "imported_sample"
        ),
    )

    media_items: list[dict[str, Any]] = []
    for post in own_posts:
        for media in post.media:
            media_items.append(
                _dataset_item(
                    {
                        "post_id": post.post_id,
                        "media_key": media.media_key,
                        "type": media.media_type,
                        "url": media.url,
                        "width": media.width,
                        "height": media.height,
                    },
                    posts_capture,
                )
            )
    add_dataset(
        "media",
        "completed" if media_items else "empty",
        media_items,
        requested_limit=int(limits.get("tweets_and_replies", 10)),
        stop_reason="imported_sample",
    )

    for name in NETWORK_DATASETS:
        rows = data.get(name) or []
        authorized = network_authorized(authorization, target_username, name)
        if not authorized or name not in capture_by_label:
            add_dataset(
                name,
                "restricted",
                [],
                requested_limit=10,
                stop_reason="restricted",
                error_code="network_review_required",
                error_message=(
                    "Follow-direction details were collected by the source but are "
                    "restricted pending an explicit scoped network review authorization."
                ),
            )
            continue
        items = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            member_id = _decimal_id(row.get("id_str")) or _decimal_id(row.get("id"))
            username = (row.get("username") or "").strip() or None
            if not member_id or not username or member_id == target_id:
                continue
            src, dst = (
                (member_id, target_id)
                if name != "following"
                else (target_id, member_id)
            )
            items.append(
                _dataset_item(
                    {
                        "id": member_id,
                        "username": username,
                        "name": row.get("displayname") or username,
                        "direction": name,
                        "source_id": src,
                        "target_id": dst,
                    },
                    capture_by_label[name],
                )
            )
        add_dataset(
            name,
            "completed" if items else "empty",
            items,
            requested_limit=10,
            stop_reason="imported_sample",
        )

    referenced_by: dict[str, list[str]] = {}
    for post in unique_posts:
        for field, value in (
            ("conversationIdStr", post.conversation_id),
            ("inReplyToTweetIdStr", post.in_reply_to_post_id),
            ("quotedTweetIdStr", post.quoted_post_id),
            ("retweetedTweetIdStr", post.reposted_post_id),
        ):
            if value:
                referenced_by.setdefault(str(value), [])
                if field not in referenced_by[str(value)]:
                    referenced_by[str(value)].append(field)
    ref_capture = capture_by_label.get("referenced_tweets", posts_capture)
    ref_items = []
    for row in data.get("resolved_referenced_tweets") or []:
        if not isinstance(row, dict):
            continue
        post = next(
            (
                item
                for item in unique_posts
                if item.post_id == str(row.get("id_str") or row.get("id"))
            ),
            map_post(row, collected_at=collected_at),
        )
        if post is None:
            continue
        ref_items.append(
            _dataset_item(
                dict(
                    post_row_mirror(post, source="referenced_tweets"),
                    referenced_by_fields=referenced_by.get(post.post_id, []),
                    referenced_by=[p.post_id for p in unique_posts if any(
                        r.post_id == post.post_id for r in p.references
                    )],
                ),
                ref_capture,
            )
        )
    unavailable_items = []
    for row in data.get("unavailable_referenced_tweets") or []:
        if not isinstance(row, dict):
            continue
        pid = str(row.get("tweet_id") or "")
        if not pid:
            continue
        unavailable_items.append(
            _dataset_item(
                {
                    "id": pid,
                    "referenced_by": list(row.get("referenced_by_fields") or [])
                    or referenced_by.get(pid, []),
                    "reason": row.get("reason"),
                    "http_status": row.get("http_status"),
                },
                ref_capture,
            )
        )
    add_dataset(
        "referenced_tweets",
        "completed" if ref_items else "empty",
        ref_items,
        requested_limit=8,
        stop_reason="imported_sample",
    )
    add_dataset(
        "unavailable_references",
        "partial" if unavailable_items else "empty",
        unavailable_items,
        requested_limit=8,
        stop_reason="unavailable_reference",
        error_code="unavailable_reference",
    )

    search_items = []
    search_entry = provenance.get("mentions_received") or {}
    subqueries = (
        search_entry.get("subqueries")
        if isinstance(search_entry.get("subqueries"), dict)
        else {}
    )
    for key in sorted((raw.get("search") or {}).keys()):
        entry = subqueries.get(key) if isinstance(subqueries.get(key), dict) else {}
        search_items.append(
            _dataset_item(
                {
                    "id": str(key),
                    "query": entry.get("query") or str(key),
                    "pages_fetched": entry.get("pages_fetched"),
                    "items_parsed": entry.get("items_parsed"),
                },
                capture_by_label["search"],
            )
        )
    add_dataset(
        "search",
        "completed" if search_items else "empty",
        search_items,
        requested_limit=int(limits.get("search_per_query", 10)),
        stop_reason=str(search_entry.get("stop_reason") or "imported_sample"),
    )

    for dataset in datasets:
        for item in dataset.items:
            pid = item.get("post_id")
            if pid in sections_by_post:
                item["sections"] = sorted(set(sections_by_post[pid]))
    restricted = [item.dataset for item in datasets if item.status == "restricted"]
    skipped = [
        name
        for name in DATASET_NAMES
        if not any(item.dataset == name for item in datasets)
    ]
    stats = {
        "raw_dataset_counts": {
            section: len(data.get(section))
            if isinstance(data.get(section), list)
            else (1 if isinstance(data.get(section), dict) and data.get(section) else 0)
            for section in (
                "profile",
                "about",
                "followers",
                "following",
                "verified_followers",
                "tweets",
                "replies_authored",
                "mentions_received",
                "search_from_target",
                "search_merged",
                "own_tweets",
                "context_tweets",
                "resolved_referenced_tweets",
                "unavailable_referenced_tweets",
            )
        },
        "unique_posts": len(unique_posts),
        "unique_target_authored_posts": len(own_posts),
        "duplicate_post_rows": duplicate_rows,
        "conflicting_post_rows": conflicting_rows,
        "skipped_post_rows": skipped_rows,
        "restricted": restricted,
        "skipped_datasets": skipped,
        "warnings": warnings,
        "errors": errors,
        "provenance_checks": provenance_checks,
    }

    collection = ProviderCollection(
        provider="twscrape",
        account=account,
        organizations=[],
        posts=unique_posts,
        profile_raw=profile_raw,
        posts_raw=None,
        pages=[
            PostsFetch(raw=posts_raw, posts=unique_posts, dataset="posts", partial=True)
        ],
        dataset_pages=sorted(dataset_pages, key=lambda page: page.dataset),
        datasets=datasets,
        stop_reason="sample_only",
        partial=True,
        limitations=[
            "Imported offline from a twscrape aggregate artifact; no live collection was performed.",
            "The source retained parsed payloads only; original network bytes are unavailable.",
            "Some retained posts are authored by other accounts (context/replies) and cannot prove target activity.",
        ],
    )
    return collection, stats


def import_twscrape_aggregate(
    application,
    source: bytes,
    *,
    filename: str,
    expected_sha256: Optional[str] = None,
    network_authorization: dict[str, dict[str, bool]] | None = None,
) -> dict[str, Any]:
    """Import a twscrape aggregate artifact into a NEW investigation (offline)."""

    if not isinstance(source, (bytes, bytearray)) or not source:
        raise TwscrapeImportError("Import source must be non-empty bytes")
    source = bytes(source)
    if not re.fullmatch(r"[a-zA-Z0-9_. -]{1,150}\.json", filename, re.I):
        raise TwscrapeImportError("Use a plain JSON filename")
    if len(source) > 32 * 1024 * 1024:
        raise TwscrapeImportError("Import exceeds 32 MiB")
    source_sha256 = sha256_bytes(source)
    if expected_sha256:
        expected = str(expected_sha256).strip().lower()
        if expected != source_sha256:
            raise TwscrapeImportError(
                f"Source SHA-256 mismatch: expected {expected}, computed {source_sha256}"
            )
    try:
        document = json.loads(source.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise TwscrapeImportError(f"Import source is not valid JSON: {exc}") from exc
    if not isinstance(document, dict):
        raise TwscrapeImportError("Import source must be a JSON object")
    from .privacy import PRIVATE, SENSITIVE_TEXT

    def check_keys(value):
        if isinstance(value, dict):
            for key, child in value.items():
                if PRIVATE.search(re.sub("[^a-z0-9]", "", key.lower())) or SENSITIVE_TEXT.search(key):
                    raise TwscrapeImportError("Credential-bearing files cannot be imported")
                check_keys(child)
        elif isinstance(value, list):
            for child in value:
                check_keys(child)

        elif isinstance(value, str) and SENSITIVE_TEXT.search(value):
            raise TwscrapeImportError("Credential-bearing files cannot be imported")

    check_keys(document)
    validated = validate_artifact(document)
    target_username = validated["target_username"]

    # Idempotency: replaying the same artifact returns the existing investigation.
    import_key = f"twscrape_import:{source_sha256}"
    repository = application.repository
    for existing in repository.list_investigations():
        if import_key in existing.notes and existing.status.value == "IMPORTED":
            if application.report(existing.investigation_id)["evidence_integrity"]["status"] != "VERIFIED":
                raise TwscrapeImportError("Retained import failed integrity verification")
            return {
                "investigation_id": existing.investigation_id,
                "status": "existing",
                "target_username": existing.target_username,
                "idempotent_replay": True,
                "source_sha256": source_sha256,
                "import_key": import_key,
            }

    collection, stats = build_import_collection(
        document,
        filename=filename,
        source_sha256=source_sha256,
        authorization=network_authorization,
    )

    # The exact file is private. Section captures below are re-serialized JSON.
    collection.dataset_pages.append(DatasetPage(
        dataset="source_artifact", stop_reason="imported", available_count=1,
        raw=RawResponse(source_url=f"https://x.com/{target_username}",
            endpoint="Offline aggregate source file", body=source, content_type="application/json",
            fetched_at=validated["collected_at"], request_metadata={
                "restricted": True, "dataset": "source_artifact", "import_source": filename,
                "import_source_sha256": source_sha256, "parser": PARSER_LABEL}),
    ))
    from ..models import Investigation

    provider = next(
        (
            item
            for item in application.router.providers()
            if item.provider_id == "twscrape"
        ),
        None,
    )
    if provider is None:
        from ..providers.twscrape_provider import TwscrapeProvider

        provider = TwscrapeProvider()
    investigation = Investigation(
        investigation_id="inv_" + source_sha256[:24],
        target_username=target_username,
        target_url=f"https://x.com/{target_username}",
        requested_limit=max(1, len(collection.posts)),
        dataset_limits={
            item.dataset: item.requested_limit for item in collection.datasets
        },
        scope="Imported offline from a twscrape aggregate JSON artifact. No live collection was performed.",
        status="CREATED",
        notes=[
            import_key,
            f"Source file: {filename} (SHA-256 {source_sha256})",
            f"Source collected at: {validated['collected_at'].isoformat()}",
            f"Imported at: {utc_now().isoformat()}",
        ],
    )

    manifest_path = application._report_directory(investigation.investigation_id)
    destination = manifest_path / "import_manifest.json"
    if destination.exists() or destination.is_symlink():
        raise TwscrapeImportError("An existing import manifest cannot be overwritten")
    outcome = application.collection.import_collection(
        investigation,
        provider,
        collection,
    )

    # Verification of retained evidence (local SHA-256 and metadata checks).
    verification = application.evidence.verify_all(
        outcome.investigation.investigation_id
    )
    evidence_rows = []
    for check in verification:
        evidence_rows.append(
            {
                "evidence_id": check.evidence_id,
                "content_sha256": check.expected_sha256,
                "verified": check.valid,
                "reason": check.reason,
            }
        )
    for record in application.repository.list_evidence(
        outcome.investigation.investigation_id
    ):
        metadata = record.request_metadata or {}
        for row in evidence_rows:
            if row["evidence_id"] == record.evidence_id:
                row["restricted"] = bool(metadata.get("restricted"))
                row["dataset"] = metadata.get("dataset")

    manifest = {
        "schema_version": IMPORT_SCHEMA_VERSION,
        "source": {
            "filename": filename,
            "evidence_id": next(row["evidence_id"] for row in evidence_rows if row["dataset"] == "source_artifact"),
            "sha256": source_sha256,
            "byte_size": len(source),
            "original_path": None,
            "preserved": True,
        },
        "imported_at": utc_now().isoformat(),
        "collection": {
            "tool": validated["metadata"].get("tool"),
            "tool_version": validated["metadata"].get("version"),
            "collected_at_utc": validated["metadata"].get("collected_at_utc"),
            "collection_started_utc": validated["metadata"].get(
                "collection_started_utc"
            ),
            "collection_completed_utc": validated["metadata"].get(
                "collection_completed_utc"
            ),
            "telemetry_disabled": validated["metadata"].get("telemetry_disabled"),
            "limits": validated["metadata"].get("limits"),
            "reported_totals": collection.account.metrics,
            "collection_status": {
                item.dataset: {"status": item.status, "collected_count": item.collected_count}
                for item in collection.datasets
            },
            "source_error_count": len(document.get("errors") or []),
        },
        "investigation": {
            "investigation_id": outcome.investigation.investigation_id,
            "run_id": outcome.run.run_id,
            "target_username": target_username,
            "target_user_id": validated["target_user_id"],
            "provider": "twscrape",
            "status": outcome.investigation.status.value,
        },
        "verification": {
            "expected_hash_supplied": bool(expected_sha256),
            "source_sha256_verified": any(
                row["dataset"] == "source_artifact" and row["verified"]
                and row["content_sha256"] == source_sha256 for row in evidence_rows
            ),
            "provenance": stats["provenance_checks"],
            "evidence": evidence_rows,
            "evidence_all_valid": all(item["verified"] for item in evidence_rows),
        },
        "counts": {
            "raw_datasets": stats["raw_dataset_counts"],
            "unique_normalized": {
                "accounts": 1,
                "posts": stats["unique_posts"],
                "target_authored_posts": stats["unique_target_authored_posts"],
                "interactions": outcome.counts.get("interactions", 0),
            },
            "duplicates": {
                "posts": stats["duplicate_post_rows"],
                "conflicting_post_rows": stats["conflicting_post_rows"],
            },
            "skipped_post_rows": stats["skipped_post_rows"],
            "restricted": stats["restricted"],
            "skipped_datasets": stats["skipped_datasets"],
        },
        "warnings": stats["warnings"],
        "errors": stats["errors"],
    }
    manifest_path.mkdir(parents=True, exist_ok=True)
    with destination.open("x", encoding="utf-8") as stream:
        json.dump(manifest, stream, indent=2, ensure_ascii=False)

    return {
        "investigation_id": outcome.investigation.investigation_id,
        "run_id": outcome.run.run_id,
        "status": outcome.investigation.status.value,
        "target_username": target_username,
        "idempotent_replay": False,
        "source_sha256": source_sha256,
        "import_key": import_key,
        "manifest_path": str(manifest_path / "import_manifest.json"),
        "counts": {
            "accounts": outcome.counts.get("accounts", 0),
            "posts": outcome.counts.get("posts", 0),
            "interactions": outcome.counts.get("interactions", 0),
            "evidence": outcome.counts.get("evidence", 0),
        },
        "restricted": stats["restricted"],
        "warnings": stats["warnings"],
        "manifest": manifest,
    }
