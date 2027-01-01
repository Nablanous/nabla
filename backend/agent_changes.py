"""대화의 에이전트 변경 카드(D889). 사람만 닿는 제안 처리기가 저장소 잠금을 쥐고 부른다."""
from __future__ import annotations

import json
import logging
from contextlib import nullcontext, suppress
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from backend import (account_dependencies, agent_pictures, agent_prompts, agent_specs, atomic_io, audit, availability,
                     chat_engine, repository_edit, roster, roster_api, safepath, storage, text_clean)
from backend.automations import store
from backend.capability_suggestions import Id, MessageId, _hash
from backend.chat_engine import EngineError

logger = logging.getLogger(__name__)
_FIELDS = ("name", "description", "instructions", "model", "effort", "skills")
_STALE = "Changed since this card. Ask for a new review."
_PHOTO_CHARS = 48_000            # 영수증에 남길 사진의 상한. 화면은 160px 로 줄여 올리므로 이 안에 든다(frontend/src/lib/photo.js)


class Change(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    id: Id
    action: Literal["edit", "remove"]
    name: str | None = None
    description: str | None = None
    instructions: str | None = None
    model: str | None = Field(default=None, max_length=160)
    effort: str | None = Field(default=None, max_length=24)
    skills: list[str] | None = Field(default=None, max_length=roster.MAX_AGENT_SKILLS)


class Card(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    type: Literal["agent_changes"]
    threadId: MessageId
    messageId: MessageId
    proposedAt: str
    changes: list[Change] = Field(min_length=1, max_length=20)
    action: Literal["preview", "accept", "dismiss"]
    versions: dict[Id, str] = Field(default_factory=dict)


def _edited(doc: dict, prompt: dict, change: Change) -> tuple[dict, dict]:
    """한 편의 다음 값만 짓는다. 카드에 보이지 않는 계정, 도구, 권한과 맡김 설정은 받지 않는다."""
    fields = change.model_dump(exclude_none=True, include=set(_FIELDS))
    if not fields:
        raise ValueError("Choose something to change")
    # 보이지 않는 글자는 걷는다(D592). 카드에 보인 그대로 저장한다.
    for field in {"name", "description", "instructions"} & fields.keys():
        fields[field] = text_clean.strip_unseen(fields[field])[0]
    roster.validate_identity(fields)
    engine, harness = dict(doc["engine"]), dict(doc.get("harness") or {})
    updated = {**doc, "engine": engine, "harness": harness}
    before = {"name": doc["name"], "description": doc.get("description") or "", "instructions": prompt["text"],
              "model": engine.get("submodel") or engine.get("model") or "", "effort": harness.get("effort") or "",
              "skills": harness.get("skills") or []}
    for field in ("name", "description"):
        if field in fields:
            updated[field] = fields[field] = fields[field].strip()
    if "instructions" in fields:
        fields["instructions"] = agent_prompts.checked_text(prompt, fields["instructions"])
    if "skills" in fields:
        files = [name if name.endswith(".md") else name + ".md" for name in fields["skills"]]
        harness["skills"] = fields["skills"] = files
    if "model" in fields or "effort" in fields:
        if doc.get("runtime") == "cli" and roster.default_harness_mode(doc) != "inherit":
            raise ValueError("Choose the model in Studio")
        if "model" in fields:
            if not fields["model"].strip():
                raise ValueError("Choose a model")
            engine.pop("model_source", None)
            engine["submodel"] = fields["model"]
            if doc["runtime"] != "cli":
                engine.update(model=fields["model"], submodels=[fields["model"]])
        if "effort" in fields:
            if fields["effort"]:
                harness["effort"] = fields["effort"]
            else:
                harness.pop("effort", None)
        chat_engine._check_model_choice(updated, engine.get("submodel"), harness.get("effort"))
    errors = roster.validate_agent(updated)
    if errors:
        raise ValueError("Check the fields in Agent Hub")
    roster._check_new_skills(updated, doc)
    diff = {k: [before[k], v] for k, v in fields.items() if v != before[k]}
    # 제안한 이름과 지침은 Hub 와 같은 검사를 지났다. 앞의 값과 목록의 항목에도 같은 규칙을 쓴다.
    for key, pair in diff.items():
        texts = (text for group in pair for text in group) if key == "skills" else pair
        if any(agent_specs._text_problems(key.title(), text) for text in texts):
            raise ValueError("Review these fields in Agent Hub")
    return updated, diff


def _face(doc: dict) -> dict:
    """지우기 전에 읽는 표시 전용 사본. 사진 파일은 등록과 함께 사라진다."""
    if not roster.is_specialized(doc):
        return {}
    try:
        picture = agent_pictures.face(doc)
        row = {"harnessId": roster.harness_of(doc)["harness_id"]}
        return row if len(picture.get("image", "")) > _PHOTO_CHARS else {**row, "picture": picture}
    except Exception:  # 얼굴을 읽지 못해도 검토와 승인은 그대로 둔다.
        return {}


def _stamps(aid: str, prompt: dict[str, Any]) -> list[int]:
    paths = [roster.agent_path(aid)]
    if prompt["file"]:
        paths.append(safepath.child(agent_specs.souls_dir(), prompt["file"]))
    return [path.stat().st_mtime_ns for path in paths if path is not None and path.is_file()]


def agent_version(doc: dict[str, Any], prompt: dict[str, Any], settings: dict[str, Any]) -> str:
    """에이전트 한 편의 지금 판 - 로스터 · 지시문 · 파일 시각 · 엔진 설정을 묶는다."""
    aid = doc["id"]
    return _hash([repository_edit.version_of(doc), prompt["version"], _stamps(aid, prompt), settings.get(aid)])


def is_editable(doc: dict[str, Any]) -> bool:
    """변경 카드로 고칠 수 있는 편인가."""
    aid = doc.get("id")
    return (
        isinstance(aid, str)
        and doc.get("source") == roster.USER_SOURCE
        and not roster.is_studio_form(doc)
        and doc.get("schema") != roster.SPEC_VERSION
        and roster.is_specialized(doc)
        and not doc.get("account")
        and roster.agent_path(aid) is not None
        and not agent_specs._text_problems("Name", doc.get("name") or "")
    )


def _row(change: Change, proposed_ms: int, versions: dict | None, structures: list, routines: list, settings: dict,
         begun: bool) -> dict:
    """`begun` 은 이 카드의 승인이 시작했는데 영수증이 없는 때다. 그때 이미 끝낸 줄은 실패가 아니다."""
    aid = change.id
    doc = roster.get_agent(aid)
    if not doc:
        return {"status": "removed"} if begun and change.action == "remove" else {"status": "failed", "reason": "Agent not found"}
    name = doc["name"]
    if agent_specs._text_problems("Name", name):
        return {"status": "failed", "reason": "Review this agent in Agent Hub"}
    identity = {"name": name, **_face(doc)}
    row = dict(identity)
    if doc.get("source") != roster.USER_SOURCE:
        return {**row, "status": "failed", "reason": "Built-in agent"}
    if roster.is_studio_form(doc) or doc.get("schema") == roster.SPEC_VERSION:
        return {**row, "status": "failed", "reason": "Manage this agent in Studio"}
    if not roster.is_specialized(doc) or doc.get("account") or not roster.agent_path(aid):
        return {**row, "status": "failed", "reason": "Manage this provider in Agent Hub"}
    prompt = agent_prompts.view(doc)
    deps = []
    if change.action == "remove":
        deps = account_dependencies.agent_dependents(aid, structures, routines)
        row["affected"] = sorted({f"{dep['kind'].title()} · {dep['name']}" for dep in deps})
        row["removesInstructions"] = agent_prompts.removable(doc) is not None
        if any(agent_specs._text_problems("Name", who) for who in row["affected"]):
            raise ValueError("Check teams and routines in Agent Hub")
    else:
        updated, diff = _edited(doc, prompt, change)
        row["diff"] = diff
    # 제안 뒤 탭을 다시 열어도 그 뒤에 고친 편을 새 제안처럼 받지 않는다.
    stamps = _stamps(aid, prompt)
    version = repository_edit.version_of(doc)
    state_ver = _hash([version, prompt["version"], stamps, settings.get(aid)])
    seen = _hash([version, prompt["version"], stamps, settings.get(aid), deps, row.get("removesInstructions"), change.model_dump()])
    if change.action == "edit" and not diff and (begun or aid not in (versions or {})):
        return {**row, "status": "saved" if begun else "unchanged"}
    if any(stamp // 1_000_000 > proposed_ms for stamp in stamps) or versions is not None and versions.get(aid) != seen:
        return {**row, "status": "stale", "reason": _STALE}
    if versions is None:
        return {**row, "status": "ready", "version": seen, "agentVersion": state_ver}
    if change.action == "remove":
        roster.delete_agent(aid, keep_instructions=not row["removesInstructions"])
        roster_api.invalidate_status_refresh(aid)
    elif "instructions" in diff:
        agent_prompts.save_with_agent(updated, diff["instructions"][1], version)
    else:
        roster.save_agent(updated, base_version=version)
    audit.record("agent_removed" if change.action == "remove" else "agent_edited", "Agent card approved", agent=aid)
    return {**identity, "status": "removed" if change.action == "remove" else "saved"}


def decide(body: dict[str, Any]) -> dict:
    try:
        card = Card.model_validate(body)
        proposed = datetime.fromisoformat(card.proposedAt)
        ids = {change.id for change in card.changes}
        if (not proposed.tzinfo or len(ids) != len(card.changes)
                or any(c.action == "remove" and c.model_fields_set.intersection(_FIELDS) for c in card.changes)
                or not card.versions.keys() <= ids or bool(card.versions) != (card.action == "accept")):
            raise ValueError
        proposed_ms = int(proposed.timestamp() * 1000)
    except (ValueError, ValidationError, OverflowError):
        raise EngineError(400, "invalid_request", "Check the agent changes.") from None

    key = _hash([card.threadId, card.messageId])
    path = safepath.child(storage.root() / "config" / "capability-decisions", key, ".json")
    if path is None or not safepath.inside(storage.root(), path):
        raise EngineError(409, "conflict", "Cannot store this decision.")
    fingerprint = _hash(card.model_dump(exclude={"versions", "action"}))
    if begun := path.exists():
        saved = json.loads(atomic_io.read_text(path))
        if saved.get("fingerprint") != fingerprint:
            raise EngineError(409, "conflict", "The reviewed proposal changed.")
    if begun and (receipt := saved.get("result")):
        if card.action == "preview" and receipt["status"] == "applied":
            return {**receipt, "status": "reviewed"}
        return receipt

    if card.action == "dismiss":
        result = {"status": "dismissed", "rows": []}
    else:
        removing = any(c.action == "remove" for c in card.changes)
        # 제안 처리기가 이미 저장소를 잠갔다. 반대 순서로 루틴을 기다리지 않는다.
        try:
            with store.definitions_lock(timeout=0) if removing else nullcontext():
                structures = account_dependencies._read_all_structures() if removing else []
                routines = store.list_definitions() if removing else []
                settings = chat_engine.read_settings()
                if card.action == "accept" and not begun:
                    # 첫 줄을 바꾸기 전에 적는다. 적을 수 없으면 아무것도 바꾸지 않는다.
                    try:
                        atomic_io.write_json(path, {"fingerprint": fingerprint})
                    except OSError:
                        raise EngineError(409, "conflict", "Could not save changes. Try again.") from None
                rows = []
                retryable = False
                for change in card.changes:
                    try:
                        row = _row(change, proposed_ms, card.versions or None, structures, routines, settings, begun)
                    except (OSError, roster.AgentNotDeleted):
                        retryable = True
                        row = {"status": "failed", "reason": "Could not save changes. Try again."}
                    except (ValueError, EngineError) as exc:
                        reason = str(exc)
                        if reason.lstrip().startswith(("/", "~")) or "://" in reason or agent_specs._text_problems("Reason", reason):
                            reason = "Check Agent Hub"
                        row = {"status": "failed", "reason": reason}
                    except LookupError:
                        row = {"status": "failed", "reason": "Could not change this agent. Check Agent Hub."}
                    rows.append({"id": change.id, "action": change.action, **row})
        except TimeoutError:
            raise EngineError(409, "conflict", "Routines are changing. Try again.") from None
        applied = [r["id"] for r in rows if r["status"] in ("saved", "removed")]
        if card.action == "preview":
            done = applied and not any(r["status"] == "ready" for r in rows)
            return {"status": "reviewed" if done else "preview", "rows": rows}
        if not applied and retryable:
            with suppress(OSError):
                atomic_io.unlink(path, missing_ok=True)
            return {"status": "failed", "rows": rows, "retryable": True}
        if applied:
            availability.clear_cache()
        result = {"status": "applied" if applied else "failed", "agentId": applied[0] if applied else None, "rows": rows}

    # 지시문이나 모델이 쓴 글은 장부에 남기지 않는다. 실패한 줄의 지금 값은 지금 보는 화면에만 돌려준다.
    receipt = {**result, "rows": [{k: v for k, v in row.items() if k not in ("diff", "affected")} for row in result["rows"]]}
    try:
        atomic_io.write_json(path, {"fingerprint": fingerprint, "result": receipt})
    except OSError:
        if result["status"] != "applied":
            raise
        # 바꾼 것은 이미 저장됐다. 결과는 알리고, 다시 열면 지금 상태로 판정한다.
        logger.warning("Could not store the receipt of an agent change card", exc_info=True)
    return result
