"""로컬 파일 입력 라우트 — 채팅 첨부 업로드와 작업 폴더 고르기(Chat 의 폴더 버튼).

`backend/main.py` 에서 갈라져 나왔다(감사 리팩터링 1). 폴더 목록·생성·git init 의 본체는 `backend/folders.py` 다.
"""
from __future__ import annotations

import re
import tempfile
import uuid
from pathlib import Path
from typing import BinaryIO, Optional

from fastapi import APIRouter, File, HTTPException, UploadFile
from pydantic import BaseModel
from starlette.concurrency import run_in_threadpool

from backend import atomic_io, storage


# ⚠️ 요청 모델은 반드시 **모듈 레벨**에 둘 것. 이 파일은 `from __future__ import annotations`
# 라 애노테이션이 문자열이고, FastAPI 는 그것을 모듈 globals 로 해석한다 — 라우트 등록 함수
# 안에 정의하면 이름을 못 찾아 본문 모델이 아니라 **쿼리 파라미터**로 오인하고 422 를 던진다.
class CreateFolderRequest(BaseModel):
    """`POST /api/folders` — 새 작업 폴더. git_init 기본 True(실행 쪽이 git 저장소만 받는다)."""
    parent: str
    name: str
    git_init: bool = True


class GitInitRequest(BaseModel):
    path: str


router = APIRouter()


# 업로드(채팅 첨부) ------------------------------------------------
_UPLOAD_LIMIT = 20 * 1024 * 1024
_CHUNK_SIZE = 256 * 1024


def _save_upload(source: BinaryIO, dest: Path) -> int:
    """같은 폴더에서 임시 파일을 닫은 뒤 완성본만 공개한다. 한도에서는 한 바이트만 더 확인한다."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    size = 0
    tmp = tempfile.NamedTemporaryFile(dir=dest.parent, suffix=".tmp", delete=False)
    try:
        with tmp:
            while chunk := source.read(min(_CHUNK_SIZE, _UPLOAD_LIMIT + 1 - size)):
                size += len(chunk)
                if size > _UPLOAD_LIMIT:
                    raise HTTPException(400, "File too large (20MB limit)")
                tmp.write(chunk)
        atomic_io.replace(Path(tmp.name), dest)
        return size
    finally:
        atomic_io.unlink(Path(tmp.name), missing_ok=True)


@router.post("/uploads")
async def upload_file(file: UploadFile = File(...)):
    if file.size is not None and file.size > _UPLOAD_LIMIT:
        raise HTTPException(400, "File too large (20MB limit)")
    safe = re.sub(r"[^\w\-.가-힣]", "_", Path(file.filename or "file").name)[:80] or "file"
    rel = f"uploads/{uuid.uuid4().hex[:8]}_{safe}"
    size = await run_in_threadpool(_save_upload, file.file, storage.runs_dir() / rel)
    return {"path": rel, "name": safe, "size": size}


# 작업 폴더 고르기(Chat 의 폴더 버튼) --------------------------------
# 브라우저는 로컬 경로를 얻을 수 없어 목록·생성·git init 을 서버가 한다(backend/folders.py).
# 홈 밖도 연다 — 단일 사용자·loopback 전제(D86). 실행 시 검증은 workspace.py 가 그대로 한다.
def _folder_http(e: Exception) -> HTTPException:
    from backend import folders as _f

    code = 404 if isinstance(e, _f.FolderNotFound) else 409 if isinstance(e, _f.FolderExists) else 400
    return HTTPException(code, str(e))


@router.get("/folders")
def list_folders(path: Optional[str] = None, show_hidden: bool = False):
    from backend import folders

    try:
        return folders.list_dir(path, show_hidden=show_hidden)
    except folders.FolderError as e:
        raise _folder_http(e)


@router.get("/folders/recent")
def recent_folders():
    from backend import folders

    return {"recent": folders.recent_workspaces()}


@router.get("/folders/projects")
def known_projects():
    """등록한 프로젝트 목록."""
    from backend import folders

    return {"projects": folders.registered_projects()}


@router.post("/folders", status_code=201)
def create_folder(req: CreateFolderRequest):
    from backend import folders

    try:
        return folders.create_dir(req.parent, req.name, init_git=req.git_init)
    except folders.FolderError as e:
        raise _folder_http(e)


@router.post("/folders/git-init")
def git_init_folder(req: GitInitRequest):
    from backend import folders

    try:
        return folders.init_git_here(req.path)
    except folders.FolderError as e:
        raise _folder_http(e)
