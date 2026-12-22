# Isolated live checkpoint/resume pilot — operator checklist

Status at preparation: **ready, not executed**. No live X request was made, no
xfetch credit was spent, no approval record was created, and production was
only opened read-only. Target commit: `da8b51d` plus the pilot watcher in this
change.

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
- `requests_used` and `resume_count` are **measured values read from the
  checkpoint and recorded**. Do not assert fixed counts; check only the
  documented invariants and bounds.

**Never use `inv_57976bc6baa6` or any historical investigation as the
live/cancel/resume target.** The pilot snapshot contains historical rows for
read-only integrity checks; all live actions must use the new investigation
created below. The start script also rejects any ID in the pilot's recorded
baseline investigation list.

Every shell block below is a self-contained subshell: it sets its own working
directory, environment and `set -euo pipefail`, derives `PILOT_ROOT` from the
pilot pointer file, and exits nonzero on any failed step without closing your
terminal or leaking variables. Run each block in a fresh terminal as noted.

## Stop conditions (fail closed)

Do not start or continue the live window if any of these is true:

- Any existing dev backend/frontend is still serving production paths
  (`127.0.0.1:8016` / `5176` observed), or the pilot backend is not the
  process listening on `127.0.0.1:8020`.
- `PILOT_ROOT` is not a fresh directory under `$HOME/targetforge-pilots/`, or
  `pilot_env verify` fails, or any pilot path overlaps production
  `data/`, `data/evidence/`, `data/targetforge_x.sqlite3` or `reports/`.
- The watcher has not written a matching armed marker before the start POST,
  the watcher outcome is `baseline_not_empty`, `timeout`,
  `checkpoint_inconsistent`, `cancel_rejected`, `cancel_failed`,
  `cancel_requested_unsettled`, `stopped_before_cancel` or
  `finalized_before_cancel`, or the checkpoint is not a fresh `resumable`
  cancellation checkpoint.
- `XFETCH_API_KEY` or `XFETCH_BASE_URL` is set, `TWS_PROXY` is set, or
  `xfetch-api-v1` appears in `/api/v1/capabilities`. (xfetch must be
  disabled; zero credits.)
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
- Cancel returns `cancel_requested: false`, or the run reaches
  `completed`/`exhausted` (or another non-`cancelled` `resumable` stop) before
  cancellation lands. Record the watcher outcome and stop; do not resume a
  completed run, do not reuse a historical investigation, and do not
  automatically start another investigation. If a resumable cancellation
  checkpoint is still required, only the operator may explicitly prepare a
  fresh pilot root and start over.

## 1. Offline preparation and baseline (Shell A)

```zsh
(
  set -euo pipefail
  cd "/Users/menamohamed/Documents/Default Project/dosec-targetforge-x"
  export TARGETFORGE_OFFLINE=1
  unset TARGETFORGE_TWSCRAPE_ENABLED TARGETFORGE_TWSCRAPE_APPROVAL XFETCH_API_KEY XFETCH_BASE_URL
  unset TARGETFORGE_DATA_DIR TARGETFORGE_DB_PATH TARGETFORGE_REPORTS_DIR TWS_PROXY TARGETFORGE_CREDIT_BUDGET
  mkdir -p "$HOME/targetforge-pilots"

  export PILOT_ROOT="$HOME/targetforge-pilots/live-pilot-$(date +%Y%m%d-%H%M%S)"
  case "$PILOT_ROOT" in
    "$HOME"/targetforge-pilots/live-pilot-*) ;;
    *) echo "STOP: unexpected PILOT_ROOT=$PILOT_ROOT"; exit 1 ;;
  esac
  .venv/bin/python -m targetforge_x.pilot_env prepare --root "$PILOT_ROOT"

  # Read-only production baseline (never opens Application or runs migrations).
  .venv/bin/python - <<'PY' | tee "$PILOT_ROOT/prod-baseline-before.json"
import json
import sqlite3
from pathlib import Path
from targetforge_x.pilot_env import _sha256_tree, sha256_file

db = Path("data/targetforge_x.sqlite3").resolve()
ev = Path("data/evidence").resolve()
reports = Path("reports").resolve()
with sqlite3.connect(f"{db.as_uri()}?mode=ro", uri=True) as conn:
    tables = sorted(
        row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
    )
    baseline = {
        "db_sha256": sha256_file(db),
        "evidence_tree_sha256": _sha256_tree(ev),
        "reports_tree_sha256": _sha256_tree(reports),
        "integrity": conn.execute("PRAGMA integrity_check").fetchone()[0],
        "fk_violations": len(conn.execute("PRAGMA foreign_key_check").fetchall()),
        "investigations": conn.execute("SELECT count(*) FROM investigations").fetchone()[0],
        "evidence_rows": conn.execute("SELECT count(*) FROM evidence").fetchone()[0],
        "checkpoint_tables": [
            table for table in tables
            if table in {"collection_checkpoints", "collection_checkpoint_responses"}
        ],
        "sidecars": sorted(
            path.name for path in db.parent.glob("targetforge_x.sqlite3-*")
        ),
    }
print(json.dumps(baseline, indent=2))
PY

  .venv/bin/python -m targetforge_x.pilot_env verify --root "$PILOT_ROOT" \
    | tee "$PILOT_ROOT/verify-before.json"

  # Record the pilot snapshot's historical investigation IDs and require an
  # empty checkpoint baseline before any watcher may arm.
  PILOT_ROOT="$PILOT_ROOT" .venv/bin/python - <<'PY'
import json
import os
import sqlite3
from pathlib import Path

root = Path(os.environ["PILOT_ROOT"]).resolve()
db = root / "data" / "targetforge_x.sqlite3"
with sqlite3.connect(f"{db.as_uri()}?mode=ro", uri=True) as conn:
    ids = [
        row[0] for row in conn.execute(
            "SELECT investigation_id FROM investigations ORDER BY investigation_id"
        )
    ]
    checkpoints = int(
        conn.execute("SELECT count(*) FROM collection_checkpoints").fetchone()[0]
    )
if checkpoints != 0:
    raise SystemExit("STOP: fresh pilot snapshot must have no checkpoint history")
payload = {"investigation_ids": ids, "checkpoint_rows": checkpoints}
(root / "baseline-investigation-ids.json").write_text(
    json.dumps(payload, indent=2) + "\n", encoding="utf-8"
)
print(json.dumps(payload, indent=2))
PY

  printf '%s\n' "$PILOT_ROOT" > "$HOME/targetforge-pilots/CURRENT_LIVE_PILOT"
  printf 'PILOT_ROOT=%s\n' "$PILOT_ROOT"
)
```

