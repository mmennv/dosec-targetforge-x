# Phase 3 | 16 December 2026

**Live acquisition remains BLOCKED.** The application runs locally. A successful
HTTP status from the local server describes application behavior only.

## Baseline and scope

The existing DoSec project was opened directly. Baseline commit `f910f98`
captures the original implementation after adding exclusions for local secrets,
databases and generated artifacts. No Grailbird files or previous project were
imported. The university proposal's modular collection, evidence attribution,
documented relationships and analyst review requirements guided this work.
Broader multi-platform integration and AI analysis remain outside this module.

The initial 45 tests yielded 42 passes and 3 failures. The affiliation test
lacked a source URL, the integration test required fabricated event times
on affiliations, and SQLite lacked the expected observation column. Tests now
include a source-reference requirement and reject missing provenance.
The fixture remains isolated under pytest. The public-affiliation test now
expects an observation because a source marker cannot confirm employment or a
security issue. A fallback test uses an upstream outage while a separate
regression test checks that rate limiting stops fallback.

## Source audit and capability decision

Compared local source against the existing reference checkout of
[Scweet](https://github.com/Altimis/Scweet/tree/d9165e94cf85f895503aefbb0a3a437e9faba7fa),
v5.9.0. Inspected user_identity.py, models.py, client.py, api_engine.py,
exceptions.py and LICENSE.txt. The engine handles profile and timeline
results, search for users and posts, replies, reposts, follows, media and
continuations. The client also streams pages via iterator wrappers.
The local adapter parses response shapes. It does not run this engine or
stream, request authenticated pages, or implement follower collection.

The existing x-tweet-fetcher-inspired router and error types were retained.
Compared selected error and record definitions in Twikit, media types in
FxEmbed, x-use models and serialization in twitter-scraper-selenium. No new
third-party transport, code copy or runtime dependency was added. Notices
are in THIRD_PARTY_NOTICES.md. Ruff is development-only.

| Capability | Default provider | Scweet-compatible layer |
|---|---|---|
| Profile | BLOCKED | Offline user mapping |
| Posts | BLOCKED | Single page, IDs, cursor, limits, deduplication |
| Individual post | BLOCKED | Offline lookup parser |
| Interactions | BLOCKED | Explicit source references only |
| Media | BLOCKED | Metadata and alt text when returned |
| Public metrics | BLOCKED | Nullable counts, preserves zero |
| Replies | BLOCKED | Conversation parsing only |
| Search | BLOCKED | Offline shape parsing only |

Only `x-live-blocked` is registered. All eight default operations have
supported=false, permitted=false and zero_cost=false. The unregistered
adapter has no configured transport. No requests were made for X account
data. [X's pricing documentation](https://docs.x.com/x-api/getting-started/pricing)
lists charged user and post reads and purchase-linked credit incentives.
No documented free route with permission for this workflow was established.
No paid access, credentials, scraped endpoints or historical data were used.

## Engineering changes

- Validate handles, hosts, paths, optional URL consistency and canonical URLs
  before inserting investigations. Require documented, permitted, supported
  and zero-cost capabilities. Stop collection on access denial or rate limit.
  Partial providers can return a profile without a timeline request.
- Preserve author IDs, explicit flags, missing fields and parser version.
  Classify malformed/error responses and distinguish timeline and profile
  envelopes. Suppress duplicate IDs before limiting. A repeated cursor or
  unresolved short page yields partial coverage. No automatic live multi-page
  transport is implemented.
- SQLite migration v3 keeps earlier ambiguous observation values separately.
  Posts expose published_at and retrieved_at. Edges additionally carry
  observed_at for direct actions with a source time, and verified_at for
  analyst review. Unknown times remain null. See database-schema.md.
- Verify retained bytes and sizes, restrict file paths to their investigation,
  and commit metadata with normalized rows. Suppress derived results on broken
  evidence links. SHA-256 checks retained bytes only. Raw files are written
  before the database transaction, so a database failure may leave unreferenced
  files. Per-field source paths are not recorded for every normalized field.
- Reports distinguish current run counts from cumulative storage. An unresolved
  partial page, one post, no documented post edge, or failed evidence integrity
  prevents a complete report. Generated results include coverage, document
  URL suffixes without fetching documents, Unicode term counts and conservative
  organization-domain checks. Rules generate observations or review candidates.
  Analyst confirmation remains manual. There is no verification editor.
- Dashboard and downloads share a report ID. Blocked PDF output is a status
  record. JSON preserves Unicode. The built-in PDF font escapes unsupported
  code points, so use JSON for exact multilingual text. CSV neutralizes
  spreadsheet formulas. Graph details include evidence references, hash,
  source and timestamps. PNG export uses the rendered canvas.

## Verification

Python 3.12.16, SQLite 3.54.1, Pydantic 2.14.4, Streamlit 1.68.0, FastAPI
0.168.1, Uvicorn 0.58.0 and Ruff 0.17.7 were used.

| Check | Result |
|---|---|
| pytest | 71 passed, including 26 new tests. One Starlette TestClient deprecation warning about httpx |
| Static and imports | compileall, 34 package imports, pip check, git diff --check and Ruff E4/E7/E9/F passed |
| Database | user_version 3, integrity_check ok, no foreign_key_check rows. Legacy migration, idempotence, ambiguous times, isolation and rollback tested in temporary databases |
| FastAPI via HTTP | Health, capabilities, list, detail, report, graph, evidence, verify, retry and all four exports returned 200. Creation returned 201, mismatched URL 422, unknown evidence 404. See api.md |
| Streamlit | All eight pages navigated on empty storage and visually inspected with the blocked request. No browser console errors observed. Local vis-network initialized on an empty graph |
| CLI | Providers and investigation list checked in a shell. Other CLI behavior covered by the test suite |
| Exports | Status-only PDF visually inspected. JSON incomplete, CSV tables header-only, ZIP manifests checked against SHA-256 and byte counts |
| Live | Zero profiles, posts, raw evidence, interactions, nodes, edges and findings. No live intelligence report |

The production database began empty. It contains a single WHO request with a
blocked retry. No fixture entities were written there. Populated graph behavior,
content analysis, finding generation and source-linked evidence were tested
only with isolated software inputs. Populated interactive controls were not
visually verified. A permitted live source and a fresh institutional run remain
necessary before claiming end-to-end success.

## Restart on macOS

Use separate terminals from the project directory. These ports were selected
to avoid conflicts with other local services.

```zsh
cd "/Users/menamohamed/Documents/Default Project/dosec-targetforge-x"
.venv/bin/python -m uvicorn targetforge_x.api.app:create_app --factory --host 127.0.0.1 --port 18672
```

```zsh
cd "/Users/menamohamed/Documents/Default Project/dosec-targetforge-x"
.venv/bin/python -m streamlit run dashboard/app.py --server.address 127.0.0.1 --server.port 18673 --server.headless true --browser.gatherUsageStats false
```

## Files inspected and changed

Reviewed the modified sources below plus the dependency manifests, config.py,
providers/blocked.py, providers/registry.py, evidence/hashing.py, package
entry points, dashboard/static/vis-network.min.js and its license, the provider
assessment, architecture and limitations notes. Run `git diff --stat f910f98 HEAD`
for the exact changes since baseline.

- README.md
- THIRD_PARTY_NOTICES.md
- dashboard/app.py
- dashboard/components/graph_view.py
- docs/api.md
- docs/architecture.md
- docs/database-schema.md
- docs/phase3.md
- pyproject.toml
- targetforge_x/analysis/content.py
- targetforge_x/analysis/exposure.py
- targetforge_x/api/app.py
- targetforge_x/application.py
- targetforge_x/cli.py
- targetforge_x/collection/identity.py
- targetforge_x/collection/normalizer.py
- targetforge_x/collection/service.py
- targetforge_x/evidence/manager.py
- targetforge_x/graph/builder.py
- targetforge_x/models/entities.py
- targetforge_x/providers/base.py
- targetforge_x/providers/routing.py
- targetforge_x/providers/scweet_adapter.py
- targetforge_x/providers/scweet_compat.py
- targetforge_x/providers/scweet_provider.py
- targetforge_x/reporting/builder.py
- targetforge_x/reporting/exporters.py
- targetforge_x/reporting/pdf.py
- targetforge_x/storage/database.py
- tests/fixtures_provider.py
- tests/test_evidence_and_graph.py
- tests/test_phase2_integration.py
- tests/test_phase3.py
- tests/test_pipeline.py
- tests/test_providers.py
- tests/test_scweet_compat.py
