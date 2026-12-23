"""Provider interface, typed errors and normalized transport container.

The structured error hierarchy and provider capability routing are adapted from
x-tweet-fetcher (MIT, Copyright (c) 2026 ythx-101), specifically its
``src/xtf/exceptions.py`` and ``src/xtf/router.py`` concepts. No collection
backend/transport from that project is used. See THIRD_PARTY_NOTICES.md.
"""

from __future__ import annotations

import hashlib
import uuid
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime
from typing import Annotated, Any, ClassVar, Literal, Optional

from httpx import TransportError
from pydantic import Field

from ..models.entities import TFModel
from ..models import (
    Account,
    CapabilityName,
    InteractionType,
    Organization,
    Post,
    ProviderCapability,
    ProviderCapabilityReport,
    ProviderHealth,
    ProviderStatus,
    utc_now,
)


# ---------------------------------------------------------------------------
# Typed provider errors (adapted structure; MIT notice in THIRD_PARTY_NOTICES)
# ---------------------------------------------------------------------------
class ProviderError(Exception):
    """Base error carrying a stable machine-readable code."""

    code = "provider_error"

    def __init__(self, message: str = "", *, code: Optional[str] = None) -> None:
        super().__init__(message)
        if code is not None:
            self.code = code
        self.message = message or self.code

    response: RawResponse | None = None

    def to_dict(self) -> dict[str, Any]:
        return {"code": self.code, "message": self.message}


class ProviderAccessBlocked(ProviderError):
    """No permitted, available access route can serve the request."""

    code = "access_blocked"


class ProviderNotSupported(ProviderError):
    """Provider does not implement the requested capability."""

    code = "not_supported"


class ProviderNotFound(ProviderError):
    """Requested public record was not found."""

    code = "not_found"


class ProviderRateLimited(ProviderError):
    """Upstream rate limit reached; retry later or use another permitted route."""

    code = "rate_limited"


class ProviderUpstreamDown(ProviderError):
    """Upstream service is unavailable or returned a transient error."""

    code = "upstream_down"


class ProviderUnavailable(ProviderError):
    """Provider is not configured or is currently blocked."""

    code = "provider_unavailable"


class ProviderMalformedResponse(ProviderError):
    """Provider returned a payload that does not match the documented schema."""

    code = "malformed_response"


class AllProvidersFailed(ProviderError):
    """Every candidate provider failed or was unavailable."""

    code = "all_providers_failed"

    def __init__(self, message: str = "", causes: Optional[dict[str, ProviderError]] = None) -> None:
        super().__init__(message)
        self.causes = causes or {}

    def to_dict(self) -> dict[str, Any]:
        data = super().to_dict()
        if self.causes:
            data["causes"] = {key: str(value) for key, value in self.causes.items()}
        return data


# ---------------------------------------------------------------------------
# Raw and normalized transport containers
# ---------------------------------------------------------------------------
@dataclass
class RawResponse:
    """Exact captured bytes. Parsed input must name its actual serialization."""

    source_url: str
    endpoint: str
    body: bytes
    fetched_at: datetime = field(default_factory=utc_now)
    content_type: str | None = None
    http_status: int | None = None
    request_metadata: dict[str, Any] = field(default_factory=dict)
    entity_refs: list[str] = field(default_factory=list)

    representation: Literal["original_bytes", "parsed_serialization"] = "original_bytes"
    serialization: str | None = None

    capture_id: str = field(default_factory=lambda: uuid.uuid4().hex, init=False, repr=False)

    def __post_init__(self) -> None:
        if self.representation == "parsed_serialization":
            if not (self.serialization or "").strip():
                raise ValueError("Parsed bytes require the actual serialization format")
        elif self.representation != "original_bytes" or self.serialization is not None:
            raise ValueError("Invalid response representation")

    @property
    def sha256(self) -> str:
        return hashlib.sha256(self.body).hexdigest()


class Provenance(TFModel):
    representation: str = "original_bytes"
    serialization: str | None = None
    provider: str
    source_url: str
    endpoint: str
    fetched_at: datetime
    http_status: Optional[int] = None
    content_type: Optional[str] = None
    content_sha256: str
    notes: list[str] = Field(default_factory=list)


class ProfileFetch(TFModel):
    raw: RawResponse
    account: Account
    organizations: list[Organization] = Field(default_factory=list)