Production baseline observed at preparation: `integrity="ok"`,
`fk_violations=0`, `investigations=8`, `evidence_rows=17`,
`checkpoint_tables=[]`, `sidecars=[]`, DB SHA-256
`ef2a7361a1a520ba2ea97bb04605c23910346ca3466bea3900150464bbd62c49`,
evidence tree SHA-256
`ce5aa4c0e94da8452a92b9c3849b93e25dfbf0c241e7fb91afbc0a60377c6321`, and
reports tree SHA-256
`6eccdd2f73391f5e41e0bbfdab5da27423bb3e10f140d0eb0b9f9696647ed840`.

Expected `verify` output: `"ok": true`, `"isolation": "verified"`,
`"integrity_check": "ok"`, `"foreign_key_violations": 0`, both checkpoint
tables present, `"evidence_rows": 17`, `"evidence_valid": 17`, and protected
paths including the repository `data/`, `data/evidence/`, DB and `reports/`.

## 2. Live backend (Shell B) — only inside the explicitly authorized window

Stop the currently running dev backend/frontend that use production paths
before starting (as observed: API on `127.0.0.1:8016`, Vite on `5176`). Do not
use those ports for the pilot.

```zsh
(
  set -euo pipefail
  cd "/Users/menamohamed/Documents/Default Project/dosec-targetforge-x"
  for port in 8016 5176 8020; do
    if lsof -nP -iTCP:"$port" -sTCP:LISTEN >/dev/null 2>&1; then
      echo "STOP: port $port is already in use; stop existing servers first"
      exit 1
    fi
  done

  export PILOT_ROOT="$(cat "$HOME/targetforge-pilots/CURRENT_LIVE_PILOT")"
  unset TARGETFORGE_OFFLINE TARGETFORGE_CREDIT_BUDGET TWS_PROXY XFETCH_API_KEY XFETCH_BASE_URL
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
import os
from pathlib import Path

import uvicorn

from targetforge_x.api.app import create_app
from targetforge_x.pilot_env import load_pilot_environment

env = load_pilot_environment(os.environ["PILOT_ROOT"])
app = env.open_application()  # revalidates isolation from the manifest
root = env.root.resolve()
settings = app.settings
paths = {
    "data_dir": Path(settings.data_dir).resolve(),
    "db_path": Path(settings.db_path).resolve(),
    "evidence_dir": Path(settings.evidence_dir).resolve(),
    "reports_dir": Path(settings.reports_dir).resolve(),
    "evidence_manager_dir": Path(app.evidence.evidence_dir).resolve(),
    "repository_db_path": Path(app.repository.db_path).resolve(),
}
for name, path in paths.items():
    if not path.is_relative_to(root):
        raise SystemExit(f"STOP: {name} escapes pilot root: {path}")
if (
    paths["db_path"] != env.db_path.resolve()
    or paths["data_dir"] != env.data_dir.resolve()
    or paths["evidence_dir"] != env.evidence_dir.resolve()
    or paths["reports_dir"] != env.reports_dir.resolve()
    or paths["evidence_manager_dir"] != env.evidence_dir.resolve()
    or paths["repository_db_path"] != env.db_path.resolve()
):
    raise SystemExit("STOP: application write paths differ from the pilot environment")
print(
    "PILOT_ISOLATION_OK",
    {name: str(path) for name, path in paths.items()},
    flush=True,
)
uvicorn.run(create_app(app), host="127.0.0.1", port=8020)
PY
)
```

## 3. Read-only preflight (Shell C)

Run while Shell B is serving. This block never sends a live collection
request.

