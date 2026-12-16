"""Unit tests for normalization, evidence integrity and graph metadata rules."""

from __future__ import annotations


import pytest

from targetforge_x.analysis import analyze_content, analyze_exposure
from targetforge_x.collection.normalizer import (
    account_node_id,
    derive_interactions,
    enrich_post,
    entity_type_of,
    extract_domains,
    materialize_organizations,
    normalize_domain,
    organization_id_for,
    validate_limit,
    validate_username,
)
from targetforge_x.evidence import EvidenceIntegrityError, EvidenceManager
from targetforge_x.evidence.hashing import evidence_id_for, sha256_bytes
from targetforge_x.graph import build_graph, edge_has_required_metadata
from targetforge_x.models import (
    Account,
    Affiliation,
    EvidenceRecord,
    Interaction,
    InteractionType,
    Investigation,
    Mention,
    Post,
    VerificationStatus,
    utc_now,
)
from targetforge_x.providers.base import RawResponse
from targetforge_x.storage import Repository


def test_validate_username_and_limit():
    assert validate_username("  @WHO ") == "WHO"
    assert validate_username("example_org") == "example_org"
    for value in ["", "bad handle", "a-b", "x" * 31, "user!" ]:
        with pytest.raises(ValueError):
            validate_username(value)
    assert validate_limit(1) == 1
    assert validate_limit(100) == 100
    for value in [0, 101, -5, True]:
        with pytest.raises(ValueError):
            validate_limit(value)  # type: ignore[arg-type]


def test_domain_and_post_normalization():
    assert normalize_domain("https://WWW.Example.org/path?x=1") == "example.org"
    assert normalize_domain("sub.example.org.") == "sub.example.org"
    assert normalize_domain("localhost") is None
    assert extract_domains(
        ["https://example.org/a", "https://www.example.org/b", "https://t.co/x", "not a url"]
    ) == ["example.org", "t.co"]
    post = Post(
        post_id="1",
        text="hello",
        hashtags=["#OSINT", "OSINT", "#Security"],
        urls=["https://example.org/a", "https://example.org/a"],
        domains=[],
        evidence_id="ev_x",
        provider="test",
    )
    enriched = enrich_post(post)
    assert enriched.urls == ["https://example.org/a"]
    assert enriched.domains == ["example.org"]
    assert enriched.hashtags == ["OSINT", "Security"]


def test_entity_ids_and_type_mapping():
    assert account_node_id("123") == "account:x:123"
    assert account_node_id(None, "Example") == "account:x:example"
    assert entity_type_of("post:x:1") == "post"
    assert entity_type_of("domain:example.org") == "domain"
    assert entity_type_of("url:abc") == "url"
    assert entity_type_of("organization:org_x") == "organization"
    assert entity_type_of("media:x:3_1") == "media"
    assert organization_id_for("Example Org / Lab") == "org_example_org_lab"


def test_materialize_organizations_merges_explicit_affiliations_only():
    account = Account(
        account_id="1",
        username="user",
        provider="test",
        evidence_id="ev_profile",
        affiliations=[
            Affiliation(
                organization_name="Example Org", domain="www.example.org",
                verification_status=VerificationStatus.DECLARED, evidence_ids=["ev_a"],
            ),
            Affiliation(
                organization_name="Example Org", domain="example.org",
                verification_status=VerificationStatus.VERIFIED, evidence_ids=["ev_b"],
            ),
        ],
    )
    orgs = materialize_organizations([account])
    assert len(orgs) == 1
    org = orgs[0]
    assert org.organization_id == organization_id_for("Example Org")
    assert org.domains == ["example.org"]
    assert org.verification_status == VerificationStatus.VERIFIED
    assert org.evidence_ids == ["ev_a", "ev_b"]
    assert org.account_ids == ["account:x:1"]


def test_derive_interactions_requires_evidence_and_separates_affiliations():
    account = Account(
        account_id="1",
        username="user",
        provider="test",
        evidence_id="ev_profile",
        source_url="https://fixture.invalid/profile",
        affiliations=[
            Affiliation(
                organization_name="Verified Org", verification_status=VerificationStatus.VERIFIED,
                evidence_ids=["ev_v"],
            ),
            Affiliation(
                organization_name="Declared Org", verification_status=VerificationStatus.DECLARED,
                evidence_ids=["ev_d"],
            ),
            Affiliation(
                organization_name="Unknown Org", verification_status=VerificationStatus.UNVERIFIED,
                evidence_ids=["ev_u"],
            ),
        ],
    )
    without_evidence = Post(post_id="10", author_account_id="1", provider="test")
    with_evidence = Post(
        post_id="11", author_account_id="1", provider="test", evidence_id="ev_post",
        source_url="https://x.com/user/status/11",
        mentions=[Mention(username="other")],
        in_reply_to_post_id="9",
        quoted_post_id="8",
        reposted_post_id="7",
        urls=["https://example.org/x"],
    )
    interactions = derive_interactions(
        [account], [without_evidence, with_evidence],
        extra_interactions=[
            Interaction(
                interaction_id="ix_custom", source_entity="post:x:11", target_entity="post:x:5",
                relationship_type=InteractionType.QUOTES, evidence_ids=[], source_urls=[],
            )
        ],
    )
    # No edge from the post with no evidence; unverified affiliation is not an edge.
    assert not any("post:x:10" in (i.source_entity, i.target_entity) for i in interactions)
    assert not any("Unknown Org" in i.target_entity for i in interactions)
    by_type = {}
    for interaction in interactions:
        by_type.setdefault(interaction.relationship_type, []).append(interaction)
    assert len(by_type[InteractionType.VERIFIED_AFFILIATION]) == 1
    assert len(by_type[InteractionType.DECLARED_ORGANIZATION]) == 1
    assert by_type[InteractionType.VERIFIED_AFFILIATION][0].verification_status == VerificationStatus.VERIFIED
    assert by_type[InteractionType.DECLARED_ORGANIZATION][0].verification_status == VerificationStatus.DECLARED
    for relationship in (
        InteractionType.AUTHORED, InteractionType.MENTIONS, InteractionType.REPLIES_TO,
        InteractionType.QUOTES, InteractionType.REPOSTS, InteractionType.LINKS_TO,
    ):
        assert relationship in by_type
        assert all(item.evidence_ids for item in by_type[relationship])
        assert all(item.verification_status == VerificationStatus.OBSERVED for item in by_type[relationship])
    # Custom interaction with no evidence is not accepted.
    assert not any(item.interaction_id == "ix_custom" for item in interactions)
    # Deterministic IDs.
    ids = [item.interaction_id for item in interactions]
    assert len(ids) == len(set(ids))
    assert interactions == derive_interactions([account], [without_evidence, with_evidence])


