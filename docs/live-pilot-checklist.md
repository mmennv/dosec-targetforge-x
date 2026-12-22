# Isolated live checkpoint/resume pilot — operator checklist

Status at preparation: **ready, not executed**. No live X request was made, no
xfetch credit was spent, no approval record was created, and production was
only opened read-only. Target commit: `da8b51d`.

Scope fixed for this pilot:

- **New disposable investigation only** for `@black1hp` (the only approved
  target), `limit=10`, provider `twscrape`, no xfetch key/fallback.
- Existing approval observed: capabilities `profile`, `posts`, `replies`,
  `search`; `about=false`; no network review; expires
  `2026-12-31T23:59:59+00:00`.
- Collector pool aggregate observed: 1 account, 1 active, 0 locked queues,
  0 proxied; private local pool file.
- Expected approved live operations (sequential, one page each):
  `profile`, `posts`, `replies`, `mentions`, `received`, `from_target`
  (6 operations total, capped at 18; at most 10 rows per dataset).
  `about`, network datasets, referenced-tweet lookup and media stay
  `review_required` (unapproved) and do not make requests.
- Because unapproved datasets are skipped, a completed run is expected to be
  `PARTIAL_LIVE_SUCCESS` with checkpoint status `completed`, not
  `FULL_LIVE_SUCCESS`.

**Never use `inv_57976bc6baa6` or any historical investigation as the
live/cancel/resume target.** The pilot snapshot contains historical rows for
read-only integrity checks; all live actions must use the new investigation
created below.

## Stop conditions (fail closed)

Do not start or continue the live window if any of these is true:

- Any existing dev backend/frontend is still serving production paths, or the
  pilot backend is not the process listening on `127.0.0.1:8020`.
- `PILOT_ROOT` is not a fresh directory under `$HOME/targetforge-pilots/`, or
  `pilot_env verify` fails, or any pilot path overlaps production
  `data/`, `data/evidence/`, `data/targetforge_x.sqlite3` or `reports/`.
- `XFETCH_API_KEY` is set, `TWS_PROXY` is set, or `xfetch-api-v1` appears in
  `/api/v1/capabilities`. (xfetch must be disabled; zero credits.)
- `/health` or `/api/v1/preflight` differs from the expected values below:
  approval missing/expired/target outside scope, `pool_problem` non-null,
  accounts/active/proxied/locked != `1/1/0/0`, `live_start_possible` is false,
  `primary_blocker` is non-null, `effective_max_requests != 18`, or
  `live_start_will_spend_credits` is true.
- Any `rate_limited` (including HTTP 429 or `x-rate-limit-remaining: 0`), an
  active rate-limit reset or pool unlock, `http_401`, `http_403`,
  `no_active_account`, `access_blocked`, `offline_mode`, `run_in_progress`,
  `rate_limit_wait`, `invalid_checkpoint`, `checkpoint_incompatible`, or
  `checkpoint_budget_exhausted` is returned. No retry loop and no manual DB or
  `started_at` edits.
- Approval scope, pool aggregates, target, limit or budget change between
  start and resume. Resume must refuse as incompatible; stop and diagnose.
- Cancel returns `cancel_requested: false`, or the run finalized before the
  cancel arrived. Do not reuse a historical investigation; if a resumable
  cancellation checkpoint is still required, prepare a fresh pilot root and
  new investigation after recording the outcome.

## 1. Offline preparation and baseline (Shell A)

