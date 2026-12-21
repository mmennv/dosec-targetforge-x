"""xfetch API v1 provider — live X public-data relay (gated, env-activated).

xfetch (https://xfetch.io) is a third-party X/Twitter public-data API. Verified
facts on 2026-12-17 from the official docs and pricing page:

- New accounts receive **1,000 free credits**; the pricing page states
  "no card and no expiry" for the starter credits (Google sign-in mints the key).
- Endpoints used here: ``GET /v1/profiles/by-username/{username}`` (workflow
  aggregate: user + recent tweets; verified working in the authenticated
  Playground on 2026-12-17, 21 credits for the aggregate call),
  ``GET /v1/users/{id}/tweets`` (1 base + 1 per item, paginated via
  ``meta.pagination.next_token``) with a fallback to the aggregate's
  ``recent_tweets`` when the timeline endpoint is unavailable,
  ``GET /v1/users/{id}/tweets/replies`` (authored replies, paginated),
  ``GET /v1/users/{id}/followers`` and ``/following`` (``mode=profiles`` or
  ``mode=ids``, paginated), ``GET /v1/search/recent`` (recent-only, paginated;
  no historical monthly chunks), and ``GET /v1/tweets/{id}`` (flat 1 credit).
  Numeric user IDs are resolved at run time from the username profile call.
- Errors: ``invalid_api_key`` / ``revoked_api_key`` (401), ``insufficient_credits``
  (402), ``rate_limited`` (429), ``endpoint_not_found`` (404),
  ``internal_error`` (500), ``service_unavailable`` (503).

Permission framing (kept honest):

- **Provider permission**: xfetch's Terms of Service permit "lawful read
  workflows" and do not prohibit retaining returned public data for the
  caller's lawful use.
- **X platform authorization**: not independently established. xfetch is a
  relay over X public data; the project treats access through it as bounded
  lawful academic reading and keeps the prepared DSA Article 40(12)
  application (``research-access/``) as the official authorization basis.

This provider never activates without ``XFETCH_API_KEY`` in the environment,
performs bounded requests only (no auto top-ups, no plan changes, no paid
operations), and preserves exact response bytes per request.
"""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any, ClassVar, Optional
from urllib.parse import quote

import httpx

from ..collection.normalizer import RT_PREFIX_RE
from ..models import (
    Account,
    CapabilityName,
    InteractionType,
    Media,
    Mention,
    Post,
    ProviderCapabilityReport,
    ProviderHealth,
    ProviderStatus,
    utc_now,
)
from .base import (
    DatasetPage,
    DatasetSummary,
    NormalizedBundle,
    Pagination,
    PostFetch,
    PostsFetch,
    ProfileFetch,
    ProviderCollection,
    Provenance,
    ProviderAccessBlocked,
    ProviderError,
    ProviderMalformedResponse,
    ProviderNotFound,
    ProviderRateLimited,
    ProviderUpstreamDown,
    RawResponse,
    XProvider,
    capability,
)

DEFAULT_BASE_URL = "https://api.xfetch.io/v1"
ENV_API_KEY = "XFETCH_API_KEY"
ENV_BASE_URL = "XFETCH_BASE_URL"
# One physical attempt per logical request: no retry storms around failures or
# rate limits. Callers decide explicitly whether a later request is allowed.
MAX_ATTEMPTS = 1
DATASETS = ("posts", "replies", "followers", "following", "search")
ABORT_DATASET_CODES = {"rate_limited", "access_blocked", "invalid_api_key", "insufficient_credits"}
ACTIVE_CAPABILITIES = {
    CapabilityName.PROFILE,
    CapabilityName.POSTS,
    CapabilityName.POST_LOOKUP,
    CapabilityName.INTERACTIONS,
    CapabilityName.MEDIA,
    CapabilityName.PUBLIC_METRICS,
    CapabilityName.REPLIES,
    CapabilityName.SEARCH,
}

