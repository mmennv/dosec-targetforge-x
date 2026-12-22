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

from targetforge_x.models import (
    Account,
    Affiliation,
    Media,
    Mention,
    Organization,
    Post,
    PostReference,
    ProfileEntities,
    utc_now,
)
from targetforge_x.providers.base import (
    NormalizedBundle,
    PostsFetch,
    ProviderError,
    ProviderCollection,
    ProviderMalformedResponse,
    ProviderAccessBlocked,
    ProviderRateLimited,
    ProviderUpstreamDown,
    ProviderNotFound,
    Provenance,
    RawResponse,
)
from .scweet_compat import (
    ScweetTweetPage,
    ScweetTweetRecord,
    ScweetUserRecord,
    dedupe_tweets,
    extract_conversation_tweets,
    extract_profile_tweets,
    extract_search_tweets,
    extract_tweet_lookup,
    extract_user_batch,
    extract_user_result,
    parse_profile_payload,
    parse_tweet_result,
    parse_user_result,
    parser_metadata,
)

# Exactly one documented, page-bounded callback, never a combined client result.
SCWEET_ROWS = "scweet-5.x-rows/utf-8-json"
PARSER_NAME = "scweet_compat"
PARSER_VERSION = parser_metadata()["version"]

_TIMELINE_KINDS = {
    "profile_timeline",
    "profile_media",
    "profile_replies",
    "search",
    "conversation",
    "lookup",
}


def _decode_json(raw: RawResponse) -> Any:
    """Decode a RawResponse JSON object with a stable provider error."""

    if not isinstance(raw, RawResponse):
        raise ProviderMalformedResponse("Expected a RawResponse container")
    if raw.http_status == 408:
        raise ProviderUpstreamDown("Source request timed out", code="request_timeout")
    if raw.http_status == 429:
        raise ProviderRateLimited("Rate limited by source")
    if raw.http_status in (401, 403):
        raise ProviderAccessBlocked("Access denied by source")
    if raw.http_status == 404:
        raise ProviderNotFound("Source record unavailable")
    if raw.http_status is not None and raw.http_status >= 500:
        raise ProviderUpstreamDown("Source unavailable")
    if raw.http_status is not None and not 200 <= raw.http_status < 300:
        raise ProviderMalformedResponse("Unexpected HTTP status")
    if not isinstance(raw.body, (bytes, bytearray)):
        raise ProviderMalformedResponse("RawResponse.body must be bytes")
    try:
        payload = json.loads(bytes(raw.body).decode("utf-8"))
    except Exception as exc:
        raise ProviderMalformedResponse(f"Invalid JSON payload: {exc}") from exc
    return payload


def decode_json_object(raw: RawResponse) -> dict[str, Any]:
    payload = _decode_json(raw)
    if not isinstance(payload, dict):
        raise ProviderMalformedResponse("JSON payload must be an object")
    if payload.get("errors"):
        raise ProviderMalformedResponse("Source returned errors, payload may be incomplete")
    return payload


def _parsed_nodes(raw: RawResponse) -> list[dict[str, Any]]:
    """Read the retained Scweet serialization, never treating row.raw as wire bytes.

    Scweet defaults absent counters and flags to zero/false. Only the embedded
    source nodes are used to establish observations and missing fields.
    """
    rows = _decode_json(raw)
    if not isinstance(rows, list) or any(
        not isinstance(row, dict) or not isinstance(row.get("raw"), dict) or not row["raw"]
        for row in rows
    ):
        raise ProviderMalformedResponse("Expected page-bounded Scweet rows with source nodes")
    return [row["raw"] for row in rows]


def _unique(values: Iterable[Optional[str]]) -> list[str]:
    result: list[str] = []
    for value in values:
        if value and value not in result:
            result.append(value)
    return result


def _references(root: ScweetTweetRecord) -> list[PostReference]:
    """Keep second-hop metadata separate from the collected author's actions."""
    result: list[PostReference] = []

    def visit(record: ScweetTweetRecord, via: str | None = None) -> None:
        path = {root.tweet_id, record.tweet_id}
        reply = record.in_reply_to_tweet_id
        if reply not in path and (reply or record.in_reply_to_user_id or record.in_reply_to_user):
            result.append(PostReference(
                kind="reply", post_id=reply, via_post_id=via,
                author_account_id=record.in_reply_to_user_id, author_username=record.in_reply_to_user,
            ))
        for kind, target, child in (
            ("quote", record.quoted_tweet_id, record.quoted_tweet),
            ("repost", record.retweeted_tweet_id, record.retweeted_tweet),
        ):
            target = target or (child.tweet_id if child else None)
            if not target or target in path:
                continue
            if child and child.tweet_id and child.tweet_id != target:
                child = None
            result.append(PostReference(
                kind=kind, post_id=target, via_post_id=via,
                author_account_id=child.author_user_id if child else None,
                author_username=child.user.screen_name if child else None,
                published_at=child.created_at if child else None,
            ))
            if via is None and child and child.tweet_id == target:
                visit(child, target)

    visit(root)
    return result


