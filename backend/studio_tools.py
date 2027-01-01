"""Studio 도구. 독립 도구는 로컬 JSON, 빌더 템플릿과 승인한 프리셋은 기존 문서에서 읽는다. 코드로 만든 도구(D805)는 `script_tools` 가 읽고 돌린다."""
from __future__ import annotations

import json
import re
from contextlib import ExitStack, contextmanager
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterable, Iterator, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from backend import (
    atomic_io, builder_library, builder_templates, decision_tools, local_models, model_tools, optional_modules, read_scope, repository_edit, roster,
    safepath, script_tools, skill_hub, skill_origin, skill_store, storage, studio_library,
)

_PARAM = re.compile(r"\{\{([a-zA-Z][a-zA-Z0-9_]{0,63})\}\}")
# 구성 카드에서 만든 로컬 MCP 서버의 id에는 하이픈도 올 수 있다.
_TOOL_ID = r"^[a-z0-9_][a-z0-9_-]{0,63}$"
_MAX = 65536
MAX_ATTACHED = 6                                # 에이전트 하나에 붙는 Studio 툴(만들 때의 상한과 같다)


class Definition(BaseModel):
    """도구가 하는 일. 이름 · 설명과 떼어 두어 저장하기 전에도 그대로 돌려 본다(`ToolTry`)."""

    operation: Literal["template", "json_pointer", "mcp", "model", "script", "decision"]
    decision: decision_tools.Decision | None = None
    #: 글틀 · 꺼낼 자리 · 모델에게 주는 지시문 · 코드
    expression: str = Field(default="", max_length=script_tools.MAX_SOURCE)
    serverId: str | None = Field(default=None, pattern=r"^[a-zA-Z0-9_-]{1,128}$")
    toolName: str | None = Field(default=None, pattern=r"^[a-zA-Z0-9_.-]{1,128}$")
    #: 이 PC 의 모델 `<서버>:<모델>`(`local_models.MODEL_REF`). `expression` 이 그 모델에 주는 지시문이다
    model: str | None = Field(default=None, pattern=f"^{local_models.MODEL_REF.pattern}$")

    @model_validator(mode="after")
    def check_operation(self):
        if self.operation == "decision":
            if not self.decision or self.expression or self.serverId or self.toolName or self.model:
                raise ValueError("Provide only the decision definition")
            return self
        if self.decision is not None:
            raise ValueError("Only decision tools take a decision definition")
        if self.operation != script_tools.OPERATION and len(self.expression) > 8192:
            raise ValueError("Keep the expression within 8,192 characters")
        if self.operation == "mcp":
            if not self.serverId or not self.toolName or self.expression or self.model:
                raise ValueError("Choose a registered serverId and toolName only")
        elif self.operation == "model":
            if not self.model or self.serverId or self.toolName:
                raise ValueError("Choose a local model and write its instructions as the expression")
        elif not self.expression or self.serverId or self.toolName or self.model:
            raise ValueError("Provide an expression for a local tool")
        return self


class ToolInput(Definition, studio_library.Fields):
    icon: str = Field(default="wrench", pattern=f"^{studio_library.ICON.pattern}$")
    #: 코드의 시험. 저장할 때 모두 돌려 하나라도 틀리면 저장하지 않는다
    tests: list[script_tools.ToolTest] = Field(default_factory=list, max_length=script_tools.MAX_TESTS)

    @model_validator(mode="after")
    def check_tests(self):
        if bool(self.tests) != (self.operation == script_tools.OPERATION):
            raise ValueError("A tool made of code comes with its tests, and no other tool has any")
        return self


class ToolCreate(ToolInput):
    id: str = Field(pattern=_TOOL_ID)


class ToolUpdate(ToolInput, studio_library.Revision):
    pass


class ToolCall(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    arguments: dict[str, Any] = Field(max_length=32)
    baseVersion: str | None = Field(default=None, pattern="^[a-f0-9]{64}$")


class Equip(BaseModel):
    """특화 에이전트 하나에 저장한 툴이나 등록된 MCP 서버를 붙이거나 뗀다(D769)."""
    model_config = ConfigDict(extra="forbid", strict=True)
    kind: Literal["tool", "mcp"]
    id: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,128}$")
    agentId: str = Field(min_length=1, max_length=128)
    attached: bool


class ToolTry(Definition):
    model_config = ConfigDict(extra="forbid", strict=True)
    arguments: dict[str, Any] = Field(max_length=32)
    runExamples: bool = False


def _folder() -> Path:
    return storage.root() / "config" / "studio-tools"


def _path(ident: str) -> Path:
    if not re.fullmatch(_TOOL_ID, ident) or safepath.reserved_device_name(ident):
        raise skill_store.SkillError("Invalid tool id")
    folder = _folder()
    path = safepath.child(folder, ident, ".json")
    if (path is None or not safepath.inside(storage.root(), path) or path.is_symlink()
            or folder.resolve() != storage.root().resolve() / "config" / "studio-tools"):
        raise skill_store.SkillError("Invalid tool location")
    return path


def _parameters(operation: str, expression: str) -> list[str]:
    if operation == "mcp":
        return []
    if operation == script_tools.OPERATION:
        return [item["name"] for item in script_tools.inputs(expression)]
    if operation in ("model", "decision"):
        return ["input"]
    if operation == "json_pointer":
        if not expression.startswith("/") or re.search(r"~(?![01])", expression):
            raise skill_store.SkillError("Use a JSON pointer beginning with /")
        return ["json"]
    if not expression.strip() or any(mark in _PARAM.sub("", expression) for mark in ("{{", "}}")):
        raise skill_store.SkillError("Use double braces around simple input names")
    names = list(dict.fromkeys(_PARAM.findall(expression)))
    if len(names) > 32:
        raise skill_store.SkillError("Use at most 32 inputs")
    return names


