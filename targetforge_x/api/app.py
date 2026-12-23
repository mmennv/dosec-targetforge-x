"""FastAPI HTTP interface for the X OSINT module."""

from __future__ import annotations

from pathlib import Path

from starlette.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse
from typing import Any, Literal, Optional

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse
from pydantic import Field, StrictInt

from ..application import Application
from ..collection.service import DATASET_NAMES, LiveGuardError
from ..config import APP_NAME, APP_VERSION, SCHEMA_VERSION
from ..models.entities import TFModel
from ..evidence.manager import EvidenceIntegrityError


class InvestigationCreate(TFModel):
    username: str = Field(..., min_length=1, max_length=2048, description="Public X handle or profile URL")
    limit: StrictInt = Field(default=10, ge=1, le=100, description="Maximum posts requested")
    dataset_limits: Optional[dict[str, StrictInt]] = Field(
        default=None,
        description="Profile (1), posts, replies, followers, following, mentions and media (1–10).",
    )
    target_url: Optional[str] = Field(default=None, max_length=2048)
    scope: Optional[str] = Field(default=None, max_length=2000)
    provider_id: Optional[str] = Field(default=None, max_length=128)
    approved_credits: Optional[StrictInt] = Field(default=None, ge=1, le=15)
    idempotency_key: Optional[str] = Field(
        default=None, max_length=200,
        description="Optional client key; a repeated live submission is rejected with 409.",
    )


