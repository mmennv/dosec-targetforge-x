# Offline data explorer

Open **All Collected Data** on an investigation. The `Collected` group preserves each original dataset, including repeated appearances. The `Normalized` group shows the verified records already stored by the application. Click a source appearance to see the exact row in the corresponding section. Array indices in source links start at zero. Table row labels start at one.

A source object is marked `{ }`. Only profile and about objects represent single records. Arrays under raw operations count response pages, not accounts or posts. Profile totals describe the account at observation time. Engagement counts do not identify who liked a post. A referenced post need not have been retrieved. Replies and mentions with a documented direction relative to the account form subsets of the graph.

The server reads the source artifact from verified local evidence. Its SHA-256 applies to the retained file. The explorer serves filtered JSON projections. It removes viewer state, credentials and nested membership lists. Composite downloads omit network lists even when a separate direction is approved. The original JSON view keeps image addresses as text. The explorer defaults to offline mode. Public previews require an explicit opt-in.

## Stored member lists

The inspection and export checks below are project safeguards. Import provenance establishes which sample was retained. It does not establish rights to display, redistribute or collect member data. The project cannot determine the underlying rights from an HTTP success or the existence of a source file.

The offline reviewer checks the applicable terms for this stored sample. The software does not require a platform-specific approval letter. A licence, an applicable data-use policy or a permission from a responsible rights holder can be cited when it actually covers this use. The reviewer must check who can use the records, for which purpose, for how long, and whether the filtered raw section is included. Leave inspection closed if the basis is unclear or narrower than the requested scope. A public profile, a project proposal, a direction flag or authorization to collect is insufficient on its own.

The direction file is a project scope check. It cannot grant inspection by itself. For receipt-based review the operator confirmation must match the decision fingerprint, receipt, scope, inspection and export flags, and expiry. Confirmation must occur during the approval interval. A missing or inconsistent confirmation blocks receipt-based access. A view-only decision keeps copy and download disabled. None of these files enables a live provider.

An approved list opens with initials and its own offline preview setting. Gallery preferences never opt a list into loading images. **Load public previews** rechecks the current inspection decision, records an inspection event and returns only retained public avatar locations in source order. Rendering them can send the browser IP to the public CDN. Protected profiles, uncertain visibility, placeholders, signed URLs and unsupported locations stay offline. Switching lists resets the preview choice. Member images do not enter the shared gallery.

Select a row for account metadata and the filtered source JSON. Statistics in the detail card describe that member. The sample and total above the table describe the investigated account at observation time. Missing totals are unknown. Export requires its own reviewed decision.

## Reviewed account details

The [field inventory](membership-fields.md) lists the observed source paths and the safe projection. Each direction still needs the existing independently verified decision, direction allowlist and exact source scope. For a full decision, an optional boolean `inspect_indexed` records whether the document explicitly covers profile details with membership across all retained pages. It defaults to false. The operator must check this scope against the cited rights before confirming. Changing the scope changes the decision fingerprint. A names-only decision cannot include this extension.

With `inspect` alone the table covers the privacy-filtered parsed sample. With both inspection flags for full details and indexed coverage, the same table shows reviewed indexed profiles on loopback in offline mode. A confirmed decision covering both `inspect` and `inspect_indexed` on the same source, investigation, target and list covers the local display of names and handles. If the decision omits `export`, the server releases only those two fields through the local names route. Profiles, previews, raw sections and downloads stay closed. Invalid export values disable access. A pending export request or an unavailable listing of other requests cannot invalidate an independently verified decision. The exact receipt, operator confirmation, direction scope, expiry and source evidence remain mandatory. This projection uses the indexed table's filters and does not require another decision. Explicit `inspect_names=false` blocks the separate names route. The catalog shows effective access. The original decision and its confirmation keep their recorded flags. Search and sorting use only released fields. Expand **Account fields and source references** for the reviewed values and provenance. No raw membership payloads are returned. Separately approved downloads cover only the filtered parsed sample. Expanded rows cannot be copied or exported through the app. Sharing and collection remain outside this review.

## Local names viewer

### Private inspection of the selected pilot

The owner confirmed permission to inspect the 104 non-protected membership observations in this specific retained investigation locally, limited to Name and @Username. This is the owner's data-use instruction. It makes no claim of platform approval or retrospective collection permission.