def has_standalone(ident: str) -> bool:
    return _path(ident).exists()


def _ready(ident: str) -> dict[str, Any] | None:
    """미리 지어 둔 검사 도구 하나(D913). 꾸러미가 없는 공개판에서는 None 이다."""
    if not optional_modules.present("backend.toolsmith"):
        return None
    return optional_modules.lazy("backend.toolsmith.ready").read(ident)


def _ready_all() -> list[dict[str, Any]]:
    if not optional_modules.present("backend.toolsmith"):
        return []
    return optional_modules.lazy("backend.toolsmith.ready").all()


def _prove_ready(row: dict[str, Any]) -> dict[str, int]:
    tests = [script_tools.ToolTest.model_validate(item) for item in row["tests"]]
    return script_tools.prove(row["expression"], tests)


def _materialize_ready(row: dict[str, Any], agent_id: str, *, proof: dict[str, int] | None = None) -> dict[str, Any]:
    """미리 지어 둔 도구를 처음 에이전트에 붙일 때 저장한다. `proof` 는 저장할 때 시험이 낸 값을 쓴다."""
    author = optional_modules.lazy("backend.toolsmith.ready").AUTHOR
    built = {**row, "attachedAgentIds": [agent_id], "proof": proof if proof is not None else _prove_ready(row)}
    built.pop("provenance", None)
    return _write(built, author, create=True)


def _builder_doc(ident: str) -> skill_store.Skill | None:
    if has_standalone(ident):
        return None
    doc = skill_store.load(builder_library.PREFIX + builder_library.preset_key(ident))
    if doc is None or not builder_library.is_tool(doc):
        return None
    # 하이픈을 가진 서버 id의 파일용 해시를 두 번째 도구 id로 열지 않는다.
    original = doc.head.get("tools") if "studio-mcp" in doc.tags else doc.name[len(builder_library.PREFIX):]
    if original != ident:
        return None
    return doc


def _builder_view(doc: skill_store.Skill, *, detail: bool = True, public_only: bool = False,
                  references: dict | None = None) -> dict[str, Any]:
    try:
        tool = builder_library.definition(doc)
    except ValueError:
        raise KeyError(doc.name) from None
    server = tool.get("serverId")
    ident = server or tool["id"]
    card = skill_hub.card(doc, detail=False, public_only=public_only, references=references)
    if public_only and not card["published"]:
        raise KeyError(ident)
    del card["draft"]
    card.update(id=ident, operation="mcp" if server else "template",
                parameters=[] if server else builder_templates.fields(tool),
                icon=card["icon"] if studio_library.ICON.fullmatch(doc.head.get("icon", "")) else "wrench",
                shareUrl=f"/api/studio/tools/{ident}" if card["published"] else None)
    if detail:
        card.update(expression="" if server else tool["template"], serverId=server, toolName=server, model=None)
    return card


def _load(ident: str, version: str | None = None) -> dict[str, Any]:
    path = _path(ident)
    try:
        if path.stat().st_size > 256 * 1024:
            raise ValueError
        row = json.loads(atomic_io.read_text(path))
        if not isinstance(row, dict) or row.get("id") != ident or type(row.get("published")) is not bool:
            raise ValueError
        ToolCreate.model_validate({**{k: row[k] for k in ("id", "name", "description", "icon", "operation", "expression", "serverId", "toolName")},
                                   "model": row.get("model"), "tests": row.get("tests", []), "decision": row.get("decision")})
        if (not isinstance(row["attachedAgentIds"], list) or not all(isinstance(v, str) for v in row["attachedAgentIds"])
                or not isinstance(row["provenance"], dict) or not isinstance(row.get("weightsDigest"), (str, type(None)))):
            raise ValueError
        _parameters(row["operation"], row["expression"])
    except (OSError, KeyError, ValueError, RecursionError):
        raise KeyError(ident) from None
    if version is not None and version != repository_edit.version_of(row):
        raise repository_edit.DocumentConflict("This tool changed. Reload it and try again.")
    return row


def _view(row: dict[str, Any], *, detail: bool = True, public_only: bool = False) -> dict[str, Any]:
    published = row["published"]
    if public_only and not published:
        raise KeyError(row["id"])
    script = row["operation"] == script_tools.OPERATION
    decision = row.get("decision")
    return {
        **{key: row[key] for key in ("id", "icon", "name", "description", "operation", "published")},
        "parameters": _parameters(row["operation"], row["expression"]),
        **({"destination": decision_tools.PROVIDERS[decision["provider"]].name,
            "decision": {k: v for k, v in decision.items() if (detail and not public_only) or k in ("provider", "model", "type")}}
           if decision else {}),
        **({"inputs": list(script_tools.inputs(row["expression"]))} if script else {}),
        "visibility": "published" if published else "private", "editable": not public_only,
        "version": repository_edit.version_of(row),
        "shareUrl": f"/api/studio/tools/{row['id']}" if published else None,
        "provenance": None if public_only else row["provenance"],
        "attachedAgentIds": [] if public_only else row["attachedAgentIds"],
        # 모델 이름에는 이 PC 의 경로가 들 수 있다 - 공개한 도구를 읽는 남에게는 싣지 않는다
        **({**{k: row[k] for k in ("expression", "serverId", "toolName")}, "model": None if public_only else row.get("model")} if detail else {}),
        **({"tests": row["tests"], **({"proof": row["proof"]} if row.get("proof") is not None else {})} if detail and script else {}),
    }


