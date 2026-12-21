# Phase 20 · React frontend foundation

React + TypeScript + Vite + Tailwind CSS v4 + Cytoscape.js + React Router 7.
The frontend talks to the FastAPI backend only through the REST API; it never
contacts a provider directly, never sees credentials and never fabricates data.

## Run

```sh
# Terminal 1 — API (serves the stored SQLite/evidence data)
.venv/bin/python -m uvicorn "targetforge_x.api.app:create_app" \
  --factory --host 127.0.0.1 --port 8000

# Terminal 2 — frontend (proxies /api and /health to 127.0.0.1:8000)
cd frontend
npm install        # first time only
npm run dev        # http://127.0.0.1:5173

# Production build (type-check + bundle)
cd frontend
npm run build      # emits frontend/dist
```

The Vite dev server proxies `/api` and `/health` to the backend, so no CORS
configuration is needed in development. Production deployments can serve
`frontend/dist` statically and point it at the same-origin API.

## Screens (all wired to real stored data)

| Route | Screen | Data source |
| --- | --- | --- |
| `/` | Dashboard | `/investigations`, `/credits`, `/capabilities` |
| `/new` | New Investigation | `/preflight`, `POST /investigations` with explicit confirm |
| `/providers` | Provider Management | `/capabilities` (status + reasons per capability) |
| `/investigations/:id/detail` | Investigation Details | `/report` |
| `/investigations/:id/profile` | Unified Account Profile | `/profiles` |
| `/investigations/:id/posts` | Posts Explorer | `/posts` (corrected classifications, metrics, media) |
| `/investigations/:id/conversations` | Replies & Conversations | `/conversations` |
| `/investigations/:id/network` | Network Intelligence | `/graph`, `/conversations`, `/network` |
| `/investigations/:id/evidence` | Evidence Center | `/evidence`, `POST .../evidence/verify` |
| `/investigations/:id/reports` | Reports | `/reports` (read-only download links) |

The three graph modes are independent: Content Graph (corrected / original /
comparison), Conversation Graph, Follow Network (blocked live status + offline
snapshots when present). Cytoscape renders collected nodes solid and referenced
placeholders dashed; every edge and node exposes its evidence IDs, source URLs
and full technical JSON on selection.

## Honest states (verified against the stored database)

- `@black1hp`: 18 content-graph nodes / 17 edges (matches the historical
  content graph), 10 posts, 2 evidence records, 1 account — rendered live.
- Follow Network: "Follower member lists not collected" + the blocked pilot
  status — no synthetic edges are ever built from follower counts.
- Provider Management lists `x-live-blocked` and the permission-gated
  `twscrape` adapter with per-capability supported/permitted/zero-cost flags.

## Design note

The visual layer currently uses a neutral analyst palette defined as CSS
tokens in `src/styles.css`. The reference design description will be applied
as a single token/component pass; screens and data wiring do not depend on it.

## Verification

- `npm run build` (tsc + vite) passes.
- Backend suite (475 tests) covers the new `/conversations` and `/network`
  endpoints; the frontend was exercised in a real browser against the live
  API on every screen listed above.
