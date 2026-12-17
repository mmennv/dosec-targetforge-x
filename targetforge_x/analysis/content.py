"""Transparent content and activity observations (no black-box inference)."""

from __future__ import annotations

import re
from collections import Counter
from datetime import datetime
from typing import Any, Iterable
from urllib.parse import urlsplit

from ..models import Account, Post

STOPWORDS = {
    "about", "after", "again", "against", "also", "and", "are", "because", "been", "before",
    "being", "between", "both", "but", "can", "could", "did", "does", "doing", "down", "during",
    "each", "few", "for", "from", "further", "had", "has", "have", "having", "her", "here",
    "hers", "herself", "him", "himself", "his", "how", "into", "its", "itself", "just", "more",
    "most", "not", "now", "off", "once", "only", "other", "our", "ours", "ourselves", "out",
    "over", "own", "same", "she", "should", "some", "such", "than", "that", "the", "their",
    "theirs", "them", "themselves", "then", "there", "these", "they", "this", "those", "through",
    "too", "under", "until", "very", "was", "were", "what", "when", "where", "which", "while",
    "who", "whom", "why", "will", "with", "would", "you", "your", "yours", "yourself",
    "yourselves", "http", "https", "www", "com", "org", "net",
}
TOKEN_RE = re.compile(r"[^\W\d_][\w'-]{3,}")
METRIC_KEYS = (
    "like_count",
    "reply_count",
    "repost_count",
    "quote_count",
    "bookmark_count",
    "impression_count",
)


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


def analyze_content(accounts: Iterable[Account], posts: Iterable[Post]) -> dict[str, Any]:
    """Summarise observable hashtags, domains, mentions, terms and coverage gaps."""

    accounts = list(accounts)
    posts = list(posts)

    hashtags: Counter[str] = Counter()
    domains: Counter[str] = Counter()
    mentions: Counter[str] = Counter()
    term_counts: Counter[str] = Counter()
    media_types: Counter[str] = Counter()

    document_refs = []
    for post in posts:
        for url in post.urls:
            try:
                path = urlsplit(url).path.lower()
            except ValueError:
                continue
            if path.endswith((".pdf", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx")):
                document_refs.append({"post_id": post.post_id, "url": url,
                                      "evidence_id": post.evidence_id, "basis": "URL suffix only"})
        for hashtag in post.hashtags:
            clean = hashtag.lstrip("#").strip()
            if clean:
                hashtags[clean] += 1
                term_counts[clean.casefold()] += 1
        for domain in post.domains:
            if domain:
                domains[domain] += 1
        for mention in post.mentions:
            label = mention.username or mention.user_id
            if label:
                mentions[label] += 1
        for media in post.media:
            media_types[media.media_type or "unknown"] += 1
        text = re.sub(r"https?://\S+|[@#]\w+", " ", post.text or "", flags=re.I)
        for match in TOKEN_RE.findall(text):
            token = match.casefold().strip("'-")
            if token and token not in STOPWORDS and not token.startswith("https"):
                term_counts[token] += 1

    metric_summary: dict[str, dict[str, int]] = {}
    for key in METRIC_KEYS:
        values = [post.metrics[key] for post in posts if key in post.metrics and post.metrics[key] is not None]
        if values:
            metric_summary[key] = {
                "posts_with_metric": len(values),
                "sum": int(sum(values)),
                "min": int(min(values)),
                "max": int(max(values)),
            }

    timestamps = [post.created_at for post in posts if post.created_at is not None]
    sorted_timestamps = sorted(timestamps)
    known_verified = [a.verified for a in accounts if a.verified is not None]

    return {
        "total_accounts": len(accounts),
        "document_references": document_refs,
        "total_posts": len(posts),
        "hashtag_counts": [
            {"hashtag": key, "count": value} for key, value in hashtags.most_common(25)
        ],
        "domain_counts": [{"domain": key, "count": value} for key, value in domains.most_common(25)],
        "mention_counts": [{"mention": key, "count": value} for key, value in mentions.most_common(25)],
        "topic_terms": [
            {"term": key, "count": value, "basis": "hashtag_or_text_term"}
            for key, value in term_counts.most_common(25)
        ],
        "media_summary": {
            "attachments": sum(media_types.values()),
            "posts_with_media": sum(1 for post in posts if post.media),
            "by_type": dict(sorted(media_types.items())),
            "with_alt_text": sum(bool(m.alt_text) for p in posts for m in p.media),
            "with_duration": sum(m.duration_millis is not None for p in posts for m in p.media),
        },
        "metric_summary": metric_summary,
        "activity_summary": {
            "total_posts": len(posts),
            "posts_with_timestamp": len(timestamps),
            "note_tweets": sum(post.text_source == "note_tweet" for post in posts),
            "extended_tweets": sum(post.text_source == "extended_tweet" for post in posts),
            "distinct_conversations": len({p.conversation_id for p in posts if p.conversation_id}),
            "earliest_post_at": _iso(sorted_timestamps[0]) if sorted_timestamps else None,
            "latest_post_at": _iso(sorted_timestamps[-1]) if sorted_timestamps else None,
            "posts_with_links": sum(1 for post in posts if post.urls),
            "posts_with_hashtags": sum(1 for post in posts if post.hashtags),
            "posts_that_are_replies": sum(
                1 for post in posts if post.in_reply_to_post_id is not None
            ),
            "posts_that_quote": sum(
                1 for post in posts if post.quoted_post_id is not None or post.is_quote is True
            ),
            # A repost is any post the source marks as reused content: an explicit
            # reposted_post_id, an is_retweet flag, or "RT @" prefixed text.
            "posts_that_are_reposts": sum(
                1 for post in posts
                if post.reposted_post_id is not None or post.is_retweet is True
                or bool(post.text and post.text.lstrip().startswith("RT @"))
            ),
            "posts_with_explicit_repost_id": sum(
                1 for post in posts if post.reposted_post_id is not None
            ),
            "posts_that_are_reposts_of_quotes": sum(
                1 for post in posts
                if (post.reposted_post_id is not None or post.is_retweet is True
                    or bool(post.text and post.text.lstrip().startswith("RT @")))
                and (post.quoted_post_id is not None or post.is_quote is True)
            ),
            "reposts_without_explicit_origin_id": sum(
                1 for post in posts
                if post.reposted_post_id is None and (
                    post.is_retweet is True
                    or bool(post.text and post.text.lstrip().startswith("RT @"))
                )
            ),
            "accounts_with_verified_true": sum(1 for value in known_verified if value is True),
            "accounts_with_verified_false": sum(1 for value in known_verified if value is False),
            "accounts_with_verified_unknown": len(accounts) - len(known_verified),
        },
        "notes": [
            "Topic terms are simple token/hashtag frequencies, not semantic or AI classifications.",
            "Metrics are summarised only where the source explicitly returned them.",
        ],
    }
