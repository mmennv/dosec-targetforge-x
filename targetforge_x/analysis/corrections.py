"""Corrected derived analysis over retained, SHA-256-verified evidence.

The corrections layer re-derives post classification, interaction semantics and
credit accounting **at report time** from the already retained raw evidence.
It never performs network access, never modifies stored rows or evidence bytes,
and is deterministic and idempotent: running it twice yields identical output.

It exists because the first live xfetch timeline schema exposes reposts only
through the ``RT @`` text prefix (no explicit repost reference), which the
original derivation treated as plain mentions. The corrected semantics:

- distinguish ``authored`` activity from ``reposted`` content;
- move mentions inside reposted text to ``mentioned_in_reposted_content``;
- annotate attribution uncertainty instead of guessing.

These corrections are **derived interpretations**, not analyst verification.
"""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any, Iterable, Optional

from ..collection.normalizer import (
    RT_PREFIX_RE,
    account_node_id,
    interaction_id_for,
    matches_profile_author,
    post_node_id,
    unique_strings,
)
from ..models import (
    Account,
    Interaction,
    InteractionType,
    Post,
    VerificationStatus,
)
from ..graph.builder import build_graph

CORRECTION_VERSION = "analysis-corrections-v1"

# Relationships the corrections layer may emit. The stored derivation keeps its
# own set; these names are only used by the corrected view.
KINDS = ("original", "repost", "quote", "repost_of_quote", "reply", "unclassified")


def extract_repost_origin(post: Post) -> Optional[str]:
    """Return the repost origin handle from the ``RT @handle:`` text prefix.

    The handle is cross-checked against supplied mentions when available.
    This is text-level evidence only; the origin post ID and user ID are not
    exposed by the xfetch timeline schema and are never fabricated.
    """

    if not post.text:
        return None
    match = RT_PREFIX_RE.match(post.text)
    if not match:
        return None
    handle = match.group("handle")
    mentions = [m.username.casefold() for m in post.mentions if m.username]
    if mentions and handle.casefold() not in mentions:
        return None
    return handle


def classify_post(post: Post) -> dict[str, Any]:
    """Evidence-based classification of one normalized post.

    The returned dict is a derived interpretation. ``kind`` values:
    ``original``, ``repost``, ``quote``, ``repost_of_quote``, ``reply``.
    Rows without text or a relationship indicator remain unclassified.
    A repost and a quote are not mutually exclusive: a repost of a quote post
    is ``repost_of_quote`` and carries both relationships.
    """

    explicit_repost_id = post.reposted_post_id is not None
    explicit_quote_id = post.quoted_post_id is not None
    explicit_reply_id = post.in_reply_to_post_id is not None
    repost_flag = post.is_retweet is True
    quote_flag = post.is_quote is True
    rt_prefix = bool(post.text and RT_PREFIX_RE.match(post.text))
    origin = extract_repost_origin(post) if (repost_flag or rt_prefix) else None

    is_repost = bool(explicit_repost_id or repost_flag or rt_prefix)
    is_quote = bool(explicit_quote_id or quote_flag)
    is_reply = bool(explicit_reply_id)

    notes: list[str] = []
    if is_repost and not explicit_repost_id:
        notes.append(
            "Repost indicated by source text/flag only; the original reposted post ID "
            "is not exposed by the source and was not fabricated."
        )
        if origin:
            notes.append(
                f"Repost origin author handle '{origin}' is text-level evidence "
                "(no user ID returned by the source)."
            )
    if is_quote and not explicit_quote_id:
        notes.append("The source indicates a quote but supplies no quoted post ID.")
    elif is_repost and explicit_quote_id:
        notes.append("The reposted content contains a source-supplied quote reference.")

    if is_repost and is_quote:
        kind = "repost_of_quote"
    elif is_repost:
        kind = "repost"
    elif is_quote:
        kind = "quote"
    elif is_reply:
        kind = "reply"
    elif (post.text or "").strip():
        kind = "original"
    else:
        kind = "unclassified"
        notes.append("No text or relationship evidence establishes the post kind.")

    return {
        "kind": kind,
        "is_repost": is_repost,
        "is_quote": is_quote,
        "is_reply": is_reply,
        "explicit_repost_id": explicit_repost_id,
        "explicit_quote_id": explicit_quote_id,
        "explicit_reply_id": explicit_reply_id,
        "repost_origin_username": origin,
        "repost_origin_id_available": explicit_repost_id,
        "attribution_notes": notes,
    }


