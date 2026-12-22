"""Event-driven cancellation watcher for the isolated live pilot.

The watcher only reads the isolated pilot SQLite checkpoint table (read-only)
and, once a *new* checkpoint reserves its first request, calls the local pilot
API's cooperative ``POST /api/v1/collection/cancel`` endpoint with the active
idempotency key. It never calls a provider directly, never starts collection
and never retries cancellation.

Fail-closed behaviour:

- the pilot root must pass ``load_pilot_environment`` validation;
- the checkpoint table must be empty before arming (fresh pilot root);
- an armed marker is written only after that baseline check so the operator's
  start shell can wait for a confirmed armed watcher;
- a run that reaches a terminal/stopped state (``completed``/``exhausted`` or
  ``resumable`` for another reason) before cancellation is recorded and the
  watcher exits without sending cancel or starting anything else;
- cancellation is sent at most once and the watcher waits for the checkpoint
  to settle before reporting the outcome.

Usage::

    python -m targetforge_x.pilot_watcher watch --root "$PILOT_ROOT" --key "$START_KEY"
    python -m targetforge_x.pilot_watcher wait-armed --root "$PILOT_ROOT" --key "$START_KEY"
"""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any, Callable, Optional

from .pilot_env import load_pilot_environment

ARMED_SCHEMA = "targetforge.pilot.watcher.armed.v1"
OUTCOME_SCHEMA = "targetforge.pilot.watcher.outcome.v1"
ARMED_NAME = "watcher-armed.json"
OUTCOME_NAME = "watcher-outcome.json"

OUTCOME_EXIT_CODES = {
    "cancel_sent_resumable": 0,
    "cancel_requested_unsettled": 2,
    "cancel_rejected": 2,
    "cancel_failed": 2,
    "finalized_before_cancel": 3,
    "stopped_before_cancel": 3,
    "timeout": 4,
    "baseline_not_empty": 5,
    "checkpoint_inconsistent": 6,
}
TERMINAL_STATUSES = ("completed", "exhausted")


class WatcherError(RuntimeError):
    """The watcher is not armed, not safe, or cannot be trusted."""


class CancelTransportError(WatcherError):
    """The local cancel request could not be delivered or parsed."""


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _atomic_write(path: Path, payload: dict[str, Any]) -> None:
    temporary: Optional[Path] = None
    try:
        with NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=path.parent, delete=False
        ) as tmp:
            temporary = Path(tmp.name)
            json.dump(payload, tmp, indent=2, sort_keys=True)
            tmp.write("\n")
        os.chmod(temporary, 0o600)
        temporary.replace(path)
        temporary = None
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return True


def _checkpoint_rows(db_path: Path) -> list[dict[str, Any]]:
    """Read all checkpoint rows in a short read-only transaction."""

    uri = f"{db_path.resolve().as_uri()}?mode=ro"
    with closing(sqlite3.connect(uri, uri=True, timeout=2.0)) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            "SELECT checkpoint_id, investigation_id, status, state_json, created_at "
            "FROM collection_checkpoints "
            "ORDER BY created_at ASC, checkpoint_id ASC"
        ).fetchall()
    return [dict(row) for row in rows]


def _row_state(row: dict[str, Any]) -> dict[str, Any]:
    try:
        state = json.loads(row["state_json"])
    except (TypeError, ValueError) as exc:
        raise WatcherError(f"Checkpoint state is not valid JSON: {row['checkpoint_id']}") from exc
    if not isinstance(state, dict):
        raise WatcherError(f"Checkpoint state is not an object: {row['checkpoint_id']}")
    if state.get("checkpoint_id") != row["checkpoint_id"]:
        raise WatcherError("Checkpoint columns disagree with stored state")
    if state.get("status") != row["status"]:
        raise WatcherError("Checkpoint status column disagrees with stored state")
    if state.get("status") not in ("active", "resumable", "completed", "exhausted"):
        raise WatcherError(f"Unexpected checkpoint status: {state.get('status')!r}")
    return state


def _snapshot(row: Optional[dict[str, Any]], state: Optional[dict[str, Any]]) -> dict[str, Any]:
    if row is None or state is None:
        return {}
    return {
        "checkpoint_id": row["checkpoint_id"],
        "investigation_id": row["investigation_id"],
        "checkpoint_status": state.get("status"),
        "requests_used": state.get("requests_used"),
        "max_requests": state.get("max_requests"),
        "resume_count": state.get("resume_count"),
        "pending_operation": state.get("pending_operation"),
        "stop_reason": state.get("stop_reason"),
        "last_error": state.get("last_error"),
        "raw_retained": state.get("raw_retained"),
        "operations": [
            {
                "key": item.get("key"),
                "status": item.get("status"),
                "error_code": item.get("error_code"),
            }
            for item in state.get("operations", [])
            if isinstance(item, dict)
        ],
    }


