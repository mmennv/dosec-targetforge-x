# D. Privacy, Security, Data Minimization and Retention Plan

This plan describes the technical and organisational measures the project
already implements, plus the obligations it will assume if research access is
granted. It is written to satisfy DSA Article 40(8)(d) and GDPR
(Regulation (EU) 2016/679) obligations.

## 1. Data minimization

- Only **publicly accessible** data is requested: public profile fields and
  public posts of a bounded set of public accounts.
- No non-public data of any kind (no direct messages, no private-account data,
  no contact books, no moderation-internal data).
- The software stores **only fields actually returned** by the source. Absent
  fields remain `null` and are recorded in a `missing_fields` list; nothing is
  fabricated.
- Bounded request behaviour: default post limit 10, hard maximum 100 per
  investigation; pagination is cursor-validated with cycle detection and a
  page cap.

## 2. Storage and access control

- All collected data is stored **locally** (SQLite database + raw response
  files) on project-controlled storage only.
- The production database contains no seeded, synthetic or archived records.
- No data is uploaded to third-party services. No analytics or telemetry.
- Access to stored data is restricted to the project team and supervisor
  during the research period.

## 3. Evidence integrity (already implemented in software)

- Every response is preserved as captured bytes with its source URL, HTTP
  status, content type, retrieval timestamp, and a SHA-256 content hash.
- Three independent digests are maintained: raw content SHA-256, metadata
  SHA-256 and normalized-record SHA-256. Exported evidence bundles contain a
  manifest that fails on any tampering.
- Event time (`source_published_at`), retrieval time (`retrieved_at`) and
  analyst review time (`analyst_verified_at`) are stored separately. Retrieval
  time is never substituted for an unknown publication time.

## 4. Legal bases and data subject rights

- All requested data is public; processing is limited to the approved
  research purpose.
- If any personal data of EU data subjects is processed, the research relies
  on Article 89 GDPR safeguards and Article 40(12) DSA as the access basis,
  with the measures in this plan.
- No individual-level data will be published; reports describe findings at the
  account/organization level, with source URLs for verifiability.
- A documented deletion process exists: stored databases and reports can be
  removed without affecting the software repository.

## 5. Retention

- Data is retained only for the duration of the graduation project (academic
  year 2026/2027) plus the time needed to finalize and defend the thesis.
- On project completion, or if access is terminated, all locally stored
  collected data will be deleted, keeping only (a) the software and (b) an
  anonymized summary of findings, unless the supervisor and any applicable
  agreement require otherwise.
- If X's researcher terms impose a different retention or deletion schedule
  (for example, use of batch compliance endpoints), the stricter obligation
  will prevail.

## 6. Security measures

- Local-only processing; no collected data leaves the project environment
  except inside the project's own report artifacts delivered to the
  supervisor.
- No credentials, cookies or tokens are ever stored in the repository
  (verified by the project's .gitignore and repository history).
- Least-privilege file permissions on data directories.

## 7. Publications

- In line with good practice under Article 40(8)(g) (applicable to the
  vetted-researcher route), the project commits to making its research results
  publicly available free of charge within a reasonable period after
  completion, subject to GDPR and platform terms.