```zsh
(
  set -euo pipefail
  cd "/Users/menamohamed/Documents/Default Project/dosec-targetforge-x"
  export PILOT_ROOT="$(cat "$HOME/targetforge-pilots/CURRENT_LIVE_PILOT")"
  export PILOT_API="http://127.0.0.1:8020"

  for port in 8016 5176; do
    if lsof -nP -iTCP:"$port" -sTCP:LISTEN >/dev/null 2>&1; then
      echo "STOP: production port $port is still listening"
      exit 1
    fi
  done
  lsof -nP -iTCP:8020 -sTCP:LISTEN >/dev/null

  curl -sS "$PILOT_API/health" | tee "$PILOT_ROOT/health.json" | .venv/bin/python -m json.tool
  curl -sS "$PILOT_API/api/v1/capabilities" | tee "$PILOT_ROOT/capabilities.json" | .venv/bin/python -m json.tool
  curl -sS "$PILOT_API/api/v1/preflight?username=black1hp&limit=10&provider_id=twscrape" \
    | tee "$PILOT_ROOT/preflight.json" | .venv/bin/python -m json.tool

  PILOT_ROOT="$PILOT_ROOT" .venv/bin/python - <<'PY'
import json
import os
from pathlib import Path

root = Path(os.environ["PILOT_ROOT"])
health = json.loads((root / "health.json").read_text(encoding="utf-8"))
caps = json.loads((root / "capabilities.json").read_text(encoding="utf-8"))
preflight = json.loads((root / "preflight.json").read_text(encoding="utf-8"))

provider_ids = [item["provider_id"] for item in caps["providers"]]
if "xfetch-api-v1" in provider_ids or set(provider_ids) != {"x-live-blocked", "twscrape"}:
    raise SystemExit(f"STOP: unexpected provider registry: {provider_ids}")
tw = next(item for item in health["providers"] if item["provider_id"] == "twscrape")
if tw["status"] != "PARTIAL":
    raise SystemExit(f"STOP: twscrape health is {tw['status']!r}, expected PARTIAL")
for needle in (
    "Session pool: 1 account(s), 1 active, 0 locked queue(s), 0 proxied.",
    "Approval expires 2026-12-31T23:59:59+00:00.",
):
    if needle not in tw.get("detail", ""):
        raise SystemExit(f"STOP: twscrape health detail missing: {needle}")

expected = {
    "target_username": "black1hp",
    "requested_limit": 10,
    "provider_id": "twscrape",
    "provider_status": "PARTIAL",
    "live_start_possible": True,
    "primary_blocker": None,
    "provider_policy": "twscrape-first-v1",
    "live_start_will_spend_credits": False,
    "balance_refreshed_by_network": False,
}
for key, value in expected.items():
    if preflight.get(key) != value:
        raise SystemExit(
            f"STOP: preflight {key}={preflight.get(key)!r}, expected {value!r}"
        )
estimate = preflight.get("estimate") or {}
if estimate.get("status") != "zero_cost" or estimate.get("maximum_credits") != 0:
    raise SystemExit(f"STOP: unexpected estimate: {estimate}")
limits = preflight.get("limits") or {}
if (
    limits.get("requested_max_requests") != 18
    or limits.get("effective_max_requests") != 18
    or limits.get("allowed") is not True
    or limits.get("errors") != []
):
    raise SystemExit(f"STOP: unexpected limits: {limits}")
plan = preflight.get("collection_plan") or {}
if (
    plan.get("per_dataset_limit") != 10
    or plan.get("max_requests") != 18
    or plan.get("max_credits_at_published_rates") != 0
    or plan.get("search_mode") != "scoped"
):
    raise SystemExit(f"STOP: unexpected collection_plan: {plan}")
print(json.dumps({
    "provider_ids": provider_ids,
    "twscrape_health": tw["status"],
    "live_start_possible": preflight["live_start_possible"],
    "effective_max_requests": limits["effective_max_requests"],
    "per_dataset_limit": plan["per_dataset_limit"],
    "search_mode": plan["search_mode"],
}, indent=2))
PY
)
```

Expected:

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

## 4. Arm the cancellation watcher (Shell W, terminal W)

Run this in its own terminal. It starts in the foreground, confirms the
isolated checkpoint baseline is empty, writes
`$PILOT_ROOT/watcher-armed.json`, then polls the isolated checkpoint
read-only. On the first new checkpoint with `requests_used >= 1` or
`pending_operation`, it sends **one** cooperative cancel to the loopback API
with the active idempotency key and waits for the checkpoint to settle.

Exit codes/outcomes: `0` only for `cancel_sent_resumable`; `3` for
`finalized_before_cancel` or `stopped_before_cancel` (no cancel sent/retried;
record and stop); `2` for `cancel_rejected`, `cancel_failed` or
`cancel_requested_unsettled`; `4` timeout; `5` `baseline_not_empty`; `6`
`checkpoint_inconsistent`.

```zsh
(
  set -euo pipefail
  cd "/Users/menamohamed/Documents/Default Project/dosec-targetforge-x"
  export PILOT_ROOT="$(cat "$HOME/targetforge-pilots/CURRENT_LIVE_PILOT")"
  export START_KEY="pilot-start-001"
  unset TARGETFORGE_TWSCRAPE_ENABLED TARGETFORGE_TWSCRAPE_APPROVAL XFETCH_API_KEY XFETCH_BASE_URL
  unset TARGETFORGE_DATA_DIR TARGETFORGE_DB_PATH TARGETFORGE_REPORTS_DIR TWS_PROXY TARGETFORGE_CREDIT_BUDGET
  export TARGETFORGE_OFFLINE=1
  .venv/bin/python -m targetforge_x.pilot_watcher watch \
    --root "$PILOT_ROOT" --key "$START_KEY" --port 8020
)
```

The watcher process does not make X/Qwitter/provider requests and does not
start investigations. Do not continue until Shell D's `wait-armed` succeeds.

## 5. Start the new investigation while the watcher is armed (Shell D, terminal D)

This block waits for the watcher's matching armed marker **before** creating
any request. The start JSON is built with Python and sent with
`curl --data-binary @file`; no shell variable is interpolated inside a JSON
string literal. No `dataset_limits` or `approved_credits` are sent.

