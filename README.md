# DoSec TargetForge — X OSINT Module

An evidence-based, defensive X (Twitter) OSINT module for the DoSec TargetForge
project (El Sewedy University of Technology, 2026/2027). It is an independent
project: it does not import or reuse the old TargetForge repository, database,
dashboard, tests, or the Grailbird archive mirror. Phase 2 adapted only
MIT-licensed pure parsing/model/identity code from Scweet v5.9.0; those parsers
now live in `tests/` as offline test support with no transport (see
`THIRD_PARTY_NOTICES.md`).

> **Two providers, both gated.**
> - `twscrape` 0.21.1 is the **primary** provider: it runs only when
>   `TARGETFORGE_TWSCRAPE_ENABLED=1` and an explicit, scoped, expiring operator
>   approval file is configured via `TARGETFORGE_TWSCRAPE_APPROVAL`. Every
>   collection is bounded: one page per approved source, up to ten rows per
>   page, up to eight directly referenced tweet lookups, sequential, with a
>   per-operation timeout and an overall time budget. No account rotation, no
>   proxy rotation, no retry storms. The pool database is never auto-discovered
>   and its credentials are never read or exported.
> - `xfetch-api-v1` is an **explicit, budget-approved fallback**. A key
>   (`XFETCH_API_KEY`, never committed) registers the provider, but a key alone
>   never enables fallback: each run must select xfetch and confirm the current
>   maximum charge (profile + one server-bounded `/2` page = limit + 2
>   credits). Unbounded paid endpoints remain blocked.
> - With no provider configured, submissions record an honest `BLOCKED` result
>   with zero accounts, posts, evidence, graph nodes or findings. Scraping,
>   private-account access, unofficial mirrors and cookie-authenticated
>   transports are rejected. No provider is contacted unless the operator
>   explicitly starts a live collection; reopening stored investigations never
>   calls a provider.
>
> Independent X-platform authorization for retained collected data remains an
> open limitation, separate from any API or pool access (see
> [limitations](docs/limitations.md)).

## Phase 15 offline demonstration

Start with the [offline demo and validation guide](docs/phase15-offline-demo.md).
It uses the existing local investigation, a temporary working copy and a
credential-free process. The full suite passed 230 tests on the prepared
workstation. A fresh clone excludes runtime data. Reviewers need the approved
local evidence, database and report files for the historical checks.

## Phase 20 — twscrape (primary provider, live gated)