class PostsFetch(TFModel):
    raw: RawResponse
    dataset: str = "posts"
    request_cursor: str | None = Field(default=None, exclude=True, repr=False)
    source_cursor: str | None = Field(default=None, exclude=True, repr=False)
    error_code: str | None = None
    available_count: int | None = Field(default=None, ge=0)
    posts: list[Post] = Field(default_factory=list)
    next_cursor: Optional[str] = Field(default=None, exclude=True, repr=False)
    partial: bool = False


class DatasetPage(TFModel):
    """One raw response page for a non-post dataset (audience graph or search)."""

    dataset: str
    raw: RawResponse
    items: list[dict[str, Any]] = Field(default_factory=list)
    request_cursor: str | None = Field(default=None, exclude=True, repr=False)
    source_cursor: str | None = Field(default=None, exclude=True, repr=False)
    error_code: str | None = None
    available_count: int | None = Field(default=None, ge=0)
    next_cursor: Optional[str] = Field(default=None, exclude=True, repr=False)
    partial: bool = False
    stop_reason: str | None = None


class DatasetSummary(TFModel):
    """Honest per-dataset outcome returned by a provider."""

    dataset: str
    status: str = "skipped"  # collected|empty|partial|failed|unavailable|skipped
    requested_limit: int = 10
    collected_count: int = 0
    returned_count: int = 0
    stop_reason: str | None = None
    error_code: str | None = None
    error_message: str | None = None
    query: str | None = None
    mode: str | None = None
    items: list[dict[str, Any]] = Field(default_factory=list)


class PostFetch(TFModel):
    raw: Any
    post: Post


class NormalizedBundle(TFModel):
    provider: str
    accounts: list[Account] = Field(default_factory=list)
    posts: list[Post] = Field(default_factory=list)
    organizations: list[Organization] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)


class ProviderCollection(TFModel):
    """Successful live collection returned by a provider."""

    provider: str
    account: Account
    organizations: list[Organization] = Field(default_factory=list)
    posts: list[Post] = Field(default_factory=list)
    profile_raw: RawResponse
    posts_raw: RawResponse | None = None  # single-page compatibility
    pages: list[PostsFetch] = Field(default_factory=list)
    dataset_pages: list[DatasetPage] = Field(default_factory=list)
    datasets: list[DatasetSummary] = Field(default_factory=list)
    dataset_limits: dict[str, int] = Field(default_factory=dict)
    stop_reason: str | None = None
    error_code: str | None = None
    next_cursor: Optional[str] = Field(default=None, exclude=True, repr=False)
    partial: bool = False
    supported_interactions: list[InteractionType] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# Provider contract
# ---------------------------------------------------------------------------
@dataclass
class Pagination:
    """Track unique IDs separately from response count, including empty pages."""

    limit: int
    ids: set[str] = field(default_factory=set)
    cursors: set[str] = field(default_factory=set)
    count: int = 0
    max_pages: int = 100

    def accept(self, ids: list[str], cursor: str | None, partial: bool = False) -> str | None:
        self.count += 1
        for key in ids:
            if len(self.ids) < self.limit:
                self.ids.add(key)
        if cursor and cursor in self.cursors:
            return "cursor_cycle"
        if not cursor and partial:
            return "incomplete_page"
        if len(self.ids) >= self.limit:
            return "requested_limit"
        if not cursor:
            return "exhausted"
        if self.count >= self.max_pages:
            return "page_limit"
        self.cursors.add(cursor)
        return None


class PaginationPolicy(TFModel):
    """Configurable bounded-pagination policy (planning and live collection).

    Every bound is optional and safe: when a bound is absent the provider's
    own default applies. Cursors are only ever recorded when the source really
    returned one; nothing here synthesizes tokens, bypasses rate limits or
    rotates accounts/proxies.
    """

    per_dataset_limits: dict[str, Annotated[int, Field(strict=True, ge=1, le=100)]] = Field(default_factory=dict)
    pages_per_source: int = Field(default=1, ge=1, le=5)
    overall_item_limit: Optional[int] = Field(default=None, ge=1, le=10000)
    max_pages: int = Field(default=20, ge=1, le=100)
    max_requests: Optional[int] = Field(default=None, ge=1, le=100)
    max_runtime_seconds: Optional[int] = Field(default=None, ge=1, le=3600)
    max_retries: int = Field(default=0, ge=0, le=5)
    retry_backoff_seconds: int = Field(default=5, ge=0, le=3600)
    deferral_on_429: bool = True
    deferral_seconds: int = Field(default=60, ge=1, le=86400)
    safe_cursors_only: bool = True
    incremental_checkpoints: bool = True


