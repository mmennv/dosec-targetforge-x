# Phase 20 · Conversation intelligence — replies, threads and conversation graph

Backend-only module. All conclusions come from explicitly collected post rows;
nothing is fabricated and coverage is never claimed complete.

## Thread summary

`targetforge_x.analysis.conversations.analyze_conversations(accounts, posts)`

- Groups collected posts by `conversation_id` (a post without one is its own thread).
- A reply keeps its **actual recorded author** — replies are never assumed to be
  written by the target. `authored_replies_by_target` counts only replies whose
  author matches a collected target account.
- `replies_to_target_posts` counts collected replies whose parent post was
  authored by the target.
- Parents referenced but not collected appear in `missing_parent_refs` with the
  explicit `parent_post_id`; no placeholder post record is fabricated.
- Threads without a collected root are reported with `root_collected: false`.
- Every summary carries a `coverage_note`: only collected records are considered.

## Conversation graph

`targetforge_x.graph.conversations.build_conversation_graph(accounts, posts, ...)`

- Nodes: collected accounts and posts. Placeholder nodes exist **only** for
  authors known from post records without a collected account, and for
  referenced quote/repost/parent posts that were not collected (their
  `properties.note` says so).
- Edges (all with evidence IDs from the post's verified evidence record):
  - `authored` — the post record's own author fields, never inferred;
  - `replied_to` — the explicit `in_reply_to_post_id` reference;
  - `references` — explicit quote/repost references with `reference_kind`.
- Requires verified evidence for the investigation (same policy as the content
  graph). `edge_verification` is `persisted_evidence_assertions`; there is no
  analyst-verification claim anywhere.
- `metadata.coverage_note` restates that uncollected parents, other-user replies
  and thread branches are placeholders or absent — completeness is never claimed.

## API

`GET /api/v1/investigations/{investigation_id}/conversations`

Returns `{investigation_id, report_status, summary, graph}`.

On the historical investigations: `@jack` and `@black1hp` each have 10 collected
posts, zero stored parent references, so the honest result is 10 one-post threads
and 10 `authored` edges. Placeholder nodes appear only for uncollected
quote/repost targets (e.g. jack's `repost_of_quote` quoted parents).

## Follow network status (unchanged)

Followers/following member lists remain **not collected** for any stored
investigation: Phase 18's live pilot is still BLOCKED pending a scoped,
issued review, and nothing here changes that. Offline imported snapshots keep
their existing analytics (mutual follows, shared followers/following,
in/out-degrees, components, snapshot comparison).
