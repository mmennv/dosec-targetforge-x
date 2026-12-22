# Phase 20 · twscrape — local installation, capability review and authorization status

**Status: installation VERIFIED locally. No live X request was made.**
All live capabilities remain **permission-gated and disabled** until an
independently authorized, explicitly approved access method exists.

## What was verified (2026-12-21, on this Mac)

| Check | Result |
| --- | --- |
| Isolated environment | `.venv-twscrape` created from the project interpreter (Python 3.12.16, Apple Silicon) |
| Package | `twscrape==0.21.1` (PyPI release 2026-11-23, MIT, `requires-python >=3.10`) |
| Import + version | OK — `twscrape.__version__` 0.21.1 |
| CLI | `twscrape` entry point installed (subcommands: accounts, search, tweet_details, user_by_login, following, followers, user_tweets_and_replies, user_media, …) |
| API surface | 48 public methods, 21 pinned GraphQL `OP_*` constants, full SNScrape-style model set (User, Tweet, Media, …) |
| `X_Tools_Test` script imports | OK — `twscrape.api` OPs, `twscrape.logger`, `twscrape.models` parse helpers all present |
| `X_Tools_Test/collect_max_data.py --dry-run` | OK — 49 monthly search chunks computed, no API object constructed, no request made |
| Empty account pool | `API(db, raise_when_no_account=False)` constructs fine from an empty SQLite file; no account methods were invoked, so no network activity |
| Telemetry | `TWS_TELEMETRY=0` / `DO_NOT_TRACK=1` respected by the reviewed script; set before any future import |

Dependencies installed with it: aiosqlite, curl-cffi (browser-like TLS
fingerprint), httpx, loguru, fake-useragent, pyotp, py-machineid, cffi,
beautifulsoup4. `TWS_HTTP_BACKEND=httpx` is the documented fallback if the
curl-cffi backend fails.

## What was NOT verified

- **No live collection.** twscrape works through a pool of logged-in X accounts
  (login or cookies) calling private GraphQL endpoints. That access method is
  not established as permitted for this project, so no account was added, no
  cookie imported, no login attempted and no endpoint was called.
- **No reuse of old exports.** `tweet_inspection.json` and any other output
  shipped in `X_Tools_Test.zip` are historical experiments only. They will never
  be replayed or imported as newly collected live evidence.
- **No `accounts.db` usage.** The reviewed script defaults to `--db accounts.db`.
  TargetForge will never point the adapter at such a database. No `accounts.db`
  was found on this machine during the audit.

## Capability matrix (from the installed 0.21.1 API + reviewed script)

| Requested capability | twscrape surface | Implemented | Access method | Local status |
| --- | --- | --- | --- | --- |
| Public profile | `user_by_login` / `OP_UserByScreenName` | Yes | logged-in account pool | Requires authorization · untested |
| Numeric account IDs | `User.id` / `UserByRestId` | Yes | logged-in account pool | Requires authorization · untested |
| Profile metrics | `User` model fields | Yes | logged-in account pool | Requires authorization · untested |
| Posts | `user_tweets` / `OP_UserTweets` | Yes | logged-in account pool | Requires authorization · untested |
| Post IDs | `Tweet.id` | Yes | logged-in account pool | Requires authorization · untested |
| Reposts | `Tweet.retweetedTweet` (raw) | Yes | logged-in account pool | Requires authorization · untested |
| Replies authored by an account | `user_tweets_and_replies` / `OP_UserTweetsAndReplies` | Yes | logged-in account pool | Requires authorization · untested |
| Replies to a specific post | `tweet_replies` | Yes | logged-in account pool | Requires authorization · untested |
| Conversation threads | `tweet_thread` | Yes | logged-in account pool | Requires authorization · untested |
| Mentions | `search "from:<user>"` / `OP_SearchTimeline` | Partial | logged-in account pool | Requires authorization · untested; search completeness is not guaranteed |
| Media metadata | `user_media` / `Media` models | Yes | logged-in account pool | Requires authorization · untested |
| Followers member lists | `followers` / `OP_Followers` | Yes | logged-in account pool | Requires authorization · untested |
| Following member lists | `following` / `OP_Following` | Yes | logged-in account pool | Requires authorization · untested |

Nothing above is "supported and verified" yet. A row is only untested until a
permitted live test actually succeeds and is recorded as evidence.

## Authorization posture (unchanged)

- X's terms restrict access methods. Possession of passwords, cookies, or a
  scraper configuration does not establish permission, and TargetForge will not
  import browser cookies, automate login challenges, rotate accounts, retry
  around rate limits, or bypass anti-bot controls.
