# DoSec TargetForge — X OSINT Module

An evidence-based, defensive X (Twitter) OSINT module for the DoSec TargetForge
project (El Sewedy University of Technology, 2026/2027). It is an independent
project: it does not import or reuse the old TargetForge repository, database,
dashboard, tests, or the Grailbird archive mirror. Phase 2 adapts only
MIT-licensed pure parsing/model/identity code from Scweet v5.9.0 (see
`THIRD_PARTY_NOTICES.md`); no Scweet transport, cookie/session or GraphQL
client is included.

> **Live X collection status: `BLOCKED`.**
> No free, permitted live X data source is configured in this build.
> The official X API is pay-per-use, the public embed timelines are disallowed by
> `robots.txt`, and scraping/unofficial transports are rejected. Every built-in
> investigation therefore records `BLOCKED` with zero accounts, posts, evidence,
> graph nodes or findings. The software pipeline has been tested
> with a **test-only fixture provider**; it can use a genuinely live provider only
> after documented, permitted, zero-cost access is approved and injected through
> `Application.build(extra_providers=[...])`.
>
> Phase-2 `ScweetCompatibleProvider` (`providers/scweet_provider.py`) is a gated,
> **unregistered** boundary around Scweet-adapted pure parsers. Without an
> injected transport attesting `permitted=True`, `verified=True`,
> `zero_cost=True`, it advertises zero capabilities and raises
> `ProviderAccessBlocked`. No live-data test has been or can be run with this
> build; parser tests use inline payloads only.

## Phase 3

See [verification, coverage and remaining limits](docs/phase3.md).

## Quick start (macOS, zsh)

```zsh
cd "/Users/menamohamed/Documents/Default Project/dosec-targetforge-x"

# A dedicated venv is already created in .venv (Python 3.12 from the x_osint conda env).
# To recreate it:
#   ~/miniforge3/envs/x_osint/bin/python -m venv .venv
#   .venv/bin/python -m pip install -r requirements.txt
#   .venv/bin/python -m pip install -e . --no-deps

# 1. Provider capability matrix (shows BLOCKED reasons)
.venv/bin/python -m targetforge_x.cli providers

# 2. Create an investigation (honest BLOCKED result, no fabricated records)
.venv/bin/python -m targetforge_x.cli investigate --username WHO --limit 10

# 3. Inspect it
.venv/bin/python -m targetforge_x.cli list
.venv/bin/python -m targetforge_x.cli show --investigation-id <INVESTIGATION_ID>

# 4. Export JSON, CSV tables (ZIP), evidence bundle (ZIP) and PDF
.venv/bin/python -m targetforge_x.cli report --investigation-id <INVESTIGATION_ID> --format all
.venv/bin/python -m targetforge_x.cli verify-evidence --investigation-id <INVESTIGATION_ID>

# 5. Run the interfaces
.venv/bin/python -m targetforge_x.cli serve-api --port 18672        # FastAPI (docs at /docs)
.venv/bin/python -m targetforge_x.cli serve-dashboard --port 18673  # Streamlit dashboard

# 6. Run the test suite (fixture data stays in temporary dirs only)
.venv/bin/python -m pytest
```

Runtime paths default to `./data` (SQLite DB + raw evidence files) and
`./reports` (generated exports). Override with `--data-dir`, `--db`,
`--reports-dir` or the environment variables in `.env.example`.

## What works vs. what is blocked

| Capability | Status | Notes |
|---|---|---|
| Provider contract, routing, capability matrix | Working | `targetforge_x/providers/`; default router has only `x-live-blocked`; `ScweetCompatibleProvider` is gated and never registered by default |
| Scweet-adapted pure parsing / identity / offline mapping | Working (offline parser-tested only) | `collection/identity.py`, `providers/scweet_compat.py`, `providers/scweet_adapter.py`; no network transport; live-unverified |
| Phase-2 profile/media/timestamp fields | Working | `blue_verified`, `protected`, `identity_verified`, `pinned_post_ids`, `bio_urls`, media `alt_text`, edge `observed_at` persisted, graphed, exported (nullable when absent) |
| Live X profile / posts / post lookup / interactions / media / public metrics / replies / search | **BLOCKED** | No permitted zero-cost transport; see `docs/provider-assessment.md` |
| Investigation pipeline behind the provider contract | Working (tested with a test-only fixture provider) | Normalization, SQLite persistence, deduplication, evidence hashing, graph, analysis, reports |
| Evidence integrity (SHA-256, tamper/missing detection) | Working | `verify-evidence`, API endpoint, dashboard page |
| Relationship graph (6 node types, 9 edge types, evidence metadata) | Working | Empty for blocked runs; interactive vis-network explorer for populated runs |
| Content + exposure analysis | Working | `OBSERVATION`, `POTENTIAL_EXPOSURE`, `CONFIRMED_FINDING`; analyst review required |
| JSON / CSV / evidence ZIP / PDF reporting | Working | Blocked runs produce honest `BLOCKED` exports with header-only CSV tables |
| FastAPI service | Working | No seeded data; 404/422 handled |
| Streamlit dashboard (8 pages) | Working | Honest empty/blocked states everywhere |
| CLI | Working | `providers`, `investigate`, `list`, `show`, `report`, `verify-evidence`, `serve-api`, `serve-dashboard` |

