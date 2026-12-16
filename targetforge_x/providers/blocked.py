"""Explicitly blocked built-in provider.

No free, permitted live X transport is available in this build. Instead of
scraping disallowed endpoints or using unauthenticated/private APIs, the
provider declares its full capability matrix as BLOCKED and refuses to collect.
"""

from __future__ import annotations

from typing import ClassVar, Optional

from ..models import (
    CapabilityName,
    InteractionType,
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
    ProviderAccessBlocked,
    Provenance,
    RawResponse,
    XProvider,
    capability,
)

BLOCKED_REASON = (
    "LIVE USERNAME COLLECTION: BLOCKED — no permitted zero-cost live X source is available. "
    "The official X API v2 is documented but pay-per-use (not zero-cost and not configured). "
    "The public embed timeline (syndication.twitter.com) is disallowed by robots.txt (Disallow: /) "
    "and is not a documented public API; publish.x.com/oembed is disallowed by robots.txt "
    "(Disallow: /oembed) and documented for embedding only. X's Terms of Service prohibit "
    "scraping/crawling without X's express written permission; no written permission or authorised "
    "data grant is configured. Unofficial transports (Nitter, FxTwitter, Twikit guest/internal "
    "GraphQL, Scweet cookie sessions, x-use browser automation and Selenium scrapers) are rejected."
)

REQUIRED_INTERACTIONS = [
    InteractionType.AUTHORED,
    InteractionType.MENTIONS,
    InteractionType.REPLIES_TO,
    InteractionType.QUOTES,
    InteractionType.REPOSTS,
    InteractionType.LINKS_TO,
    InteractionType.DECLARED_ORGANIZATION,
    InteractionType.VERIFIED_AFFILIATION,
    InteractionType.HAS_MEDIA,
]

_CAPABILITY_REASONS = {
    CapabilityName.PROFILE: (
        "No permitted zero-cost live X profile source. Official API is paid; public embed/syndication "
        "and oEmbed routes are disallowed for automated collection."
    ),
    CapabilityName.POSTS: (
        "No permitted zero-cost live X timeline source. Public embed timeline is disallowed by "
        "robots.txt and unofficial mirrors are not permitted."
    ),
    CapabilityName.POST_LOOKUP: (
        "No permitted zero-cost single-post lookup source. publish.x.com/oembed disallows automated "
        "access and the official API is paid."
    ),
    CapabilityName.INTERACTIONS: (
        "Interactions cannot be collected without a permitted post source; no provider is active, so "
        "no relationship evidence is fabricated."
    ),
    CapabilityName.MEDIA: (
        "Media metadata depends on a permitted post source; no provider is active."
    ),
    CapabilityName.PUBLIC_METRICS: (
        "Public engagement metrics depend on a permitted post source; no provider is active."
    ),
    CapabilityName.REPLIES: (
        "Replies require an authorised post/conversation source; no provider is active."
    ),
    CapabilityName.SEARCH: (
        "Search requires authorised X API access or a permitted provider; no provider is active."
    ),
}


class BlockedXProvider(XProvider):
    """Capability-declaring provider used until a permitted source is approved."""

    provider_id: ClassVar[str] = "x-live-blocked"
    display_name: ClassVar[str] = "X Live Public Source (BLOCKED — no permitted zero-cost route)"

    def capabilities(self) -> ProviderCapabilityReport:
        caps = [
            capability(
                name,
                supported=False,
                permitted=False,
                documented=name in {
                    CapabilityName.PROFILE,
                    CapabilityName.POSTS,
                    CapabilityName.POST_LOOKUP,
                    CapabilityName.INTERACTIONS,
                    CapabilityName.MEDIA,
                    CapabilityName.PUBLIC_METRICS,
                    CapabilityName.REPLIES,
                    CapabilityName.SEARCH,
                },
                zero_cost=False,
                reason=_CAPABILITY_REASONS[name],
            )
            for name in CapabilityName
        ]
        return ProviderCapabilityReport(
            provider_id=self.provider_id,
            display_name=self.display_name,
            status=ProviderStatus.BLOCKED,
            source_kind="none",
            capabilities=caps,
            notes=[
                "No data is collected, stored, analysed or exported by this provider.",
                "A future provider must declare supported=True and permitted=True only after documented authorisation.",
            ],
            limitations=[BLOCKED_REASON],
            checked_at=utc_now(),
        )

    def health(self) -> ProviderHealth:
        return ProviderHealth(
            provider_id=self.provider_id,
            status=ProviderStatus.BLOCKED,
            checked_at=utc_now(),
            detail="LIVE USERNAME COLLECTION: BLOCKED — no permitted zero-cost X source is configured.",
            blocked_reason=BLOCKED_REASON,
        )

    def _blocked(self, operation: str):
        raise ProviderAccessBlocked(f"{operation} is blocked: {BLOCKED_REASON}")

    def get_profile(self, username: str) -> ProfileFetch:
        self._blocked("get_profile")

    def get_posts(self, username: str, limit: int = 10, cursor: Optional[str] = None) -> PostsFetch:
        self._blocked("get_posts")

    def get_post(self, post_id: str) -> PostFetch:
        self._blocked("get_post")

    def get_supported_interactions(self, post_id: str) -> list[InteractionType]:
        self._blocked("get_supported_interactions")

    def normalize(self, raw: RawResponse) -> NormalizedBundle:
        self._blocked("normalize")

    def provenance(self, raw: RawResponse) -> Provenance:
        self._blocked("provenance")
