# Supervisor Decision Package — DoSec TargetForge X Live Data Access

Prepared: **17 December 2026** — for review by the graduation project
supervisor. **No application has been submitted and no data has been
collected.** This document is deliberately concise; the full analysis is in
the accompanying files `A`–`J` in this folder.

---

## 1. Current project purpose and technical status

**Purpose.** DoSec TargetForge is a defensive, evidence-based OSINT graduation
project (El Sewedy University of Technology, 2026/2027). Its X module turns a
public X username into a genuine public profile, multiple genuine public
posts, documented interactions, verifiable evidence (per-response SHA-256), a
relationship graph, content/organizational exposure analysis and an
intelligence report (JSON/CSV/ZIP/PDF).

**Technical status.** The software is complete and tested: Scweet-compatible
normalization, SQLite Schema v5, evidence provenance with three-layer SHA-256,
evidence-backed graph, FastAPI backend, eight-page Streamlit dashboard, and
140 passing automated tests. The **single missing stage** is genuine live X
data: the official X API is pay-per-usage with no free tier, and scraping
without written permission is prohibited by X's Terms of Service. The current
build performs zero live collection and reports this honestly
(`LIVE COLLECTION: BLOCKED`).

## 2. Why real X public data is necessary

The project's stated goal is an evidence-based OSINT pipeline over X. Static
tests, fixtures and locally stored datasets cannot validate the pipeline
against reality, and the project explicitly refuses synthetic or archived
data. To complete the workflow — genuine profile, genuine posts, verifiable
evidence, a real report — the pipeline needs freshly retrieved **public** X
data for a bounded set of public accounts.

## 3. Exact minimum requested data

1. Public profile by username (handle, display name, bio, location, website,
   profile image, verification/affiliation badges, follower/following/post
   counts, account creation date).
2. Multiple recent public posts of that account (post ID, canonical URL, text,
   publication timestamp, language, public metrics where returned).
3. Cursor pagination (default page size 10, maximum 100).
4. Explicit public interaction references (mentions, replies, quotes,
   reposts).
5. Original X permalinks and publication timestamps.

No non-public data of any kind is requested. Details: `B-access-justification.md`,
`E-api-requirements.md`.

## 4. DSA Article 40(12) eligibility criteria

Article 40(12) of Regulation (EU) 2022/2065 requires the researcher to comply
with Article 40(8) points **(b) independence from commercial interests**,
**(c) funding disclosure**, **(d) data security and confidentiality
capability**, **(e) necessity and proportionality** — and to use the data
**solely for research contributing to the detection, identification and
understanding of systemic risks in the Union** (Article 34(1)). Affiliation to
an EU research organisation is **not** required for this route. Application is
made through X's DSA Researcher Application Form (link verified current on
X's help page, 17 Dec 2026). In July 2026 the European Commission accepted X's
corrective measures, including **free access for eligible researchers** and a
revised screening process (implementation still under enhanced supervision).

## 5. Current mismatch (stated honestly)

TargetForge's current objective — **defensive enterprise OSINT and
organizational exposure analysis** — is not, as stated, research contributing
to the understanding of EU systemic risks under Article 34(1). This package
does **not** invent a connection to systemic-risk research. Whether the
project can be genuinely reframed (e.g., toward organizational disinformation
or coordinated inauthentic behaviour relevant to civic discourse) is an
**academic decision for the supervisor**, and any reframing must appear in the
thesis itself, not only in an access form.

## 6. Questions the supervisor must answer

1. Does the project adopt a genuine Article 34(1) systemic-risk research
   question? If yes, what is the exact approved wording?
2. Will that wording be reflected in the thesis/proposal, or is the project
   to remain enterprise OSINT (in which case DSA access does not apply)?
3. Can the university confirm independence from commercial interests and
   disclose funding (including "none")?
4. Does the university endorse the privacy/security plan and the bounded
   account scope?
5. Who will hold the X developer account and submission authority?

## 7. University documents and declarations required

- Signed independence/funding declaration (Article 40(8)(b)–(c)).
- Official university letter confirming the students, department, supervisor
  and academic year.
- Endorsement of `B-access-justification.md`, `D-privacy-data-plan.md`,
  `E-api-requirements.md`.
- Supervisor approval of the final application text.

## 8. Data minimization and privacy safeguards (already implemented)

Local-only storage; only returned fields stored (`missing_fields` stay
`null`); three-layer SHA-256 evidence integrity; separate
`source_published_at` / `retrieved_at` / `analyst_verified_at` timestamps
(retrieval time never substitutes for publication time); no third-party
transfer; no credentials in the repository; deletion on project completion.
Full plan: `D-privacy-data-plan.md`.

## 9. Decision checklist

| Option | Condition | Result |
|---|---|---|
| **Not eligible** | Project remains enterprise OSINT; no Article 34(1) research question | Keep `LIVE COLLECTION: BLOCKED`; deliver the project as software + methodology (see `J-fallback-decision.md`) |
| **Potentially eligible** | Supervisor approves a genuine Article 34(1) reframing reflected in the thesis | Complete `I-missing-information.md`, then apply via the Article 40(12) form |
| **Eligible** | X approves the application and grants access | Integrate the authorized transport (see `L-transport-integration-spec.md`) and run the live acceptance |

## 10. Email draft to supervisor

---

**Subject:** Decision needed: research access route for TargetForge X data

Dear Dr. [SUPERVISOR NAME],

We have completed the TargetForge software (140 passing tests, full pipeline
implemented) with one remaining blocker: no free, authorized source of live
public X data exists. The only official zero-cost route is DSA Article 40(12)
researcher access, which requires research contributing to EU systemic-risk
understanding (Article 34(1)) — a purpose test our current "enterprise OSINT"
objective does not meet as stated.

We need your decision on one question: **should the project adopt a genuine
Article 34(1) systemic-risk research question** (e.g., organizational
disinformation / coordinated inauthentic behaviour and its exposure on X),
reflected in the thesis? If yes, we will prepare the full application with
your approval. If no, the project remains software-complete with live
collection honestly blocked.

A one-page decision package with the eligibility checklist is attached
(`research-access/` in the project). We will not submit anything or collect
any data until you decide.

Kind regards,
[STUDENT NAMES] — DoSec, Graduation Project 2026/2027