@repository_edit.reading
def read(ident: str, *, public_only: bool = False) -> dict[str, Any]:
    if doc := _builder_doc(ident):
        return _builder_view(doc, public_only=public_only)
    try:
        row = _load(ident)
    except KeyError:
        if (row := _ready(ident)) is None:
            raise
    return _view(row, public_only=public_only)


def _standalone_rows() -> Iterator[dict[str, Any]]:
    for path in sorted(_folder().glob("*.json")):
        try:
            yield _load(path.stem)
        except (KeyError, skill_store.SkillError):
            continue


def _standalone_cards(public_only: bool) -> Iterator[dict[str, Any]]:
    for row in _standalone_rows():
        try:
            yield _view(row, detail=False, public_only=public_only)
        except KeyError:
            continue


@repository_edit.reading
def listing(q: str = "", *, public_only: bool = False) -> dict[str, Any]:
    tools = list(_standalone_cards(public_only))
    references = {} if public_only else None
    for name in skill_store.names():
        if not name.startswith(builder_library.PREFIX):
            continue
        doc = skill_store.load(name)
        if not doc or not builder_library.is_tool(doc):
            continue
        if references is None:
            references = skill_store.references()
        try:
            card = _builder_view(doc, detail=False, public_only=public_only, references=references)
            if not has_standalone(card["id"]):
                tools.append(card)
        except (KeyError, skill_store.SkillError):
            continue
    words = q.lower().split()

    def matches(row: dict[str, Any]) -> bool:
        text = " ".join(row[k] for k in ("id", "name", "description", "operation")).lower()
        return all(word in text for word in words)
    return {"tools": sorted(filter(matches, tools), key=lambda row: row["id"])}


@repository_edit.reading
def _attachable() -> list[dict[str, Any]]:
    # 빌더 문서는 이미 에이전트의 MCP 오버레이에 들어 있다.
    return list(_standalone_cards(False)) if _folder().is_dir() else []


def for_agent(ident: str) -> list[dict[str, Any]]:
    """이 에이전트에 붙은 도구. 목록 하나가 에이전트마다 부르므로 요청 범위 안에서는 저장소 잠금도 읽기도 한 번이다. 줄은 나눠 쓰니 읽기만 한다."""
    rows = read_scope.once(("studio_tools.attachable", str(storage.root())), _attachable)
    return [row for row in rows if ident in row["attachedAgentIds"]]


def set_for_agent(ident: str, tools: list[str]) -> None:
    """이 에이전트에 붙은 도구를 이 목록으로 맞춘다. MCP 툴은 그 서버의 권한을 함께 봐야 해서 이 길로 붙이지 않고, 붙어 있는 것은 그대로 둔다.
    아직 저장되지 않은 미리 지어 둔 도구는 저장소 잠금 밖에서 시험한 뒤 처음 붙일 때 저장한다."""
    with repository_edit.transaction(write=False):
        studio_library.target(ident)
        standalone = {row["id"]: row for row in _standalone_rows()} if _folder().is_dir() else {}
        usable = {tid for tid, row in standalone.items() if row["operation"] != "mcp"}
        pending = {tid: row for tid in dict.fromkeys(tools) if tid not in standalone and (row := _ready(tid)) is not None}
        if set(tools) - (usable | set(pending)):
            raise skill_store.SkillError("Choose tools saved in Nabla")
    proofs = {tid: _prove_ready(row) for tid, row in pending.items()}
    with repository_edit.transaction():
        studio_library.target(ident)
        standalone = {row["id"]: row for row in _standalone_rows()} if _folder().is_dir() else {}
        rows = {tid: row for tid, row in standalone.items() if row["operation"] != "mcp"}
        ready_rows = {tid: row for tid in dict.fromkeys(tools) if tid not in standalone and (row := _ready(tid)) is not None}
        if set(tools) - (set(rows) | set(ready_rows)):
            raise skill_store.SkillError("Choose tools saved in Nabla")
        for tid, ready_row in ready_rows.items():
            _materialize_ready(ready_row, ident, proof=proofs.get(tid))
        for row in rows.values():
            if (ident in row["attachedAgentIds"]) != (row["id"] in tools):
                others = [aid for aid in row["attachedAgentIds"] if aid != ident]
                _write({**row, "attachedAgentIds": [*others, ident] if row["id"] in tools else others}, skill_origin.USER)


@repository_edit.serialized
def forget_agent(ident: str) -> None:
    """지운 에이전트를 도구에서 뗀다 — 남으면 같은 id 로 새로 만든 에이전트가 그 도구를 물려받는다."""
    for row in _standalone_rows():
        if ident in row["attachedAgentIds"]:
            _write({**row, "attachedAgentIds": [aid for aid in row["attachedAgentIds"] if aid != ident]}, skill_origin.USER)


@repository_edit.reading
def for_runs() -> list[dict[str, Any]]:
    """팀 실행의 노드가 받을 수 있는 도구. 실제 허용 범위는 `mcp/model_bridge.py` 가 정한다."""
    if not _folder().is_dir():
        return []
    return [row for row in _standalone_cards(False) if row["operation"] in ("model", "decision", script_tools.OPERATION)]


