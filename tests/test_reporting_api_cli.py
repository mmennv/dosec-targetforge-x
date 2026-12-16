"""Tests for exports, FastAPI endpoints and CLI commands."""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import zipfile
from pathlib import Path

from fastapi.testclient import TestClient

from targetforge_x import cli
from targetforge_x.api import create_app
from targetforge_x.application import Application

from fixtures_provider import FixtureProvider

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def _app(tmp_path: Path, provider=None) -> Application:
    extra = [provider] if provider is not None else []
    return Application.build(
        data_dir=tmp_path / "data",
        reports_dir=tmp_path / "reports",
        extra_providers=extra,
    )


def _zip_hashes(path: Path) -> dict[str, tuple[str, int]]:
    with zipfile.ZipFile(path) as archive:
        return {
            name: (hashlib.sha256(archive.read(name)).hexdigest(), len(archive.read(name)))
            for name in archive.namelist()
        }


def test_blocked_exports_are_honest_and_well_formed(tmp_path):
    app = _app(tmp_path)
    outcome = app.investigate("WHO", limit=10)
    inv_id = outcome.investigation.investigation_id
    outputs = app.export(inv_id)
    assert set(outputs) == {"json", "csv", "zip", "pdf"}
    assert all(path.exists() and path.stat().st_size > 0 for path in outputs.values())

    report = json.loads(outputs["json"].read_text(encoding="utf-8"))
    assert report["schema_version"] == "targetforge.x.integration.v1"
    assert report["report_status"] == "BLOCKED"
    assert report["is_complete"] is False
    assert report["posts"] == [] and report["evidence"] == [] and report["findings"] == []

    # CSV ZIP: header-only tables, clearly no records.
    with zipfile.ZipFile(outputs["csv"]) as archive:
        names = set(archive.namelist())
        assert {"csv/accounts.csv", "csv/posts.csv", "csv/interactions.csv", "csv/evidence.csv",
                "csv/findings.csv", "csv/organizations.csv", "csv/media.csv", "csv/graph_nodes.csv",
                "csv/graph_edges.csv", "csv/README.txt"} <= names
        for name in names:
            if name.endswith(".csv"):
                lines = archive.read(name).decode("utf-8").splitlines()
                assert len(lines) == 1, f"{name} should be header-only for blocked investigations"
        assert "no live records" in archive.read("csv/README.txt").decode("utf-8").lower()

    # Evidence bundle: no evidence/ entries, manifest hashes match actual files.
    with zipfile.ZipFile(outputs["zip"]) as archive:
        names = set(archive.namelist())
        assert {"report.json", "graph.json", "ids.json", "manifest.json", "README.txt"} <= names
        assert not any(name.startswith("evidence/") for name in names)
        manifest = json.loads(archive.read("manifest.json"))
        assert manifest["report_status"] == "BLOCKED"
        assert manifest["evidence"] == []
        for entry in manifest["files"]:
            content = archive.read(entry["path"])
            assert hashlib.sha256(content).hexdigest() == entry["sha256"]
            assert len(content) == entry["byte_size"]

    pdf_bytes = outputs["pdf"].read_bytes()
    assert pdf_bytes.startswith(b"%PDF")
    assert len(pdf_bytes) > 1000


def test_fixture_exports_include_raw_evidence_and_rows(tmp_path):
    app = _app(tmp_path, FixtureProvider())
    outcome = app.investigate("example_org", limit=10)
    inv_id = outcome.investigation.investigation_id
    outputs = app.export(inv_id)
    report = json.loads(outputs["json"].read_text(encoding="utf-8"))
    assert report["report_status"] == "FULL_LIVE_SUCCESS"
    assert report["is_complete"] is True

    with zipfile.ZipFile(outputs["csv"]) as archive:
        accounts_lines = archive.read("csv/accounts.csv").decode("utf-8").splitlines()
        posts_lines = archive.read("csv/posts.csv").decode("utf-8").splitlines()
        interactions_lines = archive.read("csv/interactions.csv").decode("utf-8").splitlines()
        findings_lines = archive.read("csv/findings.csv").decode("utf-8").splitlines()
        evidence_lines = archive.read("csv/evidence.csv").decode("utf-8").splitlines()
        assert len(accounts_lines) == 2
        assert len(posts_lines) == 5
        assert len(interactions_lines) == 21
        assert len(findings_lines) == 6
        assert len(evidence_lines) == 3
        assert "evidence_ids_json" in interactions_lines[0]

    with zipfile.ZipFile(outputs["zip"]) as archive:
        names = archive.namelist()
        evidence_names = [name for name in names if name.startswith("evidence/")]
        assert len(evidence_names) == 2
        manifest = json.loads(archive.read("manifest.json"))
        assert manifest["is_complete"] is True
        assert len(manifest["evidence"]) == 2
        assert all(entry["verified"] for entry in manifest["evidence"])
        for entry in manifest["evidence"]:
            raw = archive.read(entry["zip_path"])
            assert hashlib.sha256(raw).hexdigest() == entry["content_sha256"]
        for entry in manifest["files"]:
            assert hashlib.sha256(archive.read(entry["path"])).hexdigest() == entry["sha256"]

    assert outputs["pdf"].read_bytes().startswith(b"%PDF")


