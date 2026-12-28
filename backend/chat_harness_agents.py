"""계정 폴더가 없는 CLI 로 도는 특화 에이전트의 Chat 몫 — Antigravity(D847)와 Nabla 가 띄우는 하네스(DeepSeek, D880).

**Antigravity: 모델의 두 이름을 잇는 일과 그 CLI 가 지킬 수 있는 권한.** Nabla 의 목록과 저장된 에이전트는 이 CLI 의 모델을 **이름**으로 부른다(D814 — `Gemini 4 Neon (High)`). 채팅 엔진은 CLI 가 받는 **id 와 강도**로 부른다
(`gemini-4-neon` · `high`). 두 말을 잇는 곳은 여기 하나다. 만드는 쪽은 어느 말로 적어도 되고, 저장되는 것은 늘 강도를 뗀 이름과 강도 두 칸이다 — 팀 실행
(`executor/adapters/antigravity_cli.py`)이 같은 두 칸을 읽는다.

이 CLI 에는 읽기 전용 상한을 걸 수 없다(`chat_engine.read_only_refusal`). 새 에이전트에게 줄 수 있는 가장 좁은 권한은 고칠 때마다 사람에게 묻는 것이다(`held_access`).

**DeepSeek: 어느 등록이 그런 기반인가, 목록의 줄에 더할 칸(계약 4.1), 사람만 시작하는 까닭, 띄울 수 없는 도구.** 만드는 길과 저장하는 꼴은 다른 특화 에이전트와
같다(`chat_engine.save_new_agent`). 엔진에는 이 하네스의 드라이버가 없으므로 줄에 띄우는 명령(`harness_acp.launch`)을 함께 싣고, 엔진은 그 명령으로 이 에이전트만의
`nabla-<id>` instance 를 짓는다. 기본 에이전트의 `Use in Chat` 스위치와는 따로다.

- **시작할 수 없는 PC 는 까닭을 말한다**(`setup_refusal`). 하네스가 없거나, Node 가 낮거나, 키가 없으면 기본 에이전트와 같은 문장으로 거절한다. 첫 말을 보낸 뒤에
  실패하지 않게다. 고치면 저절로 풀리므로 에이전트의 잘못(`structural`)으로 적지 않는다.
- **사람만 시작한다**(`only_person`). 이 하네스의 턴은 사람의 API 키로 값을 치르고 하네스는 얼마가 들었는지 알리지 않는다. 다른 에이전트, 팀, 루틴, 맡긴 일이 그 돈을 쓰지
  못하게 한다. 비용 문(`spend_chat_engine`)도 같은 것을 턴마다 잰다.
- **읽기 전용은 정말 읽기 전용이다**(`EngineAgent.read_only`). 상한이 plan · research 면 띄우개의 플러그인(`harness_patches/dsh-access.mjs`)이 읽는 도구만 남긴다. 엔진의 승인
  모드에 기대지 않는다.
- **도구는 절대 경로로 넘긴다**(`resolved`). ACP 하네스는 PATH 를 찾지 않고, MCP 서버 하나가 뜨지 못하면 그 세션 전체를 열지 않는다. 띄울 프로그램이 없으면 세션을 열기 전에
  그 도구의 이름을 말한다.
"""
from __future__ import annotations

from typing import Any, NamedTuple, Optional

from backend import harness_acp, permissions, read_scope, roster, single


class Named(NamedTuple):
    """목록의 모델 하나 — 저장된 이름(강도를 뗀 것), 엔진의 id, 그 말에 든 강도, 그 모델이 받는 강도들."""
    name: str
    chat_id: str
    effort: Optional[str]
    offered: tuple[str, ...]


