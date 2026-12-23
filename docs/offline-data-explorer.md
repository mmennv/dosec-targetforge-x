# Offline data explorer

Open **All Collected Data** on an investigation. The `Collected` group preserves each original dataset, including repeated appearances. The `Normalized` group shows the verified records already stored by the application. Click a source appearance to see the exact row in the corresponding section. Array indices in source links start at zero. Table row labels start at one.

A source object is marked `{ }`. Only profile and about objects represent single records. Arrays under raw operations count response pages, not accounts or posts. Profile totals describe the account at observation time. Engagement counts do not identify who liked a post. A referenced post need not have been retrieved. Replies and mentions with a documented direction relative to the account form subsets of the graph.

The server reads the source artifact from verified local evidence. Its SHA-256 applies to the retained file. The explorer serves filtered JSON projections. It removes viewer state, credentials and nested membership lists. Composite downloads omit network lists even when a separate direction is approved. Profile picture and banner addresses remain text when only remote URLs were retained. The UI never loads external media.

## Review procedure

This is a single-operator, loopback-only pilot. Anyone with access to the running server shares its active decisions. Restrict the computer, files and port to the authorized operator. Do not publish it as a multi-user service.

1. Select a restricted direction and choose **Request local review**. An exclusive new JSON receipt appears in `$TARGETFORGE_DATA_DIR/dataset-review/`. No approval is created or sent. Pass the receipt to the responsible reviewer through the project's existing review process.
2. The reviewer must establish a documented basis for inspection of those stored records, scope and validity period. Review export separately. If this is unavailable leave the dataset closed.
3. A trusted operator maintains both server-side documents, outside the repository and reports. The existing `TARGETFORGE_NETWORK_AUTHORIZATION` file maps each reviewed target handle to explicit boolean scopes per direction. The additional `TARGETFORGE_DATASET_REVIEWS` file is a JSON array of decisions. Each decision must contain all the fields below. Do not use the request receipt as a decision.
4. Configure both paths in the backend environment. Restart the local backend if the environment changes. Click **Recheck permissions** after a decision changes. On every access the server re-reads the operator files. An absent, ambiguous, malformed, expired or mismatched decision denies access.
5. Inspect the local audit receipts. They contain the scope, event time, action, receipt ID and a decision fingerprint for successful access. Receipts contain no member records. These local files rely on OS access controls. They are not a signed external ledger.

| Decision field | Meaning |
| --- | --- |
| `investigation_id`, `source_sha256`, `target`, `dataset` | Must exactly match the review request, including the direction |
| `reviewer`, `document_ref` | Nonempty reviewer identity and reference to actual approval documentation |
| `approved_at`, `expires_at` | Timezone-aware ISO 8601 timestamps bounding the approval |
| `inspect` | Explicit boolean permission to view that direction |
| `export` | Separate boolean permission for application copy and download actions, also requires inspection |

A review never authorizes a new collection or grants provider access. Offline import alone does not authorize review. Neither requests nor evidence uploads can submit approval decisions. The app does not authenticate the external document itself. The operator must verify it. Users able to inspect records can still manually reproduce visible data. Revocation cannot recall material already seen. Close the view after use.

## Local API

All paths below are relative to `/api/v1/investigations/{investigation_id}/explorer`.

| Method | Path | Returns |
| --- | --- | --- |
| GET | base | Section keys, source identity, counts, access status and source row indices |
| GET | `/{section}` | One permitted JSON section. Use the exact catalog key |
| GET | `/{section}?download=true` | Filtered attachment after an export check |
| POST | `/review/{direction}` | Local request receipt only |

Raw membership evidence and the aggregate file cannot be downloaded through the generic evidence route. Older imports with stored approved membership rows must use the filtered routes instead of archived mixed payloads. Unrelated historical investigations retain their verified normalized views. No source artifact is synthesized when one is missing.
