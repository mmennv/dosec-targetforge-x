# Local x-cli interoperability

Compatibility audit before implementation, pinned to [v0.5.0](https://github.com/tamnd/x-cli/releases/tag/v0.5.0),
[ff9aa9e77c415b724c115a0ee8f7a978784c9b68](https://github.com/tamnd/x-cli/tree/ff9aa9e77c415b724c115a0ee8f7a978784c9b68).
Source review only. No CLI execution or platform requests.

| Upstream sources at this revision | Verified contract | Import boundary |
|---|---|---|
| docs/content/reference/output.md, cli/rows.go, cli/output_test.go | Full row values in JSON arrays or one object per JSONL line. Table columns differ. | UTF-8 structured exports only. No raw wire responses or rendered tables. |
| x/meta.go, x/types.go, x/legacy.go | User id is a lowercased handle. Numeric rest_id can be missing. Profile metrics are optional. | Accept profiles, keep stable ID separate from username. Unknown values stay unknown. |
| cli/cmd_read.go, x/resolve.go, cli/stream.go | Timeline can exclude replies, select media, stop at a limit or be ranked (sample). Surfaces can fail independently (missed). | Preserve file order, publication dates, metrics, explicit author, nested retweeted and quoted rows. Scope alone cannot establish authorship. |
| cli/cmd_entity.go, x/graphql.go pageUsers, x/types.go | Session-only lists. follower is incoming, following outgoing. Pagination, deduplication and limit are internal. User rows omit owner, cursor, exhaustion and observation time. | Require an operator-declared numeric owner and matching role. Never infer full coverage, creation date, reverse direction or affiliations. |
| cli/engine.go fail, x/errors.go | Partial runs can leave rows behind. JSONL can end with kind=error, code and reason. A closed JSON array alone cannot prove success. | Preserve failure in original bytes and flag partial. Reject failures without data. |
| x/types.go, cli/rows.go mediaRow, cli/cmd_read.go streamMedia and downloadMedia | Embedded media has position, optional key and URLs. Standalone rows have no parent. Downloads print paths, may skip items and use post ID plus one-based position. | Match uploaded photos only against existing embedded slots. Do not resolve paths from lists. Standalone metadata stays unlinked. |
| README, x/session.go, x/resolve.go, x/graphql.go | Multiple web, guest and session paths. Access conditions differ. | No live bridge, session handling, external media reads, recursion or provider changes. |

## License

[NOTICE](https://github.com/tamnd/x-cli/blob/v0.5.0/NOTICE) identifies x-cli and its Nitter ancestry as AGPL-3.0-only.
Under the [license](https://github.com/tamnd/x-cli/blob/v0.5.0/LICENSE) sections 4–6 and 13,
redistribution of covered code requires retaining copyright, license and warranty notices
and supplying the license. Modified versions must carry change and date notices and
retain the applicable licensing and interactive notices. Object-code distribution
requires a compliant Corresponding Source mechanism. Modified versions supporting
remote network interaction must prominently offer those users the Corresponding
Source for free over the network. This independent reader consumes files only.
No upstream code, binaries or fixtures are incorporated. Authorization to use any
exported material is separate.

## Historical freshness

For the second retained investigation the profile aggregate and timeline each
contain 15 dates in descending order from 2024-02-02 to 2021-06-07 UTC.
The requested ten stopped on 2022-09-10 with a continuation fingerprint.
Nine of ten were reposts. The five omitted entries are older. The adapter keeps
the first distinct IDs and passes a continuation token on later pages. No
date range, original-only filter or client-side sort selected those ten.
A continuation does not promise newer posts. Without comparable dated exports,
account IDs and equivalent source options there is no evidence of the reason
for the reported difference. The UI reports the newest retained publication,
separately from retrieval. No historical records are rewritten.

## Using permitted data

1. Open New Investigation and toggle Import local x-cli files. Enter the numeric
   subject rest_id, with the original capture time in RFC3339 if known. This
   is a declaration. Start another snapshot for a different observation window.
2. Upload profile, timeline or list exports as full JSON arrays or JSONL.
   A profile must match the subject. A second explicitly identified owner can
   supply contemporaneous lists for overlap. Every member needs the correct
   role. Rows without rest_id remain unresolved. No list proves exhaustion.
3. Optionally include original static PNG, JPEG or WebP uploads named
   POSTID-POSITION.ext matching a timeline photo, starting at 1. Check the
   naming convention and attribution yourself. Slot matching cannot verify
   the bytes against X. Videos and GIFs are metadata only. Local file paths
   are never accepted, opened or followed. Previews are generated locally.
4. Validate, review evidence, confirm permission and save. Limits are 1,000
   rows per document, 5 MiB per file, 24 files and 20 MiB per snapshot. Use
   simple ASCII filenames. Leave out protected profiles and any credentials.
5. Choose Local imports on the relevant workspace page. Snapshots are
   independent of the live sidebar. The file receipt timestamp is set at
   preview. Provider observation and follow creation times stay unknown.
   Comparison is blocked for file lists without proof of completeness.
6. Reports & Export prepares in-memory JSON, CSV, a summary PDF and a ZIP
   including original files. CSV rows have typed records in a JSON column.
   PDF uses escaped Unicode for unsupported glyphs. Use JSON for full text.
   Export only to approved recipients. The manifest is a local tamper check,
   not a signature against a party able to rewrite all bytes and digests.