def _spellings(row: Optional[dict[str, Any]]) -> dict[str, Named]:
    """이 목록의 모델을 부르는 말 전부(소문자) → 그 모델. 저장된 이름과 id 가 먼저고, 화면이 보이는 지금 이름은 그다음이다 — 한 이름을 둘이 쓰면 먼저 있던 모델이다(D814).
    은퇴한 모델과 id 를 모르는 이름은 엔진에 말할 수 없어 뺀다."""
    row = row or {}
    ids, labels, retired = (row.get(key) or {} for key in ("submodel_ids", "submodel_labels", "retire_after"))
    lines: list[tuple[str, str, str, str, Optional[str]]] = []
    offered: dict[str, list[str]] = {}
    for full in row.get("submodels") or []:
        ident = ids.get(full)
        if not ident or full in retired:
            continue
        name, effort = single.split_effort_suffix(full)
        if effort and ident.endswith(f"-{effort}"):
            lines.append((full, ident, name, ident.removesuffix(f"-{effort}"), effort))
            offered.setdefault(name, []).append(effort)
        else:
            lines.append((full, ident, full, ident, None))
    out: dict[str, Named] = {}

    def says(spelling: str, name: str, chat_id: str, effort: Optional[str]) -> None:
        out.setdefault(spelling.casefold(), Named(name, chat_id, effort, tuple(offered.get(name, ()))))

    for full, ident, name, chat_id, effort in lines:
        says(full, name, chat_id, effort)
        says(ident, name, chat_id, effort)
        says(name, name, chat_id, None)
        says(chat_id, name, chat_id, None)
    for full, _, name, chat_id, effort in lines:
        if label := labels.get(full):
            says(label, name, chat_id, effort)
            says(single.split_effort_suffix(label)[0], name, chat_id, None)
    return out


def find(row: Optional[dict[str, Any]], model: Any) -> Optional[Named]:
    """어느 말로 적었든 목록의 그 모델 — 없으면 None."""
    return _spellings(row).get(model.strip().casefold()) if isinstance(model, str) else None


def chat_choice(doc: dict[str, Any], row: Optional[dict[str, Any]], notes: list[str]) -> tuple[Optional[str], Optional[str]]:
    """이 에이전트가 Chat 에서 도는 (모델 id, 강도). 모델을 고르지 않았으면 둘 다 None 이고 Chat 이 고른 모델로 돈다. 목록에서 사라진 모델도 그렇게 돌되 화면 설명에
    적는다 — 조용히 버리지 않는다. 이름에 든 강도가 따로 적힌 강도를 이긴다(팀 실행과 같다)."""
    engine = doc.get("engine") if isinstance(doc.get("engine"), dict) else {}
    model = engine.get("submodel")
    if not isinstance(model, str) or not model.strip() or engine.get("model_source") == "cli":
        return None, None
    found = find(row, model)
    if found is None:
        notes.append(f"'{model.strip()[:60]}' is not in this base's model list any more, so the agent runs on the model picked in Chat.")
        return None, None
    harness = doc.get("harness") if isinstance(doc.get("harness"), dict) else {}
    effort = found.effort or harness.get("effort") or None
    if effort is not None and effort not in found.offered:
        notes.append(f"The effort '{str(effort)[:40]}' is not one of this model's effort levels, so chat uses the model's default effort.")
        effort = None
    return found.chat_id, effort


# ── 만들기 ────────────────────────────────────────────────────────────────────
def _on_harness(base_id: Any) -> Optional[dict[str, Any]]:
    """이런 CLI 로 도는 기반 등록이면 그 문서, 아니면 None."""
    from backend import chat_engine

    base = roster.get_agent(base_id) if isinstance(base_id, str) else None
    return base if chat_engine._vendor_of(base) in chat_engine.HARNESS_BASE_DRIVERS else None


def _row_of(base: dict[str, Any]) -> Optional[dict[str, Any]]:
    return roster.model_row((base.get("engine") or {}).get("model_id"))