CAPABILITY_REASONS = {
    CapabilityName.PROFILE: (
        "GET /v1/profiles/by-username/{username} (verified working: user + recent tweets aggregate)."
    ),
    CapabilityName.POSTS: (
        "GET /v1/users/{id}/tweets (1 base + 1 per item; next_token pagination), "
        "falling back to the aggregate recent_tweets page."
    ),
    CapabilityName.POST_LOOKUP: "GET /v1/tweets/{id} (flat 1 credit).",
    CapabilityName.INTERACTIONS: (
        "Explicit references returned in payloads (entities.mentions, referenced_tweets "
        "replied_to/quoted/retweeted); no inferred relationships."
    ),
    CapabilityName.MEDIA: "Compact media objects on posts where the source returns them.",
    CapabilityName.PUBLIC_METRICS: (
        "like/retweet/reply/quote/bookmark/view counts where the source returns them."
    ),
    CapabilityName.REPLIES: "GET /v1/users/{id}/tweets/replies (1 base + 1 per item; next_token pagination).",
    CapabilityName.SEARCH: (
        "GET /v1/search/recent (1 base + 1 per item; recent-only, no historical chunks; next_token pagination)."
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


def _parse_dt(value: Optional[str]) -> Optional[datetime]:
    if not value or not isinstance(value, str):
        return None
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def _first(data: dict[str, Any], *keys: str) -> Any:
    for key in keys:
        if data.get(key) is not None:
            return data[key]
    return None


def _source_id(value: Any) -> Optional[str]:
    """Only decimal identifiers can identify an X account or post."""
    if type(value) not in (str, int):
        return None
    text = str(value)
    return text if text.isascii() and text.isdecimal() and text.strip("0") else None


def account_from_xfetch_user(
    user: dict[str, Any],
    *,
    provider: str,
    collected_at: Optional[datetime] = None,
) -> Account:
    """Map an xfetch user object into the TargetForge ``Account`` model."""

    username = user.get("username") or None
    account_id = _source_id(user.get("id"))
    metrics: dict[str, int] = {}
    for attr, key in (
        ("follower_count", "followers_count"),
        ("following_count", "following_count"),
        ("tweet_count", "post_count"),
        ("media_count", "media_count"),
        ("favorites_count", "favourites_count"),
    ):
        value = user.get(attr)
        if type(value) is int and value >= 0:
            metrics[key] = value
    missing: list[str] = []
    for field, value in (("username", username), ("account_id", account_id)):
        if value is None:
            missing.append(field)
    canonical = f"https://x.com/{username}" if username else None
    return Account(
        account_id=account_id,
        username=username,
        display_name=user.get("name") or None,
        bio=user.get("description") or None,
        metrics=metrics,
        verified=user.get("verified") if user.get("verified") is not None else None,
        protected=user.get("protected") if user.get("protected") is not None else None,
        blue_verified=user.get("is_blue_verified") if user.get("is_blue_verified") is not None else None,
        profile_image_url=user.get("profile_image_url") or None,
        banner_url=user.get("banner_url") or None,
        created_at=_parse_dt(user.get("created_at")),
        source_url=canonical,
        collected_at=collected_at or utc_now(),
        provider=provider,
        missing_fields=missing,
    )


def post_from_xfetch_tweet(
    tweet: dict[str, Any],
    *,
    provider: str,
    collected_at: Optional[datetime] = None,
    account: Optional[Account] = None,
) -> Post:
    """Map an xfetch tweet object into the TargetForge ``Post`` model.

    Timeline posts carry ``author_id`` of the timeline owner (the outer author,
    i.e. the retweeter for reposts). The post's canonical X URL needs the author
    handle; it is only assigned when the account identity is known and matches.
    """

    post_id = _source_id(tweet.get("id")) or ""
    author_account_id = _source_id(tweet.get("author_id"))
    author_username: Optional[str] = None
    if account and account.username and author_account_id and author_account_id == account.account_id:
        author_username = account.username
    canonical = (
        f"https://x.com/{author_username}/status/{post_id}"
        if author_username and post_id
        else None
    )
    missing: list[str] = []
    if not post_id:
        missing.append("post_id")
    if not canonical:
        missing.append("canonical_url")

    metrics: dict[str, int] = {}
    for attr, key in (
        ("like_count", "like_count"),
        ("retweet_count", "repost_count"),
        ("reply_count", "reply_count"),
        ("quote_count", "quote_count"),
        ("bookmark_count", "bookmark_count"),
        ("view_count", "impression_count"),
    ):
        value = tweet.get(attr)
        if type(value) is int and value >= 0:
            metrics[key] = value

    entities = tweet.get("entities") if isinstance(tweet.get("entities"), dict) else {}
    mentions = [
        Mention(username=str(item))
        for item in (entities.get("mentions") or [])
        if isinstance(item, str) and item.strip()
    ]
    hashtags = [
        str(item).lstrip("#")
        for item in (entities.get("hashtags") or [])
        if isinstance(item, str) and item.strip()
    ]
    urls: list[str] = []
    for item in entities.get("urls") or []:
        if isinstance(item, str) and item.strip():
            urls.append(item)
        elif isinstance(item, dict) and item.get("url"):
            urls.append(str(item["url"]))

    media: list[Media] = []
    for item in tweet.get("media") or []:
        if not isinstance(item, dict):
            continue
        media_key = item.get("media_key") or (
            hashlib.sha256(str(item.get("url") or "").encode()).hexdigest()[:16]
        )
        media.append(
            Media(
                media_key=str(media_key),
                media_type=str(item.get("type") or "unknown"),
                url=item.get("url") or None,
                preview_url=item.get("thumbnail_url") or None,
                width=item.get("width") if isinstance(item.get("width"), int) else None,
                height=item.get("height") if isinstance(item.get("height"), int) else None,
                source_url=canonical,
            )
        )

    in_reply_to_post_id: Optional[str] = None
    quoted_post_id: Optional[str] = None
    reposted_post_id: Optional[str] = None
    for ref in tweet.get("referenced_tweets") or []:
        if not isinstance(ref, dict) or not (ref_id := _source_id(ref.get("id"))):
            continue
        kind = ref.get("type")
        if kind == "replied_to":
            in_reply_to_post_id = ref_id
        elif kind == "quoted":
            quoted_post_id = ref_id
        elif kind == "retweeted":
            reposted_post_id = ref_id
    if quoted_post_id is None:
        quoted_post_id = _source_id(tweet.get("quoted_tweet_id"))

    text = tweet.get("text") or None
    is_quote = True if quoted_post_id else (
        tweet.get("is_quote_status") if isinstance(tweet.get("is_quote_status"), bool) else None
    )
    is_retweet = True if reposted_post_id else None
    if is_retweet is None and text and RT_PREFIX_RE.match(text):
        is_retweet = True

    return Post(
        post_id=post_id,
        canonical_url=canonical,
        author_account_id=author_account_id,
        author_username=author_username,
        text=text,
        created_at=_parse_dt(tweet.get("created_at")),
        collected_at=collected_at or utc_now(),
        provider=provider,
        lang=tweet.get("lang") or None,
        conversation_id=str(tweet["conversation_id"]) if tweet.get("conversation_id") is not None else None,
        hashtags=hashtags,
        urls=urls,
        domains=[],
        mentions=mentions,
        media=media,
        metrics=metrics,
        in_reply_to_post_id=in_reply_to_post_id,
        quoted_post_id=quoted_post_id,
        reposted_post_id=reposted_post_id,
        possibly_sensitive=tweet.get("possibly_sensitive")
        if isinstance(tweet.get("possibly_sensitive"), bool)
        else None,
        is_quote=is_quote,
        is_retweet=is_retweet,
        source_url=canonical,
        missing_fields=missing,
    )


def _compact_user(user: dict[str, Any], account: Account, row_id: str) -> dict[str, Any]:
    return {
        "id": row_id,
        "username": account.username,
        "name": account.display_name,
        "description": account.bio,
        "verified": account.verified,
        "protected": account.protected,
        "profile_image_url": account.profile_image_url,
        "created_at": account.created_at.isoformat() if account.created_at else None,
        "metrics": dict(account.metrics),
        "url": account.source_url,
    }


def _compact_post(post: Post) -> dict[str, Any]:
    return {
        "id": post.post_id,
        "post_id": post.post_id,
        "text": post.text,
        "author_id": post.author_account_id,
        "author_username": post.author_username,
        "created_at": post.created_at.isoformat() if post.created_at else None,
        "lang": post.lang,
        "conversation_id": post.conversation_id,
        "metrics": dict(post.metrics),
        "in_reply_to_post_id": post.in_reply_to_post_id,
        "quoted_post_id": post.quoted_post_id,
        "reposted_post_id": post.reposted_post_id,
        "is_reply": bool(post.in_reply_to_post_id),
        "canonical_url": post.canonical_url,
    }


def _error_for(raw: RawResponse, body: dict[str, Any]) -> Any:
    code = body.get("code") if isinstance(body, dict) else None
    message = body.get("message") if isinstance(body, dict) else ""
    if code in {"invalid_api_key", "revoked_api_key"}:
        error: Any = ProviderAccessBlocked(
            f"xfetch rejected the API key ({code}). {message}".strip(), code=code
        )
    elif code == "insufficient_credits":
        error = ProviderAccessBlocked(
            f"xfetch free credits exhausted. {message}".strip(), code="insufficient_credits"
        )
    elif code == "rate_limited" or raw.http_status == 429:
        error = ProviderRateLimited(f"xfetch rate limit reached. {message}".strip())
    elif code == "endpoint_not_found":
        error = ProviderNotFound(message or "xfetch endpoint not found")
    elif code == "invalid_request":
        error = ProviderMalformedResponse(message or "xfetch rejected the request")
    elif code in {"internal_error", "service_unavailable"}:
        error = ProviderUpstreamDown(f"xfetch service failure ({code}). {message}".strip())
    else:
        status = raw.http_status or 0
        if status == 404:
            error = ProviderNotFound(message or "User or resource not found")
        elif 400 <= status < 500:
            error = ProviderAccessBlocked(
                f"xfetch rejected the request (HTTP {status}). {message}".strip(),
                code=f"http_{status}",
            )
        else:
            error = ProviderUpstreamDown(f"xfetch error (HTTP {status}). {message}".strip())
    error.response = raw
    return error


class XFetchProvider(XProvider):
    """Live X public-data provider backed by the xfetch API (env-gated)."""

    provider_id: ClassVar[str] = "xfetch-api-v1"
    display_name: ClassVar[str] = (
        "xfetch API v1 — X public data relay (requires XFETCH_API_KEY; 1,000 free credits, no card)"
    )

    def __init__(
        self,
        *,
        api_key: Optional[str] = None,
        base_url: Optional[str] = None,
        timeout: float = 30.0,
    ) -> None:
        self._api_key = (api_key if api_key is not None else os.environ.get(ENV_API_KEY, "")).strip()
        self._base_url = (
            base_url or os.environ.get(ENV_BASE_URL) or DEFAULT_BASE_URL
        ).rstrip("/")
        self._timeout = timeout
        self._profile_ids: dict[str, str] = {}

    # ------------------------------------------------------------------
    # Gating and capability declaration
    # ------------------------------------------------------------------
    def _active(self) -> bool:
        return bool(self._api_key)

    def _blocked_reason(self) -> str:
        if not self._api_key:
            return (
                "XFETCH_API_KEY is not configured. Sign in with Google at xfetch.io to mint a "
                "free key with 1,000 starter credits (no card, no expiry per the pricing page). "
                "No live xfetch collection runs without the key."
            )
        return (
            "xfetch key present but the source is a third-party X public-data relay; X platform "
            "authorization for retained data is the researcher's responsibility (see research-access/)."
        )

    def capabilities(self) -> ProviderCapabilityReport:
        active = self._active()
        caps = [
            capability(
                name,
                supported=bool(active and name in ACTIVE_CAPABILITIES),
                permitted=bool(active and name in ACTIVE_CAPABILITIES),
                documented=True,
                zero_cost=bool(active and name in ACTIVE_CAPABILITIES),
                reason=(
                    f"{CAPABILITY_REASONS[name]} Active with the configured xfetch key."
                    if active and name in ACTIVE_CAPABILITIES
                    else f"{CAPABILITY_REASONS[name]} BLOCKED: {self._blocked_reason()}"
                ),
            )
            for name in CapabilityName
        ]
        return ProviderCapabilityReport(
            provider_id=self.provider_id,
            display_name=self.display_name,
            status=ProviderStatus.AVAILABLE if active else ProviderStatus.BLOCKED,
            source_kind="third_party_api_xfetch" if active else "none",
            capabilities=caps,
            notes=[
                (
                    "Active xfetch relay. Permission basis: xfetch ToS permits lawful read workflows; "
                    "the underlying X data is public and retained only for the bounded academic use "
                    "documented in research-access/. X platform authorization is not independently established."
                    if active
                    else "No live collection is advertised without XFETCH_API_KEY."
                ),
                "Bounded usage: no auto top-ups, no plan changes, no paid operations. Free credits are "
                "spent per response (1 base + 1 per returned item per response; post lookup 1).",
                "When explicitly requested, collection covers five bounded datasets: posts, replies, "
                "followers, following and recent-only search. Numeric IDs are resolved at run time, "
                "never hardcoded; historical monthly search chunks remain disabled.",
            ],
            limitations=[self._blocked_reason()] if not active else [
                "Third-party relay: response fidelity is limited to what xfetch normalizes; "
                "original X API bytes are not available through this provider.",
            ],
            checked_at=utc_now(),
        )

    def health(self) -> ProviderHealth:
        if self._active():
            return ProviderHealth(
                provider_id=self.provider_id,
                status=ProviderStatus.AVAILABLE,
                checked_at=utc_now(),
                detail=(
                    "xfetch key configured; profile, timeline, replies, followers, following, "
                    "recent-only search and post lookup are available against the xfetch relay."
                ),
            )
        return ProviderHealth(
            provider_id=self.provider_id,
            status=ProviderStatus.BLOCKED,
            checked_at=utc_now(),
            detail="LIVE XFETCH COLLECTION: BLOCKED — XFETCH_API_KEY is not configured.",
            blocked_reason=self._blocked_reason(),
        )

    # ------------------------------------------------------------------
    # HTTP layer
    # ------------------------------------------------------------------
    def _request(self, path: str, *, params: Optional[dict[str, Any]] = None) -> RawResponse:
        """GET one path with bounded retries; returns the exact captured bytes."""

        url = f"{self._base_url}{path}"
        if params:
            url += "?" + "&".join(f"{key}={quote(str(value), safe='')}" for key, value in params.items())
        headers = {"Authorization": f"Bearer {self._api_key}"} if self._api_key else {}
        last_response: Optional[httpx.Response] = None
        last_error: Optional[Exception] = None
        for attempt in range(1, MAX_ATTEMPTS + 1):
            try:
                with httpx.Client(timeout=self._timeout) as client:
                    last_response = client.get(url, params=params or {}, headers=headers)
            except httpx.TransportError as exc:
                last_error = exc
                if attempt < MAX_ATTEMPTS:
                    time.sleep(0.5 * attempt)
                    continue
                break
            if last_response.status_code in (500, 502, 503) and attempt < MAX_ATTEMPTS:
                retry_after = last_response.headers.get("retry-after")
                try:
                    time.sleep(float(retry_after) if retry_after else 1.0)
                except ValueError:
                    time.sleep(1.0)
                continue
            break
        if last_response is None:
            error = ProviderUpstreamDown(
                f"xfetch transport failure: {type(last_error).__name__}"
            )
            raise error
        # Never persist a provider response echoing our credential. Redacting
        # the body would make it unsuitable as an exact-byte evidence record.
        if self._api_key and self._api_key.encode() in last_response.content:
            raise ProviderAccessBlocked("Provider response withheld because it echoed a credential")
        raw = RawResponse(
            source_url=url,
            endpoint=path,
            body=last_response.content,
            fetched_at=utc_now(),
            content_type=last_response.headers.get("content-type"),
            http_status=last_response.status_code,
            request_metadata={
                "provider": self.provider_id,
                "attempts": attempt,
            },
        )
        try:
            body = json.loads(last_response.content.decode("utf-8")) if last_response.content else {}
        except (UnicodeDecodeError, json.JSONDecodeError):
            body = {}
        if self._api_key and self._api_key in json.dumps(body, ensure_ascii=False):
            raise ProviderAccessBlocked("Provider response withheld because it echoed a credential")
        if last_response.status_code < 200 or last_response.status_code >= 300:
            raise _error_for(raw, body)
        if isinstance(body, dict) and isinstance(body.get("meta"), dict):
            request_id = body["meta"].get("request_id")
            if request_id:
                raw.request_metadata["request_id"] = str(request_id)
            credits = body["meta"].get("credits")
            if isinstance(credits, dict):
                if credits.get("charged") is not None:
                    raw.request_metadata["credits_charged"] = credits["charged"]
                if credits.get("remaining") is not None:
                    raw.request_metadata["credits_remaining"] = credits["remaining"]
        return raw

    # ------------------------------------------------------------------
    # Full username collection (profile + bounded datasets, sequential)
    # ------------------------------------------------------------------
    class _BudgetExhausted(Exception):
        pass

    @contextmanager
    def _request_budget(self, max_requests: Optional[int]):
        """Count every logical HTTP call, including mocked/test transports."""

        used = {"count": 0}
        had_instance_attr = "_request" in self.__dict__
        original = self._request

        def wrapped(path, *args, **kwargs):
            if max_requests is not None and used["count"] >= max_requests:
                raise XFetchProvider._BudgetExhausted()
            used["count"] += 1
            return original(path, *args, **kwargs)

        self._request = wrapped
        try:
            yield used
        finally:
            if had_instance_attr:
                self._request = original
            else:
                del self._request

    @staticmethod
    def _normalize_dataset_limits(
        dataset_limits: dict[str, int], limit: int
    ) -> dict[str, int]:
        if not isinstance(dataset_limits, dict):
            raise ValueError("dataset_limits must be a mapping of dataset names to limits")
        unknown = sorted(set(dataset_limits) - set(DATASETS))
        if unknown:
            raise ValueError(f"Unsupported dataset(s): {', '.join(unknown)}")
        normalized: dict[str, int] = {}
        for name in DATASETS:
            if name not in dataset_limits:
                continue
            value = dataset_limits[name]
            if type(value) is not int or not 1 <= value <= 100:
                raise ValueError(f"Dataset limit for {name} must be an integer between 1 and 100")
            normalized[name] = value
        if not normalized:
            raise ValueError("dataset_limits must request at least one dataset")
        return normalized

    @staticmethod
    def _dataset_status(collected: int, failure: Optional[str]) -> str:
        if failure == "request_budget_exhausted":
            return "partial" if collected else "skipped"
        if failure:
            return "partial" if collected else "failed"
        return "collected" if collected else "empty"

    @staticmethod
    def _failure_message(exc: BaseException) -> str:
        if isinstance(exc, ProviderError):
            return exc.message or exc.code
        return f"{type(exc).__name__}: {exc}"

    def _collect_post_pages(
        self, dataset: str, username: str, limit: int
    ) -> tuple[list[PostsFetch], list[Post], str, Optional[str], Optional[str]]:
        """Collect one paginated post-shaped dataset with a unique-ID bound."""

        state = Pagination(limit)
        pages: list[PostsFetch] = []
        distinct: dict[str, Post] = {}
        captures: set[str] = set()
        cursor: Optional[str] = None
        stop: Optional[str] = None
        failure: Optional[str] = None
        message: Optional[str] = None

        def fetch(cursor_value: Optional[str]) -> PostsFetch:
            if dataset == "replies":
                return self.get_replies(username, limit=limit, cursor=cursor_value)
            return self.get_posts(username, limit=limit, cursor=cursor_value)

        while not stop:
            try:
                page = fetch(cursor)
            except XFetchProvider._BudgetExhausted:
                failure, stop = "request_budget_exhausted", "page_limit"
                message = "Request budget exhausted before the next page was requested."
                break
            except (ProviderError, OSError, httpx.TransportError) as exc:
                failure = exc.code if isinstance(exc, ProviderError) else "transport_error"
                message = self._failure_message(exc)
                if (isinstance(exc, ProviderError) and isinstance(exc.response, RawResponse)):
                    pages.append(PostsFetch(
                        raw=exc.response, dataset=dataset, request_cursor=cursor,
                        error_code=failure, partial=True,
                    ))
                stop = "page_error"
                break
            if page.raw.capture_id in captures:
                failure, stop = "reused_response", "page_error"
                message = "The provider returned a reused response capture."
                break
            captures.add(page.raw.capture_id)
            page.request_cursor = cursor
            if dataset != "posts":
                page.dataset = dataset
            pages.append(page)
            cursor = page.next_cursor
            stop = state.accept([p.post_id for p in page.posts], cursor, page.partial)
            for post in page.posts:
                if post.post_id in state.ids:
                    distinct.setdefault(post.post_id, post)
            if page.error_code:
                failure, stop = page.error_code, "page_error"
            elif stop == "cursor_cycle":
                failure = stop
            elif stop in {"incomplete_page", "page_limit"}:
                failure = stop
        return pages, list(distinct.values()), stop or "exhausted", failure, message

    def _collect_member_pages(
        self, dataset: str, username: str, limit: int
    ) -> tuple[list[DatasetPage], list[dict[str, Any]], str, Optional[str], Optional[str]]:
        state = Pagination(limit)
        pages: list[DatasetPage] = []
        distinct: dict[str, dict[str, Any]] = {}
        captures: set[str] = set()
        cursor: Optional[str] = None
        stop: Optional[str] = None
        failure: Optional[str] = None
        message: Optional[str] = None

        def fetch(cursor_value: Optional[str]) -> DatasetPage:
            # Ask only for the remaining unique items to avoid over-fetching
            # (and over-paying) on later pages.
            remaining = max(1, limit - len(state.ids))
            if dataset == "followers":
                return self.get_followers(
                    username, limit=remaining, cursor=cursor_value, mode="profiles"
                )
            return self.get_following(
                username, limit=remaining, cursor=cursor_value, mode="profiles"
            )

        while not stop:
            try:
                page = fetch(cursor)
            except XFetchProvider._BudgetExhausted:
                failure, stop = "request_budget_exhausted", "page_limit"
                message = "Request budget exhausted before the next page was requested."
                break
            except (ProviderError, OSError, httpx.TransportError) as exc:
                failure = exc.code if isinstance(exc, ProviderError) else "transport_error"
                message = self._failure_message(exc)
                if isinstance(exc, ProviderError) and isinstance(exc.response, RawResponse):
                    pages.append(DatasetPage(
                        dataset=dataset, raw=exc.response, request_cursor=cursor,
                        error_code=failure, partial=True,
                    ))
                stop = "page_error"
                break
            if page.raw.capture_id in captures:
                failure, stop = "reused_response", "page_error"
                message = "The provider returned a reused response capture."
                break
            captures.add(page.raw.capture_id)
            page.request_cursor = cursor
            pages.append(page)
            cursor = page.next_cursor
            stop = state.accept([item["id"] for item in page.items], cursor, page.partial)
            for item in page.items:
                if item["id"] in state.ids:
                    distinct.setdefault(item["id"], item)
            if page.error_code:
                failure, stop = page.error_code, "page_error"
            elif stop == "cursor_cycle":
                failure = stop
            elif stop in {"incomplete_page", "page_limit"}:
                failure = stop
        return pages, list(distinct.values()), stop or "exhausted", failure, message

    def _collect_search_pages(
        self, username: str, limit: int
    ) -> tuple[list[DatasetPage], list[dict[str, Any]], str, Optional[str], Optional[str], list[str]]:
        """Recent-only search over the three base queries from the reference tool.

        No historical monthly ``since:``/``until:`` chunks are issued unless a
        caller explicitly adds them in the future; here they are always disabled.
        """

        queries = [
            f"to:{username}",
            f"@{username}",
            f"from:{username}",
        ]
        pages: list[DatasetPage] = []
        distinct: dict[str, dict[str, Any]] = {}
        executed: list[str] = []
        captures: set[str] = set()
        stop = "exhausted"
        failure: Optional[str] = None
        message: Optional[str] = None

        for query in queries:
            if failure or len(distinct) >= limit:
                break
            executed.append(query)
            cursor: Optional[str] = None
            seen_cursors: set[str] = set()
            while len(distinct) < limit:
                remaining = limit - len(distinct)
                try:
                    page = self.search_recent(query, limit=remaining, cursor=cursor)
                except XFetchProvider._BudgetExhausted:
                    failure, stop = "request_budget_exhausted", "page_limit"
                    message = "Request budget exhausted before the next search page was requested."
                    break
                except (ProviderError, OSError, httpx.TransportError) as exc:
                    failure = exc.code if isinstance(exc, ProviderError) else "transport_error"
                    message = self._failure_message(exc)
                    if isinstance(exc, ProviderError) and isinstance(exc.response, RawResponse):
                        pages.append(DatasetPage(
                            dataset="search", raw=exc.response, request_cursor=cursor,
                            error_code=failure, partial=True,
                        ))
                    stop = "page_error"
                    break
                if page.raw.capture_id in captures:
                    failure, stop = "reused_response", "page_error"
                    message = "The provider returned a reused response capture."
                    break
                captures.add(page.raw.capture_id)
                page.request_cursor = cursor
                pages.append(page)
                for item in page.items:
                    if len(distinct) >= limit:
                        break
                    distinct.setdefault(item["id"], item)
                if page.error_code:
                    failure, stop = page.error_code, "page_error"
                    break
                cursor = page.next_cursor
                if len(distinct) >= limit:
                    stop = "requested_limit"
                    break
                if not cursor:
                    stop = "exhausted"
                    break
                if cursor in seen_cursors:
                    failure, stop = "cursor_cycle", "page_error"
                    break
                seen_cursors.add(cursor)
                if page.partial and not cursor:
                    failure, stop = "incomplete_page", "page_error"
                    break
        if len(distinct) >= limit:
            stop = "requested_limit"
        return pages, list(distinct.values()), stop, failure, message, executed

    def _collect_datasets(
        self, username: str, limit: int, *, max_requests: Optional[int],
        dataset_limits: dict[str, int],
    ) -> ProviderCollection:
        requested = self._normalize_dataset_limits(dataset_limits, limit)
        health = self.health()
        if health.status not in (ProviderStatus.AVAILABLE, ProviderStatus.PARTIAL):
            raise ProviderAccessBlocked(health.blocked_reason or health.detail)
        allowed = {c.name for c in self.capabilities().capabilities
                   if c.supported and c.permitted and c.documented and c.zero_cost}
        if CapabilityName.PROFILE not in allowed:
            raise ProviderAccessBlocked("Profile capability unavailable")

        summaries: dict[str, DatasetSummary] = {}
        dataset_pages: list[DatasetPage] = []
        limitations: list[str] = []
        pages: list[PostsFetch] = []
        posts: list[Post] = []
        posts_stop: Optional[str] = None
        posts_error: Optional[str] = None

        with self._request_budget(max_requests) as budget:
            profile = self.get_profile(username)
            if profile.account.protected:
                raise ProviderAccessBlocked("Protected accounts are outside scope.")
            if (not profile.account.username or
                    profile.account.username.casefold() != username.casefold()):
                raise ProviderMalformedResponse("Returned profile does not match the requested handle.")
            abort_code: Optional[str] = None
            abort_message: Optional[str] = None

            for name in DATASETS:
                if name not in requested:
                    continue
                requested_limit = requested[name]
                if abort_code:
                    summaries[name] = DatasetSummary(
                        dataset=name, status="skipped", requested_limit=requested_limit,
                        error_code=abort_code,
                        error_message=f"Skipped after earlier {abort_code}: {abort_message}",
                        stop_reason="aborted",
                    )
                    limitations.append(
                        f"Dataset {name} was not collected: earlier dataset stopped with {abort_code}."
                    )
                    continue
                if max_requests is not None and budget["count"] >= max_requests:
                    summaries[name] = DatasetSummary(
                        dataset=name, status="skipped", requested_limit=requested_limit,
                        error_code="request_budget_exhausted",
                        error_message=(
                            f"Request budget of {max_requests} was exhausted before {name}."
                        ),
                        stop_reason="request_budget_exhausted",
                    )
                    limitations.append(
                        f"Dataset {name} was skipped because the request limit of {max_requests} was reached."
                    )
                    continue

                if name in {"posts", "replies"}:
                    if CapabilityName.POSTS not in allowed or (
                        name == "replies" and CapabilityName.REPLIES not in allowed
                    ):
                        summaries[name] = DatasetSummary(
                            dataset=name, status="unavailable", requested_limit=requested_limit,
                            error_code="not_supported",
                            error_message=f"{name} capability is not permitted for this provider.",
                        )
                        limitations.append(f"Dataset {name} is unavailable for this provider.")
                        continue
                    collected_pages, collected_posts, stop, failure, message = (
                        self._collect_post_pages(name, username, requested_limit)
                    )
                    items = [_compact_post(post) for post in collected_posts]
                    if name == "posts":
                        pages = collected_pages
                        posts = collected_posts
                        posts_stop = stop
                        posts_error = failure
                    else:
                        for page in collected_pages:
                            dataset_pages.append(DatasetPage(
                                dataset="replies", raw=page.raw,
                                items=[_compact_post(post) for post in page.posts],
                                request_cursor=page.request_cursor,
                                next_cursor=page.next_cursor,
                                error_code=page.error_code,
                                available_count=page.available_count,
                                partial=page.partial,
                            ))
                    status = self._dataset_status(len(collected_posts), failure)
                    summaries[name] = DatasetSummary(
                        dataset=name, status=status, requested_limit=requested_limit,
                        collected_count=len(collected_posts),
                        returned_count=sum(
                            page.available_count if page.available_count is not None
                            else len(page.posts) for page in collected_pages
                        ),
                        stop_reason=stop, error_code=failure, error_message=message, items=items,
                    )
                    if failure in ABORT_DATASET_CODES:
                        abort_code, abort_message = failure, message
                elif name in {"followers", "following"}:
                    collected_pages, collected_items, stop, failure, message = (
                        self._collect_member_pages(name, username, requested_limit)
                    )
                    dataset_pages.extend(collected_pages)
                    status = self._dataset_status(len(collected_items), failure)
                    summaries[name] = DatasetSummary(
                        dataset=name, status=status, requested_limit=requested_limit,
                        collected_count=len(collected_items),
                        returned_count=sum(
                            page.available_count if page.available_count is not None
                            else len(page.items) for page in collected_pages
                        ),
                        stop_reason=stop, error_code=failure, error_message=message,
                        mode="profiles", items=collected_items,
                    )
                    if failure in ABORT_DATASET_CODES:
                        abort_code, abort_message = failure, message
                elif name == "search":
                    if CapabilityName.SEARCH not in allowed:
                        summaries[name] = DatasetSummary(
                            dataset=name, status="unavailable", requested_limit=requested_limit,
                            error_code="not_supported",
                            error_message="Search capability is not permitted for this provider.",
                        )
                        limitations.append("Dataset search is unavailable for this provider.")
                        continue
                    collected_pages, collected_items, stop, failure, message, executed = (
                        self._collect_search_pages(username, requested_limit)
                    )
                    dataset_pages.extend(collected_pages)
                    status = self._dataset_status(len(collected_items), failure)
                    summaries[name] = DatasetSummary(
                        dataset=name, status=status, requested_limit=requested_limit,
                        collected_count=len(collected_items),
                        returned_count=sum(
                            page.available_count if page.available_count is not None
                            else len(page.items) for page in collected_pages
                        ),
                        stop_reason=stop, error_code=failure, error_message=message,
                        query=" | ".join(executed) if executed else None,
                        mode="recent_only", items=collected_items,
                    )
                    limitations.append(
                        "Search used recent-only base queries (to:/@/from:) for the target handle; "
                        "historical monthly search chunks are disabled."
                    )
                    if failure in ABORT_DATASET_CODES:
                        abort_code, abort_message = failure, message

        # Ensure requested datasets always have an explicit, honest outcome.
        for name in requested:
            if name not in summaries:
                summaries[name] = DatasetSummary(
                    dataset=name, status="skipped", requested_limit=requested[name],
                    error_code="not_collected", error_message="Dataset was not attempted.",
                )

        ordered = [summaries[name] for name in DATASETS if name in summaries]
        failed_datasets = [
            item for item in ordered if item.status not in {"collected", "empty"}
        ]
        for item in failed_datasets:
            if item.dataset == "posts":
                continue
            detail = item.error_code or item.status
            if item.error_message and item.error_message != detail:
                detail = f"{detail} — {item.error_message}"
            limitations.append(
                f"Dataset {item.dataset}: {item.status} ({detail})."
            )

        supported: list[InteractionType] = []
        try:
            subject = next(iter(posts), None)
            if subject and not posts_error and CapabilityName.INTERACTIONS in allowed:
                supported = self.get_supported_interactions(subject.post_id)
        except ProviderError:
            supported = []

        posts_partial = bool(posts_error) or posts_stop in {"page_limit", "cursor_cycle"}
        partial = (
            posts_partial
            or bool(profile.raw.serialization)
            or any(p.raw.serialization for p in pages)
            or any(p.raw.serialization for p in dataset_pages)
            or bool(failed_datasets)
        )
        return ProviderCollection(
            provider=self.provider_id,
            account=profile.account,
            organizations=profile.organizations,
            posts=posts,
            profile_raw=profile.raw,
            posts_raw=pages[0].raw if pages else None,
            pages=pages,
            dataset_pages=dataset_pages,
            datasets=ordered,
            dataset_limits=requested,
            stop_reason=posts_stop,
            error_code=posts_error,
            partial=partial,
            supported_interactions=supported,
            limitations=limitations,
        )

    def collect_username(
        self, username: str, limit: int = 10, *, max_requests: int | None = None,
        dataset_limits: dict[str, int] | None = None,
    ) -> ProviderCollection:
        if not dataset_limits:
            # Backward-compatible default: the verified profile + timeline flow.
            return super().collect_username(username, limit=limit, max_requests=max_requests)
        if type(limit) is not int or not 1 <= limit <= 100:
            raise ValueError("limit must be between 1 and 100")
        if max_requests is not None and (
            type(max_requests) is not int or not 1 <= max_requests <= 100
        ):
            raise ValueError("max_requests must be between 1 and 100")
        return self._collect_datasets(
            username, limit, max_requests=max_requests, dataset_limits=dataset_limits
        )

    # ------------------------------------------------------------------
    # Provider contract
    # ------------------------------------------------------------------
    def collect_follow_ids(self, app, iid, direction, limit, *, approval):
        """One guarded physical GET. Never use the timeline retry or lookup path."""
        from ..network.pilot import preflight
        from ..network.storage import NetworkStore
        from ..network.xfetch import response_bundle

        plan = preflight(app, iid, direction, limit)
        if (plan.blockers or approval != plan.fingerprint or not isinstance(approval, str)
                or app.router.get(self.provider_id) is not self or self._base_url != DEFAULT_BASE_URL):
            raise ProviderAccessBlocked("Follow request blocked or approval no longer matches")
        store = NetworkStore(app.repository)
        started = utc_now()
        if not plan.review.expires_at or plan.review.expires_at <= started:
            raise ProviderAccessBlocked("Follow review expired")
        try:
            store.reserve(plan, started)
        except sqlite3.IntegrityError:
            raise ProviderAccessBlocked("Duplicate network attempt") from None
        try:
            with httpx.Client(timeout=self._timeout, trust_env=False, follow_redirects=False,
                              transport=httpx.HTTPTransport(retries=0, trust_env=False)) as client:
                if plan.review.expires_at <= utc_now():
                    store.failed(plan.fingerprint, "withheld")
                    raise ProviderAccessBlocked("Review expired before dispatch")
                response = client.get(plan.url, headers={"Authorization": f"Bearer {self._api_key}"})
        except httpx.HTTPError as exc:
            state = "timeout" if isinstance(exc, httpx.TimeoutException) else "transport_error"
            store.failed(plan.fingerprint, state)
            raise ProviderUpstreamDown("Network attempt ended without a usable response. No retries.") from None
        finished = utc_now()
        raw = response.content
        try:
            decoded = json.dumps(json.loads(raw), ensure_ascii=False)
        except (ValueError, RecursionError):
            decoded = ""
        if self._api_key.encode() in raw or self._api_key in decoded:
            store.failed(plan.fingerprint, "withheld")
            raise ProviderAccessBlocked("Credential echo withheld")
        bundle = response_bundle(plan, started, finished, response.status_code, raw)
        store.save(bundle)
        return store.load(iid, bundle.snapshot.snapshot_id)

    def get_profile(self, username: str) -> ProfileFetch:
        if not self._active():
            raise ProviderAccessBlocked(self._blocked_reason())
        raw = self._request(f"/profiles/by-username/{quote(username, safe='')}")
        payload = json.loads(raw.body.decode("utf-8"))
        data = payload.get("data") if isinstance(payload, dict) else {}
        if not isinstance(data, dict) or not isinstance(data.get("user"), dict):
            error = ProviderMalformedResponse("xfetch profile response has no user object")
            error.response = raw
            raise error
        account = account_from_xfetch_user(
            data["user"], provider=self.provider_id, collected_at=raw.fetched_at
        )
        if not account.username or account.username.casefold() != username.casefold():
            error = ProviderMalformedResponse("Returned profile does not match the requested handle")
            error.response = raw
            raise error
        if account.account_id:
            self._profile_ids[username.casefold()] = account.account_id
        raw.entity_refs = [f"account:x:{account.account_id}"] if account.account_id else []
        return ProfileFetch(raw=raw, account=account, organizations=[])

    def _resolve_user_id(self, username: str) -> tuple[str, dict[str, Any]]:
        """Return (user_id, prerequisite_lookup_metadata).

        Uses the verified working aggregate endpoint
        ``/v1/profiles/by-username/{username}``.
        """

        cached = self._profile_ids.get(username.casefold())
        if cached:
            return cached, {}
        raw = self._request(f"/profiles/by-username/{quote(username, safe='')}")
        payload = json.loads(raw.body.decode("utf-8"))
        data = payload.get("data") if isinstance(payload, dict) else {}
        user = data.get("user") if isinstance(data, dict) else {}
        user_id = _source_id(user.get("id")) if isinstance(user, dict) else None
        if not user_id:
            error = ProviderNotFound(f"xfetch could not resolve username {username}")
            error.response = raw
            raise error
        self._profile_ids[username.casefold()] = user_id
        metadata = {
            "source_url": raw.source_url,
            "endpoint": raw.endpoint,
            "http_status": raw.http_status,
            "content_type": raw.content_type,
            "fetched_at": raw.fetched_at.isoformat(),
            "content_sha256": raw.sha256,
        }
        return user_id, metadata

    def _page_posts(self, rows: list, raw: RawResponse, account: Account, limit: int) -> tuple[list[Post], bool]:
        """Count distinct IDs against the limit. Retain the first observation."""
        selected: dict[str, Post] = {}
        incomplete = False
        for row in rows:
            if not isinstance(row, dict) or not _source_id(row.get("id")):
                incomplete = True
                continue
            item = post_from_xfetch_tweet(
                row, provider=self.provider_id, collected_at=raw.fetched_at, account=account,
            )
            first = selected.setdefault(item.post_id, item)
            if first is not item and (first.author_account_id, first.published_at, first.text) != (
                item.author_account_id, item.published_at, item.text
            ):
                incomplete = True
            if len(selected) == limit:
                break
        return list(selected.values()), incomplete

    def get_posts(
        self, username: str, limit: int = 10, cursor: Optional[str] = None
    ) -> PostsFetch:
        if not self._active():
            raise ProviderAccessBlocked(self._blocked_reason())
        if type(limit) is not int or not 1 <= limit <= 100:
            raise ValueError("limit must be between 1 and 100")
        user_id, lookup_meta = self._resolve_user_id(username)
        account_hint = Account(
            account_id=user_id, username=username, provider=self.provider_id,
            source_url=f"https://x.com/{username}",
        )
        params: dict[str, Any] = {}
        if cursor:
            params["next_token"] = cursor
        try:
            raw = self._request(f"/users/{user_id}/tweets", params=params)
            payload = json.loads(raw.body.decode("utf-8"))
            data = payload.get("data") if isinstance(payload, dict) else None
            if not isinstance(data, list):
                error = ProviderMalformedResponse("xfetch timeline response has no data list")
                error.response = raw
                raise error
        except ProviderNotFound:
            # Fallback: the verified working aggregate endpoint carries up to 20
            # recent tweets in one page; pagination is unavailable on it.
            return self._posts_from_aggregate(
                username, limit, cursor, lookup_meta=lookup_meta, account_hint=account_hint
            )
        posts, incomplete = self._page_posts(data, raw, account_hint, limit)
        meta = payload.get("meta") if isinstance(payload.get("meta"), dict) else {}
        if meta.get("pagination") is not None and not isinstance(meta["pagination"], dict):
            incomplete = True
        pagination = meta.get("pagination") if isinstance(meta.get("pagination"), dict) else {}
        next_token = pagination.get("next_token")
        if next_token is not None and not isinstance(next_token, str):
            next_token = None
            incomplete = True
        if lookup_meta:
            raw.request_metadata["prerequisite_lookup"] = lookup_meta
        raw.entity_refs = [f"post:x:{post.post_id}" for post in posts if post.post_id]
        partial = incomplete or bool(next_token and len(posts) < limit)
        return PostsFetch(
            raw=raw,
            request_cursor=cursor,
            source_cursor=None,
            next_cursor=next_token,
            available_count=len(data),
            posts=posts,
            error_code="cursor_stalled" if next_token and next_token == cursor else (
                "incomplete_page" if incomplete else None
            ),
            partial=partial or bool(next_token and next_token == cursor),
        )

    def get_replies(
        self, username: str, limit: int = 10, cursor: Optional[str] = None
    ) -> PostsFetch:
        """Return reply posts authored by the target using the resolved numeric ID."""

        if not self._active():
            raise ProviderAccessBlocked(self._blocked_reason())
        if type(limit) is not int or not 1 <= limit <= 100:
            raise ValueError("limit must be between 1 and 100")
        user_id, lookup_meta = self._resolve_user_id(username)
        account_hint = Account(
            account_id=user_id, username=username, provider=self.provider_id,
            source_url=f"https://x.com/{username}",
        )
        params: dict[str, Any] = {}
        if cursor:
            params["next_token"] = cursor
        raw = self._request(f"/users/{user_id}/tweets/replies", params=params)
        payload = json.loads(raw.body.decode("utf-8"))
        data = payload.get("data") if isinstance(payload, dict) else None
        if not isinstance(data, list):
            error = ProviderMalformedResponse("xfetch replies response has no data list")
            error.response = raw
            raise error
        posts, incomplete = self._page_posts(data, raw, account_hint, limit)
        meta = payload.get("meta") if isinstance(payload.get("meta"), dict) else {}
        if meta.get("pagination") is not None and not isinstance(meta["pagination"], dict):
            incomplete = True
        pagination = meta.get("pagination") if isinstance(meta.get("pagination"), dict) else {}
        next_token = pagination.get("next_token")
        if next_token is not None and not isinstance(next_token, str):
            next_token = None
            incomplete = True
        if lookup_meta:
            raw.request_metadata["prerequisite_lookup"] = lookup_meta
        raw.request_metadata["dataset"] = "replies"
        raw.entity_refs = [f"post:x:{post.post_id}" for post in posts if post.post_id]
        partial = incomplete or bool(next_token and len(posts) < limit)
        return PostsFetch(
            raw=raw,
            dataset="replies",
            request_cursor=cursor,
            next_cursor=next_token,
            available_count=len(data),
            posts=posts,
            error_code="cursor_stalled" if next_token and next_token == cursor else (
                "incomplete_page" if incomplete else None
            ),
            partial=partial or bool(next_token and next_token == cursor),
        )

    def _member_page(
        self,
        dataset: str,
        username: str,
        limit: int,
        cursor: Optional[str],
        mode: str,
    ) -> DatasetPage:
        if dataset not in {"followers", "following"}:
            raise ValueError("dataset must be followers or following")
        if mode not in {"ids", "profiles"}:
            raise ValueError("mode must be ids or profiles")
        if not self._active():
            raise ProviderAccessBlocked(self._blocked_reason())
        if type(limit) is not int or not 1 <= limit <= 100:
            raise ValueError("limit must be between 1 and 100")
        user_id, lookup_meta = self._resolve_user_id(username)
        params: dict[str, Any] = {"mode": mode, "limit": limit}
        if cursor:
            params["next_token"] = cursor
        raw = self._request(f"/users/{user_id}/{dataset}", params=params)
        payload = json.loads(raw.body.decode("utf-8"))
        data = payload.get("data") if isinstance(payload, dict) else None
        if not isinstance(data, list):
            error = ProviderMalformedResponse(f"xfetch {dataset} response has no data list")
            error.response = raw
            raise error
        items: list[dict[str, Any]] = []
        seen: set[str] = set()
        incomplete = False
        for row in data:
            if not isinstance(row, dict):
                incomplete = True
                continue
            row_id = _source_id(row.get("id"))
            if not row_id:
                incomplete = True
                continue
            if row_id in seen:
                continue
            if len(items) >= limit:
                break
            seen.add(row_id)
            if mode == "ids" or set(row.keys()) == {"id"}:
                if mode == "profiles":
                    incomplete = True
                items.append({"id": row_id})
            else:
                account = account_from_xfetch_user(
                    row, provider=self.provider_id, collected_at=raw.fetched_at
                )
                items.append(_compact_user(row, account, row_id))
        meta = payload.get("meta") if isinstance(payload.get("meta"), dict) else {}
        if meta.get("pagination") is not None and not isinstance(meta["pagination"], dict):
            incomplete = True
        pagination = meta.get("pagination") if isinstance(meta.get("pagination"), dict) else {}
        next_token = pagination.get("next_token")
        if next_token is not None and not isinstance(next_token, str):
            next_token = None
            incomplete = True
        if lookup_meta:
            raw.request_metadata["prerequisite_lookup"] = lookup_meta
        raw.request_metadata["dataset"] = dataset
        raw.request_metadata["follower_mode"] = mode
        raw.entity_refs = [f"account:x:{item['id']}" for item in items]
        partial = incomplete or bool(next_token and len(items) < limit)
        return DatasetPage(
            dataset=dataset,
            raw=raw,
            items=items,
            request_cursor=cursor,
            next_cursor=next_token,
            available_count=len(data),
            error_code="cursor_stalled" if next_token and next_token == cursor else (
                "incomplete_page" if incomplete else None
            ),
            partial=partial or bool(next_token and next_token == cursor),
        )

    def get_followers(
        self,
        username: str,
        limit: int = 10,
        cursor: Optional[str] = None,
        *,
        mode: str = "profiles",
    ) -> DatasetPage:
        return self._member_page("followers", username, limit, cursor, mode)

    def get_following(
        self,
        username: str,
        limit: int = 10,
        cursor: Optional[str] = None,
        *,
        mode: str = "profiles",
    ) -> DatasetPage:
        return self._member_page("following", username, limit, cursor, mode)

    def search_recent(
        self,
        query: str,
        limit: int = 10,
        cursor: Optional[str] = None,
        *,
        sort_order: str = "recency",
    ) -> DatasetPage:
        """Recent search only (no historical date chunks or monthly windows)."""

        if not self._active():
            raise ProviderAccessBlocked(self._blocked_reason())
        query = (query or "").strip()
        if not query or len(query) > 512:
            raise ValueError("query must be between 1 and 512 characters")
        if type(limit) is not int or not 1 <= limit <= 100:
            raise ValueError("limit must be between 1 and 100")
        if sort_order not in {"recency", "relevancy"}:
            raise ValueError("sort_order must be recency or relevancy")
        params: dict[str, Any] = {
            "query": query,
            "sort_order": sort_order,
            "limit": min(limit, 20),
        }
        if cursor:
            params["next_token"] = cursor
        raw = self._request("/search/recent", params=params)
        payload = json.loads(raw.body.decode("utf-8"))
        data = payload.get("data") if isinstance(payload, dict) else None
        if not isinstance(data, list):
            error = ProviderMalformedResponse("xfetch search response has no data list")
            error.response = raw
            raise error
        items: list[dict[str, Any]] = []
        seen: set[str] = set()
        incomplete = False
        for row in data:
            if not isinstance(row, dict) or not _source_id(row.get("id")):
                incomplete = True
                continue
            post = post_from_xfetch_tweet(
                row, provider=self.provider_id, collected_at=raw.fetched_at
            )
            if not post.post_id or post.post_id in seen:
                continue
            if len(items) >= limit:
                break
            seen.add(post.post_id)
            items.append(_compact_post(post))
        meta = payload.get("meta") if isinstance(payload.get("meta"), dict) else {}
        if meta.get("pagination") is not None and not isinstance(meta["pagination"], dict):
            incomplete = True
        pagination = meta.get("pagination") if isinstance(meta.get("pagination"), dict) else {}
        next_token = pagination.get("next_token")
        if next_token is not None and not isinstance(next_token, str):
            next_token = None
            incomplete = True
        raw.request_metadata["dataset"] = "search"
        raw.request_metadata["search_query"] = query
        raw.request_metadata["search_sort_order"] = sort_order
        raw.entity_refs = [f"post:x:{item['id']}" for item in items]
        partial = incomplete or bool(next_token and len(items) < limit)
        return DatasetPage(
            dataset="search",
            raw=raw,
            items=items,
            request_cursor=cursor,
            next_cursor=next_token,
            available_count=len(data),
            error_code="cursor_stalled" if next_token and next_token == cursor else (
                "incomplete_page" if incomplete else None
            ),
            partial=partial or bool(next_token and next_token == cursor),
        )

    # Alias used by callers that think of the endpoint by its search role.
    get_search = search_recent

    def _posts_from_aggregate(
        self,
        username: str,
        limit: int,
        cursor: Optional[str],
        *,
        lookup_meta: dict[str, Any],
        account_hint: Account,
    ) -> PostsFetch:
        """Serve one page of recent tweets from the verified aggregate endpoint."""

        raw = self._request(f"/profiles/by-username/{quote(username, safe='')}")
        payload = json.loads(raw.body.decode("utf-8"))
        data = payload.get("data") if isinstance(payload, dict) else {}
        tweets = data.get("recent_tweets") if isinstance(data, dict) else []
        if not isinstance(tweets, list):
            error = ProviderMalformedResponse("xfetch aggregate response has no recent_tweets")
            error.response = raw
            raise error
        posts, incomplete = self._page_posts(tweets, raw, account_hint, limit)
        if lookup_meta:
            raw.request_metadata["prerequisite_lookup"] = lookup_meta
        raw.request_metadata["aggregate_fallback"] = True
        raw.entity_refs = [f"post:x:{post.post_id}" for post in posts if post.post_id]
        # The aggregate has no cursor; if fewer posts than requested arrived the
        # page is complete rather than partial (the source simply has no more).
        return PostsFetch(
            raw=raw,
            request_cursor=cursor,
            source_cursor=None,
            next_cursor=None,
            available_count=len(tweets),
            posts=posts,
            error_code="incomplete_page" if incomplete else None,
            partial=incomplete,
        )

    def get_post(self, post_id: str) -> PostFetch:
        if not self._active():
            raise ProviderAccessBlocked(self._blocked_reason())
        raw = self._request(f"/tweets/{quote(post_id, safe='')}")
        payload = json.loads(raw.body.decode("utf-8"))
        data = payload.get("data") if isinstance(payload, dict) else {}
        if not isinstance(data, dict) or data.get("id") is None:
            error = ProviderMalformedResponse("xfetch post response has no tweet object")
            error.response = raw
            raise error
        post = post_from_xfetch_tweet(data, provider=self.provider_id, collected_at=raw.fetched_at)
        if post.post_id != str(data["id"]):
            error = ProviderMalformedResponse("Returned post ID mismatch")
            error.response = raw
            raise error
        raw.entity_refs = [f"post:x:{post.post_id}"]
        return PostFetch(raw=raw, post=post)

    def get_supported_interactions(self, post_id: str) -> list[InteractionType]:
        if not self._active():
            raise ProviderAccessBlocked(self._blocked_reason())
        return list(INTERACTIONS)

    def normalize(self, raw: RawResponse) -> NormalizedBundle:
        """Map a captured xfetch payload into versioned TargetForge models."""

        try:
            payload = json.loads(raw.body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ProviderMalformedResponse("xfetch payload is not UTF-8 JSON") from exc
        if not isinstance(payload, dict):
            raise ProviderMalformedResponse("xfetch payload must be a JSON object")
        data = payload.get("data")
        if isinstance(data, dict) and "user" in data:
            account = account_from_xfetch_user(
                data["user"], provider=self.provider_id, collected_at=raw.fetched_at
            )
            tweets = data.get("recent_tweets") or []
            posts = [
                post_from_xfetch_tweet(t, provider=self.provider_id, collected_at=raw.fetched_at,
                                       account=account)
                for t in tweets if isinstance(t, dict)
            ]
            return NormalizedBundle(provider=self.provider_id, accounts=[account], posts=posts)
        if isinstance(data, dict) and data.get("username") is not None:
            account = account_from_xfetch_user(data, provider=self.provider_id, collected_at=raw.fetched_at)
            return NormalizedBundle(provider=self.provider_id, accounts=[account])
        if isinstance(data, list):
            posts = [
                post_from_xfetch_tweet(t, provider=self.provider_id, collected_at=raw.fetched_at)
                for t in data if isinstance(t, dict)
            ]
            return NormalizedBundle(provider=self.provider_id, posts=posts)
        raise ProviderMalformedResponse("xfetch payload did not match a profile or timeline shape")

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
                "Provenance computed by the xfetch provider over the exact captured response bytes.",
                "Third-party relay: bytes are xfetch's normalized JSON, not original X API bytes.",
                "Bounded free-credit usage; no paid operations are performed by this provider.",
            ],
        )


def configured_api_key() -> bool:
    """True when the environment provides a non-empty xfetch API key."""

    return bool(os.environ.get(ENV_API_KEY, "").strip())