@repository_edit.reading
def attachable() -> list[dict[str, Any]]:
    """새 에이전트에 이름만으로 붙일 수 있는, 따로 저장한 도구와 미리 지어 둔 도구. MCP 툴은 그 서버까지 붙여야 해서 뺀다."""
    saved = [row for row in _standalone_cards(False) if row["operation"] != "mcp"] if _folder().is_dir() else []
    taken = {row["id"] for row in _standalone_rows()} if _folder().is_dir() else set()
    ready_cards = [_view(row, detail=False) for row in _ready_all() if row["id"] not in taken]
    return [*saved, *ready_cards]


async def invoke(sid: str, spec: dict[str, Any], name: str, arguments: dict[str, Any]) -> str:
    """실행 설정은 등록한 에이전트의 검증된 Chat 오버레이에서만 받는다. 라이브러리에는 명령·환경을 저장하지 않는다."""
    import asyncio
    from backend import optional_modules

    if not optional_modules.present("backend.mcp.client"):
        raise skill_store.SkillError("MCP is not available in this build")
    from backend.mcp import client

    try:
        if len(json.dumps(arguments, allow_nan=False)) > _MAX:
            raise skill_store.SkillError("The MCP inputs are too large")
        async with asyncio.timeout(30):
            session = await client.connect({"id": sid, "transport": "stdio", **spec})
            try:
                if not any(tool.name == name for tool in await session.list_tools()):
                    raise skill_store.SkillError("The registered server does not offer this tool")
                result = await session.call_tool(name, arguments)
                if result.is_error:
                    raise skill_store.SkillError("The registered MCP tool returned an error")
                return result.text[:_MAX]
            finally:
                await session.close()
    except skill_store.SkillError:
        raise
    except (OSError, TimeoutError, client.MCPError, ValueError, RecursionError):
        raise skill_store.SkillError("Could not call the registered MCP tool") from None


def _write(row: dict[str, Any], author: skill_origin.Author, *, create: bool = False) -> dict[str, Any]:
    now = datetime.now(timezone.utc).isoformat()
    origin = row.setdefault("provenance", {"createdBy": asdict(author), "createdAt": now})
    origin.update(updatedBy=asdict(author), updatedAt=now)
    path = _path(row["id"])
    encoded = json.dumps(row, ensure_ascii=False, indent=2) + "\n"
    if len(encoded.encode("utf-8")) > 256 * 1024:
        raise skill_store.SkillError("Tool definition is too large")
    try:
        if create:
            atomic_io.create_text(path, encoded)
        else:
            atomic_io.write_text(path, encoded)
    except FileExistsError:
        raise skill_store.SkillExists("A tool with this id already exists") from None
    return _view(row)


def _update_builder(doc: skill_store.Skill, fields: ToolUpdate, author: skill_origin.Author) -> dict[str, Any]:
    from backend import chat_engine

    current = _builder_view(doc)
    if current["version"] != fields.baseVersion:
        raise repository_edit.DocumentConflict("This tool changed. Reload it and try again.")
    if (fields.operation, fields.serverId, fields.toolName) != (
            current["operation"], current["serverId"], current["toolName"]):
        raise skill_store.SkillError("Keep the approved tool type and server")
    target = fields.target_agent_id
    attach = target is not None and target not in current["attachedAgentIds"]
    if attach:
        studio_library.target(target)
        if fields.serverId:
            raise skill_store.SkillError("The selected agent does not have this MCP server")
    base = dict(doc.head)
    if "icon" in fields.model_fields_set:
        base["icon"] = fields.icon
    changed = skill_store.fields_of(doc)
    changed.update(title=fields.name.strip(), description=fields.description.strip())
    if not fields.serverId:
        changed["procedure"] = fields.expression
    text = skill_store.compose(changed, base_head=base)
    if skill_store.warnings_in(text):
        raise skill_store.SkillError("Remove credentials and local paths from this tool")
    saved = skill_store.update(doc.name, text, base_version=fields.baseVersion, author=None)
    try:
        if attach:
            chat_engine.set_switches(target, {"library": {"studioToolIds": [current["id"]]}})
    except Exception as exc:
        skill_store.update(doc.name, doc.text, base_version=skill_store.text_version(saved.text), author=None)
        if isinstance(exc, chat_engine.EngineError):
            raise skill_store.SkillError("The selected agent cannot accept this tool") from None
        raise
    skill_origin.record(doc.name, skill_store.text_version(saved.text), author, previous=fields.baseVersion)
    return _builder_view(saved)


def save(ident: str, fields: ToolInput, *, author: skill_origin.Author = skill_origin.USER) -> dict[str, Any]:
    return _save(ident, fields, author, _pinned(ident, fields))