```zsh
(
  set -euo pipefail
  cd "/Users/menamohamed/Documents/Default Project/dosec-targetforge-x"
  export PILOT_ROOT="$(cat "$HOME/targetforge-pilots/CURRENT_LIVE_PILOT")"
  export PILOT_API="http://127.0.0.1:8020"
  export START_KEY="pilot-start-001"

  .venv/bin/python -m targetforge_x.pilot_watcher wait-armed \
    --root "$PILOT_ROOT" --key "$START_KEY" --timeout 60

  PILOT_ROOT="$PILOT_ROOT" START_KEY="$START_KEY" .venv/bin/python - <<'PY'
import json
import os
from pathlib import Path

root = Path(os.environ["PILOT_ROOT"])
key = os.environ["START_KEY"]
if not key or key == "$START_KEY" or "$" in key:
    raise SystemExit("STOP: START_KEY did not expand safely")
payload = {
    "username": "black1hp",
    "limit": 10,
    "provider_id": "twscrape",
    "scope": "disposable checkpoint/resume pilot",
    "idempotency_key": key,
}
target = root / "start-request.json"
target.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
print(f"WROTE {target}")
PY

  PILOT_ROOT="$PILOT_ROOT" START_KEY="$START_KEY" .venv/bin/python - <<'PY'
import json
import os
from pathlib import Path

root = Path(os.environ["PILOT_ROOT"])
payload = json.loads((root / "start-request.json").read_text(encoding="utf-8"))
expected_keys = {"username", "limit", "provider_id", "scope", "idempotency_key"}
if set(payload) != expected_keys:
    raise SystemExit(f"STOP: unexpected start request fields: {sorted(payload)}")
if payload.get("idempotency_key") != os.environ["START_KEY"]:
    raise SystemExit("STOP: start request idempotency key was not expanded safely")
if "$" in str(payload.get("idempotency_key")) or payload.get("provider_id") != "twscrape":
    raise SystemExit("STOP: unsafe start request payload")
if payload.get("username") != "black1hp" or payload.get("limit") != 10:
    raise SystemExit("STOP: unexpected target or limit in start payload")
print("START_PAYLOAD_OK", json.dumps(payload, sort_keys=True))
PY

  HTTP_CODE="$(curl -sS -o "$PILOT_ROOT/start-cancel-response.json" -w '%{http_code}' \
    -X POST "$PILOT_API/api/v1/investigations" \
    -H 'Content-Type: application/json' \
    --data-binary @"$PILOT_ROOT/start-request.json")"
  printf 'START_HTTP=%s\n' "$HTTP_CODE"
  if [[ "$HTTP_CODE" != "201" ]]; then
    .venv/bin/python -m json.tool "$PILOT_ROOT/start-cancel-response.json" || true
    echo "STOP: expected HTTP 201 from start; record outcome and do not resume"
    exit 1
  fi
  .venv/bin/python -m json.tool "$PILOT_ROOT/start-cancel-response.json"

  PILOT_ROOT="$PILOT_ROOT" START_KEY="$START_KEY" .venv/bin/python - <<'PY'
import json
import os
import sqlite3
import time
from pathlib import Path

root = Path(os.environ["PILOT_ROOT"])
response = json.loads((root / "start-cancel-response.json").read_text(encoding="utf-8"))
baseline = json.loads(
    (root / "baseline-investigation-ids.json").read_text(encoding="utf-8")
)
iid = response["investigation"]["investigation_id"]
if iid in baseline["investigation_ids"] or iid == "inv_57976bc6baa6":
    raise SystemExit(f"STOP: start reused a historical investigation: {iid}")
run = response["run"]
if run.get("provider") != "twscrape":
    raise SystemExit("STOP: unexpected provider in start response")

outcome_path = root / "watcher-outcome.json"
deadline = time.monotonic() + 30
while not outcome_path.is_file() and time.monotonic() < deadline:
    time.sleep(0.05)
if not outcome_path.is_file():
    raise SystemExit("STOP: watcher outcome missing; do not resume")
outcome = json.loads(outcome_path.read_text(encoding="utf-8"))

db = root / "data" / "targetforge_x.sqlite3"
with sqlite3.connect(f"{db.as_uri()}?mode=ro", uri=True) as conn:
    rows = conn.execute(
        "SELECT checkpoint_id, status, state_json FROM collection_checkpoints "
        "WHERE investigation_id=?",
        (iid,),
    ).fetchall()
if len(rows) != 1:
    raise SystemExit(f"STOP: expected exactly one checkpoint row, found {len(rows)}")
cp_id, cp_status, state_json = rows[0]
state = json.loads(state_json)
summary = {
    "investigation_id": iid,
    "run_id": run.get("run_id"),
    "run_status": run.get("status"),
    "run_error_code": run.get("error_code"),
    "checkpoint_id": cp_id,
    "checkpoint_status": state.get("status"),
    "requests_used_measured": state.get("requests_used"),
    "max_requests": state.get("max_requests"),
    "resume_count_measured": state.get("resume_count"),
    "stop_reason": state.get("stop_reason"),
    "pending_operation": state.get("pending_operation"),
    "raw_retained": state.get("raw_retained"),
    "operations": [
        {"key": op.get("key"), "status": op.get("status")}
        for op in state.get("operations", [])
    ],
    "watcher_outcome": outcome.get("outcome"),
    "watcher_exit_code": outcome.get("exit_code"),
}
print(json.dumps(summary, indent=2))

if outcome.get("outcome") != "cancel_sent_resumable" or outcome.get("exit_code") != 0:
    raise SystemExit(
        "STOP: run did not cancel into a resumable checkpoint; record the watcher "
        "outcome and do not resume or reuse history"
    )
if cp_status != "resumable" or state.get("status") != "resumable":
    raise SystemExit("STOP: checkpoint is not resumable; do not resume")
if state.get("stop_reason") != "cancelled" or run.get("error_code") != "cancelled":
    raise SystemExit("STOP: run was not stopped by cancellation; do not resume")
if state.get("pending_operation") is not None:
    raise SystemExit("STOP: pending operation was not cleared")
requests_used = int(state.get("requests_used") or 0)
max_requests = int(state.get("max_requests") or 0)
if max_requests != 18 or not (1 <= requests_used <= max_requests):
    raise SystemExit(
        f"STOP: measured requests_used={requests_used} max_requests={max_requests} outside bounds"
    )
if int(state.get("resume_count") or 0) != 0:
    raise SystemExit("STOP: fresh cancelled checkpoint reports an unexpected resume_count")
if state.get("raw_retained") is not True:
    raise SystemExit("STOP: resumable cancellation checkpoint must retain raw responses")

(root / "pilot-state.json").write_text(
    json.dumps(
        {
            "investigation_id": iid,
            "run_id": run.get("run_id"),
            "checkpoint_id": cp_id,
            "start_key": os.environ["START_KEY"],
            "resume_key": "pilot-resume-001",
            "cancel_requests_used_measured": state.get("requests_used"),
            "cancel_resume_count_measured": state.get("resume_count"),
        },
        indent=2,
    ) + "\n",
    encoding="utf-8",
)
PY
)
```

