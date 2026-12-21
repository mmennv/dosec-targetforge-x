"""Conversation intelligence over explicitly collected post records.

Threads, replies and reply attribution are derived only from stored post rows.
A reply carries its actual recorded author — replies are never assumed to be
written by the target. A referenced parent post that was not collected is
reported as unavailable; no placeholder post record is fabricated. Coverage is
never claimed complete: the summary states exactly which distinctions the
collected records support.
"""

from __future__ import annotations

from typing import Any, Iterable, Optional

from ..models import Account, Post


def _iso(value: Any) -> Optional[str]:
    if value is None:
        return None
    text = value.isoformat() if hasattr(value, "isoformat") else str(value)
    return text or None


def _author_key(post: Post) -> str:
    if post.author_account_id:
        return f"id:{post.author_account_id}"
    if post.author_username:
        return f"handle:{post.author_username.casefold()}"
    return "unknown"


def analyze_conversations(accounts: Iterable[Account], posts: Iterable[Post]) -> dict[str, Any]:
    """Group collected posts into threads and classify reply structure.

    Returns a summary with one entry per distinct conversation, explicit
    missing-parent references, and a coverage note. All counts come from
    collected records only.
    """

    accounts = list(accounts)
    posts = list(posts)
    target_ids = {a.account_id for a in accounts if a.account_id}
    target_handles = {a.username.casefold() for a in accounts if a.username}

    def is_target_author(post: Post) -> bool:
        if post.author_account_id:
            return post.author_account_id in target_ids
        if post.author_username:
            return post.author_username.casefold() in target_handles
        return False

    by_id = {p.post_id: p for p in posts}
    threads: dict[str, dict[str, Any]] = {}
    for post in posts:
        conversation_id = post.conversation_id or post.post_id
        thread = threads.setdefault(
            conversation_id,
            {
                "conversation_id": conversation_id,
                "post_ids": [],
                "participants": {},
                "reply_refs": [],
                "quoted_refs": [],
                "reposted_refs": [],
            },
        )
        thread["post_ids"].append(post.post_id)
        author = _author_key(post)
        participant = thread["participants"].setdefault(
            author,
            {
                "author_account_id": post.author_account_id,
                "author_username": post.author_username,
                "is_target": is_target_author(post),
                "post_count": 0,
            },
        )
        participant["post_count"] += 1
        if post.in_reply_to_post_id:
            thread["reply_refs"].append(
                {
                    "post_id": post.post_id,
                    "parent_post_id": post.in_reply_to_post_id,
                    "parent_collected": post.in_reply_to_post_id in by_id,
                }
            )
        if post.quoted_post_id:
            thread["quoted_refs"].append(
                {
                    "post_id": post.post_id,
                    "quoted_post_id": post.quoted_post_id,
                    "quoted_collected": post.quoted_post_id in by_id,
                }
            )
        if post.reposted_post_id:
            thread["reposted_refs"].append(
                {
                    "post_id": post.post_id,
                    "reposted_post_id": post.reposted_post_id,
                    "reposted_collected": post.reposted_post_id in by_id,
                }
            )

    thread_list: list[dict[str, Any]] = []
    missing_parents: list[dict[str, str]] = []
    authored_replies = 0
    replies_to_target = 0
    threads_without_root = 0
    for conversation_id, raw in threads.items():
        collected = [by_id[pid] for pid in raw["post_ids"] if pid in by_id]
        roots = [
            post for post in collected
            if not post.in_reply_to_post_id or post.in_reply_to_post_id not in by_id
        ]
        # Prefer a genuine root (no parent reference at all), then the earliest post.
        no_parent = [post for post in collected if not post.in_reply_to_post_id]
        root_candidates = no_parent or roots or collected
        root = min(
            root_candidates,
            key=lambda post: (post.created_at is None, post.created_at or _min_dt()),
        )
        root_collected = not root.in_reply_to_post_id
        if not root_collected:
            threads_without_root += 1
        participants = list(raw["participants"].values())
        participants.sort(key=lambda item: (-item["post_count"], item["author_username"] or ""))
        reply_refs = raw["reply_refs"]
        thread_authored_replies = sum(
            1 for ref in reply_refs
            if is_target_author(by_id[ref["post_id"]])
        )
        thread_replies_to_target = sum(
            1 for ref in reply_refs
            if ref["parent_post_id"] in by_id and is_target_author(by_id[ref["parent_post_id"]])
        )
        authored_replies += thread_authored_replies
        replies_to_target += thread_replies_to_target
        for ref in reply_refs:
            if not ref["parent_collected"]:
                missing_parents.append(
                    {
                        "post_id": ref["post_id"],
                        "parent_post_id": ref["parent_post_id"],
                        "conversation_id": conversation_id,
                    }
                )
        timestamps = [post.created_at for post in collected if post.created_at is not None]
        thread_list.append(
            {
                "conversation_id": conversation_id,
                "root_post_id": root.post_id,
                "root_collected": root_collected,
                "post_count": len(collected),
                "reply_count": len(reply_refs),
                "authored_replies_by_target": thread_authored_replies,
                "replies_to_target_posts": thread_replies_to_target,
                "quoted_refs": raw["quoted_refs"],
                "reposted_refs": raw["reposted_refs"],
                "participants": participants,
                "started_at": _iso(min(timestamps)) if timestamps else None,
                "last_activity_at": _iso(max(timestamps)) if timestamps else None,
            }
        )
    thread_list.sort(
        key=lambda item: (
            item["started_at"] is None,
            item["started_at"] or "",
            item["conversation_id"] or "",
        )
    )
    return {
        "distinct_conversations": len(thread_list),
        "collected_posts": len(posts),
        "posts_with_reply_parent": sum(1 for post in posts if post.in_reply_to_post_id),
        "authored_replies_by_target": authored_replies,
        "replies_to_target_posts": replies_to_target,
        "threads_with_uncollected_root": threads_without_root,
        "missing_parent_refs": missing_parents,
        "missing_parent_count": len(missing_parents),
        "threads": thread_list,
        "coverage_note": (
            "Conversation analysis considers only posts explicitly collected and stored for this "
            "investigation. Uncollected parents, replies from other users and thread branches are "
            "reported as unavailable — completeness is never claimed."
        ),
    }


def _min_dt() -> Any:
    from datetime import datetime, timezone

    return datetime.min.replace(tzinfo=timezone.utc)
