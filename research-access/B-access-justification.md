# B. Research-Access Justification — Minimum Necessary Public X Data

## Purpose of this document

To justify, under DSA Article 40(8)(e) (necessity and proportionality), the
minimum set of publicly accessible X data required to complete the TargetForge
pipeline, and to explain why each item is necessary for the stated research.

> Note: Article 40(12) DSA requires the data use to be **solely** for research
> contributing to the detection, identification and understanding of systemic
> risks in the Union pursuant to Article 34(1). This document describes the
> minimum data; the *research framing* that satisfies the Article 34(1)
> purpose test is the supervisor's decision and is addressed in
> `C-eligibility-checklist.md` and `H-researcher-application-draft.md`.

## Minimum necessary data elements

| # | Data element | Why it is necessary | Proportionality note |
|---|---|---|---|
| 1 | Public profile of a requested username (handle, display name, bio, location, website, profile image, verification/affiliation badges, follower/following/post counts, account creation date) | The pipeline's first stage resolves a username to a genuine public profile. Without this, no analysis is possible. | Profile fields are already public on X. Only fields actually returned are stored; absent fields stay `null` and are listed in `missing_fields`. |
| 2 | Multiple recent public posts from that account (text, post ID, canonical URL, publication timestamp, language, metrics where returned) | Required to produce content intelligence and to observe documented interactions. | Bounded per request (limit parameter, default 10, maximum 100) and paginated only when needed. |
| 3 | Pagination cursor support | X timelines are paginated; without cursors the pipeline cannot retrieve more than one page. | Only used for a single bounded investigation at a time; the software already detects cursor cycles and page errors. |
| 4 | Explicit interaction references (mentions of other accounts, reply-to relationships, quoted posts, reposted posts) | These are the only basis for relationship edges. | Only explicit references present in the returned payloads are used; the software never infers friendship, employment or affiliation from a mention or repost. |
| 5 | Source URLs (original X permalinks) and publication timestamps | Evidence integrity requires every record to carry its original source URL and a separate event time (`source_published_at`) versus retrieval time (`retrieved_at`). | Retrieval time is never substituted for an unknown publication time. |
| 6 | Media metadata attached to posts (type, URL, dimensions, alt text) | Needed for complete post records and media nodes in the graph. | Optional; only returned media fields are stored. |

## What is NOT requested

- No non-public data (no direct messages, no private accounts, no email
  addresses, no contact books).
- No bulk crawling of arbitrary users: a single bounded public institutional
  account per investigation, or a small documented set of public accounts
  within an approved research scope.
- No writes, no posting, no account actions.
- No deletion-related or moderation-internal data.
- No advertising or commercial reuse of the data.

## Data lifecycle

Retrieved public data is stored locally (SQLite + SHA-256-hashed raw
responses), analyzed, and exported only into the project report. Retention and
deletion obligations are defined in `D-privacy-data-plan.md`. No data is sold,
shared with third parties, or used for anything other than the approved
research.

## How the requested access maps to the official X data catalogue

X's "DSA Data Access for Vetted Researchers" page (retrieved 17 Dec 2026)
lists, for researchers under DSA Article 40:

- **Content and Interaction Data** — public post identification, creation time,
  referenced posts, public engagement metrics (like count, comments, reposts,
  views). Suggested modality: X API.
- **User Related Data** — public profile information (handle, creation date,
  bio, verification/affiliation badges, follower/following/post counts).
  Suggested modality: X API.

The TargetForge requirements above are a strict subset of these two catalogue
categories.
