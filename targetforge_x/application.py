"""Application composition root shared by CLI, API and dashboard."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Optional

from .collection.service import CollectionService, InvestigationOutcome
from .config import Settings, get_settings
from .evidence.manager import EvidenceManager, EvidenceVerification
from .providers.base import XProvider
from .providers.registry import build_default_router
from .providers.routing import ProviderRouter
from .reporting import build_report, export_formats
from .storage.database import Repository


@dataclass
class Application:
    settings: Settings
    repository: Repository
    evidence: EvidenceManager
    router: ProviderRouter
    collection: CollectionService

    @classmethod
    def build(
        cls,
        *,
        data_dir: str | Path | None = None,
        db_path: str | Path | None = None,
        reports_dir: str | Path | None = None,
        extra_providers: Iterable[XProvider] = (),
    ) -> "Application":
        settings = get_settings(data_dir=data_dir, db_path=db_path, reports_dir=reports_dir).ensure()
        extra_providers = tuple(extra_providers)
        defaults = get_settings()
        if (settings.db_path == defaults.db_path or settings.data_dir == defaults.data_dir
                or settings.reports_dir == defaults.reports_dir):
            if any(p.capabilities().source_kind == "test_fixture_only" for p in extra_providers):
                raise ValueError("Test providers require isolated data, database and reports paths")
        repository = Repository(settings.db_path)
        evidence = EvidenceManager(settings.evidence_dir, repository)
        router = build_default_router(extra_providers)
        collection = CollectionService(settings, repository, evidence, router)
        return cls(
            settings=settings,
            repository=repository,
            evidence=evidence,
            router=router,
            collection=collection,
        )

    def investigate(
        self,
        username: str,
        *,
        limit: int = 10,
        target_url: Optional[str] = None,
        scope: Optional[str] = None,
        provider_id: Optional[str] = None,
    ) -> InvestigationOutcome:
        return self.collection.investigate(
            username,
            limit=limit,
            target_url=target_url,
            scope=scope,
            provider_id=provider_id,
        )

    def report(self, investigation_id: str) -> dict:
        return build_report(
            self.repository, self.evidence, self.router, investigation_id
        )

    def verify_evidence(self, investigation_id: str) -> list[EvidenceVerification]:
        if self.repository.get_investigation(investigation_id) is None:
            raise KeyError(investigation_id)
        return self.evidence.verify_all(investigation_id)

    def export(
        self,
        investigation_id: str,
        formats: Iterable[str] = ("json", "csv", "zip", "pdf"),
        out_dir: str | Path | None = None,
    ) -> dict[str, Path]:
        report = self.report(investigation_id)
        target_dir = (
            Path(out_dir).expanduser().resolve()
            if out_dir is not None
            else (self.settings.reports_dir / investigation_id)
        )
        return export_formats(report, self.evidence, target_dir, formats=formats)