def test_evidence_hashing_and_manager_dedup_and_verification(tmp_path):
    repo = Repository(tmp_path / "db.sqlite3")
    repo.create_investigation(Investigation(investigation_id="inv_1", target_username="example"))
    manager = EvidenceManager(tmp_path / "evidence", repo)
    raw = RawResponse(
        source_url="https://fixture.invalid/a",
        endpoint="/test/a",
        body=b'{"fixture":true}',
        content_type="application/json",
        http_status=200,
    )
    first = manager.record_response(investigation_id="inv_1", provider="test", raw=raw)
    second = manager.record_response(investigation_id="inv_1", provider="test", raw=raw)
    assert first.evidence_id == second.evidence_id
    assert first.content_sha256 == sha256_bytes(raw.body)
    assert first.evidence_id == evidence_id_for("inv_1", raw.source_url, first.content_sha256)
    assert evidence_id_for("inv_2", raw.source_url, first.content_sha256) != first.evidence_id
    assert len(repo.list_evidence("inv_1")) == 1
    path = manager.resolve_path(first)
    assert path.exists()
    check = manager.verify(first)
    assert check.valid is True
    path.write_bytes(b"different")
    assert manager.verify(first).valid is False


def test_evidence_path_escape_is_rejected(tmp_path):
    repo = Repository(tmp_path / "db.sqlite3")
    manager = EvidenceManager(tmp_path / "evidence", repo)
    record = EvidenceRecord(
        evidence_id="ev_test", investigation_id="inv_1", provider="test",
        source_url="https://fixture.invalid/a", endpoint="/test", retrieved_at=utc_now(),
        content_sha256="0" * 64, byte_size=1, stored_path="../../etc/passwd",
    )
    with pytest.raises(EvidenceIntegrityError):
        manager.resolve_path(record)


def test_graph_empty_and_placeholder_rules():
    empty = build_graph([], [], [], [])
    assert empty["nodes"] == []
    assert empty["edges"] == []
    assert empty["metadata"]["node_count"] == 0
    assert empty["metadata"]["every_edge_has_evidence"] is True

    interaction = Interaction(
        interaction_id="ix_1",
        source_entity="post:x:1",
        target_entity="post:x:2",
        relationship_type=InteractionType.REPLIES_TO,
        evidence_ids=["ev_1"],
        source_urls=["https://x.com/user/status/1"],
    )
    graph = build_graph([], [], [interaction], [])
    assert graph["metadata"]["node_counts"] == {"post": 2}
    assert all(node["placeholder"] is True for node in graph["nodes"])
    edge = graph["edges"][0]
    assert edge["category"] == "observed_interaction"
    assert edge["verification_status"] == "OBSERVED"
    assert edge_has_required_metadata(edge)
    assert edge_has_required_metadata({**edge, "evidence_ids": []}) is False
    placeholder = Interaction(
        interaction_id="ix_org",
        source_entity="account:x:1",
        target_entity="organization:org_example",
        relationship_type=InteractionType.VERIFIED_AFFILIATION,
        evidence_ids=["ev_aff"],
        source_urls=["https://x.com/user"],
        verification_status=VerificationStatus.VERIFIED,
    )
    graph2 = build_graph([], [], [placeholder], [])
    edge2 = graph2["edges"][0]
    assert edge2["category"] == "verified_affiliation"
    assert edge2["observed_interaction"] is False
    assert edge2["verified_affiliation"] is True
    assert graph2["metadata"]["edge_category_counts"] == {"verified_affiliation": 1}


def test_analysis_handles_empty_input_without_fabrication():
    content = analyze_content([], [])
    assert content["total_posts"] == 0
    assert content["total_accounts"] == 0
    assert content["hashtag_counts"] == []
    assert content["domain_counts"] == []
    assert content["metric_summary"] == {}
    assert content["activity_summary"]["earliest_post_at"] is None
    assert analyze_exposure("inv_empty", [], [], []) == []