def evaluate_pagination_policy(
    policy: PaginationPolicy,
    *,
    requests_used: int,
    pages_fetched: int,
    elapsed_seconds: float,
    distinct_items: int,
) -> dict[str, Any]:
    """Evaluate a policy against observed progress (pure, offline, no network)."""

    stop_reason: Optional[str] = None
    notes: list[str] = []
    if policy.max_requests is not None and requests_used >= policy.max_requests:
        stop_reason = "request_budget_exhausted"
    if pages_fetched >= policy.max_pages:
        stop_reason = stop_reason or "page_limit"
    if (policy.max_runtime_seconds is not None
            and elapsed_seconds >= policy.max_runtime_seconds):
        stop_reason = stop_reason or "runtime_exceeded"
    if (policy.overall_item_limit is not None
            and distinct_items >= policy.overall_item_limit):
        stop_reason = stop_reason or "item_limit"
    if policy.safe_cursors_only:
        notes.append("Cursors are only recorded when the source actually returned one.")
    if policy.incremental_checkpoints:
        notes.append("Checkpoint rows are persisted incrementally per operation.")
    if policy.deferral_on_429:
        notes.append(
            f"HTTP 429 responses are never hammered; collection defers for "
            f"{policy.deferral_seconds}s before any further request."
        )
    return {
        "allowed": stop_reason is None,
        "stop_reason": stop_reason,
        "requests_used": requests_used,
        "requests_remaining": (
            None if policy.max_requests is None else max(0, policy.max_requests - requests_used)
        ),
        "pages_remaining": max(0, policy.max_pages - pages_fetched),
        "runtime_remaining_seconds": (
            None if policy.max_runtime_seconds is None
            else max(0.0, policy.max_runtime_seconds - elapsed_seconds)
        ),
        "items_remaining": (
            None if policy.overall_item_limit is None
            else max(0, policy.overall_item_limit - distinct_items)
        ),
        "dataset_caps": dict(sorted(policy.per_dataset_limits.items())),
        "notes": notes,
    }


