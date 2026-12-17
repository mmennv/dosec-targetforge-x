"""Normalization and evidence-backed interaction derivation.

Only explicit, observable references from collected records become graph
relationships. Declared affiliations and verified affiliations are kept distinct
from observed interactions; no inferred friendship or hidden relationship is
created.
"""

from __future__ import annotations

import hashlib
import re
from datetime import datetime
from typing import Iterable, Optional
from urllib.parse import urlparse

from ..models import (
    Account,
    Interaction,
    InteractionType,
    Organization,
    Post,
    VerificationStatus,
)
from .identity import normalize_target_username

RT_PREFIX_RE = re.compile(r"^\s*RT\s+@(?P<handle>[A-Za-z0-9_]{1,15})\s*:", re.IGNORECASE | re.ASCII)
USERNAME_RE = re.compile(r"^[A-Za-z0-9_]{1,15}$")


def validate_username(username: str) -> str:
    """Validate an X handle or normalize a public profile URL to its handle."""

    return normalize_target_username(username)


def validate_limit(limit: int) -> int:
    if not isinstance(limit, int) or isinstance(limit, bool) or limit < 1 or limit > 100:
        raise ValueError("limit must be an integer between 1 and 100")
    return limit


def normalize_domain(value: str) -> Optional[str]:
    raw = (value or "").strip().lower()
    if not raw:
        return None
    if "://" not in raw:
        raw = "https://" + raw
    try:
        parsed = urlparse(raw)
        if parsed.scheme not in {"http", "https"} or parsed.username is not None:
            return None
        host = (parsed.hostname or "").lower().rstrip(".")
    except ValueError:
        return None
    if host.startswith("www."):
        host = host[4:]
    if not host or "." not in host:
        return None
    return host


def extract_domains(urls: Iterable[str]) -> list[str]:
    domains: list[str] = []
    for url in urls:
        domain = normalize_domain(url)
        if domain and domain not in domains:
            domains.append(domain)
    return domains


def unique_strings(values: Iterable[Optional[str]]) -> list[str]:
    result: list[str] = []
    for value in values:
        if value and value not in result:
            result.append(value)
    return result


def matches_profile_author(account: Account, post: Post) -> bool:
    """Require a shared outer-author identifier and no contradictory identifier."""
    has_id = bool(account.account_id and post.author_account_id)
    has_handle = bool(account.username and post.author_username)
    if has_id and post.author_account_id != account.account_id:
        return False
    if has_handle and post.author_username.casefold() != account.username.casefold():
        return False
    return has_id or has_handle


def enrich_post(post: Post) -> Post:
    urls = unique_strings(post.urls)
    domains = unique_strings([*post.domains, *extract_domains(urls)])
    hashtags = unique_strings([h.lstrip("#") for h in post.hashtags])
    return post.model_copy(update={"urls": urls, "domains": domains, "hashtags": hashtags})


# ---------------------------------------------------------------------------
# Stable entity IDs used by the graph and by interaction rows
# ---------------------------------------------------------------------------
def slugify(value: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "_", value.casefold()).strip("_")
    return slug[:48] or hashlib.sha1(value.encode("utf-8")).hexdigest()[:12]


def organization_id_for(name: str) -> str:
    return f"org_{slugify(name)}"


def account_node_id(account_id: Optional[str] = None, username: Optional[str] = None) -> Optional[str]:
    if account_id:
        return f"account:x:{account_id}"
    if username:
        return f"account:x:{username.casefold()}"
    return None


def post_node_id(post_id: str) -> str:
    return f"post:x:{post_id}"


def media_node_id(media_key: str) -> str:
    return f"media:x:{media_key}"


def domain_node_id(domain: str) -> str:
    return f"domain:{normalize_domain(domain) or domain.casefold()}"


def url_node_id(url: str) -> str:
    return "url:" + hashlib.sha1(url.encode("utf-8")).hexdigest()[:16]


def organization_node_id(organization_id: str) -> str:
    return f"organization:{organization_id}"


def entity_type_of(entity_id: str) -> str:
    """Map an internal entity ID prefix to one of the required node types."""

    prefix = entity_id.split(":", 1)[0].casefold()
    return {
        "account": "account",
        "post": "post",
        "organization": "organization",
        "domain": "domain",
        "url": "url",
        "media": "media",
    }.get(prefix, "unknown")


def interaction_id_for(
    source_entity: str,
    target_entity: str,
    relationship_type: InteractionType,
    source_post_id: Optional[str],
    target_post_id: Optional[str],
) -> str:
    seed = "|".join(
        [
            source_entity,
            target_entity,
            relationship_type.value,
            source_post_id or "",
            target_post_id or "",
        ]
    )
    return "ix_" + hashlib.sha1(seed.encode("utf-8")).hexdigest()[:16]