The existing launcher and viewer use the exact isolated data directory and content-addressed investigation ID in `LOCAL_PILOT_SCOPE` in `targetforge_x/imports/dataset_review.py`. Changing the investigation, using a different pilot or importing another source does not inherit this scope. Neither a query nor an environment flag can select a new identity scope. The server verifies source integrity, public target privacy, the membership index and loopback access. It always derives the counts and rows from the evidence. No review files, approval digests or operator confirmations are prerequisites for this view. Explicit exclusions still apply.

The catalog returns `inspect_names=true` and `names_basis=offline_pilot` for the eligible projection. The status of the full source section, its pending requests and missing permissions still refer to detail and download access. Each successful read logs an inspection with the actual basis and no identities or fictitious approval. The viewer rechecks the catalog on focus and every 15 seconds. The pilot policy has no separate review expiry. Stop the private server when not in use. Withdraw the scoped rule when access ends. Anyone who can access the local service on the host shares this view.

* New collection remains independently controlled by provider permissions and limits. The live `network_review` applies to collection. Local viewing has an independent scope.
* Outside that pilot scope, local inspection needs a scoped basis through either the independent permission or the existing review below. The responsible operator checks the basis for using the retained association between the account and this target for the stated purpose. A public profile or an aggregate count cannot establish the status of that association. The research-access draft lists profile counts and content references, without establishing rights for this imported membership sample.
* Only explicit `privacy.protected=false` across all observations of an ID in this investigation passes the privacy filter. A protected observation excludes the ID in every list. Unknown flags also exclude it. Counts assign protected before unknown. The two fields come from a single observation. Missing names, malformed handles and apparent contact strings are withheld. This conservative text check is not a guarantee of detecting every free-form contact detail.
* The count passing the filter grants no access. Restricted records equal indexed members minus rows actually released to the viewer, regardless of searches. The viewer shows aggregate exclusions even while access is closed. Neither a search nor an approval makes downloading, sharing, remote use, profile details or raw data available in this viewer.

For an indexed pilot, the three Collected membership sections open a searchable **Name** and **@Username** table. Each direction uses one row per stable account ID, taking both fields from the first eligible occurrence in page, instruction and entry order. The table omits incomplete name pairs. Search stays in the browser. The indexed count, number visible and profile total have different meanings. The original sample remains available separately under the full review procedure.

The local review is a TargetForge safeguard. It makes no determination about external platform requirements. The reviewer must identify a policy, licence or permission covering local inspection of non-protected members and their follow direction across the retained pages of this specific source. A collection approval, a receipt or a decision limited to the parsed sample cannot open the index.

### Independent permission for other indexed lists

A trusted operator can use an existing, independently issued, machine-readable data-use permission that expressly covers the retained names, handles and relationship direction. The operator must establish the issuer's authority, authenticity, scope and continued validity independently. A SHA-256 pin verifies file integrity only. Never turn a collection result, public flag or request receipt into a permission. Leave the list closed if the source basis cannot be established.

When `TARGETFORGE_DATASET_REVIEWS` is absent, the existing `TARGETFORGE_NETWORK_AUTHORIZATION` file can bind the target's explicit direction allowlist to that permission. The target's `local_names` mapping explicitly scopes the operator to each referenced direction. With a valid matching document, this reference is sufficient for local names. The sibling direction flag also controls the importer and may be omitted. An explicit false or malformed flag blocks the direction. A true flag alone grants no local inspection. Its reference contains only the absolute `path` and lowercase `sha256` of the exact permission bytes. Both files must be canonical local paths outside the project and pilot, regular files up to 64 KiB, and protected from untrusted writes. If a review configuration is present, its normal checks apply exclusively, even if invalid or expired.

The independent JSON document must contain exactly the investigation's `investigation_id`, `source_sha256`, `target`, `dataset`, nonempty `issuer` and `document_ref`, `purpose` equal to `local_research`, `coverage` equal to `indexed_membership`, explicit boolean `inspect_names` true and timezone-aware `approved_at` and `expires_at`. The source digest identifies the retained import and is distinct from the permission digest. Each direction is checked separately. This route needs no internal request, decision file or verification event. A successful read logs the permission digest and scope with a null request ID. It returns only the existing privacy-filtered names projection on offline loopback. It authorizes no further use. To revoke local names, remove the entry under `local_names` or set an explicit direction denial. When upgrading, check for pins left behind after deleting a broader flag. Removing only that flag no longer revokes a valid local reference.

### Existing receipt-based review