## Deliverables map (17 items)

1. **New source project** — `dosec-targetforge-x/` (no old repo files, DB, tests or Grailbird mirror reused).
2. **Provider contract & typed errors** — `targetforge_x/providers/base.py`.
3. **Provider capability matrix, routing & blocked live provider** — `providers/routing.py`, `providers/blocked.py`, `providers/registry.py`.
4. **Data models & enums** — `targetforge_x/models/entities.py`.
5. **SQLite storage layer** — `targetforge_x/storage/database.py` (per-investigation isolation, composite keys).
6. **Evidence hashing & storage** — `targetforge_x/evidence/` (SHA-256, raw file store, dedupe, verification).
7. **Collection orchestration & normalizer** — `targetforge_x/collection/` (stable entity IDs, evidence-backed interactions).
8. **Relationship graph** — `targetforge_x/graph/builder.py` (Account, Post, Organization, Domain, URL, Media; Authored, Mentions, Replies to, Quotes, Reposts, Links to, Declared organization, Verified affiliation, Has media; every edge carries evidence IDs, source URLs, verification status, category and `observed_at` when a source timestamp is available).
9. **Content analysis** — `targetforge_x/analysis/content.py`.
10. **Exposure analysis & finding classification** — `targetforge_x/analysis/exposure.py` (no scores, rankings or speculative private relationship inference).
11. **Report builder & exporters (JSON, CSV, evidence ZIP, PDF)** — `targetforge_x/reporting/`.
12. **FastAPI API** — `targetforge_x/api/app.py`.
13. **Streamlit dashboard (8 pages) + interactive graph** — `dashboard/app.py`, `dashboard/components/graph_view.py`.
14. **CLI** — `targetforge_x/cli.py`.
15. **Automated tests** — `tests/` (isolated tests; test-only fixture provider is never registered in production).
16. **Documentation, notices & dependencies** — `README.md`, `docs/`, `THIRD_PARTY_NOTICES.md` (full Scweet MIT text and exact adapted files/functions), `requirements.txt`, `pyproject.toml`, `.env.example`, `.gitignore`.
17. **Verified blocked run and limitations** — recorded in the final hand-off; `data/` and `reports/` in the repository are intentionally left empty of fabricated records.

## Project layout

```text
dosec-targetforge-x/
├── targetforge_x/
│   ├── application.py        # composition root shared by CLI/API/dashboard
│   ├── config.py             # paths/settings/schema constants
│   ├── cli.py                # argparse CLI
│   ├── models/               # Pydantic models + enums
│   ├── providers/            # contract, errors, router, blocked provider,
│   │                         # Scweet-compatible pure parser/adapter/gated provider
│   ├── collection/           # orchestration, identity normalization + normalizer
│   ├── storage/              # SQLite repository
│   ├── evidence/             # SHA-256 hashing + raw evidence manager
│   ├── graph/                # graph builder + NetworkX stats
│   ├── analysis/             # content and exposure analysis
│   ├── reporting/            # report builder, JSON/CSV/ZIP/PDF exporters
│   └── api/                  # FastAPI app factory
├── dashboard/
│   ├── app.py                # Streamlit dashboard, 8 pages
│   ├── components/graph_view.py
│   └── static/vis-network.min.js (+ license)
├── docs/                     # architecture, provider assessment, schema, tool reuse, API, limitations
├── tests/                    # pytest suite + test-only fixture provider
├── data/.gitkeep             # runtime SQLite + evidence (empty in repo)
├── reports/.gitkeep          # generated reports (empty in repo)
├── requirements.txt / pyproject.toml
├── THIRD_PARTY_NOTICES.md
└── .env.example / .gitignore
```

## Phase 2 source audit (summary)

| Component | Status |
|---|---|
| Provider contract/router/blocked provider; storage/evidence; normalizer; graph; analysis; reporting; API; dashboard; CLI | Working (exercised by tests/temporary runs) |
| Scweet-compatible handlers (`scweet_compat.py`, `scweet_adapter.py`) | Working offline; parser-tested with inline payloads; **live-unverified** |
| `ScweetCompatibleProvider` | Working gating/blocked behavior; **live-dependent** on an external attested transport that is not bundled |
| Live X profile/posts/search/media/interactions collection | **BLOCKED** externally (no permitted zero-cost transport) |
| `tests/fixtures_provider.py` and fixture expectations | **Fixture-only**, test-only, never in production `data/`/`reports/` |
| `data/` and `reports/` | Runtime storage ignored by Git. See Phase 3 for the blocked check |

## Reporting schema

Reports use `schema_version = "targetforge.x.integration.v1"` with
`report_status` in `BLOCKED`, `FAILED`, `PARTIAL_LIVE_SUCCESS`,
`FULL_LIVE_SUCCESS`, `EVIDENCE_INTEGRITY_FAILED`. `is_complete` is `true`
**only** for a fully collected, evidence-verified live profile + posts run.

## Ethics & legality

This module is for defensive, academic, evidence-based OSINT. It never bypasses
login walls, CAPTCHAs, anti-bot controls, rate limits or platform restrictions,
and it does not use paid APIs, paid credits, paid proxies, cloud brokers or
authenticated scraping. See `docs/limitations.md`.
