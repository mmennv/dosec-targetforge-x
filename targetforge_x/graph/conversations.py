"""Conversation graph: threads, replies and references over collected posts.

Nodes are collected accounts and posts, plus placeholder nodes for referenced
authors or parent posts that were not collected. Edges are derived only from
stored post fields: ``authored`` (actual recorded author), ``replied_to``
(explicit parent post reference) and ``references`` (explicit quote/repost
references). No reply is attributed to the target unless the post record says
so, and no edge exists without a stored post reference.
"""

from __future__ import annotations

from typing import Any, Iterable, Optional

from ..collection.normalizer import account_node_id, post_node_id
from ..evidence.manager import metadata_valid
from ..models import Account, EvidenceRecord, Post


def _iso(value: Any) -> Optional[str]:
    if value is None:
        return None
    text = value.isoformat() if hasattr(value, "isoformat") else str(value)
    return text or None


def _placeholder_node(node_id: str, evidence_ids: list[str], source_urls: list[str],
                      note: str) -> dict[str, Any]:
    return {
        "id": node_id,
        "type": "account" if node_id.startswith("account:") else "post",
        "label": node_id.split(":", 1)[1],
        "observed": True,
        "collected": False,
        "placeholder": True,
        "evidence_ids": list(evidence_ids),
        "source_urls": list(source_urls),
        "properties": {"note": note},
    }


def _post_properties(post: Post) -> dict[str, Any]:
    return {
        "post_id": post.post_id,
        "canonical_url": post.canonical_url,
        "author_account_id": post.author_account_id,
        "author_username": post.author_username,
        "text": post.text,
        "text_source": post.text_source,
        "created_at": _iso(post.created_at),
        "collected_at": _iso(post.collected_at),
        "provider": post.provider,
        "lang": post.lang,
        "conversation_id": post.conversation_id,
        "hashtags": post.hashtags,
        "urls": post.urls,
        "domains": post.domains,
        "mentions": [mention.model_dump(mode="json") for mention in post.mentions],
        "metrics": post.metrics,
        "in_reply_to_post_id": post.in_reply_to_post_id,
        "quoted_post_id": post.quoted_post_id,
        "reposted_post_id": post.reposted_post_id,
        "is_quote": post.is_quote,
        "is_retweet": post.is_retweet,
        "source_url": post.source_url,
        "missing_fields": post.missing_fields,
    }