Expected: watcher outcome `cancel_sent_resumable` with exit code `0`; HTTP
`201`; response is the **new** investigation ID (not in the recorded baseline
list and not `inv_57976bc6baa6`); run `error_code="cancelled"` (expected run
status `PARTIAL_LIVE_SUCCESS` with profile already persisted); checkpoint
status `resumable`, `stop_reason="cancelled"`, `pending_operation=null`,
`max_requests=18`, `raw_retained=true`, and `requests_used_measured` /
`resume_count_measured` printed and recorded (bounds checked, not fixed).
If the watcher outcome is `finalized_before_cancel`, `stopped_before_cancel`
or anything other than `cancel_sent_resumable`, stop and record the outcome;
there is no resumable cancellation checkpoint to continue with, and no
automatic resume or new investigation is started.

## 6. Resume the same new investigation and verify (Shell R)

This block derives the investigation ID from `pilot-state.json`; it does not
depend on variables from Shell D's terminal. Resume/duplicate JSON is built
with Python and sent with `curl --data-binary @file`.

```zsh
(
  set -euo pipefail
  cd "/Users/menamohamed/Documents/Default Project/dosec-targetforge-x"
  export PILOT_ROOT="$(cat "$HOME/targetforge-pilots/CURRENT_LIVE_PILOT")"
  export PILOT_API="http://127.0.0.1:8020"
  export RESUME_KEY="pilot-resume-001"

  INV_ID="$(PILOT_ROOT="$PILOT_ROOT" .venv/bin/python -c 'import json, os; from pathlib import Path; print(json.loads((Path(os.environ["PILOT_ROOT"]) / "pilot-state.json").read_text())["investigation_id"])')"
  export INV_ID
  printf 'INV_ID=%s\n' "$INV_ID"

  PILOT_ROOT="$PILOT_ROOT" RESUME_KEY="$RESUME_KEY" .venv/bin/python - <<'PY'
import json
import os
from pathlib import Path

root = Path(os.environ["PILOT_ROOT"])
key = os.environ["RESUME_KEY"]
if not key or "$" in key:
    raise SystemExit("STOP: RESUME_KEY is invalid")
payload = {"provider_id": "twscrape", "idempotency_key": key}
for name in ("resume-request.json", "duplicate-request.json"):
    (root / name).write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
print("RESUME_PAYLOAD_OK", json.dumps(payload, sort_keys=True))
PY

  HTTP_CODE="$(curl -sS -o "$PILOT_ROOT/resume-response.json" -w '%{http_code}' \
    -X POST "$PILOT_API/api/v1/investigations/$INV_ID/collect" \
    -H 'Content-Type: application/json' \
    --data-binary @"$PILOT_ROOT/resume-request.json")"
  printf 'RESUME_HTTP=%s\n' "$HTTP_CODE"
  if [[ "$HTTP_CODE" != "200" ]]; then
    .venv/bin/python -m json.tool "$PILOT_ROOT/resume-response.json" || true
    echo "STOP: expected HTTP 200 from resume; honor rate limits and do not retry"
    exit 1
  fi
  .venv/bin/python -m json.tool "$PILOT_ROOT/resume-response.json"

  PILOT_ROOT="$PILOT_ROOT" INV_ID="$INV_ID" .venv/bin/python - <<'PY'
import json
import os
import sqlite3
from pathlib import Path

root = Path(os.environ["PILOT_ROOT"])
iid = os.environ["INV_ID"]
db = root / "data" / "targetforge_x.sqlite3"
with sqlite3.connect(f"{db.as_uri()}?mode=ro", uri=True) as conn:
    row = conn.execute(
        "SELECT checkpoint_id, status, state_json FROM collection_checkpoints "
        "WHERE investigation_id=?",
        (iid,),
    ).fetchone()
if row is None:
    raise SystemExit("STOP: checkpoint missing after resume")
cp_id, cp_status, state_json = row
state = json.loads(state_json)
with sqlite3.connect(f"{db.as_uri()}?mode=ro", uri=True) as conn:
    conn_count = int(
        conn.execute(
            "SELECT count(*) FROM collection_checkpoint_responses WHERE checkpoint_id=?",
            (cp_id,),
        ).fetchone()[0]
    )
snapshot = {
    "checkpoint_id": cp_id,
    "checkpoint_status": state.get("status"),
    "requests_used_measured": state.get("requests_used"),
    "max_requests": state.get("max_requests"),
    "resume_count_measured": state.get("resume_count"),
    "stop_reason": state.get("stop_reason"),
    "pending_operation": state.get("pending_operation"),
    "raw_retained": state.get("raw_retained"),
    "checkpoint_response_rows": conn_count,
    "issues": state.get("issues"),
}
print("CHECKPOINT_AFTER_RESUME", json.dumps(snapshot, indent=2))
if cp_status != "completed" or state.get("status") != "completed":
    raise SystemExit("STOP: resumed checkpoint is not completed")
if state.get("pending_operation") is not None:
    raise SystemExit("STOP: resumed checkpoint still has a pending operation")
if state.get("raw_retained") is not False or conn_count != 0:
    raise SystemExit("STOP: completed checkpoint did not prune raw responses")
max_requests = int(state.get("max_requests") or 0)
requests_used = int(state.get("requests_used") or 0)
if max_requests != 18 or not (1 <= requests_used <= min(6, max_requests)):
    raise SystemExit(
        f"STOP: measured requests_used={requests_used} outside approved-shape bounds"
    )
if int(state.get("resume_count") or 0) < 1:
    raise SystemExit("STOP: resume_count did not record a resume attempt")
(root / "checkpoint-after-resume.json").write_text(
    json.dumps(snapshot, indent=2) + "\n", encoding="utf-8"
)
PY

  HTTP_CODE="$(curl -sS -o "$PILOT_ROOT/duplicate-response.json" -w '%{http_code}' \
    -X POST "$PILOT_API/api/v1/investigations/$INV_ID/collect" \
    -H 'Content-Type: application/json' \
    --data-binary @"$PILOT_ROOT/duplicate-request.json")"
  printf 'DUPLICATE_HTTP=%s\n' "$HTTP_CODE"
  .venv/bin/python -m json.tool "$PILOT_ROOT/duplicate-response.json"
  if [[ "$HTTP_CODE" != "409" ]]; then
    echo "STOP: duplicate idempotency key was not rejected with 409"
    exit 1
  fi

  HTTP_CODE="$(curl -sS -o "$PILOT_ROOT/evidence-verify.json" -w '%{http_code}' \
    -X POST "$PILOT_API/api/v1/investigations/$INV_ID/evidence/verify")"
  printf 'EVIDENCE_VERIFY_HTTP=%s\n' "$HTTP_CODE"
  .venv/bin/python -m json.tool "$PILOT_ROOT/evidence-verify.json"
  if [[ "$HTTP_CODE" != "200" ]]; then
    echo "STOP: evidence verification request failed"
    exit 1
  fi

  HTTP_CODE="$(curl -sS -o "$PILOT_ROOT/report.json" -w '%{http_code}' \
    "$PILOT_API/api/v1/investigations/$INV_ID")"
  printf 'REPORT_HTTP=%s\n' "$HTTP_CODE"
  if [[ "$HTTP_CODE" != "200" ]]; then
    echo "STOP: report request failed"
    exit 1
  fi

  HTTP_CODE="$(curl -sS -o "$PILOT_ROOT/export-report.json" -w '%{http_code}' \
    "$PILOT_API/api/v1/investigations/$INV_ID/export?format=json")"
  printf 'EXPORT_HTTP=%s\n' "$HTTP_CODE"
  if [[ "$HTTP_CODE" != "200" ]]; then
    echo "STOP: report export failed"
    exit 1
  fi

  PILOT_ROOT="$PILOT_ROOT" .venv/bin/python - <<'PY'
import json
import os
import sqlite3
from pathlib import Path

root = Path(os.environ["PILOT_ROOT"])
state = json.loads((root / "pilot-state.json").read_text(encoding="utf-8"))
iid = state["investigation_id"]
resume = json.loads((root / "resume-response.json").read_text(encoding="utf-8"))
duplicate = json.loads((root / "duplicate-response.json").read_text(encoding="utf-8"))
verify = json.loads((root / "evidence-verify.json").read_text(encoding="utf-8"))
report = json.loads((root / "report.json").read_text(encoding="utf-8"))
after_resume = json.loads(
    (root / "checkpoint-after-resume.json").read_text(encoding="utf-8")
)
manifest = json.loads((root / "pilot_manifest.json").read_text(encoding="utf-8"))
baseline = json.loads(
    (root / "baseline-investigation-ids.json").read_text(encoding="utf-8")
)
if iid in baseline["investigation_ids"] or iid == "inv_57976bc6baa6":
    raise SystemExit("STOP: report refers to a historical investigation")
if resume["investigation"]["investigation_id"] != iid:
    raise SystemExit("STOP: resume response investigation mismatch")
if duplicate.get("detail", {}).get("code") != "duplicate_live_request":
    raise SystemExit(f"STOP: unexpected duplicate response: {duplicate}")
if verify.get("status") != "VERIFIED" or verify.get("all_valid") is not True:
    raise SystemExit(f"STOP: evidence verification failed: {verify}")
if verify.get("references_valid") is not True:
    raise SystemExit("STOP: evidence references invalid")
if verify.get("evidence_count") != verify.get("verified_count"):
    raise SystemExit("STOP: evidence count mismatch")
integrity = report.get("evidence_integrity") or {}
if integrity.get("status") != "VERIFIED" or integrity.get("all_valid") is not True:
    raise SystemExit("STOP: report evidence integrity is not VERIFIED")
investigation = report["investigation"]
if (
    investigation["investigation_id"] != iid
    or investigation["target_username"] != "black1hp"
    or investigation["provider"] != "twscrape"
    or investigation["status"] != "PARTIAL_LIVE_SUCCESS"
):
    raise SystemExit(f"STOP: unexpected investigation report fields: {investigation}")
if report.get("report_status") != "PARTIAL_LIVE_SUCCESS":
    raise SystemExit("STOP: expected PARTIAL_LIVE_SUCCESS report status")
run = resume["run"]
if run.get("status") != "PARTIAL_LIVE_SUCCESS":
    raise SystemExit(f"STOP: unexpected resume run status: {run.get('status')}")
if run.get("error_code") == "cancelled":
    raise SystemExit("STOP: resume response still reports cancelled")

db = root / "data" / "targetforge_x.sqlite3"
with sqlite3.connect(f"{db.as_uri()}?mode=ro", uri=True) as conn:
    rows = conn.execute(
        "SELECT checkpoint_id, status, state_json FROM collection_checkpoints "
        "WHERE investigation_id=?",
        (iid,),
    ).fetchall()
    sidecars = sorted(path.name for path in db.parent.glob("targetforge_x.sqlite3-*"))
if len(rows) != 1:
    raise SystemExit(f"STOP: expected one checkpoint row after resume, found {len(rows)}")
cp_id, cp_status, payload = rows[0]
final = json.loads(payload)
if cp_id != state["checkpoint_id"] or cp_status != "completed":
    raise SystemExit("STOP: checkpoint identity or status changed unexpectedly")
if final.get("requests_used") != after_resume["requests_used_measured"]:
    raise SystemExit("STOP: duplicate request changed measured requests_used")
if final.get("resume_count") != after_resume["resume_count_measured"]:
    raise SystemExit("STOP: duplicate request changed measured resume_count")
issues = final.get("issues") or {}
for dataset in (
    "about", "followers", "following", "verified_followers",
    "referenced_tweets", "media",
):
    if issues.get(dataset) != "review_required":
        raise SystemExit(f"STOP: unapproved dataset {dataset} was not review_required")
fail_closed_issues = {
    "rate_limited", "http_401", "http_403", "no_active_account",
    "access_blocked", "offline_mode", "cancelled", "malformed_response",
    "incomplete_page", "invalid_checkpoint", "checkpoint_incompatible",
    "checkpoint_budget_exhausted", "request_budget_exhausted",
}
for dataset in ("posts", "replies", "mentions", "received", "from_target"):
    issue = issues.get(dataset)
    if issue in fail_closed_issues:
        raise SystemExit(f"STOP: approved dataset {dataset} reported issue {issue!r}")

reports_dir = (root / "reports").resolve()
report_files = sorted(
    path.relative_to(reports_dir).as_posix()
    for path in reports_dir.rglob("*")
    if path.is_file()
)
if not report_files:
    raise SystemExit("STOP: export did not write an artifact under the pilot reports dir")
if manifest["paths"]["reports_dir"] != str(reports_dir):
    raise SystemExit("STOP: pilot manifest reports_dir mismatch")
evidence_dir = (root / "data" / "evidence").resolve()
for path in (root / "data").rglob("*"):
    if path.is_file() and "evidence" in path.parts and not path.resolve().is_relative_to(evidence_dir):
        raise SystemExit(f"STOP: evidence artifact outside pilot evidence dir: {path}")

summary = {
    "investigation_id": iid,
    "target": investigation["target_username"],
    "provider": investigation["provider"],
    "run_status": run.get("status"),
    "run_error_code": run.get("error_code"),
    "investigation_status": investigation["status"],
    "report_status": report.get("report_status"),
    "evidence_integrity": integrity.get("status"),
    "evidence_count": verify.get("evidence_count"),
    "checkpoint_id": cp_id,
    "checkpoint_status": cp_status,
    "requests_used_measured": final.get("requests_used"),
    "max_requests": final.get("max_requests"),
    "resume_count_measured": final.get("resume_count"),
    "stop_reason": final.get("stop_reason"),
    "raw_retained": final.get("raw_retained"),
    "pilot_report_artifacts": report_files,
    "pilot_sidecars": sidecars,
    "latest_runs": [
        {k: item.get(k) for k in ("run_id", "status", "error_code")}
        for item in report["collection"]["runs"][-2:]
    ],
    "records": report["collection"]["records_collected"],
}
print(json.dumps(summary, indent=2))
state.update({
    "final_requests_used_measured": final.get("requests_used"),
    "final_resume_count_measured": final.get("resume_count"),
    "final_checkpoint_status": cp_status,
    "final_status": investigation["status"],
    "evidence_integrity": integrity.get("status"),
})
(root / "pilot-state.json").write_text(
    json.dumps(state, indent=2) + "\n", encoding="utf-8"
)
PY
)
```

