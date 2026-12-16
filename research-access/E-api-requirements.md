# E. Proposed API / Data Access Requirements

This is the minimum technical access the TargetForge pipeline needs from the X
API (or an equivalent authorized modality) to perform a bounded investigation
of one public account. It is a strict subset of X's published DSA data
catalogue categories "Content and Interaction Data" and "User Related Data"
(see https://help.x.com/en/rules-and-policies/dsa-vetted-researchers,
retrieved 17 Dec 2026).

## Required operations

1. **Public username-based profile lookup**
   - Input: a public handle (or numeric user ID).
   - Output: public profile fields (handle, display name, bio, location,
     website, profile image, verification type / affiliation badges,
     follower / following / post counts, account creation date).
   - Equivalent X API: user lookup by username.

2. **Multiple recent public posts from the same account**
   - Input: user ID/handle, page size (default 10, max 100).
   - Output: posts with post ID, canonical URL, text, publication timestamp,
     language, and public engagement metrics where returned.
   - Equivalent X API: user posts timeline.

3. **Pagination**
   - Cursor-based pagination so more than one page can be retrieved when
     needed. The software already validates cursors, detects cycles and caps
     pages.

4. **Available public interaction references**
   - Only explicit references that appear in the returned payloads: mentions
     of other accounts, reply-to relationship, quoted post, reposted post.
   - These feed the evidence-backed relationship graph. No inferred
     friendship/employment/affiliation is ever derived from them.

5. **Source attribution and timestamps**
   - Original X permalink for every post and profile, plus the post's
     publication timestamp.
   - The software stores `source_published_at` separately from its own
     `retrieved_at`; it never substitutes retrieval time for publication time.

## Technical integration notes (for the reviewers)

- The project already implements the complete downstream pipeline
  (normalization, SQLite persistence, evidence hashing, graph, analysis,
  reports) behind a provider contract. Only a permitted transport returning
  `RawResponse` objects (bytes, source URL, HTTP status, content type,
  retrieved-at) is missing.
- If access is granted via the official X API v2, a thin XProvider
  implementation is all that is required; no redesign is needed.
- The project does not and will not use scraping, cookies, guest tokens,
  browser automation or third-party relays.

## Requested access modality

- X API v2 programmatic access, read-only, for the endpoints above, free of
  charge for eligible researchers under DSA Article 40(12).
- If offered: access through the researcher application form with the
  standard X Developer Agreement terms applicable to DSA research access.
