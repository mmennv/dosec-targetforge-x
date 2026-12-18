# Phase 18 · xfetch ID page review

**BLOCKED.** Reviewed public documents on 2026-12-18. No live data call.
The implementation does not include any issued approval, environment unlock,
account-list discovery, background jobs or billing operations.

## Public contract

The [API reference](https://xfetch.io/docs/api-reference) and
[OpenAPI document](https://xfetch.io/openapi.json) version 1.0.0 document
GET /v1/users/{id}/followers and GET /v1/users/{id}/following, a decimal
string path ID and bearer authentication. The reviewed OpenAPI file had SHA-256
eab22558de43fc6bee7912ff58c219df42a337db94d0303281882f57590f197a.
Mode defaults to profiles, so the adapter explicitly requests mode=ids.
The IDs-only limit defaults to 200 and accepts 1–5000. TargetForge restricts
this to 1–25. Only the first page can be requested. The optional next_token is
opaque. Its fingerprint is recorded when meta.pagination.next_token is present.
The original remains in the restricted response body only.

Success requires data containing objects with a string id, meta.request_id and
integer meta.credits.charged and remaining. The latter may be negative. The
error envelope uses error.request_id. No list timestamp, total or follow date
is guaranteed. The client records receipt time and labels a continuation partial.
Without a token this pilot conservatively reports unknown coverage. It never
creates names or dates for ID rows. Duplicates do not add graph edges.

## Decision

[Pricing](https://xfetch.io/pricing) lists one base credit plus one per block
of 50 returned IDs. Expect two credits for one nonempty block up to 25 IDs.
Neither the sample nor the request parameter proves a hard maximum debit.
Variable-cost reads can take balances below zero. Published nonbillable errors
include validation, authentication, insufficient credits, rate limiting and server
failures. Missing receipts remain unknown, especially after timeouts.

[Terms](https://xfetch.io/legal/terms) cover lawful audience graph reads subject
to access controls and platform rules. [Privacy](https://xfetch.io/legal/privacy)
describes provider logging, including paths, status and charges. This does not
establish this project's permission to retain raw relationship evidence.
[X Terms](https://x.com/en/tos) restrict access methods. The
[Developer Agreement](https://docs.x.com/developer-terms/agreement) and
[Developer Policy](https://docs.x.com/developer-terms/policy) address licensed
access, display, removal and redistribution. No evidence establishes an
applicable downstream grant for this relay and this use. Confirm access, retention,
deletion obligations, public status, returned-item bounds, billing maximum and
disabled automatic top-ups before a separate pilot decision.

## Enforcement

The server-side reviewed_policy function returns an empty review. A future
review must be scoped to a single subject, profile digest, investigation, endpoint,
direction and limit with a reference and expiry. No UI or caller can grant these
permissions. The analyst must separately approve the exact rendered proposal.
The dispatcher recomputes the proposal, reserves the subject and direction
transactionally, and uses one direct HTTPS request with retries and redirects
disabled. No lookup, continuation, fallback or retry can run. An ambiguous
interruption keeps the reservation. A credential echo is withheld.

Only verified profile evidence and a matching numeric ID can identify a target.
The profile's historical public flag alone is insufficient. Responses are stored
apart from the legacy content ledger. A per-snapshot receipt shows the actual
reported credits. Non-success, malformed, oversized-by-row-count and over-budget
responses are isolated from network analytics. Stored digests detect drift,
not third-party authenticity or an attacker rewriting every digest.
The test-only review replacement and synthetic MockTransport are never registered
in the application. Tests are not evidence of platform access.