class ScweetPayloadAdapter:
    """Map Scweet-compatible payload records to TargetForge models."""

    parser_name = PARSER_NAME
    parser_version = PARSER_VERSION

    # ------------------------------------------------------------------
    # Parsing
    # ------------------------------------------------------------------
    def parse_profile_record(self, raw: RawResponse, *, fallback_username: str = "") -> ScweetUserRecord:
        if not isinstance(raw, RawResponse):
            raise ProviderMalformedResponse("Expected a RawResponse container")
        try:
            if raw.serialization == SCWEET_ROWS:
                nodes = _parsed_nodes(raw)
                if len(nodes) != 1:
                    raise ValueError("Expected one profile source node")
                record = parse_user_result(nodes[0])
            else:
                record = parse_profile_payload(decode_json_object(raw))
            if not record.user_id and not record.username:
                raise ValueError("Profile has no source identity")
            return record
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
        if not isinstance(raw, RawResponse):
            raise ProviderMalformedResponse("Expected a RawResponse container")
        if raw.serialization == SCWEET_ROWS:
            records = [parse_tweet_result(node) for node in _parsed_nodes(raw)]
            if any(not record.tweet_id for record in records):
                raise ProviderMalformedResponse("Missing source post ID")
            return ScweetTweetPage(records=dedupe_tweets(records))
        payload = _decode_json(raw)
        if not isinstance(payload, dict):
            raise ProviderMalformedResponse("JSON payload must be an object")
        errors = bool(payload.get("errors"))
        if errors and not isinstance(payload.get("data"), dict):
            raise ProviderMalformedResponse("Source returned errors without data")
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
            def has_instructions(key: str) -> bool:
                wrapper = result.get(key)
                timeline = wrapper.get("timeline") if isinstance(wrapper, dict) else None
                return isinstance(timeline, dict) and isinstance(timeline.get("instructions"), list)

            if not any(has_instructions(key) for key in ("timeline", "timeline_v2")):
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
        if errors:
            if not page.records:
                raise ProviderMalformedResponse("Source returned errors without usable posts")
            page = page.model_copy(update={"incomplete": True})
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
        # A requested handle alone cannot establish a returned profile identity.
        username = record.username or None
        metrics: dict[str, int] = {}
        for attr, key in (
            ("followers_count", "followers_count"),
            ("following_count", "following_count"),
            ("statuses_count", "post_count"),
            ("favourites_count", "favourites_count"),
            ("media_count", "media_count"),
            ("listed_count", "listed_count"),
            ("normal_followers_count", "normal_followers_count"),
            ("fast_followers_count", "fast_followers_count"),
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
            profile_entities=ProfileEntities(
                bio_mentions=[Mention(user_id=m.user_id, username=m.username) for m in record.bio_mentions],
                bio_hashtags=list(record.bio_hashtags),
                bio_links=record.bio_links, website_links=record.website_links,
            ),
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
        resolved_username = record.user.screen_name
        resolved_account_id = record.author_user_id
        # Only complete an identity when at least one source field agrees.
        if resolved_account_id and resolved_account_id == author_account_id:
            resolved_username = resolved_username or author_username or None
        elif (not resolved_account_id and resolved_username and author_username
              and resolved_username.casefold() == author_username.casefold()):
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
            if matches_id or (matches_name and not resolved_account_id):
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
        references = _references(record)
        direct = {ref.kind: ref.post_id for ref in references if ref.via_post_id is None}
        quoted_id = direct.get("quote")
        reposted_id = direct.get("repost")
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
                duration_millis=item.duration_millis, aspect_ratio=item.aspect_ratio,
                source_status_id=item.source_status_id, source_user_id=item.source_user_id,
                alt_text=item.alt_text,
                source_url=post_source_url,
            )
            for item in record.media.items
        ]
        if not record.tweet_id:
            raise ProviderMalformedResponse("Missing post ID")
        return Post(
            post_id=record.tweet_id,
            canonical_url=canonical,
            author_account_id=resolved_account_id,
            author_username=resolved_username,
            text=record.text,
            text_source=record.text_source,
            references=references,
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
            in_reply_to_post_id=direct.get("reply"),
            possibly_sensitive=record.possibly_sensitive,
            is_quote=True if quoted_id else record.explicit_quote_flag,
            is_retweet=True if record.is_retweet else None,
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
        if limit is not None and (type(limit) is not int or not 1 <= limit <= 100):
            raise ValueError("limit must be between 1 and 100")
        records = page.records[:limit if limit is not None else 100]
        return [
            self.post_from_tweet(
                record,
                provider=provider,
                collected_at=raw.fetched_at,
                account=account,
            )
            for record in records
        ]

    def normalize_page(
        self, raw: RawResponse, *, provider: str, limit: int, cursor: str | None = None,
        continuation: str | None = None, account: Account | None = None,
        kind: str = "profile_timeline", focal_tweet_id: str = "",
    ) -> PostsFetch:
        """Keep the source cursor even when a transport supplies its own continuation."""
        try:
            if type(limit) is not int or not 1 <= limit <= 100:
                raise ProviderMalformedResponse("Invalid page limit")
            page = self.parse_post_page(raw, kind=kind, focal_tweet_id=focal_tweet_id)
            if continuation is not None and (not isinstance(continuation, str) or not continuation.strip()):
                raise ProviderMalformedResponse("Invalid continuation cursor")
            token = continuation or page.cursor
            stalled = bool(token and token == cursor)
            posts = [
                self.post_from_tweet(record, provider=provider, collected_at=raw.fetched_at,
                                     account=account)
                for record in page.records[:limit]
            ]
            raw.request_metadata["parser"] = self.parser_metadata()
            return PostsFetch(
                raw=raw, posts=posts, request_cursor=cursor, source_cursor=page.cursor,
                next_cursor=None if stalled else token,
                available_count=len(page.records),
                error_code="cursor_stalled" if stalled else "incomplete_page" if page.incomplete else None,
                partial=stalled or page.incomplete or bool(token and len(posts) < limit),
            )
        except (ValueError, TypeError, OverflowError) as exc:
            error = ProviderMalformedResponse("Unusable source page")
            if isinstance(raw, RawResponse):
                error.response = raw
            raise error from exc
        except ProviderError as exc:
            if isinstance(raw, RawResponse):
                exc.response = raw
            raise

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
        if limit is not None and (type(limit) is not int or not 1 <= limit <= 100):
            raise ValueError("limit must be between 1 and 100")
        page = self.normalize_page(posts_raw, provider=provider, limit=limit or 100,
                                   account=account, kind=kind, focal_tweet_id=focal_tweet_id)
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
            posts=page.posts,
            pages=[page],
            profile_raw=profile_raw,
            posts_raw=posts_raw,
            next_cursor=page.next_cursor,
            partial=page.partial or bool(profile_raw.serialization or posts_raw.serialization),
            limitations=_unique([*base_limitations, *limitations]),
        )

    def normalize_bundle(self, raw: RawResponse, *, provider: str) -> NormalizedBundle:
        """Map one raw payload in any supported shape (used by ``normalize``)."""

        if raw.serialization == SCWEET_ROWS:
            raise ProviderMalformedResponse("Specify profile or post page for parsed Scweet rows")
        payload = decode_json_object(raw)
        limitations = [
            (
                f"Parsed offline by {PARSER_NAME} {PARSER_VERSION} (Scweet-adapted); "
                "no network transport was invoked."
            )
        ]
        result = extract_user_result(payload)
        if result and ("timeline" in result or "timeline_v2" in result):
            return NormalizedBundle(
                provider=provider, posts=self.normalize_posts(raw, provider=provider),
                limitations=limitations,
            )
        if result is not None:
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
                    for record in records.records[:100]
                ],
                limitations=limitations,
            )
        if "threaded_conversation_with_injections_v2" in data:
            records = extract_conversation_tweets(payload)
            return NormalizedBundle(
                provider=provider,
                posts=[
                    self.post_from_tweet(record, provider=provider, collected_at=raw.fetched_at)
                    for record in records.records[:100]
                ],
                limitations=limitations,
            )
        if "tweetResult" in data:
            records = extract_tweet_lookup(payload)
            return NormalizedBundle(
                provider=provider,
                posts=[
                    self.post_from_tweet(record, provider=provider, collected_at=raw.fetched_at)
                    for record in records[:100]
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
                for record in extract_user_batch(payload)[:100]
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
                        for record in records.records[:100]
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
            representation=raw.representation,
            serialization=raw.serialization,
            content_sha256=hashlib.sha256(bytes(raw.body)).hexdigest(),
            notes=_unique(
                [
                    f"Offline provenance computed by {PARSER_NAME} {PARSER_VERSION}; "
                    f"hash covers {raw.representation}.",
                    "Original network bytes unavailable." if raw.serialization else None,
                    *notes,
                ]
            ),
        )

    @staticmethod
    def parser_metadata() -> dict[str, str]:
        return parser_metadata()
