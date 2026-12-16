"""Defensive organizational exposure observations.

Every generated item is evidence-linked and explicitly classified as
OBSERVATION, POTENTIAL_EXPOSURE or CONFIRMED_FINDING. There are no individual
vulnerability scores, phishing target rankings, or inferred private
relationships.
"""

from __future__ import annotations

import hashlib
from typing import Iterable

from ..models import (
    Account,
    Finding,
    FindingClassification,
    Organization,
    Post,
    VerificationStatus,
)


def _finding_id(investigation_id: str, rule: str, key: str) -> str:
    seed = f"{investigation_id}|{rule}|{key}".encode("utf-8")
    return "fnd_" + hashlib.sha1(seed).hexdigest()[:16]


def _unique(values: Iterable[str | None]) -> list[str]:
    result: list[str] = []
    for value in values:
        if value and value not in result:
            result.append(value)
    return result


def analyze_exposure(
    investigation_id: str,
    accounts: Iterable[Account],
    posts: Iterable[Post],
    organizations: Iterable[Organization],
) -> list[Finding]:
    accounts = list(accounts)
    posts = list(posts)
    organizations = list(organizations)
    findings: list[Finding] = []

    def add(
        rule: str,
        key: str,
        classification: FindingClassification,
        title: str,
        description: str,
        *,
        evidence_ids: Iterable[str | None],
        source_urls: Iterable[str | None],
        recommendation: str,
        limitations: list[str],
    ) -> None:
        clean_evidence = _unique(evidence_ids)
        clean_sources = _unique(source_urls)
        if not clean_evidence or not clean_sources:
            return
        findings.append(
            Finding(
                finding_id=_finding_id(investigation_id, rule, key),
                investigation_id=investigation_id,
                classification=classification,
                title=title,
                description=description,
                evidence_ids=clean_evidence,
                source_urls=clean_sources,
                analyst_review_required=True,
                recommendation=recommendation,
                limitations=limitations,
            )
        )

    org_domains = {domain.casefold() for org in organizations for domain in org.domains if domain}

    # 1) Explicit affiliations only. Verified and declared are kept distinct.
    for account in accounts:
        handle = f"@{account.username}" if account.username else (account.account_id or "unknown account")
        for affiliation in account.affiliations:
            evidence = _unique([*affiliation.evidence_ids, account.evidence_id])
            source_urls = [affiliation.source_url, account.source_url]
            if affiliation.verification_status == VerificationStatus.VERIFIED:
                add(
                    "verified_affiliation",
                    f"{handle}|{affiliation.organization_name}",
                    FindingClassification.OBSERVATION,
                    f"Source marks affiliation as verified: {handle} → {affiliation.organization_name}",
                    (
                        f"The collected source explicitly marks {handle}'s affiliation with "
                        f"{affiliation.organization_name} as VERIFIED. This reflects source-stated "
                        "public affiliation, not an inference about private relationships."
                    ),
                    evidence_ids=evidence,
                    source_urls=source_urls,
                    recommendation=(
                        "Confirm the affiliation against the authorised organisational directory before "
                        "citing it in a defensive assessment."
                    ),
                    limitations=[
                        "Independent HR or legal verification is out of scope; confidence is limited to "
                        "the source's explicit verification marker."
                    ],
                )
            elif affiliation.verification_status == VerificationStatus.DECLARED:
                add(
                    "declared_affiliation",
                    f"{handle}|{affiliation.organization_name}",
                    FindingClassification.OBSERVATION,
                    f"Declared organizational affiliation observed: {handle} → {affiliation.organization_name}",
                    (
                        f"{handle} publicly declares an affiliation with {affiliation.organization_name}. "
                        "The affiliation is DECLARED by the profile, not independently verified."
                    ),
                    evidence_ids=evidence,
                    source_urls=source_urls,
                    recommendation=(
                        "Validate declared affiliations with the authorised organisation directory; do not "
                        "treat a profile statement as confirmed employment or authority."
                    ),
                    limitations=["Declared affiliation has not been independently verified."],
                )

        # 2) Observable profile metadata surface (not a vulnerability finding).
        public_fields = [
            name
            for name, value in (
                ("biography", account.bio),
                ("biography links", account.bio_urls),
                ("explicit biography mentions", account.profile_entities.bio_mentions),
                ("website", account.website),
                ("location", account.location),
            )
            if value
        ]
        if public_fields:
            add(
                "public_profile_metadata",
                handle,
                FindingClassification.OBSERVATION,
                f"Public profile metadata is observable for {handle}",
                (
                    f"The collected profile exposes the following public field types: "
                    f"{', '.join(public_fields)}. This is an observation only and does not imply exposure "
                    "or individual susceptibility."
                ),
                evidence_ids=[account.evidence_id],
                source_urls=[account.source_url],
                recommendation=(
                    "Review with the account owner whether the public profile metadata is intentional and "
                    "consistent with organisational policy."
                ),
                limitations=["Only fields returned by the source were assessed; uncollected fields are unknown."],
            )

    # 3) Domains explicitly present in collected posts.
    if posts:
        linked_domains: dict[str, list[Post]] = {}
        for post in posts:
            for domain in post.domains:
                linked_domains.setdefault(domain.casefold(), []).append(post)
        if linked_domains:
            external = {d: ps for d, ps in linked_domains.items() if not any(
                d == base or d.endswith("." + base) for base in org_domains
            )}
            linked_posts = [post for domain_posts in linked_domains.values() for post in domain_posts]
            linked_evidence = [post.evidence_id for post in linked_posts]
            linked_sources = [post.source_url or post.canonical_url for post in linked_posts]
            if org_domains and external:
                external_posts = [post for domain_posts in external.values() for post in domain_posts]
                add(
                    "external_domains",
                    "|".join(sorted(external)),
                    FindingClassification.POTENTIAL_EXPOSURE,
                    "Posts link to domains outside the declared organizational domain set",
                    (
                        f"{len(external)} linked domain(s) ({', '.join(sorted(external))}) do not match "
                        "the organization domains recorded in this investigation. This may reflect "
                        "third-party platforms, link shorteners, partners or benign services; it is a "
                        "review prompt, not proof of a security weakness."
                    ),
                    evidence_ids=[post.evidence_id for post in external_posts],
                    source_urls=[post.source_url or post.canonical_url for post in external_posts],
                    recommendation=(
                        "Review whether the external domains are expected and consider maintaining an "
                        "approved-domain list for defensive monitoring and user awareness."
                    ),
                    limitations=[
                        "Domain matching uses only the domains explicitly present in collected records.",
                        "A potential exposure requires analyst review before being treated as a finding.",
                    ],
                )
            elif org_domains and not external:
                add(
                    "domains_match_org",
                    "|".join(sorted(linked_domains)),
                    FindingClassification.OBSERVATION,
                    "Linked domains match recorded organizational domains",
                    (
                        f"All {len(linked_domains)} domain(s) linked from collected posts match the "
                        "organization domains recorded in this investigation."
                    ),
                    evidence_ids=linked_evidence,
                    source_urls=linked_sources,
                    recommendation="No action required beyond routine validation of the recorded domain list.",
                    limitations=["Matching is based only on explicitly collected domain records."],
                )
            else:
                add(
                    "linked_domains",
                    "|".join(sorted(linked_domains)),
                    FindingClassification.OBSERVATION,
                    "Public posts link to external domains",
                    (
                        f"Collected posts explicitly link to {len(linked_domains)} domain(s): "
                        f"{', '.join(sorted(linked_domains))}. No organizational domain set was available "
                        "for comparison, so this remains an observation."
                    ),
                    evidence_ids=linked_evidence,
                    source_urls=linked_sources,
                    recommendation=(
                        "If an organizational domain set is available, add it to scope and review external "
                        "links during analyst validation."
                    ),
                    limitations=["No organizational domain baseline was collected."],
                )

    # 4) Public media attachments (observation only).
    media_posts = [post for post in posts if post.media]
    if media_posts:
        attachment_count = sum(len(post.media) for post in media_posts)
        add(
            "public_media",
            "media",
            FindingClassification.OBSERVATION,
            "Public media attachments are present in collected posts",
            (
                f"{attachment_count} media attachment(s) were returned across {len(media_posts)} post(s). "
                "Media presence is an observation and does not by itself indicate exposure."
            ),
            evidence_ids=[post.evidence_id for post in media_posts],
            source_urls=[post.source_url or post.canonical_url for post in media_posts],
            recommendation=(
                "Review public media for unintended metadata or sensitive background content before reuse "
                "in communications."
            ),
            limitations=["Media content itself was not analysed; only provider metadata was recorded."],
        )

    order = {
        FindingClassification.CONFIRMED_FINDING: 0,
        FindingClassification.POTENTIAL_EXPOSURE: 1,
        FindingClassification.OBSERVATION: 2,
    }
    return sorted(findings, key=lambda item: (order[item.classification], item.finding_id))
