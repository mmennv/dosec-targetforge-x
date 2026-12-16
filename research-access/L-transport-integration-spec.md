# Live Transport Integration Specification

Status: **Specification only — no implementation until authorization exists.**
Date: 17 December 2026.

This document specifies precisely how an officially authorized X data source
(X API v2 under DSA Article 40(12) research access, or an equivalent written
grant) plugs into the existing TargetForge architecture. The specification is
complete; nothing else in the pipeline needs to change.

## 1. Verified integration surfaces (all already implemented and tested)

- `XProvider` abstract contract — `targetforge_x/providers/base.py`
  (`capabilities`, `health`, `get_profile`, `get_posts`, `get_post`,
  `get_supported_interactions`, `normalize`, `provenance`, plus the default
  `collect_username` orchestrator with pagination, deduplication and
  partial-result classification).
- `RawResponse` evidence container — exact captured bytes, `source_url`,
  `endpoint`, `fetched_at`, `content_type`, `http_status`, `request_metadata`,
  `entity_refs`, `representation` (`original_bytes`), `capture_id`.
- `ScweetPayloadTransport` protocol and `ScweetCompatibleProvider`
  (`targetforge_x/providers/scweet_provider.py`) — the gated adapter path for
  Scweet-shaped payloads, attested via `TransportAuthorisation(permitted=True,
  verified=True, zero_cost=True, basis=...)`.
- `ProviderRouter` (`targetforge_x/providers/routing.py`) — selects providers
  whose capabilities are `supported + permitted + documented + zero_cost`.
- `Application.build(extra_providers=[...])` — the single wiring point used by
  CLI, API and Dashboard.

## 2. Recommended integration path for official X API v2

Implement one new class, `XApiV2Provider(XProvider)`, in
`targetforge_x/providers/x_api_v2.py`. No changes to the router, storage,
evidence, graph, analysis, reporting, API or Dashboard are required.

### 2.1 Credential handling (secrets never touch the repository)

- Read at construction time from environment variables only, for example
  `TARGETFORGE_X_BEARER_TOKEN` and `TARGETFORGE_X_ACCESS_BASIS`.
- Never log, store, serialize or embed the token. `request_metadata` must not
  contain the token.
- Repo hygiene: `.env`, `*.pem`, `*.key` are already git-ignored.
- If the token or the authorization basis is absent, `capabilities()` reports
  every capability `supported=False, permitted=False` and `health()` returns
  `BLOCKED` — the provider is simply not registered (see §4).

### 2.2 Capability declaration

With credentials present, declare only what the grant covers:

- `PROFILE` — user lookup by username (`GET /2/users/by/username/:handle`).
- `POSTS` — user timeline (`GET /2/users/:id/tweets`).
- `POST_LOOKUP` — single post (`GET /2/tweets/:id`) if granted.
- `INTERACTIONS` — only explicit references returned by the payloads
  (mentions, `in_reply_to`, quote, repost).
- `PUBLIC_METRICS`, `MEDIA` — only where the grant includes them.

Every declared capability: `supported=True, permitted=True, documented=True,
zero_cost=True` with a reason citing the authorization basis (e.g.,
"Granted under DSA Article 40(12) research access, application reference
[REF]"). `source_kind` = `"official_x_api_v2_dsa_research"`.

### 2.3 Profile mapping (`get_profile`)

`GET /2/users/by/username/{username}` + `user.fields` → map to the existing
`Account` model (`username`, `account_id`, `display_name`, `bio`, `location`,
`website`, `profile_image_url`, `verified`, `verification_type`,
`blue_verified`, `protected`, `identity_verified`, `created_at`, `metrics`).
Wrap the exact response bytes in `RawResponse` with:

- `source_url` = the exact request URL used,
- `endpoint` = `/2/users/by/username/{username}`,
- `fetched_at` = actual UTC retrieval time,
- `content_type` = `application/json`,
- `http_status` = actual status,
- `representation` = `"original_bytes"`.

Return `ProfileFetch(raw=..., account=...)`.

### 2.4 Posts mapping (`get_posts`)

`GET /2/users/{id}/tweets` with `max_results` (10 default, ≤100) and
`pagination_token` → map each post to the existing `Post` model:

- `post_id`, `canonical_url` (`https://x.com/{author}/status/{id}`),
  `created_at` from the payload's `created_at` (never from retrieval time),
  `author_account_id` from the post's `author_id` (post-level, not the
  timeline owner — this preserves repost separation),
  `text`, `lang`, `public_metrics` → `metrics`,
  `in_reply_to_post_id` from `referenced_tweets` type `replied_to`,
  `quoted_post_id` from `referenced_tweets` type `quoted`,
  `reposted_post_id` from `referenced_tweets` type `retweeted`,
  `is_quote`/`is_retweet` flags accordingly,
  `possibly_sensitive`, `conversation_id`,
  `mentions`/`hashtags`/`urls`/`media` from the payload's `entities` /
  `attachments`.

Wrap each page's exact bytes in `RawResponse` (fields as §2.3) and return
`PostsFetch(raw=..., posts=[...], request_cursor=cursor, source_cursor=...,
next_cursor=<meta.next_token or None>, available_count=len(posts),
partial=<len(posts) < max_results>)`. The base `collect_username` already
handles pagination, deduplication, cursor-cycle detection and partial
classification.

### 2.5 Strict author identity

The existing `CollectionService` and `matches_profile_author` logic already
require collected posts to carry the investigated account as author where the
grant returns author-owned timelines; reposted and quoted content keeps its
original author identity. No change needed.

### 2.6 Evidence integration

Everything downstream is automatic: `RawResponse` bytes → SHA-256 content
hash; metadata digest; normalized digest; page-level provenance
(`page_index`, `run_id`, `cursor_in_sha256`, `cursor_out_sha256`); entity refs;
cross-investigation isolation. No change needed.

## 3. Alternative path: authorized Scweet-shaped payloads

If the grant provides GraphQL-shaped public payloads (Scweet envelope), do not
write a new provider class. Implement `ScweetPayloadTransport` (protocol in
`scweet_provider.py`) with an `authorisation()` returning
`TransportAuthorisation(permitted=True, verified=True, zero_cost=True,
basis="<grant reference>")`, and pass it to
`ScweetCompatibleProvider(transport=...)`. The adapter, gating and provenance
are already implemented and tested.

## 4. Wiring (one line at each entry point)

```python
# CLI (targetforge_x/cli.py), API (targetforge_x/api/app.py create_app),
# Dashboard (dashboard/app.py _application):
Application.build(extra_providers=[XApiV2Provider()])
```

The provider must only be registered when the authorization basis (and token)
are actually present in the environment; otherwise `build_default_router`
keeps `x-live-blocked` as the sole provider and the honest BLOCKED state is
preserved.

## 5. Acceptance checklist for the future integration

- [ ] Written grant/approval reference recorded in the provider's capability
      reasons and `TransportAuthorisation.basis`.
- [ ] Token present only in the environment, never in the repository or logs.
- [ ] Bounded live test: one public institutional account, limit ≤ 10.
- [ ] `verify_evidence` passes SHA-256 for every captured response.
- [ ] Graph edges exist only for observed references; empty graph accepted.
- [ ] Full pytest + Ruff + compile + SQLite integrity + FastAPI + Dashboard
      verification pass.
