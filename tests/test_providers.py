"""Provider contract, capability matrix and blocked-live-path tests."""

from __future__ import annotations

import pytest

from targetforge_x.application import Application
from targetforge_x.models import CapabilityName, InvestigationStatus, ProviderStatus
from targetforge_x.providers.base import (
    ProviderAccessBlocked,
    ProviderRateLimited,
    ProviderUnavailable,
    XProvider,
)
from targetforge_x.providers.blocked import BlockedXProvider
from targetforge_x.providers.routing import ProviderRouter

from fixtures_provider import FailingProvider, FixtureProvider


def test_blocked_provider_declares_all_capabilities_blocked():
    provider = BlockedXProvider()
    report = provider.capabilities()
    assert report.status == ProviderStatus.BLOCKED
    assert report.source_kind == "none"
    assert {cap.name for cap in report.capabilities} == set(CapabilityName)
    assert all(cap.supported is False for cap in report.capabilities)
    assert all(cap.permitted is False for cap in report.capabilities)
    assert all(cap.zero_cost is False for cap in report.capabilities)
    health = provider.health()
    assert health.status == ProviderStatus.BLOCKED
    assert "BLOCKED" in health.detail
    assert "robots.txt" in health.blocked_reason


def test_blocked_provider_methods_raise_access_blocked():
    provider = BlockedXProvider()
    with pytest.raises(ProviderAccessBlocked) as exc:
        provider.get_profile("WHO")
    assert exc.value.code == "access_blocked"
    with pytest.raises(ProviderAccessBlocked):
        provider.get_posts("WHO", limit=5)
    with pytest.raises(ProviderAccessBlocked):
        provider.get_post("1")
    with pytest.raises(ProviderAccessBlocked):
        provider.get_supported_interactions("1")


def test_default_router_has_no_available_provider():
    router = ProviderRouter([BlockedXProvider()])
    assert router.available_permitted() == []
    assert len(router.capability_matrix()) == 1
    assert router.health_matrix()[0].status == ProviderStatus.BLOCKED


def test_router_falls_through_failing_provider_to_next_permitted_provider():
    router = ProviderRouter([FailingProvider(), FixtureProvider()])
    candidates = router.available_permitted()
    assert [provider.provider_id for provider in candidates] == ["fixture-failing", "fixture-test-only"]
    result = router.run(
        "profile",
        lambda provider: provider.get_profile("example_org"),
        capability_name=CapabilityName.PROFILE,
    )
    assert result.account.username == "example_org"
    assert router.last_provider == "fixture-test-only"


def test_router_reports_all_failed_when_no_candidates():
    router = ProviderRouter([BlockedXProvider()])
    with pytest.raises(ProviderUnavailable):
        router.get("missing-provider")
    from targetforge_x.providers.base import AllProvidersFailed

    with pytest.raises(AllProvidersFailed):
        router.run("profile", lambda provider: None)


def test_blocked_investigation_persists_no_records(tmp_path):
    app = Application.build(data_dir=tmp_path / "data", reports_dir=tmp_path / "reports")
    outcome = app.investigate("WHO", limit=10)
    assert outcome.investigation.status == InvestigationStatus.BLOCKED
    assert outcome.run.status.value == "BLOCKED"
    assert outcome.run.error_code == "access_blocked"
    assert "robots.txt" in (outcome.run.error_message or "")
    assert outcome.counts == {
        "accounts": 0,
        "posts": 0,
        "media": 0,
        "interactions": 0,
        "organizations": 0,
        "findings": 0,
        "evidence": 0,
    }
    report = app.report(outcome.investigation.investigation_id)
    assert report["schema_version"] == "targetforge.x.integration.v1"
    assert report["report_status"] == "BLOCKED"
    assert report["is_complete"] is False
    assert report["accounts"] == []
    assert report["posts"] == []
    assert report["findings"] == []
    assert report["evidence"] == []
    assert report["graph"]["nodes"] == []
    assert report["graph"]["edges"] == []
    assert report["evidence_integrity"]["status"] == "NOT_APPLICABLE_NO_EVIDENCE"
    assert any("No live profile or posts were collected" in item for item in report["limitations"])
    assert report["analyst_review"]["required"] is True


def test_investigate_rejects_invalid_username_and_limit(tmp_path):
    app = Application.build(data_dir=tmp_path / "data", reports_dir=tmp_path / "reports")
    with pytest.raises(ValueError):
        app.investigate("bad handle!")
    with pytest.raises(ValueError):
        app.investigate("valid_user", limit=0)
    with pytest.raises(ValueError):
        app.investigate("valid_user", limit=101)
    with pytest.raises(ValueError):
        app.investigate("valid_user", provider_id="does-not-exist")
    assert app.repository.list_investigations() == []


def test_accepts_leading_at_in_username(tmp_path):
    app = Application.build(data_dir=tmp_path / "data", reports_dir=tmp_path / "reports")
    outcome = app.investigate("@WHO", limit=3)
    assert outcome.investigation.target_username == "WHO"
