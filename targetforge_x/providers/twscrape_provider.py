"""twscrape provider — permission-gated adapter (installed, not live-tested).

twscrape 0.21.1 (MIT, https://github.com/vladkens/twscrape) is verified
installed in the isolated ``.venv-twscrape`` environment; see
``docs/phase20-twscrape.md`` for the compatibility and authorization report.

twscrape's transport works through a pool of logged-in X accounts (login or
browser cookies) calling X's private GraphQL endpoints. That access method is
**not independently authorized** for this project, so the adapter ships
BLOCKED:

- it is registered in the default router but never selectable for collection
  while locked (health BLOCKED, every capability ``permitted=False``);
- every collection method raises ``ProviderAccessBlocked`` unless an explicit,
  scoped, expiring operator approval is configured AND
  ``TARGETFORGE_TWSCRAPE_ENABLED=1`` is set;
- no account pool is auto-discovered; the approval must name a pool file the
  operator created themselves. No login flow, cookie import, account rotation,
  retry-around-rate-limits or anti-bot workaround exists in this adapter;
- ``normalize``/``provenance`` work offline over raw GraphQL JSON so the
  evidence pipeline is testable without any live request;
- no live collection test has been performed. Until a permitted test succeeds,
  all live paths remain "requires authorization / untested".

No credentials, cookies or API keys are read, logged or stored by this module.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import sqlite3
import re
from contextlib import aclosing
from threading import Lock, Event
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, ClassVar, Optional
from urllib.parse import urlsplit

from ..collection.normalizer import RT_PREFIX_RE
from ..evidence.hashing import canonical_json_bytes
from ..offline import offline_block_reason
from ..models import (
    Account,
    CapabilityName,
    InteractionType,
    Media,
    Mention,
    Post,
    PostReference,
    ProfileEntities,
    ProviderCapabilityReport,
    ProviderHealth,
    ProviderStatus,
    utc_now,
)
from .base import (
    NormalizedBundle,
    PaginationPolicy,
    PostFetch,
    PostsFetch,
    ProfileFetch,
    Provenance,
    ProviderAccessBlocked,
    ProviderError,
    ProviderMalformedResponse,
    ProviderNotFound,
    ProviderRateLimited,
    ProviderUnavailable,
    ProviderUpstreamDown,
    RawResponse,
    XProvider,
    capability,
)

ENV_ENABLE = "TARGETFORGE_TWSCRAPE_ENABLED"
ENV_APPROVAL = "TARGETFORGE_TWSCRAPE_APPROVAL"
TWSCRAPE_VERSION = "0.21.1"

BASE_REASON = (
    "twscrape 0.21.1 is installed and its API surface is verified locally, but its access "
    "method (a pool of logged-in X accounts calling private GraphQL endpoints) is not "
    "independently authorized for this project and no live test has been performed. "
    "The adapter stays disabled until an explicit, scoped, expiring operator approval is "
    "configured and TARGETFORGE_TWSCRAPE_ENABLED=1 is set. No account pool is auto-discovered; "
    "no login flow, cookie import, account rotation or anti-bot workaround is implemented."
)

# Capabilities twscrape actually implements (verified against installed 0.21.1).
IMPLEMENTED = {
    CapabilityName.PROFILE: "user_by_login / UserByScreenName",
    CapabilityName.POSTS: "user_tweets / UserTweets (single bounded page per call)",
    CapabilityName.POST_LOOKUP: "tweet_details / TweetDetail",
    CapabilityName.INTERACTIONS: (
        "explicit references in raw tweets (mentions, replied_to, quoted, retweeted); "
        "no inferred relationships"
    ),
    CapabilityName.MEDIA: "media objects where the source returns them",
    CapabilityName.PUBLIC_METRICS: (
        "like/retweet/reply/quote/bookmark/view counts where the source returns them"
    ),
    CapabilityName.REPLIES: "user_tweets_and_replies with explicit reply references",
    CapabilityName.SEARCH: "one page each for @target, to:target and from:target",
}
NOT_IMPLEMENTED = {}

INTERACTIONS = [
    InteractionType.AUTHORED,
    InteractionType.MENTIONS,
    InteractionType.REPLIES_TO,
    InteractionType.QUOTES,
    InteractionType.REPOSTS,
    InteractionType.LINKS_TO,
    InteractionType.HAS_MEDIA,
]


@dataclass(frozen=True)
class TwscrapeApproval:
    """Operator-issued, scoped, expiring authorization record.

    Nothing in the codebase constructs this automatically. The operator must
    write an approval JSON file themselves and point ``TARGETFORGE_TWSCRAPE_APPROVAL``
    at it, then set ``TARGETFORGE_TWSCRAPE_ENABLED=1``. The pool file it names is
    never auto-discovered, and only aggregate pool health is inspected.
    """

    reference: str
    targets: frozenset[str]
    capabilities: frozenset[CapabilityName]
    expires_at: datetime
    pool_path: Path
    about: bool = False
    network: frozenset[str] = frozenset()
    network_target: str = ""
    network_limit: int = 0

    def covers(self, username: str) -> bool:
        return username.casefold().lstrip("@") in self.targets

    def expired(self) -> bool:
        return self.expires_at <= utc_now()


def load_approval_from_env() -> Optional[TwscrapeApproval]:
    """Read an operator approval file named by ``TARGETFORGE_TWSCRAPE_APPROVAL``.

    Returns ``None`` when the variable is unset. A malformed or invalid file
    raises ``ValueError`` loudly: misconfiguration must not silently enable or
    disable collection.
    """

    path_text = os.environ.get(ENV_APPROVAL, "").strip()
    if not path_text:
        return None
    path = Path(path_text).expanduser()
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"twscrape approval file {path} is unreadable: {exc}") from exc
    if not isinstance(payload, dict):
        raise ValueError("twscrape approval file must contain a JSON object")
    reference = str(payload.get("reference") or "").strip()
    if not reference:
        raise ValueError("twscrape approval requires a non-empty reference")
    raw_targets = payload.get("targets")
    if not isinstance(raw_targets, list) or not raw_targets:
        raise ValueError("twscrape approval requires a non-empty targets list")
    targets = frozenset(str(t).strip().lstrip("@").casefold() for t in raw_targets)
    if "" in targets:
        raise ValueError("twscrape approval targets must not be empty")
    raw_caps = payload.get("capabilities")
    if not isinstance(raw_caps, list) or not raw_caps:
        raise ValueError("twscrape approval requires a capabilities list")
    try:
        capabilities = frozenset(CapabilityName(str(c)) for c in raw_caps)
    except ValueError as exc:
        raise ValueError(f"twscrape approval lists an unknown capability: {exc}") from exc
    expires_text = payload.get("expires_at")
    try:
        expires_at = datetime.fromisoformat(str(expires_text))
    except (TypeError, ValueError) as exc:
        raise ValueError("twscrape approval requires an ISO-8601 expires_at") from exc
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    pool_text = payload.get("pool_path")
    if not pool_text or not isinstance(pool_text, str):
        raise ValueError("twscrape approval requires an explicit pool_path")
    network = payload.get("network_review", {})
    directions = frozenset()
    if not isinstance(network, dict):
        raise ValueError("Invalid network review")
    if network:
        if (not all(network.get(k) is True for k in (
                    "public_target_confirmed", "provider_permission", "platform_permission", "retention_permission"))
                or not isinstance(network.get("target"), str) or network["target"].casefold() not in targets
                or not isinstance(network.get("directions"), list)
                or not all(k in ("followers", "following", "verified_followers") for k in network["directions"])
                or type(network.get("max_items")) is not int or not 1 <= network["max_items"] <= 10):
            raise ValueError("Invalid scoped twscrape network review")
        directions = frozenset(network["directions"])
    return TwscrapeApproval(
        reference=reference,
        about=payload.get("about") is True,
        network=directions,
        network_target=network["target"].casefold() if directions else "",
        network_limit=network["max_items"] if directions else 0,
        targets=targets,
        capabilities=capabilities,
        expires_at=expires_at,
        pool_path=Path(pool_text).expanduser(),
    )


# ---------------------------------------------------------------------------
# Raw GraphQL JSON -> TargetForge models (offline; no twscrape import needed)
# ---------------------------------------------------------------------------
def _decimal_id(value: Any) -> Optional[str]:
    """Only decimal identifiers can identify an X account or post."""

    if type(value) not in (str, int):
        return None
    text = str(value).strip()
    if not text.isascii() or not text.isdecimal():
        return None
    return text if text.strip("0") else None


def _parse_ts(value: Any) -> Optional[datetime]:
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        try:
            # Twitter legacy format: "Wed Dec 31 16:00:00 +0000 2025"
            parsed = datetime.strptime(text, "%a %b %d %H:%M:%S %z %Y")
        except ValueError:
            return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def _index_raw_objects(
    payload: Any,
) -> tuple[dict[str, dict[str, Any]], dict[str, dict[str, Any]], set[str]]:
    """Walk raw GraphQL JSON and index User/Tweet objects by decimal rest_id.

    Returns ``(users, top_tweets, embedded_tweet_ids)``. Tweets appearing only
    under ``retweeted_status_result`` / ``quoted_status_result`` of another
    tweet are embedded parents: they are not collected timeline items and stay
    represented by their ``PostReference``. Placeholder stubs (non-decimal
    rest_id, e.g. "-1") are ignored, matching the reviewed twscrape
    experiments. When the same id appears twice, the richer object is kept.
    """

    users: dict[str, dict[str, Any]] = {}
    top_tweets: dict[str, dict[str, Any]] = {}
    embedded_tweets: dict[str, dict[str, Any]] = {}
    embedded_ids: set[str] = set()

    def keep(
        bucket: dict[str, dict[str, Any]],
        rid: Optional[str],
        node: dict[str, Any],
        embedded: bool,
    ) -> None:
        if rid is None:
            return
        if embedded:
            embedded_ids.add(rid)
            if rid not in embedded_tweets or len(node) > len(embedded_tweets[rid]):
                embedded_tweets[rid] = node
        elif rid not in bucket or len(node) > len(bucket[rid]):
            bucket[rid] = node

    def visit(node: Any, embedded: bool = False) -> None:
        if isinstance(node, dict):
            tname = node.get("__typename")
            if tname == "User":
                keep(users, _decimal_id(node.get("rest_id")) or _decimal_id((node.get("legacy") or {}).get("id_str")), node, embedded=False)
            elif tname == "Tweet":
                keep(top_tweets, _decimal_id(node.get("rest_id")) or _decimal_id((node.get("legacy") or {}).get("id_str")), node, embedded)
            elif tname == "TweetWithVisibilityResults" and isinstance(node.get("tweet"), dict):
                inner = node["tweet"]
                keep(top_tweets, _decimal_id(inner.get("rest_id")) or _decimal_id((inner.get("legacy") or {}).get("id_str")), inner, embedded)
            for key, value in node.items():
                visit(value, embedded=embedded or key in _EMBEDDING_KEYS)
        elif isinstance(node, list):
            for value in node:
                visit(value, embedded=embedded)

    visit(payload)
    # A tweet indexed both ways counts as top-level (the timeline lists it).
    for rid in embedded_ids & set(top_tweets):
        embedded_ids.discard(rid)
    return users, top_tweets, embedded_ids


_EMBEDDING_KEYS = {"retweeted_status_result", "quoted_status_result", "tweet_relationship"}


def _account_from_raw_user(node: dict[str, Any], *, provider: str, collected_at: datetime) -> Account:
    """Map a raw GraphQL User object into the TargetForge ``Account`` model."""

    legacy = node.get("legacy") if isinstance(node.get("legacy"), dict) else {}
    # Current user responses split the old legacy object across named sections.
    legacy = dict(legacy)
    for section, fields in {
        "core": {"screen_name": "screen_name", "created_at": "created_at", "name": "name"},
        "profile_bio": {"description": "description", "entities": "entities"},
        "relationship_counts": {"followers": "followers_count", "following": "friends_count"},
        "tweet_counts": {"tweets": "statuses_count", "media_tweets": "media_count"},
        "action_counts": {"favorites_count": "favourites_count"},
        "privacy": {"protected": "protected"}, "verification": {"verified": "verified"},
        "location": {"location": "location"}, "avatar": {"image_url": "profile_image_url_https"},
        "banner": {"image_url": "profile_banner_url"},
    }.items():
        group = node.get(section)
        if isinstance(group, dict):
            for key, field in fields.items():
                if group.get(key) is not None:
                    legacy[field] = group[key]
    username = (legacy.get("screen_name") or node.get("screen_name") or "").strip() or None
    account_id = _decimal_id(node.get("rest_id")) or _decimal_id(legacy.get("id_str"))
    metrics: dict[str, int] = {}
    for source, target in (
        ("followers_count", "followers_count"),
        ("friends_count", "following_count"),
        ("statuses_count", "post_count"),
        ("favourites_count", "favourites_count"),
        ("media_count", "media_count"),
    ):
        value = legacy.get(source)
        if type(value) is int and value >= 0:
            metrics[target] = value
    missing = [field for field, value in (("username", username), ("account_id", account_id)) if value is None]
    entities = legacy.get("entities") if isinstance(legacy.get("entities"), dict) else {}
    website: Optional[str] = None
    url_entity = entities.get("url") if isinstance(entities.get("url"), dict) else {}
    for item in url_entity.get("urls") or []:
        if isinstance(item, dict) and (item.get("expanded_url") or item.get("url")):
            website = str(item.get("expanded_url") or item.get("url"))
            break
    bio_urls: list[str] = []
    bio_links: list[dict[str, str]] = []
    bio_mentions: list[Mention] = []
    bio_hashtags: list[str] = []
    description = entities.get("description") if isinstance(entities.get("description"), dict) else {}
    for item in description.get("urls") or []:
        if isinstance(item, dict) and (item.get("expanded_url") or item.get("url")):
            expanded = str(item.get("expanded_url") or item.get("url"))
            bio_urls.append(expanded)
            bio_links.append({"url": expanded, "text": str(item.get("display_url") or "")})
    for item in description.get("user_mentions") or []:
        if isinstance(item, dict) and item.get("screen_name"):
            bio_mentions.append(Mention(username=str(item["screen_name"])))
    for item in description.get("hashtags") or []:
        if isinstance(item, dict) and item.get("text"):
            bio_hashtags.append(str(item["text"]).lstrip("#"))
    canonical = f"https://x.com/{username}" if username else None
    return Account(
        account_id=account_id,
        username=username,
        display_name=legacy.get("name") or None,
        bio=legacy.get("description") or None,
        website=website or (node.get("website") or {}).get("url"),
        location=legacy.get("location") or None,
        metrics=metrics,
        verified=legacy.get("verified") if isinstance(legacy.get("verified"), bool) else None,
        verification_type=legacy.get("verified_type")
        if isinstance(legacy.get("verified_type"), str)
        else None,
        profile_image_url=legacy.get("profile_image_url_https") or legacy.get("profile_image_url") or None,
        banner_url=legacy.get("profile_banner_url") or None,
        blue_verified=node.get("is_blue_verified") if isinstance(node.get("is_blue_verified"), bool) else None,
        protected=legacy.get("protected") if isinstance(legacy.get("protected"), bool) else None,
        pinned_post_ids=[str(item) for item in (legacy.get("pinned_tweet_ids_str") or [])],
        bio_urls=bio_urls,
        profile_entities=ProfileEntities(
            bio_mentions=bio_mentions, bio_hashtags=bio_hashtags, bio_links=bio_links
        ),
        created_at=_parse_ts(legacy.get("created_at")),
        source_url=canonical,
        collected_at=collected_at,
        provider=provider,
        missing_fields=missing,
    )


def _media_from_raw(node: dict[str, Any]) -> Optional[Media]:
    key = _decimal_id(node.get("id_str"))
    if key is None:
        return None
    video_info = node.get("video_info") if isinstance(node.get("video_info"), dict) else {}
    duration = video_info.get("duration_millis")
    return Media(
        media_key=key,
        media_type=str(node.get("type") or "unknown"),
        url=node.get("media_url_https") or node.get("media_url") or None,
        width=node.get("width") if isinstance(node.get("width"), int) else None,
        height=node.get("height") if isinstance(node.get("height"), int) else None,
        variants=[dict(item) for item in (video_info.get("variants") or []) if isinstance(item, dict)],
        alt_text=node.get("ext_alt_text") or None,
        duration_millis=duration if isinstance(duration, int) and duration >= 0 else None,
        source_status_id=_decimal_id(node.get("source_status_id_str")),
        source_user_id=_decimal_id(node.get("source_user_id_str")),
    )


def _ref_from_result(value: Any, kind: str) -> Optional[PostReference]:
    result = value.get("result") if isinstance(value, dict) else None
    if not isinstance(result, dict):
        return None
    legacy = result.get("legacy") if isinstance(result.get("legacy"), dict) else {}
    post_id = _decimal_id(result.get("rest_id")) or _decimal_id(legacy.get("id_str"))
    if post_id is None:
        return None
    author_username = None
    author_account_id = None
    core = result.get("core") if isinstance(result.get("core"), dict) else {}
    user_results = core.get("user_results") if isinstance(core.get("user_results"), dict) else {}
    author_result = user_results.get("result") if isinstance(user_results.get("result"), dict) else None
    if author_result is not None and author_result.get("__typename") == "User":
        author_legacy = author_result.get("legacy") if isinstance(author_result.get("legacy"), dict) else {}
        author_username = (author_result.get("core") or {}).get("screen_name") or author_legacy.get("screen_name") or None
        author_account_id = _decimal_id(author_result.get("rest_id"))
    published = _parse_ts(legacy.get("created_at"))
    if kind == "reply":
        return PostReference(
            kind="reply", post_id=post_id,
            author_account_id=author_account_id, author_username=author_username,
            published_at=published,
        )
    if kind == "quote":
        return PostReference(
            kind="quote", post_id=post_id,
            author_account_id=author_account_id, author_username=author_username,
            published_at=published,
        )
    return PostReference(
        kind="repost", post_id=post_id,
        author_account_id=author_account_id, author_username=author_username,
        published_at=published,
    )


def _post_from_raw_tweet(node: dict[str, Any], *, provider: str, collected_at: datetime) -> Optional[Post]:
    """Map a raw GraphQL Tweet object into the TargetForge ``Post`` model."""

    legacy = node.get("legacy") if isinstance(node.get("legacy"), dict) else {}
    post_id = _decimal_id(node.get("rest_id")) or _decimal_id(legacy.get("id_str"))
    if post_id is None:
        return None
    author: Optional[Account] = None
    core = node.get("core") if isinstance(node.get("core"), dict) else {}
    user_results = core.get("user_results") if isinstance(core.get("user_results"), dict) else {}
    author_node = user_results.get("result") if isinstance(user_results.get("result"), dict) else None
    if author_node is not None and author_node.get("__typename") == "User":
        if (author_node.get("privacy") or {}).get("protected") is True or (author_node.get("legacy") or {}).get("protected") is True:
            return None
        author = _account_from_raw_user(author_node, provider=provider, collected_at=collected_at)
        declared = _decimal_id(legacy.get("user_id_str"))
        if declared and declared != author.account_id:
            return None

    full_text = legacy.get("full_text")
    note_text: Optional[str] = None
    note = node.get("note_tweet") if isinstance(node.get("note_tweet"), dict) else {}
    note_result = note.get("note_tweet_results") if isinstance(note.get("note_tweet_results"), dict) else {}
    note_inner = note_result.get("result") if isinstance(note_result.get("result"), dict) else None
    if note_inner is not None and note_inner.get("text"):
        note_text = str(note_inner["text"])
    text = full_text or note_text or None
    text_source = "note_tweet" if (note_text and not full_text) else ("full_text" if full_text else None)

    entities = legacy.get("entities") if isinstance(legacy.get("entities"), dict) else {}
    mentions = [
        Mention(user_id=_decimal_id(item.get("id_str")), username=item.get("screen_name"))
        for item in entities.get("user_mentions") or []
        if isinstance(item, dict)
    ]
    hashtags = [
        str(item.get("text") or "").lstrip("#")
        for item in entities.get("hashtags") or []
        if isinstance(item, dict) and item.get("text")
    ]
    urls: list[str] = []
    for item in entities.get("urls") or []:
        if isinstance(item, dict) and (item.get("expanded_url") or item.get("url")):
            urls.append(str(item.get("expanded_url") or item.get("url")))
    domains = sorted({urlsplit(url).netloc for url in urls if urlsplit(url).netloc})

    media_index: dict[str, Media] = {}
    for source in (entities.get("media"), (legacy.get("extended_entities") or {}).get("media")):
        for item in source or []:
            if isinstance(item, dict) and (media := _media_from_raw(item)) is not None:
                media_index.setdefault(media.media_key, media)

    metrics: dict[str, int] = {}
    for source, target in (
        ("favorite_count", "like_count"),
        ("retweet_count", "repost_count"),
        ("reply_count", "reply_count"),
        ("quote_count", "quote_count"),
        ("bookmark_count", "bookmark_count"),
    ):
        value = legacy.get(source)
        if type(value) is int and value >= 0:
            metrics[target] = value
    views = node.get("views") or legacy.get("views") or {}
    view_count = views.get("count")
    if isinstance(view_count, str) and view_count.isdecimal():
        view_count = int(view_count)
    if type(view_count) is int and view_count >= 0:
        metrics["impression_count"] = view_count

    in_reply_to_post_id = _decimal_id(legacy.get("in_reply_to_status_id_str"))
    reposted_post_id: Optional[str] = None
    quoted_post_id: Optional[str] = None
    references: list[PostReference] = []
    retweeted = legacy.get("retweeted_status_result") if isinstance(legacy.get("retweeted_status_result"), dict) else {}
    retweet_ref = _ref_from_result(retweeted, "repost")
    if retweet_ref is not None and retweet_ref.post_id:
        reposted_post_id = retweet_ref.post_id
        references.append(retweet_ref)
    quoted = node.get("quoted_status_result") or legacy.get("quoted_status_result") or {}
    quote_ref = _ref_from_result(quoted, "quote")
    if quote_ref is not None and quote_ref.post_id:
        quoted_post_id = quote_ref.post_id
        references.append(quote_ref)
    if not quoted_post_id and (qid := _decimal_id(legacy.get("quoted_status_id_str"))):
        quoted_post_id = qid
        references.append(PostReference(kind="quote", post_id=qid))
    if in_reply_to_post_id:
        references.append(
            PostReference(
                kind="reply",
                post_id=in_reply_to_post_id,
                author_username=legacy.get("in_reply_to_screen_name") or None,
                author_account_id=_decimal_id(legacy.get("in_reply_to_user_id_str")),
            )
        )

    is_quote = True if quoted_post_id else (
        legacy.get("is_quote_status") if isinstance(legacy.get("is_quote_status"), bool) else None
    )
    is_retweet = True if reposted_post_id else None
    if is_retweet is None and text and RT_PREFIX_RE.match(text):
        is_retweet = True

    missing: list[str] = []
    if author is None or author.username is None:
        missing.append("author_username")
    if author is None or author.account_id is None:
        missing.append("author_account_id")
    canonical = (
        f"https://x.com/{author.username}/status/{post_id}"
        if author is not None and author.username and post_id
        else None
    )
    if canonical is None:
        missing.append("canonical_url")

    return Post(
        post_id=post_id,
        canonical_url=canonical,
        author_account_id=author.account_id if author else None,
        author_username=author.username if author else None,
        text=text,
        text_source=text_source,
        references=references,
        created_at=_parse_ts(legacy.get("created_at")),
        collected_at=collected_at,
        provider=provider,
        lang=legacy.get("lang") or None,
        conversation_id=str(legacy["conversation_id_str"])
        if legacy.get("conversation_id_str") is not None
        else None,
        hashtags=hashtags,
        urls=urls,
        domains=domains,
        mentions=mentions,
        media=list(media_index.values()),
        metrics=metrics,
        in_reply_to_post_id=in_reply_to_post_id,
        quoted_post_id=quoted_post_id,
        reposted_post_id=reposted_post_id,
        possibly_sensitive=legacy.get("possibly_sensitive")
        if isinstance(legacy.get("possibly_sensitive"), bool)
        else None,
        is_quote=is_quote,
        is_retweet=is_retweet,
        source_url=canonical,
        missing_fields=missing,
    )


def normalize_raw_json(
    body: bytes, *, provider: str, fetched_at: datetime, source_url: Optional[str]
) -> NormalizedBundle:
    """Map raw twscrape GraphQL JSON bytes into versioned TargetForge models.

    Purely offline: it indexes whatever User/Tweet objects the raw payload
    actually contains and never fabricates missing fields.
    """

    try:
        payload = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ProviderMalformedResponse("twscrape payload is not UTF-8 JSON") from exc
    if not isinstance(payload, dict):
        raise ProviderMalformedResponse("twscrape payload must be a JSON object")
    users, top_tweets, _embedded = _index_raw_objects(payload)
    accounts = [
        _account_from_raw_user(node, provider=provider, collected_at=fetched_at)
        for node in users.values()
    ]
    posts = [
        post
        for node in top_tweets.values()
        if (post := _post_from_raw_tweet(node, provider=provider, collected_at=fetched_at)) is not None
    ]
    return NormalizedBundle(provider=provider, accounts=accounts, posts=posts)


def _shape_hint(body: bytes) -> str:
    """Infer the GraphQL operation from payload shape (provenance only)."""

    try:
        payload = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return "unknown"
    data = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(data, dict):
        return "unknown"
    if "threaded_conversation_with_injections_v2" in data:
        return "TweetDetail"
    if isinstance(data.get("user"), dict) and "timeline_v2" in data["user"]:
        return "UserTweets/UserTweetsAndReplies timeline"
    if isinstance(data.get("user"), dict):
        return "UserByScreenName"
    return "unknown"


# ---------------------------------------------------------------------------
# Provider
# ---------------------------------------------------------------------------
class TwscrapeProvider(XProvider):
    """Capability-declaring, permission-gated twscrape adapter.

    Locked (default): identical behavior to the blocked provider — every live
    method raises ``ProviderAccessBlocked``, health is BLOCKED and the router
    never selects it. ``normalize``/``provenance`` remain available offline.

    Unlocked (explicit operator approval + env flag + pool file): live methods
    perform bounded single-pass calls through twscrape's own account pool.
    No live test has been performed; see ``docs/phase20-twscrape.md``.
    """

    provider_id: ClassVar[str] = "twscrape"
    display_name: ClassVar[str] = f"twscrape {TWSCRAPE_VERSION} — permission-gated (not live-tested)"

    def __init__(self, approval: Optional[TwscrapeApproval] = None) -> None:
        self._approval = approval
        policy = os.getenv("TARGETFORGE_TWSCRAPE_POLICY")
        self.policy = PaginationPolicy.model_validate_json(policy) if policy else None
        self._uid_cache: dict[str, str] = {}
        self._observed_post_ids: set[str] = set()
        self._collection_lock = Lock()
        self._cancel = Event()
        self._active_request = None

    # -- gating ---------------------------------------------------------
    def _gate_detail(self) -> tuple[bool, str]:
        """Return (locked, reason)."""

        if os.environ.get(ENV_ENABLE, "").strip() != "1":
            return True, f"{ENV_ENABLE} is not set to 1"
        if self._approval is None:
            return True, "no scoped operator approval is configured"
        if self._approval.expired():
            return True, "the operator approval has expired"
        return False, ""

    def _require_open(self, operation: str) -> None:
        locked, reason = self._gate_detail()
        if locked:
            raise ProviderAccessBlocked(f"{operation} is blocked: {reason}")
        assert self._approval is not None
        problem = self._pool_problem()
        if problem:
            raise ProviderUnavailable(problem)

    def _pool_problem(self):
        from contextlib import closing
        path = self._approval.pool_path
        if not path.is_absolute() or path.is_symlink() or not path.is_file():
            return "Approved account pool does not exist or is not a local regular file"
        if path.stat().st_mode & 0o077 or os.getenv("TWS_PROXY"):
            return "Use a private local pool with no proxy"
        try:
            with closing(sqlite3.connect(path.as_uri()+"?mode=ro", uri=True, timeout=1)) as db:
                counts = db.execute(
                    "SELECT count(*), sum(active), sum(coalesce(proxy,'')!='') FROM accounts"
                ).fetchone()
        except sqlite3.Error:
            return "Cannot validate the approved account pool"
        if counts != (1, 1, 0):
            return "One active, non-proxied collector session is required"
        return None

    def _pool_config(self) -> Optional[dict[str, Any]]:
        """Read-only immutable session-pool configuration aggregates only.

        Locks and unlock times are intentionally excluded so a rate-limit
        checkpoint can be resumed after its reset without pretending the
        session configuration changed. No handle, cookie or credential is read.
        """

        from contextlib import closing

        if self._approval is None:
            return None
        path = self._approval.pool_path
        if not path.is_absolute() or path.is_symlink() or not path.is_file():
            return None
        try:
            with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=1)) as db:
                total, active, proxied = db.execute(
                    "SELECT count(*), coalesce(sum(active), 0), "
                    "coalesce(sum(coalesce(proxy, '') != ''), 0) FROM accounts"
                ).fetchone()
        except (sqlite3.Error, ValueError, TypeError):
            return None
        return {
            "accounts": int(total or 0),
            "active": int(active or 0),
            "proxied": int(proxied or 0),
        }

    def checkpoint_context(
        self,
        username: str,
        limit: int,
        max_requests: int,
        *,
        dataset_limits: Optional[dict[str, int]] = None,
    ) -> tuple[dict[str, Any], str]:
        """Return a sanitized compatibility context and its SHA-256 fingerprint.

        Resume is allowed only when target, provider, approval scope, session
        configuration and limits match exactly. No credentials, handles, pool
        path text or proxy values are included; the pool path is hashed.
        """

        approval = self._approval
        if approval is None or approval.expired():
            raise ProviderAccessBlocked(
                "No unexpired scoped operator approval is configured for checkpointing"
            )
        if not approval.covers(username):
            raise ProviderAccessBlocked("Target is outside the scoped approval for checkpointing")
        if CapabilityName.PROFILE not in approval.capabilities:
            raise ProviderAccessBlocked("Profile lookup is outside the scoped approval for checkpointing")
        pool = self._pool_config()
        if pool is None:
            raise ProviderUnavailable("Approved account pool is unavailable for checkpointing")
        scope = {
            "reference": approval.reference,
            "targets": sorted(approval.targets),
            "capabilities": sorted(cap.value for cap in approval.capabilities),
            "about": bool(approval.about),
            "network": sorted(approval.network),
            "network_target": approval.network_target,
            "network_limit": int(approval.network_limit),
        }
        session = {
            "provider": self.provider_id,
            "twscrape_version": TWSCRAPE_VERSION,
            "enabled": os.environ.get(ENV_ENABLE, "").strip() == "1",
            "proxy_env_absent": not bool(os.getenv("TWS_PROXY")),
            "pool_path_sha256": hashlib.sha256(str(approval.pool_path).encode("utf-8")).hexdigest(),
            "pool_config": pool,
            "single_active_no_proxy": pool == {"accounts": 1, "active": 1, "proxied": 0},
        }
        context: dict[str, Any] = {
            "schema_version": 1,
            "provider": self.provider_id,
            "target_username": username.casefold().lstrip("@"),
            "approval_scope": scope,
            "session": session,
            "limits": {
                "requested_limit": int(limit),
                "max_requests": int(max_requests),
                "dataset_limits": dict(sorted((dataset_limits or {}).items())),
                "operation_cap": 18,
            },
        }
        if self.policy is not None:
            context["limits"]["pagination"] = self.policy.model_dump(mode="json")
        fingerprint = hashlib.sha256(canonical_json_bytes(context)).hexdigest()
        return context, fingerprint

    def _pool_status(self) -> Optional[dict[str, Any]]:
        """Read-only aggregate session state. Never returns credentials or handles."""

        from contextlib import closing

        if self._approval is None:
            return None
        path = self._approval.pool_path
        if not path.is_absolute() or path.is_symlink() or not path.is_file():
            return None
        try:
            with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=1)) as db:
                total, active, proxied = db.execute(
                    "SELECT count(*), coalesce(sum(active), 0), "
                    "coalesce(sum(coalesce(proxy, '') != ''), 0) FROM accounts"
                ).fetchone()
                locked, next_unlock = db.execute(
                    "SELECT count(*), min(l.value) FROM accounts a, json_each(a.locks) l "
                    "WHERE a.active = 1 AND l.value IS NOT NULL AND datetime(l.value) > datetime('now')"
                ).fetchone()
        except (sqlite3.Error, ValueError, TypeError):
            return None
        return {
            "accounts": int(total or 0),
            "active": int(active or 0),
            "proxied": int(proxied or 0),
            "locked_queues": int(locked or 0),
            "next_unlock_at": next_unlock,
        }

    def target_blocker(self, username):
        locked, reason = self._gate_detail()
        if locked:
            return reason
        if not self._approval.covers(username):
            return "Target outside scoped approval"
        if CapabilityName.PROFILE not in self._approval.capabilities:
            return "Profile lookup is outside scoped approval"
        return self._pool_problem()

    def collect_username(self, username, limit=10, *, max_requests=None, dataset_limits=None,
                         request_key=None, checkpoint=None, policy=None):
        from .twscrape_collection import collect
        if not self._collection_lock.acquire(blocking=False):
            raise ProviderAccessBlocked("A twscrape collection is already running")
        try:
            self._cancel.clear()
            self._active_request = request_key
            return collect(self, username, limit, max_requests, checkpoint=checkpoint, policy=self.policy if policy is None else policy)
        finally:
            self._active_request = None
            self._collection_lock.release()

    def cancel(self, request_key):
        if request_key and self._active_request == request_key:
            self._cancel.set()
            return True
        return False

    def _check_target(self, username: str) -> None:
        if self._approval is None or not self._approval.covers(username):
            raise ProviderAccessBlocked(
                f"@{username} is outside the configured twscrape approval scope"
            )

    def _twscrape_module(self) -> Any:
        reason = offline_block_reason("twscrape")
        if reason:
            raise ProviderUnavailable(reason, code="offline_mode")
        os.environ["TWS_TELEMETRY"] = "0"
        try:
            import twscrape
            if hasattr(twscrape, "AccountsPool"):
                from importlib.metadata import version
                if version("twscrape") != TWSCRAPE_VERSION:
                    raise ProviderUnavailable("Use the reviewed twscrape version")
                from loguru import logger
                logger.disable("twscrape")
        except ImportError as exc:
            raise ProviderUnavailable(
                "twscrape is not installed in this interpreter; it is verified in the "
                "isolated .venv-twscrape environment only (docs/phase20-twscrape.md)"
            ) from exc
        return twscrape

    def _map_error(self, exc: Exception) -> ProviderError:
        """Classify a twscrape SDK failure into an explicit provider error.

        Only the exception type and public attributes are inspected; untrusted
        exception text is never reflected into stored records.
        """

        name = type(exc).__name__
        response = getattr(exc, "response", None)
        status = getattr(response, "status_code", None)
        if name in {"RateLimitError", "TooManyRequests"} or status == 429:
            return ProviderRateLimited("Rate limited. Collection stopped. No retry.")
        if name == "NoAccountError":
            status = self._pool_status()
            if status and status["active"] > 0 and status["locked_queues"] > 0:
                return ProviderRateLimited(
                    "Collector session is temporarily locked or rate-limited; collection stopped. "
                    "No retry is attempted."
                )
            return ProviderAccessBlocked(
                "twscrape pool has no active account; this adapter never adds accounts or cookies",
                code="no_active_account",
            )
        if name == "GqlFeaturesOutdatedError":
            return ProviderMalformedResponse("twscrape GraphQL feature flags are outdated")
        if name in {"ParseError", "UserParseError", "XClIdParseError"}:
            return ProviderMalformedResponse(f"twscrape could not parse the response ({name})")
        if name == "AbortReqError":
            return ProviderUpstreamDown(
                "twscrape request blocked by the platform transport", code="request_blocked"
            )
        if name == "ApiError":
            return ProviderUpstreamDown("X answered with errors and no data", code="x_api_error")
        if name == "HandledError":
            return ProviderUpstreamDown(
                "twscrape ended the request after internal handling", code="handled_error"
            )
        if name == "HttpStatusError":
            if status in (401, 403):
                return ProviderAccessBlocked(
                    "Collector authentication or access denied", code=f"http_{status}"
                )
            return ProviderUpstreamDown(
                f"twscrape HTTP status {status or 'unknown'}",
                code=f"http_{status}" if status else "http_error",
            )
        if name in {
            "TransportError", "RequestError", "CurlError", "TimeoutError", "ConnectError",
            "NetworkError", "HttpError",
        } or isinstance(exc, OSError):
            return ProviderUpstreamDown(f"twscrape transport failure: {name}", code="transport_error")
        if name == "RuntimeError":
            return ProviderUpstreamDown("twscrape request failed", code="runtime_error")
        if name in {"ValueError", "TypeError", "KeyError", "IndexError", "AttributeError"}:
            return ProviderMalformedResponse(f"twscrape returned an unexpected payload: {name}")
        return ProviderUpstreamDown(f"twscrape error ({name})", code="unclassified_error")

    # -- contract -------------------------------------------------------
    def capabilities(self) -> ProviderCapabilityReport:
        locked, reason = self._gate_detail()
        approved = set() if (self._approval is None or self._approval.expired()) else set(self._approval.capabilities)
        caps = []
        for name in CapabilityName:
            if name in IMPLEMENTED:
                caps.append(
                    capability(
                        name,
                        supported=True,
                        permitted=bool(not locked and name in approved),
                        documented=True,
                        zero_cost=True,
                        reason=(
                            f"Implemented by twscrape {TWSCRAPE_VERSION} via {IMPLEMENTED[name]}. "
                            "NOT live-tested in TargetForge; requires an authorized access method."
                            + (f" Blocked: {reason}." if locked and name in approved else "")
                        ),
                    )
                )
            else:
                caps.append(
                    capability(
                        name,
                        supported=False,
                        permitted=False,
                        documented=True,
                        zero_cost=True,
                        reason=NOT_IMPLEMENTED[name],
                    )
                )
        notes = [
            f"twscrape {TWSCRAPE_VERSION} is installed and import-verified in the isolated .venv-twscrape environment.",
            "No live collection test has been performed; all live rows remain 'requires authorization / untested'.",
            "The account pool path is only read from an explicit operator approval; no pool is auto-discovered.",
        ]
        if not locked:
            pool = self._pool_status()
            if pool is not None:
                notes.append(
                    f"Session pool: {pool['accounts']} account(s), {pool['active']} active, "
                    f"{pool['locked_queues']} locked queue(s), {pool['proxied']} proxied."
                )
        return ProviderCapabilityReport(
            provider_id=self.provider_id,
            display_name=self.display_name,
            status=ProviderStatus.BLOCKED if locked else ProviderStatus.PARTIAL,
            source_kind="account_pool",
            capabilities=caps,
            notes=notes,
            limitations=[BASE_REASON],
            checked_at=utc_now(),
        )

    def health(self) -> ProviderHealth:
        locked, reason = self._gate_detail()
        if locked:
            return ProviderHealth(
                provider_id=self.provider_id,
                status=ProviderStatus.BLOCKED,
                checked_at=utc_now(),
                detail=f"{BASE_REASON} {reason}",
                blocked_reason=BASE_REASON,
            )
        try:
            self._twscrape_module()
        except ProviderUnavailable as exc:
            return ProviderHealth(
                provider_id=self.provider_id,
                status=ProviderStatus.UNAVAILABLE,
                checked_at=utc_now(),
                detail=str(exc),
            )
        assert self._approval is not None
        if problem := self._pool_problem():
            return ProviderHealth(
                provider_id=self.provider_id,
                status=ProviderStatus.UNAVAILABLE,
                checked_at=utc_now(),
                detail=problem,
            )
        status = self._pool_status() or {}
        locked = status.get("locked_queues", 0)
        session = (
            f"Session pool: {status.get('accounts', 0)} account(s), {status.get('active', 0)} active, "
            f"{locked} locked queue(s), {status.get('proxied', 0)} proxied. "
            f"Approval expires {self._approval.expires_at.isoformat()}."
        )
        if locked:
            session += (
                f" Temporarily locked until {status.get('next_unlock_at')}; "
                "no retry is attempted while locked."
            )
        return ProviderHealth(
            provider_id=self.provider_id,
            status=ProviderStatus.PARTIAL,
            checked_at=utc_now(),
            detail=(
                "Operator approval and environment flag present; bounded single-pass calls only. "
                "No live collection test has been performed and every collection remains subject "
                "to the normal guards and evidence pipeline. " + session
            ),
        )

    def _raw_response(self, rep: Any, source_url: str, op_label: str) -> RawResponse:
        body = rep.content if rep is not None else b""
        if re.search(rb'"(?:auth_token|ct0|cookies?|password|authorization|api_key|access_token)"\s*:', body, re.I):
            raise ProviderMalformedResponse("Credential-like fields in response. Capture refused.")
        headers = getattr(rep, "headers", None) or {}
        meta: dict[str, Any] = {"operation_hint": op_label}
        url_text = str(getattr(rep, "url", "") or "")
        if url_text:
            meta["graphql_path"] = urlsplit(url_text).path
        for key in ("x-rate-limit-limit", "x-rate-limit-remaining", "x-rate-limit-reset"):
            value = headers.get(key)
            if value is not None:
                meta[key] = str(value)
        return RawResponse(
            source_url=source_url,
            endpoint=f"twscrape GraphQL {op_label}",
            body=body,
            http_status=getattr(rep, "status_code", None),
            content_type=headers.get("content-type"),
            request_metadata=meta,
            representation="original_bytes",
        )

    def _call_raw(self, factory: Any) -> RawResponse:
        tw = self._twscrape_module()
        assert self._approval is not None

        async def _run() -> Any:
            pool = str(self._approval.pool_path)
            if hasattr(tw, "AccountsPool"):
                # The library normally selects another account after a lock.
                # Preserve its lock and terminate the operation instead.
                class SingleLease(tw.AccountsPool):
                    acquired = False

                    async def get_for_queue_or_wait(self, queue):
                        if self.acquired:
                            raise ProviderAccessBlocked("Collector session unavailable")
                        self.acquired = True
                        return await super().get_for_queue_or_wait(queue)

                    async def lock_until(self, *args, **kwargs):
                        await super().lock_until(*args, **kwargs)
                        raise ProviderRateLimited("Session locked. No retry.")

                    async def mark_inactive(self, username, error_msg=None):
                        await super().mark_inactive(username, "Session unavailable")
                        raise ProviderAccessBlocked("Collector authentication failed")

                pool = SingleLease(db_file=pool, raise_when_no_account=True)
            class FirstPage(tw.API):
                def _is_end(self, rep, q, res, cur, cnt, lim):
                    # Pinned 0.21.1 otherwise follows cursors on empty pages.
                    return rep, cnt + len(res), False

            api = FirstPage(
                pool,
                raise_when_no_account=True,
                wait_timeout=None,
                wait_interval=5.0,
            )
            return await asyncio.wait_for(factory(api, tw), timeout=20)

        try:
            rep = asyncio.run(_run())
        except ProviderError:
            raise
        except Exception as exc:
            raise self._map_error(exc) from None
        if rep is None:
            raise ProviderNotFound("twscrape returned no response for the request")
        if rep.status_code == 429:
            raise ProviderRateLimited("Rate limited. No retry.")
        if rep.status_code in (401, 403):
            raise ProviderAccessBlocked("Collector authentication or access denied")
        if rep.status_code != 200 or len(rep.content) > 8 * 1024 * 1024:
            raise ProviderUpstreamDown("Unexpected status or oversized response")
        return rep

    def _fetch_page(self, operation, argument, limit, source_url, *, cursor=None):
        self._require_open(operation)

        async def first(api, tw):
            method = getattr(api, operation)
            if operation in {"user_about_raw", "tweet_details_raw"}:
                return await method(argument)
            options = {"count": limit}
            if cursor:
                options["cursor"] = cursor
            if operation.startswith("user_tweets"):
                options["includePromotedContent"] = False
            async with aclosing(method(argument, limit=limit, kv=options)) as stream:
                return await anext(stream, None)

        raw = self._raw_response(self._call_raw(first), source_url, operation)
        raw.request_metadata["argument"] = str(argument)
        if operation not in {"user_about_raw", "tweet_details_raw"}:
            raw.request_metadata["requested_count"] = limit
        return raw

    def get_profile(self, username: str) -> ProfileFetch:
        self._require_open("get_profile")
        self._check_target(username)
        if CapabilityName.PROFILE not in self._approval.capabilities:
            raise ProviderAccessBlocked("Profile not approved")
        normalized = username.casefold().lstrip("@")
        source_url = f"https://x.com/{normalized}"

        async def _profile(api: Any, tw: Any) -> Any:
            return await api.user_by_login_raw(normalized)

        rep = self._call_raw(_profile)
        raw = self._raw_response(rep, source_url, "UserByScreenName")
        bundle = normalize_raw_json(
            raw.body, provider=self.provider_id, fetched_at=raw.fetched_at, source_url=source_url
        )
        if not bundle.accounts:
            raise ProviderMalformedResponse("twscrape profile payload contained no usable account")
        matches = [a for a in bundle.accounts if a.account_id and (a.username or "").casefold() == normalized]
        if len(matches) != 1:
            raise ProviderMalformedResponse("Profile identity mismatch")
        account = matches[0]
        payload = json.loads(raw.body)
        root = (payload.get("data") or {}).get("user") or {}
        if not isinstance(root, dict) or (root.get("result") or {}).get("rest_id") != account.account_id:
            raise ProviderMalformedResponse("Profile identity mismatch")
        if account.protected is not False:
            self._uid_cache.pop(normalized, None)
            raise ProviderAccessBlocked("A confirmed public profile is required")
        self._uid_cache[normalized] = account.account_id
        return ProfileFetch(raw=raw, account=account, organizations=bundle.organizations)

    def get_posts(self, username: str, limit: int = 10, cursor: Optional[str] = None) -> PostsFetch:
        self._require_open("get_posts")
        self._check_target(username)
        if cursor or type(limit) is not int or not 1 <= limit <= 10:
            raise ProviderAccessBlocked("Only one bounded timeline sample is available")
        if CapabilityName.POSTS not in self._approval.capabilities:
            raise ProviderAccessBlocked("Posts not approved")
        normalized = username.casefold().lstrip("@")
        uid = self._uid_cache.get(normalized)
        if uid is None:
            raise ProviderAccessBlocked(
                "get_posts requires a preceding get_profile on this provider instance "
                "(the collection contract runs profile first)"
            )
        source_url = f"https://x.com/{normalized}"

        raw = self._fetch_page("user_tweets_raw", int(uid), limit, source_url)
        bundle = normalize_raw_json(
            raw.body, provider=self.provider_id, fetched_at=raw.fetched_at, source_url=source_url
        )
        posts = [p for p in bundle.posts if p.author_account_id == uid][:limit]
        self._observed_post_ids = {p.post_id for p in posts}
        return PostsFetch(
            raw=raw,
            posts=posts,
            partial=len(bundle.posts) > limit,
            available_count=len(bundle.posts),
        )

    def get_post(self, post_id: str) -> PostFetch:
        self._require_open("get_post")
        if CapabilityName.POST_LOOKUP not in self._approval.capabilities:
            raise ProviderAccessBlocked("Post lookup not approved")
        if _decimal_id(post_id) is None:
            raise ProviderMalformedResponse("post_id must be a decimal X post id")

        if post_id not in self._observed_post_ids:
            raise ProviderAccessBlocked("Direct lookup requires a scoped timeline observation")

        async def _detail(api: Any, tw: Any) -> Any:
            return await api.tweet_details_raw(int(post_id))

        rep = self._call_raw(_detail)
        raw = self._raw_response(rep, f"https://x.com/i/web/status/{post_id}", "TweetDetail")
        bundle = normalize_raw_json(
            raw.body, provider=self.provider_id, fetched_at=raw.fetched_at, source_url=raw.source_url
        )
        match = next((p for p in bundle.posts if p.post_id == post_id), None)
        if not match or match.author_account_id not in self._uid_cache.values():
            raise ProviderMalformedResponse("Tweet detail did not match the scoped post")
        return PostFetch(raw=raw, post=match)

    def get_supported_interactions(self, post_id: str) -> list[InteractionType]:
        self._require_open("get_supported_interactions")
        return list(INTERACTIONS)

    def normalize(self, raw: RawResponse) -> NormalizedBundle:
        """Offline conversion of captured raw bytes; available even while locked."""

        return normalize_raw_json(
            raw.body, provider=self.provider_id, fetched_at=raw.fetched_at, source_url=raw.source_url
        )

    def provenance(self, raw: RawResponse) -> Provenance:
        if not isinstance(raw, RawResponse):
            raise ProviderMalformedResponse("Expected a RawResponse container")
        if not isinstance(raw.body, (bytes, bytearray)):
            raise ProviderMalformedResponse("RawResponse.body must be bytes")
        return Provenance(
            provider=self.provider_id,
            source_url=raw.source_url,
            endpoint=raw.endpoint,
            fetched_at=raw.fetched_at,
            http_status=raw.http_status,
            content_type=raw.content_type,
            representation=raw.representation,
            serialization=raw.serialization,
            content_sha256=hashlib.sha256(bytes(raw.body)).hexdigest(),
            notes=[
                "Provenance computed by the twscrape provider over the exact captured response bytes.",
                f"GraphQL operation inferred from payload shape: {_shape_hint(raw.body)}; "
                "the exact path is recorded in request_metadata when captured live.",
                "Raw bytes are X GraphQL responses returned through a logged-in account pool; "
                "they are not X official API bytes and the access method must be independently authorized.",
            ],
        )
