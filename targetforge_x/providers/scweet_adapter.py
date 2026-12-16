"""Scweet-compatible raw payload adapter (offline mapping, no transport).

This adapter consumes raw ``RawResponse`` payloads that were obtained elsewhere
through a permitted source and maps them into TargetForge's versioned Pydantic
models via the Scweet-adapted pure parser in ``scweet_compat.py``. It never
performs network requests, never reads cookies/tokens and never invokes
Scweet's authenticated GraphQL client.

See THIRD_PARTY_NOTICES.md for the Scweet MIT attribution.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any, Iterable, Optional

from ..models import (
    Account,
    Affiliation,
    Media,
    Mention,
    Organization,
    Post,
    utc_now,
)
from .base import (
    NormalizedBundle,
    ProviderCollection,
    ProviderMalformedResponse,
    Provenance,
    RawResponse,
)
from .scweet_compat import (
    ScweetTweetPage,
    ScweetTweetRecord,
    ScweetUserRecord,
    extract_conversation_tweets,
    extract_profile_tweets,
    extract_search_tweets,
    extract_tweet_lookup,
    extract_user_batch,
    extract_user_result,
    parse_profile_payload,
    parser_metadata,
)

PARSER_NAME = "scweet_compat"
PARSER_VERSION = "5.9.0-adapted.1"

_TIMELINE_KINDS = {
    "profile_timeline",
    "profile_media",
    "profile_replies",
    "search",
    "conversation",
    "lookup",
}


def decode_json_object(raw: RawResponse) -> dict[str, Any]:
    """Decode a RawResponse JSON object with a stable provider error."""

    if not isinstance(raw, RawResponse):
        raise ProviderMalformedResponse("Expected a RawResponse container")
    if not isinstance(raw.body, (bytes, bytearray)):
        raise ProviderMalformedResponse("RawResponse.body must be bytes")
    try:
        payload = json.loads(bytes(raw.body).decode("utf-8"))
    except Exception as exc:
        raise ProviderMalformedResponse(f"Invalid JSON payload: {exc}") from exc
    if not isinstance(payload, dict):
        raise ProviderMalformedResponse("JSON payload must be an object")
    return payload


def _unique(values: Iterable[Optional[str]]) -> list[str]:
    result: list[str] = []
    for value in values:
        if value and value not in result:
            result.append(value)
    return result


class ScweetPayloadAdapter:
    """Map Scweet-compatible payload records to TargetForge models."""

    parser_name = PARSER_NAME
    parser_version = PARSER_VERSION

    # ------------------------------------------------------------------
    # Parsing
    # ------------------------------------------------------------------
    def parse_profile_record(self, raw: RawResponse, *, fallback_username: str = "") -> ScweetUserRecord:
        payload = decode_json_object(raw)
        try:
            return parse_profile_payload(payload, fallback_username=fallback_username)
        except ValueError as exc:
            raise ProviderMalformedResponse(str(exc)) from exc

    def parse_post_page(
        self,
        raw: RawResponse,
        *,
        kind: str = "profile_timeline",
        focal_tweet_id: str = "",
    ) -> ScweetTweetPage:
        if kind not in _TIMELINE_KINDS:
            raise ProviderMalformedResponse(
                f"Unsupported post payload kind {kind!r}; expected one of {sorted(_TIMELINE_KINDS)}"
            )
        payload = decode_json_object(raw)
        if kind in {"profile_timeline", "profile_media", "profile_replies"}:
            page = extract_profile_tweets(payload)
        elif kind == "search":
            page = extract_search_tweets(payload)
        elif kind == "conversation":
            page = extract_conversation_tweets(payload, focal_tweet_id=focal_tweet_id)
        else:  # lookup
            records = extract_tweet_lookup(payload)
            page = ScweetTweetPage(records=records, cursor=None)
        if kind in {"profile_timeline", "profile_media", "profile_replies"} and not page.records:
            # Distinguish a genuinely empty timeline from an unrelated JSON object.
            result = payload.get("data", {}).get("user", {}).get("result", {}) if isinstance(payload.get("data"), dict) and isinstance(payload["data"].get("user"), dict) else {}
            result = result if isinstance(result, dict) else {}
            if "timeline" not in result and "timeline_v2" not in result:
                raise ProviderMalformedResponse(
                    "Payload does not contain timeline instructions for this post kind"
                )
        elif kind == "search" and not page.records:
            data = payload.get("data") if isinstance(payload.get("data"), dict) else {}
            if "search_by_raw_query" not in data:
                raise ProviderMalformedResponse(
                    "Payload does not contain data.search_by_raw_query"
                )
        elif kind == "conversation" and not page.records:
            data = payload.get("data") if isinstance(payload.get("data"), dict) else {}
            if "threaded_conversation_with_injections_v2" not in data:
                raise ProviderMalformedResponse(
                    "Payload does not contain threaded_conversation_with_injections_v2"
                )
        elif kind == "lookup":
            data = payload.get("data") if isinstance(payload.get("data"), dict) else {}
            if "tweetResult" not in data:
                raise ProviderMalformedResponse("Payload does not contain data.tweetResult")
        return page

    # ------------------------------------------------------------------
    # Mapping to TargetForge models
    # ------------------------------------------------------------------
    def account_from_user(
        self,
        record: ScweetUserRecord,
        *,
        provider: str,
        collected_at: Optional[Any] = None,
        source_url: Optional[str] = None,
        evidence_id: Optional[str] = None,
        fallback_username: str = "",
        affiliations: Optional[Iterable[Affiliation]] = None,
    ) -> Account:
        username = record.username or fallback_username or None
        metrics: dict[str, int] = {}
        for attr, key in (
            ("followers_count", "followers_count"),
            ("following_count", "following_count"),
            ("statuses_count", "post_count"),
            ("favourites_count", "favourites_count"),
            ("media_count", "media_count"),
            ("listed_count", "listed_count"),
        ):
            value = getattr(record, attr)
            if value is not None:
                metrics[key] = value
        missing = list(record.missing_fields)
        if not username and "username" not in missing:
            missing.append("username")
        canonical = f"https://x.com/{username}" if username else None
        return Account(
            account_id=record.user_id,
            username=username,
            display_name=record.name,
            bio=record.description,
            website=record.url,
            location=record.location,
            organization_references=[],
            affiliations=list(affiliations or []),
            metrics=metrics,
            verified=record.verified,
            verification_type=record.verification_type,
            profile_image_url=record.profile_image_url,
            banner_url=record.profile_banner_url,
            blue_verified=record.blue_verified,
            protected=record.protected,
            identity_verified=record.identity_verified,
            pinned_post_ids=list(record.pinned_tweet_ids),
            bio_urls=list(record.description_urls),
            created_at=record.created_at,
            source_url=source_url or canonical,
            collected_at=collected_at or utc_now(),
            provider=provider,
            evidence_id=evidence_id,
            missing_fields=missing,
        )

    def post_from_tweet(
        self,
        record: ScweetTweetRecord,
        *,
        provider: str,
        collected_at: Optional[Any] = None,
        evidence_id: Optional[str] = None,
        author_account_id: Optional[str] = None,
        author_username: Optional[str] = None,
        source_url: Optional[str] = None,
        account: Optional[Account] = None,
    ) -> Post:
        resolved_username = author_username or record.user.screen_name or None
        resolved_account_id = author_account_id
        if account is not None:
            matches_id = bool(
                record.author_user_id
                and account.account_id
                and str(record.author_user_id) == str(account.account_id)
            )
            matches_name = bool(
                resolved_username
                and account.username
                and resolved_username.casefold() == account.username.casefold()
            )
            if matches_id or matches_name:
                resolved_account_id = resolved_account_id or account.account_id
                resolved_username = resolved_username or account.username

        metrics: dict[str, int] = {}
        for attr, key in (
            ("likes", "like_count"),
            ("comments", "reply_count"),
            ("retweets", "repost_count"),
            ("quotes", "quote_count"),
            ("bookmarks", "bookmark_count"),
            ("views", "impression_count"),
        ):
            value = getattr(record, attr)
            if value is not None:
                metrics[key] = value

        mentions: list[Mention] = []
        seen_mentions: set[tuple[Optional[str], Optional[str]]] = set()
        for mention in record.mention_records:
            key = (mention.user_id, mention.username.casefold() if mention.username else None)
            if key in seen_mentions:
                continue
            seen_mentions.add(key)
            mentions.append(Mention(user_id=mention.user_id, username=mention.username))
        for username in record.mentions:
            key = (None, username.casefold())
            if key in seen_mentions:
                continue
            if any(m.username and m.username.casefold() == username.casefold() for m in mentions):
                continue
            seen_mentions.add(key)
            mentions.append(Mention(username=username))

        canonical = record.tweet_url or (
            f"https://x.com/{resolved_username}/status/{record.tweet_id}"
            if resolved_username and record.tweet_id
            else None
        )
        post_source_url = source_url or canonical
        quoted_id = record.quoted_tweet_id or (
            record.quoted_tweet.tweet_id if record.quoted_tweet else None
        )
        reposted_id = record.retweeted_tweet_id or (
            record.retweeted_tweet.tweet_id if record.retweeted_tweet else None
        )
        missing = list(record.missing_fields)
        if not resolved_username and "author_username" not in missing:
            missing.append("author_username")
        if not post_source_url:
            missing.append("source_url")
        media = [
            Media(
                media_key=item.media_key,
                media_type=item.media_type,
                url=item.url,
                preview_url=item.preview_url,
                width=item.width,
                height=item.height,
                variants=list(item.variants),
                alt_text=item.alt_text,
                source_url=post_source_url,
            )
            for item in record.media.items
        ]
        return Post(
            post_id=record.tweet_id,
            canonical_url=canonical,
            author_account_id=resolved_account_id,
            author_username=resolved_username,
            text=record.text,
            created_at=record.created_at,
            collected_at=collected_at or utc_now(),
            provider=provider,
            lang=record.lang,
            conversation_id=record.conversation_id,
            hashtags=list(record.hashtags),
            urls=list(record.urls),
            domains=[],
            mentions=mentions,
            media=media,
            metrics=metrics,
            in_reply_to_post_id=record.in_reply_to_tweet_id,
            quoted_post_id=quoted_id,
            reposted_post_id=reposted_id,
            source_url=post_source_url,
            evidence_id=evidence_id,
            missing_fields=_unique(missing),
        )

    # ------------------------------------------------------------------
    # High-level helpers
    # ------------------------------------------------------------------
    def normalize_profile(
        self,
        raw: RawResponse,
        *,
        provider: str,
        fallback_username: str = "",
    ) -> tuple[ScweetUserRecord, Account]:
        record = self.parse_profile_record(raw, fallback_username=fallback_username)
        account = self.account_from_user(
            record,
            provider=provider,
            collected_at=raw.fetched_at,
            fallback_username=fallback_username,
        )
        return record, account

    def normalize_posts(
        self,
        raw: RawResponse,
        *,
        provider: str,
        kind: str = "profile_timeline",
        focal_tweet_id: str = "",
        account: Optional[Account] = None,
        limit: Optional[int] = None,
    ) -> list[Post]:
        page = self.parse_post_page(raw, kind=kind, focal_tweet_id=focal_tweet_id)
        records = page.records[:limit] if limit is not None else page.records
        return [
            self.post_from_tweet(
                record,
                provider=provider,
                collected_at=raw.fetched_at,
                account=account,
            )
            for record in records
        ]

    def build_collection(
        self,
        profile_raw: RawResponse,
        posts_raw: RawResponse,
        *,
        provider: str,
        fallback_username: str = "",
        kind: str = "profile_timeline",
        focal_tweet_id: str = "",
        limit: Optional[int] = None,
        organizations: Iterable[Organization] = (),
        limitations: Iterable[str] = (),
    ) -> ProviderCollection:
        _, account = self.normalize_profile(
            profile_raw, provider=provider, fallback_username=fallback_username
        )
        page = self.parse_post_page(posts_raw, kind=kind, focal_tweet_id=focal_tweet_id)
        records = page.records[:limit] if limit is not None else page.records
        posts = [
            self.post_from_tweet(
                record,
                provider=provider,
                collected_at=posts_raw.fetched_at,
                account=account,
            )
            for record in records
        ]
        base_limitations = [
            (
                f"Parsed offline by {PARSER_NAME} {PARSER_VERSION} (Scweet-adapted); "
                "the adapter performs no network requests and its raw payload must "
                "come from a permitted source."
            )
        ]
        return ProviderCollection(
            provider=provider,
            account=account,
            organizations=list(organizations),
            posts=posts,
            profile_raw=profile_raw,
            posts_raw=posts_raw,
            next_cursor=page.cursor,
            limitations=_unique([*base_limitations, *limitations]),
        )

    def normalize_bundle(self, raw: RawResponse, *, provider: str) -> NormalizedBundle:
        """Map one raw payload in any supported shape (used by ``normalize``)."""

        payload = decode_json_object(raw)
        limitations = [
            (
                f"Parsed offline by {PARSER_NAME} {PARSER_VERSION} (Scweet-adapted); "
                "no network transport was invoked."
            )
        ]
        if extract_user_result(payload) is not None:
            record, account = self.normalize_profile(raw, provider=provider)
            return NormalizedBundle(
                provider=provider,
                accounts=[account],
                organizations=[],
                limitations=limitations,
            )
        data = payload.get("data") if isinstance(payload.get("data"), dict) else {}
        if "search_by_raw_query" in data:
            records = extract_search_tweets(payload)
            return NormalizedBundle(
                provider=provider,
                posts=[
                    self.post_from_tweet(record, provider=provider, collected_at=raw.fetched_at)
                    for record in records.records
                ],
                limitations=limitations,
            )
        if "threaded_conversation_with_injections_v2" in data:
            records = extract_conversation_tweets(payload)
            return NormalizedBundle(
                provider=provider,
                posts=[
                    self.post_from_tweet(record, provider=provider, collected_at=raw.fetched_at)
                    for record in records.records
                ],
                limitations=limitations,
            )
        if "tweetResult" in data:
            records = extract_tweet_lookup(payload)
            return NormalizedBundle(
                provider=provider,
                posts=[
                    self.post_from_tweet(record, provider=provider, collected_at=raw.fetched_at)
                    for record in records
                ],
                limitations=limitations,
            )
        if "users" in data and isinstance(data.get("users"), list):
            accounts = [
                self.account_from_user(
                    record,
                    provider=provider,
                    collected_at=raw.fetched_at,
                )
                for record in extract_user_batch(payload)
            ]
            return NormalizedBundle(
                provider=provider, accounts=accounts, limitations=limitations
            )
        if "user" in data and isinstance(data.get("user"), dict):
            records = extract_profile_tweets(payload)
            if records.records:
                return NormalizedBundle(
                    provider=provider,
                    posts=[
                        self.post_from_tweet(
                            record, provider=provider, collected_at=raw.fetched_at
                        )
                        for record in records.records
                    ],
                    limitations=limitations,
                )
        raise ProviderMalformedResponse(
            "Raw payload did not match a supported profile/timeline/search/conversation/lookup shape"
        )

    def provenance(
        self,
        raw: RawResponse,
        *,
        provider: str,
        notes: Iterable[str] = (),
    ) -> Provenance:
        if not isinstance(raw, RawResponse):
            raise ProviderMalformedResponse("Expected a RawResponse container")
        if not isinstance(raw.body, (bytes, bytearray)):
            raise ProviderMalformedResponse("RawResponse.body must be bytes")
        return Provenance(
            provider=provider,
            source_url=raw.source_url,
            endpoint=raw.endpoint,
            fetched_at=raw.fetched_at,
            http_status=raw.http_status,
            content_type=raw.content_type,
            content_sha256=hashlib.sha256(bytes(raw.body)).hexdigest(),
            notes=_unique(
                [
                    f"Offline provenance computed by {PARSER_NAME} {PARSER_VERSION}; "
                    "hash covers unmodified provider bytes.",
                    *notes,
                ]
            ),
        )

    @staticmethod
    def parser_metadata() -> dict[str, str]:
        return parser_metadata()
