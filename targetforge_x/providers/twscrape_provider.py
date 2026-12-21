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
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, ClassVar, Optional
from urllib.parse import urlsplit

from ..collection.normalizer import RT_PREFIX_RE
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
    PostFetch,
    PostsFetch,
    ProfileFetch,
    Provenance,
    ProviderAccessBlocked,
    ProviderError,
    ProviderMalformedResponse,
    ProviderNotFound,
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
    CapabilityName.REPLIES: (
        "user_tweets_and_replies, tweet_replies and tweet_thread exist in twscrape; "
        "the XProvider contract only exposes get_posts, so reply endpoints are not wired "
        "to a collection method yet"
    ),
}
NOT_IMPLEMENTED = {
    CapabilityName.SEARCH: (
        "twscrape has search_raw, but the XProvider contract does not expose search."
    ),
}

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
    never auto-discovered, and this project never reads ``accounts.db`` files.
    """

    reference: str
    targets: frozenset[str]
    capabilities: frozenset[CapabilityName]
    expires_at: datetime
    pool_path: Path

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
    return TwscrapeApproval(
        reference=reference,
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
        website=website,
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
        author_username = author_legacy.get("screen_name") or None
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
        author = _account_from_raw_user(author_node, provider=provider, collected_at=collected_at)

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
    views = legacy.get("views") if isinstance(legacy.get("views"), dict) else {}
    view_count = views.get("count")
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
    quoted = legacy.get("quoted_status_result") if isinstance(legacy.get("quoted_status_result"), dict) else {}
    quote_ref = _ref_from_result(quoted, "quote")
    if quote_ref is not None and quote_ref.post_id:
        quoted_post_id = quote_ref.post_id
        references.append(quote_ref)
    if in_reply_to_post_id:
        references.append(
            PostReference(
                kind="reply",
                post_id=in_reply_to_post_id,
                author_username=legacy.get("in_reply_to_screen_name") or None,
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
        self._uid_cache: dict[str, str] = {}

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
        if not self._approval.pool_path.exists():
            raise ProviderUnavailable(
                f"the approved twscrape account pool does not exist at {self._approval.pool_path}"
            )

    def _check_target(self, username: str) -> None:
        if self._approval is None or not self._approval.covers(username):
            raise ProviderAccessBlocked(
                f"@{username} is outside the configured twscrape approval scope"
            )

    def _twscrape_module(self) -> Any:
        try:
            import twscrape  # noqa: F401 (lazy, only when unlocked)
        except ImportError as exc:
            raise ProviderUnavailable(
                "twscrape is not installed in this interpreter; it is verified in the "
                "isolated .venv-twscrape environment only (docs/phase20-twscrape.md)"
            ) from exc
        return twscrape

    def _map_error(self, exc: Exception) -> ProviderError:
        name = type(exc).__name__
        if name == "NoAccountError":
            return ProviderAccessBlocked(
                "twscrape pool has no active account; this adapter never adds accounts or cookies"
            )
        if name in {"TransportError", "RequestError", "CurlError", "TimeoutError"} or isinstance(exc, OSError):
            return ProviderUpstreamDown(f"twscrape transport failure: {name}: {exc}")
        if name == "RuntimeError":
            return ProviderUpstreamDown(f"twscrape failure: {exc}")
        if name in {"ValueError", "TypeError", "KeyError", "IndexError", "AttributeError"}:
            return ProviderMalformedResponse(f"twscrape returned an unexpected payload: {name}: {exc}")
        return ProviderUpstreamDown(f"twscrape error ({name}): {exc}")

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
        return ProviderCapabilityReport(
            provider_id=self.provider_id,
            display_name=self.display_name,
            status=ProviderStatus.BLOCKED if locked else ProviderStatus.PARTIAL,
            source_kind="account_pool",
            capabilities=caps,
            notes=[
                f"twscrape {TWSCRAPE_VERSION} is installed and import-verified in the isolated .venv-twscrape environment.",
                "No live collection test has been performed; all live rows remain 'requires authorization / untested'.",
                "The account pool path is only read from an explicit operator approval; no pool is auto-discovered.",
            ],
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
        if not self._approval.pool_path.exists():
            return ProviderHealth(
                provider_id=self.provider_id,
                status=ProviderStatus.UNAVAILABLE,
                checked_at=utc_now(),
                detail=f"approved twscrape account pool does not exist at {self._approval.pool_path}",
            )
        return ProviderHealth(
            provider_id=self.provider_id,
            status=ProviderStatus.PARTIAL,
            checked_at=utc_now(),
            detail=(
                "Operator approval and environment flag present; bounded single-pass calls only. "
                "No live collection test has been performed and every collection remains subject "
                "to the normal guards and evidence pipeline."
            ),
        )

    def _raw_response(self, rep: Any, source_url: str, op_label: str) -> RawResponse:
        body = rep.content if rep is not None else b""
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
            api = tw.API(
                str(self._approval.pool_path),
                raise_when_no_account=True,
                wait_timeout=None,
                wait_interval=5.0,
            )
            return await factory(api, tw)

        try:
            rep = asyncio.run(_run())
        except ProviderError:
            raise
        except Exception as exc:
            raise self._map_error(exc) from None
        if rep is None:
            raise ProviderNotFound("twscrape returned no response for the request")
        return rep

    def get_profile(self, username: str) -> ProfileFetch:
        self._require_open("get_profile")
        self._check_target(username)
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
        account = bundle.accounts[0]
        if account.account_id:
            self._uid_cache[normalized] = account.account_id
        return ProfileFetch(raw=raw, account=account, organizations=bundle.organizations)

    def get_posts(self, username: str, limit: int = 10, cursor: Optional[str] = None) -> PostsFetch:
        self._require_open("get_posts")
        self._check_target(username)
        normalized = username.casefold().lstrip("@")
        uid = self._uid_cache.get(normalized)
        if uid is None:
            raise ProviderAccessBlocked(
                "get_posts requires a preceding get_profile on this provider instance "
                "(the collection contract runs profile first)"
            )
        source_url = f"https://x.com/{normalized}"

        async def _timeline(api: Any, tw: Any) -> Any:
            rep = None
            async for page in api.user_tweets_raw(int(uid), limit=1):
                rep = page
                break
            return rep

        rep = self._call_raw(_timeline)
        raw = self._raw_response(rep, source_url, "UserTweets")
        bundle = normalize_raw_json(
            raw.body, provider=self.provider_id, fetched_at=raw.fetched_at, source_url=source_url
        )
        posts = bundle.posts[:limit]
        return PostsFetch(
            raw=raw,
            posts=posts,
            partial=len(bundle.posts) > limit,
            available_count=len(bundle.posts),
        )

    def get_post(self, post_id: str) -> PostFetch:
        self._require_open("get_post")
        if _decimal_id(post_id) is None:
            raise ProviderMalformedResponse("post_id must be a decimal X post id")

        async def _detail(api: Any, tw: Any) -> Any:
            return await api.tweet_details_raw(int(post_id))

        rep = self._call_raw(_detail)
        raw = self._raw_response(rep, f"https://x.com/i/web/status/{post_id}", "TweetDetail")
        bundle = normalize_raw_json(
            raw.body, provider=self.provider_id, fetched_at=raw.fetched_at, source_url=raw.source_url
        )
        if not bundle.posts:
            raise ProviderMalformedResponse("twscrape tweet detail payload contained no usable post")
        return PostFetch(raw=raw, post=bundle.posts[0])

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
