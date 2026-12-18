# Database Schema (SQLite)

Created automatically at `data/targetforge_x.sqlite3` (or `TARGETFORGE_DB_PATH`).
The database starts empty; no sample records are seeded.

| Table | Primary key | Purpose |
|---|---|---|
| `investigations` | `investigation_id` | Target username (normalized, no `@`), requested limit, status, provider, optional profile URL and scope notes, timestamps. |
| `collection_runs` | `run_id` | Each attempt, linked to an investigation; provider, status, error code/message, per-run counts, limitations JSON. |
| `evidence` | `evidence_id` | Raw response record: provider, source URL, endpoint, retrieved time, HTTP status/type, SHA-256, byte size, stored relative path, entity refs and missing fields. |
| `accounts` | `(investigation_id, record_key)` | Normalized public profile fields; metrics, affiliations, organization references and missing fields as JSON; Phase-2 columns `blue_verified`, `protected`, `identity_verified`, `pinned_post_ids_json`, `bio_urls_json`. |
| `posts` | `(investigation_id, post_id)` | Normalized post fields, text, timestamps, metrics, hashtags, URLs, domains, mentions, media and missing fields as JSON. |
| `media` | `(investigation_id, post_id, media_key)` | Media metadata attached to posts (type, URL, preview, variants, dimensions, `alt_text`). |
| `organizations` | `(investigation_id, organization_id)` | Materialized from explicit affiliations: name, domains, account IDs, verification status, evidence IDs, source URLs. |
| `interactions` | `(investigation_id, interaction_id)` | Evidence-backed edges: source/target entity IDs, relationship type, verification status, evidence IDs, source URLs and `observed_at` (when a source timestamp is available). |
| `findings` | `(investigation_id, finding_id)` | Analysis findings with classification (`OBSERVATION` / `POTENTIAL_EXPOSURE` / `CONFIRMED_FINDING`), evidence IDs, source URLs, recommendation, limitations, analyst-review flag. |

Notes:

- Every entity table is scoped by `investigation_id`; the same account or post
  can exist in two investigations without sharing rows.
- Foreign keys are enabled per connection (`PRAGMA foreign_keys=ON`).
- JSON columns store lists/objects (metrics, affiliations, mentions, media, etc.)
  and are decoded by the repository.
- Writes are transactional via `Repository.transaction()`.
- `Repository.initialize()` is idempotent and applies additive column migrations
  (`ALTER TABLE ... ADD COLUMN`) via `PRAGMA table_xinfo` for databases created
  before Phase 2, preserving existing rows; missing new values remain `NULL` or
  empty JSON lists rather than being invented.
- Evidence files live outside SQLite at `data/evidence/<investigation_id>/<evidence_id>.<extension>`
  (relative path recorded in `evidence.stored_path`); path traversal is rejected
  when resolving files.

## Phase 3 migration

SQLite user_version 3 keeps ambiguous pre-upgrade observation times in
legacy_observed_at. Unknown event times stay NULL. The published_at,
retrieved_at (posts) and verified_at (interactions) aliases are generated
columns over the original v1 values. Inspect them with PRAGMA table_xinfo.
SQLite 3.31 or newer is required. Findings have a nullable verified_at.

## Response provenance and normalization

Version 4 links each captured page to its run and index. The evidence row
records the representation, serialization, page trace and metadata SHA-256.
The repository checks investigation ownership before linking evidence.

Version 5 adds accounts.profile_entities_json, posts.text_source,
posts.references_json and media.duration_millis, aspect_ratio_json,
source_status_id and source_user_id. Missing lists and objects default to
empty containers. Other new fields remain NULL for older records.

For new pages, request_metadata_json.normalized_sha256_v1 maps entity IDs
to digests of normalized records including embedded media. The report
builder checks these alongside the original file and metadata digests.
Historical evidence is never rehashed as if it had this coverage.

## Offline network snapshots

The version 6 migration runs during repository initialization.
Four empty tables extend existing databases without backfilling follow data.

- network_snapshots stores scope, time window and a SHA-256 manifest.
- network_accounts keys identities by investigation, snapshot and stable account ID.
- network_pages stores synthetic response bytes, trace, cursor fingerprints and
  separate content, metadata and normalized SHA-256 digests. Ordinals start at
  one for each owner and direction.
- follow_observations records one follower-to-followed assertion per supporting
  page and pair. Composite foreign keys scope both endpoints and the page.
  Unknown follow and observation timestamps remain NULL.

The network-v1 verifier replays raw pages and checks the manifest and every
stored row before projection. These hashes detect changes relative to the
stored digests. They do not authenticate the source against a party able to
rewrite the database and recompute every hash. The legacy evidence chain,
content graph and investigation exports stay separate.

## Local file imports

Version 7 adds import_snapshots and import_files in the same transaction.
The independent import_<subject ID> namespace keeps files out of live
investigations, their evidence chains, synthetic demonstrations and credit
accounting. A composite key scopes each original BLOB and its three digests
to the declared subject and content-derived snapshot. A normalized JSON
report and its canonical digest are stored together. Loading replays the
files and rejects drift before showing graphs or exports. No backfill.

## Version 8 · one-page network pilot

The network_attempts table reserves a unique subject and direction before HTTP.
Its consent digest covers the exact proposed scope and review. Reserved, timed
out and withheld attempts cannot be retried. Recorded responses reference the
same investigation and network snapshot. A pilot receipt inside snapshot_json
binds the profile evidence, endpoint, limit, review, request ID, charge, balance
and outcome to replay. Legacy snapshots omit this field from serialization.
Content investigations and local imports are never backfilled or reclassified.
