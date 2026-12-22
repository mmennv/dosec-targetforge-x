# Architecture

```text
CLI / FastAPI / Streamlit Dashboard
                │
        Application (composition root)
                │
   ┌────────────┼─────────────────────────────┐
   │            │                             │
ProviderRouter  CollectionService        EvidenceManager
   │            │  │                          │
XProvider contract  │                    data/evidence/<inv_id>/<evidence_id>.<ext>
   │            │  └── Normalizer ──> Repository (SQLite)
BlockedXProvider│                        │
(default)       └── Investigation + CollectionRun + entities + interactions
                                         │
                       GraphBuilder ─ Analysis (content/exposure) ─ ReportBuilder
                                         │
                     JSON / CSV(ZIP) / Evidence bundle(ZIP) / PDF
```

## Layers

- **Models (`targetforge_x/models/entities.py`)** — Pydantic v2 models and enums
  (`Investigation`, `CollectionRun`, `Account`, `Post`, `Media`, `Mention`,
  `Affiliation`, `Organization`, `Interaction`, `EvidenceRecord`, `Finding`,
  `ProviderCapabilityReport`, `ProviderHealth`). Statuses:
  `OBSERVATION`, `POTENTIAL_EXPOSURE`, `CONFIRMED_FINDING`.
- **Providers (`targetforge_x/providers/`)** — abstract `XProvider` contract
  (`get_profile`, `get_posts`, `get_post`, `get_supported_interactions`,
  `normalize`, `provenance`, `capabilities`, `health`) with typed errors
  (`ProviderError`, `ProviderAccessBlocked`, `ProviderMalformedResponse`,
  `ProviderRateLimited`, etc.) and ordered `ProviderRouter` that filters on
  `supported and permitted and documented` and additionally `zero_cost`
  unless the run explicitly selects `xfetch-api-v1`. These flags describe
  local capability policy. They cannot establish X authorization or guarantee
  a free request. The registry always registers the permission-gated
  `twscrape` adapter (BLOCKED without an operator approval and
  `TARGETFORGE_TWSCRAPE_ENABLED=1`) plus the blocked sentinel, and registers
  the paid `xfetch-api-v1` relay only when `XFETCH_API_KEY` is present; a key
  alone never enables automatic fallback. Tests use injected providers in
  isolated directories.
  The Scweet-adapted pure response parsers (`scweet_compat`, `scweet_adapter`)
  and the gated `ScweetCompatibleProvider` were moved out of the production
  provider package into `tests/` as offline test support; production code
  never imports or registers them.
- **Collection (`targetforge_x/collection/service.py`)** — validates username
  and limit (1–100), creates the investigation, runs the selected provider, wraps
  `ProviderAccessBlocked` into a recorded `BLOCKED` run, and on successful live
  responses hashes raw payloads, normalizes entities, derives evidence-backed
  interactions and organizations, computes analysis/findings and persists all
  records transactionally with deduplication by stable IDs.
- **Normalizer (`collection/normalizer.py`)** — deterministic entity IDs such as
  `account:x:<id>`, `post:x:<post_id>`, `media:x:<key>`, `domain:<host>`,
  `url:<sha1>`, `organization:org_<slug>`. Username/profile URL normalization
  delegates to `collection/identity.py` (Scweet-adapted 1-15 character handle
  rules and public profile URL parsing). Interactions are derived only from
  explicit observed fields or explicit affiliations, and only when backed by
  evidence. Unverified affiliations do not become edges. Interactions carry
  separate publication, retrieval, supported event and analyst review times.
  Unknown event times remain null. Retrieval is never substituted.
- **Storage (`storage/database.py`)** — SQLite with foreign keys, composite
  `(investigation_id, entity_id)` keys, JSON columns for flexible metadata, and
  short-lived connections. Counts are per investigation, so investigations never
  share or leak records.
- **Evidence (`evidence/`)** — raw response bytes stored under
  `data/evidence/<investigation_id>/`; SHA-256 computed over exact bytes;
  deterministic evidence IDs; tamper/missing/size verification. Exports refuse
  to bundle evidence failing verification.
