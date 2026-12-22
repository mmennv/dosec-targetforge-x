"""Phase 2 integration tests: persistence, graph/CSV propagation and default gating.

All provider data here comes from the test-only in-memory FixtureProvider.
"""

from __future__ import annotations

import json
import sqlite3
import zipfile
from datetime import datetime, timezone
from pathlib import Path

from fastapi.testclient import TestClient

from targetforge_x.api import create_app
from targetforge_x.application import Application
from targetforge_x.graph import edge_has_required_metadata
from targetforge_x.providers import build_default_router
from tests.scweet_provider import ScweetCompatibleProvider
from targetforge_x.providers.registry import build_default_router as build_router_direct
from targetforge_x.storage.database import Repository

from fixtures_provider import FixtureProvider

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def _app(tmp_path: Path, provider=None) -> Application:
    extra = [provider] if provider is not None else []
    return Application.build(
        data_dir=tmp_path / "data",
        reports_dir=tmp_path / "reports",
        extra_providers=extra,
    )


def test_default_router_never_registers_scweet_adapter(tmp_path):
    router = build_router_direct()
    assert [provider.provider_id for provider in router.providers()] == ["x-live-blocked", "twscrape"]
    assert all(
        not isinstance(provider, ScweetCompatibleProvider) for provider in router.providers()
    )
    assert build_default_router().available_permitted() == []

    # Even an explicitly injected gated provider stays blocked and unselected.
    app = _app(tmp_path, ScweetCompatibleProvider())
    outcome = app.investigate("example_org", limit=10)
    assert outcome.investigation.status.value == "BLOCKED"
    assert outcome.counts["accounts"] == 0 and outcome.counts["posts"] == 0
    report = app.report(outcome.investigation.investigation_id)
    providers = report["source_attribution"]["providers"]
    by_id = {item["provider_id"]: item for item in providers}
    assert set(by_id) == {"x-live-blocked", "twscrape", "scweet-compatible-adapter"}
    assert by_id["scweet-compatible-adapter"]["status"] == "BLOCKED"
    assert by_id["scweet-compatible-adapter"]["source_kind"] == "none"
    assert by_id["twscrape"]["status"] == "BLOCKED"
    assert by_id["twscrape"]["source_kind"] == "account_pool"
    assert all(
        cap["supported"] is False and cap["permitted"] is False
        for cap in by_id["scweet-compatible-adapter"]["capabilities"]
    )

    # API surface reports the blocked provider and the gated twscrape adapter.
    client = TestClient(
        create_app(data_dir=tmp_path / "api-data", reports_dir=tmp_path / "api-reports")
    )
    caps = client.get("/api/v1/capabilities").json()["providers"]
    assert [item["provider_id"] for item in caps] == ["x-live-blocked", "twscrape"]