class XProvider(ABC):
    """Interface every X OSINT data provider must implement.

    Implementations must only use permitted, genuinely available sources and
    must never bypass authentication, CAPTCHA, anti-bot controls or rate limits.
    """

    provider_id: ClassVar[str] = "unknown"
    display_name: ClassVar[str] = "Unknown provider"

    @abstractmethod
    def capabilities(self) -> ProviderCapabilityReport:
        """Declare the capability matrix, including permitted/documented flags."""

    @abstractmethod
    def health(self) -> ProviderHealth:
        """Report whether the provider can currently collect live data."""

    @abstractmethod
    def get_profile(self, username: str) -> ProfileFetch:
        """Return a public profile and its unmodified raw evidence."""

    @abstractmethod
    def get_posts(self, username: str, limit: int = 10, cursor: Optional[str] = None) -> PostsFetch:
        """Return bounded public posts and their unmodified raw evidence."""

    @abstractmethod
    def get_post(self, post_id: str) -> PostFetch:
        """Return a single public post when the provider supports lookup."""

    @abstractmethod
    def get_supported_interactions(self, post_id: str) -> list[InteractionType]:
        """Return interaction types explicitly supported for a post."""

    @abstractmethod
    def normalize(self, raw: RawResponse) -> NormalizedBundle:
        """Map an unmodified raw payload into versioned TargetForge models."""

    @abstractmethod
    def provenance(self, raw: RawResponse) -> Provenance:
        """Describe the source, retrieval time and hash of a raw payload."""

    def collect_username(
        self, username: str, limit: int = 10, *, max_requests: int | None = None,
        dataset_limits: dict[str, int] | None = None,
    ) -> ProviderCollection:
        """Default orchestration for providers that support profile + posts.

        ``max_requests`` optionally bounds the number of provider HTTP requests
        (profile counts as one; each timeline page counts as one). When the
        limit is reached the collection is marked partial rather than issuing
        more potentially billable requests.
        """

        if type(limit) is not int or not 1 <= limit <= 100:
            raise ValueError("limit must be between 1 and 100")
        if max_requests is not None and (
            type(max_requests) is not int or not 1 <= max_requests <= 100
        ):
            raise ValueError("max_requests must be between 1 and 100")
        health = self.health()
        if health.status not in (ProviderStatus.AVAILABLE, ProviderStatus.PARTIAL):
            raise ProviderAccessBlocked(health.blocked_reason or health.detail)
        allowed = {c.name for c in self.capabilities().capabilities
                   if c.supported and c.permitted and c.documented
                   and (c.zero_cost or self.provider_id == "xfetch-api-v1")}
        if CapabilityName.PROFILE not in allowed:
            raise ProviderAccessBlocked("Profile capability unavailable")
        profile = self.get_profile(username)
        if profile.account.protected:
            raise ProviderAccessBlocked("Protected accounts are outside scope.")
        if not profile.account.username or profile.account.username.casefold() != username.casefold():
            raise ProviderMalformedResponse("Returned profile does not match the requested handle.")
        if CapabilityName.POSTS not in allowed:
            return ProviderCollection(
                provider=self.provider_id, account=profile.account, organizations=profile.organizations,
                profile_raw=profile.raw, posts_raw=None, partial=True,
                limitations=["Post collection is unavailable for this provider."],
            )
        if max_requests is not None and max_requests < 2:
            return ProviderCollection(
                provider=self.provider_id, account=profile.account, organizations=profile.organizations,
                profile_raw=profile.raw, posts_raw=None, partial=True, stop_reason="page_limit",
                limitations=[
                    f"Request limit of {max_requests} allowed the profile response only; "
                    "no timeline request was issued."
                ],
            )
        state = Pagination(limit)
        if max_requests is not None:
            # One request is consumed by the profile response.
            state.max_pages = max(1, max_requests - 1)
        pages: list[PostsFetch] = []
        distinct: dict[str, Post] = {}
        captures = {profile.raw.capture_id}
        cursor = stop = failure = None
        while not stop:
            try:
                # Overlapping pages may start with already-seen IDs. Apply the unique
                # limit after deduplication, without cutting a source page to the remainder.
                page = self.get_posts(username, limit=limit, cursor=cursor)
            except (ProviderError, OSError, TransportError) as exc:
                failure = exc.code if isinstance(exc, ProviderError) else "transport_error"
                stop = "page_error"
                if (isinstance(exc, ProviderError) and isinstance(exc.response, RawResponse)
                        and exc.response.capture_id not in captures):
                    pages.append(PostsFetch(raw=exc.response, request_cursor=cursor,
                                            error_code=failure, partial=True))
                break
            if page.raw.capture_id in captures:
                failure, stop = "reused_response", "page_error"
                break
            captures.add(page.raw.capture_id)
            page.request_cursor = cursor
            pages.append(page)
            cursor = page.next_cursor
            stop = state.accept([p.post_id for p in page.posts], cursor, page.partial)
            for post in page.posts:
                if post.post_id in state.ids:
                    distinct.setdefault(post.post_id, post)
            if page.error_code:
                failure, stop = page.error_code, "page_error"
            elif stop in {"cursor_cycle", "incomplete_page", "page_limit"}:
                failure = stop
        subject = next(iter(distinct), None)
        supported: list[InteractionType] = []
        try:
            if subject and not failure and CapabilityName.INTERACTIONS in allowed:
                supported = self.get_supported_interactions(subject)
        except ProviderError:
            supported = []
        return ProviderCollection(
            provider=self.provider_id,
            account=profile.account,
            organizations=profile.organizations,
            posts=list(distinct.values()),
            profile_raw=profile.raw,
            posts_raw=pages[0].raw if pages else None,
            pages=pages,
            next_cursor=cursor if stop == "requested_limit" else None,
            stop_reason=stop,
            error_code=failure,
            partial=(stop not in {"requested_limit", "exhausted"} or
                     bool(profile.raw.serialization) or any(p.raw.serialization for p in pages)),
            supported_interactions=supported,
        )


def capability(
    name: CapabilityName,
    *,
    supported: bool,
    permitted: bool,
    documented: bool,
    zero_cost: bool,
    reason: str,
) -> ProviderCapability:
    return ProviderCapability(
        name=name,
        supported=supported,
        permitted=permitted,
        documented=documented,
        zero_cost=zero_cost,
        reason=reason,
    )
