"""특화 에이전트가 도는 계정을 옮긴다 — 같은 회사의 다른 계정이든 다른 회사의 CLI 든(D848).

이름 · 지시문 · 스킬 · 도구 · 권한은 그대로이고 도는 곳만 바뀐다. 도는 곳은 파일 둘에 나뉘어 있다 — 로스터 문서의 실행 칸(`engine` · `capabilities` · 강도)과
`config/engine-agents.json` 의 `base_agent`. 하나만 고치면 `chat_engine._base_of` 가 그 에이전트를 거절하므로, 둘을 함께 쓰는 곳은 여기 하나다.

- **모델.** 같은 CLI 면 모델과 강도를 지킨다. 다른 CLI 면 부른 쪽이 말한 모델이고, 말하지 않았으면 그 에이전트가 하는 일에 맞는 것이다(`Picker`).
- **못 옮기면 아무것도 쓰지 않는다.** 옮긴 뒤의 줄을 먼저 지어 본다(`chat_engine._build`). 읽기 전용을 지키지 못하는 CLI, 앱을 싣지 못하는 CLI, 다른 에이전트의 일을 받지
  못하는 하네스처럼 그 에이전트에게서 무엇이 넓어지거나 빠지는 자리는 거절하고 까닭을 말한다. 권한은 부른 쪽이 함께 말했을 때만 바뀐다.
- **계정을 스스로 고르지 않는다.** 어디로 옮길지는 늘 사람이 정한다.

엔진은 옮긴 에이전트의 옛 대화를 새 CLI 에서 잇는다(`runtime/docs/nabla/interface.md` 4.1).
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Callable, NamedTuple, Optional

from backend import (
    app_delivery,
    atomic_io,
    availability,
    chat_engine,
    chat_engine_apps,
    chat_harness_agents,
    optional_modules,
    repository_edit,
    roster,
)


class Move(NamedTuple):
    before: dict[str, Any]                      # 지금 로스터 문서
    after: dict[str, Any]
    setting: dict[str, Any]                     # `chat_engine.write_setting` 에 줄 칸
    model: Optional[str]                        # 옮긴 뒤의 모델과 강도(저장하는 말) — None 이면 그 CLI 의 기본
    effort: Optional[str]


class Picker:
    """그 계정에서 이 에이전트의 일을 맡을 모델과 강도. 고르는 모듈이나 순위가 없는 설치에서는 고르지 않는다(그 CLI 의 기본 모델이다).

    여럿을 한 번에 견줄 때 하나를 나눠 쓴다 — 순위 자료를 한 번만 읽고, 같은 CLI 의 계정들은 답도 나눈다."""

    def __init__(self) -> None:
        self._snapshot: Optional[dict[str, Any]] = None
        self._known: dict[tuple[str, str], tuple[Optional[str], Optional[str]]] = {}

    def __call__(self, item: chat_engine.EngineAgent, base_id: str, model_id: str) -> tuple[Optional[str], Optional[str]]:
        if not optional_modules.present("backend.selection"):
            return None, None
        key = (item.agent_id, model_id)
        if key not in self._known:
            from backend import agent_profiles

            if self._snapshot is None:
                self._snapshot = agent_profiles.snapshot_data(outcomes={})
            top = at_the_top((item.doc.get("engine") or {}).get("model_id"), item.summary["model"], item.summary["effort"])
            cell = optional_modules.lazy("backend.selection.building").stand_in(work_of(item), base_id, top=top, snapshot=self._snapshot)
            self._known[key] = (cell.model, cell.effort) if cell is not None else (None, None)
        return self._known[key]


def work_of(item: chat_engine.EngineAgent) -> list[str]:
    """이 에이전트가 하는 일 — 설명과 지시문의 줄들."""
    words = [item.doc.get("description"), *(chat_engine._soul_text(item.soul) or "").splitlines()]
    return [line for line in words if isinstance(line, str) and line.strip()]


def at_the_top(model_id: Any, model: Optional[str], effort: Optional[str]) -> bool:
    """그 모델의 가장 높은 강도 둘 가운데 하나로 도는가."""
    row = roster.model_row(model_id) or {}
    levels = (row.get("submodel_efforts") or {}).get(model) or row.get("efforts") or []
    return effort in ("xhigh", "max") and effort in levels[-2:]


def movable(item: chat_engine.EngineAgent) -> Optional[str]:
    """이 화면에서 계정을 옮길 수 없는 에이전트면 그 까닭."""
    from backend import chat_local_agents

    if item.assistant is not None or item.team is not None or roster.agent_class(item.doc) != roster.CUSTOM or item.doc.get("source") != roster.USER_SOURCE:
        return "Choose an agent you made"
    if roster.is_custom_spec(item.doc):
        return "Choose this agent's account in Studio"
    if chat_local_agents.on_local_model(item.doc):
        return "This agent runs on a local model. Make a new agent to use another provider"
    return None


def plan(item: chat_engine.EngineAgent, setting: dict[str, Any], base_id: Any, *, model: Any = None, effort: Any = None, access: Optional[dict[str, Any]] = None,
         pick: Optional[Picker] = None, rows: Optional[dict[str, dict[str, Any]]] = None) -> Move:
    """`item` 을 `base_id` 의 계정으로 옮긴 모습. 옮길 수 없으면 `EngineError` 이고, 쓰는 것은 `write` 다. `access` 는 함께 바꿀 권한 칸(`permissionCeiling` ·
    `runtimeModeCeiling`)이다."""
    if (why := movable(item)) is not None:
        raise chat_engine._invalid(why)
    doc = roster.get_agent(item.agent_id) or item.doc
    here = (doc.get("engine") or {}).get("model_id")
    ident, shape = chat_engine._cli_shape({"baseAgent": base_id})
    elsewhere = shape["engine"]["model_id"] != here
    if elsewhere and model is None:
        model, picked = (pick or Picker())(item, ident, shape["engine"]["model_id"])
        effort = effort or picked
    body = chat_harness_agents.prepare({"baseAgent": ident, "model": model, "effort": effort, **(access or {})})
    model, effort = body["model"], body["effort"]
    after = {**doc, "harness": dict(doc.get("harness") or {})}
    if elsewhere or model is not None:
        _, shape = chat_engine._cli_shape({"baseAgent": ident, "model": model})
        after |= {"engine": shape["engine"], "capabilities": shape["capabilities"]} if elsewhere else {"engine": {**_unpicked(doc["engine"]), "submodel": model}}
    if effort is not None:
        after["harness"]["effort"] = effort
    chat_engine._check_model_choice(after, model, effort)
    if (elsewhere or model is not None) and effort is None and not _takes_effort(after):
        after["harness"].pop("effort", None)
    if not after["harness"] and "harness" not in doc:
        del after["harness"]

    changed: dict[str, Any] = {"base_agent": ident}
    if access:
        changed["ceiling"], changed["runtime_mode_ceiling"] = chat_engine._resolve_ceiling_pair(body.get("permissionCeiling"), body.get("runtimeModeCeiling"))
    lined_up = {key: value for key, value in {**setting, **changed}.items() if value is not None and key != "base_agent_unbound"}
    row = chat_engine._build(after, lined_up, rows if rows is not None else model_rows())
    if row.structural is not None:
        raise chat_engine.EngineError(409, row.structural["code"], row.structural["message"])
    name = chat_harness_agents.provider_name(row.summary)
    if app_delivery.chat_key(row.summary) not in app_delivery.CHAT and chat_engine_apps.live_apps(item.agent_id, chat_engine_apps.access_of(row.ceiling)):
        raise chat_engine.EngineError(409, "unsupported_apps", f"{name} can't use this agent's apps in Chat yet. Turn the apps off first, or choose another provider")
    if setting.get("delegatable") is True and chat_harness_agents.only_person(row.summary) is not None:
        raise chat_engine.EngineError(409, "not_delegatable", f"{name} can't take work from other agents yet. Turn off Allow delegation first, or choose another provider")
    return Move(doc, after, changed, after["engine"].get("submodel"), after.get("harness", {}).get("effort"))


def model_rows() -> dict[str, dict[str, Any]]:
    return {row["id"]: row for row in roster.model_rows() if isinstance(row.get("id"), str)}


def _unpicked(engine: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in engine.items() if key not in ("submodel", "model_source")}


def _takes_effort(doc: dict[str, Any]) -> bool:
    """새 모델이 지금 적힌 강도를 받는가 — 받지 않으면 그 강도를 뺀다."""
    return chat_engine._runs_as(doc, roster.model_row(doc["engine"]["model_id"]), chat_engine._driver_of(doc), [])[1] is not None


def write(move: Move) -> Callable[[], None]:
    """로스터 문서와 설정 줄을 함께 쓴다. 뒤의 것을 쓰지 못하면 앞의 것도 되돌린다. 돌려주는 함수는 여럿을 함께 옮기는 쪽이 나중의 실패에 이것까지 되돌리는 데 쓴다.
    저장소 잠금(`repository_edit.transaction`) 안에서 부른다."""
    agent_id = move.before["id"]
    held: list[tuple[Path, Optional[bytes]]] = []
    for path in (roster.agent_path(agent_id), roster.state_path(agent_id), chat_engine.settings_path()):
        if path is not None:
            held.append((path, path.read_bytes() if path.is_file() else None))

    def undo() -> None:
        for path, raw in held:
            if raw is None:
                atomic_io.unlink(path, missing_ok=True)
            else:
                atomic_io.write_bytes(path, raw)
        availability.forget_checks()

    try:
        if move.after != move.before:
            roster.save_agent(move.after, base_version=repository_edit.version_of(move.before))
        chat_engine.write_setting(agent_id, **move.setting)
    except BaseException:
        undo()
        raise
    availability.forget_checks()            # 어느 CLI 의 로그인도 바뀌지 않았다 - 다시 묻느라 몇 초를 기다리지 않는다
    return undo