# ---------------------------------------------------------------------------
# Organizations materialized only from explicit affiliations
# ---------------------------------------------------------------------------
def materialize_organizations(accounts: Iterable[Account]) -> list[Organization]:
    merged: dict[str, Organization] = {}
    for account in accounts:
        account_node = account_node_id(account.account_id, account.username)
        for affiliation in account.affiliations:
            org_id = affiliation.organization_id or organization_id_for(affiliation.organization_name)
            org_node_account_id = account_node
            existing = merged.get(org_id)
            if existing is None:
                existing = Organization(
                    organization_id=org_id,
                    name=affiliation.organization_name,
                    domains=unique_strings([normalize_domain(affiliation.domain or "")]),
                    account_ids=unique_strings([org_node_account_id]),
                    evidence_ids=unique_strings(affiliation.evidence_ids),
                    verification_status=affiliation.verification_status,
                    source_urls=unique_strings([affiliation.source_url]),
                )
                merged[org_id] = existing
            else:
                statuses = {existing.verification_status, affiliation.verification_status}
                if VerificationStatus.VERIFIED in statuses:
                    new_status = VerificationStatus.VERIFIED
                elif VerificationStatus.DECLARED in statuses:
                    new_status = VerificationStatus.DECLARED
                else:
                    new_status = affiliation.verification_status
                merged[org_id] = existing.model_copy(
                    update={
                        "domains": unique_strings(
                            [*existing.domains, normalize_domain(affiliation.domain or "")]
                        ),
                        "account_ids": unique_strings(
                            [*existing.account_ids, org_node_account_id]
                        ),
                        "evidence_ids": unique_strings(
                            [*existing.evidence_ids, *affiliation.evidence_ids]
                        ),
                        "verification_status": new_status,
                        "source_urls": unique_strings(
                            [*existing.source_urls, affiliation.source_url]
                        ),
                    }
                )
    return list(merged.values())


