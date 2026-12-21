# Optional x-cli companion for local use

## Reviewed boundary

The [v0.5.0 release](https://github.com/tamnd/x-cli/releases/tag/v0.5.0) and
[reviewed source](https://github.com/tamnd/x-cli/tree/ff9aa9e77c415b724c115a0ee8f7a978784c9b68)
define user, timeline and timeline --media. See cli/cmd_entity.go, cli/cmd_read.go,
cli/stream.go, x/resolve.go, x/client.go, x/webpage.go, x/meta.go and x/types.go.
The automatic mode can use multiple sources. Web tier on a handle takes one
profile page. Unmodified Go clients may follow redirects even with retries set to zero.
Upstream web requests also use browser headers. This integration requires the
restricted build below. A stock binary or a shell wrapper is unsupported.

The additional Go transport accepts one exact HTTPS GET for the approved handle,
strips upstream headers, identifies itself, uses direct HTTP/1.1 over TLS with no
connection reuse and refuses redirects, other statuses and encoded responses.
The body limit is 8 MiB. No credentials or guest access. Thin pages, throttling,
login walls, missing handle evidence and unsupported rows can yield no usable output.
No attempts to work around these failures. A tool license or a public URL does
not authorize automated access. Verify applicable X permission and retention
rights independently before configuring a review. No permission ships here.

## Build on macOS

Use Git, Python 3.11+ and [Go 1.27.5](https://go.dev/dl/) on PATH. From the
repository root, with a new destination outside this repository, run

```sh
.venv/bin/python scripts/build_xcli.py
export TARGETFORGE_XCLI_BIN="$HOME/.local/opt/targetforge-xcli-0.5.0-guard2/x"
```

Phase 19.1 uses five SHA-256-pinned external files from
~/Desktop/x-cli-main/x. Override the source root with --parser-source.
The guarded build applies the reviewed public metadata parser in the temporary
checkout only. It tests both the parser and the HTTP restrictions. The resulting
directory includes x-src, which can serve as --parser-source for a rebuild.
The old executable cannot be reused for a new approval. Existing guard1
receipts still replay locally. See [partial profiles](phase19.1.md).

The installer fetches the pinned tag, checks its commit, runs local Go guard
tests and builds with a temporary overlay, CGO disabled, trimpath and read-only
modules. GitHub and Go dependencies may need network access. It never runs an
X operation. For an existing checkout use --checkout /absolute/path/to/x-cli.
Use --dest to choose a different new directory and update the absolute path.
The destination contains the binary, LICENSE, NOTICE and the guard source.
Check the printed digest against an independent trusted build. Only configure a
binary owned by the server user or root, with no group or world write access.
No program discovery on PATH, configuration in the web UI or automatic installs.

## Authorization and use

The local administrator is the trust boundary. TARGETFORGE_XCLI_REVIEW is a
single JSON object supplied to the Streamlit server by that administrator after
documented approval. This is a local attestation, not cryptographic proof of
a grant by X. Never use it as a replacement for obtaining permission.

| Required field | Meaning |
| --- | --- |
| reference | Single-use non-secret review ID, 1–64 ASCII letters, digits, underscores or hyphens |
| expires_at | Expiry time with UTC offset in RFC3339 |
| handle, subject | Lowercase public handle without @, known numeric rest_id string |
| operation, limit | profile and 1, or timeline or media and 1–10 posts |
| binary_sha256 | Reviewed restricted executable SHA-256, lowercase hex |
| public_verified, platform_authorized, retention_authorized | Separate boolean determinations covering public status, platform access and retention |

Do not put credentials or review documents into this object. The receipt retains
these fields. Keep server configuration outside Git. The executable digest must
be trusted independently. A marker in a file cannot authenticate a build.
Keep the server on loopback. No remote deployment is covered by this procedure.

1. Open New Investigation → Local x-cli companion. Enter the handle and ID,
   choose one operation and inspect the command and scope. No online lookup.
2. With matching authorization, confirm the exact proposal and click Run once.
   A changed scope cancels consent. A consumed reference stays reserved even
   after a timeout, crash or validation error. Preserve the .xcli-attempts
   directory next to SQLite when moving the installation. One local server
   and database directory define the duplicate protection boundary.
3. Inspect the saved result or open Local imports on Profile & Posts, Relationship
   Graph, Evidence & Provenance or Reports & Export. Companion receipts label
   these snapshots separately from uploaded files, xfetch investigations and demos.
   Followers and Following remain file imports with independent Phase 18 gates.

## Evidence limits

Fixed argument arrays, isolated process home and environment, no inherited
interactive input, one process group, 8-second request timeout, 12-second
execution limit, 5 MiB stdout and 64 KiB stderr. Failure discards partial output.
Only complete successful CLI output is eligible. Phase 17 validates JSON/JSONL,
preserves exact stdout, its SHA-256, metadata and normalized digests. The local
execution window is distinct from publication dates. No raw HTTP body is archived.
The companion requires tier 0, surface s8, matching source page and numeric actor
identity for full results. A narrowly validated metadata-only response can
instead become an isolated provisional snapshot. Media uses timeline --media to preserve explicit parent posts. This
also retains the source post text. No standalone attribution or downloads.
No merging of runs, inferred original authors or claims of completeness.

## License

Read the [license and notice](../THIRD_PARTY_NOTICES.md). The external
modified x-cli is AGPL-3.0-only. Keep notices and license, document changes
and dates, and comply with sections 4–6 including Corresponding Source
requirements if distributing covered binaries. For remote interaction with
a modified version, section 13 requires a prominent free network offer of
Corresponding Source to those users. Include the actual upstream revision,
modifications and build materials. Review obligations for any combined
distribution or hosted service before deployment.