def _pinned(ident: str, fields: ToolInput) -> dict[str, Any]:
    """저장하기 전에 저장소 잠금 밖에서 하는 일. 코드는 시험을 돌리고, 모델은 지금 그 가중치를 묻는다 - 저장이 곧 "이 모델을 쓴다" 는 뜻이라 저장할 때마다 새로 적는다."""
    if fields.decision is not None:
        return {"decision": fields.decision.model_dump()}
    if fields.operation == script_tools.OPERATION:
        tests = [test.model_dump(exclude_none=True) for test in fields.tests]
        proof = None if (saved := saved_code(ident, fields)) is None else saved["proof"]
        return {"tests": tests, "proof": proof or prove(ident, fields)}
    if fields.operation != "model":
        return {}
    try:
        found = model_tools.find(fields.model)
    except local_models.LocalModelError as exc:
        # 같은 모델의 이름이나 지시문만 고치는 데 그 서버가 켜져 있을 까닭은 없다
        if isinstance(fields, ToolUpdate) and not _builder_doc(ident):
            row = _load(ident)
            if row.get("model") == fields.model:
                return {key: row[key] for key in ("model", "weightsDigest") if row.get(key)}
        raise skill_store.SkillError(str(exc)) from None
    digest = found.get("weights_digest")
    return {"model": local_models.ref_of(found), **({"weightsDigest": digest} if digest else {})}


def prove(ident: str, fields: ToolInput) -> dict[str, int]:
    """코드의 시험을 저장소 잠금 밖에서 돌린다. 저장이 어차피 거절할 것(겹친 이름 · 옛 판 · 붙일 수 없는 에이전트 · 경로나 키가 든 글)이면 코드를 돌리기 전에 거절한다."""
    with repository_edit.transaction(write=False):
        _refuse(ident, fields)
    return script_tools.prove(fields.expression, fields.tests)


def _refuse(ident: str, fields: ToolInput) -> None:
    if problem := _word_problem(fields.name.strip(), fields.description.strip(), fields):
        raise skill_store.SkillError(problem)
    if isinstance(fields, ToolUpdate):
        if _builder_doc(ident) is None:
            _load(ident, fields.baseVersion)
    elif has_standalone(ident) or _builder_doc(ident):
        raise skill_store.SkillExists("A tool with this id already exists")
    if fields.target_agent_id is not None:
        studio_library.target(fields.target_agent_id)


def saved_code(ident: str, fields: ToolInput) -> dict[str, Any] | None:
    """같은 코드와 같은 시험으로 이미 저장된 도구 - 이름이나 붙은 곳만 바뀌는 저장이다."""
    try:
        row = _load(ident)
    except (KeyError, skill_store.SkillError):
        return None
    tests = [test.model_dump(exclude_none=True) for test in fields.tests]
    return row if row["operation"] == fields.operation == script_tools.OPERATION and (row["expression"], row["tests"]) == (fields.expression, tests) else None


def keeps_code(payload: dict[str, Any]) -> bool:
    """에이전트가 보낸 저장이 이미 있는 코드를 그대로 두는가 - 새 코드는 사람이 카드에서 누른 것만 저장한다."""
    data = dict(payload)
    ident = data.pop("id", None)
    return isinstance(ident, str) and "baseVersion" in data and saved_code(ident, ToolUpdate.model_validate(data)) is not None


def check_payload(payload: dict[str, Any]) -> list[str]:
    """카드의 코드와 Decision 도구를 저장하지도 돌리지도 않고 본다. `baseVersion` 이 있으면 저장된 도구의 새 판이다. 답은 그 도구를 쓴 에이전트가 고칠 것이고, 고칠 것이 없으면
    빈 목록이다."""
    data = dict(payload)
    base = data.pop("baseVersion", None)
    try:
        fields = ToolCreate.model_validate(data)
    except ValidationError as exc:
        return [f"{'.'.join(map(str, error['loc'])) or 'tool'}: {error['msg']}" for error in exc.errors()[:6]]
    if fields.operation not in (script_tools.OPERATION, decision_tools.OPERATION):
        return ["Only code and decision tools are checked this way"]
    if problem := _word_problem(fields.name.strip(), fields.description.strip(), fields):
        return [problem]
    try:
        saved = read(fields.id)
    except (KeyError, skill_store.SkillError):
        saved = None
    on_disk = has_standalone(fields.id) or _builder_doc(fields.id) is not None
    if base is None and (saved or on_disk):
        return [f"A tool with the id `{fields.id}` already exists. Use it, pick another id, or send its `version` as `baseVersion` to change it"]
    if base is not None and not on_disk:
        return [f"There is no saved tool `{fields.id}`. Leave out `baseVersion` to make a new one"]
    if base is not None and (not saved or saved["operation"] != fields.operation):
        return [f"`{fields.id}` is not the same kind of tool, so this card can't change it"]
    if base is not None and saved["version"] != base:
        return [f"`{fields.id}` changed since you read it. Read it again with nabla_tools_read"]
    if fields.operation == decision_tools.OPERATION:
        return []
    return script_tools.problems(fields.expression, fields.tests)


def _word_problem(name: str, description: str, fields: ToolInput) -> Optional[str]:
    if not name or not description or re.search(r"[\x00-\x1f\x7f]", name + description):
        return "Use a name and description on one line each"
    tests = json.dumps([test.model_dump(exclude_none=True) for test in fields.tests], ensure_ascii=False) if fields.tests else ""
    if "\x00" in fields.expression or skill_store.warnings_in("\n".join((name, description, fields.expression, tests))):
        return "Remove credentials and local paths from this tool"
    return None


