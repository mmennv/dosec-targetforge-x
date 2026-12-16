# A. One-Page Project Summary

**Project:** DoSec TargetForge — X OSINT Module
**Institution:** El Sewedy University of Technology (Graduation Project, 2026/2027)
**Team:** DoSec
**Date:** 17 December 2026

## What the project is

DoSec TargetForge is a defensive, evidence-based OSINT (Open-Source
Intelligence) graduation project. Its X module implements a fully auditable
pipeline that transforms a public X username or profile URL into a structured,
evidence-backed intelligence report:

```
Public X Username
  → Genuine Public Profile
  → Multiple Genuine Public Posts
  → Documented Interactions (mentions, replies, quotes, reposts)
  → Verifiable Evidence (per-response SHA-256 provenance)
  → Relationship Graph (account / post / organization / domain / url / media)
  → Content & Organizational Exposure Analysis
  → Intelligence Report (JSON / CSV / ZIP / PDF)
```

## What already exists (software)

- Scweet-compatible response normalization and identity parsing (MIT-attributed
  pure parsing only; no unauthorized transport).
- SQLite Schema v5 with idempotent migrations.
- Per-response evidence provenance with three-layer SHA-256 verification
  (content, metadata, normalized record digests).
- Evidence-backed relationship graph; edges exist only when supported by
  evidence from the same investigation. Mentions never imply friendship or
  employment.
- Separation of `source_published_at` (event time), `retrieved_at` (fetch time)
  and `analyst_verified_at` (analyst review time). Retrieval time is never
  substituted for an unknown event time.
- FastAPI backend, eight-page Streamlit dashboard, CLI.
- JSON, CSV, ZIP and PDF exports with integrity manifests.
- 140 automated software tests, Ruff and compilation checks passing.

## What is missing (the single blocker)

**Genuine live X data.** The current build performs zero live collection: the
only built-in provider is explicitly blocked, because no free and authorized
acquisition path exists yet. The official X API v2 is pay-per-usage (no free
tier), and scraping without written permission is prohibited by X's Terms of
Service. The pipeline is therefore fully implemented and tested with an
isolated test-only fixture provider, but it has not been validated against
live X data.

## What this application package asks for

Minimum necessary **public** X data for a bounded set of public accounts
(username-based profile lookup, multiple recent public posts, pagination,
available public interaction references, source URLs and publication
timestamps), under the DSA Article 40(12) public-data research access route
(free of charge for eligible researchers), solely for research that genuinely
contributes to the understanding of systemic risks in the Union.

## Status statement (for honesty)

The X module is **not** presented as fully operational. It is presented as a
complete, tested software pipeline whose final stage — live acquisition — is
pending an authorized data source.
