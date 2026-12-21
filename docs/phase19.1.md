# Partial public profiles

## Offline use

In New Investigation select Import local x-cli files, then Partial profile
(no numeric ID). Upload one original JSON array or JSONL record. A capture time
is optional. Leave it blank when unknown. Review the preview, confirm retention
permission and save. Profile & Posts, Evidence & Provenance and Reports & Export
show saved snapshots under Local imports. The sidebar still selects the separate
investigation database records. The network and graph views explain missing data.

A public profile needs a matching handle ID, username, display name, Tier 0,
surface s8 and matching https://x.com/handle in url and sources. The user id
in these exports is the lowercased handle. The numeric rest_id must be absent.
Imported rows are claims from a file. Only the guarded reader checks the original
page title, type and canonical URL. The dashboard never visits these URLs.
An optional static avatar is independently validated and hashed. The analyst
supplies the image. No automatic attribution or remote download is performed.

The importer stores raw bytes in import_files with content, normalized and
metadata SHA-256 digests. The manifest covers the whole report. Reload and
export replay the validation from those bytes. A separate partial_ namespace
includes the handle and snapshot digest. subject_id remains null. No numeric
accounts, posts, follow observations, graphs or snapshot comparisons result.
Historical numeric snapshots keep their existing seal format. No migration.

## Guarded builds

Follow [the build procedure](phase19.md) using Go 1.27.5. The guard2 build
requires five reviewed parser inputs from the external checkout. Their digests
are pinned in scripts/build_xcli.py. Build to a new location. The previous
guard1 installation is separate. The binary digest must match the authorized
review for each request. No review is supplied. No fallback to an unrestricted
binary is permitted.

A full guarded read still needs an approved numeric ID and the matching ID in
the result. The only partial exception is a profile with the guard2 metadata-only
diagnostic, matching handle, source and no returned rest_id. A numeric ID present
in an approval describes the requested scope only. It is never promoted to a
returned ID. Lists and timelines cannot be attached. Phase 18 is independent.

| Signal | Interpretation |
| --- | --- |
| Matching numeric identity with no missed sources | Normal full identity path. Individual fields may still be unknown. |
| Matching public metadata without a numeric ID | PARTIAL, no verified link to a numeric account |
| Empty widget, wrong identity, invalid page or ambiguous HTTP 404 | Inconclusive. No deletion or suspension claim. |
| HTTP 401/403 or access failure | Restricted. No retry or authentication fallback. |
| HTTP 429 or rate-limit failure | Rate limited. No retry. |
| Explicit upstream not-found classification | Reported not found. Neither a generic 404 nor missing fields establish this. |
| Transport failure | Unavailable. No imported result. |

An error status has an empty body and no upstream headers when passed from
the guard. Redirects are rejected. There is one HTTP attempt at most.