@repository_edit.serialized
def _save(ident: str, fields: ToolInput, author: skill_origin.Author, pinned: dict[str, Any]) -> dict[str, Any]:
    name, description = fields.name.strip(), fields.description.strip()
    if problem := _word_problem(name, description, fields):
        raise skill_store.SkillError(problem)
    if doc := _builder_doc(ident):
        if not isinstance(fields, ToolUpdate):
            raise skill_store.SkillExists("A tool with this id already exists")
        return _update_builder(doc, fields, author)
    create = not isinstance(fields, ToolUpdate)
    row = {"id": ident, "published": False, "attachedAgentIds": []} if create else _load(ident, fields.baseVersion)
    if not create and (row["operation"] == "decision") != (fields.operation == "decision"):
        raise skill_store.SkillError("Create a separate tool to change whether it sends text to a decision provider")
    _parameters(fields.operation, fields.expression)
    row.update(name=name, description=description, operation=fields.operation, expression=fields.expression,
               serverId=fields.serverId, toolName=fields.toolName)
    for key in ("model", "weightsDigest", "tests", "proof"):
        row.pop(key, None)
    row.update(pinned)
    if create or "icon" in fields.model_fields_set:
        row["icon"] = fields.icon
    target = fields.target_agent_id
    if target is not None:
        studio_library.target(target)
        if target not in row["attachedAgentIds"]:
            row["attachedAgentIds"].append(target)
    if fields.operation == "mcp":
        from backend import chat_engine

        server = chat_engine._registry_mcp_map().get(fields.serverId)
        if not chat_engine._overlay_mcp_entry(server):
            raise skill_store.SkillError("Choose a registered MCP server available to Chat")
        for ident in row["attachedAgentIds"]:
            agent = studio_library.target(ident)
            if fields.serverId not in ((agent.get("harness") or {}).get("mcp") or []):
                raise skill_store.SkillError("The selected agent does not have this MCP server")
    return _write(row, author, create=create)


def _held(doc: dict[str, Any]) -> tuple[list[str], list[str]]:
    """에이전트 문서가 든 빌더 툴의 열쇠(`studioToolIds`)와 MCP 서버(`harness.mcp`)."""
    return list(doc.get("studioToolIds") or []), list((doc.get("harness") or {}).get("mcp") or [])


def _holding(doc: dict[str, Any], tools: list[str], servers: list[str]) -> dict[str, Any]:
    """두 목록을 갈아 끼운 문서 - 상한과 이름 겹침을 재고, 빈 목록은 칸째 걷는다."""
    from backend import chat_engine

    try:
        chat_engine._check_studio_ids(tools, servers)
    except chat_engine.EngineError as exc:
        raise skill_store.SkillError(exc.message) from None
    changed = {**doc, "studioToolIds": tools, "harness": {**(doc.get("harness") or {}), "mcp": servers}}
    if not tools:
        del changed["studioToolIds"]
    if not servers:
        del changed["harness"]["mcp"]
    return changed


def _equip_server(doc: dict[str, Any], sid: str, attached: bool) -> None:
    """붙일 때는 Chat 이 실을 수 있는 서버(켜진 로컬 stdio · 비밀 없음)만이다."""
    from backend import chat_engine, chat_local_agents

    tools, servers = _held(doc)
    if attached == (sid in servers):
        return
    if attached:
        if chat_local_agents.on_local_model(doc):
            raise skill_store.SkillError("Agents on a local model can't use MCP servers yet")
        if builder_library.preset_key(sid) in tools:
            return                                  # 이 서버는 이미 저장한 툴의 이름으로 붙어 있다
        if chat_engine._overlay_mcp_entry(chat_engine._registry_mcp_map().get(sid)) is None:
            raise skill_store.SkillError("Specialized agents use local MCP servers that are on and need no secrets")
        servers.append(sid)
    else:
        servers.remove(sid)
    studio_library.save_agent(doc, _holding(doc, tools, servers))


def _hold(row: dict[str, Any], agent_id: str, attached: bool) -> None:
    """독립 툴의 붙은 에이전트 목록을 고쳐 쓴다."""
    held = [ident for ident in row["attachedAgentIds"] if ident != agent_id]
    _write({**row, "attachedAgentIds": [*held, agent_id] if attached else held}, skill_origin.USER)


def _equip_builder_tool(doc: dict[str, Any], tool: skill_store.Skill, ident: str, attached: bool) -> None:
    """빌더가 지은 툴은 에이전트의 `studioToolIds` 에 산다. 승인한 프리셋은 제 서버의 이름으로 `harness.mcp` 에 있기도 하다(옛 카드)."""
    tools, servers = _held(doc)
    key = tool.name[len(builder_library.PREFIX):]
    as_server = "studio-mcp" in tool.tags and ident in servers
    if attached == (key in tools or as_server):
        return
    if attached:
        from backend import chat_local_agents

        if roster.is_custom_spec(doc) or chat_local_agents.on_local_model(doc):       # 명세 v2 편에는 그 칸이 없고, 로컬 모델은 MCP 로 실리는 툴을 받지 못한다
            raise skill_store.SkillError("This agent can't hold this tool yet. Save it as a new tool first")
    if attached:
        tools.append(key)
    else:
        tools, servers = [item for item in tools if item != key], [item for item in servers if not as_server or item != ident]
    studio_library.save_agent(doc, _holding(doc, tools, servers))