- The future adapter will be implemented as a **disabled, permission-gated
  provider**: it registers capability statuses honestly (`requires
  authorization`, `untested`), performs no collection unless an explicit,
  scoped approval exists, and uses the same evidence/provenance pipeline as the
  other providers.
- If no permitted live collection method is ever established for a capability,
  that capability stays unavailable in the UI with the reason shown.

## Commands (local, no X calls)

```sh
# Isolated environment (already created; excluded from Git)
.venv/bin/python -m venv .venv-twscrape
.venv-twscrape/bin/python -m pip install "twscrape==0.21.1"

# Verify import and surface (no network)
.venv-twscrape/bin/python -c "import twscrape; print(twscrape.__version__)"

# X_Tools dry-run validation (no API object, no request)
.venv-twscrape/bin/python X_Tools_Test/collect_max_data.py --dry-run --username black1hp
```

## Next steps

1. ✅ Implement the twscrape provider adapter behind the existing capability/
   authorization layer, defaulting to disabled (Phase C).
2. Normalization + deduplication against the existing xfetch records and
   evidence pipeline (Phase C).
3. Conversation and follow-network engines consume only verified observations
   (Phase D).
4. A permitted live test requires a separate, explicit approval for an exact
   target, scope and access method. None is requested here.

## Adapter implementation (Phase C, committed after this report)

`targetforge_x/providers/twscrape_provider.py` implements the adapter:

- Always registered in the default router as `twscrape`, always BLOCKED without
  `TARGETFORGE_TWSCRAPE_ENABLED=1` **and** an explicit approval file named by
  `TARGETFORGE_TWSCRAPE_APPROVAL` (scoped targets, capabilities, expiry, pool
  path). The pool path is never auto-discovered.
- Locked behavior: every collection method raises `ProviderAccessBlocked`; the
  capability report shows `supported=True, permitted=False, zero_cost=True`
  with "NOT live-tested" reasons; the router never selects it.
- `normalize()`/`provenance()` work offline over raw GraphQL JSON (UserByScreenName,
  UserTweets, TweetDetail shapes): decimal IDs only, placeholder stubs never
  promoted to accounts, embedded retweeted/quoted parents stay `PostReference`s,
  note_tweet fallback, media variants, engagement metrics, references and
  attribution limits recorded as missing fields.
- Unlocked live paths use twscrape's own pool with `raise_when_no_account=True`,
  single bounded calls (profile + one timeline page), exact captured bytes,
  and only non-secret request metadata (GraphQL path + rate-limit headers).
  These paths are exercised in tests against a fake in-memory module and have
  never made a real X request.
- Tests: `tests/test_phase20_twscrape_provider.py` (22 tests, all offline).

## Authorization scope for extended datasets

Every dataset is gated by the operator approval file. A dataset reported as
`unavailable / review_required` means the approval does not include its scope;
it is an authorization outcome, not a transport failure. The operator writes
the approval record themselves; nothing in the codebase creates or approves it.

| Dataset | Approval field / capability | Notes |
| --- | --- | --- |
| Profile | `profile` capability | Required for every run. |
| About | `"about": true` | Requires `profile` too. Identity mismatch is `identity_unconfirmed`. |
| Posts / Own Tweets / Context Tweets / Replies | `posts`, `replies` capabilities | Derived views of the same bounded timeline pages. |
| Mentions | `search` capability | One page each for `@target`, `to:target`, `from:target`. |
| Media | `media` capability | Only media objects already returned in collected pages; no extra media endpoint. |
| Referenced Tweets / Post Lookup | `post_lookup` capability | Up to 8 explicit missing references; no recursive expansion. |
| Followers / Following / Verified Followers | `network_review` object | All four flags must be `true`; `target` must match; `directions` subset of the three lists; `max_items` in 1..10. |

Extended fields look like this inside the approval JSON:

```json
{
  "about": true,
  "capabilities": ["profile", "posts", "replies", "search", "media", "post_lookup"],
  "network_review": {
    "public_target_confirmed": true,
    "provider_permission": true,
    "platform_permission": true,
    "retention_permission": true,
    "target": "black1hp",
    "directions": ["followers", "following", "verified_followers"],
    "max_items": 10
  }
}
```

## Resilience behaviour (offline-tested)

- **Session health**: `health()` and `capabilities()` report sanitized pool
  aggregates (accounts, active, locked queues, proxied) plus approval expiry.
  Credentials and handles are never returned. A locked queue is surfaced and is
  never waited out.
- **Explicit error classification**: `_map_error` maps twscrape SDK exception
  types to stable provider codes: `rate_limited`, `no_active_account`,
  `http_401`/`http_403`, `malformed_response`, `request_blocked`, `x_api_error`,
  `handled_error`, `transport_error`, `unclassified_error`. A pool whose only
  account is locked is classified as `rate_limited` rather than "no account".
