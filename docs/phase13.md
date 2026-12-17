# Phase 13 — Unified OSINT Dashboard & End-to-End Integration

Phase 13 turns the existing backend (SQLite repository, evidence store, graph,
analysis, reporting, FastAPI service and provider router) into one Streamlit
workspace. No demo-only data layer exists: every page reads the same
`Application` / `build_report` model used by the CLI and FastAPI.

## Pages

| Page | What it shows | Source |
|---|---|---|
| A. Overview | Investigation counts, status mix chart, selected-investigation summary, all stored investigations, recorded credit snapshot. | `Application.investigation_summaries()`, `credit_ledger()` |
| B. New Investigation | Username normalization, post limit, provider selection, scope summary, credit estimate, last-known balance, credit warning, permitted scope, separate "Open stored (0 credits)" actions for existing same-username results, explicit confirmed start form. | `credit_preflight()`, `investigate(..., idempotency_key=...)` |
| C. Investigation Details | Status, scope, workflow states, collection runs, limitations, recorded credit usage. | `report()` |
| D. Profile & Posts | Public profile fields, returned metrics, real posts table, corrected classification counts, per-post detail, provenance. | `report()` |
| E. Relationship Graph | Interactive vis-network graph, corrected/original/comparison toggle, edge attribution notes, evidence index. | `graph_bundle()` / bundled vis-network |
| F. Content Intelligence | Activity timeline, classifications, mentions, hashtags, domains, terms, returned metric summary. | `report()["analysis"]["content"]` |
| G. Findings & Exposure | Only evidence-backed findings with classification badges and analyst-review state. | `report()["findings"]`, `analysis.exposure` |
| H. Evidence & Provenance | SHA-256 verification table, byte sizes, hashes, paths, page metadata, local re-verification button, coverage and limitations. | `report()["evidence"]`, `verify_evidence()` |
| I. Reports & Export | Existing report versions grouped by report ID; direct downloads of JSON/CSV ZIP/PDF/Bundle ZIP; explicit local regeneration button. | `report_artifacts()`, `report_artifact_path()`, `export()` |

The selected investigation is kept in `st.session_state["selected_investigation"]`
and persists across page changes and reruns. If it is missing or invalid, the
first stored investigation is selected. Reopening stored results never calls a
provider and spends 0 credits.

## Read/write contract

**Read-only (never contact a provider, never spend credits):**

- `GET /api/v1/investigations`, `/api/v1/investigations/{id}`, `/report`
- `GET /api/v1/investigations/{id}/profiles`, `/posts`, `/analysis`, `/findings`
- `GET /api/v1/investigations/{id}/graph?mode=corrected|original|comparison`
- `GET /api/v1/investigations/{id}/evidence`
- `GET /api/v1/investigations/{id}/reports` — lists existing local artifacts (`regenerated: false`)
- `GET /api/v1/investigations/{id}/reports/{artifact_path}` — streams an existing artifact; traversal rejected
- `GET /api/v1/credits`, `/api/v1/investigations/{id}/credits`, `/api/v1/preflight`
- `POST /api/v1/investigations/{id}/evidence/verify` — local re-hash/reference check only

**Local write (no provider call):**

- `GET /api/v1/investigations/{id}/export?format=json|csv|zip|pdf` writes fresh export files under `reports/<id>/`, preserving historical versions.
- Dashboard "Generate fresh local exports" button calls `Application.export()` explicitly; reruns list existing artifacts and never regenerate automatically.

**Collection-triggering (guarded, explicit only):**

- `POST /api/v1/investigations` (`idempotency_key` optional) and
  `POST /api/v1/investigations/{id}/collect`.
- Streamlit only calls `Application.investigate()` when the confirmed form on
  "New Investigation" is submitted. Reruns, page switches, sidebar changes,
  checkbox changes and report downloads never launch collection.
- Local guards live in `CollectionService._live_guard` and apply only when the
  selected provider is actually live (`source_kind != "test_fixture_only"`):
  idempotency key lookup, per-username cooldown, configurable request cap and
  credit budget. A rejected live start returns HTTP 409 with
  `{code, message}` (`live_limits_rejected`, `duplicate_live_request`,
  `live_cooldown_active`) and makes no provider call.
