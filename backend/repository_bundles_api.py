"""혼합 Bundle의 인간 쓰기 경로. MCP 신뢰는 확인한 선언 해시에만 바인딩한다."""
import logging
from typing import Optional

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import Response
from starlette.concurrency import run_in_threadpool

from backend import api_errors, repository_bundle_store as bundles
from backend.api_auth import require_human

router = APIRouter()
_log = logging.getLogger("nabla.repository_bundles_api")
_BODY_LIMIT = bundles.MAX_EXPANDED_BYTES * 2 + bundles.MAX_MANIFEST_BYTES * 2


async def _body(request: Request, fields: set[str]) -> dict:
    raw = bytearray()
    async for chunk in request.stream():
        raw.extend(chunk)
        if len(raw) > _BODY_LIMIT:
            raise HTTPException(413, "Bundle request exceeds its size limit")
    body = bundles.decode_json(bytes(raw), limit=_BODY_LIMIT)
    if not isinstance(body, dict) or set(body) - fields:
        raise bundles.BundleError("Invalid Bundle request fields")
    return body


def _review(request: Request, body: dict) -> None:
    if body.get("confirmed_mcp_hash") is not None:
        require_human(request)


def _http(exc: Exception) -> HTTPException:
    if isinstance(exc, TimeoutError):
        return HTTPException(409, "This Repository is being edited. Try again")
    return HTTPException(
        exc.status,
        api_errors.safe_api_detail(
            exc, fallback="Could not complete the bundle request",
            logger=_log, context="repository bundles API",
        ),
    )


@router.get("/repository-bundles")
def list_bundles(q: str = "", tag: str = "", kind: str = ""):
    try:
        if kind not in ("", "skills", "evals"):
            raise bundles.BundleError("Choose skills or evals")
        return bundles.library(q=q, tag=tag, kind=kind)
    except (bundles.BundleError, TimeoutError) as exc:
        raise _http(exc)


@router.post("/repository-bundles/preview")
async def preview_bundle(request: Request):
    try:
        body = await _body(request, {"manifest", "members"})
        return await run_in_threadpool(bundles.preview, body.get("manifest"), body.get("members"))
    except (bundles.BundleError, TimeoutError) as exc:
        raise _http(exc)


@router.post("/repository-bundles/import")
async def import_bundle(request: Request, file: UploadFile = File(...), preview: bool = Form(False),
                        base_version: int = Form(0), confirmed_mcp_hash: Optional[str] = Form(None),
                        install_package: bool = Form(True)):
    try:
        raw = await file.read(bundles.MAX_ARCHIVE_BYTES + 1)
        if preview:
            return await run_in_threadpool(bundles.import_preview, raw)
        _review(request, {"confirmed_mcp_hash": confirmed_mcp_hash})
        return await run_in_threadpool(bundles.import_archive, raw, base_version=base_version,
                                      confirmed_mcp_hash=confirmed_mcp_hash, install_package=install_package)
    except (bundles.BundleError, TimeoutError) as exc:
        raise _http(exc)
    finally:
        await file.close()


@router.post("/repository-bundles")
async def create_bundle(request: Request):
    try:
        body = await _body(request, {"manifest", "members", "confirmed_mcp_hash"})
        _review(request, body)
        return await run_in_threadpool(bundles.save, body.get("manifest"), body.get("members"), create=True,
                                      confirmed_mcp_hash=body.get("confirmed_mcp_hash"))
    except (bundles.BundleError, TimeoutError) as exc:
        raise _http(exc)


@router.get("/repository-bundles/{name}")
def get_bundle(name: str):
    try:
        row = bundles.detail(name)
        if row is None:
            raise bundles.BundleMissing("Bundle not found")
        return row
    except (bundles.BundleError, TimeoutError) as exc:
        raise _http(exc)


@router.put("/repository-bundles/{name}")
async def update_bundle(name: str, request: Request):
    try:
        body = await _body(request, {"manifest", "members", "base_version", "confirmed_mcp_hash"})
        if not isinstance(body.get("manifest"), dict) or body["manifest"].get("name") != name:
            raise bundles.BundleError("A Bundle name cannot be changed")
        _review(request, body)
        return await run_in_threadpool(bundles.save, body["manifest"], body.get("members"),
                                      base_version=body.get("base_version"), confirmed_mcp_hash=body.get("confirmed_mcp_hash"))
    except (bundles.BundleError, TimeoutError) as exc:
        raise _http(exc)


@router.delete("/repository-bundles/{name}")
def delete_bundle(name: str, base_version: int):
    try:
        bundles.delete(name, base_version=base_version)
        return {"deleted": name}
    except (bundles.BundleError, TimeoutError) as exc:
        raise _http(exc)


@router.post("/repository-bundles/{name}/export")
def export_bundle(name: str, base_version: int):
    try:
        data = bundles.export(name, base_version=base_version)
        return Response(data, media_type="application/zip", headers={"Content-Disposition": f'attachment; filename="{name}.nabla-bundle.zip"'})
    except (bundles.BundleError, TimeoutError) as exc:
        raise _http(exc)


@router.post("/repository-bundles/{name}/install")
async def install_bundle(name: str, request: Request):
    try:
        body = await _body(request, {"base_version", "confirmed_mcp_hash", "config"})
        _review(request, body)
        return await run_in_threadpool(bundles.install, name, base_version=body.get("base_version"),
                                      confirmed_mcp_hash=body.get("confirmed_mcp_hash"), config=body.get("config"))
    except (bundles.BundleError, TimeoutError) as exc:
        raise _http(exc)


@router.put("/repository-bundles/{name}/enabled")
async def enable_bundle(name: str, request: Request):
    try:
        body = await _body(request, {"base_version", "installation_version", "enabled", "confirmed_mcp_hash"})
        _review(request, body)
        return await run_in_threadpool(bundles.set_enabled, name, enabled=body.get("enabled"),
                                      base_version=body.get("base_version"), installation_version=body.get("installation_version"),
                                      confirmed_mcp_hash=body.get("confirmed_mcp_hash"))
    except (bundles.BundleError, TimeoutError) as exc:
        raise _http(exc)


@router.delete("/repository-bundles/{name}/installation")
def uninstall_bundle(name: str, base_version: int, installation_version: int):
    try:
        return bundles.uninstall(name, base_version=base_version, installation_version=installation_version)
    except (bundles.BundleError, TimeoutError) as exc:
        raise _http(exc)