def _equip_tool(doc: dict[str, Any], ident: str, attached: bool, *, proof: dict[str, int] | None = None) -> None:
    if tool := _builder_doc(ident):
        _equip_builder_tool(doc, tool, ident, attached)
        return
    try:
        row = _load(ident)
    except KeyError:
        if not attached or (ready_row := _ready(ident)) is None:
            raise
        if len(for_agent(doc["id"])) + len(doc.get("studioToolIds") or []) >= MAX_ATTACHED:
            raise skill_store.SkillError(f"An agent holds up to {MAX_ATTACHED} Studio tools")
        _materialize_ready(ready_row, doc["id"], proof=proof)
        return
    if attached == (doc["id"] in row["attachedAgentIds"]):
        return
    if attached:
        if len(for_agent(doc["id"])) + len(doc.get("studioToolIds") or []) >= MAX_ATTACHED:
            raise skill_store.SkillError(f"An agent holds up to {MAX_ATTACHED} Studio tools")
        if row["operation"] == "mcp":               # 그 서버가 없으면 툴은 부를 수 없다 - 같이 붙인다
            _equip_server(doc, row["serverId"], True)
    _hold(row, doc["id"], attached)


def equip(change: Equip) -> dict[str, Any]:
    """에이전트의 장착판과 Studio 가 같이 쓰는 붙이기 · 떼기. 이미 그런 모습이면 아무것도 쓰지 않는다.
    서버를 떼면 그 서버로 도는 툴도 같이 뗀다 - 서버 없이 남은 툴은 부를 때마다 실패한다.
    미리 지어 둔 도구는 저장소 잠금 밖에서 시험한 뒤 처음 붙일 때 저장한다."""
    proof: dict[str, int] | None = None
    if change.kind == "tool" and change.attached:
        with repository_edit.transaction(write=False):
            doc = studio_library.target(change.agentId)
            ready_row = None
            if _builder_doc(change.id) is None and not has_standalone(change.id):
                ready_row = _ready(change.id)
                if ready_row is not None and len(for_agent(doc["id"])) + len(doc.get("studioToolIds") or []) >= MAX_ATTACHED:
                    raise skill_store.SkillError(f"An agent holds up to {MAX_ATTACHED} Studio tools")
        if ready_row is not None:
            proof = _prove_ready(ready_row)
    with repository_edit.transaction():
        doc = studio_library.target(change.agentId)
        try:
            if change.kind == "tool":
                _equip_tool(doc, change.id, change.attached, proof=proof)
            else:
                _equip_server(doc, change.id, change.attached)
                if not change.attached:
                    for card in for_agent(change.agentId):
                        row = _load(card["id"])
                        if row["serverId"] == change.id:
                            _hold(row, change.agentId, False)
        except (KeyError, repository_edit.DocumentConflict, skill_store.SkillError):
            raise
        except (ValueError, LookupError):
            raise skill_store.SkillError("This agent cannot accept the change") from None
    return change.model_dump()


def can_attach(ident: str) -> bool:
    """`attachable` 이 내놓는 도구인가."""
    try:
        return _load(ident)["operation"] != "mcp"
    except KeyError:
        return _ready(ident) is not None
    except skill_store.SkillError:
        return False


def _new_tool(raw: Any, agent_id: str) -> ToolCreate:
    if not isinstance(raw, dict) or "target_agent_id" in raw:
        raise skill_store.SkillError("New tools belong to the agent being created")
    try:
        return ToolCreate.model_validate({**raw, "target_agent_id": agent_id})
    except ValueError:
        raise skill_store.SkillError("Check the Studio tool fields") from None


def prove_new(tools: list[Any], saved: Iterable[str] = ()) -> None:
    """새 에이전트와 함께 만들 도구와 아직 저장되지 않은 미리 지어 둔 도구의 시험을 저장소를 잠그기 전에 돌린다. 통과한 답은 저장할 때 그대로 쓴다(`script_tools.prove`)."""
    for raw in tools:
        fields = _new_tool(raw, "new")
        if fields.operation == script_tools.OPERATION:
            try:
                script_tools.prove(fields.expression, fields.tests)
            except script_tools.CodeProblem as exc:
                raise script_tools.CodeProblem(f"{fields.name}: {exc}") from None
    for ident in saved:
        if isinstance(ident, str) and re.fullmatch(_TOOL_ID, ident) and not has_standalone(ident) and (row := _ready(ident)) is not None:
            _prove_ready(row)


@contextmanager
def register_for_agent(agent_id: str, tools: list[Any], saved: Iterable[str] = ()) -> Iterator[None]:
    """새 도구를 저장해 붙이고 이미 있는 도구(`saved`)도 붙인다. 미리 지어 둔 도구가 아직 저장되지 않았으면 먼저 저장하고 붙인다. 로스터를 쓴 뒤에만 권한을 검사하고, 활성화가 실패하면 모두 거둔다."""
    with ExitStack() as rollback:
        for raw in tools:
            fields = _new_tool(raw, agent_id)
            made = save(fields.id, fields, author=skill_origin.BUILDER)
            rollback.callback(delete, fields.id, made["version"])
        for ident in saved:
            try:
                row = _load(ident)
            except KeyError:
                ready_row = _ready(ident)
                if ready_row is None:
                    raise
                made = _materialize_ready(ready_row, agent_id)
                rollback.callback(delete, ident, made["version"])
            else:
                _hold(row, agent_id, True)
                rollback.callback(lambda ident=ident: _hold(_load(ident), agent_id, False))
        yield
        rollback.pop_all()


def save_payload(payload: dict[str, Any], author: skill_origin.Author) -> dict[str, Any]:
    data = dict(payload)
    if "baseVersion" in data:
        ident = data.pop("id", None)
        if not isinstance(ident, str):
            raise skill_store.SkillError("A tool id is required")
        return save(ident, ToolUpdate.model_validate(data), author=author)
    fields = ToolCreate.model_validate(data)
    return save(fields.id, fields, author=author)


