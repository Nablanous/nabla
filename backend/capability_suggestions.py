"""Chat의 제안 한 장을 사람이 승인한 내용으로만 적용한다. 모델과 엔진에는 쓰기 경로가 없다."""
from __future__ import annotations

import hashlib
import json
from contextlib import ExitStack
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from backend import (
    agent_faces, agent_specs, atomic_io, builder_library, chat_engine, repository_edit, roster,
    safepath, skill_origin, skill_store, storage,
)
from backend.chat_engine import EngineError

Id = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_-]{0,31}$")]
ItemId = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_-]{0,63}$")]
Key = Annotated[str, Field(pattern=r"^[a-z][a-z0-9-]{0,31}$")]
Line = Annotated[str, Field(min_length=1, max_length=300, pattern=r"^[^\x00-\x1f\x7f]+$")]
MessageId = Annotated[str, Field(min_length=1, max_length=512, pattern=r"^[^\x00-\x1f\x7f]+$")]


class Closed(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    @model_validator(mode="after")
    def check_text(self):
        for key, value in self:
            if isinstance(value, str) and (not value.strip() or "\0" in value):
                raise ValueError("Empty or unsafe field")
        return self


class SkillDraft(Closed):
    whenToUse: Line
    tools: Annotated[Line, Field(max_length=200)]
    task: Annotated[str, Field(max_length=1000)]
    procedure: Annotated[str, Field(max_length=5000)]
    checks: Annotated[str, Field(max_length=1000)]

    @field_validator("tools", mode="before")
    @classmethod
    def normalize_tools(cls, value: Any) -> Any:
        if isinstance(value, str):
            if any(ord(ch) < 32 or ord(ch) == 127 for ch in value):
                return value
            trimmed = value.strip()
            return "none" if not trimmed else trimmed
        if isinstance(value, list) and len(value) <= 32 and all(isinstance(item, str) for item in value):
            parts: list[str] = []
            for item in value:
                if any(ord(ch) < 32 or ord(ch) == 127 for ch in item):
                    return item
                trimmed = item.strip()
                if trimmed:
                    parts.append(trimmed)
            return ", ".join(parts) if parts else "none"
        return value

    @field_validator("procedure", "checks", mode="before")
    @classmethod
    def normalize_lines(cls, value: Any) -> Any:
        if isinstance(value, list) and len(value) <= 32 and all(isinstance(item, str) for item in value):
            return "\n".join(item.strip() for item in value if item.strip())
        return value


class Item(Closed):
    kind: Literal["tool", "skill", "plugin", "app", "oss_program"]
    mode: Literal["attach", "create"]
    id: ItemId
    title: Annotated[Line, Field(max_length=60)]
    description: Annotated[Line, Field(max_length=200)]
    icon: Key
    step: Annotated[Line, Field(max_length=40)] | None = Field(None, exclude=True)      # 카드에만 쓰는 말 - 결정의 지문에도 남기지 않는다
    reason: Annotated[Line, Field(max_length=48)] | None = Field(None, exclude=True)
    status: Literal["pending"]
    target_agent_id: Id | None = None
    target_agent_name: Annotated[Line, Field(max_length=80)] | None = None
    skill: SkillDraft | None = None
    template: Literal["filter_lines", "count_matches", "unique_lines"] | None = None
    tags: list[Key] = Field(default_factory=list, max_length=8)
    provider: Literal["mcp", "app", "manual"] | None = None

    @model_validator(mode="after")
    def check_recipe(self):
        if self.kind == "skill" and not skill_store.NAME_RE.fullmatch(self.id):
            raise ValueError("Invalid skill name")
        if self.kind == "tool" and len(self.id) > 32:
            raise ValueError("Invalid tool name")
        if (self.kind in ("skill", "tool") and self.provider is not None
                or self.kind == "app" and self.provider not in (None, "app")
                or self.kind in ("plugin", "oss_program") and self.provider not in ("app", "mcp", "manual")
                or self.mode == "create" and self.kind not in ("skill", "tool")
                or (self.skill is not None) != (self.kind == "skill" and self.mode == "create")
                or (self.template is not None) != (self.kind == "tool" and self.mode == "create")):
            raise ValueError("Invalid capability recipe")
        return self


class NewAgent(Closed):
    id: Id
    name: Annotated[Line, Field(max_length=40)]
    description: Line
    instructions: Annotated[str, Field(max_length=8000)]
    access: Literal["read", "edits"] = "read"
    runtimeMode: Literal["approval-required", "auto-accept-edits", "auto", "full-access"] | None = None

    @model_validator(mode="before")
    @classmethod
    def old_card(cls, data: Any) -> Any:
        """옛 앱이 보낸 카드의 위임 칸은 저장하지 않는다."""
        if isinstance(data, dict) and isinstance(data.get("delegatable"), bool):
            return {key: value for key, value in data.items() if key != "delegatable"}
        return data


class Suggestion(Closed):
    version: Literal[1]
    type: Literal["capability_suggestion"]
    id: ItemId
    question: Line
    reason: Line
    agent: NewAgent | None = None
    model: Annotated[Line, Field(max_length=128)] | None = None
    effort: Annotated[str, Field(pattern=r"^[a-z]{1,16}$")] | None = None
    items: list[Item] = Field(max_length=16)


class Decision(Closed):
    threadId: MessageId
    messageId: MessageId
    action: Literal["accept", "dismiss"]
    suggestion: Suggestion
    item_id: ItemId | None = None
    selected_ids: list[ItemId] = Field(default_factory=list, max_length=16)
    target_agent_id: Id | None = None
    baseAgent: Id | None = None

    @model_validator(mode="after")
    def check_selection(self):
        plan = self.suggestion
        ids = {i.id for i in plan.items}
        selected = set(self.selected_ids)
        if len(ids) != len(plan.items) or len(selected) != len(self.selected_ids) or not selected <= ids:
            raise ValueError("Invalid selection")
        if self.item_id and (plan.agent or self.item_id not in ids
                             or self.action == "accept" and selected != {self.item_id}):
            raise ValueError("Invalid inline decision")
        if self.action == "dismiss":
            if selected or self.baseAgent or self.target_agent_id:
                raise ValueError("Dismiss has no selection")
            return self
        if plan.agent:
            if not self.baseAgent or self.target_agent_id:
                raise ValueError("Choose the new agent's base")
        elif not selected or not self.target_agent_id or self.baseAgent or plan.model or plan.effort:
            raise ValueError("Choose an agent and a capability")
        target = plan.agent.id if plan.agent else self.target_agent_id
        if any(i.target_agent_id and i.target_agent_id != target for i in plan.items):
            raise ValueError("Mismatched target")
        return self


def _skill_text(item: Item) -> str:
    draft = item.skill
    assert draft is not None
    text = skill_store.compose({"name": item.id, "title": item.title, "description": item.description,
                                "when_to_use": draft.whenToUse, "tools": draft.tools, "task": draft.task,
                                "procedure": draft.procedure, "checks": draft.checks, "tags": ", ".join(item.tags),
                                "visibility": "internal"}, base_head={"icon": item.icon})
    if skill_store.parse(item.id, text).draft or skill_store.warnings_in(text):
        raise ValueError("Review the skill text")
    return text


def _apply(decision: Decision) -> dict:
    plan = decision.suggestion
    agent = plan.agent
    target = agent.id if agent else decision.target_agent_id
    assert target
    current = roster.get_agent(target)
    if agent:
        if current or agent_specs._taken(target):
            raise ValueError("Agent id is in use")
    elif not current or current.get("source") != roster.USER_SOURCE or roster.agent_class(current) != roster.CUSTOM:
        raise ValueError("Choose an editable specialized agent")
    old = (current or {}).get("harness") or {}
    skills, tools = list(old.get("skills") or []), list(old.get("mcp") or [])
    new_skills, new_tools, presets, connections = [], [], [], []
    catalog = chat_engine._registry_mcp_map()
    for item in plan.items:
        if item.id not in decision.selected_ids:
            continue
        if item.kind == "skill":
            if item.skill:
                text = _skill_text(item)
                existing = skill_store.load(item.id)
                if existing and existing.text != text:
                    raise ValueError("Skill id is in use")
                if not existing:
                    new_skills.append(text)
            elif not skill_store.attachable(item.id)[0]:
                raise ValueError("Unavailable skill")
            if item.id not in map(skill_store.stem, skills):
                skills.append(item.id + ".md")
        elif item.kind == "tool" or item.provider == "mcp":
            server = catalog.get(item.id)
            if item.template:
                doc = builder_library.preset_server(item.id, item.title, item.template)
                fields = builder_library.preset_fields(item.id, item.title, item.description, item.template)
                presets.append({**fields, "icon": item.icon})
                if server and (any(server.get(k) != v for k, v in doc.items()) or server.get("env") or server.get("cwd")):
                    raise ValueError("Tool id is in use")
                if not server:
                    new_tools.append(doc)
                    server = doc
            if not chat_engine._overlay_mcp_entry(server):
                raise ValueError("Unavailable local tool")
            if item.id not in tools:
                tools.append(item.id)
        elif item.provider == "manual":
            connections.append({"action": "manual", "agentId": target, "id": item.id})
        else:
            from backend import app_sources, chat_engine_apps
            app = app_sources.get(item.id)
            owner = None if agent else chat_engine.find(target)
            read_only = (
                (agent.runtimeMode == "approval-required" if agent.runtimeMode is not None else agent.access == "read")
                if agent
                else owner is None or chat_engine_apps.access_of(owner.ceiling) == "read"
            )
            if not app or app.get("available") is False or (read_only and not chat_engine.supports_read_only(app)):
                raise ValueError("Unavailable app")
            connections.append({"action": "connect", "agentId": target, "id": item.id})
    if len(skills) > chat_engine.MAX_SKILLS or len(tools) > chat_engine.MAX_OVERLAY_MCP:
        raise ValueError("Too many attachments")

    # 새로 쓴 정의만 되돌린다. 대상 에이전트의 저장이 끝난 뒤에는 기존 참조를 보존한다.
    with builder_library.publish({}, presets=tuple(presets)), ExitStack() as rollback:
        for text in new_skills:
            created = skill_store.create(text, author=skill_origin.BUILDER)
            rollback.callback(skill_store.delete, created.name)
        for doc in new_tools:
            from backend.mcp import registry
            try:
                registry.save_server(doc, create=True)
            except registry.ServerIdTaken as exc:
                raise ValueError("Tool id is in use") from exc
            rollback.callback(registry.delete_server, doc["id"])
        if agent:
            mode = agent.runtimeMode or ("auto-accept-edits" if agent.access == "edits" else "approval-required")
            row = chat_engine.create_agent({
                "id": target, "name": agent.name, "description": agent.description, "instructions": agent.instructions,
                "permissionCeiling": chat_engine.RUNTIME_MODE_CEILINGS[mode],
                **({"runtimeModeCeiling": "auto"} if mode == "auto" else {}),
                "baseAgent": decision.baseAgent, "model": plan.model, "effort": plan.effort, "skills": skills, "mcp": tools,
            })
        else:
            assert current
            changes = {k: v for k, v in (("skills", skills), ("mcp", tools)) if v != (old.get(k) or [])}
            if changes:
                if roster.is_custom_spec(current):
                    body = agent_specs._body_of(current, agent_specs.read_persona(current))
                    body["harness"].update(changes)
                    agent_specs.update(target, {**body, "base_revision": agent_specs.revision_of(current)})
                else:
                    roster.save_agent({**current, "harness": {**old, **changes}}, base_version=repository_edit.version_of(current))
        rollback.pop_all()
    if not agent:
        row = chat_engine.owner_view(target)
    return {"agentId": target, "connections": connections,
            "studio_saved_ids": [i.id for i in plan.items if i.mode == "create" and i.id in decision.selected_ids],
            "attached_ids": [i.id for i in plan.items if i.id in decision.selected_ids
                             and (i.kind in ("tool", "skill") or i.provider == "mcp")],
            **{k: row[k] for k in agent_faces.PROFILE if k in row},
            **({"launch": {"action": "openAgent", "agentId": target, "instanceId": row["instanceId"]}}
               if agent and row.get("enabled") and not row.get("refusal") else {})}


def _hash(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


@repository_edit.serialized
def decide(body: Any) -> dict:
    if isinstance(body, dict) and body.get("type") == "agent_changes":
        from backend import agent_changes

        return agent_changes.decide(body)
    try:
        if not isinstance(body, dict) or not isinstance(body.get("suggestion"), dict) or type(body["suggestion"].get("version")) is not int:
            raise ValueError("Missing version")
        decision = Decision.model_validate(body)
        if any(w["kind"] == "secret" for w in skill_store.warnings_in(json.dumps(body, ensure_ascii=False))):
            raise ValueError("Unsafe proposal")
    except (ValidationError, ValueError):
        raise EngineError(400, "invalid_request", "Review the proposal, target and selection.") from None
    # id는 모델이 반복할 수 있다. 실제 스레드와 답변 id로 묶고 원문이나 지침은 남기지 않는다.
    key = _hash([decision.threadId, decision.messageId])
    path = safepath.child(storage.root() / "config" / "capability-decisions", key, ".json")
    if path is None or not safepath.inside(storage.root(), path):
        raise EngineError(409, "conflict", "Cannot store this decision.")
    reviewed = {**decision.model_dump(exclude={"item_id"}), "selected_ids": sorted(decision.selected_ids)}
    fingerprint = _hash(reviewed)
    ledger = json.loads(atomic_io.read_text(path)) if path.exists() else {}
    # 개별 카드끼리는 독립적이지만 한 메시지의 제안 전체와 개별 승인을 섞어 재적용할 수 없다.
    if decision.item_id:
        plan_hash = _hash(decision.suggestion.model_dump())
        if ledger and ledger.get("plan") != plan_hash:
            raise EngineError(409, "conflict", "The reviewed proposal changed.")
        ledger["plan"] = plan_hash
        saved = ledger.setdefault("items", {}).get(decision.item_id)
    else:
        saved = ledger
    if saved:
        if decision.suggestion.agent and saved.get("fingerprint") != fingerprint:
            # 옛 앱의 결정에는 위임 값도 들어 있다. 그 한 칸만 복원해 같은 결정을 다시 적용하지 않는다.
            for old in (False, True):
                reviewed["suggestion"]["agent"]["delegatable"] = old
                if saved.get("fingerprint") == _hash(reviewed):
                    fingerprint = saved["fingerprint"]
                    break
        if saved.get("fingerprint") != fingerprint:
            raise EngineError(409, "conflict", "This card already has a different decision.")
        if saved["result"]["status"] in ("applied", "dismissed"):
            return saved["result"]
    plan = decision.suggestion
    result = {"id": plan.id, "version": 1, "status": "dismissed"}
    if decision.action == "accept":
        try:
            result.update(_apply(decision))
            result["status"] = "applied"
        except (ValueError, LookupError, OSError, TimeoutError, EngineError):
            result.update(status="failed", error_message="Could not apply the selection. Check Agent Hub and the library before retrying.")
    pending = {row["id"] for row in result.get("connections", [])}
    result["items"] = []
    for item in plan.items:
        if decision.item_id and item.id != decision.item_id:
            continue
        status = ("dismissed" if item.id not in decision.selected_ids
                  else "accepted" if item.id in pending else result["status"])
        entry = {"id": item.id, "status": status}
        if status == "failed":
            entry["error_message"] = result["error_message"]
        result["items"].append(entry)
    record = {"fingerprint": fingerprint, "result": result}
    if decision.item_id:
        ledger["items"][decision.item_id] = record
    else:
        ledger = record
    atomic_io.write_json(path, ledger)
    return result