def prepare(body: dict[str, Any]) -> dict[str, Any]:
    """만들기 본문의 모델과 강도를 저장하는 말로 바꾼다. 목록에 없는 모델은 그대로 두어 `chat_engine._check_model_choice` 가 거절하게 한다. 접근을 "묻고 고친다"로만
    말했으면(`runtimeModeCeiling` 하나) 편집 상한을 함께 적는다 — 다른 기반에서 그 말은 읽기 전용이지만 이 CLI 는 그것을 지키지 못한다. 목록의 `agent-default` 는
    어느 기반에서든 모델을 고르지 않았다는 말이다. Nabla 가 띄우는 하네스(DeepSeek)의 모델 이름은 `listed_model` 이 옮긴다."""
    from backend import chat_engine, default_model

    if body.get("model") == default_model.AGENT_DEFAULT:
        body = {**body, "model": None}
    base = _on_harness(body.get("baseAgent"))
    if base is None:
        chosen = roster.get_agent(body["baseAgent"]) if isinstance(body.get("baseAgent"), str) else None
        return {**body, "model": listed_model(chosen, body.get("model"))} if harness_of(chosen) is not None else body
    out = dict(body)
    if out.get("permissionCeiling") is None and out.get("runtimeModeCeiling") == chat_engine.CEILING_MODES["research"]:
        out["permissionCeiling"] = "edits"
    if (found := find(_row_of(base), out.get("model"))) is not None:
        out["model"] = found.name
        if out.get("effort") is None and found.effort:
            out["effort"] = found.effort
    return out


def held_access(base_id: str, ceiling: str) -> dict[str, str]:
    """그 기반이 지킬 수 있는 만큼의 권한 칸 — 읽기 전용을 지키지 못하는 기반에서는 고칠 때마다 사람에게 묻는다."""
    from backend import chat_engine

    if ceiling in permissions.READ_ONLY and _on_harness(base_id) is not None:
        return {"permissionCeiling": "edits", "runtimeModeCeiling": chat_engine.CEILING_MODES[ceiling]}
    return {"permissionCeiling": ceiling}


def said_in_chat(setup: dict[str, Any], bases: dict[str, str]) -> dict[str, Any]:
    """고른 모델(`selection.building.advise` 의 답)을 카드가 쓰는 말로 — 엔진의 id 와 강도다."""
    rows = {vendor: _row_of(base) for ident, vendor in bases.items() if (base := _on_harness(ident)) is not None}

    def said(pick: dict[str, Any]) -> dict[str, Any]:
        found = find(rows.get(pick["provider"]), pick["model"])
        effort = found and (pick.get("effort") or found.effort)
        return pick if found is None else {**pick, "model": found.chat_id, **({"effort": effort} if effort else {})}

    return {**setup, "picks": [said(pick) for pick in setup["picks"]]} if rows else setup


DRIVER = harness_acp.DRIVER


# ── DeepSeek: 어느 기반인가 ─────────────────────────────────────────────────────────────
def harness_of(base: Any) -> Optional[harness_acp.AcpHarness]:
    """기반 등록 → 그 위에 에이전트를 지을 수 있는 하네스. 기본 에이전트가 아니거나 지침을 받지 못하는 하네스면 None 이다."""
    from backend import chat_engines

    harness = harness_acp.get(chat_engines.engine_driver(base)["harness"])
    return harness if harness is not None and harness.agent_env else None


def driver_of(base: Any) -> Optional[str]:
    return DRIVER if harness_of(base) is not None else None


def of_row(summary: dict[str, Any]) -> Optional[harness_acp.AcpHarness]:
    """목록의 줄 → 그것을 띄우는 하네스. 엔진에 제 드라이버가 있는 기반이면 None 이다."""
    return harness_acp.get(summary.get("harness"))


def provider_name(summary: dict[str, Any]) -> str:
    """그 줄이 도는 곳의 이름. 이 드라이버 하나를 여러 하네스가 나눠 쓰므로 드라이버의 이름(`ACP Registry`)은 사람에게 아무것도 말하지 않는다."""
    from backend import chat_engine

    harness = of_row(summary)
    return harness.name if harness is not None else chat_engine.basic_name(summary["baseDriver"])


# ── 목록의 줄 ────────────────────────────────────────────────────────────────
def fields(harness: harness_acp.AcpHarness, row: Optional[dict[str, Any]], model: Optional[str]) -> dict[str, Any]:
    """줄에 더하는 두 칸(4.8 의 `harness` 줄과 같은 말이다)과 모델을 사람에게 부르는 이름. 키는 없다(띄우개가 시작하는 순간에 읽는다). 이름을 목록에서 주는 까닭은 하네스가
    모델을 `deepseek-official/deepseek-v4-pro` 처럼 부르고, 엔진은 첫 세션을 열기 전에 그 이름을 모르기 때문이다."""
    label = _labels(row).get(model)
    return {"harness": harness.id, "launch": harness_acp.launch(harness), "modelLabel": label[:60] if isinstance(label, str) and label else None}


