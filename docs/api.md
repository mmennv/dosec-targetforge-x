# FastAPI Reference

Run: `.venv/bin/python -m targetforge_x.cli serve-api --port 18672`
Interactive docs: `http://127.0.0.1:18672/docs`

| Method | Path | Description |
|---|---|---|
| GET | `/health` | Service status, schema version, provider health matrix. |
| GET | `/api/v1/capabilities` | Full provider capability matrix and health. |
| POST | `/api/v1/investigations` | Body `{username, limit?, target_url?, scope?, provider_id?}`. Validates input (422 on invalid), runs collection attempt, returns `investigation`, `run`, `counts`, `capability_matrix`, `report_url`. Returns 201. |
| GET | `/api/v1/investigations` | List investigations with per-investigation record counts. |
| GET | `/api/v1/investigations/{id}` | Full integration report (`targetforge.x.integration.v1`). |
| GET | `/api/v1/investigations/{id}/report` | Same as above. |
| GET | `/api/v1/investigations/{id}/graph` | Graph nodes, edges, metadata. |
| GET | `/api/v1/investigations/{id}/evidence` | Evidence records and integrity summary. |
| GET | `/api/v1/investigations/{id}/evidence/{evidence_id}` | Raw stored bytes (404 for missing record, 409 for failed integrity). |
| POST | `/api/v1/investigations/{id}/evidence/verify` | Re-hash evidence; returns `status` = `VERIFIED` / `FAILED` / `NOT_APPLICABLE_NO_EVIDENCE`. |
| POST | `/api/v1/investigations/{id}/collect` | Re-run collection for an existing investigation (deduplicated). |
| GET | `/api/v1/investigations/{id}/export?format=json\|csv\|zip\|pdf` | Download export. `csv` is a ZIP of CSV tables; `zip` is the evidence bundle. |

Errors: `404` for unknown investigation/evidence, `422` for validation or invalid
parameters, `500` for unexpected export failures. No endpoint seeds data; blocked
investigations return honest empty reports and exports.

Phase-2 report fields include account `blue_verified`, `protected`,
`identity_verified`, `pinned_post_ids`, `bio_urls`; media `alt_text`; and
interaction/graph edge `observed_at` (nullable). CSV exports include the same
fields, and `/api/v1/capabilities` still lists only the default
`x-live-blocked` provider. The Scweet-compatible provider is never registered
by the API's default application factory.

Phase 3 accepts a handle or public profile URL in the username field and
cross-checks a separate target_url if present. Reports include coverage,
validation_context and separate published_at, retrieved_at, observed_at and
verified_at fields where applicable. ZIP export returns 409 on failed integrity.