def test_phase2_fields_persist_to_sqlite_graph_json_and_csv(tmp_path):
    app = _app(tmp_path, FixtureProvider())
    outcome = app.investigate("example_org", limit=10)
    inv_id = outcome.investigation.investigation_id
    assert outcome.investigation.status.value == "FULL_LIVE_SUCCESS"

    account = app.repository.list_accounts(inv_id)[0]
    assert account.username == "example_org"
    assert account.blue_verified is True
    assert account.protected is False
    assert account.identity_verified is True
    assert account.pinned_post_ids == ["9001"]
    assert account.bio_urls == ["https://fixture.invalid/about"]
    assert account.verification_type == "Business"

    posts = app.repository.list_posts(inv_id)
    alt_texts = [media.alt_text for post in posts for media in post.media]
    assert "Test-only fixture image description" in alt_texts
    assert None in alt_texts

    interactions = app.repository.list_interactions(inv_id)
    assert len(interactions) == 20
    assert all(item.retrieved_at is not None for item in interactions)
    assert all(item.verified_at is None for item in interactions)
    assert all(item.observed_at is None for item in interactions if not item.source_post_id)
    obs_by_type = {}
    for item in interactions:
        obs_by_type.setdefault(item.relationship_type.value, set()).add(item.observed_at)
    # Observation timestamps come from real source fields on the record, never fabricated.
    assert obs_by_type["replies_to"] == {datetime(2026, 1, 15, 10, 30, tzinfo=timezone.utc)}
    assert obs_by_type["declared_organization"] == {None}
    assert obs_by_type["verified_affiliation"] == {None}

    report = app.report(inv_id)
    assert report["schema_version"] == "targetforge.x.integration.v1"
    assert report["accounts"][0]["blue_verified"] is True
    assert report["accounts"][0]["pinned_post_ids"] == ["9001"]
    assert report["accounts"][0]["bio_urls"] == ["https://fixture.invalid/about"]
    assert all("observed_at" in item and item["retrieved_at"] for item in report["interactions"])
    assert any(
        media.get("alt_text") for post in report["posts"] for media in post.get("media", [])
    )

    graph = report["graph"]
    account_nodes = [
        node
        for node in graph["nodes"]
        if node["type"] == "account" and not node.get("placeholder")
    ]
    assert len(account_nodes) == 1
    assert account_nodes[0]["id"] == "account:x:1001"
    assert account_nodes[0]["properties"]["blue_verified"] is True
    assert account_nodes[0]["properties"]["protected"] is False
    assert account_nodes[0]["properties"]["identity_verified"] is True
    assert account_nodes[0]["properties"]["pinned_post_ids"] == ["9001"]
    assert account_nodes[0]["properties"]["bio_urls"] == ["https://fixture.invalid/about"]
    # Placeholder account nodes must not invent account flags.
    placeholder_accounts = [
        node for node in graph["nodes"] if node["type"] == "account" and node.get("placeholder")
    ]
    assert placeholder_accounts
    assert all("blue_verified" not in node["properties"] for node in placeholder_accounts)
    media_nodes = [node for node in graph["nodes"] if node["type"] == "media"]
    assert any(
        node["properties"].get("alt_text") == "Test-only fixture image description"
        for node in media_nodes
    )
    assert len(graph["edges"]) == 20
    assert graph["metadata"]["every_edge_has_evidence"] is True
    assert graph["metadata"]["edges_with_observation_timestamp"] == sum(i.observed_at is not None for i in interactions)
    for edge in graph["edges"]:
        assert "observed_at" in edge and edge["retrieved_at"]
        assert edge["properties"]["observed_at"] == edge["observed_at"]
        assert edge_has_required_metadata(edge) is True

    outputs = app.export(inv_id)
    with zipfile.ZipFile(outputs["csv"]) as archive:
        accounts_header = archive.read("csv/accounts.csv").decode("utf-8").splitlines()[0]
        for column in (
            "blue_verified",
            "protected",
            "identity_verified",
            "pinned_post_ids_json",
            "bio_urls_json",
        ):
            assert column in accounts_header
        account_row = archive.read("csv/accounts.csv").decode("utf-8").splitlines()[1]
        assert "true" in account_row.lower()
        assert "9001" in account_row

        media_header = archive.read("csv/media.csv").decode("utf-8").splitlines()[0]
        assert "alt_text" in media_header
        media_rows = archive.read("csv/media.csv").decode("utf-8")
        assert "Test-only fixture image description" in media_rows

        interaction_header = archive.read("csv/interactions.csv").decode("utf-8").splitlines()[0]
        assert "observed_at" in interaction_header
        assert len(archive.read("csv/interactions.csv").decode("utf-8").splitlines()) == 21

        edge_header = archive.read("csv/graph_edges.csv").decode("utf-8").splitlines()[0]
        assert "observed_at" in edge_header
        edge_lines = archive.read("csv/graph_edges.csv").decode("utf-8").splitlines()
        assert len(edge_lines) == 21
        assert all("2026-01-15T" in line for line in edge_lines[1:])

    # JSON report remains valid UTF-8 JSON with the same schema-versioned contract.
    json_payload = json.loads(outputs["json"].read_text(encoding="utf-8"))
    assert json_payload["report_status"] == "FULL_LIVE_SUCCESS"


def test_migration_adds_phase2_columns_to_existing_database(tmp_path):
    db_path = tmp_path / "legacy.sqlite3"
    Repository(db_path)
    # Simulate a Phase 1 database by dropping the Phase 2 columns.
    conn = sqlite3.connect(db_path)
    try:
        for table, columns in (
            (
                "accounts",
                [
                    "blue_verified",
                    "protected",
                    "identity_verified",
                    "pinned_post_ids_json",
                    "bio_urls_json",
                ],
            ),
            ("media", ["alt_text"]),
            ("interactions", ["observed_at"]),
        ):
            for column in columns:
                conn.execute(f"ALTER TABLE {table} DROP COLUMN {column}")
        # Insert an existing pre-Phase-2 interaction row to prove it is preserved.
        conn.execute(
            """INSERT INTO investigations
               (investigation_id, target_username, requested_limit, status, created_at)
               VALUES ('inv_old', 'WHO', 1, 'BLOCKED', '2026-01-01T00:00:00+00:00')"""
        )
        conn.execute(
            """INSERT INTO interactions
               (investigation_id, interaction_id, source_entity, target_entity,
                relationship_type, verification_status)
               VALUES ('inv_old', 'ix_old', 'a', 'b', 'authored', 'OBSERVED')"""
        )
        conn.commit()
    finally:
        conn.close()

    migrated = Repository(db_path)
    conn = sqlite3.connect(db_path)
    try:
        columns = {
            table: {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}
            for table in ("accounts", "media", "interactions")
        }
        assert {"blue_verified", "protected", "identity_verified", "pinned_post_ids_json", "bio_urls_json"} <= columns["accounts"]
        assert "alt_text" in columns["media"]
        assert "observed_at" in columns["interactions"]
        old_rows = conn.execute(
            "SELECT interaction_id, observed_at FROM interactions WHERE investigation_id='inv_old'"
        ).fetchall()
        assert old_rows == [("ix_old", None)]
    finally:
        conn.close()
    # Re-initializing is idempotent.
    Repository(db_path)
    reloaded = migrated.list_interactions("inv_old")
    assert [item.interaction_id for item in reloaded] == ["ix_old"]
    assert reloaded[0].observed_at is None
