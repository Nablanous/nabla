"""구조(팀) 라우트 — CRUD·검증·포크, 번들(.nabla.zip) 내보내기/가져오기.

출하 팀(패턴)과 그 빌더 라우트(`/methods`)는 없다 — 목록은 사용자가 저장한 팀뿐이다.

`backend/main.py` 에서 갈라져 나왔다(감사 리팩터링 1). 접두 `/api` 와 등록 순서는 main 이 정한다.
"""
from __future__ import annotations

import logging
import re
from typing import Any, Optional

from fastapi import APIRouter, BackgroundTasks, File, Form, HTTPException, Request, UploadFile
from pydantic import BaseModel

from backend.api_auth import require_human

from backend import api_errors, chat_engines, repository_bundle_store, repository_edit, storage
from backend.schema.validator import validate_structure

_log = logging.getLogger("nabla.structures_api")
_BUNDLE_STRUCTURE_MEMBER_RE = re.compile(r"^Member 'structures/([^/'\"\\\s]+)\.json'(?=[: ])")


def _detail(exc: BaseException, fallback: str, context: str) -> str:
    return api_errors.safe_api_detail(exc, fallback=fallback, logger=_log, context=context)


def _import_detail(exc: BaseException) -> str:
    """번들 안 검증된 `structures/<sid>.json` 멤버 이름은 호스트 경로가 아니므로 도메인 검증 사유를 보존한다."""
    raw = str(exc).strip()
    match = _BUNDLE_STRUCTURE_MEMBER_RE.match(raw)
    if match:
        sid = match.group(1)
        if sid not in (".", "..") and storage._SID_RE.fullmatch(sid):
            probe = f"Member 'structure'{raw[match.end():]}"
            if (
                len(raw) <= api_errors._MAX_SAFE_DETAIL_LEN
                and not api_errors._contains_sensitive_text(raw)
                and not api_errors.is_technical_detail(probe)
            ):
                return raw
    return _detail(exc, "Could not import this bundle", "import structure")


# ⚠️ 요청 모델은 반드시 **모듈 레벨**에 둘 것. 이 파일은 `from __future__ import annotations`
# 라 애노테이션이 문자열이고, FastAPI 는 그것을 모듈 globals 로 해석한다 — 라우트 등록 함수
# 안에 정의하면 이름을 못 찾아 본문 모델이 아니라 **쿼리 파라미터**로 오인하고 422 를 던진다.
class ForkRequest(BaseModel):
    name: Optional[str] = None


router = APIRouter()


# 구조 -----------------------------------------------------------
@router.get("/structures")
def list_structures() -> Any:
    return storage.list_structures()


@router.get("/structures/{structure_id}")
@repository_edit.reading
def get_structure(structure_id: str):
    s = storage.get_structure(structure_id)
    if s is None:
        raise HTTPException(404, "Structure not found")
    if not storage.graph_readable(s.get("graph")):
        raise HTTPException(422, "This team file is damaged: its graph is not an object whose nodes, edges, parallel_groups and final_outputs are lists, "
                                 "with an object for each node and edge and a node list in each parallel group. Delete the team or repair its file")
    return {**s, "base_version": repository_edit.version_of(s)}


@router.post("/structures")
def save_structure(struct: dict[str, Any], after: BackgroundTasks):
    try:
        saved = storage.save_structure(struct)
        after.add_task(chat_engines.tell_engine)                              # 팀도 Chat 의 고르는 창에 선다
        return {**saved, "base_version": repository_edit.version_of(saved)}
    except repository_edit.DocumentConflict:
        raise
    except repository_bundle_store.BundleError as e:
        raise HTTPException(e.status, _detail(e, "Could not save this team", "save structure"))
    except TimeoutError:
        raise HTTPException(409, "This Repository is being edited. Try again")
    except ValueError as e:
        raise HTTPException(400, _detail(e, "Could not save this team", "save structure"))


@router.post("/structures/validate")
def validate(struct: dict[str, Any]):
    return validate_structure(repository_edit.clean_document(struct), registry_dir=storage.registry_dir(),
                              structure_lookup=storage.get_structure).to_dict()


@router.post("/structures/{structure_id}/repository-attachments")
def attach_repository_item(structure_id: str, body: dict[str, Any]):
    from backend import repository_attachments
    from backend.repository_bundle_store import BundleError

    if set(body) - {"base_version", "field", "value", "remove", "node_id"}:
        raise HTTPException(400, "Invalid attachment fields")
    try:
        with repository_edit.transaction():
            current = storage.get_structure(structure_id)
            if current is None:
                raise HTTPException(404, "Structure not found")
            repository_edit.check_version({"repository_bundles": ["attachment"]}, current, body.get("base_version"))
            changed = repository_attachments.apply_patch(current, field=body.get("field"), value=body.get("value"),
                                                         remove=body.get("remove", False), node_id=body.get("node_id"))
            saved = storage.save_structure(changed, base_version=body.get("base_version"))
            return {**saved, "base_version": repository_edit.version_of(saved)}
    except repository_edit.DocumentConflict:
        raise
    except BundleError as exc:
        raise HTTPException(exc.status, _detail(exc, "Could not update team attachments", "attach repository item"))
    except ValueError as exc:
        raise HTTPException(400, _detail(exc, "Could not update team attachments", "attach repository item"))