def _labels(row: Optional[dict[str, Any]]) -> dict[Any, Any]:
    return (row or {}).get("submodel_labels") or {}


def listed_model(base: Any, model: Any) -> Any:
    """사람과 에이전트가 부르는 말(`deepseek-v4-pro` · `DeepSeek V4 Pro`) → 저장하는 이름(`deepseek-official/deepseek-v4-pro`). 목록에 없는 말은 그대로 두어 만들기가 거절하게 한다."""
    if not isinstance(model, str):
        return model
    row = roster.model_row((base.get("engine") or {}).get("model_id")) or {}
    wanted, labels = model.strip().casefold(), _labels(row)
    return next((name for name in row.get("submodels") or [] if wanted in (name.casefold(), name.rpartition("/")[2].casefold(), str(labels.get(name)).casefold())), model)


def for_person(summary: dict[str, Any]) -> dict[str, Any]:
    """화면에 주는 줄 - 띄우는 명령에는 이 PC 의 경로가 들었고 화면은 그것을 쓰지 않는다."""
    return {key: value for key, value in summary.items() if key != "launch"}


def setup_refusal(base: dict[str, Any]) -> Optional[dict[str, str]]:
    """이 PC 에서 그 하네스를 지금 시작할 수 없는 까닭 - 기본 에이전트의 것과 같은 판정이고, 목록 하나를 짓는 동안 한 번만 묻는다."""
    from backend import chat_engines

    return read_scope.once(("chat_harness_agents.setup_refusal", base["id"]), lambda: chat_engines.setup_refusal(base))


def reads_only(ceiling: Optional[str]) -> bool:
    return ceiling in permissions.READ_ONLY


# ── 사람만 시작한다 ───────────────────────────────────────────────────────────
def on_your_key(harness: Optional[harness_acp.AcpHarness]) -> bool:
    """그 하네스의 턴이 사람의 API 키로 값을 치르는가."""
    return harness is not None and harness.key is not None


def only_person(summary: dict[str, Any]) -> Optional[dict[str, str]]:
    """Nabla 와 다른 에이전트가 시작하지 못하는 편이면 그 까닭 - 기본 DeepSeek 에이전트(`chat_engine.basic_target`)와 같은 말이다."""
    from backend import chat_engine, chat_engines

    return chat_engine._refusal("unsupported_base", chat_engines.CHAT_ONLY_WHY) if on_your_key(of_row(summary)) else None


def no_delegation(name: str, harness: harness_acp.AcpHarness) -> str:
    """다른 에이전트의 일을 받게 켜려 할 때의 거절."""
    return f"Other agents can't hand work to {name} yet. It runs on your {harness.key_name}"


# ── 도구 ─────────────────────────────────────────────────────────────────────
def resolved(spec: dict[str, Any]) -> Optional[dict[str, Any]]:
    """MCP 서버를 띄울 명령을 절대 경로로 바꾼 사본 - 띄울 수 없으면 None(`harness_acp.startable`)."""
    argv = harness_acp.startable(spec["command"], spec["args"])
    return None if argv is None else {**spec, "command": argv[0], "args": argv[1:]}


def missing_tool(item: Any) -> Optional[dict[str, str]]:
    """이 PC 가 띄울 수 없는 도구가 있으면 그 이름과 프로그램을 말하는 거절. 다른 기반은 제 CLI 가 도구마다 따로 다루므로 묻지 않는다."""
    from backend import chat_engine

    if of_row(item.summary) is None:
        return None
    for name, spec in item.mcp_servers.items():
        if resolved(spec) is None:
            return chat_engine._refusal("unsupported_fields", harness_acp.needs_program(_title(name), spec["command"]))
    return None


def _title(server: str) -> str:
    """도구 서버를 사람에게 부르는 이름 - `registry/mcp.json` 에 적힌 것이다. Studio 도구는 Nabla 의 python 으로 떠서 여기 오지 않는다."""
    from backend import chat_engine

    return str((chat_engine._registry_mcp_map().get(server) or {}).get("name") or server)[:40]