# ---------------------------------------------------------------------------
# Interaction derivation
# ---------------------------------------------------------------------------
def derive_interactions(
    accounts: Iterable[Account],
    posts: Iterable[Post],
    extra_interactions: Iterable[Interaction] = (),
) -> list[Interaction]:
    accounts = list(accounts)
    posts = [enrich_post(post) for post in posts]

    by_username: dict[str, str] = {}
    by_account_id: dict[str, str] = {}
    for account in accounts:
        node = account_node_id(account.account_id, account.username)
        if account.username:
            by_username[account.username.casefold()] = node or ""
        if account.account_id:
            by_account_id[account.account_id] = node or ""

    interactions: dict[str, Interaction] = {}

    def add(
        source: Optional[str],
        target: Optional[str],
        relationship: InteractionType,
        *,
        evidence_ids: Iterable[Optional[str]],
        source_urls: Iterable[Optional[str]],
        source_post_id: Optional[str] = None,
        target_post_id: Optional[str] = None,
        verification_status: VerificationStatus = VerificationStatus.OBSERVED,
        source_published_at: Optional[datetime] = None,
        retrieved_at: Optional[datetime] = None,
        analyst_verified_at: Optional[datetime] = None,
    ) -> None:
        clean_evidence = unique_strings(evidence_ids)
        clean_urls = unique_strings(source_urls)
        # An edge is only kept when it has evidence AND an original source URL.
        if not source or not target or not clean_evidence or not clean_urls:
            return
        interaction_id = interaction_id_for(
            source, target, relationship, source_post_id, target_post_id
        )
        interactions[interaction_id] = Interaction(
            interaction_id=interaction_id,
            source_entity=source,
            target_entity=target,
            relationship_type=relationship,
            source_post_id=source_post_id,
            target_post_id=target_post_id,
            evidence_ids=clean_evidence,
            source_urls=clean_urls,
            verification_status=verification_status,
            source_published_at=source_published_at,
            # A direct action in a published post shares its event time.
            # Attribution of a domain, media or affiliation has no separate event.
            observed_at=source_published_at if relationship in {
                InteractionType.AUTHORED, InteractionType.MENTIONS, InteractionType.REPLIES_TO,
                InteractionType.REPOSTS, InteractionType.QUOTES,
            } else None,
            retrieved_at=retrieved_at,
            analyst_verified_at=analyst_verified_at,
        )

    def mention_target(mention) -> str | None:
        if mention.user_id:
            return by_account_id.get(mention.user_id) or account_node_id(mention.user_id, None)
        if mention.username:
            return by_username.get(mention.username.casefold()) or account_node_id(None, mention.username)
        return None

    # A biography mention has no known event time or affiliation semantics.
    for account in accounts:
        account_node = account_node_id(account.account_id, account.username)
        for mention in account.profile_entities.bio_mentions:
            add(account_node, mention_target(mention), InteractionType.MENTIONS,
                evidence_ids=[account.evidence_id], source_urls=[account.source_url],
                retrieved_at=account.collected_at)
        for affiliation in account.affiliations:
            if affiliation.verification_status not in (
                VerificationStatus.DECLARED,
                VerificationStatus.VERIFIED,
            ):
                continue
            org_id = affiliation.organization_id or organization_id_for(affiliation.organization_name)
            relationship = (
                InteractionType.VERIFIED_AFFILIATION
                if affiliation.verification_status == VerificationStatus.VERIFIED
                else InteractionType.DECLARED_ORGANIZATION
            )
            add(
                account_node,
                organization_node_id(org_id),
                relationship,
                evidence_ids=[*affiliation.evidence_ids, account.evidence_id],
                source_urls=[affiliation.source_url, account.source_url],
                verification_status=affiliation.verification_status,
                # An affiliation declaration is part of the profile observation.
                # We do not know when the affiliation itself was published, so
                # source_published_at stays None; retrieval time is kept separate.
                source_published_at=None,
                retrieved_at=account.collected_at,
            )

    # Observable post interactions.
    for post in posts:
        pnode = post_node_id(post.post_id)
        evidence = [post.evidence_id]
        source_urls = [post.source_url or post.canonical_url]
        # Source publication time is post.created_at only when the source
        # actually returned it. Retrieval time is never substituted for an
        # unknown event time.
        source_published_at = post.created_at
        retrieved_at = post.collected_at
        if not post.evidence_id:
            continue

        author_node: Optional[str] = None
        if post.author_account_id:
            author_node = by_account_id.get(post.author_account_id) or account_node_id(
                post.author_account_id, None
            )
        elif post.author_username:
            author_node = by_username.get(post.author_username.casefold()) or account_node_id(
                None, post.author_username
            )
        add(
            author_node,
            pnode,
            InteractionType.AUTHORED,
            evidence_ids=evidence,
            source_urls=source_urls,
            source_post_id=post.post_id,
            source_published_at=source_published_at,
            retrieved_at=retrieved_at,
        )

        for mention in post.mentions:
            add(
                pnode,
                mention_target(mention),
                InteractionType.MENTIONS,
                evidence_ids=evidence,
                source_urls=source_urls,
                source_post_id=post.post_id,
                source_published_at=source_published_at,
                retrieved_at=retrieved_at,
            )

        if post.in_reply_to_post_id:
            add(
                pnode,
                post_node_id(post.in_reply_to_post_id),
                InteractionType.REPLIES_TO,
                evidence_ids=evidence,
                source_urls=source_urls,
                source_post_id=post.post_id,
                target_post_id=post.in_reply_to_post_id,
                source_published_at=source_published_at,
                retrieved_at=retrieved_at,
            )
        if post.quoted_post_id:
            add(
                pnode,
                post_node_id(post.quoted_post_id),
                InteractionType.QUOTES,
                evidence_ids=evidence,
                source_urls=source_urls,
                source_post_id=post.post_id,
                target_post_id=post.quoted_post_id,
                source_published_at=source_published_at,
                retrieved_at=retrieved_at,
            )
        if post.reposted_post_id:
            add(
                pnode,
                post_node_id(post.reposted_post_id),
                InteractionType.REPOSTS,
                evidence_ids=evidence,
                source_urls=source_urls,
                source_post_id=post.post_id,
                target_post_id=post.reposted_post_id,
                source_published_at=source_published_at,
                retrieved_at=retrieved_at,
            )

        for url in post.urls:
            add(
                pnode,
                url_node_id(url),
                InteractionType.LINKS_TO,
                evidence_ids=evidence,
                source_urls=source_urls,
                source_post_id=post.post_id,
                source_published_at=source_published_at,
                retrieved_at=retrieved_at,
            )
        for domain in post.domains:
            add(
                pnode,
                domain_node_id(domain),
                InteractionType.LINKS_TO,
                evidence_ids=evidence,
                source_urls=source_urls,
                source_post_id=post.post_id,
                source_published_at=source_published_at,
                retrieved_at=retrieved_at,
            )
        for media in post.media:
            add(
                pnode,
                media_node_id(media.media_key),
                InteractionType.HAS_MEDIA,
                evidence_ids=evidence,
                source_urls=source_urls,
                source_post_id=post.post_id,
                source_published_at=source_published_at,
                retrieved_at=retrieved_at,
            )

    for extra in extra_interactions:
        if not extra.evidence_ids or not extra.source_urls:
            continue
        interactions[extra.interaction_id] = extra

    return sorted(interactions.values(), key=lambda item: item.interaction_id)
