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
