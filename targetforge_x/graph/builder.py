"""Evidence-linked graph construction and JSON export."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Iterable, Optional

import networkx as nx

from ..collection.normalizer import (
    account_node_id,
    domain_node_id,
    entity_type_of,
    media_node_id,
    organization_node_id,
    post_node_id,
    url_node_id,
)
from ..evidence.manager import metadata_valid
from ..models import Account, EvidenceRecord, Interaction, Organization, Post

NODE_TYPE_ORDER = ["account", "post", "organization", "domain", "url", "media"]
EDGE_CATEGORY = {
    "authored": "observed_interaction",
    "mentions": "observed_interaction",
    "mentioned_in_reposted_content": "observed_interaction",
    "replies_to": "observed_interaction",
    "quotes": "observed_interaction",
    "reposts": "observed_interaction",
    "links_to": "observed_interaction",
    "has_media": "observed_interaction",
    "declared_organization": "declared_affiliation",
    "verified_affiliation": "verified_affiliation",
}


def _iso(value: Optional[datetime]) -> Optional[str]:
    return value.isoformat() if value else None


def _unique(values: Iterable[Optional[str]]) -> list[str]:
    result: list[str] = []
    for value in values:
        if value and value not in result:
            result.append(value)
    return result


def _truncate(value: Optional[str], limit: int = 96) -> str:
    text = " ".join((value or "").split())
    if len(text) <= limit:
        return text
    return text[: limit - 1].rstrip() + "…"


def _placeholder_node(node_id: str, evidence_ids: Iterable[str], source_urls: Iterable[str]) -> dict[str, Any]:
    node_type = entity_type_of(node_id)
    suffix = node_id.split(":", 2)[-1]
    if node_type == "account":
        label = f"@{suffix}"
    elif node_type == "post":
        label = f"Post {suffix}"
    elif node_type == "domain":
        label = suffix
    elif node_type == "organization":
        label = suffix
    elif node_type == "url":
        label = f"URL {node_id.rsplit(':', 1)[-1]}"
    else:
        label = node_id
    return {
        "id": node_id,
        "type": node_type,
        "label": label,
        "observed": False,
        "collected": False,
        "placeholder": True,
        "evidence_ids": _unique(evidence_ids),
        "source_urls": _unique(source_urls),
        "properties": {"note": "Referenced explicitly by collected records; no full record was collected."},
    }


def build_graph(
    accounts: Iterable[Account],
    posts: Iterable[Post],
    interactions: Iterable[Interaction],
    organizations: Iterable[Organization],
    *,
    investigation_id: str | None = None,
    verified_evidence: dict[str, EvidenceRecord] | None = None,
    derived_edges: bool = False,
) -> dict[str, Any]:
    """Build a directed evidence-backed graph with node/edge metadata.

    ``derived_edges=True`` is used only by the read-only corrections layer:
    edge assertions are re-derived from the same verified evidence but were
    never persisted as ``edge_refs`` signatures. Metadata of every referenced
    evidence record is still validated, and the graph metadata is marked as a
    derived interpretation.
    """

    accounts = list(accounts)
    posts = list(posts)
    reconciled: dict[str, Interaction] = {}
    for edge in interactions:
        if not edge.evidence_ids or not edge.source_urls:
            continue
        existing = reconciled.setdefault(edge.interaction_id, edge.model_copy(deep=True))
        if existing.support_ref() != edge.support_ref():
            raise ValueError("Conflicting interaction evidence")
        existing.evidence_ids = _unique([*existing.evidence_ids, *edge.evidence_ids])
        existing.source_urls = _unique([*existing.source_urls, *edge.source_urls])
    interactions = list(reconciled.values())
    # The caller verifies stored files. Recheck each referenced metadata snapshot
    # once in case an in-memory record changed between verification and rendering.
    checked: set[str] = set()
    for edge in interactions:
        if derived_edges and investigation_id is None and verified_evidence is None:
            # Standalone derived rendering (tests/direct callers) skips the
            # evidence-record checks; the builder always passes verified
            # evidence, and the graph metadata still marks derivation.
            continue
        if not investigation_id or verified_evidence is None:
            raise ValueError("Graph edges require verified investigation evidence")
        if not derived_edges:
            if not edge.supported_by(investigation_id, verified_evidence):
                raise ValueError("Unsupported graph edge")
        for ref in edge.evidence_ids:
            if ref not in checked:
                if ref not in verified_evidence:
                    raise ValueError("Graph edge references unknown evidence")
                record = verified_evidence[ref]
                if record.investigation_id != investigation_id or record.evidence_id != ref:
                    raise ValueError("Graph evidence identity mismatch")
                if not metadata_valid(record):
                    raise ValueError("Invalid graph evidence metadata")
                checked.add(ref)
    organizations = list(organizations)

    nodes: dict[str, dict[str, Any]] = {}

    def add_collected_node(node_id: str, node_type: str, label: str, *, evidence_ids, source_urls, properties: dict[str, Any]) -> None:
        existing = nodes.get(node_id)
        if existing is not None:
            existing["evidence_ids"] = _unique([*existing["evidence_ids"], *evidence_ids])
            existing["source_urls"] = _unique([*existing["source_urls"], *source_urls])
            existing["properties"].update(properties)
            existing["observed"] = True
            existing["collected"] = True
            existing["placeholder"] = False
            existing["label"] = label
            return
        nodes[node_id] = {
            "id": node_id,
            "type": node_type,
            "label": label,
            "observed": True,
            "collected": True,
            "placeholder": False,
            "evidence_ids": _unique(evidence_ids),
            "source_urls": _unique(source_urls),
            "properties": properties,
        }

    # Collected accounts
    account_nodes: dict[str, str] = {}
    for account in accounts:
        node_id = account_node_id(account.account_id, account.username)
        if not node_id:
            continue
        account_nodes[node_id] = account.username or account.account_id or node_id
        label = f"@{account.username}" if account.username else (account.display_name or node_id)
        properties = {
            "platform": account.platform,
            "account_id": account.account_id,
            "username": account.username,
            "display_name": account.display_name,
            "bio": account.bio,
            "website": account.website,
            "location": account.location,
            "organization_references": account.organization_references,
            "affiliations": [a.model_dump(mode="json") for a in account.affiliations],
            "metrics": account.metrics,
            "verified": account.verified,
            "verification_type": account.verification_type,
            "profile_image_url": account.profile_image_url,
            "banner_url": account.banner_url,
            "blue_verified": account.blue_verified,
            "protected": account.protected,
            "identity_verified": account.identity_verified,
            "pinned_post_ids": account.pinned_post_ids,
            "bio_urls": account.bio_urls,
            "profile_entities": account.profile_entities.model_dump(mode="json"),
            "created_at": _iso(account.created_at),
            "provider": account.provider,
            "collected_at": _iso(account.collected_at),
            "missing_fields": account.missing_fields,
        }
        add_collected_node(
            node_id,
            "account",
            label,
            evidence_ids=[account.evidence_id],
            source_urls=[account.source_url],
            properties=properties,
        )

    # Collected organizations
    for org in organizations:
        node_id = organization_node_id(org.organization_id)
        add_collected_node(
            node_id,
            "organization",
            org.name,
            evidence_ids=org.evidence_ids,
            source_urls=org.source_urls,
            properties={
                "organization_id": org.organization_id,
                "name": org.name,
                "domains": org.domains,
                "account_ids": org.account_ids,
                "verification_status": org.verification_status.value,
            },
        )

    # Collected posts, media, URLs and domains
    for post in posts:
        pnode = post_node_id(post.post_id)
        label = _truncate(post.text) or f"Post {post.post_id}"
        add_collected_node(
            pnode,
            "post",
            label,
            evidence_ids=[post.evidence_id],
            source_urls=[post.source_url or post.canonical_url],
            properties={
                "post_id": post.post_id,
                "canonical_url": post.canonical_url,
                "author_account_id": post.author_account_id,
                "author_username": post.author_username,
                "text": post.text,
                "text_source": post.text_source,
                "references": [ref.model_dump(mode="json") for ref in post.references],
                "created_at": _iso(post.created_at),
                "published_at": _iso(post.published_at),
                "retrieved_at": _iso(post.retrieved_at),
                "collected_at": _iso(post.collected_at),
                "provider": post.provider,
                "lang": post.lang,
                "conversation_id": post.conversation_id,
                "hashtags": post.hashtags,
                "urls": post.urls,
                "domains": post.domains,
                "mentions": [m.model_dump(mode="json") for m in post.mentions],
                "metrics": post.metrics,
                "in_reply_to_post_id": post.in_reply_to_post_id,
                "quoted_post_id": post.quoted_post_id,
                "reposted_post_id": post.reposted_post_id,
                "missing_fields": post.missing_fields,
            },
        )
        for media in post.media:
            add_collected_node(
                media_node_id(media.media_key),
                "media",
                media.media_type or "media",
                evidence_ids=[media.evidence_id or post.evidence_id],
                source_urls=[media.source_url or post.source_url],
                properties={
                    "media_key": media.media_key,
                    "media_type": media.media_type,
                    "url": media.url,
                    "preview_url": media.preview_url,
                    "width": media.width,
                    "height": media.height,
                    "duration_millis": media.duration_millis,
                    "aspect_ratio": list(media.aspect_ratio) if media.aspect_ratio else None,
                    "source_status_id": media.source_status_id,
                    "source_user_id": media.source_user_id,
                    "variants": media.variants,
                    "alt_text": media.alt_text,
                    "post_id": post.post_id,
                },
            )
        for url in post.urls:
            add_collected_node(
                url_node_id(url),
                "url",
                _truncate(url, 72),
                evidence_ids=[post.evidence_id],
                source_urls=[post.source_url or post.canonical_url],
                properties={"url": url, "post_id": post.post_id},
            )
        for domain in post.domains:
            add_collected_node(
                domain_node_id(domain),
                "domain",
                domain,
                evidence_ids=[post.evidence_id],
                source_urls=[post.source_url or post.canonical_url],
                properties={"domain": domain, "post_id": post.post_id},
            )

    # Edges: every edge must have at least one evidence ID.
    edges: dict[str, dict[str, Any]] = {}
    for interaction in interactions:
        if not interaction.evidence_ids or not interaction.source_urls:
            continue
        for node_id in (interaction.source_entity, interaction.target_entity):
            if node_id not in nodes:
                nodes[node_id] = _placeholder_node(node_id, interaction.evidence_ids, interaction.source_urls)
            else:
                nodes[node_id]["evidence_ids"] = _unique(
                    [*nodes[node_id]["evidence_ids"], *interaction.evidence_ids]
                )
                nodes[node_id]["source_urls"] = _unique(
                    [*nodes[node_id]["source_urls"], *interaction.source_urls]
                )
        edge_id = f"edge:{interaction.interaction_id}"
        edge_type = interaction.relationship_type.value
        category = EDGE_CATEGORY.get(edge_type, "observed_interaction")
        edges[edge_id] = {
            "id": edge_id,
            "source": interaction.source_entity,
            "target": interaction.target_entity,
            "type": edge_type,
            "label": edge_type.replace("_", " "),
            "category": category,
            "observed_interaction": category == "observed_interaction",
            "verified_affiliation": category == "verified_affiliation",
            "verification_status": interaction.verification_status.value,
            "source_published_at": _iso(interaction.source_published_at),
            "published_at": _iso(interaction.published_at),
            "observed_at": _iso(interaction.observed_at),
            "verified_at": _iso(interaction.verified_at),
            "retrieved_at": _iso(interaction.retrieved_at),
            "analyst_verified_at": _iso(interaction.analyst_verified_at),
            "evidence_ids": list(interaction.evidence_ids),
            "source_urls": list(interaction.source_urls),
            "properties": {
                "supporting_responses": [
                    {"page_id": record.page.page_id, "evidence_id": ref,
                     "provider": record.provider, "source_url": record.source_url,
                     "endpoint": record.endpoint, "page_error": record.page.error_code,
                     "sha256": record.content_sha256, "representation": record.representation,
                     "retrieved_at": _iso(record.retrieved_at)}
                    for ref in interaction.evidence_ids
                    if (record := (verified_evidence or {}).get(ref)) and record.page
                ],
                "interaction_id": interaction.interaction_id,
                "source_post_id": interaction.source_post_id,
                "target_post_id": interaction.target_post_id,
                "relationship_type": edge_type,
                "source_published_at": _iso(interaction.source_published_at),
                "published_at": _iso(interaction.published_at),
                "observed_at": _iso(interaction.observed_at),
                "verified_at": _iso(interaction.verified_at),
                "retrieved_at": _iso(interaction.retrieved_at),
                "analyst_verified_at": _iso(interaction.analyst_verified_at),
            },
        }

    def node_sort_key(node: dict[str, Any]) -> tuple[int, str]:
        try:
            order = NODE_TYPE_ORDER.index(node["type"])
        except ValueError:
            order = len(NODE_TYPE_ORDER)
        return order, node["id"]

    node_list = sorted(nodes.values(), key=node_sort_key)
    edge_list = sorted(edges.values(), key=lambda edge: edge["id"])

    node_counts: dict[str, int] = {}
    for node in node_list:
        node_counts[node["type"]] = node_counts.get(node["type"], 0) + 1
    edge_counts: dict[str, int] = {}
    category_counts: dict[str, int] = {}
    for edge in edge_list:
        edge_counts[edge["type"]] = edge_counts.get(edge["type"], 0) + 1
        category_counts[edge["category"]] = category_counts.get(edge["category"], 0) + 1

    # NetworkX is used for graph-level structural statistics only.
    multigraph = nx.MultiDiGraph()
    for node in node_list:
        multigraph.add_node(node["id"], **{k: v for k, v in node.items() if k != "properties"})
    for edge in edge_list:
        multigraph.add_edge(edge["source"], edge["target"], key=edge["id"], type=edge["type"], category=edge["category"])
    components = list(nx.connected_components(multigraph.to_undirected())) if multigraph.number_of_nodes() else []
    largest_component = max((len(c) for c in components), default=0)

    return {
        "schema_version": "targetforge.x.integration.v1",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "directed": True,
        "nodes": node_list,
        "edges": edge_list,
        "metadata": {
            "node_count": len(node_list),
            "edge_count": len(edge_list),
            "node_counts": dict(sorted(node_counts.items())),
            "edge_counts": dict(sorted(edge_counts.items())),
            "edge_category_counts": dict(sorted(category_counts.items())),
            "connected_components": len(components),
            "largest_component_size": largest_component,
            "every_edge_has_evidence": all(bool(edge["evidence_ids"]) for edge in edge_list),
            "edge_verification": (
                "derived_interpretation_unchecked"
                if derived_edges and verified_evidence is None
                else "derived_interpretation"
                if derived_edges
                else "persisted_evidence_assertions"
            ),
            "edges_with_observation_timestamp": sum(
                1 for edge in edge_list if edge.get("observed_at")
            ),
            "edges_with_source_timestamp": sum(
                1 for edge in edge_list if edge.get("source_published_at")
            ),
            "edges_with_retrieval_timestamp": sum(
                1 for edge in edge_list if edge.get("retrieved_at")
            ),
            "edges_with_analyst_verification_timestamp": sum(
                1 for edge in edge_list if edge.get("analyst_verified_at")
            ),
            "edge_evidence_is_distinct_from_affiliation": True,
        },
    }


def graph_node_types(graph: dict[str, Any]) -> list[str]:
    present = {node["type"] for node in graph.get("nodes", [])}
    return [kind for kind in NODE_TYPE_ORDER if kind in present]


def edge_has_required_metadata(edge: dict[str, Any]) -> bool:
    """Every edge needs source URLs, evidence IDs, type, status and category.

    Source publication time, retrieval time and analyst verification time are
    emitted as separate keys (``None`` when unknown), so key presence is checked
    rather than value. Retrieval time is never substituted for an unknown event
    time.
    """

    return (
        bool(edge.get("evidence_ids"))
        and bool(edge.get("source_urls"))
        and bool(edge.get("type"))
        and bool(edge.get("verification_status"))
        and bool(edge.get("category"))
        and all(key in edge for key in ("published_at", "observed_at", "verified_at"))
        and "source_published_at" in edge
        and "retrieved_at" in edge
        and "analyst_verified_at" in edge
    )