- The dashboard keeps one idempotency key per form context and rotates it only
  after a submission is processed; it also blocks a second submission while a
  request is in flight in the same session.

## Credits and budgets

- Credit observations are read from retained response metadata/body only
  (`collection.credit_usage`). The balance is never refreshed by a network call.
- `credit_ledger` counts only requests from investigations whose retained
  evidence integrity status is `VERIFIED`.
- For live xfetch collection the estimate is explicitly
  `Estimate unavailable` (`status: "unknown"`,
  `depends_on_returned_items: true`), because billing depends on returned
  items. A historical observation may be shown as reference only, never as an
  estimate for a new request.
- Blocked selections and the isolated test fixture provider estimate 0 credits.
- Environment controls (read by `get_settings`):
  - `TARGETFORGE_MAX_REQUESTS` (default `2`, range `1..20`) — bounds provider
    requests per live collection (profile consumes one request; timeline pages
    are bounded by the remainder).
  - `TARGETFORGE_CREDIT_BUDGET` (optional integer) — local budget gate. It
    cannot be enforced as an exact cap for item-priced requests; the preflight
    says so explicitly.
  - `TARGETFORGE_LIVE_COOLDOWN_SECONDS` (default `5`, range `0..3600`).

## Launch

```zsh
cd "/Users/menamohamed/Documents/Default Project/dosec-targetforge-x"
.venv/bin/python -m targetforge_x.cli serve-api --port 18672
.venv/bin/python -m targetforge_x.cli serve-dashboard --port 18673
```

Direct Streamlit entry: `.venv/bin/python -m streamlit run dashboard/app.py --server.address 127.0.0.1 --server.port 18673`.
Optional live source: set `XFETCH_API_KEY` in the environment (never commit it).
Without it the default router stays `BLOCKED`.

## Offline validation (`tests/test_phase13_dashboard_api.py`)

Tests copy the local historical database/evidence/reports (`inv_d8ed12dd86e8`)
into temporary directories, monkeypatch `XFetchProvider._request` to raise and
count calls, and assert zero provider requests throughout. Verified facts from
the historical investigation:

- status `FULL_LIVE_SUCCESS`, complete, integrity `VERIFIED`
- 1 account, 10 posts, 27 interactions, 1 finding, 2 evidence records
- corrected classification: original 0 / repost 5 / quote 1 / repost_of_quote 4 / reply 0
- corrected graph: 27 nodes (13 account, 14 post), 27 edges
  (`authored:10, mentioned_in_reposted_content:3, quotes:5, reposts:9`),
  `edge_verification: derived_interpretation`; original graph 27/27 with
  `authored:10, mentions:12, quotes:5`
- one finding: `OBSERVATION: Public profile metadata is observable for @jack`
- evidence `ev_3186fe31be1977421f14bc1270eaf4d7` and
  `ev_b60adcec5b956f24c5d6285333e50dc1` both verify
- credits: 42 charged, latest remaining 937, two requests (21 + 21)
- existing corrected JSON/CSV ZIP/PDF/Bundle ZIP artifacts download without
  regeneration; explicit local regeneration creates four new files while old
  hashes remain unchanged

Dashboard validation uses `streamlit.testing.v1.AppTest` component/API tests
(all nine pages, navigation, selection persistence, rerun safety, explicit
regeneration, no network). **No browser-based visual inspection was performed**
in this environment, so pixel-level layout/responsiveness is not claimed.

Other offline checks: full `pytest`, `ruff check .`,
`python -m compileall targetforge_x dashboard tests`, SQLite
`PRAGMA integrity_check`, secret scan for `XFETCH_API_KEY` values in responses,
reports and evidence.

## Remaining limits

- Repost origin post ID/user ID is not available from the xfetch timeline
  schema (text-level `RT @handle:` only); it stays annotated, never fabricated.
- Independent X-platform authorization for retained xfetch-derived data remains
  an open research/legal question, separate from xfetch API access.
- A recorded credit balance can be stale; it is shown with its observation
  timestamp/provider and is never refreshed automatically.
- Live recurring/background collection is not implemented; collection requires
  an explicit user action.
- The historical `reports/inv_d8ed12dd86e8/` directory is retained untouched;
  dashboard downloads read existing files only.