Expected:

- Resume HTTP `200`; run `status="PARTIAL_LIVE_SUCCESS"` with a non-cancelled
  outcome; new investigation status `PARTIAL_LIVE_SUCCESS`.
- Checkpoint status `completed`, `raw_retained=false`, pending operation
  cleared, raw checkpoint response rows pruned (`checkpoint_response_rows=0`),
  unapproved datasets remain `review_required`.
- `requests_used_measured` and `resume_count_measured` are printed and
  recorded from the checkpoint; only invariants/bounds are enforced
  (`requests_used` within the approved six-operation shape and
  `max_requests=18`; `resume_count` records the resume attempt). Do not assume
  fixed values.
- Evidence verify status `VERIFIED`; report evidence integrity `VERIFIED`;
  new investigation status `PARTIAL_LIVE_SUCCESS`.
- Duplicate resume key returns HTTP `409`,
  `detail.code="duplicate_live_request"`, and leaves measured
  `requests_used` / `resume_count` unchanged.
- The exported report artifact is written under `$PILOT_ROOT/reports/` only.
- If resume returns HTTP `409` with `rate_limit_wait`,
  `checkpoint_budget_exhausted`, `checkpoint_incompatible` or
  `invalid_checkpoint`, or a run hits `rate_limited`/`http_401`/`http_403`/
  `access_blocked`, stop, record the state and honor any rate-limit reset or
  pool unlock; do not retry or edit the DB.