- **Graph (`graph/builder.py`)** — NetworkX MultiGraph computation plus JSON
  serialization. Node types: `account`, `post`, `organization`, `domain`, `url`,
  `media` (referenced-only entities are marked `placeholder=true` and
  `observed=false`). Edge types: `authored`, `mentions`, `replies_to`, `quotes`,
  `reposts`, `links_to`, `has_media`, `declared_organization`,
  `verified_affiliation`. Each edge carries `evidence_ids`, `source_urls`,
  `verification_status`, `category` (`observed_interaction`,
  `declared_affiliation`, `verified_affiliation`), `observed_at` (`null` when
  the source supplied no timestamp) and `observed_interaction` flag. Account
  nodes expose `blue_verified`, `protected`, `identity_verified`,
  `pinned_post_ids` and `bio_urls`; media nodes expose `alt_text`.
- **Analysis (`analysis/content.py`, `analysis/exposure.py`)** — deterministic,
  transparent summaries (hashtags, domains, mentions, frequent terms, media,
  available public metrics, activity) and conservative findings. No phishing
  susceptibility scoring, no individual vulnerability scores, no target
  rankings. All findings require analyst review.
- **Reporting (`reporting/`)** — `builder.py` assembles the integration report
  (`targetforge.x.integration.v1`), `exporters.py` writes JSON, CSV tables
  (ZIP), an evidence bundle ZIP with SHA-256 manifest, and `pdf.py` renders the
  ReportLab PDF. CSV/interaction/graph-edge outputs include `observed_at`, and
  CSV/PDF accounts and media include the Phase-2 profile/media fields. The
  evidence ZIP refuses to bundle tampered/missing evidence.
- **Interfaces** — FastAPI (`api/app.py`), Streamlit dashboard (`dashboard/`)
  with 10 pages, and CLI (`cli.py`).

## Stored investigation read path

The Streamlit dashboard and FastAPI use the same Application service. Opening
a stored investigation reads local records. EvidenceManager compares file size
and SHA-256, metadata and retained normalized records. ReportBuilder checks
page continuity, entity links, interaction support and scope. When integrity
fails it withholds derived results. Retrieval time never fills a missing
publication time.

For eligible verified xfetch records the read path retains the original graph
and derives a corrected interpretation alongside it. An account must match
the outer author before an authored timeline edge can be assigned to it.
The RT marker supports a text-level origin handle only. A quote flag alone
cannot supply a referenced ID. Mentions in reposts are labelled
`mentioned_in_reposted_content`. A post without text or relationship evidence
can remain unclassified. No corrected edge implies analyst verification.

Existing archive downloads read stored files. Explicit export renders a new
version from a current local report. A missing or mismatched report JSON leaves
its sibling deliverables unclassified. See the [walkthrough](phase15-offline-demo.md).

## Offline follow analysis

The Network Intelligence page reads the selected profile through Application
and opens synthetic-v1 snapshots through NetworkStore. The in-memory
demonstration has a separate identity. For local x-cli exports the Application
uses ImportStore and the x-cli-network-v1 replay path. Both project through
the same directed analytics. See [interoperability](phase17.md).
Incoming and outgoing filters center on the snapshot subject. Mutual pairs
require two observed directions in one window. Shared members are intersections
of explicitly captured lists of the same kind. Degrees and weak and strong
components cover the observed directed subgraph only.

The comparison requires matching investigation, subject, provider, version,
list owners and directions, non-overlapping chronological windows and complete,
consistent coverage. An edge no longer observed does not establish an unfollow.
Community detection and live follow collection are disabled. NetworkBudget
tracks operation, transport, page and credit limits separately. Its blockers
remain unconditional in this release, even with consent and a bounded estimate.

## Status semantics

| Report status | Meaning |
|---|---|
| `BLOCKED` | Default provider refused collection (no permitted zero-cost live X source). Zero records. |
| `FULL_LIVE_SUCCESS` | Profile, at least two distinct posts, a documented post edge and valid evidence. An unresolved partial page prevents completion. |
| `PARTIAL_LIVE_SUCCESS` | Some required live data missing (e.g. profile only). `is_complete=false`. |
| `FAILED` | Collection failed without usable records. |
| `EVIDENCE_INTEGRITY_FAILED` | Stored evidence failed SHA-256 verification. `is_complete=false`. |