```zsh
cd "/Users/menamohamed/Documents/Default Project/dosec-targetforge-x"
export TARGETFORGE_OFFLINE=1
unset TARGETFORGE_TWSCRAPE_ENABLED TARGETFORGE_TWSCRAPE_APPROVAL XFETCH_API_KEY
unset TARGETFORGE_DATA_DIR TARGETFORGE_DB_PATH TARGETFORGE_REPORTS_DIR TWS_PROXY
mkdir -p "$HOME/targetforge-pilots"

# Read-only production baseline (never opens Application or runs migrations).
.venv/bin/python - <<'PY' | tee "$HOME/targetforge-pilots/prod-baseline-before.json"
import json, sqlite3
from pathlib import Path
from targetforge_x.pilot_env import _sha256_tree, sha256_file
db = Path("data/targetforge_x.sqlite3").resolve()
ev = Path("data/evidence").resolve()
with sqlite3.connect(f"{db.as_uri()}?mode=ro", uri=True) as conn:
    tables = sorted(r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table'"))
    print(json.dumps({
        "db_sha256": sha256_file(db),
        "evidence_tree_sha256": _sha256_tree(ev),
        "integrity": conn.execute("PRAGMA integrity_check").fetchone()[0],
        "fk_violations": len(conn.execute("PRAGMA foreign_key_check").fetchall()),
        "investigations": conn.execute("SELECT count(*) FROM investigations").fetchone()[0],
        "evidence_rows": conn.execute("SELECT count(*) FROM evidence").fetchone()[0],
        "checkpoint_tables": [t for t in tables if t in {
            "collection_checkpoints", "collection_checkpoint_responses"}],
        "sidecars": sorted(p.name for p in db.parent.glob("targetforge_x.sqlite3-*")),
    }, indent=2))
PY

export PILOT_ROOT="$HOME/targetforge-pilots/live-pilot-$(date +%Y%m%d-%H%M%S)"
.venv/bin/python -m targetforge_x.pilot_env prepare --root "$PILOT_ROOT"
.venv/bin/python -m targetforge_x.pilot_env verify --root "$PILOT_ROOT" \
  | tee "$PILOT_ROOT/verify-before.json"
printf '%s\n' "$PILOT_ROOT" > "$HOME/targetforge-pilots/CURRENT_LIVE_PILOT"
```

Expected baseline observed at preparation: `integrity="ok"`,
`fk_violations=0`, `investigations=8`, `evidence_rows=17`,
`checkpoint_tables=[]`, `sidecars=[]`, DB SHA-256
`ef2a7361a1a520ba2ea97bb04605c23910346ca3466bea3900150464bbd62c49` and
evidence tree SHA-256
`ce5aa4c0e94da8452a92b9c3849b93e25dfbf0c241e7fb91afbc0a60377c6321`.

Expected `verify` output: `"ok": true`, `"isolation": "verified"`,
`"integrity_check": "ok"`, `"foreign_key_violations": 0`, both checkpoint
tables present, `"evidence_rows": 17`, `"evidence_valid": 17`, and protected
paths including the repository `data/`, `data/evidence/`, DB and `reports/`.

## 2. Live backend (Shell B) — only inside the explicitly authorized window

Stop the currently running dev backend/frontend that use production paths
before starting (as observed: API on `127.0.0.1:8016`, Vite on `5176`). Do not
use those ports for the pilot.

```zsh
cd "/Users/menamohamed/Documents/Default Project/dosec-targetforge-x"
export PILOT_ROOT="$(cat "$HOME/targetforge-pilots/CURRENT_LIVE_PILOT")"
unset TARGETFORGE_OFFLINE TARGETFORGE_CREDIT_BUDGET TWS_PROXY XFETCH_API_KEY
export TARGETFORGE_DATA_DIR="$PILOT_ROOT/data"
export TARGETFORGE_DB_PATH="$PILOT_ROOT/data/targetforge_x.sqlite3"
export TARGETFORGE_REPORTS_DIR="$PILOT_ROOT/reports"
export TARGETFORGE_TWSCRAPE_ENABLED=1
export TARGETFORGE_TWSCRAPE_APPROVAL="/Users/menamohamed/Documents/TargetForge-twscrape-test/private/black1hp-approval.json"
export PYTHONPATH="$PWD/.venv-twscrape/lib/python3.12/site-packages${PYTHONPATH:+:$PYTHONPATH}"
export TWS_TELEMETRY=0
export TARGETFORGE_MAX_REQUESTS=18
export TARGETFORGE_LIVE_COOLDOWN_SECONDS=5

.venv/bin/python - <<'PY'
import os, uvicorn
from targetforge_x.api.app import create_app
from targetforge_x.pilot_env import load_pilot_environment
env = load_pilot_environment(os.environ["PILOT_ROOT"])
app = env.open_application()  # revalidates isolation from the manifest
uvicorn.run(create_app(app), host="127.0.0.1", port=8020)
PY
```