def cancel_via_http(base_url: str, key: str, *, timeout: float = 5.0) -> dict[str, Any]:
    """POST the cancel key to the local pilot API only (loopback required)."""

    parsed = urllib.parse.urlparse(base_url)
    if (
        parsed.scheme != "http"
        or parsed.hostname not in {"127.0.0.1", "localhost", "::1"}
        or parsed.username is not None
        or parsed.password is not None
        or parsed.path not in ("", "/")
    ):
        raise CancelTransportError("Cancel URL must be a loopback http URL without credentials")
    url = f"{base_url.rstrip('/')}/api/v1/collection/cancel"
    request = urllib.request.Request(
        url,
        data=json.dumps({"idempotency_key": key}).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read(65536)
            status = getattr(response, "status", None)
    except urllib.error.HTTPError as exc:
        detail = exc.read(2048).decode("utf-8", "replace")
        raise CancelTransportError(f"Cancel HTTP {exc.code}: {detail}") from exc
    except (urllib.error.URLError, OSError, TimeoutError) as exc:
        raise CancelTransportError(f"Cancel request failed: {exc}") from exc
    if status != 200:
        raise CancelTransportError(f"Cancel returned unexpected HTTP status: {status}")
    try:
        payload = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise CancelTransportError("Cancel response was not JSON") from exc
    if not isinstance(payload, dict):
        raise CancelTransportError("Cancel response was not a JSON object")
    return payload


def _outcome(
    env_root: Path,
    start_key: str,
    outcome: str,
    snapshot: Optional[dict[str, Any]] = None,
    **extra: Any,
) -> dict[str, Any]:
    payload = {
        "schema": OUTCOME_SCHEMA,
        "outcome": outcome,
        "exit_code": OUTCOME_EXIT_CODES[outcome],
        "root": str(env_root),
        "start_key": start_key,
        "observed_at": _utc_now(),
        **(snapshot or {}),
        **extra,
    }
    _atomic_write(env_root / OUTCOME_NAME, payload)
    return payload


def watch_for_cancel(
    root: str | Path,
    start_key: str,
    cancel: Callable[[str], dict[str, Any]],
    *,
    timeout: float = 120.0,
    interval: float = 0.02,
    settle_timeout: float = 30.0,
) -> dict[str, Any]:
    """Arm on an empty checkpoint baseline, then cancel the first new run once."""

    if not start_key:
        raise WatcherError("A non-empty start idempotency key is required")
    env = load_pilot_environment(root)
    armed_path = env.root / ARMED_NAME
    outcome_path = env.root / OUTCOME_NAME
    if armed_path.exists() or armed_path.is_symlink():
        raise WatcherError("Pilot root already has a watcher armed marker; use a fresh root")
    if outcome_path.exists() or outcome_path.is_symlink():
        raise WatcherError("Pilot root already has a watcher outcome; use a fresh root")

    baseline = _checkpoint_rows(env.db_path)
    if baseline:
        result = _outcome(
            env.root,
            start_key,
            "baseline_not_empty",
            baseline_checkpoints=len(baseline),
            message="Checkpoint table is not empty; prepare a fresh pilot root",
        )
        return result

    marker = {
        "schema": ARMED_SCHEMA,
        "root": str(env.root),
        "db_path": str(env.db_path),
        "start_key": start_key,
        "pid": os.getpid(),
        "baseline_checkpoints": 0,
        "armed_at": _utc_now(),
    }
    _atomic_write(armed_path, marker)

    deadline = time.monotonic() + max(0.0, float(timeout))
    target_row: Optional[dict[str, Any]] = None
    target_state: Optional[dict[str, Any]] = None
    while time.monotonic() < deadline:
        try:
            rows = _checkpoint_rows(env.db_path)
        except sqlite3.Error:
            rows = []
        if len(rows) > 1:
            result = _outcome(
                env.root,
                start_key,
                "checkpoint_inconsistent",
                baseline_checkpoints=0,
                message="More than one checkpoint row appeared; refusing ambiguous cancellation",
            )
            return result
        if rows:
            row = rows[0]
            try:
                state = _row_state(row)
            except WatcherError as exc:
                result = _outcome(
                    env.root,
                    start_key,
                    "checkpoint_inconsistent",
                    message=str(exc),
                )
                return result
            status = state["status"]
            if status in TERMINAL_STATUSES:
                result = _outcome(
                    env.root,
                    start_key,
                    "finalized_before_cancel",
                    _snapshot(row, state),
                    message="Run finalized before cancellation; no cancel sent and no new run started",
                )
                return result
            if status == "resumable":
                result = _outcome(
                    env.root,
                    start_key,
                    "stopped_before_cancel",
                    _snapshot(row, state),
                    message="Run stopped for another reason before cancellation; no cancel sent",
                )
                return result
            if status == "active" and (
                int(state.get("requests_used") or 0) >= 1 or state.get("pending_operation")
            ):
                target_row = row
                target_state = state
                break
        time.sleep(max(0.001, float(interval)))

    if target_row is None or target_state is None:
        result = _outcome(
            env.root,
            start_key,
            "timeout",
            baseline_checkpoints=0,
            message="Timed out waiting for the new pilot checkpoint; no cancel sent",
        )
        return result

    observed = _snapshot(target_row, target_state)
    try:
        cancel_response = cancel(start_key)
    except Exception as exc:  # noqa: BLE001 - fail closed and record the failure
        result = _outcome(
            env.root,
            start_key,
            "cancel_failed",
            observed,
            cancel_response=None,
            error=type(exc).__name__ + ": " + str(exc)[:500],
            message="Cancel request failed; no retry attempted",
        )
        return result

    if not isinstance(cancel_response, dict) or cancel_response.get("cancel_requested") is not True:
        # The run may have finalized between observation and cancellation.
        try:
            rows = _checkpoint_rows(env.db_path)
            current = next(
                (r for r in rows if r["checkpoint_id"] == target_row["checkpoint_id"]), None
            )
            if current is None:
                raise WatcherError("Checkpoint row disappeared after cancel")
            state = _row_state(current)
        except (sqlite3.Error, WatcherError) as exc:
            result = _outcome(
                env.root,
                start_key,
                "checkpoint_inconsistent",
                observed,
                cancel_response=cancel_response,
                message=str(exc),
            )
            return result
        if state["status"] in TERMINAL_STATUSES:
            result = _outcome(
                env.root,
                start_key,
                "finalized_before_cancel",
                _snapshot(current, state),
                cancel_response=cancel_response,
                message="Run finalized before cancel landed; no retry and no new run started",
            )
            return result
        if state["status"] == "resumable":
            result = _outcome(
                env.root,
                start_key,
                "stopped_before_cancel",
                _snapshot(current, state),
                cancel_response=cancel_response,
                message="Run stopped before cancel landed; inspect state manually",
            )
            return result
        result = _outcome(
            env.root,
            start_key,
            "cancel_rejected",
            _snapshot(current, state),
            cancel_response=cancel_response,
            message="Cancel was not accepted; no retry attempted",
        )
        return result

    # Cancel was accepted. Wait for the cooperative operation boundary to
    # settle so the outcome reports the real final checkpoint state.
    settle_deadline = time.monotonic() + max(0.0, float(settle_timeout))
    last_snapshot = observed
    while True:
        try:
            rows = _checkpoint_rows(env.db_path)
            current = next(
                (r for r in rows if r["checkpoint_id"] == target_row["checkpoint_id"]), None
            )
            if current is None:
                raise WatcherError("Checkpoint row disappeared while settling cancel")
            state = _row_state(current)
        except (sqlite3.Error, WatcherError) as exc:
            result = _outcome(
                env.root,
                start_key,
                "checkpoint_inconsistent",
                last_snapshot,
                cancel_response=cancel_response,
                message=str(exc),
            )
            return result
        last_snapshot = _snapshot(current, state)
        status = state["status"]
        if status == "resumable":
            if state.get("stop_reason") == "cancelled":
                result = _outcome(
                    env.root,
                    start_key,
                    "cancel_sent_resumable",
                    last_snapshot,
                    cancel_response=cancel_response,
                    message="Cancel landed and the checkpoint is resumable",
                )
                return result
            result = _outcome(
                env.root,
                start_key,
                "stopped_before_cancel",
                last_snapshot,
                cancel_response=cancel_response,
                message="Checkpoint is resumable for another reason; inspect before resuming",
            )
            return result
        if status in TERMINAL_STATUSES:
            result = _outcome(
                env.root,
                start_key,
                "finalized_before_cancel",
                last_snapshot,
                cancel_response=cancel_response,
                message="Run finished before cancel could stop it; no resume and no new run started",
            )
            return result
        if time.monotonic() >= settle_deadline:
            result = _outcome(
                env.root,
                start_key,
                "cancel_requested_unsettled",
                last_snapshot,
                cancel_response=cancel_response,
                message="Cancel accepted but checkpoint did not settle before timeout",
            )
            return result
        time.sleep(max(0.001, float(interval)))


def _read_marker(path: Path) -> dict[str, Any]:
    if path.is_symlink() or not path.is_file():
        raise WatcherError("Watcher armed marker is missing or not a regular file")
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise WatcherError(f"Watcher armed marker is unreadable: {exc}") from exc
    if not isinstance(payload, dict) or payload.get("schema") != ARMED_SCHEMA:
        raise WatcherError("Watcher armed marker has an unsupported schema")
    return payload


def wait_for_armed(
    root: str | Path,
    start_key: str,
    *,
    timeout: float = 60.0,
    interval: float = 0.05,
    check_process: bool = True,
) -> dict[str, Any]:
    """Block until a matching watcher armed marker exists and is live."""

    if not start_key:
        raise WatcherError("A non-empty start idempotency key is required")
    env = load_pilot_environment(root)
    marker_path = env.root / ARMED_NAME
    outcome_path = env.root / OUTCOME_NAME
    deadline = time.monotonic() + max(0.0, float(timeout))
    last_error = "Watcher armed marker has not appeared"
    while True:
        if marker_path.exists() or marker_path.is_symlink():
            try:
                marker = _read_marker(marker_path)
                if marker.get("root") != str(env.root):
                    raise WatcherError("Watcher armed marker belongs to another pilot root")
                if marker.get("start_key") != start_key:
                    raise WatcherError("Watcher is armed for a different start key")
                if marker.get("baseline_checkpoints") != 0:
                    raise WatcherError("Watcher armed without an empty checkpoint baseline")
                pid = marker.get("pid")
                if type(pid) is not int or pid <= 0:
                    raise WatcherError("Watcher armed marker has an invalid pid")
                if check_process and not _pid_alive(pid):
                    raise WatcherError("Watcher process is not running")
                if outcome_path.exists() or outcome_path.is_symlink():
                    raise WatcherError("Watcher already exited before the investigation started")
                return marker
            except WatcherError as exc:
                last_error = str(exc)
        elif outcome_path.exists() or outcome_path.is_symlink():
            try:
                outcome = json.loads(outcome_path.read_text(encoding="utf-8"))
                detail = outcome.get("outcome") if isinstance(outcome, dict) else "unknown"
            except (OSError, json.JSONDecodeError):
                detail = "unreadable"
            raise WatcherError(
                f"Watcher exited before arming (outcome={detail}); do not start the investigation"
            )
        if time.monotonic() >= deadline:
            raise WatcherError(last_error)
        time.sleep(max(0.001, float(interval)))


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Isolated live-pilot cancellation watcher (read-only checkpoint poller)."
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    watch = subparsers.add_parser("watch", help="Arm, then cancel the first new live run once")
    watch.add_argument("--root", required=True, help="Prepared isolated pilot root")
    watch.add_argument("--key", required=True, help="Start idempotency key to cancel")
    watch.add_argument("--port", type=int, default=8020, help="Local pilot API port")
    watch.add_argument("--timeout", type=float, default=120.0)
    watch.add_argument("--interval", type=float, default=0.02)
    watch.add_argument("--settle-timeout", type=float, default=30.0)

    wait = subparsers.add_parser(
        "wait-armed", help="Wait until the watcher confirms it is armed for this root/key"
    )
    wait.add_argument("--root", required=True, help="Prepared isolated pilot root")
    wait.add_argument("--key", required=True, help="Start idempotency key to match")
    wait.add_argument("--timeout", type=float, default=60.0)

    args = parser.parse_args(argv)
    try:
        if args.command == "watch":
            base_url = f"http://127.0.0.1:{args.port}"
            result = watch_for_cancel(
                args.root,
                args.key,
                lambda key: cancel_via_http(base_url, key),
                timeout=args.timeout,
                interval=args.interval,
                settle_timeout=args.settle_timeout,
            )
            print(json.dumps(result, indent=2, sort_keys=True))
            return int(result["exit_code"])
        marker = wait_for_armed(args.root, args.key, timeout=args.timeout)
        print(json.dumps({"armed": True, **marker}, indent=2, sort_keys=True))
        return 0
    except (WatcherError, RuntimeError, OSError) as exc:
        print(
            json.dumps({"ok": False, "error": str(exc), "command": args.command}, indent=2),
            file=sys.stderr,
        )
        return 4


if __name__ == "__main__":
    raise SystemExit(main())
