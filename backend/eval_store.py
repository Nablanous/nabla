"""Eval 정의의 파일 정본, 닫힌 검증과 판 충돌 보호. 실행이나 모델 호출은 하지 않는다."""
from __future__ import annotations

import copy
import json
from functools import cache
import re
from pathlib import Path
from typing import Any, Callable

from backend import atomic_io, filelock, repository_edit, safepath, storage

MAX_BYTES = 128 * 1024
_ID = re.compile(r"[a-z0-9_]{1,64}")
_SCHEMA = json.loads((Path(__file__).parent / "schema" / "eval.schema.json").read_text(encoding="utf-8"))
@cache
def _validator():
    from jsonschema import Draft202012Validator

    return Draft202012Validator(_SCHEMA)


class EvalError(ValueError):
    status = 400


class EvalConflict(EvalError):
    status = 409


class EvalMissing(EvalError):
    status = 404


def _pairs(pairs):
    out = {}
    for key, value in pairs:
        if key in out:
            raise EvalError("Duplicate JSON keys are not allowed")
        out[key] = value
    return out


def _constant(_):
    raise EvalError("JSON numbers must be finite")


def decode(raw: bytes | str, *, limit: int = MAX_BYTES) -> Any:
    try:
        if len(raw.encode("utf-8") if isinstance(raw, str) else raw) > limit:
            raise EvalError("An eval is limited to 128 KB")
        return json.loads(raw, object_pairs_hook=_pairs, parse_constant=_constant)
    except (ValueError, UnicodeError, RecursionError) as exc:
        if isinstance(exc, EvalError):
            raise
        raise EvalError("Invalid eval JSON") from None


def path_of(eid: str) -> Path:
    if not isinstance(eid, str) or not _ID.fullmatch(eid) or safepath.reserved_device_name(eid):
        raise EvalError("Use an eval id with lowercase letters, digits and underscores")
    path = safepath.child(storage.registry_dir() / "evals", eid + ".json")
    if path is None or path.is_symlink():
        raise EvalError("Invalid eval path")
    return path


def validate(doc: Any, *, check_path: bool = True) -> dict:
    try:
        raw = (json.dumps(doc, ensure_ascii=False, allow_nan=False, indent=2) + "\n").encode("utf-8")
        if len(raw) > MAX_BYTES:
            raise EvalError("An eval is limited to 128 KB")
        # bool 및 1.0은 판 번호가 아니다. JSON Schema의 수학적 integer 판정보다 좁게 받는다.
        if not isinstance(doc, dict) or type(doc.get("version")) is not int or type(doc.get("schema_version")) is not int:
            raise EvalError("Invalid eval version")
        error = next(_validator().iter_errors(doc), None)
        if error:
            where = ".".join(map(str, error.absolute_path)) or "definition"
            raise EvalError(f"Invalid eval field ({where})")
        if not _ID.fullmatch(doc["id"]) or safepath.reserved_device_name(doc["id"]):
            raise EvalError("Use an eval id with lowercase letters, digits and underscores")
        if check_path:
            path_of(doc["id"])
        ids = [c["id"] for c in doc.get("criteria", [])]
        if len(ids) != len(set(ids)):
            raise EvalError("Criterion ids must be unique")
        for criterion in doc.get("criteria", []):
            scale = criterion.get("scale")
            if scale and scale["min"] >= scale["max"]:
                raise EvalError("A scale needs min below max")
        ids = [t["id"] for t in doc.get("tasks", [])]
        if len(ids) != len(set(ids)):
            raise EvalError("Task ids must be unique")
        return decode(raw)
    except (TypeError, ValueError, OverflowError, RecursionError) as exc:
        if isinstance(exc, EvalError):
            raise
        raise EvalError("Invalid eval definition") from None


def reasons(doc: dict) -> list[str]:
    out = []
    if not doc["display_name"].strip():
        out.append("Add a name")
    if not doc["description"].strip():
        out.append("Add a description")
    if doc["kind"] == "rubric" and (not doc.get("criteria") or any(not c["description"].strip() for c in doc["criteria"])):
        out.append("Add criteria")
    if doc["kind"] == "assertion" and (not doc.get("checks") or any(c["expected"] == "" for c in doc["checks"])):
        out.append("Add checks")
    if doc["kind"] == "reference" and not doc.get("reference", {}).get("text", "").strip():
        out.append("Add reference text")
    if doc["kind"] == "tasks":
        if not doc.get("tasks") or any(not t["task"].strip() for t in doc["tasks"]):
            out.append("Add tasks")
        elif not doc.get("criteria") and any("check" not in t for t in doc["tasks"]):
            out.append("Say how each task is checked")
    return out


