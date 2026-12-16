"""Provider interface, typed errors and normalized transport container.

The structured error hierarchy and provider capability routing are adapted from
x-tweet-fetcher (MIT, Copyright (c) 2026 ythx-101), specifically its
``src/xtf/exceptions.py`` and ``src/xtf/router.py`` concepts. No collection
backend/transport from that project is used. See THIRD_PARTY_NOTICES.md.
"""

from __future__ import annotations

import hashlib
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, ClassVar, Optional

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
from pydantic import Field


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
    """Unmodified bytes returned by a provider transport."""

    source_url: str
    endpoint: str
    body: bytes
    fetched_at: datetime = field(default_factory=utc_now)
    content_type: str = "application/json"
    http_status: int = 200
    request_metadata: dict[str, Any] = field(default_factory=dict)
    entity_refs: list[str] = field(default_factory=list)

    @property
    def sha256(self) -> str:
        return hashlib.sha256(self.body).hexdigest()


class Provenance(TFModel):
    provider: str
    source_url: str
    endpoint: str
    fetched_at: datetime
    http_status: Optional[int] = None
    content_type: Optional[str] = None
    content_sha256: str
    notes: list[str] = Field(default_factory=list)


class ProfileFetch(TFModel):
    raw: Any
    account: Account
    organizations: list[Organization] = Field(default_factory=list)


class PostsFetch(TFModel):
    raw: Any
    posts: list[Post] = Field(default_factory=list)
    next_cursor: Optional[str] = None
    partial: bool = False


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
    profile_raw: Any
    posts_raw: Any
    next_cursor: Optional[str] = None
    partial: bool = False
    supported_interactions: list[InteractionType] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# Provider contract
# ---------------------------------------------------------------------------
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

    def collect_username(self, username: str, limit: int = 10) -> ProviderCollection:
        """Default orchestration for providers that support profile + posts."""

        health = self.health()
        if health.status not in (ProviderStatus.AVAILABLE, ProviderStatus.PARTIAL):
            raise ProviderAccessBlocked(health.blocked_reason or health.detail)
        allowed = {c.name for c in self.capabilities().capabilities
                   if c.supported and c.permitted and c.documented and c.zero_cost}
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
        posts = self.get_posts(username, limit=limit)
        subject = posts.posts[0].post_id if posts.posts else None
        supported: list[InteractionType] = []
        try:
            if subject and CapabilityName.INTERACTIONS in allowed:
                supported = self.get_supported_interactions(subject)
        except ProviderError:
            supported = []
        return ProviderCollection(
            provider=self.provider_id,
            account=profile.account,
            organizations=profile.organizations,
            posts=posts.posts,
            profile_raw=profile.raw,
            posts_raw=posts.raw,
            next_cursor=posts.next_cursor,
            partial=posts.partial or bool(posts.next_cursor and len(posts.posts) < limit),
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