`twscrape==0.21.1` is installed in an isolated `.venv-twscrape` environment and
its import, API surface and config validation are verified locally. No live X
request was made through the application. The adapter stays permission-gated
until an independently authorized, explicitly approved access method exists;
see [configuration](#twscrape-and-xfetch-configuration) below and the
[compatibility and capability report](docs/phase20-twscrape.md). That report
also documents the read-only online-backup pilot environment, the
`TARGETFORGE_OFFLINE=1` guard and the safe procedure for a later authorized
live pilot using a new disposable investigation.

Conversation intelligence is available through the API: threads, reply
attribution and an evidence-linked conversation graph built only from collected
posts. See [replies and conversations](docs/phase20-conversations.md).

## Phase 20 — React frontend

A React + TypeScript + Vite + Tailwind workspace lives in `frontend/` and talks
to the FastAPI REST API (dev proxy, no CORS setup needed). All nine screens are
wired to real stored data; the Streamlit dashboard remains available as a
fallback until parity is validated. See [the frontend guide](docs/phase20-frontend.md):

```sh
.venv/bin/python -m uvicorn "targetforge_x.api.app:create_app" --factory --host 127.0.0.1 --port 8000
cd frontend && npm install && npm run dev   # http://127.0.0.1:5173
```

## Phase 19.1 — Partial profiles

Open **New Investigation → Import local x-cli files → Partial profile (no numeric ID)**
to review a saved Tier 0 export. Provisional profiles have no network, posts or
numeric identity. See [offline import and guard2](docs/phase19.1.md).

## Phase 19 — Historical x-cli companion (removed)

The optional x-cli subprocess companion and its build/transport guard scripts
were removed. Only historical receipt validation remains for previously
imported local files; the application never executes a companion binary. See
[offline import and guard2](docs/phase19.1.md).

## Phase 18 — Guarded network preflight

**Live follow collection remains blocked.** Open Network Intelligence, select
Live Followers or Live Following and review the proposed IDs-only request.
A configured key cannot authorize a pilot. Stored snapshots and local imports
remain offline. See the [contract audit and safety checks](docs/phase18.md).

## Phase 17 — Local x-cli files

In **New Investigation**, enable **Import local x-cli files** for permitted
v0.5.0 exports. Review the [format matrix and upload guide](docs/phase17.md)
before saving. Use **Local imports** on Profile & Posts, Relationship Graph,
Network Intelligence, Evidence & Provenance or Reports & Export to reopen a
snapshot. Files are stored locally and exports may contain personal data.

## Phase 16B — Offline Network Intelligence

Open **Network Intelligence** to check profile totals and snapshot coverage.
Historical profiles without member lists show **Follow network not collected**.
Choose **Synthetic Demo** to explore fictional directed edges in memory.
Compare demo-1 with demo-2, then select demo-3 to see how partial coverage
blocks comparison. The demo never writes to the selected investigation.
Live follow collection is disabled. See [network storage](docs/database-schema.md#offline-network-snapshots).

## Phase 13

See [Unified OSINT Dashboard & End-to-End Integration](docs/phase13.md) and the
[FastAPI read/write contract](docs/api.md#phase-13-current--readwrite-contract).
The ten Streamlit pages include Overview, New Investigation, Investigation
Details, Profile & Posts, Relationship Graph, Content Intelligence, Findings &
Exposure, Evidence & Provenance, Reports & Export and Network Intelligence.
Read paths never contact a provider. Only a confirmed submission on New Investigation starts live
collection, with idempotency-key, cooldown, request-limit and credit-budget
guards. Reopening stored results spends 0 credits.

## Phase 3

See [verification, coverage and remaining limits](docs/phase3.md).

## twscrape and xfetch configuration

All settings are environment variables or an explicit operator approval file;
nothing is auto-discovered and no credential is read from the pool database.
See `.env.example` for the complete list.

```zsh
# Primary: twscrape (permission-gated). Both variables are required.
export TARGETFORGE_TWSCRAPE_ENABLED=1
export TARGETFORGE_TWSCRAPE_APPROVAL="/absolute/path/to/twscrape-approval.json"
# The isolated twscrape 0.21.1 install must be on the interpreter path:
export PYTHONPATH="$PWD/.venv-twscrape/lib/python3.12/site-packages${PYTHONPATH:+:$PYTHONPATH}"
export TWS_TELEMETRY=0

# Fallback: xfetch. Registers the provider only; never enables auto-fallback.
export XFETCH_API_KEY="<your-key>"
```

The approval file is written by the operator and names the scoped targets,
capabilities, expiry, the local pool database path, and optionally the Account
About and network-review grants. The pool file must be a local private regular
file (mode 0600) with exactly one active, non-proxied account. TargetForge only
inspects aggregate pool health; it never reads cookies, sessions or
credentials from the pool.

## Quick start (macOS, zsh)

```zsh
cd "/Users/menamohamed/Documents/Default Project/dosec-targetforge-x"

# A dedicated venv is already created in .venv (Python 3.12 from the x_osint conda env).
# To recreate it:
#   ~/miniforge3/envs/x_osint/bin/python -m venv .venv
#   .venv/bin/python -m pip install -r requirements.txt
#   .venv/bin/python -m pip install -e . --no-deps

# 1. Provider capability matrix (shows BLOCKED reasons and gates)
.venv/bin/python -m targetforge_x.cli providers

# 2. Submitting without any configured provider records an honest BLOCKED
#    investigation (no provider call). Configure twscrape or xfetch first to
#    collect live data; xfetch runs additionally pass --approved-credits.
.venv/bin/python -m targetforge_x.cli investigate --username WHO --limit 10

# 3. Inspect it
.venv/bin/python -m targetforge_x.cli list
.venv/bin/python -m targetforge_x.cli show --investigation-id <INVESTIGATION_ID>

# 4. Export JSON, CSV tables (ZIP), evidence bundle (ZIP) and PDF
.venv/bin/python -m targetforge_x.cli report --investigation-id <INVESTIGATION_ID> --format all
.venv/bin/python -m targetforge_x.cli verify-evidence --investigation-id <INVESTIGATION_ID>

# 5. Run the interfaces
.venv/bin/python -m uvicorn "targetforge_x.api.app:create_app" --factory --host 127.0.0.1 --port 8000
.venv/bin/python -m targetforge_x.cli serve-dashboard --port 18673  # Streamlit dashboard
cd frontend && npm install && npm run dev                          # React UI → http://127.0.0.1:5173

# 6. Run the test suite (fixture data stays in temporary dirs only)
.venv/bin/python -m pytest
```

Runtime paths default to `./data` (SQLite DB + raw evidence files) and
`./reports` (generated exports). Override with `--data-dir`, `--db`,
`--reports-dir` or the environment variables in `.env.example`. Optional
live-start guards: `TARGETFORGE_MAX_REQUESTS` (default 20, range 1..20),
`TARGETFORGE_CREDIT_BUDGET` (optional, xfetch only),
`TARGETFORGE_LIVE_COOLDOWN_SECONDS` (default 5). Credit balances are read from
retained evidence only and are never refreshed online.

## What works vs. what is blocked

| Capability | Status | Notes |
|---|---|---|
| Provider contract, routing, capability matrix | Working | `targetforge_x/providers/`; router prefers `twscrape` (gated) and never auto-selects `xfetch-api-v1`; blocked sentinel retained for backward compatibility |
| twscrape dataset collection | Working (offline replay-verified; live gated) | profile, about, posts, replies (authored/received), own/context tweets, mentions, media, followers, following, verified followers, referenced tweets; one page per source, ≤10 rows, ≤8 reference lookups, ≤18 operations |
| xfetch fallback collection | Working (offline-verified; requires key + per-run credit approval) | profile + one server-bounded `/2` page (max_results 5–10); explicit `approved_credits = limit + 2`; no auto-fallback |
| Scweet-adapted pure parsing / identity / offline mapping | Working (offline parser-tested only) | moved to `tests/` as offline test support; `collection/identity.py` remains in production; no network transport; live-unverified |
| Phase-2 profile/media/timestamp fields | Working | `blue_verified`, `protected`, `identity_verified`, `pinned_post_ids`, `bio_urls`, media `alt_text`, edge `observed_at` persisted, graphed, exported (nullable when absent) |
| Live X collection | **Gated** | twscrape requires scoped approval + env flag; xfetch requires key + explicit credit approval per run; otherwise honest `BLOCKED` |
| Investigation pipeline behind the provider contract | Working (tested with test-only fixture providers) | Normalization, SQLite persistence, deduplication, evidence hashing, graph, analysis, reports |
| Evidence integrity (SHA-256, tamper/missing detection) | Working | `verify-evidence`, API endpoint, dashboard page |
| Relationship graph (6 node types, 9 edge types, evidence metadata) | Working | Empty for blocked runs; interactive vis-network explorer for populated runs |
| Content + exposure analysis | Working | `OBSERVATION`, `POTENTIAL_EXPOSURE`, `CONFIRMED_FINDING`; analyst review required |
| JSON / CSV / evidence ZIP / PDF reporting | Working | Blocked runs produce honest `BLOCKED` exports with header-only CSV tables |
| FastAPI service | Working | No seeded data; 404/422 handled; collection cancel endpoint for twscrape |
| Streamlit dashboard (10 pages) | Working | Unified workspace over real SQLite/report data; AppTest/component tested |
| React frontend | Working | Username-only investigation, twscrape-first policy check, explicit xfetch fallback with credit confirmation and cancellation |
| CLI | Working | `providers`, `investigate` (with `--approved-credits`), `list`, `show`, `report`, `verify-evidence`, `serve-dashboard` |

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
13. **Streamlit dashboard (10 pages) + interactive graph** — `dashboard/app.py`, `dashboard/components/graph_view.py`.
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
│   ├── providers/            # contract, errors, router, blocked sentinel,
│   │                         # permission-gated twscrape adapter + collection,
│   │                         # explicit xfetch fallback (+ bounded /2 path)
│   ├── collection/           # orchestration, identity normalization + normalizer
│   ├── storage/              # SQLite repository
│   ├── evidence/             # SHA-256 hashing + raw evidence manager
│   ├── graph/                # graph builder + NetworkX stats
│   ├── network/              # offline follow snapshots, evidence and analytics
│   ├── analysis/             # content and exposure analysis
│   ├── reporting/            # report builder, JSON/CSV/ZIP/PDF exporters
│   └── api/                  # FastAPI app factory
├── dashboard/
│   ├── app.py                # Streamlit dashboard, 10 pages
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
| Provider contract/router/blocked sentinel; storage/evidence; normalizer; graph; analysis; reporting; API; dashboard; CLI | Working (exercised by tests/temporary runs) |
| Scweet-compatible handlers (`tests/scweet_compat.py`, `tests/scweet_adapter.py`) | Working offline; parser-tested with inline payloads; **live-unverified**; test support only |
| twscrape adapter + bounded dataset collection | Working offline (replay + pinned-SDK tests); **live gated** behind operator approval and env flag |
| xfetch explicit fallback | Working offline; requires key + per-run credit approval; never auto-selected |
| Live X collection | **Gated** — no permitted live run is auto-triggered; see the two-provider configuration above |
| `tests/fixtures_provider.py` and fixture expectations | **Fixture-only**, test-only, never in production `data/`/`reports/` |
| `data/` and `reports/` | Runtime storage ignored by Git. See Phase 3 for the blocked check |

## Reporting schema

Reports use `schema_version = "targetforge.x.integration.v1"` with
`report_status` in `BLOCKED`, `FAILED`, `PARTIAL_LIVE_SUCCESS`,
`FULL_LIVE_SUCCESS`, `EVIDENCE_INTEGRITY_FAILED`. `is_complete` is `true`
**only** for a fully collected, evidence-verified live profile + posts run
(a twscrape one-page sample run included). Dataset memberships overlap and
are never summed as unique records.

## Ethics & legality

This module is for defensive, academic, evidence-based OSINT. It never bypasses
login walls, CAPTCHAs, anti-bot controls, rate limits or platform restrictions,
and it never rotates accounts or proxies. The gated twscrape adapter performs
bounded, sequential, single-pass reads only when an explicit operator approval
covers the exact target, capabilities and expiry. The
optional xfetch relay uses account credits and requires explicit per-run budget
approval; a key alone never starts or falls back to a paid request.
See `docs/limitations.md`.