def preview(doc: Any) -> dict:
    doc = validate(doc)
    why = reasons(doc)
    return {**doc, "item_type": "eval", "base_version": doc["version"], "draft": bool(why), "reasons": why,
            "visibility": doc.get("visibility", "public"), "readable": True}


def load(eid: str) -> dict | None:
    path = path_of(eid)
    if not path.exists():
        return None
    try:
        if not any(entry.name == path.name for entry in path.parent.iterdir()):
            raise EvalError("Invalid eval filename")
        # 큰 파일은 전부 읽지 않는다. 식별자는 본문 대신 파일에서 정한다.
        with path.open("rb") as stream:
            doc = validate(decode(stream.read(MAX_BYTES + 1)))
        if doc["id"] != eid or doc["version"] < 1:
            raise EvalError("Invalid stored eval")
        return doc
    except (EvalError, OSError):
        raise EvalConflict("This eval file cannot be read safely") from None


def detail(eid: str) -> dict | None:
    doc = load(eid)
    if doc is None:
        return None
    try:
        updated_at = path_of(eid).stat().st_mtime
    except OSError:
        raise EvalConflict("This eval changed while being read. Reload it") from None
    return {**preview(doc), "updated_at": updated_at}


def library(*, q: str = "", tag: str = "") -> dict:
    rows = []
    for path in sorted((storage.registry_dir() / "evals").glob("*.json")):
        try:
            row = detail(path.stem)
        except EvalError:
            row = {"item_type": "eval", "id": path.stem, "display_name": path.stem, "description": "", "tags": [],
                   "base_version": None, "visibility": "unknown", "readable": False, "draft": True,
                   "reasons": ["Couldn't read this eval"]}
        if row:
            rows.append(row)
    tags = sorted({t for row in rows for t in row.get("tags", [])})
    shown = [r for r in rows if (not tag or tag in r.get("tags", [])) and
             all(w in " ".join([r["id"], r["display_name"], r["description"], *r.get("tags", [])]).lower() for w in q.lower().split())]
    return {"evals": shown, "tags": tags}


def references(eid: str) -> list[dict]:
    """이 평가를 쓰는 에이전트 · 팀 · 팀원 — 지우기 거절과 상세 화면이 읽는다(번들의 `references` 와 같은 모양). 가려진 기존 팀도 삭제 보호에 포함한다."""
    from backend import roster

    refs = []
    for agent in roster.list_agents():
        attached = (agent.get("harness") or {}).get("evals", [])
        if isinstance(attached, list) and eid in attached:
            refs.append({"item_type": "agent", "id": agent["id"]})
    for folder in (storage.structures_dir(), storage.structures_dir() / "generated"):
        for path in folder.glob("*.json"):
            team = storage._structure_file(path)
            for node in repository_edit.nodes_of(team) if team else ():
                if isinstance(node, dict) and any(isinstance(node.get(field), list) and eid in node[field] for field in ("evals", "agent_evals")):
                    refs.append({"item_type": "node", "id": node.get("id"), "team_id": team["meta"]["id"]})
    return refs


def _counter(eid: str) -> Path:
    path = safepath.child(storage.root() / "config" / "eval_versions", eid + ".json")
    if path is None or path.is_symlink():
        raise EvalConflict("Invalid eval version history")
    return path


def _last(eid: str) -> int:
    path = _counter(eid)
    if not path.exists():
        return 0
    try:
        with path.open("rb") as stream:
            value = decode(stream.read(1025), limit=1024)
        if not isinstance(value, dict) or set(value) != {"version"} or type(value["version"]) is not int or value["version"] < 1:
            raise EvalError("Invalid history")
        return value["version"]
    except (EvalError, OSError):
        raise EvalConflict("This eval's version history cannot be read safely") from None


def _lock(eid: str) -> Path:
    path = safepath.child(_counter(eid).parent, eid + ".lock")
    if path is None or path.is_symlink():
        raise EvalConflict("Invalid eval lock path")
    return path