def test_export_refuses_corrupted_evidence(tmp_path):
    app = _app(tmp_path, FixtureProvider())
    outcome = app.investigate("example_org", limit=10)
    inv_id = outcome.investigation.investigation_id
    record = app.repository.list_evidence(inv_id)[0]
    path = app.evidence.resolve_path(record)
    path.write_bytes(path.read_bytes() + b"x")
    try:
        app.export(inv_id, formats=["zip"])
    except Exception as exc:
        assert "Refusing to bundle evidence" in str(exc)
    else:
        raise AssertionError("Export should refuse corrupted evidence")


def test_api_blocked_flow(tmp_path):
    client = TestClient(create_app(data_dir=tmp_path / "data", reports_dir=tmp_path / "reports"))
    health = client.get("/health")
    assert health.status_code == 200
    assert health.json()["providers"][0]["status"] == "BLOCKED"

    caps = client.get("/api/v1/capabilities")
    assert caps.status_code == 200
    assert len(caps.json()["providers"][0]["capabilities"]) == 8
    assert all(cap["permitted"] is False for cap in caps.json()["providers"][0]["capabilities"])

    created = client.post("/api/v1/investigations", json={"username": "@WHO", "limit": 10})
    assert created.status_code == 201
    payload = created.json()
    assert payload["investigation"]["status"] == "BLOCKED"
    assert payload["run"]["error_code"] == "access_blocked"
    assert payload["counts"]["accounts"] == 0 and payload["counts"]["evidence"] == 0
    inv_id = payload["investigation"]["investigation_id"]
    assert payload["report_url"] == f"/api/v1/investigations/{inv_id}"

    listing = client.get("/api/v1/investigations")
    assert listing.status_code == 200
    assert listing.json()["investigations"][0]["investigation_id"] == inv_id

    report = client.get(f"/api/v1/investigations/{inv_id}")
    assert report.status_code == 200
    assert report.json()["schema_version"] == "targetforge.x.integration.v1"
    assert report.json()["report_status"] == "BLOCKED"
    assert report.json()["graph"]["nodes"] == []

    graph = client.get(f"/api/v1/investigations/{inv_id}/graph")
    assert graph.status_code == 200
    assert graph.json()["nodes"] == []

    evidence = client.get(f"/api/v1/investigations/{inv_id}/evidence")
    assert evidence.status_code == 200
    assert evidence.json()["integrity"]["status"] == "NOT_APPLICABLE_NO_EVIDENCE"

    verify = client.post(f"/api/v1/investigations/{inv_id}/evidence/verify")
    assert verify.status_code == 200
    assert verify.json()["status"] == "NOT_APPLICABLE_NO_EVIDENCE"
    assert verify.json()["all_valid"] is None

    exported = client.get(f"/api/v1/investigations/{inv_id}/export", params={"format": "json"})
    assert exported.status_code == 200
    assert exported.json()["report_status"] == "BLOCKED"
    pdf = client.get(f"/api/v1/investigations/{inv_id}/export", params={"format": "pdf"})
    assert pdf.status_code == 200
    assert pdf.headers["content-type"].startswith("application/pdf")
    assert pdf.content.startswith(b"%PDF")

    invalid = client.post("/api/v1/investigations", json={"username": "bad handle!"})
    assert invalid.status_code == 422
    assert client.get("/api/v1/investigations/inv_missing").status_code == 404


