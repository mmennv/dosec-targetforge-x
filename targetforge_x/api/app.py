"""FastAPI HTTP interface for the X OSINT module."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Literal, Optional

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse
from pydantic import Field

from ..application import Application
from ..config import APP_NAME, APP_VERSION, SCHEMA_VERSION
from ..models.entities import TFModel
from ..reporting import export_formats
from ..evidence.manager import EvidenceIntegrityError


class InvestigationCreate(TFModel):
    username: str = Field(..., min_length=1, max_length=2048, description="Public X handle or profile URL")
    limit: int = Field(default=10, ge=1, le=100, description="Maximum posts requested")
    target_url: Optional[str] = Field(default=None, max_length=2048)
    scope: Optional[str] = Field(default=None, max_length=2000)
    provider_id: Optional[str] = Field(default=None, max_length=128)


class CollectRequest(TFModel):
    provider_id: Optional[str] = Field(default=None, max_length=128)


def _app(request: Request) -> Application:
    return request.app.state.application


def _require_investigation(request: Request, investigation_id: str):
    investigation = _app(request).repository.get_investigation(investigation_id)
    if investigation is None:
        raise HTTPException(status_code=404, detail=f"Investigation not found: {investigation_id}")
    return investigation


def create_app(application: Optional[Application] = None, **build_kwargs: Any) -> FastAPI:
    app = FastAPI(
        title=APP_NAME,
        version=APP_VERSION,
        description=(
            "Evidence-based X OSINT pipeline. The default live provider is BLOCKED because no permitted "
            "zero-cost X source is available; endpoints never fabricate records."
        ),
    )
    app.state.application = application or Application.build(**build_kwargs)

    @app.get("/health")
    def health(request: Request) -> dict[str, Any]:
        application = _app(request)
        return {
            "status": "ok",
            "app": APP_NAME,
            "version": APP_VERSION,
            "schema_version": SCHEMA_VERSION,
            "providers": [item.model_dump(mode="json") for item in application.router.health_matrix()],
        }

    @app.get("/api/v1/capabilities")
    def capabilities(request: Request) -> dict[str, Any]:
        application = _app(request)
        return {
            "schema_version": SCHEMA_VERSION,
            "providers": [item.model_dump(mode="json") for item in application.router.capability_matrix()],
            "health": [item.model_dump(mode="json") for item in application.router.health_matrix()],
        }

    @app.post("/api/v1/investigations", status_code=201)
    def create_investigation(payload: InvestigationCreate, request: Request) -> dict[str, Any]:
        application = _app(request)
        try:
            outcome = application.investigate(
                payload.username,
                limit=payload.limit,
                target_url=payload.target_url,
                scope=payload.scope,
                provider_id=payload.provider_id,
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        data = outcome.model_dump(mode="json")
        data["report_url"] = f"/api/v1/investigations/{outcome.investigation.investigation_id}"
        return data

    @app.get("/api/v1/investigations")
    def list_investigations(request: Request) -> dict[str, Any]:
        application = _app(request)
        investigations = []
        for investigation in application.repository.list_investigations():
            item = investigation.model_dump(mode="json")
            item["records_collected"] = application.repository.counts(investigation.investigation_id)
            investigations.append(item)
        return {"schema_version": SCHEMA_VERSION, "investigations": investigations}

    @app.get("/api/v1/investigations/{investigation_id}")
    def get_investigation(investigation_id: str, request: Request) -> dict[str, Any]:
        application = _app(request)
        _require_investigation(request, investigation_id)
        return application.report(investigation_id)

    @app.get("/api/v1/investigations/{investigation_id}/report")
    def get_report(investigation_id: str, request: Request) -> dict[str, Any]:
        return get_investigation(investigation_id, request)

    @app.get("/api/v1/investigations/{investigation_id}/graph")
    def get_graph(investigation_id: str, request: Request) -> dict[str, Any]:
        application = _app(request)
        _require_investigation(request, investigation_id)
        return application.report(investigation_id)["graph"]

    @app.get("/api/v1/investigations/{investigation_id}/evidence")
    def list_evidence(investigation_id: str, request: Request) -> dict[str, Any]:
        application = _app(request)
        _require_investigation(request, investigation_id)
        report = application.report(investigation_id)
        return {
            "investigation_id": investigation_id,
            "evidence": report["evidence"],
            "integrity": report["evidence_integrity"],
        }

    @app.get("/api/v1/investigations/{investigation_id}/evidence/{evidence_id}")
    def get_evidence_file(investigation_id: str, evidence_id: str, request: Request) -> FileResponse:
        application = _app(request)
        _require_investigation(request, investigation_id)
        record = application.repository.get_evidence(investigation_id, evidence_id)
        if record is None:
            raise HTTPException(status_code=404, detail="Evidence record not found")
        if not application.evidence.verify(record).valid:
            raise HTTPException(status_code=409, detail="Evidence integrity check failed")
        path = application.evidence.resolve_path(record)
        if not path.exists():
            raise HTTPException(status_code=404, detail="Evidence file is missing from disk")
        return FileResponse(path, media_type=record.content_type or "application/octet-stream", filename=path.name)

    @app.post("/api/v1/investigations/{investigation_id}/evidence/verify")
    def verify_evidence(investigation_id: str, request: Request) -> dict[str, Any]:
        application = _app(request)
        _require_investigation(request, investigation_id)
        checks = application.verify_evidence(investigation_id)
        if not checks:
            return {
                "investigation_id": investigation_id,
                "status": "NOT_APPLICABLE_NO_EVIDENCE",
                "all_valid": None,
                "evidence_count": 0,
                "checks": [],
            }
        all_valid = all(item.valid for item in checks)
        return {
            "investigation_id": investigation_id,
            "status": "VERIFIED" if all_valid else "FAILED",
            "all_valid": all_valid,
            "evidence_count": len(checks),
            "checks": [item.model_dump(mode="json") for item in checks],
        }

    @app.post("/api/v1/investigations/{investigation_id}/collect")
    def collect_existing(
        investigation_id: str, request: Request, payload: Optional[CollectRequest] = None
    ) -> dict[str, Any]:
        application = _app(request)
        _require_investigation(request, investigation_id)
        try:
            outcome = application.collection.recollect(
                investigation_id, provider_id=payload.provider_id if payload else None
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="Investigation not found") from exc
        return outcome.model_dump(mode="json")

    @app.get("/api/v1/investigations/{investigation_id}/export")
    def export_investigation(
        investigation_id: str,
        request: Request,
        format: Literal["json", "zip", "pdf", "csv"] = Query(default="json"),
    ) -> FileResponse:
        application = _app(request)
        _require_investigation(request, investigation_id)
        report = application.report(investigation_id)
        out_dir = application.settings.reports_dir / investigation_id
        try:
            outputs = export_formats(report, application.evidence, out_dir, formats=[format])
        except EvidenceIntegrityError as exc:
            raise HTTPException(status_code=409, detail="Evidence integrity check failed") from exc
        except Exception as exc:
            raise HTTPException(status_code=500, detail="Export failed") from exc
        target = outputs.get(format)
        if target is None or not Path(target).exists():
            raise HTTPException(status_code=500, detail="Export did not produce a file")
        media_types = {
            "json": "application/json",
            "zip": "application/zip",
            "csv": "application/zip",
            "pdf": "application/pdf",
        }
        return FileResponse(Path(target), media_type=media_types[format], filename=Path(target).name)

    return app
