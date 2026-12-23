"""Versioned data models for the X OSINT pipeline.

The models deliberately use optional fields and ``missing_fields`` lists so a
provider never has to invent absent data. Evidence IDs are attached by the
collection service after raw provider responses have been hashed and stored.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, computed_field, model_validator


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


class TFModel(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        populate_by_name=True,
        arbitrary_types_allowed=True,
        validate_assignment=True,
    )


class ProviderStatus(str, Enum):
    AVAILABLE = "AVAILABLE"
    PARTIAL = "PARTIAL"
    BLOCKED = "BLOCKED"
    UNAVAILABLE = "UNAVAILABLE"


class InvestigationStatus(str, Enum):
    CREATED = "CREATED"
    RUNNING = "RUNNING"
    IMPORTED = "IMPORTED"
    FULL_LIVE_SUCCESS = "FULL_LIVE_SUCCESS"
    PARTIAL_LIVE_SUCCESS = "PARTIAL_LIVE_SUCCESS"
    BLOCKED = "BLOCKED"
    FAILED = "FAILED"


class CollectionStatus(str, Enum):
    IMPORTED = "IMPORTED"
    FULL_LIVE_SUCCESS = "FULL_LIVE_SUCCESS"
    PARTIAL_LIVE_SUCCESS = "PARTIAL_LIVE_SUCCESS"
    BLOCKED = "BLOCKED"
    FAILED = "FAILED"
    RUNNING = "RUNNING"


class VerificationStatus(str, Enum):
    OBSERVED = "OBSERVED"
    DECLARED = "DECLARED"
    VERIFIED = "VERIFIED"
    UNVERIFIED = "UNVERIFIED"


class FindingClassification(str, Enum):
    OBSERVATION = "OBSERVATION"
    POTENTIAL_EXPOSURE = "POTENTIAL_EXPOSURE"
    CONFIRMED_FINDING = "CONFIRMED_FINDING"


class EntityType(str, Enum):
    ACCOUNT = "account"
    POST = "post"
    ORGANIZATION = "organization"
    DOMAIN = "domain"
    URL = "url"
    MEDIA = "media"


class InteractionType(str, Enum):
    AUTHORED = "authored"
    MENTIONS = "mentions"
    MENTIONED_IN_REPOSTED_CONTENT = "mentioned_in_reposted_content"
    REPLIES_TO = "replies_to"
    QUOTES = "quotes"
    REPOSTS = "reposts"
    LINKS_TO = "links_to"
    DECLARED_ORGANIZATION = "declared_organization"
    VERIFIED_AFFILIATION = "verified_affiliation"
    HAS_MEDIA = "has_media"


class CapabilityName(str, Enum):
    PROFILE = "profile"
    POSTS = "posts"
    POST_LOOKUP = "post_lookup"
    INTERACTIONS = "interactions"
    MEDIA = "media"
    PUBLIC_METRICS = "public_metrics"
    REPLIES = "replies"
    SEARCH = "search"


class Mention(TFModel):
    user_id: Optional[str] = None
    username: Optional[str] = None


class Affiliation(TFModel):
    """An organization affiliation explicitly stated or verified by the source."""

    organization_id: Optional[str] = None
    organization_name: str
    domain: Optional[str] = None
    verification_status: VerificationStatus = VerificationStatus.DECLARED
    evidence_ids: list[str] = Field(default_factory=list)
    source_url: Optional[str] = None


class ProfileEntities(TFModel):
    bio_mentions: list[Mention] = Field(default_factory=list)
    bio_hashtags: list[str] = Field(default_factory=list)
    bio_links: list[dict[str, str]] = Field(default_factory=list)
    website_links: list[dict[str, str]] = Field(default_factory=list)


class PostReference(TFModel):
    """A reference from the collected post or one explicitly embedded parent."""

    via_post_id: str | None = None
    kind: Literal["reply", "quote", "repost"]
    post_id: str | None = None
    author_account_id: str | None = None
    author_username: str | None = None
    published_at: datetime | None = None


class Media(TFModel):
    duration_millis: int | None = Field(default=None, ge=0)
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
    source_url: Optional[str] = None
    evidence_id: Optional[str] = None


class Account(TFModel):
    platform: Literal["x"] = "x"
    account_id: Optional[str] = None
    username: Optional[str] = None
    display_name: Optional[str] = None
    bio: Optional[str] = None
    website: Optional[str] = None
    location: Optional[str] = None
    organization_references: list[str] = Field(default_factory=list)
    affiliations: list[Affiliation] = Field(default_factory=list)
    metrics: dict[str, int] = Field(default_factory=dict)
    verified: Optional[bool] = None
    verification_type: Optional[str] = None
    profile_image_url: Optional[str] = None
    banner_url: Optional[str] = None
    blue_verified: Optional[bool] = None
    protected: Optional[bool] = None
    identity_verified: Optional[bool] = None
    pinned_post_ids: list[str] = Field(default_factory=list)
    bio_urls: list[str] = Field(default_factory=list)
    profile_entities: ProfileEntities = Field(default_factory=ProfileEntities)
    created_at: Optional[datetime] = None
    source_url: Optional[str] = None
    collected_at: datetime = Field(default_factory=utc_now)
    provider: str
    evidence_id: Optional[str] = None
    missing_fields: list[str] = Field(default_factory=list)


def _timestamp_aliases(data: Any, aliases: dict[str, str]) -> Any:
    """Accept v1 and explicit timestamps, including round trips of both names."""
    if not isinstance(data, dict):
        return data
    result = dict(data)
    for explicit, legacy in aliases.items():
        if explicit in result:
            value = result.pop(explicit)
            if legacy in result and result[legacy] != value:
                raise ValueError(f"Conflicting values for {explicit} and {legacy}")
            result[legacy] = value
    return result


class Post(TFModel):
    @model_validator(mode="before")
    @classmethod
    def timestamp_names(cls, data: Any) -> Any:
        return _timestamp_aliases(data, {"published_at": "created_at", "retrieved_at": "collected_at"})

    @computed_field
    @property
    def published_at(self) -> Optional[datetime]:
        return self.created_at

    @computed_field
    @property
    def retrieved_at(self) -> datetime:
        return self.collected_at

    post_id: str
    canonical_url: Optional[str] = None
    author_account_id: Optional[str] = None
    author_username: Optional[str] = None
    text: Optional[str] = None
    text_source: Literal["note_tweet", "extended_tweet", "full_text", "text"] | None = None
    references: list[PostReference] = Field(default_factory=list)
    created_at: Optional[datetime] = None
    collected_at: datetime = Field(default_factory=utc_now)
    provider: str
    lang: Optional[str] = None
    conversation_id: Optional[str] = None
    hashtags: list[str] = Field(default_factory=list)
    urls: list[str] = Field(default_factory=list)
    domains: list[str] = Field(default_factory=list)
    mentions: list[Mention] = Field(default_factory=list)
    media: list[Media] = Field(default_factory=list)
    metrics: dict[str, int] = Field(default_factory=dict)
    in_reply_to_post_id: Optional[str] = None
    quoted_post_id: Optional[str] = None
    reposted_post_id: Optional[str] = None
    possibly_sensitive: Optional[bool] = None
    is_quote: Optional[bool] = None
    is_retweet: Optional[bool] = None
    source_url: Optional[str] = None
    evidence_id: Optional[str] = None
    missing_fields: list[str] = Field(default_factory=list)


class Organization(TFModel):
    organization_id: str
    name: str
    domains: list[str] = Field(default_factory=list)
    account_ids: list[str] = Field(default_factory=list)
    evidence_ids: list[str] = Field(default_factory=list)
    verification_status: VerificationStatus = VerificationStatus.DECLARED
    source_urls: list[str] = Field(default_factory=list)


class Interaction(TFModel):
    interaction_id: str
    source_entity: str
    target_entity: str
    relationship_type: InteractionType
    source_post_id: Optional[str] = None
    target_post_id: Optional[str] = None
    evidence_ids: list[str] = Field(default_factory=list)
    source_urls: list[str] = Field(default_factory=list)
    verification_status: VerificationStatus = VerificationStatus.OBSERVED
    # These timestamps are deliberately separate. ``source_published_at`` is the
    # event/publication time when the source exposes one; ``retrieved_at`` is
    # when TargetForge fetched the source; ``analyst_verified_at`` is set only
    # by an explicit analyst review action. Retrieval time is never substituted
    # for an unknown event time.
    source_published_at: Optional[datetime] = None
    retrieved_at: Optional[datetime] = None
    analyst_verified_at: Optional[datetime] = None
    observed_at: Optional[datetime] = None

    @model_validator(mode="before")
    @classmethod
    def timestamp_names(cls, data: Any) -> Any:
        return _timestamp_aliases(data, {"published_at": "source_published_at", "verified_at": "analyst_verified_at"})

    @computed_field
    @property
    def published_at(self) -> Optional[datetime]:
        return self.source_published_at

    @computed_field
    @property
    def verified_at(self) -> Optional[datetime]:
        return self.analyst_verified_at

    def support_ref(self) -> str:
        """Bind the exact assertion, including event time, independently of retrieval."""
        data = self.model_dump(mode="json", include={
            "interaction_id", "source_entity", "target_entity", "relationship_type",
            "source_post_id", "target_post_id", "source_published_at", "observed_at",
            "verification_status",
        })
        return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()

    def supported_by(self, investigation_id: str, evidence: dict[str, EvidenceRecord]) -> bool:
        """An edge belongs to one run, with retrieval time from its first supporting page."""
        signature = self.support_ref()
        first = None
        urls: set[str] = set()
        bound = True
        for ref in self.evidence_ids:
            record = evidence.get(ref)
            if (not record or record.evidence_id != ref or record.investigation_id != investigation_id
                    or not record.page or signature not in record.page.edge_refs):
                return False
            if (self.source_entity not in record.entity_refs or self.target_entity not in record.entity_refs
                    or (self.source_post_id and self.source_post_id not in record.page.post_ids)):
                return False
            # Older pages bound the assertion alone. New captures also bind its URLs.
            sources = record.request_metadata.get("edge_sources_v1")
            if sources is None:
                bound = False
            else:
                links = sources.get(signature) if isinstance(sources, dict) else None
                if not isinstance(links, list) or not links or not all(isinstance(s, str) and s for s in links):
                    return False
                urls.update(links)
            if first is not None and record.page.run_id != first.page.run_id:
                return False
            if first is None or record.page.index < first.page.index:
                first = record
        return (first is not None and first.retrieved_at == self.retrieved_at
                and (not bound or urls == set(self.source_urls)))


class PageTrace(TFModel):
    """Ordinal zero is the profile. Cursor fingerprints are never replay tokens."""

    run_id: str = Field(min_length=1)
    index: int = Field(ge=0)
    dataset: Optional[str] = None
    cursor_in_sha256: Optional[str] = None
    cursor_out_sha256: Optional[str] = None
    source_cursor_sha256: Optional[str] = None
    stop_reason: Optional[str] = None
    error_code: Optional[str] = None
    available_count: int | None = Field(default=None, ge=0)
    post_ids: list[str] = Field(default_factory=list)
    edge_refs: list[str] = Field(default_factory=list)

    @property
    def page_id(self) -> str:
        return f"{self.run_id}:{self.index}"


class EvidenceRecord(TFModel):
    page: Optional[PageTrace] = None
    representation: Literal["legacy_unknown", "original_bytes", "parsed_serialization"] = "legacy_unknown"
    serialization: Optional[str] = None
    metadata_sha256: Optional[str] = None
    evidence_id: str
    investigation_id: str
    provider: str
    source_url: str
    endpoint: str
    retrieved_at: datetime
    http_status: Optional[int] = None
    content_type: Optional[str] = None
    content_sha256: str
    byte_size: int
    stored_path: str
    entity_refs: list[str] = Field(default_factory=list)
    missing_fields: list[str] = Field(default_factory=list)
    verification_status: VerificationStatus = VerificationStatus.OBSERVED
    request_metadata: dict[str, Any] = Field(default_factory=dict)
    notes: list[str] = Field(default_factory=list)


class Finding(TFModel):
    finding_id: str
    investigation_id: str
    classification: FindingClassification
    title: str
    description: str
    evidence_ids: list[str] = Field(default_factory=list)
    source_urls: list[str] = Field(default_factory=list)
    analyst_review_required: bool = True
    recommendation: Optional[str] = None
    limitations: list[str] = Field(default_factory=list)
    created_at: datetime = Field(default_factory=utc_now)
    verified_at: Optional[datetime] = None


class Investigation(TFModel):
    investigation_id: str = Field(default_factory=lambda: new_id("inv"))
    target_username: str
    target_url: Optional[str] = None
    requested_limit: int = Field(default=10, ge=1, le=100)
    dataset_limits: dict[str, int] = Field(default_factory=dict)
    scope: Optional[str] = None
    status: InvestigationStatus = InvestigationStatus.CREATED
    provider: Optional[str] = None
    created_at: datetime = Field(default_factory=utc_now)
    completed_at: Optional[datetime] = None
    notes: list[str] = Field(default_factory=list)


class CollectionRun(TFModel):
    run_id: str = Field(default_factory=lambda: new_id("run"))
    investigation_id: str
    provider: Optional[str] = None
    status: CollectionStatus = CollectionStatus.RUNNING
    error_code: Optional[str] = None
    error_message: Optional[str] = None
    started_at: datetime = Field(default_factory=utc_now)
    finished_at: Optional[datetime] = None
    requested_limit: int = 10
    accounts_collected: int = 0
    posts_collected: int = 0
    interactions_collected: int = 0
    evidence_collected: int = 0
    datasets: list[dict[str, Any]] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)


class ProviderCapability(TFModel):
    name: CapabilityName
    supported: bool
    permitted: bool
    documented: bool
    zero_cost: bool
    reason: str


class ProviderCapabilityReport(TFModel):
    provider_id: str
    display_name: str
    status: ProviderStatus
    source_kind: str
    capabilities: list[ProviderCapability] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)
    checked_at: datetime = Field(default_factory=utc_now)


class ProviderHealth(TFModel):
    provider_id: str
    status: ProviderStatus
    checked_at: datetime = Field(default_factory=utc_now)
    detail: str
    blocked_reason: Optional[str] = None