## 3. Read-only preflight (Shell C)

```zsh
export PILOT_API="http://127.0.0.1:8020"
curl -sS "$PILOT_API/health" | .venv/bin/python -m json.tool
curl -sS "$PILOT_API/api/v1/capabilities" | .venv/bin/python -m json.tool
curl -sS "$PILOT_API/api/v1/preflight?username=black1hp&limit=10&provider_id=twscrape" \
  | tee "$PILOT_ROOT/preflight.json" | .venv/bin/python -m json.tool
```

Expected (observed against a read-only isolated copy with sockets blocked):

- Registered providers are only `x-live-blocked` and `twscrape`; **no**
  `xfetch-api-v1`.
- twscrape health `status="PARTIAL"`, detail contains
  `Session pool: 1 account(s), 1 active, 0 locked queue(s), 0 proxied.` and
  `Approval expires 2026-12-31T23:59:59+00:00.`
- Preflight: `target_username="black1hp"`, `requested_limit=10`,
  `provider_id="twscrape"`, `provider_status="PARTIAL"`,
  `live_start_possible=true`, `primary_blocker=null`,
  `live_start_will_spend_credits=false`,
  `estimate={status:"zero_cost", maximum_credits:0}`,
  `limits={requested_max_requests:18, effective_max_requests:18, allowed:true, errors:[]}`,
  `provider_policy="twscrape-first-v1"`,
  `collection_plan={per_dataset_limit:10, max_requests:18, max_credits_at_published_rates:0, search_mode:"scoped"}`,
  `balance_refreshed_by_network=false`.
- Preflight may list historical `existing_investigations` for `black1hp`; do
  not select or mutate them.

## 4. New investigation + event-driven cancel (Shell C and Shell D)

Use fresh idempotency keys for this fresh pilot DB. Do not create approval
records or pass `approved_credits`.

**Shell C — start the watcher first.** It polls the isolated checkpoint
read-only and triggers cancellation on the first reserved request
(`requests_used >= 1` / `pending_operation`), not after a fixed sleep.

```zsh
cd "/Users/menamohamed/Documents/Default Project/dosec-targetforge-x"
export PILOT_ROOT="$(cat "$HOME/targetforge-pilots/CURRENT_LIVE_PILOT")"
export PILOT_API="http://127.0.0.1:8020"
export START_KEY="pilot-start-001"
.venv/bin/python - <<'PY'
import json, os, sqlite3, time, urllib.request
root = os.environ["PILOT_ROOT"]
key = os.environ["START_KEY"]
port = os.environ.get("PILOT_PORT", "8020")
uri = f"file:{root}/data/targetforge_x.sqlite3?mode=ro"
deadline = time.monotonic() + 120
while time.monotonic() < deadline:
    try:
        with sqlite3.connect(uri, uri=True, timeout=2) as conn:
            rows = conn.execute(
                "SELECT checkpoint_id, state_json FROM collection_checkpoints "
                "WHERE provider='twscrape' ORDER BY created_at DESC").fetchall()
    except sqlite3.OperationalError:
        rows = []
    for cp_id, payload in rows:
        state = json.loads(payload)
        status = state.get("status")
        if status in ("completed", "exhausted"):
            raise SystemExit(f"RUN FINALIZED BEFORE CANCEL ({status}); no resumable checkpoint")
        if status in ("active", "resumable") and (
            state.get("requests_used", 0) >= 1 or state.get("pending_operation")
        ):
            req = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/v1/collection/cancel",
                data=json.dumps({"idempotency_key": key}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=5) as response:
                result = json.loads(response.read().decode("utf-8"))
            print(json.dumps({
                "cancel_sent": True, "checkpoint_id": cp_id,
                "requests_used": state.get("requests_used"),
                "pending_operation": state.get("pending_operation"),
                "response": result,
            }, indent=2))
            if not result.get("cancel_requested"):
                raise SystemExit(2)
            raise SystemExit(0)
    time.sleep(0.02)
raise SystemExit("TIMED OUT waiting for the new pilot checkpoint; no cancel sent")
PY
```