class CollectRequest(TFModel):
    provider_id: Optional[str] = Field(default=None, max_length=128)
    approved_credits: Optional[StrictInt] = Field(default=None, ge=1, le=15)
    idempotency_key: Optional[str] = Field(default=None, max_length=200)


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
            "Scoped twscrape collection and explicitly approved xfetch fallback. "
            "Local investigation review never starts collection."
        ),
    )
    from .explorer import router as explorer_router
    app.state.application = application or Application.build(**build_kwargs)
    app.include_router(explorer_router)

    @app.get("/api/v1/investigations/{investigation_id}/media-gallery")
    def media_gallery(investigation_id: str, request: Request, download: bool = False):
        from .explorer import HEADERS, get_snapshot
        from ..reporting.gallery import build_gallery

        _, report, doc, source = get_snapshot(request, investigation_id)
        headers = HEADERS.copy()
        if download:
            headers["Content-Disposition"] = 'attachment; filename="media-gallery.json"'
        return JSONResponse(build_gallery(report, doc, source), headers=headers)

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
            limits = payload.dataset_limits
            selected = payload.provider_id
            if selected == "xfetch-api-v1" and any(
                p.provider_id == "xfetch-api-v1" for p in application.router.providers()
            ):
                selected = "xfetch-api-v1"
                if not limits:
                    limits = {name: 1 if name == "profile" else payload.limit for name in DATASET_NAMES}
            outcome = application.investigate(
                payload.username,
                limit=payload.limit,
                target_url=payload.target_url,
                scope=payload.scope,
                provider_id=selected,
                idempotency_key=payload.idempotency_key,
                dataset_limits=limits, approved_credits=payload.approved_credits,
            )
        except LiveGuardError as exc:
            raise HTTPException(
                status_code=409, detail={"code": exc.code, "message": str(exc)}
            ) from exc
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        data = outcome.model_dump(mode="json")
        data["report_url"] = f"/api/v1/investigations/{outcome.investigation.investigation_id}"
        return data

    @app.post("/api/v1/imports/twscrape")
    async def import_aggregate(request: Request):
        # An upload cannot supply provider permissions or a filesystem path.
        source = bytearray()
        async for chunk in request.stream():
            if len(source) + len(chunk) > 32 * 1024 * 1024:
                raise HTTPException(413, "Import exceeds 32 MiB")
            source.extend(chunk)
        from ..imports.twscrape_import import TwscrapeImportError
        try:
            result = await run_in_threadpool(
                _app(request).import_twscrape_aggregate, bytes(source),
                filename=request.headers.get("X-Filename", "aggregate.json"),
                expected_sha256=request.headers.get("X-Sha256"),
            )
        except TwscrapeImportError as exc:
            raise HTTPException(422, "Import refused. Check file, checksum, offline mode and isolation.") from exc
        except (KeyError, TypeError, ValueError, AttributeError, RecursionError) as exc:
            raise HTTPException(422, "Invalid aggregate schema") from exc
        result.pop("manifest_path", None)
        return JSONResponse(result, status_code=200 if result["idempotent_replay"] else 201)

    @app.get("/api/v1/investigations/{investigation_id}/import-manifest")
    def import_manifest(investigation_id: str, request: Request):
        _require_investigation(request, investigation_id)
        manifest = _app(request).import_manifest(investigation_id)
        if manifest is None:
            raise HTTPException(404, "No aggregate manifest")
        return manifest

    @app.get("/api/v1/investigations/{investigation_id}/dataset-exports")
    def list_dataset_exports(investigation_id: str, request: Request):
        _require_investigation(request, investigation_id)
        exports = _app(request).dataset_documents(investigation_id)
        return {
            "datasets": [
                {"name": name, "file_name": name + ".json", "relative_path": name + ".json",
                 "byte_size": len(JSONResponse(body).body)}
                for name, body in exports.items()
            ],
            "restricted": exports.get("full_investigation", {}).get("restricted", []),
        }

    @app.get("/api/v1/investigations/{investigation_id}/dataset-exports/{name}")
    def download_dataset(investigation_id: str, name: str, request: Request):
        _require_investigation(request, investigation_id)
        export = _app(request).dataset_documents(investigation_id).get(name)
        if export is None:
            raise HTTPException(404, "No verified dataset export")
        return JSONResponse(export, headers={
            "Content-Disposition": f'attachment; filename="{name}.json"',
            "Cache-Control": "no-store",
        })

    @app.post("/api/v1/collection/cancel")
    def cancel_collection(request: Request, payload: CollectRequest):
        provider = _app(request).router.get("twscrape")
        return {"cancel_requested": provider.cancel(payload.idempotency_key)}

    @app.get("/api/v1/investigations")
    def list_investigations(request: Request) -> dict[str, Any]:
        application = _app(request)
        return {
            "schema_version": SCHEMA_VERSION,
            "investigations": application.investigation_summaries(),
        }

    # ------------------------------------------------------------------
    # Read-only preflight and credit endpoints (never call a provider).
    # ------------------------------------------------------------------
    @app.get("/api/v1/preflight")
    def preflight(
        request: Request,
        username: str = Query(..., min_length=1, max_length=2048),
        limit: int = Query(default=10, ge=1, le=100),
        provider_id: Optional[str] = Query(default=None, max_length=128),
    ) -> dict[str, Any]:
        application = _app(request)
        try:
            return application.credit_preflight(
                username, limit=limit, provider_id=provider_id
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @app.get("/api/v1/credits")
    def credits(request: Request) -> dict[str, Any]:
        return _app(request).credit_ledger()

    @app.get("/api/v1/investigations/{investigation_id}/credits")
    def investigation_credits(investigation_id: str, request: Request) -> dict[str, Any]:
        application = _app(request)
        _require_investigation(request, investigation_id)
        return application.recorded_credits(investigation_id)

    @app.get("/api/v1/investigations/{investigation_id}")
    def get_investigation(investigation_id: str, request: Request) -> dict[str, Any]:
        application = _app(request)
        _require_investigation(request, investigation_id)
        return application.report(investigation_id)

    @app.get("/api/v1/investigations/{investigation_id}/report")
    def get_report(investigation_id: str, request: Request) -> dict[str, Any]:
        return get_investigation(investigation_id, request)

    @app.get("/api/v1/investigations/{investigation_id}/profiles")
    def get_profiles(investigation_id: str, request: Request) -> dict[str, Any]:
        application = _app(request)
        _require_investigation(request, investigation_id)
        return application.profiles(investigation_id)

    @app.get("/api/v1/investigations/{investigation_id}/posts")
    def get_posts(investigation_id: str, request: Request) -> dict[str, Any]:
        application = _app(request)
        _require_investigation(request, investigation_id)
        return application.posts(investigation_id)

    @app.get("/api/v1/investigations/{investigation_id}/analysis")
    def get_analysis(investigation_id: str, request: Request) -> dict[str, Any]:
        application = _app(request)
        _require_investigation(request, investigation_id)
        return application.analysis_bundle(investigation_id)

    @app.get("/api/v1/investigations/{investigation_id}/findings")
    def get_findings(investigation_id: str, request: Request) -> dict[str, Any]:
        application = _app(request)
        _require_investigation(request, investigation_id)
        return application.findings_bundle(investigation_id)

    @app.get("/api/v1/investigations/{investigation_id}/graph")
    def get_graph(
        investigation_id: str,
        request: Request,
        mode: Literal["corrected", "original", "comparison"] = Query(default="corrected"),
    ) -> dict[str, Any]:
        application = _app(request)
        _require_investigation(request, investigation_id)
        bundle = application.graph_bundle(investigation_id, mode=mode)
        if mode == "comparison":
            return {
                "investigation_id": investigation_id,
                "mode": mode,
                "corrected": bundle["corrected"],
                "original": bundle["original"],
                "corrections_applied": bundle["corrections_applied"],
                "corrections": bundle["corrections"],
            }
        return bundle["graph"]

    @app.get("/api/v1/investigations/{investigation_id}/conversations")
    def get_conversations(investigation_id: str, request: Request) -> dict[str, Any]:
        application = _app(request)
        _require_investigation(request, investigation_id)
        return application.conversation_bundle(investigation_id)

    @app.get("/api/v1/investigations/{investigation_id}/network")
    def get_network(investigation_id: str, request: Request) -> dict[str, Any]:
        application = _app(request)
        _require_investigation(request, investigation_id)
        return application.network_bundles(investigation_id)

    @app.get("/api/v1/investigations/{investigation_id}/network/preflight")
    def get_network_preflight(
        investigation_id: str,
        request: Request,
        direction: Literal["followers", "following"] = Query(...),
        limit: int = Query(default=10, ge=1, le=25),
    ) -> dict[str, Any]:
        application = _app(request)
        _require_investigation(request, investigation_id)
        try:
            proposal = application.network_preflight(investigation_id, direction, limit)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return proposal.model_dump(mode="json")

    @app.get("/api/v1/investigations/{investigation_id}/evidence")
    def list_evidence(investigation_id: str, request: Request) -> dict[str, Any]:
        application = _app(request)
        _require_investigation(request, investigation_id)
        return application.evidence_bundle(investigation_id)

    @app.get("/api/v1/investigations/{investigation_id}/evidence/{evidence_id}")
    def get_evidence_file(investigation_id: str, evidence_id: str, request: Request) -> FileResponse:
        application = _app(request)
        _require_investigation(request, investigation_id)
        record = application.repository.get_evidence(investigation_id, evidence_id)
        if record is None:
            raise HTTPException(status_code=404, detail="Evidence record not found")
        if not application.evidence.verify(record).valid:
            raise HTTPException(status_code=409, detail="Evidence integrity check failed")
        allowed, reason = application.evidence_download_allowed(investigation_id, evidence_id)
        if not allowed:
            raise HTTPException(403, {"code": "restricted_evidence", "message": reason})
        if record.request_metadata.get("import_source_sha256"):
            import json
            from ..imports.privacy import clean
            payload = json.loads(application.evidence.read_bytes(record))
            if clean(payload) != payload:
                raise HTTPException(403, "Use the filtered source view in All Collected Data")
        path = application.evidence.resolve_path(record)
        if not path.exists():
            raise HTTPException(status_code=404, detail="Evidence file is missing from disk")
        return FileResponse(path, media_type=record.content_type or "application/octet-stream", filename=path.name)

    @app.post("/api/v1/investigations/{investigation_id}/evidence/verify")
    def verify_evidence(investigation_id: str, request: Request) -> dict[str, Any]:
        application = _app(request)
        _require_investigation(request, investigation_id)
        # Include provenance failures even when each file still hashes correctly.
        integrity = application.evidence_bundle(investigation_id)["integrity"]
        return {"investigation_id": investigation_id, **integrity}

    @app.post("/api/v1/investigations/{investigation_id}/collect")
    def collect_existing(
        investigation_id: str, request: Request, payload: Optional[CollectRequest] = None
    ) -> dict[str, Any]:
        application = _app(request)
        _require_investigation(request, investigation_id)
        try:
            outcome = application.collection.recollect(
                investigation_id,
                provider_id=payload.provider_id if payload else None,
                idempotency_key=payload.idempotency_key if payload else None,
                approved_credits=payload.approved_credits if payload else None,
            )
        except LiveGuardError as exc:
            raise HTTPException(
                status_code=409, detail={"code": exc.code, "message": str(exc)}
            ) from exc
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="Investigation not found") from exc
        return outcome.model_dump(mode="json")

    @app.get("/api/v1/investigations/{investigation_id}/reports")
    def list_generated_reports(investigation_id: str, request: Request) -> dict[str, Any]:
        application = _app(request)
        _require_investigation(request, investigation_id)
        return {
            "schema_version": SCHEMA_VERSION,
            "investigation_id": investigation_id,
            "regenerated": False,
            "artifacts": application.report_artifacts(investigation_id),
        }

    @app.get("/api/v1/investigations/{investigation_id}/reports/{artifact_path:path}")
    def download_generated_report(
        investigation_id: str, artifact_path: str, request: Request
    ) -> FileResponse:
        application = _app(request)
        _require_investigation(request, investigation_id)
        try:
            path = application.report_artifact_path(investigation_id, artifact_path)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail="Generated report artifact not found") from exc
        if application.import_has_network_rows(investigation_id):
            raise HTTPException(403, "Use the reviewed per-dataset export instead")
        lowered = path.name.lower()
        if lowered.endswith(".pdf"):
            media_type = "application/pdf"
        elif lowered.endswith(".json"):
            media_type = "application/json"
        elif lowered.endswith(".zip"):
            media_type = "application/zip"
        else:
            media_type = "application/octet-stream"
        return FileResponse(path, media_type=media_type, filename=path.name)

    @app.get("/api/v1/investigations/{investigation_id}/export")
    def export_investigation(
        investigation_id: str,
        request: Request,
        format: Literal["json", "zip", "pdf", "csv"] = Query(default="json"),
    ) -> FileResponse:
        application = _app(request)
        _require_investigation(request, investigation_id)
        try:
            outputs = application.export(investigation_id, formats=[format])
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
