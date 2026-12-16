# Tool Reuse, Modifications and Licensing

Full license texts and evaluated commits are in `THIRD_PARTY_NOTICES.md`.

## Adopted / adapted

| Project | License | What was used | What was changed |
|---|---|---|---|
| `Scweet` v5.9.0 | MIT | Pure response-shape parsing, intermediate record models and public profile handle/URL normalization (`Scweet/user_identity.py`, `Scweet/models.py`, pure helpers in `Scweet/api_engine.py`). | Adapted into `collection/identity.py` and `providers/scweet_compat.py` as transport-free Pydantic parsing with `None`-preserving missing fields, `missing_fields` reporting, UTC timestamps and media detail. Added `providers/scweet_adapter.py` (model mapping + offline SHA-256 provenance) and `providers/scweet_provider.py` (gated, not registered by default). Removed/rejected all HTTP, cookie/session, account-pool, proxy, manifest, queue, CLI and retry code from Scweet. |
| `x-tweet-fetcher` | MIT | Provider error hierarchy and ordered router/fallback structure (`src/xtf/exceptions.py`, `src/xtf/router.py`). | Removed third-party/browser transports. Added mandatory `permitted`/`supported`/`zero_cost` capability gating, `ProviderAccessBlocked`, `ProviderMalformedResponse`, and per-cause failure reporting. |
| `vis-network` 9.1.9 | MIT | Bundled `dashboard/static/vis-network.min.js` for the interactive relationship graph. | Wrapped in `dashboard/components/graph_view.py` with search, type/category filters, detail panel, observed timestamp, evidence/source display, JSON/PNG export, empty-state honesty. |

## Reviewed for design/field coverage only (no code copied)

| Project | License | Use |
|---|---|---|
| `Twikit` | MIT | Error taxonomy and user/tweet/pagination object layout review; guest-token/internal GraphQL transport rejected. |
| `FxEmbed` | MIT | Post/media/profile field-schema review (`src/types/types.d.ts`); third-party API/relay rejected. |
| `x-use` | MIT | Research-workflow and evidence/source field review; authenticated browser automation, MCP and posting/DM rejected. |
| `twitter-scraper-selenium` | MIT | Profile/tweet field and CSV export layout reference; Selenium scraping rejected. |

## What Scweet compatibility does and does not include

- **Included:** pure payload parsers for profile, profile timeline (and
  `timeline_v2`), search timeline, conversation, tweet lookup, follow/reposter/
  search-users and user batches; pure handle/profile-URL normalization; an
  offline adapter that maps parsed records into TargetForge `Account`, `Post`,
  `Media`, `Mention` models; and a capability-gated provider wrapper that
  advertises **nothing** unless an injected transport is explicitly attested as
  `permitted=True`, `verified=True`, `zero_cost=True`.
- **Not included:** any live X client, cookie/session store, account leasing,
  proxies, transaction IDs, manifest/worker queue, retry/cooldown loop, CLI or
  third-party relay. The built-in provider remains `x-live-blocked`, and
  `ScweetCompatibleProvider` is not returned by `build_default_router()`.
- **Validation only:** parser/adapter tests use small inline payloads in
  `tests/test_scweet_compat.py`; they are software-validation data, not live X
  records, and never populate `data/` or `reports/`.

## Runtime libraries

Pydantic v2, NetworkX, ReportLab, FastAPI, Uvicorn, Streamlit, pandas, HTTPX
(tests only) and pytest are used as dependencies, not vendored into the source.
The project does not reuse any code, data, schema or tests from the old
TargetForge repository or the Grailbird archive mirror.