Use **Review requirements** to reach the existing receipt. The operator files, exact scope, validity interval and independent confirmation below still apply. For this narrower decision the reviewer must explicitly approve names only using `inspect_names=true`. As of 2026-12-24, the owner policy denies full inspection and export by default when these fields are omitted from a names-only decision. Explicit false remains valid. A true, null or non-boolean value in either field invalidates the narrow decision. The operator confirms the original document fingerprint, even when a change only spells out the default denials. The audit records both effective denials. Full inspection still requires an explicit export decision. Only one matching decision is allowed. This is a separate alternative to full source review. A changed decision needs new confirmation. No historical approval is upgraded. A names-only decision cannot release parsed records, raw sections, previews or downloads. It grants no right to share or collect records.

The local direction allowlist limits the target and list. It is independent of provider configuration and cannot establish source rights. The required source basis must cover using the stored association of each displayed name and handle with this target and direction for this private research purpose. The names viewer does not require approval for live collection, inspection of complete profiles, raw responses, export or sharing. The count passing the filter represents potential candidates. The eligible count stays zero while inspection is denied.

Use a single trusted operator, an isolated pilot and `TARGETFORGE_OFFLINE=1`. Bind the dashboard and API to loopback only, use a same-origin local server and disable proxy header trust. Never expose the service through a remote proxy or tunnel. The server checks the peer, host, origin when present, decision, retained evidence and index before releasing the projection. The local audit logs the section and decision without names. Browser access cannot prevent someone manually transcribing visible information.

## Start an existing offline pilot

Use an existing isolated pilot with the current checkout and installed dependencies. In the backend terminal, export `PILOT` as the absolute path to that pilot root. Keep any trusted `TARGETFORGE_DATASET_REVIEWS` and `TARGETFORGE_NETWORK_AUTHORIZATION` settings in that terminal. Older collection handoffs can unset them. Never load review settings from imported data. Starting the server grants no permissions.

From the repository root, start FastAPI on loopback with the pilot's paths.

```zsh
(
  set -eu
  umask 077
  unset XFETCH_API_KEY TARGETFORGE_TWSCRAPE_ENABLED TARGETFORGE_TWSCRAPE_APPROVAL TARGETFORGE_TWSCRAPE_POLICY
  export TARGETFORGE_OFFLINE=1 TWS_TELEMETRY=0
  .venv/bin/python -B - <<'PY'
import os
from pathlib import Path
import uvicorn
from targetforge_x.api.app import create_app
from targetforge_x.pilot_env import load_pilot_environment

pilot = load_pilot_environment(Path(os.environ["PILOT"]))
api = create_app(pilot.open_application())
uvicorn.run(api, host="127.0.0.1", port=8020, proxy_headers=False, access_log=False)
PY
)
```

In a second terminal at the repository root, run `cd frontend && npm run dev:pilot`. Open `http://127.0.0.1:5186`. This command sends same-origin API requests to the isolated backend on port 8020. Plain `npm run dev` defaults to port 8000 for API requests and can reach an older backend even when the investigation IDs match.

For a known indexed list, compare the explorer catalog and names route through the dashboard and directly on 8020. If only the dashboard returns 404, check the proxy destination and backend version. A 403 with `Documented names-only inspection required.` means the route exists and the current scope lacks a verified decision covering this projection. Check the catalog's `access.missing` for the specific reason. Leave `targetforge_x/network/pilot.py` unchanged for display issues. It controls new provider requests.

### Why the names route returns HTTP 403

The explorer catalog can return 200 for a restricted section. Its effective `inspect_names` uses the same scoped permission, offline loopback rules and verified isolated index as the names route. Both count and response exclude contact strings, web links and sensitive text under the same filter. React requires a valid indexed count and effective names access. Only the review-based paths also require a decision ID and expiry.

* `Local offline inspection only.` covers offline mode, loopback peer and host, forbidden proxy headers, origin or fetch-site mismatch, and unexpected query parameters.
* `Documented names-only inspection required.` covers isolation errors, missing or invalid scope, absent, expired, changed, ambiguous or mismatched rights, and grants limited to another use. Check the section's `access.missing`. A configured review takes precedence over pins. Its receipt and confirmation must match. An explicit names denial wins.
* `Inspection permission changed.` means rechecking the authorization after reading the index did not reproduce the same permission.
* Protected and uncertain identities are filtered from authorized responses. Invalid evidence or an inconsistent index returns 409. The detailed section, preview and download handlers enforce their own permissions.

## Review procedure for other scopes and detailed access

This pilot runs on loopback for one trusted operator. The host account must protect the approval files, audit directory and server port. Anyone able to access this backend shares its current decisions. Do not publish the backend as a multi-user service.

