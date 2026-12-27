"""로컬 모델로 도는 특화 에이전트의 Chat 몫 — 목록의 줄(계약 4.1) · 함수로 실을 Studio 도구(4.2) · 만들기.

로스터의 커스텀 API 편 가운데 모델 행이 이 PC 의 루프백 서버를 가리키는 편이 여기 온다. **그 서버가 이 PC 에 있다는 뜻이지 모델이 이 PC 에서 돈다는 뜻이 아니다** —
Labs 의 모델은 사람이 더한 다른 컴퓨터에서도 돈다(D811). 보내는 글이 이 PC 를 떠나는가는 `local_models.runs_here` 가 답한다. 엔진은 이런 편을 Local Models 드라이버(`localModel`)로 돌린다 —
팀 실행(`executor/adapters/openai_compat.py`)과 같은 서버의 같은 모델을 부르는 HTTP 한 길이다. 개인 하네스의 설정 · 훅 · MCP 를 읽지 않으므로 걷어 낼
하네스가 없다(불변식 7 — 손으로 `isolated` 를 적은 편은 그대로 거절한다).

- **모델.** Labs 의 모델은 판 번호 없는 endpoint id(`ep_<id>`)로 묶는다. Labs 가 엔진 · 문맥을 바꿔 새 판을 내도 같은 모델이고, 엔진이 턴마다 지금 판을
  찾는다. 그 밖의 서버는 모델 이름 그대로다. 엔진은 줄의 `serverUrl` 한 곳에만 묻고 모델이 거기 없으면 턴을 시작하지 않는다 — 다른 서버나 다른 모델로
  넘어가지 않는다.
- **싣지 못하는 칸은 거절한다.** MCP 서버 · 앱 · 번들 · raw · 폴백 모델이 있는 편을 그것 없이 돌리지 않는다(`chat_engine._unsupported` 와 같은 원칙).
- **읽기 전용 상한.** plan · research 는 쓰는 도구 셋(`WRITE_TOOLS`)을 뺀다. 이 드라이버는 주지 않은 도구의 호출을 돌리지 않는다.
- **만들기.** `POST /api/engine/agents` 의 `localModel` 하나로 모델 행(`registry/models.json`)과 커스텀 편을 함께 쓴다. 둘은 같은 id 를 쓰고 편을 지우면 행도
  간다(`forget_row`). 이름 · 설명 · 지시문을 보내지 않으면 Labs 가 그 모델에 적은 것이다.
- **모델 바꾸기.** `PUT /api/engine/agents/{id}` 의 `localModel` 하나로 편은 그대로 두고 모델만 바꾼다(`change_model`). 다시 학습한 모델은 Labs 에서 새 끝점이라
  이 길이 없으면 스킬 · 도구 · 지시문을 붙인 편을 처음부터 다시 만들어야 한다.
"""
from __future__ import annotations

from typing import Any, Optional

from backend import local_models, permissions, repository_edit, roster, storage
from backend.executor.adapters.isolation import ISOLATED

#: 엔진의 Local Models 드라이버. 팀 리더가 될 수 있는 기반(`chat_engine.OVERLAY_BASE_DRIVERS`)에는 없다 — 이 드라이버에는 멤버에게 일을 넘길 도구가 없다
DRIVER = "localModel"
#: 그 드라이버의 쓰는 도구(포크 `LocalModelAdapterV2.ts` 의 `WORKSPACE_WRITE_TOOLS`)
WRITE_TOOLS = ("write_file", "edit_file", "run_command")
_TEXT_INPUT = {"input": "The text to give the model.", "json": "The JSON text to read."}


# ── 목록의 줄 ────────────────────────────────────────────────────────────────
def runs_on(doc: dict[str, Any], row: Any) -> bool:
    """이 편이 로컬 모델로 도는가 — 커스텀 API 편이고 그 모델 행(`row`)이 이 PC 의 서버를 가리킬 때다."""
    api = row.get("api") if isinstance(row, dict) else None
    return (doc.get("runtime") == "openai_compat" and doc.get("schema") != roster.SPEC_VERSION and isinstance(api, dict)
            and api.get("format") == "openai_compat" and local_models.is_loopback_url(api.get("base_url") or ""))


def _row_of(doc: dict[str, Any], rows: dict[str, dict[str, Any]]) -> Optional[dict[str, Any]]:
    """이 편의 모델 행 — 로컬 모델로 도는 편일 때만(`runs_on`)."""
    engine = doc.get("engine") if isinstance(doc.get("engine"), dict) else {}
    model_id = engine.get("model_id")
    row = rows.get(model_id) if isinstance(model_id, str) else None
    return row if runs_on(doc, row) else None


