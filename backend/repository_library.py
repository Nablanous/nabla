"""외부 읽기용 Repository DTO. 판독 불가·사내 항목은 목록과 본문 모두 숨긴다."""
import hashlib

from fastapi import APIRouter, HTTPException

from backend import eval_store, repository_bundle_store as bundles, skill_store, tasks
# 연결 능력 표는 코어다(backend/connection_capabilities.py, D663) - MCP 처리 코드가 없는 설치(공개판)에서도 읽힌다
from backend import connection_capabilities as groups

router = APIRouter()


def _skill(name, *, content=False):
    skill = skill_store.load(name)
    if skill is None or skill.reasons == ("too_large",):
        return None
    if skill_store.visibility_of(skill) != "public":
        return None
    out = {"item_type": "skill", "id": skill.name, "display_name": skill.title or skill.name,
           "description": skill.head.get("description", ""), "tags": list(skill.tags), "draft": skill.draft,
           "base_version": hashlib.sha256(skill.text.encode("utf-8")).hexdigest()}
    if content:
        out["content"] = skill.text
    return out


def _eval(eid, *, content=False):
    try:
        doc = eval_store.load(eid)
    except eval_store.EvalError:
        return None
    if doc is None or doc.get("visibility", "public") != "public":
        return None
    row = eval_store.preview(doc)
    out = {key: row[key] for key in ("item_type", "id", "display_name", "description", "tags", "draft", "base_version") if key in row}
    if content:
        out["definition"] = doc
    return out


def _bundle(name, *, content=False):
    try:
        payload = bundles.load(name)
    except bundles.BundleError:
        return None
    if payload is None or bundles.visibility_of(payload) != "public":
        return None
    row = bundles.preview(**payload)
    manifest = payload["manifest"]
    out = {key: row[key] for key in ("item_type", "id", "display_name", "base_version", "draft")}
    out.update(description=manifest["description"], tags=manifest.get("tags", []), version=manifest["version"])
    if content:
        out.update(payload)
    return out


def library_list(item_type=None, q="", tag="", limit=100):
    rows = []
    if item_type in (None, "skill"):
        rows.extend(row for s in skill_store.list_skills() if (row := _skill(s.name)))
    if item_type in (None, "eval"):
        rows.extend(row for e in eval_store.library()["evals"] if (row := _eval(e["id"])))
    if item_type in (None, "bundle"):
        rows.extend(row for b in bundles.library()["bundles"] if (row := _bundle(b["id"])))
    shown = [r for r in rows if (not tag or tag in r.get("tags", [])) and
             all(w in " ".join([r["id"], r["display_name"], r["description"], *r.get("tags", [])]).lower() for w in q.lower().split())]
    return {"items": shown[:limit], "truncated": len(shown) > limit}


def library_get(item_type, id):
    row = _skill(id, content=True) if item_type == "skill" else _eval(id, content=True) if item_type == "eval" else _bundle(id, content=True) if item_type == "bundle" else None
    if row is None:
        raise HTTPException(404, "Library item not found")
    return row


def _allowed(connection):
    conn = tasks.get_connection(connection)
    if not conn or conn.get("revoked_at") or not groups.capability_on(conn.get("can"), conn.get("kind"), "library"):
        raise HTTPException(403, "This connection cannot read the library")


@router.get("/library")
def list_library(connection: str, item_type: str | None = None, q: str = "", tag: str = "", limit: int = 100):
    _allowed(connection)
    if item_type not in (None, "skill", "eval", "bundle") or not 1 <= limit <= 100 or len(q) > 1000 or len(tag) > 64:
        raise HTTPException(400, "Invalid library filter")
    return library_list(item_type, q, tag, limit)


@router.get("/library/{item_type}/{id}")
def get_library(item_type: str, id: str, connection: str):
    _allowed(connection)
    return library_get(item_type, id)
