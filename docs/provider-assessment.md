# Provider Assessment and Why Live X Collection Is BLOCKED

The module's built-in provider is `x-live-blocked` (`targetforge_x/providers/blocked.py`).
It declares every capability in the matrix as `supported=false`, `permitted=false`,
`zero_cost=false`, and raises `ProviderAccessBlocked` for every fetch/normalize call.
It performs **zero network requests**.

## Current provider capability matrix

| Provider | Registered by default | Status | Source kind | Notes |
|---|---|---|---|---|
| `x-live-blocked` | Yes | `BLOCKED` | `none` | All 8 capabilities unsupported/not permitted/not zero-cost; zero network calls. |
| `scweet-compatible-adapter` | **No** | `BLOCKED` without an attested transport; `PARTIAL`/`AVAILABLE` only with an explicitly injected transport attesting `permitted=True`, `verified=True`, `zero_cost=True` | `none` when blocked | Pure offline parsing/mapping boundary (`providers/scweet_provider.py`, `scweet_adapter.py`, `scweet_compat.py`). No transport is bundled. |
| `fixture-test-only` (in `tests/`) | No (pytest only) | test-only | `test_fixture_only` | In-memory `.invalid` URLs used solely to test the pipeline in temporary directories. |

No live-capable provider exists in this build. **Genuine live X collection:
BLOCKED** — no live-data test can run without a permitted, verified, zero-cost
transport or written authorisation from X.

## Routes examined and rejected

| Route | Status | Reason |
|---|---|---|
| Official X API v2 (`https://docs.x.com/x-api/getting-started/pricing`) | Documented, **paid** | Pay-per-usage credit model with no free zero-cost read tier; no paid credentials are permitted or configured. |
| Public embed timeline (`syndication.twitter.com`) | **Disallowed** | `https://syndication.twitter.com/robots.txt` returns `User-agent: * / Disallow: /`; it is an undocumented embed service, not a public API. |
| Publish oEmbed (`publish.x.com/oembed`) | **Disallowed for collection** | `https://publish.x.com/robots.txt` returns `User-agent: * / Disallow: /oembed`; documented for embedding only, not automated harvesting. |
| Nitter instances | **Rejected** | Third-party unofficial mirrors; no authorisation; availability/legality unreliable. |
| FxTwitter / FixupX third-party API | **Rejected** | Unofficial broker/relay without permission from X; adds an unvetted data processor. |
| Twikit guest/internal GraphQL | **Rejected** | Internal endpoints with guest-token automation; bypasses intended access controls. |
| Scweet cookie/session scraping transport | **Rejected** | Authenticated cookies and automated scraping; X ToS prohibits scraping without written permission. Only the MIT-licensed pure parsing/model/identity code was adapted, with no transport. |
| x-use browser automation, MCP, posting/DM | **Rejected** | Logged-in automation; X ToS prohibits scraping/crawling without X's express written permission. |
| twitter-scraper-selenium | **Rejected** | Headless browser scraping of X UI; same ToS/robots issues. |
| Paid proxies / scraping credits / clouds | **Rejected** | Explicitly out of scope (no paid services). |

## X Terms of Service

X's Terms of Service prohibit scraping or crawling the services without X's prior
written permission. No written permission or authorised data grant is configured
in this build. Therefore the default router exposes only the blocked provider.

## Scweet-derived adapter status (Phase 2)

- Adapted components are pure functions/data models only:
  `targetforge_x/collection/identity.py`, `targetforge_x/providers/scweet_compat.py`.
- `targetforge_x/providers/scweet_adapter.py` maps already-obtained raw
  `RawResponse` payloads to TargetForge models and hashes the unmodified bytes
  (SHA-256) for provenance. It performs no network I/O.
- `targetforge_x/providers/scweet_provider.py` refuses every fetch unless an
  injected transport attests `permitted`, `verified` and `zero_cost`, and has
  not been registered in `build_default_router()`.
- Tests for these components use inline software-validation payloads and
  in-memory transports in temporary pytest directories. They do **not** prove
  live X collection and are not stored in `data/` or `reports/`.

## How to enable a real provider later

The software is provider-ready. After documented, permitted, zero-cost authorisation
is obtained (for example an approved research data grant or an institutional access
agreement), implement an `XProvider` subclass (or an attested
`ScweetPayloadTransport` for the adapter) that:

1. Declares `supported=True`, `permitted=True`, `zero_cost=True` **only** for
   capabilities actually authorised, with reasons in `capabilities()`.
2. Returns raw responses (`RawResponse`) with real source URLs and timestamps and
   normalized Pydantic models, without fabricating missing fields.
3. Is passed explicitly: `Application.build(extra_providers=[YourProvider()])`.

The router will then skip `x-live-blocked` and use the permitted provider. No
other code changes are required.

## Test-only fixture provider

`tests/fixtures_provider.py` implements the contract with reserved `.invalid`
URLs solely to exercise storage, evidence, graph, analysis, exports, API and CLI
code paths inside pytest temporary directories. It uses `source_kind="test_fixture_only"`,
is never registered by `build_default_router`, and never writes to the project's
`data/` or `reports/` directories.