@repository_edit.serialized
def publish(ident: str, version: str, published: bool) -> dict[str, Any]:
    if doc := _builder_doc(ident):
        return _builder_view(skill_hub.publish(doc.name, version, published))
    row = _load(ident, version)
    if published == row["published"]:
        return _view(row)
    if published and skill_store.warnings_in("\n".join([*(row[k] for k in ("name", "description", "expression")), json.dumps(row.get("tests", []), ensure_ascii=False)])):
        raise skill_store.SkillError("Remove credentials and local paths before publishing")
    row["published"] = published
    return _write(row, skill_origin.USER)


@repository_edit.serialized
def delete(ident: str, version: str) -> dict[str, Any]:
    if doc := _builder_doc(ident):
        skill_hub.delete(doc.name, version)
        return {"id": ident, "deleted": True}
    _load(ident, version)
    atomic_io.unlink(_path(ident))
    return {"id": ident, "deleted": True}


def call(ident: str, request: ToolCall, *, public_only: bool = False, allow_decision: bool = False,
         stop_requested: Callable[[], bool] | None = None) -> dict[str, Any]:
    output = later = None
    with repository_edit.transaction(write=False):
        view = read(ident, public_only=public_only)
        if request.baseVersion is not None and request.baseVersion != view["version"]:
            raise repository_edit.DocumentConflict("This tool changed. Read it before calling again.")
        if view["operation"] == "mcp":
            raise skill_store.SkillError("Call this tool from an authorized agent thread")
        if view["operation"] == "decision" and (public_only or not allow_decision):
            raise decision_tools.Failure("denied", "Only the local owner can use a decision budget.", 403)
        if view["operation"] != script_tools.OPERATION:
            _check_arguments(view["parameters"], request.arguments)
        if view["operation"] in ("model", "decision", script_tools.OPERATION):
            try:
                later = _load(ident)
            except KeyError:
                later = _ready(ident)
                if later is None:
                    raise
        elif doc := _builder_doc(ident):
            try:
                output = builder_templates.render(builder_library.definition(doc), request.arguments)
            except ValueError as exc:
                raise skill_store.SkillError(str(exc)) from None
        else:
            output = _compute(view["operation"], view["expression"], request.arguments)
    if later is not None:
        # 모델은 몇 분, 코드는 몇 초가 걸릴 수 있다 - 저장소를 잠근 채 기다리지 않는다
        if later["operation"] == "decision":
            output = decision_tools.run(decision_tools.Decision.model_validate(later["decision"]),
                                        request.arguments["input"], stop_requested=stop_requested)
        elif later["operation"] == script_tools.OPERATION:
            output = script_tools.call(later["expression"], request.arguments)
        else:
            output = _ask_model(later["model"], later["expression"], request.arguments, later.get("weightsDigest"))
    return {"id": ident, "version": view["version"], "output": output}


def attempt(request: ToolTry) -> dict[str, Any]:
    """저장하지 않은 정의를 한 번 돌려 본다."""
    if request.runExamples:
        if not request.decision or request.arguments:
            raise skill_store.SkillError("To run examples, supply a decision definition and empty arguments")
        return decision_tools.check_examples(request.decision)
    if request.operation == "mcp":
        raise skill_store.SkillError("Call this tool from an authorized agent thread")
    if request.operation == script_tools.OPERATION:
        return {"output": script_tools.call(request.expression, request.arguments)}
    _check_arguments(_parameters(request.operation, request.expression), request.arguments)
    if request.decision:
        return {"output": decision_tools.run(request.decision, request.arguments["input"])}
    if request.operation == "model":
        return {"output": _ask_model(request.model, request.expression, request.arguments, None)}
    return {"output": _compute(request.operation, request.expression, request.arguments)}


def _check_arguments(parameters: list[str], args: dict[str, Any]) -> None:
    if (set(args) != set(parameters) or not all(isinstance(v, str) for v in args.values())
            or sum(map(len, args.values())) > _MAX):
        raise skill_store.SkillError("Supply the declared string inputs, up to 65536 characters in total")


def _ask_model(ref: str, instructions: str, args: dict[str, Any], weights: str | None) -> str:
    if not args["input"].strip():
        raise skill_store.SkillError("Give the model some text")
    try:
        return model_tools.run(ref, instructions, args["input"], weights_digest=weights)
    except local_models.LocalModelError as exc:
        raise skill_store.SkillError(str(exc)) from None


def _compute(operation: str, expression: str, args: dict[str, Any]) -> str:
    # 입력값을 다시 템플릿으로 해석하지 않는다. 파일, 셸, 네트워크와 모델 호출은 없다.
    if operation == "template":
        if len(expression) + sum(len(args[k]) for k in _PARAM.findall(expression)) > _MAX:
            raise skill_store.SkillError("The tool output would be too large")
        return _PARAM.sub(lambda m: args[m[1]], expression)
    try:
        value = json.loads(args["json"])
        for piece in expression[1:].split("/"):
            key = piece.replace("~1", "/").replace("~0", "~")
            if isinstance(value, list) and re.fullmatch(r"0|[1-9][0-9]*", key):
                value = value[int(key)]
            elif isinstance(value, dict):
                value = value[key]
            else:
                raise ValueError
        output = json.dumps(value, ensure_ascii=False, allow_nan=False)
        output.encode("utf-8")
        return output
    except (ValueError, RecursionError, IndexError, KeyError):
        raise skill_store.SkillError("The JSON is invalid or the pointer does not resolve") from None