1. In **All Collected Data** select **Followers**, **Following** or **Verified followers**. Compare the stored sample with the reported total. A missing total remains unknown. Use **Request local review** for inspection. Select **Request export too** only when also requesting copy and download. The browser creates a local receipt in `$TARGETFORGE_DATA_DIR/dataset-review/`. No records are included and no request is sent externally.
2. Use **Download review request** beside the receipt and give the file to the responsible reviewer. This file contains the exact request scope and review instructions without any members or approval. Reuse the existing view-only receipt for the same list. The reviewer must establish the actual basis for inspecting that specific stored sample and document a decision. An import, a collection authorization, a receipt alone or an unverified decision cannot release members. Review export separately.
3. The operator selects the names-only directory or the existing full inspection configuration below. Keep the trusted scope and rights records outside the repository and reports. The browser cannot submit grants. Keep the scope closed if the documentation is unavailable.
4. A trusted operator checks the original document, reviewer, target, direction, source SHA-256, validity interval and each permission independently. In the backend environment with the same isolated data directory, run the terminal command below for that receipt. Confirm only after checking the decision against the document. This action records a fingerprint of an existing decision. It cannot create that decision or authorize an X request.
5. Use **Recheck permissions**. If the backend environment paths change, restart the local backend with the same paths. The contents are checked again on each request. Changing a decision requires another verification. Remove the decision or the target scope to revoke it. A new export request requires an export-capable receipt and its own reviewed decision.

### Operator files and confirmation

**Local names only.** Set `TARGETFORGE_DATASET_REVIEWS` to an absolute local directory under the trusted operator's control. For each investigation the backend reads two independent inputs from that directory.

* `<investigation_id>/directions.json` limits the operator to authorized target handles and lists using the existing direction file format. This is a scope limit. It cannot approve use of the source.
* `<investigation_id>/decisions.json` contains the documented decisions in the existing array format below. Each direction needs exactly one matching decision, a reference covering local use of the identities and follow direction, a matching receipt, a validity interval and independent operator confirmation. A verified decision with both `inspect=true` and `inspect_indexed=true` already covers those two fields when `inspect_names` is omitted. It requires neither a separate `local_names` reference nor a second decision. An explicit `inspect_names=false` prevails. This directory accepts `export` only when absent or false. Even with indexed coverage, it releases only Name and @Username. A parsed sample, a collection receipt or a direction flag alone cannot authorize indexed identities. A single applicable licence or policy can be referenced across the lists it expressly covers. No second source-rights review is required.

The investigation directory supplies the mandatory operator scope without requiring a duplicate global setting. If a global allowlist is configured, both scopes must allow the direction. Missing, invalid or contradictory inputs deny access. The server reads the files on each request. Directory confirmations are distinct from legacy confirmations. Switching modes requires fresh confirmation. This mode cannot approve detailed records, export, sharing, remote access or collection. It never discovers or accepts rights from an imported dataset. Keep lists closed when documented rights cover only part of a list that the existing viewer cannot isolate.

**Existing file configuration.** `TARGETFORGE_NETWORK_AUTHORIZATION` points to a JSON object mapping target handles without the leading @ to boolean permissions keyed by direction. Only an explicit true for the requested direction qualifies. `TARGETFORGE_DATASET_REVIEWS` points to a JSON array of documented decisions. The server requires exactly one matching decision for the scope. An invalid or ambiguous decision is refused.

| Decision field | Required value |
| --- | --- |
| `investigation_id`, `source_sha256`, `target`, `dataset` | Exact fields from this request, including the specific list |
| `receipt` | ID of the local review request for that scope |
| `reviewer`, `document_ref` | Reviewer identity and reference to the actual approval document |
| `approved_at`, `expires_at` | Timezone-aware ISO 8601 values with the current time inside the interval |
| `inspect` | Explicit boolean true for full inspection. Omitted or false for names only |
| `inspect_indexed` | Optional scope qualifier for full inspection across all retained pages. Requires explicit full inspection and independent verification |
| `inspect_names` | True for names only. False denies the names route. Omission permits only the two fields already accessible through verified full indexed inspection. |
| `export` | Explicit boolean for full inspection. Omission limits a verified indexed decision to names only. A view-only request cannot be upgraded by editing the decision |