def _publish_locked(
    doc: dict,
    *,
    base_version: int | None = None,
    create: bool = False,
    on_prepare: Callable[[dict], None] | None = None,
) -> dict:
    eid = doc["id"]
    path = path_of(eid)
    current = load(eid)
    if create:
        if current is not None:
            raise EvalConflict("An eval with this id already exists")
    elif current is None:
        raise EvalMissing("Eval not found")
    elif type(base_version) is not int or base_version != current["version"] or doc["version"] != base_version:
        raise EvalConflict("This eval changed. Reload it before saving")
    doc["version"] = max(_last(eid), current["version"] if current else 0) + 1
    validate(doc)
    intended = copy.deepcopy(doc)
    if on_prepare is not None:
        on_prepare(intended)
    # 판 기록을 먼저 늘린다. 중단은 결번이 되지만 옛 판을 재사용하지 않는다.
    atomic_io.write_json(_counter(eid), {"version": doc["version"]})
    if create:
        try:
            atomic_io.create_text(path, json.dumps(doc, ensure_ascii=False, indent=2) + "\n")
        except FileExistsError:
            raise EvalConflict("An eval with this id already exists") from None
    else:
        atomic_io.write_json(path, doc)
    return copy.deepcopy(doc)


@repository_edit.serialized
def publish(
    doc: Any,
    *,
    base_version: int | None = None,
    create: bool = False,
    on_prepare: Callable[[dict], None] | None = None,
) -> dict:
    """평가 정의를 디스크에 발행(단조 증가 버전 포함)하고 발행된 본문을 반환한다(사후 detail 재읽기 없음)."""
    validated = validate(doc)
    with filelock.exclusive(_lock(validated["id"])):
        return _publish_locked(validated, base_version=base_version, create=create, on_prepare=on_prepare)


@repository_edit.serialized
def save(doc: Any, *, base_version: int | None = None, create: bool = False) -> dict:
    validated = validate(doc)
    eid = validated["id"]
    with filelock.exclusive(_lock(eid)):
        _publish_locked(validated, base_version=base_version, create=create)
        return detail(eid)


def planned(doc: Any) -> Any:
    """카드와 터미널이 보낸 정의 - `version` 이 없으면 새 평가이고, 읽은 판이면 그 평가를 고치는 것이라 말하지 않은 칸은 저장된 그대로다."""
    if not isinstance(doc, dict):
        return doc
    return {**(load(doc["id"]) or {}), **doc} if doc.get("version") and isinstance(doc.get("id"), str) else {"version": 0, **doc}


def keep(doc: Any) -> dict:
    """`planned` 의 것을 저장한다. 판이 적혀 있으면 그 평가를 고치고, 그새 바뀌었으면 거절한다. 새 평가면 이름만 같은 다른 것이 있을 때 `_2` 부터 붙인다. 어느 쪽이든 내용이 같은 것이
    이미 있으면 그것을 쓴다 - 카드의 단추를 다시 눌러도 하나만 남는다."""
    doc = validate(planned(doc))
    if doc["version"]:
        had = load(doc["id"])
        return detail(doc["id"]) if had is not None and {**had, "version": 0} == {**doc, "version": 0} else save(doc, base_version=doc["version"])
    for n in range(1, 100):
        tail = "" if n == 1 else f"_{n}"
        eid = doc["id"][:64 - len(tail)] + tail
        had = load(eid)
        if had is None:
            return save({**doc, "id": eid}, create=True)
        if {**had, "id": "", "version": 0} == {**doc, "id": ""}:
            return detail(eid)
    raise EvalConflict("There are too many evals with this name")


@repository_edit.serialized
def delete(eid: str, *, base_version: int) -> None:
    path = path_of(eid)
    with filelock.exclusive(_lock(eid)):
        current = load(eid)
        if current is None:
            raise EvalMissing("Eval not found")
        if type(base_version) is not int or base_version != current["version"]:
            raise EvalConflict("This eval changed. Reload it before deleting")
        if references(eid):
            raise EvalConflict("This eval is attached. Remove its references first")
        atomic_io.write_json(_counter(eid), {"version": max(_last(eid), current["version"])})
        atomic_io.unlink(path)