- **Safe resume**: `recollect` refuses to start while a RUNNING run is younger
  than 15 minutes (`run_in_progress`) and reserves no live action. Older
  RUNNING runs left by a crash are closed as `FAILED / interrupted` before
  resume; stored evidence and completed run rows are never rewritten.
  `POST /api/v1/investigations/{id}/collect` and the investigation detail page
  expose the same operation; `POST /api/v1/collection/cancel` (Cancel in the UI
  while collection is pending) stops after the current bounded operation and
  leaves a resumable checkpoint.
- **Responsible rate limits**: no retry loop. `x-rate-limit-remaining: 0`,
  HTTP 429 and an account lock stop collection as `rate_limited`; pages already
  returned are retained with honest dataset stop reasons.
- **Durable checkpoint/resume**: SQLite tables `collection_checkpoints` and
  `collection_checkpoint_responses` commit each completed bounded operation and
  its raw response bytes atomically before the next request. Resume verifies
  SHA-256/capture attribution, replays completed operations offline without
  re-fetching them, and keeps cumulative `requests_used` against the fixed
  budget. Changed target/approval scope/session configuration/limits, corrupt
  state, fresh RUNNING runs, active rate-limit waits and exhausted budgets are
  rejected with `409` before any live guard reservation. Completed/exhausted
  checkpoints prune raw rows. Normalized account/post/interaction rows remain
  latest-run projections; older evidence rows/files and completed runs are
  immutable and still verify.
- **Incremental evidence**: a RUNNING run row is written before any provider
  call, and evidence persistence stays atomic per run so a crash cannot leave
  half-verified evidence. A crash before persistence leaves only the durable
  checkpoint, never partial evidence.

## Isolated pilot environment and safe live-pilot procedure

The checkout's `data/` database and evidence directory are production data.
Opening the production database through `Application`, the CLI or the API runs
migrations, so **do not run those entry points against production while
preparing a pilot**. Use the read-only baseline commands and the isolated
snapshot tool below instead.

### Offline preparation (no live transport)

`targetforge_x.pilot_env` snapshots the source with SQLite's online backup API
through a read-only (`mode=ro`) connection, migrates only the new pilot copy,
copies only database-referenced evidence after SHA-256/size validation, and
writes a manifest. Path guards reject pilot roots overlapping the source
database/evidence directories or the repository's canonical production
`data/` and `reports/` paths, including symlink and hard-link escapes.

```zsh
cd "/Users/menamohamed/Documents/Default Project/dosec-targetforge-x"
export TARGETFORGE_OFFLINE=1
# For this shell, do not load twscrape/xfetch live settings or any key.
unset TARGETFORGE_TWSCRAPE_ENABLED TARGETFORGE_TWSCRAPE_APPROVAL XFETCH_API_KEY

# Read-only production baseline (never runs the application).
shasum -a 256 data/targetforge_x.sqlite3
sqlite3 "file:data/targetforge_x.sqlite3?mode=ro" \
  "PRAGMA integrity_check; PRAGMA foreign_key_check; PRAGMA user_version; SELECT count(*) FROM investigations; SELECT count(*) FROM evidence;"

# Create a fresh, non-existing pilot root outside production data/reports.
export PILOT_ROOT="$HOME/targetforge-pilots/pilot-$(date +%Y%m%d-%H%M%S)"
.venv/bin/python -m targetforge_x.pilot_env prepare --root "$PILOT_ROOT"
.venv/bin/python -m targetforge_x.pilot_env verify --root "$PILOT_ROOT"
```

The command prints the isolated `data/`, database, evidence and reports paths;
`verify` rechecks isolation, `PRAGMA integrity_check`, foreign keys, checkpoint
tables and every evidence file digest. The manifest records source hashes
before/after, copied evidence hashes and protected paths. If evidence in the
source or pilot copy is missing, tampered with, symlinked or hard-linked to
production, preparation/verification fails and preparation removes its partial
root.

Run the mocked checkpoint/resume tests offline (they use temporary stores and
an in-memory twscrape transport, and never touch production):

```zsh
.venv/bin/python -m pytest -o addopts="" -p no:warnings -q \
  tests/test_pilot_environment.py tests/test_twscrape_checkpoints.py
```

`TARGETFORGE_OFFLINE=1` is a fail-closed network-boundary switch: twscrape's
SDK loader reports `offline_mode` before importing/creating a client, and
xfetch's request, bounded collection and follow-ID paths refuse before any
`httpx` client is constructed. The test suite additionally replaces socket
connect/DNS calls with an error. Mocked transports may still inject an
in-process fake; a forgotten mock fails closed.

