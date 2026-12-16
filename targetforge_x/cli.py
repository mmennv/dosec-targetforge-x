"""Command-line interface for the X OSINT module."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any, Optional

from .application import Application
from .config import APP_NAME, APP_VERSION, PROJECT_ROOT, SCHEMA_VERSION


def _add_runtime_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--data-dir", default=None, help="Directory for SQLite and raw evidence (default: ./data)")
    parser.add_argument("--db", default=None, help="Explicit SQLite database path")
    parser.add_argument("--reports-dir", default=None, help="Directory for generated reports (default: ./reports)")


def _app(args: argparse.Namespace) -> Application:
    return Application.build(
        data_dir=getattr(args, "data_dir", None),
        db_path=getattr(args, "db", None),
        reports_dir=getattr(args, "reports_dir", None),
    )


def _print_json(value: Any) -> None:
    print(json.dumps(value, indent=2, ensure_ascii=False, default=str))


def _print_capabilities(application: Application) -> None:
    for report in application.router.capability_matrix():
        print(f"Provider: {report.provider_id} — {report.display_name}")
        print(f"Status: {report.status.value} | source_kind={report.source_kind}")
        print("Capabilities:")
        for cap in report.capabilities:
            print(
                f"  - {cap.name.value}: supported={cap.supported} permitted={cap.permitted} "
                f"documented={cap.documented} zero_cost={cap.zero_cost} | {cap.reason}"
            )
        if report.limitations:
            print("Limitations:")
            for item in report.limitations:
                print(f"  - {item}")
        print()


def cmd_providers(args: argparse.Namespace) -> int:
    application = _app(args)
    if args.json:
        _print_json(
            {
                "schema_version": SCHEMA_VERSION,
                "providers": [item.model_dump(mode="json") for item in application.router.capability_matrix()],
                "health": [item.model_dump(mode="json") for item in application.router.health_matrix()],
            }
        )
    else:
        _print_capabilities(application)
    return 0


def cmd_investigate(args: argparse.Namespace) -> int:
    application = _app(args)
    try:
        outcome = application.investigate(
            args.username,
            limit=args.limit,
            target_url=args.target_url,
            scope=args.scope,
            provider_id=args.provider,
        )
    except ValueError as exc:
        print(f"Invalid investigation input: {exc}", file=sys.stderr)
        return 2
    inv = outcome.investigation
    run = outcome.run
    if args.json:
        data = outcome.model_dump(mode="json")
        data["report_command"] = f"python -m targetforge_x.cli report --investigation-id {inv.investigation_id}"
        _print_json(data)
    else:
        print(f"{APP_NAME} (v{APP_VERSION})")
        print(f"Investigation: {inv.investigation_id}")
        print(f"Target: @{inv.target_username} | requested limit: {inv.requested_limit}")
        print(f"Status: {inv.status.value}")
        print(f"Provider: {inv.provider}")
        print(
            "Records stored: "
            f"accounts={outcome.counts.get('accounts', 0)}, posts={outcome.counts.get('posts', 0)}, "
            f"interactions={outcome.counts.get('interactions', 0)}, evidence={outcome.counts.get('evidence', 0)}, "
            f"findings={outcome.counts.get('findings', 0)}"
        )
        if run.error_code:
            print(f"Run: {run.status.value} | error={run.error_code}")
            print(f"Detail: {run.error_message}")
        else:
            print(f"Run: {run.status.value}")
        print("Capability matrix:")
        for report in outcome.capability_matrix:
            print(f"  - {report.provider_id}: {report.status.value}")
            for cap in report.capabilities:
                print(
                    f"      {cap.name.value}: supported={cap.supported} permitted={cap.permitted} "
                    f"zero_cost={cap.zero_cost}"
                )
        print(f"Report: python -m targetforge_x.cli report --investigation-id {inv.investigation_id}")
    if inv.status.value == "FAILED":
        return 1
    return 0


def cmd_list(args: argparse.Namespace) -> int:
    application = _app(args)
    investigations = application.repository.list_investigations()
    if args.json:
        _print_json(
            {
                "schema_version": SCHEMA_VERSION,
                "investigations": [
                    {
                        **inv.model_dump(mode="json"),
                        "records_collected": application.repository.counts(inv.investigation_id),
                    }
                    for inv in investigations
                ],
            }
        )
        return 0
    if not investigations:
        print("No investigations recorded. Run: python -m targetforge_x.cli investigate --username <handle> --limit 10")
        return 0
    for inv in investigations:
        counts = application.repository.counts(inv.investigation_id)
        print(
            f"{inv.investigation_id} | @{inv.target_username} | {inv.status.value} | "
            f"limit={inv.requested_limit} | accounts={counts['accounts']} posts={counts['posts']} "
            f"evidence={counts['evidence']} | created={inv.created_at.isoformat()}"
        )
    return 0


def cmd_show(args: argparse.Namespace) -> int:
    application = _app(args)
    try:
        report = application.report(args.investigation_id)
    except KeyError:
        print(f"Investigation not found: {args.investigation_id}", file=sys.stderr)
        return 2
    if args.json:
        _print_json(report)
        return 0
    print(f"Investigation: {report['investigation']['investigation_id']}")
    print(f"Target: @{report['scope']['target_username']}")
    print(f"Report status: {report['report_status']} | is_complete={report['is_complete']}")
    counts = report["collection"]["records_collected"]
    print(f"Records: {counts}")
    print(f"Evidence integrity: {report['evidence_integrity']['status']}")
    print(f"Evidence IDs: {[item['evidence_id'] for item in report['evidence']] or 'none'}")
    print(f"Graph: nodes={report['graph']['metadata']['node_count']} edges={report['graph']['metadata']['edge_count']}")
    for finding in report["findings"]:
        print(f"Finding [{finding['classification']}]: {finding['title']}")
    print("Limitations:")
    for limitation in report["limitations"]:
        print(f"  - {limitation}")
    return 0


def cmd_report(args: argparse.Namespace) -> int:
    application = _app(args)
    formats = ["json", "csv", "zip", "pdf"] if args.format == "all" else [args.format]
    try:
        outputs = application.export(args.investigation_id, formats=formats, out_dir=args.output_dir)
    except KeyError:
        print(f"Investigation not found: {args.investigation_id}", file=sys.stderr)
        return 2
    except Exception as exc:
        print(f"Export failed: {exc}", file=sys.stderr)
        return 1
    if args.json:
        _print_json({key: str(value) for key, value in outputs.items()})
    else:
        for fmt, path in outputs.items():
            print(f"{fmt}: {path}")
    return 0


def cmd_verify_evidence(args: argparse.Namespace) -> int:
    application = _app(args)
    try:
        checks = application.verify_evidence(args.investigation_id)
    except KeyError:
        print(f"Investigation not found: {args.investigation_id}", file=sys.stderr)
        return 2
    if not checks:
        payload = {
            "investigation_id": args.investigation_id,
            "status": "NOT_APPLICABLE_NO_EVIDENCE",
            "all_valid": None,
            "checks": [],
        }
        if args.json:
            _print_json(payload)
        else:
            print(f"Evidence verification: NOT_APPLICABLE_NO_EVIDENCE (no evidence stored for {args.investigation_id})")
        return 0
    all_valid = all(item.valid for item in checks)
    payload = {
        "investigation_id": args.investigation_id,
        "status": "VERIFIED" if all_valid else "FAILED",
        "all_valid": all_valid,
        "checks": [item.model_dump(mode="json") for item in checks],
    }
    if args.json:
        _print_json(payload)
    else:
        for item in checks:
            print(
                f"{item.evidence_id} | {item.stored_path} | valid={item.valid} | "
                f"expected={item.expected_sha256} actual={item.actual_sha256} | {item.reason}"
            )
    return 0 if all_valid else 1


def cmd_serve_api(args: argparse.Namespace) -> int:
    try:
        import uvicorn
    except ImportError as exc:
        print("uvicorn is required for serve-api; install requirements.txt", file=sys.stderr)
        return 2
    from .api.app import create_app

    application = _app(args)
    uvicorn.run(create_app(application), host=args.host, port=args.port)
    return 0


def cmd_serve_dashboard(args: argparse.Namespace) -> int:
    script = PROJECT_ROOT / "dashboard" / "app.py"
    env = os.environ.copy()
    if args.data_dir:
        env["TARGETFORGE_DATA_DIR"] = str(Path(args.data_dir).expanduser().resolve())
    if args.db:
        env["TARGETFORGE_DB_PATH"] = str(Path(args.db).expanduser().resolve())
    if args.reports_dir:
        env["TARGETFORGE_REPORTS_DIR"] = str(Path(args.reports_dir).expanduser().resolve())
    command = [
        sys.executable, "-m", "streamlit", "run", str(script),
        "--server.address", args.host, "--server.port", str(args.port),
    ]
    return subprocess.call(command, env=env)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m targetforge_x.cli",
        description=f"{APP_NAME} — evidence-based X OSINT pipeline (schema {SCHEMA_VERSION})",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {APP_VERSION}")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("providers", help="Show provider capability matrix and health")
    _add_runtime_args(p)
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_providers)

    p = sub.add_parser("investigate", help="Create an investigation and attempt permitted live collection")
    _add_runtime_args(p)
    p.add_argument("--username", required=True, help="Public X handle, e.g. WHO")
    p.add_argument("--limit", type=int, default=10, help="Maximum posts to request (1-100)")
    p.add_argument("--target-url", default=None, help="Optional public profile URL")
    p.add_argument("--scope", default=None, help="Optional scope note")
    p.add_argument("--provider", default=None, help="Optional specific provider ID")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_investigate)

    p = sub.add_parser("list", help="List investigations in the local database")
    _add_runtime_args(p)
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_list)

    p = sub.add_parser("show", help="Show the integration report for an investigation")
    _add_runtime_args(p)
    p.add_argument("--investigation-id", required=True)
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_show)

    p = sub.add_parser("report", help="Export JSON, CSV, ZIP and/or PDF for an investigation")
    _add_runtime_args(p)
    p.add_argument("--investigation-id", required=True)
    p.add_argument("--format", choices=["json", "csv", "zip", "pdf", "all"], default="all")
    p.add_argument("--output-dir", default=None)
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_report)

    p = sub.add_parser("verify-evidence", help="Verify SHA-256 integrity of stored raw evidence")
    _add_runtime_args(p)
    p.add_argument("--investigation-id", required=True)
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_verify_evidence)

    p = sub.add_parser("serve-api", help="Run the FastAPI service")
    _add_runtime_args(p)
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8000)
    p.set_defaults(func=cmd_serve_api)

    p = sub.add_parser("serve-dashboard", help="Run the Streamlit dashboard")
    _add_runtime_args(p)
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8501)
    p.set_defaults(func=cmd_serve_dashboard)

    return parser


def main(argv: Optional[list[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
