"""Eval 정의 CRUD와 읽기 전용 미리 보기. JSON 중복 키는 요청 원문에서 검사한다."""
import logging

from fastapi import APIRouter, HTTPException, Request
from starlette.concurrency import run_in_threadpool

from backend import api_errors, eval_store

router = APIRouter()
_log = logging.getLogger("nabla.evals_api")


async def _body(request: Request) -> dict:
    data = bytearray()
    async for chunk in request.stream():
        data.extend(chunk)
        if len(data) > eval_store.MAX_BYTES * 2 + 4096:
            raise HTTPException(413, "An eval is limited to 128 KB")
    body = eval_store.decode(bytes(data), limit=eval_store.MAX_BYTES * 2 + 4096)
    if not isinstance(body, dict) or set(body) - {"definition", "content", "base_version"} or ("definition" in body) == ("content" in body):
        raise eval_store.EvalError("Send definition or JSON content, and a base_version when editing")
    if "content" in body:
        if not isinstance(body["content"], str):
            raise eval_store.EvalError("Eval content must be JSON text")
        body["definition"] = eval_store.decode(body.pop("content"))
    return body


def _http(exc):
    if isinstance(exc, TimeoutError):
        return HTTPException(409, "This eval is being edited. Try again")
    return HTTPException(
        exc.status,
        api_errors.safe_api_detail(
            exc, fallback="Could not complete the eval request",
            logger=_log, context="evals API",
        ),
    )


@router.get("/evals")
def list_evals(q: str = "", tag: str = ""):
    return eval_store.library(q=q, tag=tag)


@router.post("/evals/preview")
async def preview_eval(request: Request):
    try:
        return eval_store.preview((await _body(request))["definition"])
    except (eval_store.EvalError, TimeoutError) as exc:
        raise _http(exc)


@router.post("/evals")
async def create_eval(request: Request):
    try:
        return await run_in_threadpool(eval_store.save, (await _body(request))["definition"], create=True)
    except (eval_store.EvalError, TimeoutError) as exc:
        raise _http(exc)


@router.get("/evals/{eid}")
def get_eval(eid: str):
    try:
        row = eval_store.detail(eid)
        if row is None:
            raise eval_store.EvalMissing("Eval not found")
        return {**row, "references": eval_store.references(eid)}
    except (eval_store.EvalError, TimeoutError) as exc:
        raise _http(exc)


@router.put("/evals/{eid}")
async def update_eval(eid: str, request: Request):
    try:
        body = await _body(request)
        if not isinstance(body["definition"], dict) or body["definition"].get("id") != eid:
            raise eval_store.EvalError("An eval id cannot be changed")
        return await run_in_threadpool(eval_store.save, body["definition"], base_version=body.get("base_version"))
    except (eval_store.EvalError, TimeoutError) as exc:
        raise _http(exc)


@router.delete("/evals/{eid}")
def delete_eval(eid: str, base_version: int):
    try:
        eval_store.delete(eid, base_version=base_version)
        return {"deleted": eid}
    except (eval_store.EvalError, TimeoutError) as exc:
        raise _http(exc)