def test_api_fixture_flow_evidence_download_and_recollect(tmp_path):
    client = TestClient(
        create_app(
            data_dir=tmp_path / "data",
            reports_dir=tmp_path / "reports",
            extra_providers=[FixtureProvider()],
        )
    )
    created = client.post("/api/v1/investigations", json={"username": "example_org", "limit": 10})
    assert created.status_code == 201
    payload = created.json()
    assert payload["investigation"]["status"] == "FULL_LIVE_SUCCESS"
    inv_id = payload["investigation"]["investigation_id"]

    report = client.get(f"/api/v1/investigations/{inv_id}").json()
    assert report["is_complete"] is True
    assert report["evidence_integrity"]["status"] == "VERIFIED"
    assert report["graph"]["metadata"]["edge_count"] == 20
    evidence_id = report["evidence"][0]["evidence_id"]

    raw = client.get(f"/api/v1/investigations/{inv_id}/evidence/{evidence_id}")
    assert raw.status_code == 200
    assert hashlib.sha256(raw.content).hexdigest() == report["evidence"][0]["content_sha256"]
    assert client.get(f"/api/v1/investigations/{inv_id}/evidence/ev_missing").status_code == 404

    verify = client.post(f"/api/v1/investigations/{inv_id}/evidence/verify").json()
    assert verify["status"] == "VERIFIED" and verify["all_valid"] is True

    recollect = client.post(f"/api/v1/investigations/{inv_id}/collect", json={})
    assert recollect.status_code == 200
    assert recollect.json()["investigation"]["status"] == "FULL_LIVE_SUCCESS"
    assert recollect.json()["counts"]["posts"] == 4
    assert recollect.json()["counts"]["evidence"] == 4
    assert recollect.json()["run"]["evidence_collected"] == 2


def test_cli_commands_with_blocked_provider(tmp_path, capsys):
    data_dir = str(tmp_path / "data")
    reports_dir = str(tmp_path / "reports")
    runtime = ["--data-dir", data_dir, "--reports-dir", reports_dir]

    rc = cli.main(["providers", *runtime, "--json"])
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out["providers"][0]["status"] == "BLOCKED"

    rc = cli.main(["investigate", "--username", "WHO", "--limit", "10", *runtime, "--json"])
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out["investigation"]["status"] == "BLOCKED"
    assert out["counts"]["posts"] == 0
    inv_id = out["investigation"]["investigation_id"]

    rc = cli.main(["list", *runtime, "--json"])
    assert rc == 0
    assert json.loads(capsys.readouterr().out)["investigations"][0]["investigation_id"] == inv_id

    rc = cli.main(["show", "--investigation-id", inv_id, *runtime, "--json"])
    assert rc == 0
    report = json.loads(capsys.readouterr().out)
    assert report["report_status"] == "BLOCKED"
    assert report["is_complete"] is False

    rc = cli.main(["verify-evidence", "--investigation-id", inv_id, *runtime, "--json"])
    assert rc == 0
    assert json.loads(capsys.readouterr().out)["status"] == "NOT_APPLICABLE_NO_EVIDENCE"

    rc = cli.main(["report", "--investigation-id", inv_id, "--format", "all", *runtime, "--json"])
    assert rc == 0
    paths = json.loads(capsys.readouterr().out)
    assert set(paths) == {"json", "csv", "zip", "pdf"}
    assert all(Path(path).exists() for path in paths.values())
    assert Path(paths["pdf"]).read_bytes().startswith(b"%PDF")


def test_cli_module_entrypoint_subprocess(tmp_path):
    result = subprocess.run(
        [
            sys.executable, "-m", "targetforge_x.cli", "investigate", "--username", "WHO",
            "--limit", "3", "--data-dir", str(tmp_path / "data"), "--reports-dir", str(tmp_path / "reports"),
            "--json",
        ],
        cwd=PROJECT_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    payload = json.loads(result.stdout)
    assert payload["investigation"]["status"] == "BLOCKED"
    assert payload["counts"]["accounts"] == 0
    assert payload["investigation"]["target_username"] == "WHO"
    assert payload["investigation"]["requested_limit"] == 3


def test_cli_invalid_input_returns_2(tmp_path, capsys):
    rc = cli.main(["investigate", "--username", "bad handle!", "--data-dir", str(tmp_path / "data")])
    assert rc == 2
    captured = capsys.readouterr()
    assert "Invalid investigation input" in captured.err
    rc = cli.main(["show", "--investigation-id", "inv_missing", "--data-dir", str(tmp_path / "data")])
    assert rc == 2
    assert "not found" in capsys.readouterr().err.lower()