def corrected_interactions(
    accounts: Iterable[Account], posts: Iterable[Post]
) -> list[Interaction]:
    """Re-derive interactions with corrected repost/mention semantics.

    - ``AUTHORED``: the account performed the timeline entry (annotated when
      the content is reused).
    - ``REPOSTS``: timeline post -> reposted post (when the source returned the
      post ID) or actor account -> origin author account (text-level handle).
    - ``MENTIONS``: only mentions the actor made in content the actor authored.
    - ``MENTIONED_IN_REPOSTED_CONTENT``: mentions that appear inside reused
      content the actor did not author.
    """

    accounts = list(accounts)
    posts = list(posts)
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
        source_published_at: Optional[datetime] = None,
        retrieved_at: Optional[datetime] = None,
    ) -> None:
        clean_evidence = unique_strings(evidence_ids)
        clean_urls = unique_strings(source_urls)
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
            verification_status=VerificationStatus.OBSERVED,
            source_published_at=source_published_at,
            observed_at=source_published_at,
            retrieved_at=retrieved_at,
        )

    def mention_target(username: Optional[str], user_id: Optional[str]) -> Optional[str]:
        if user_id:
            return by_account_id.get(user_id) or account_node_id(user_id, None)
        if username:
            return by_username.get(username.casefold()) or account_node_id(None, username)
        return None

    for post in posts:
        # A timeline can include context rows by other or unidentified accounts.
        account = next((a for a in accounts if matches_profile_author(a, post)), None)
        actor = account_node_id(account.account_id, account.username) if account else None
        classification = classify_post(post)
        pnode = post_node_id(post.post_id)
        evidence = [post.evidence_id]
        source_urls = [post.source_url or post.canonical_url]
        if not post.evidence_id:
            continue

        add(
            actor,
            pnode,
            InteractionType.AUTHORED,
            evidence_ids=evidence,
            source_urls=source_urls,
            source_post_id=post.post_id,
            source_published_at=post.created_at,
            retrieved_at=post.collected_at,
        )

        is_repost = classification["is_repost"]
        origin = classification["repost_origin_username"]

        if post.reposted_post_id:
            add(
                pnode,
                post_node_id(post.reposted_post_id),
                InteractionType.REPOSTS,
                evidence_ids=evidence,
                source_urls=source_urls,
                source_post_id=post.post_id,
                target_post_id=post.reposted_post_id,
                source_published_at=post.created_at,
                retrieved_at=post.collected_at,
            )
        elif is_repost and origin and actor:
            add(
                actor,
                account_node_id(None, origin),
                InteractionType.REPOSTS,
                evidence_ids=evidence,
                source_urls=source_urls,
                source_post_id=post.post_id,
                source_published_at=post.created_at,
                retrieved_at=post.collected_at,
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
                source_published_at=post.created_at,
                retrieved_at=post.collected_at,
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
                source_published_at=post.created_at,
                retrieved_at=post.collected_at,
            )

        for mention in post.mentions:
            username = mention.username
            target = mention_target(username, mention.user_id)
            if not target:
                continue
            if is_repost and origin and username and username.casefold() == origin.casefold():
                continue  # the repost origin is the REPOSTS target, not a mention
            if is_repost:
                add(
                    pnode,
                    target,
                    InteractionType.MENTIONED_IN_REPOSTED_CONTENT,
                    evidence_ids=evidence,
                    source_urls=source_urls,
                    source_post_id=post.post_id,
                    source_published_at=post.created_at,
                    retrieved_at=post.collected_at,
                )
            else:
                add(
                    pnode,
                    target,
                    InteractionType.MENTIONS,
                    evidence_ids=evidence,
                    source_urls=source_urls,
                    source_post_id=post.post_id,
                    source_published_at=post.created_at,
                    retrieved_at=post.collected_at,
                )

    return list(interactions.values())


def attribution_notes_for(interactions: Iterable[Interaction], posts: Iterable[Post]) -> dict[str, list[str]]:
    """Map corrected edge IDs to attribution notes derived from the source."""

    classified = {post.post_id: classify_post(post) for post in posts}
    notes: dict[str, list[str]] = {}
    for interaction in interactions:
        post_id = interaction.source_post_id
        classification = classified.get(post_id)
        if not classification:
            continue
        if interaction.relationship_type == InteractionType.AUTHORED and classification["is_repost"]:
            origin = classification["repost_origin_username"]
            notes[interaction.interaction_id] = [
                "Timeline entry performed by the account; the content is reused "
                "(repost) and was not newly authored by it."
                + (f" Original author handle: '{origin}' (text-level)." if origin else "")
            ]
        elif classification["attribution_notes"]:
            notes[interaction.interaction_id] = list(classification["attribution_notes"])
    return notes


def corrected_graph(
    accounts: Iterable[Account],
    posts: Iterable[Post],
    interactions: Iterable[Interaction],
    organizations: Iterable[Any] = (),
    *,
    investigation_id: Optional[str] = None,
    verified_evidence: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    """Build the corrected graph and attach attribution notes to its edges.

    Edges are derived from the same verified evidence but were never persisted
    as ``edge_refs`` signatures, so the graph is built in ``derived_edges``
    mode and its metadata is marked accordingly.
    """

    posts = list(posts)
    interactions = list(interactions)
    graph = build_graph(
        list(accounts),
        posts,
        interactions,
        list(organizations),
        investigation_id=investigation_id,
        verified_evidence=verified_evidence,
        derived_edges=True,
    )
    notes = attribution_notes_for(interactions, posts)
    for edge in graph["edges"]:
        key = edge["properties"].get("interaction_id")
        if key in notes:
            edge["properties"]["attribution_notes"] = notes[key]
    graph["metadata"]["correction"] = {
        "version": CORRECTION_VERSION,
        "derived": "read-only report-time derivation over retained SHA-256-verified evidence",
        "status": "derived_interpretation_not_analyst_verification",
    }
    return graph


def credit_meta_from_body(body: bytes) -> Optional[dict[str, Any]]:
    """Extract ``meta.credits`` from a retained response body, if present."""

    try:
        payload = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None
    if not isinstance(payload, dict):
        return None
    meta = payload.get("meta")
    credits = meta.get("credits") if isinstance(meta, dict) else None
    if not isinstance(credits, dict):
        return None
    result: dict[str, Any] = {}
    if isinstance(credits.get("charged"), (int, float)):
        result["charged"] = credits["charged"]
    if isinstance(credits.get("remaining"), (int, float)):
        result["remaining"] = credits["remaining"]
    return result or None
