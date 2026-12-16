"""Test-only in-memory provider used solely to validate software behaviour.

This is NOT a live source and is never registered by the production
``build_default_router``. All URLs use the reserved ``.invalid`` TLD so the
data cannot be mistaken for genuine X evidence.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from typing import Optional

from targetforge_x.models import (
    Account,
    Affiliation,
    CapabilityName,
    InteractionType,
    Media,
    Mention,
    Organization,
    Post,
    ProviderCapabilityReport,
    ProviderHealth,
    ProviderStatus,
    VerificationStatus,
)
from targetforge_x.providers.base import (
    NormalizedBundle,
    PostFetch,
    PostsFetch,
    ProfileFetch,
    ProviderError,
    ProviderNotSupported,
    Provenance,
    RawResponse,
    XProvider,
    capability,
)

FIXED_TIME = datetime(2026, 1, 15, 12, 0, 0, tzinfo=timezone.utc)


def _post_dict(post: Post) -> dict:
    return post.model_dump(mode="json")


class FixtureProvider(XProvider):
    provider_id = "fixture-test-only"
    display_name = "Test-only fixture provider (NOT LIVE)"

    def __init__(self, *, include_posts: bool = True, include_profile: bool = True) -> None:
        self.include_posts = include_posts
        self.include_profile = include_profile
        self.raw_profile = RawResponse(
            source_url="https://fixture.invalid/example_org/profile",
            endpoint="/test/profile",
            body=json.dumps({"fixture": "test-only", "kind": "profile", "username": "example_org"}).encode(),
            fetched_at=FIXED_TIME,
            request_metadata={"note": "unit-test fixture, not live data"},
        )
        self.raw_posts = RawResponse(
            source_url="https://fixture.invalid/example_org/posts",
            endpoint="/test/posts",
            body=json.dumps({"fixture": "test-only", "kind": "posts", "count": 4}).encode(),
            fetched_at=FIXED_TIME,
            request_metadata={"note": "unit-test fixture, not live data"},
        )

    def account(self) -> Account:
        return Account(
            account_id="1001",
            username="example_org",
            display_name="Example Org",
            bio="Public bio for @partner_user #OSINT",
            website="https://example.org",
            location="Cairo, Egypt",
            organization_references=["Example Org", "Partner Lab"],
            affiliations=[
                Affiliation(
                    organization_id="org_example_org",
                    organization_name="Example Org",
                    domain="example.org",
                    verification_status=VerificationStatus.VERIFIED,
                ),
                Affiliation(
                    organization_id="org_partner_lab",
                    organization_name="Partner Lab",
                    domain="partner.example",
                    verification_status=VerificationStatus.DECLARED,
                ),
                Affiliation(
                    organization_id="org_unverified",
                    organization_name="Unverified Group",
                    verification_status=VerificationStatus.UNVERIFIED,
                ),
            ],
            metrics={"followers_count": 1500, "following_count": 120, "post_count": 42},
            verified=True,
            verification_type="Business",
            profile_image_url="https://fixture.invalid/media/avatar.jpg",
            banner_url="https://fixture.invalid/media/banner.jpg",
            blue_verified=True,
            protected=False,
            identity_verified=True,
            pinned_post_ids=["9001"],
            bio_urls=["https://fixture.invalid/about"],
            created_at=datetime(2020, 5, 1, 9, 30, tzinfo=timezone.utc),
            source_url="https://x.com/example_org",
            provider=self.provider_id,
            missing_fields=["location_confidence"],
        )

    def posts(self) -> list[Post]:
        return [
            Post(
                post_id="9001",
                canonical_url="https://x.com/example_org/status/9001",
                author_account_id="1001",
                author_username="example_org",
                text="Hello @partner_user #OSINT https://example.org/report",
                created_at=datetime(2026, 1, 15, 10, 0, tzinfo=timezone.utc),
                lang="en",
                conversation_id="9001",
                hashtags=["OSINT"],
                urls=["https://example.org/report"],
                mentions=[Mention(username="partner_user")],
                media=[
                    Media(
                        media_key="3_9001",
                        media_type="photo",
                        url="https://fixture.invalid/media/9001.jpg",
                        preview_url="https://fixture.invalid/media/9001-preview.jpg",
                        width=1200,
                        height=800,
                        alt_text="Test-only fixture image description",
                    )
                ],
                metrics={"like_count": 50, "reply_count": 5, "repost_count": 10, "quote_count": 2},
                source_url="https://x.com/example_org/status/9001",
                provider=self.provider_id,
            ),
            Post(
                post_id="9002",
                canonical_url="https://x.com/example_org/status/9002",
                author_account_id="1001",
                author_username="example_org",
                text="Reply about #security https://t.co/abc123",
                created_at=datetime(2026, 1, 15, 10, 30, tzinfo=timezone.utc),
                lang="en",
                hashtags=["security"],
                urls=["https://t.co/abc123"],
                mentions=[Mention(user_id="1002", username="partner_user")],
                metrics={"like_count": 8, "reply_count": 2},
                in_reply_to_post_id="8999",
                quoted_post_id="8998",
                source_url="https://x.com/example_org/status/9002",
                provider=self.provider_id,
                missing_fields=["bookmark_count"],
            ),
            Post(
                post_id="9003",
                canonical_url="https://x.com/example_org/status/9003",
                author_account_id="1001",
                author_username="example_org",
                text="Repost with external link https://external.example/page #security",
                created_at=datetime(2026, 1, 15, 11, 0, tzinfo=timezone.utc),
                hashtags=["security"],
                urls=["https://external.example/page"],
                media=[
                    Media(
                        media_key="7_9003",
                        media_type="video",
                        url="https://fixture.invalid/media/9003.mp4",
                        preview_url="https://fixture.invalid/media/9003-thumb.jpg",
                        variants=[{"content_type": "video/mp4", "url": "https://fixture.invalid/media/9003.mp4"}],
                    )
                ],
                metrics={"like_count": 20, "repost_count": 3},
                reposted_post_id="8997",
                source_url="https://x.com/example_org/status/9003",
                provider=self.provider_id,
            ),
            Post(
                post_id="9004",
                canonical_url="https://x.com/example_org/status/9004",
                author_account_id="1001",
                author_username="example_org",
                text="Final update mentioning @example_org",
                created_at=datetime(2026, 1, 15, 11, 30, tzinfo=timezone.utc),
                hashtags=["update"],
                mentions=[Mention(user_id="1001", username="example_org")],
                source_url="https://x.com/example_org/status/9004",
                provider=self.provider_id,
                missing_fields=["lang"],
            ),
        ]

    def capabilities(self) -> ProviderCapabilityReport:
        caps = [
            capability(
                name,
                supported=True,
                permitted=True,
                documented=True,
                zero_cost=True,
                reason="Test-only fixture capability for software validation; NOT a live source.",
            )
            for name in CapabilityName
        ]
        return ProviderCapabilityReport(
            provider_id=self.provider_id,
            display_name=self.display_name,
            status=ProviderStatus.AVAILABLE,
            source_kind="test_fixture_only",
            capabilities=caps,
            notes=["Registered only inside pytest; never included in the production router."],
            limitations=["Test-only fixture; not live X data and never used for demonstrations."],
            checked_at=FIXED_TIME,
        )

    def health(self) -> ProviderHealth:
        return ProviderHealth(
            provider_id=self.provider_id,
            status=ProviderStatus.AVAILABLE,
            checked_at=FIXED_TIME,
            detail="Test-only fixture provider available for software tests.",
        )

    def get_profile(self, username: str) -> ProfileFetch:
        if not self.include_profile or username.casefold() != "example_org":
            raise ProviderNotSupported("Fixture provider only contains example_org")
        return ProfileFetch(raw=self.raw_profile, account=self.account(), organizations=[])

    def get_posts(self, username: str, limit: int = 10, cursor: Optional[str] = None) -> PostsFetch:
        if not self.include_posts:
            return PostsFetch(raw=self.raw_posts, posts=[], next_cursor=None)
        return PostsFetch(raw=self.raw_posts, posts=self.posts()[:limit], next_cursor=None)

    def get_post(self, post_id: str) -> PostFetch:
        for post in self.posts():
            if post.post_id == post_id:
                return PostFetch(raw=self.raw_posts, post=post)
        raise ProviderNotSupported(f"No fixture post {post_id}")

    def get_supported_interactions(self, post_id: str) -> list[InteractionType]:
        return [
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

    def normalize(self, raw: RawResponse) -> NormalizedBundle:
        try:
            payload = json.loads(raw.body)
        except Exception as exc:
            raise ProviderError(f"Invalid fixture JSON: {exc}") from exc
        if payload.get("kind") == "profile":
            orgs = [
                Organization(
                    organization_id="org_example_org",
                    name="Example Org",
                    domains=["example.org"],
                    account_ids=["account:x:1001"],
                    evidence_ids=[],
                    verification_status=VerificationStatus.VERIFIED,
                    source_urls=[raw.source_url],
                )
            ]
            return NormalizedBundle(
                provider=self.provider_id,
                accounts=[self.account()],
                organizations=orgs,
                limitations=["Test-only fixture normalization."],
            )
        return NormalizedBundle(provider=self.provider_id, posts=self.posts())

    def provenance(self, raw: RawResponse) -> Provenance:
        return Provenance(
            provider=self.provider_id,
            source_url=raw.source_url,
            endpoint=raw.endpoint,
            fetched_at=raw.fetched_at,
            http_status=raw.http_status,
            content_type=raw.content_type,
            content_sha256=hashlib.sha256(raw.body).hexdigest(),
            notes=["Test-only fixture provenance; not live evidence."],
        )


class ProfileOnlyProvider(FixtureProvider):
    provider_id = "fixture-profile-only"
    display_name = "Test-only profile-only provider (NOT LIVE)"

    def __init__(self) -> None:
        super().__init__(include_posts=False, include_profile=True)

    def capabilities(self) -> ProviderCapabilityReport:
        report = super().capabilities()
        caps = []
        for cap in report.capabilities:
            if cap.name == CapabilityName.POSTS:
                caps.append(cap.model_copy(update={"supported": False, "reason": "Fixture has no posts."}))
            else:
                caps.append(cap)
        return report.model_copy(update={"provider_id": self.provider_id, "display_name": self.display_name, "capabilities": caps})


class FailingProvider(FixtureProvider):
    provider_id = "fixture-failing"
    display_name = "Test-only failing provider (NOT LIVE)"

    def __init__(self) -> None:
        super().__init__()
        self.calls = 0

    def get_profile(self, username: str) -> ProfileFetch:
        self.calls += 1
        from targetforge_x.providers.base import ProviderUpstreamDown

        raise ProviderUpstreamDown("Simulated unavailable source for router test")