## 7. Stop, verify, compare, restore offline (Shell Z)

Stop the pilot backend (Ctrl-C in Shell B's terminal) and ensure the watcher
terminal has exited. Then run this self-contained offline verification block.

```zsh
(
  set -euo pipefail
  cd "/Users/menamohamed/Documents/Default Project/dosec-targetforge-x"
  export TARGETFORGE_OFFLINE=1
  unset TARGETFORGE_TWSCRAPE_ENABLED TARGETFORGE_TWSCRAPE_APPROVAL XFETCH_API_KEY XFETCH_BASE_URL
  unset TARGETFORGE_DATA_DIR TARGETFORGE_DB_PATH TARGETFORGE_REPORTS_DIR TWS_PROXY TARGETFORGE_CREDIT_BUDGET
  export PILOT_ROOT="$(cat "$HOME/targetforge-pilots/CURRENT_LIVE_PILOT")"

  .venv/bin/python -m targetforge_x.pilot_env verify --root "$PILOT_ROOT" \
    | tee "$PILOT_ROOT/verify-after.json"

  # Repeat the production baseline with the same fields and compare bytes.
  .venv/bin/python - <<'PY' | tee "$PILOT_ROOT/prod-baseline-after.json"
import json
import sqlite3
from pathlib import Path
from targetforge_x.pilot_env import _sha256_tree, sha256_file

db = Path("data/targetforge_x.sqlite3").resolve()
ev = Path("data/evidence").resolve()
reports = Path("reports").resolve()
with sqlite3.connect(f"{db.as_uri()}?mode=ro", uri=True) as conn:
    tables = sorted(
        row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
    )
    baseline = {
        "db_sha256": sha256_file(db),
        "evidence_tree_sha256": _sha256_tree(ev),
        "reports_tree_sha256": _sha256_tree(reports),
        "integrity": conn.execute("PRAGMA integrity_check").fetchone()[0],
        "fk_violations": len(conn.execute("PRAGMA foreign_key_check").fetchall()),
        "investigations": conn.execute("SELECT count(*) FROM investigations").fetchone()[0],
        "evidence_rows": conn.execute("SELECT count(*) FROM evidence").fetchone()[0],
        "checkpoint_tables": [
            table for table in tables
            if table in {"collection_checkpoints", "collection_checkpoint_responses"}
        ],
        "sidecars": sorted(
            path.name for path in db.parent.glob("targetforge_x.sqlite3-*")
        ),
    }
print(json.dumps(baseline, indent=2))
PY
  cmp "$PILOT_ROOT/prod-baseline-before.json" \
      "$PILOT_ROOT/prod-baseline-after.json"

  PILOT_ROOT="$PILOT_ROOT" .venv/bin/python - <<'PY'
import json
import os
from pathlib import Path

root = Path(os.environ["PILOT_ROOT"])
verify = json.loads((root / "verify-after.json").read_text(encoding="utf-8"))
if verify.get("ok") is not True or verify.get("isolation") != "verified":
    raise SystemExit("STOP: pilot verify-after failed")
if verify.get("evidence_rows") != verify.get("evidence_valid"):
    raise SystemExit("STOP: pilot evidence count mismatch after run")
manifest = json.loads((root / "pilot_manifest.json").read_text(encoding="utf-8"))
for name, path in manifest["paths"].items():
    resolved = Path(path).resolve()
    if not resolved.is_relative_to(root.resolve()):
        raise SystemExit(f"STOP: manifest {name} escapes pilot root: {resolved}")
before = json.loads(
    (root / "prod-baseline-before.json").read_text(encoding="utf-8")
)
after = json.loads(
    (root / "prod-baseline-after.json").read_text(encoding="utf-8")
)
if before != after:
    raise SystemExit("STOP: production baseline changed during pilot")
if before.get("integrity") != "ok" or before.get("fk_violations") != 0:
    raise SystemExit("STOP: production baseline integrity is not clean")
if before.get("checkpoint_tables") or before.get("sidecars"):
    raise SystemExit("STOP: production has checkpoint tables or DB sidecars")
print(json.dumps({"production_unchanged": True, "after": after}, indent=2))
PY
)
```

Expected: `pilot_env verify` returns `"ok": true` with
`evidence_rows == evidence_valid`; all pilot manifest paths stay under
`$PILOT_ROOT`; production baseline fields remain identical to preparation
(same DB/evidence/reports tree SHA-256 values, `integrity="ok"`,
`investigations=8`, `evidence_rows=17`, no checkpoint tables, no
`-wal`/`-shm`/`-journal` sidecars). If any production value differs, stop and
investigate before cleanup.

Only after retaining the sanitized report/verification output (including the
measured `requests_used` / `resume_count`, watcher outcome, and before/after
production hashes), remove the isolated root with an explicit prefix guard:

```zsh
(
  set -euo pipefail
  export PILOT_ROOT="$(cat "$HOME/targetforge-pilots/CURRENT_LIVE_PILOT")"
  case "$PILOT_ROOT" in
    "$HOME"/targetforge-pilots/live-pilot-*)
      if [[ -f "$PILOT_ROOT/pilot_manifest.json" ]]; then
        rm -rf -- "$PILOT_ROOT"
      else
        echo "REFUSING cleanup: no pilot manifest at $PILOT_ROOT"
        exit 1
      fi
      ;;
    *)
      echo "REFUSING cleanup: unexpected PILOT_ROOT=$PILOT_ROOT"
      exit 1
      ;;
  esac
  rm -f -- "$HOME/targetforge-pilots/CURRENT_LIVE_PILOT"
  unset PILOT_ROOT TARGETFORGE_TWSCRAPE_ENABLED TARGETFORGE_TWSCRAPE_APPROVAL
  export TARGETFORGE_OFFLINE=1
)
```

Record for the pilot: new investigation ID, run IDs, start/cancel/resume
idempotency keys, checkpoint ID, measured `requests_used` and `resume_count`
values (not fixed assumptions), operation/request counts, watcher outcome and
exit code, final statuses, evidence verification result, and before/after
production hashes. Remaining live-only verification: real X cursor/pagination
behavior, real collector session/rate-limit handling including HTTP 429, real
process-restart stale-run recovery, and cancellation timing against live
latency; none of these is claimed as proven by offline mocks.