From the repository root in the isolated offline environment with the chosen configuration and `TARGETFORGE_DATA_DIR` set, the following command reads the existing decision and prompts for manual confirmation. Use the actual receipt ID in the shell variable. The check validates the matching local receipt and decision without contacting the provider or writing a confirmation. It cannot verify that a document is genuine. The browser rechecks evidence and scope on the data request.

```zsh
# Check first. This command never writes an approval or prints decision contents.
TARGETFORGE_OFFLINE=1 .venv/bin/python -m targetforge_x.imports.dataset_review --check "$RECEIPT_ID"

# Trusted operator only, after independent verification of the original approval.
TARGETFORGE_OFFLINE=1 .venv/bin/python -m targetforge_x.imports.dataset_review "$RECEIPT_ID"
```

The local audit directory records requests, operator confirmations and successful inspections and exports. Events contain the scope, action, timestamp, receipt references and decision fingerprint where applicable. No member records are logged. Approval depends on a trusted human verifying the external document. The software does not independently authenticate the reviewer or the issuer. The local log relies on OS file permissions. Revocation cannot recall already viewed information. Active member panels recheck when the window regains focus, at expiry and periodically. Close the view after use.

## Offline membership reconciliation

An imported twscrape aggregate can have more members in its retained response pages than in the parsed lists. The original importer uses `data.<list>` and withholds its rows when the direction lacks approval. Import replay intentionally returns the retained investigation. To index a restricted import in an existing isolated pilot, preview first and repeat with `--apply` to commit the private index.

```sh
TARGETFORGE_OFFLINE=1 .venv/bin/python -m targetforge_x.imports.raw_memberships --pilot "$PILOT" --investigation "$IID"
TARGETFORGE_OFFLINE=1 .venv/bin/python -m targetforge_x.imports.raw_memberships --pilot "$PILOT" --investigation "$IID" --apply
```

This command requires the original aggregate and three restricted response sections to match the target, import manifest, operation, stored evidence and declared raw digests. It reads existing local evidence only. New tables and the view are created in the pilot in one transaction. A matching replay returns `unchanged`. A conflicting index is rejected. Protect this SQLite file and any backups as restricted evidence.

| Source | Private index |
| --- | --- |
| Verified profile ID, raw profile ID | Subject of the observation |
| Direct TimelineUser result with matching entry ID and decimal `rest_id` | Stable member ID scoped to the investigation in `restricted_member_accounts` |
| `raw.followers`, `raw.verified_followers` | Member follows subject, preserving list membership separately |
| `raw.following` | Subject follows member |
| Source JSON pointer, aggregate and section evidence IDs, collection timestamp | One row per occurrence in `restricted_member_observations`. Collection time is not a follow start date |
| `core.screen_name/name/created_at`, `profile_bio.description`, `location.location` | Username, display name, account creation date, biography and location per observation |
| `avatar.image_url`, `banner.image_url` | Eligible retained URL strings only. No media requests |
| `relationship_counts`, `tweet_counts`, `action_counts.favorites_count` | Follower, following, post, media and favourite counts |
| `privacy.protected`, `verification.verified`, `is_blue_verified` | Independent flags. Missing values remain null |

`restricted_member_edges` deduplicates ordered pairs within one investigation. The Explorer and Network Intelligence show aggregate coverage only after rechecking the index. The original parsed sample size, profile totals and normalized distinct members are separate measures. These limited observations cannot establish complete coverage. No approvals, export rules, historical runs or public graphs are changed.

## Local API

All paths below are relative to `/api/v1/investigations/{investigation_id}/explorer`.

| Method | Path | Returns |
| --- | --- | --- |
| GET | base | Section keys, source identity, counts, access status and source row indices |
| GET | `/{section}` | One permitted JSON section. Use the exact catalog key |
| GET | `/names/{direction}` | Offline loopback only. Accepts the scoped owner policy described above, a pinned independent permission, a verified names decision or the permitted subset of a verified indexed table. Returns only name and username. No query parameters |
| GET | `/data.{direction}?previews=true` | Inspection-only avatar locations for the current decision. Cannot be combined with download |
| GET | `/{section}?download=true` | Filtered attachment after an export check |
| GET | `/review/{direction}/{receipt}` | Download a scoped request without member records or a decision |
| POST | `/review/{direction}` | Local request receipt only. Optional `request_export=true` requests export review |

Raw membership evidence and the aggregate file cannot be downloaded through the generic evidence route. Older imports with stored approved membership rows must use the filtered routes instead of archived mixed payloads. Unrelated historical investigations retain their verified normalized views. No source artifact is synthesized when one is missing.