def on_local_model(doc: dict[str, Any]) -> bool:
    """`runs_on` 을 파일에서 읽은 모델 행으로 잰다 — 이런 편은 붙인 Studio 도구만 함수로 받고, MCP 서버와 빌더가 지은 툴은 싣지 못한다(`build`)."""
    return runs_on(doc, roster.model_row((doc.get("engine") or {}).get("model_id")))


def model_name(row: dict[str, Any]) -> Optional[str]:
    """이 모델이 무엇인지 말하는 이름 — Labs 의 모델은 그것이 온 곳(`base_model`)이고 그 밖의 서버는 모델 이름 그대로다. 화면이 이것으로 모델의 로고를 고른다(D810)."""
    return row["api"].get("base_model") or row["api"].get("model")


def build(doc: dict[str, Any], setting: dict[str, Any], rows: dict[str, dict[str, Any]]) -> Any:
    """로컬 모델로 도는 편이면 그 줄(`chat_engine.EngineAgent`), 아니면 None(`chat_engine._build` 가 이어서 짓는다). 목록을 읽을 때마다 불리므로 모델
    서버에 묻지 않는다 — 지금 켜져 있는가는 엔진이 안다."""
    row = _row_of(doc, rows)
    if row is None:
        return None
    from backend import builder_templates, chat_engine

    api, harness = row["api"], doc.get("harness") if isinstance(doc.get("harness"), dict) else {}
    server = str(api["base_url"]).strip().rstrip("/")
    endpoint = local_models.labs_endpoint_of(server)
    name = (doc.get("engine") or {}).get("submodel") or api.get("model")
    listed = endpoint is None and local_models.is_labs_endpoint_url(server)          # 목록 주소만 적힌 행은 어느 모델인지 말하지 않는다
    model = endpoint or (name if isinstance(name, str) and not listed and chat_engine._SLUG_RE.fullmatch(name) else None)
    if endpoint is not None:
        server = f"{local_models.normalize_labs_root(server)}/published/v1/endpoints"

    fields, _ = chat_engine._unsupported(doc, "claude")          # 끈 동적 워크플로는 이 드라이버에 없는 기능이라 뺄 도구가 없다
    if (harness.get("mcp") or doc.get("studioToolIds")) and "MCP servers" not in fields:
        fields.insert(0, "MCP servers")
    structural = None
    if doc.get("harness_mode") == ISOLATED:
        structural = chat_engine._refusal("isolated_harness", "This agent is set to run isolated, and Nabla never turns isolation off.")
    elif api.get("api_key_env"):
        structural = chat_engine._refusal("unsupported_base", "This agent's model server asks for a key, and Chat can't send one to it yet.")
    elif fields:
        structural = _unsupported(fields)
    elif model is None:
        structural = chat_engine._refusal("model_unavailable", "Chat can't find this agent's model by its name. Choose the model again in Agent Hub.")

    notes: list[str] = []
    ceiling = chat_engine._ceiling_of(doc, setting)
    enabled = setting.get("enabled") is True
    refusal = structural
    if refusal is None and doc.get("enabled") is False:
        refusal = chat_engine._refusal("disabled", "This agent is turned off in Agent Hub.")
    if refusal is None and not enabled:
        refusal = chat_engine._refusal("disabled", "Turn on Use in chat for this agent in Agent Hub to use it in chat.")
    aid = str(doc["id"])
    summary = {
        "agentId": aid, "instanceId": chat_engine.instance_id(aid), "name": chat_engine._text(doc.get("name"), 120) or aid,
        "description": chat_engine._text(doc.get("description"), 300),
        **{key: doc[key] for key in builder_templates.PROFILE_KEYS if isinstance(doc.get(key), str)},
        "accentColor": None, "baseDriver": DRIVER, "homePath": None, "serverUrl": server,
        "model": model, "modelLabel": chat_engine._text(row.get("name"), 60) or None, "allowedModels": [model] if model else [],
        "effort": chat_engine._effort_of(doc, row, name, notes),
        "runtimeModeCeiling": chat_engine._runtime_mode_ceiling_of(ceiling, setting),
        "memoryReadOnly": chat_engine._memory_read_only(ceiling),
        "delegatable": setting.get("delegatable") is True, "enabled": enabled, "builtIn": False, "revision": 0, "refusal": refusal,
    }
    soul = harness.get("soul") if isinstance(harness.get("soul"), str) and harness.get("soul") else None
    return chat_engine.EngineAgent(
        doc=doc, summary=summary, ceiling=ceiling, soul=soul, structural=structural, notes=notes, tools=[],
        skills=[s for s in (harness.get("skills") or []) if isinstance(s, str)][:chat_engine.MAX_SKILLS],
        disallowed=list(WRITE_TOOLS) if ceiling in permissions.READ_ONLY else [])