**Shell D — create the new disposable investigation while the watcher runs.**
Run the Shell D blocks in the same terminal so `INV_ID` stays exported.

```zsh
cd "/Users/menamohamed/Documents/Default Project/dosec-targetforge-x"
export PILOT_ROOT="$(cat "$HOME/targetforge-pilots/CURRENT_LIVE_PILOT")"
export PILOT_API="http://127.0.0.1:8020"
export START_KEY="pilot-start-001"
curl -sS -o "$PILOT_ROOT/start-cancel-response.json" -w 'HTTP %{http_code}\n' \
  -X POST "$PILOT_API/api/v1/investigations" \
  -H 'Content-Type: application/json' \
  -d "{\"username\":\"black1hp\",\"limit\":10,\"provider_id\":\"twscrape\",\"scope\":\"disposable checkpoint/resume pilot\",\"idempotency_key\":\"$START_KEY\"}"
.venv/bin/python -m json.tool "$PILOT_ROOT/start-cancel-response.json"
```

Expected: watcher prints `"cancel_requested": true`; HTTP `201`; response is
the **new** investigation ID (not `inv_57976bc6baa6`); run
`error_code="cancelled"`; checkpoint status `resumable`; `requests_used` is
`1` or `2` (depends on whether `posts` was already in flight), `max_requests`
is `18`, `resume_count` is `0`, `stop_reason="cancelled"`. If the watcher
exits with `RUN FINALIZED BEFORE CANCEL` or `cancel_requested:false`, stop and
record the outcome; do not reuse a historical investigation or edit the DB.

```zsh
export INV_ID="$(.venv/bin/python -c 'import json,sys; print(json.load(open(sys.argv[1]))["investigation"]["investigation_id"])' "$PILOT_ROOT/start-cancel-response.json")"
printf 'NEW_INVESTIGATION=%s\n' "$INV_ID"
.venv/bin/python - <<'PY'
import json, os, sqlite3
root = os.environ["PILOT_ROOT"]
with sqlite3.connect(f"file:{root}/data/targetforge_x.sqlite3?mode=ro", uri=True) as c:
    rows = c.execute("SELECT checkpoint_id, investigation_id, status, state_json "
                     "FROM collection_checkpoints ORDER BY created_at DESC").fetchall()
for cp, iid, status, payload in rows:
    s = json.loads(payload)
    print(json.dumps({
        "checkpoint_id": cp, "investigation_id": iid, "status": status,
        "requests_used": s["requests_used"], "max_requests": s["max_requests"],
        "resume_count": s["resume_count"], "stop_reason": s["stop_reason"],
        "operations": [{"key": op["key"], "status": op["status"]} for op in s["operations"]],
        "raw_retained": s["raw_retained"],
    }, indent=2))
PY
```

## 5. Resume the same new investigation (Shell D)

```zsh
curl -sS -o "$PILOT_ROOT/resume-response.json" -w 'HTTP %{http_code}\n' \
  -X POST "$PILOT_API/api/v1/investigations/$INV_ID/collect" \
  -H 'Content-Type: application/json' \
  -d '{"provider_id":"twscrape","idempotency_key":"pilot-resume-001"}'
.venv/bin/python -m json.tool "$PILOT_ROOT/resume-response.json"
```

Expected: HTTP `200`, run `status="PARTIAL_LIVE_SUCCESS"`, `error_code=null`;
checkpoint `status="completed"`, `requests_used=6` (1 or 2 from the cancelled
attempt plus the remaining operations; completed operations replay offline
without new requests), `max_requests=18`, `resume_count=1`,
`raw_retained=false`, checkpoint response rows pruned. If the live source
returns HTTP 429, stop at `rate_limited` and honor `rate_limit_reset` /
`next_unlock_at`; do not resume before `rate_limit_wait` clears.

Verify evidence and the stored report:

```zsh
curl -sS -X POST "$PILOT_API/api/v1/investigations/$INV_ID/evidence/verify" | .venv/bin/python -m json.tool
curl -sS "$PILOT_API/api/v1/investigations/$INV_ID" -o "$PILOT_ROOT/report.json"
.venv/bin/python - <<'PY'
import json, os
r = json.load(open(os.path.join(os.environ["PILOT_ROOT"], "report.json")))
print(json.dumps({
    "investigation": r["investigation"]["investigation_id"],
    "target": r["investigation"]["target_username"],
    "provider": r["investigation"]["provider"],
    "status": r["investigation"]["status"],
    "report_status": r.get("report_status"),
    "evidence_integrity": r["evidence_integrity"],
    "latest_runs": [{k: x.get(k) for k in ("run_id", "status", "error_code")} for x in r["collection"]["runs"][-2:]],
    "records": r["collection"]["records_collected"],
}, indent=2))
PY
```

Expected: evidence integrity `VERIFIED`; new investigation status
`PARTIAL_LIVE_SUCCESS`; no historical investigation ID appears in
`start-cancel-response.json` / `resume-response.json`. Duplicate resume key
must be rejected without provider calls:

```zsh
curl -sS -o "$PILOT_ROOT/duplicate-response.json" -w 'HTTP %{http_code}\n' \
  -X POST "$PILOT_API/api/v1/investigations/$INV_ID/collect" \
  -H 'Content-Type: application/json' \
  -d '{"provider_id":"twscrape","idempotency_key":"pilot-resume-001"}'
.venv/bin/python -m json.tool "$PILOT_ROOT/duplicate-response.json"
```

Expected: HTTP `409`, `detail.code="duplicate_live_request"`; checkpoint
`requests_used` remains unchanged at `6`.

## 6. Stop, verify, compare, restore offline

Stop the pilot backend (Ctrl-C Shell B), then in Shell A / a fresh offline
shell:

```zsh
cd "/Users/menamohamed/Documents/Default Project/dosec-targetforge-x"
export TARGETFORGE_OFFLINE=1
unset TARGETFORGE_TWSCRAPE_ENABLED TARGETFORGE_TWSCRAPE_APPROVAL XFETCH_API_KEY
unset TARGETFORGE_DATA_DIR TARGETFORGE_DB_PATH TARGETFORGE_REPORTS_DIR TWS_PROXY
export PILOT_ROOT="$(cat "$HOME/targetforge-pilots/CURRENT_LIVE_PILOT")"
.venv/bin/python -m targetforge_x.pilot_env verify --root "$PILOT_ROOT" \
  | tee "$PILOT_ROOT/verify-after.json"
```

Repeat the production baseline snippet from step 1, writing to
`$HOME/targetforge-pilots/prod-baseline-after.json`, then compare:

```zsh
cmp "$HOME/targetforge-pilots/prod-baseline-before.json" \
    "$HOME/targetforge-pilots/prod-baseline-after.json"
```

Expected: `pilot_env verify` returns `"ok": true` with
`evidence_rows == evidence_valid`; production baseline files are identical
(same DB SHA-256, evidence tree SHA-256, `integrity="ok"`, 8 investigations,
17 evidence rows, no checkpoint tables, no `-wal`/`-shm`/`-journal` sidecars).

Only after retaining the sanitized report/verification output, remove the
isolated root with an explicit prefix guard:

```zsh
case "$PILOT_ROOT" in
  "$HOME"/targetforge-pilots/live-pilot-*)
    rm -rf -- "$PILOT_ROOT" ;;
  *)
    echo "REFUSING cleanup: unexpected PILOT_ROOT=$PILOT_ROOT"; exit 1 ;;
esac
unset PILOT_ROOT TARGETFORGE_TWSCRAPE_ENABLED TARGETFORGE_TWSCRAPE_APPROVAL
export TARGETFORGE_OFFLINE=1
```

Record for the pilot: new investigation ID, run IDs, start/cancel/resume
idempotency keys, checkpoint ID, operation/request counts, final statuses,
evidence verification result, and before/after production hashes. Remaining
live-only verification: real X cursor/pagination behavior, real collector
session/rate-limit handling including HTTP 429, real process-restart stale-run
recovery, and cancellation timing against live latency; none of these is
claimed as proven by offline mocks.