@router.delete("/structures/{structure_id}")
def delete_structure(structure_id: str):
    try:
        return storage.delete_structure(structure_id)
    except repository_edit.DocumentConflict:
        raise
    except ValueError as e:
        raise HTTPException(400, _detail(e, "Could not delete this team", "delete structure"))
    except KeyError:
        raise HTTPException(404, "Structure not found")


@router.post("/structures/{structure_id}/fork")
def fork(structure_id: str, body: ForkRequest):
    # 사본도 저장 검증을 지난다 — 원본이 지금 검증에 걸리면(지운 스킬 · 에이전트 참조, 옛 패턴 블록) 검증기 문구 그대로 400.
    # 예전엔 KeyError 만 받아 ValueError 가 500 이 됐다(Build 의 Duplicate 가 "Internal Server Error").
    try:
        return storage.fork_structure(structure_id, body.name)
    except repository_edit.DocumentConflict:
        raise
    except KeyError:
        raise HTTPException(404, "Structure not found")
    except ValueError as e:
        raise HTTPException(400, _detail(e, "Could not duplicate this team", "fork structure"))


# 번들 내보내기/가져오기(.nabla.zip) — 구조+참조 자산 이동 -----
@router.get("/structures/{structure_id}/export")
def export_structure(structure_id: str):
    from urllib.parse import quote

    from fastapi.responses import Response

    from backend import bundle

    try:
        data = bundle.build_bundle_zip(structure_id)
    except KeyError:
        raise HTTPException(404, "Structure not found")
    except bundle.ExportBlocked as e:
        raise HTTPException(409, _detail(e, "Could not export this team", "export structure"))
    except ValueError as e:
        raise HTTPException(400, _detail(e, "Could not export this team", "export structure"))
    # 한글 id 대응: filename 은 ASCII 폴백, 실명은 RFC 5987 filename* 로
    fname = quote(f"{structure_id}.nabla.zip")
    return Response(
        content=data, media_type="application/zip",
        headers={"Content-Disposition":
                 f"attachment; filename=\"bundle.nabla.zip\"; filename*=UTF-8''{fname}"},
    )


@router.post("/structures/import")
async def import_structure(
    request: Request, file: UploadFile = File(...), on_conflict: str = "fork", dry_run: bool = False, confirm: bool = False,
    base_versions: str = Form(""),
    replace_agent_defaults: bool = False,
):
    """`confirm=true` 는 번들의 실행 선언(dry_run 의 `risks`)을 그대로 들인다 — 없으면 새 모델은 꺼진 채, 노드의 상향 다이얼은
    빠진 채 들어온다(2차 감사 V2-S-5, `bundle` 모듈 독스트링)."""
    from backend import bundle

    if confirm:
        from starlette.concurrency import run_in_threadpool

        await run_in_threadpool(require_human, request)
    raw = await file.read()
    if len(raw) > 120 * 1024 * 1024:
        raise HTTPException(400, "Bundle too large (120MB limit)")
    try:
        from backend import repository_bundle_store
        from starlette.concurrency import run_in_threadpool

        bases = repository_bundle_store.decode_json(base_versions.encode("utf-8"), limit=128 * 1024) if base_versions else None
        if bases is not None and (not isinstance(bases, dict) or any(not isinstance(k, str) or type(v) not in (str, int) for k, v in bases.items())):
            raise ValueError("Invalid import base versions")
        return await run_in_threadpool(bundle.import_bundle_zip, raw, on_conflict=on_conflict, dry_run=dry_run,
                                       confirm=confirm, base_versions=bases, replace_agent_defaults=replace_agent_defaults)
    except repository_edit.DocumentConflict:
        raise
    except repository_bundle_store.BundleError as e:
        raise HTTPException(e.status, _detail(e, "Could not import this bundle", "import structure"))
    except TimeoutError:
        raise HTTPException(409, "This Repository is being edited. Try again")
    except ValueError as e:
        raise HTTPException(400, _import_detail(e))


@router.get("/structures/{structure_id}/review")
def review_structure(structure_id: str, period: str = "7d"):
    from backend import team_review

    try:
        return team_review.review(structure_id, period)
    except KeyError:
        raise HTTPException(404, "Structure not found")
    except ValueError as exc:
        raise HTTPException(422, str(exc))