def _unsupported(fields: list[str]) -> dict[str, str]:
    from backend import chat_engine

    return chat_engine._refusal("unsupported_fields", "Chat cannot use this agent's " + ", ".join(fields)
                                                      + " yet, and Nabla does not run an agent without them.")


def attach(item: Any) -> None:
    """이은 앱과 붙인 Studio 도구를 정한다(`chat_engine.engine_agents` 가 앱을 찾은 뒤에 부른다). 앱은 이 드라이버가 싣지 못해 거절하고, 도구는 하나씩
    함수로 싣는다 — 작은 모델은 도구를 찾아 읽고 부르는 두 걸음(`nabla_tools_read` · `nabla_tools_call`)을 잘 해내지 못한다."""
    from backend import script_tools, studio_tools

    if item.apps:
        item.apps = []
        if item.structural is None:
            item.structural = item.summary["refusal"] = _unsupported(["connected apps"])
    item.tools = [{"id": row["id"], "name": row["name"], "description": f"{row['name']}: {row['description']}",
                   "parameters": script_tools.schema(row["inputs"]) if row["operation"] == script_tools.OPERATION else
                   {"type": "object", "additionalProperties": False, "required": row["parameters"],
                    "properties": {key: {"type": "string", **({"description": _TEXT_INPUT[key]} if key in _TEXT_INPUT else {})}
                                   for key in row["parameters"]}}}
                  for row in studio_tools.for_agent(item.agent_id) if row["operation"] != "mcp"]


def model_refusal(item: Any, model: Optional[str]) -> Optional[dict[str, str]]:
    """고른 이름이 이 편의 모델이 아니면 그 거절. 엔진은 Labs 모델을 판이 붙은 이름(`labs:ep_<id>@r3`)으로 부르고 이 줄은 판 없이 적는다."""
    from backend import chat_engine

    bound = item.summary["model"]
    if bound is None or model == bound or (isinstance(model, str) and local_models.endpoint_id_of(model) == bound):
        return None
    return chat_engine._refusal("model_not_allowed", f"{item.summary['name']} runs only on {item.summary['modelLabel'] or bound}.")


def missing_model(item: Any) -> Optional[dict[str, str]]:
    """세션을 열 때(4.2) 그 Labs 모델이 고른 때의 가중치 그대로 있는지 묻는다 - 아니면 그 거절. 엔진은 endpoint 로만 찾으므로 바뀐 가중치를 알지 못한다."""
    if item.summary["baseDriver"] != DRIVER:
        return None
    from backend import chat_engine

    api = (roster.model_row(item.doc["engine"]["model_id"]) or {}).get("api") or {}
    endpoint = local_models.labs_endpoint_of(api.get("base_url") or "")
    if endpoint is None or not api.get("weights_digest"):
        return None
    try:
        local_models.find_model(f"labs:{endpoint}", weights_digest=api["weights_digest"], labs_url=api["base_url"])
    except local_models.LocalModelError as exc:
        return chat_engine._refusal("model_unavailable", str(exc))
    return None


# ── 만들기와 바꾸기 ──────────────────────────────────────────────────────────────
def find(ref: Any) -> dict[str, Any]:
    """에이전트로 돌 모델을 지금 그 서버에 물어 찾는다. 서버에 묻는 일이라 부르는 쪽이 저장소 잠금을 잡기 전에 한다."""
    from backend import chat_engine

    try:
        found = local_models.find_model(ref if isinstance(ref, str) else "")
    except local_models.LocalModelError as exc:
        raise chat_engine._invalid(str(exc)) from None
    if found.get("runs_elsewhere"):
        raise chat_engine._invalid("This model runs on Ollama's servers, not on this computer. Choose another one.")
    if not found["agent_capable"]:
        raise chat_engine._invalid("This model can't work as an agent. Use it as a tool instead.")
    return found