def build_conversation_graph(
    accounts: Iterable[Account],
    posts: Iterable[Post],
    *,
    investigation_id: Optional[str] = None,
    verified_evidence: Optional[dict[str, EvidenceRecord]] = None,
) -> dict[str, Any]:
    """Build an evidence-linked conversation graph from stored posts."""

    accounts = list(accounts)
    posts = list(posts)

    # Every post must be backed by verified evidence of this investigation.
    if not investigation_id or verified_evidence is None:
        raise ValueError("Conversation graph requires verified investigation evidence")
    for post in posts:
        ref = post.evidence_id
        if not ref:
            raise ValueError("Conversation graph post is missing its evidence reference")
        record = verified_evidence.get(ref)
        if record is None or record.investigation_id != investigation_id or record.evidence_id != ref:
            raise ValueError("Conversation graph post references unknown evidence")
        if not metadata_valid(record):
            raise ValueError("Invalid conversation graph evidence metadata")

    collected_account_ids = {a.account_id for a in accounts if a.account_id}
    account_usernames: dict[str, str] = {
        a.account_id: a.username for a in accounts if a.account_id and a.username
    }

    nodes: dict[str, dict[str, Any]] = {}
    edges: list[dict[str, Any]] = []

    def add_post_node(post: Post) -> None:
        node_id = post_node_id(post.post_id)
        existing = nodes.get(node_id)
        if existing is not None:
            existing["evidence_ids"] = sorted(set([*existing["evidence_ids"], post.evidence_id]))
            existing["source_urls"] = sorted(set([*existing["source_urls"], post.source_url or post.canonical_url]))
            return
        nodes[node_id] = {
            "id": node_id,
            "type": "post",
            "label": post.post_id,
            "observed": True,
            "collected": True,
            "placeholder": False,
            "evidence_ids": [post.evidence_id],
            "source_urls": [post.source_url or post.canonical_url],
            "properties": _post_properties(post),
        }

    def ensure_author_node(post: Post) -> str:
        if post.author_account_id and post.author_account_id in collected_account_ids:
            node_id = account_node_id(post.author_account_id, account_usernames.get(post.author_account_id))
        elif post.author_username:
            node_id = account_node_id(None, post.author_username)
        else:
            node_id = account_node_id(None, "unknown-author")
        existing = nodes.get(node_id)
        if existing is None:
            collected = bool(post.author_account_id and post.author_account_id in collected_account_ids)
            nodes[node_id] = {
                "id": node_id,
                "type": "account",
                "label": f"@{post.author_username}" if post.author_username else node_id,
                "observed": True,
                "collected": collected,
                "placeholder": not collected,
                "evidence_ids": [post.evidence_id],
                "source_urls": [post.source_url or post.canonical_url],
                "properties": {
                    "username": post.author_username,
                    "account_id": post.author_account_id,
                    "note": None
                    if collected
                    else "Author username taken from the collected post record; "
                    "no full account record was collected.",
                },
            }
        else:
            existing["evidence_ids"] = sorted(set([*existing["evidence_ids"], post.evidence_id]))
            existing["source_urls"] = sorted(
                set([*existing["source_urls"], post.source_url or post.canonical_url])
            )
        return node_id

    def add_edge(source: str, target: str, edge_type: str, post: Post,
                 *, reference_kind: Optional[str] = None) -> None:
        edges.append(
            {
                "id": f"edge:{edge_type}:{source}:{target}",
                "source": source,
                "target": target,
                "type": edge_type,
                "label": edge_type.replace("_", " "),
                "category": "conversation_observation",
                "observed_interaction": True,
                "verified_affiliation": False,
                "verification_status": "OBSERVED",
                "source_published_at": _iso(post.created_at),
                "observed_at": _iso(post.collected_at),
                "retrieved_at": _iso(post.collected_at),
                "evidence_ids": [post.evidence_id],
                "source_urls": [post.source_url or post.canonical_url],
                "properties": {
                    "source_post_id": post.post_id if edge_type != "authored" else None,
                    "target_post_id": post.post_id,
                    "relationship_type": edge_type,
                    "reference_kind": reference_kind,
                    "derivation_note": (
                        "Derived from the explicit in-reply-to reference recorded on the collected post."
                        if edge_type == "replied_to"
                        else "Derived from the explicit quote/repost reference recorded on the collected post."
                        if edge_type == "references"
                        else "The post record's own author fields; never inferred."
                    ),
                },
            }
        )

    by_id = {post.post_id: post for post in posts}
    for post in posts:
        add_post_node(post)
        author_node = ensure_author_node(post)
        add_edge(author_node, post_node_id(post.post_id), "authored", post)
        if post.in_reply_to_post_id:
            parent = by_id.get(post.in_reply_to_post_id)
            if parent is not None:
                add_post_node(parent)
                add_edge(post_node_id(post.post_id), post_node_id(parent.post_id), "replied_to", post)
            else:
                parent_node = post_node_id(post.in_reply_to_post_id)
                if parent_node not in nodes:
                    nodes[parent_node] = _placeholder_node(
                        parent_node, [post.evidence_id],
                        [post.source_url or post.canonical_url],
                        "Referenced explicitly as the parent of a collected reply; "
                        "this post was not collected.",
                    )
                add_edge(post_node_id(post.post_id), parent_node, "replied_to", post)
        if post.quoted_post_id:
            quoted = by_id.get(post.quoted_post_id)
            if quoted is not None:
                add_post_node(quoted)
            target = post_node_id(post.quoted_post_id)
            if target not in nodes:
                nodes[target] = _placeholder_node(
                    target, [post.evidence_id], [post.source_url or post.canonical_url],
                    "Referenced explicitly as the quoted post; this post was not collected.",
                )
            add_edge(post_node_id(post.post_id), target, "references", post, reference_kind="quote")
        if post.reposted_post_id:
            reposted = by_id.get(post.reposted_post_id)
            if reposted is not None:
                add_post_node(reposted)
            target = post_node_id(post.reposted_post_id)
            if target not in nodes:
                nodes[target] = _placeholder_node(
                    target, [post.evidence_id], [post.source_url or post.canonical_url],
                    "Referenced explicitly as the reposted post; this post was not collected.",
                )
            add_edge(post_node_id(post.post_id), target, "references", post, reference_kind="repost")

    node_counts: dict[str, int] = {}
    for node in nodes.values():
        node_counts[node["type"]] = node_counts.get(node["type"], 0) + 1
    edge_counts: dict[str, int] = {}
    for edge in edges:
        edge_counts[edge["type"]] = edge_counts.get(edge["type"], 0) + 1
    return {
        "nodes": list(nodes.values()),
        "edges": edges,
        "metadata": {
            "graph_kind": "conversation",
            "derivation": "collected_post_references",
            "node_count": len(nodes),
            "edge_count": len(edges),
            "node_counts": dict(sorted(node_counts.items())),
            "edge_counts": dict(sorted(edge_counts.items())),
            "collected_posts": len(posts),
            "placeholder_nodes": sum(1 for node in nodes.values() if node["placeholder"]),
            "every_edge_has_evidence": all(bool(edge["evidence_ids"]) for edge in edges),
            "edge_verification": "persisted_evidence_assertions",
            "coverage_note": (
                "Conversation edges come only from explicit references on collected posts. "
                "Uncollected parents, replies from other users and thread branches appear as "
                "placeholder nodes or are absent — completeness is never claimed."
            ),
        },
    }