### Authorized live pilot (new disposable investigation only)

Do not use `inv_57976bc6baa6` or any other historical investigation as a
destructive live/cancel/resume target. Historical rows in the pilot copy may be
checked read-only for integrity, but every live action must create a **new
disposable investigation** for an explicitly approved disposable target.

Before starting, the operator must have:

- explicit authorization for this live window and a fresh/updated approval
  file scoped to the new target and only the required capabilities (never read
  or paste pool credentials; the pool must remain one active, non-proxied
  private local account);
- no `XFETCH_API_KEY` in the shell for a twscrape-only pilot, and no xfetch
  credits authorized or spent;
- a fresh `PILOT_ROOT` prepared and `verify`d as above, with its production
  baseline hashes recorded.

Only in the authorized live shell/process, unset `TARGETFORGE_OFFLINE` (or set
it to `0`) and export **pilot** paths plus the normal gated twscrape settings:

```zsh
export TARGETFORGE_DATA_DIR="$PILOT_ROOT/data"
export TARGETFORGE_DB_PATH="$PILOT_ROOT/data/targetforge_x.sqlite3"
export TARGETFORGE_REPORTS_DIR="$PILOT_ROOT/reports"
unset TARGETFORGE_OFFLINE XFETCH_API_KEY
export TARGETFORGE_TWSCRAPE_ENABLED=1
export TARGETFORGE_TWSCRAPE_APPROVAL="/absolute/path/to/pilot-scoped-approval.json"
export PYTHONPATH="$PWD/.venv-twscrape/lib/python3.12/site-packages${PYTHONPATH:+:$PYTHONPATH}"
export TWS_TELEMETRY=0
export TARGETFORGE_MAX_REQUESTS=18          # fixed twscrape operation cap
export TARGETFORGE_LIVE_COOLDOWN_SECONDS=5
```

Start the local backend against the verified copy (this loads the manifest and
revalidates isolation before opening the application; do not substitute the
default production paths):

```zsh
.venv/bin/python - <<'PY'
import os, uvicorn
from targetforge_x.api.app import create_app
from targetforge_x.pilot_env import load_pilot_environment
env = load_pilot_environment(os.environ["PILOT_ROOT"])
app = env.open_application()
uvicorn.run(create_app(app), host="127.0.0.1", port=8000)
PY
```

1. Create a **new** investigation for the disposable approved target with
   `limit <= 10` and a fresh idempotency key; never edit or reuse historical
   investigation IDs. Keep `provider_id=twscrape` explicit. Do not use
   `approved_credits` or xfetch.
2. Watch the bounded one-page run. To test cancellation, call
   `POST /api/v1/collection/cancel` with the same idempotency key used to start
   it; cancellation takes effect after the current bounded operation and leaves
   a resumable checkpoint (or use the UI Cancel button). Do not kill the
   process except to simulate a crash on this disposable investigation.
3. If a run remains `RUNNING` after a crash, a fresh process returns `409
   run_in_progress` for 15 minutes. After `STALE_RUN_SECONDS` (15 minutes) a
   fresh resume closes the stale run as `FAILED / interrupted`, preserves all
   evidence/files and resumes from the durable checkpoint. Never edit
   `started_at` or checkpoint rows by hand during a live pilot.
4. Resume with `POST /api/v1/investigations/{id}/collect` and a **new**
   idempotency key (twscrape only). Completed operations replay offline from
   verified checkpoint bytes; only remaining operations may use live requests.
   Cumulative `requests_used` must stay within the fixed `max_requests`
   (18); exhausted budgets return `409 checkpoint_budget_exhausted` without a
   request. Do not change approval scope, target, limits or pool aggregates
   mid-checkpoint; incompatible resume is refused.
5. Finish after one bounded lifecycle, record the new investigation/run IDs,
   status, request count and evidence verification, then stop the backend.
   Re-run `pilot_env verify --root "$PILOT_ROOT"` and confirm the source
   production database hash, integrity, evidence hash and absence of checkpoint
   tables are unchanged from the baseline.
6. Restore the offline shell (`export TARGETFORGE_OFFLINE=1`, unset live
   flags/keys) before any offline work. Delete the pilot root only after the
   sanitized report is retained; never point cleanup at production paths.

What remains live-verification only (not proven by offline mocks): real X
pagination/cursor behavior, live twscrape pool login/health, approved extended
datasets (the historical approval lacks About/Media/Post Lookup/Followers/
Following/Verified Followers), real rate-limit/cancellation timing, stale-run
recovery across a real process restart, and xfetch paid behavior (unavailable
without a key and explicit per-run credit approval). No live request or credit
spend is performed by this preparation.