def prepare(body: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    """`POST /api/engine/agents` 의 `localModel` — (이름 · 설명 · 지시문을 채운 본문, 저장할 모델 행의 재료)."""
    from backend import chat_engine

    if any(body.get(key) for key in ("baseAgent", "model", "mcp", "studioTools", "studioToolIds")):
        raise chat_engine._invalid("An agent on a local model takes no baseAgent, model or MCP servers")
    found = find(body["localModel"])
    if body.get("effort") is not None and body["effort"] not in found["efforts"]:
        raise chat_engine._invalid("effort is not one of that model's effort levels")
    title = found.get("display_name") or found["id"]
    return {"name": title[:80], "description": (found.get("summary") or "")[:300], "instructions": found.get("instructions") or "", **body}, found


def model_row(found: dict[str, Any], agent_id: str) -> dict[str, Any]:
    """그 에이전트의 모델 행 — 팀 실행이 주소와 모델 이름을 여기서 읽는다."""
    pinned = {key: found[key] for key in ("weights_digest", "base_model") if found.get(key)}
    server = local_models.SERVER_LABELS[found["server_kind"]]
    return {
        "id": agent_id, "name": found.get("display_name") or found["id"], "interface": "api", "provider": "external", "tier": "mid",
        "agentic": False, "supports_session": False, "submodels": [found["id"]], "capabilities": found["capabilities"],
        "api": {"format": "openai_compat", "base_url": found.get("serve_base_url") or found["base_url"], "api_key_env": None, "model": found["id"], **pinned},
        **({"efforts": found["efforts"]} if found["efforts"] else {}),
        "pricing": {"input_per_mtok": 0, "output_per_mtok": 0, "currency": "USD"},
        "notes": f"Runs in {server}." if found["server_kind"] == "labs" else f"Runs on this computer with {server}.",
    }


def definition(row: dict[str, Any]) -> dict[str, Any]:
    """그 행으로 도는 편의 실행 칸(`roster.from_model_entry` 가 API 행에 적는 것과 같다)."""
    return {"runtime": "openai_compat", "engine": {"model_id": row["id"], "model": row["api"]["model"]}, "auth": {},
            "capabilities": {"agentic": False, "supports_session": False, "workspace": "none", "permission": "unenforced"}}


def change_model(item: Any, found: dict[str, Any]) -> None:
    """이 편의 모델을 바꾼다. 편과 같은 id 의 모델 행을 새 모델로 쓰고 편이 그 행을 가리키게 한다 — 이름 · 지시문 · 스킬 · 도구 · 권한은 그대로다. 새 모델이
    받지 못하는 effort 는 뺀다. 편을 쓰지 못하면 행도 앞의 것으로 돌린다. 저장소 잠금 안에서 부른다."""
    from backend import availability, chat_engine

    if item.summary["baseDriver"] != DRIVER:
        raise chat_engine._invalid("This agent doesn't run on a local model")
    aid, doc = item.agent_id, roster.get_agent(item.agent_id)
    before, row = next((r for r in storage.read_model_rows() if r.get("id") == aid), None), model_row(found, aid)
    if before is not None and (doc["engine"].get("model_id") != aid or _row_users(aid) - {aid}):
        raise chat_engine.EngineError(409, "conflict", "Something else also uses this agent's model", "Make a new agent on the new model")
    harness = {key: value for key, value in (doc.get("harness") or {}).items() if key != "effort" or value in found["efforts"]}
    storage.save_model(row)
    try:
        roster.save_agent({**doc, "engine": definition(row)["engine"], "harness": harness}, base_version=repository_edit.version_of(doc))
    except BaseException:
        storage.save_model(before) if before is not None else storage.delete_model(aid)
        raise
    availability.forget_checks()


def _row_users(model_id: str) -> set[str]:
    """이 모델 행으로 도는 편의 id."""
    return {str(doc.get("id")) for doc in roster.list_agents() if isinstance(doc.get("engine"), dict) and doc["engine"].get("model_id") == model_id}


def forget_row(agent_id: str, doc: dict[str, Any]) -> None:
    """지운 편만 쓰던 로컬 모델의 행을 걷는다 — 남으면 같은 모델을 다시 잇는 화면이 이미 쓰는 모델로 읽는다."""
    row = roster.model_row(agent_id)
    engine = doc.get("engine") if isinstance(doc.get("engine"), dict) else {}
    api = row.get("api") if isinstance(row, dict) else None
    if (engine.get("model_id") != agent_id or not isinstance(api, dict) or row.get("source") != storage.USER_SOURCE
            or api.get("api_key_env") or not local_models.is_loopback_url(api.get("base_url") or "") or _row_users(agent_id)):
        return
    storage.delete_model(agent_id)
