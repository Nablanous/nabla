"""`MCP & plugins` 의 스위치(D693) — 서버 · 플러그인 한 줄을 그 CLI 자기 설정에서 켜고 끈다.

스위치는 Nabla 실행에만 거는 거름이 아니다. 그 CLI 의 설정을 바꾸므로 이 PC 의 그 CLI 전체(사람이 터미널에서 띄우는 것까지)가 바뀐다.

## 가족 모듈의 계약(읽기 계약 `__init__` 에 더한다)

- `SET_MCP` · `SET_PLUGIN` — 그 종류의 스위치가 무엇을 바꾸는지의 `Method`(경로 없는 상수 - 감사에도 그대로 싣는다). 길이 없으면 None 이고,
  그 까닭은 모듈의 `NO_SWITCH` 한 줄이다.
- `set_mcp(ctx, server, enabled)` · `set_plugin(ctx, plugin, enabled)` — 방금 다시 읽은 줄 하나를 받아 바꾼다. 파일을 고쳤으면 `write.Edited`
  (확인이 실패하면 되돌린다), 명령을 돌렸으면 None.
- `refuse_mcp(ctx, server)` · `refuse_plugin(ctx, plugin)`(있으면) — 길이 있는 가족에서도 그 줄만 못 바꾸는 까닭(플러그인이 낸 서버,
  다른 도구에서 들여온 서버 …). 목록의 `toggle` 과 쓰기 직전의 거절이 같은 함수를 부른다.

## 쓰기의 순서(`set_enabled`)

에이전트 → 읽을 수 있는 하네스인지 → 그 종류에 길이 있는지 → (CLI 마다 하나씩 - `_tool_lock`) 캐시 없이 다시 읽어 이름이 지금 목록에 정확히 하나
있는지(없는 이름은 받지 않는다 - `agy mcp disable <모르는 이름>` 은 0 으로 끝나며 빈 항목을 만든다) → 이미 그 상태면 아무것도 하지 않는다 →
줄의 거절 → 바꾸기 → 캐시를 버리고 다시 읽어 결과(`_outcome`)를 가른다 → 감사 한 줄(id · 종류 · 이름 · 켜짐 · 길의 라벨 · 결과, 값 · 경로 없음).

결과는 셋이다. 다시 읽은 줄이 청한 상태면 `changed`. 읽혔는데 앞 상태 그대로면 `no_effect` - 파일 편집을 되돌리고 409
`The change did not take effect` 다. 그 구역을 읽지 못했거나 그 줄이 사라졌으면 `unverified` - 바꾼 것은 남기고(되돌릴 근거가 없다) 200 에
`note` 한 줄을 싣는다.
"""
from __future__ import annotations

import logging
import threading
from dataclasses import dataclass
from types import ModuleType
from typing import Any, Callable, Optional

from backend.harness_inventory import write
from backend.harness_inventory.context import Ctx, InventoryError
from backend.harness_inventory.model import Listing, Method
from backend.harness_inventory.write import SwitchError

log = logging.getLogger(__name__)

UNKNOWN_STATE = "Nabla can't tell whether this plugin is on, so it has no switch here"
NO_EFFECT = "The change did not take effect"
_WAIT = 60.0


@dataclass(frozen=True)
class Kind:
    """스위치의 두 종류 - 목록 칸 · 모듈의 이름 · 줄의 켜짐 판정을 한 표에 둔다."""

    key: str                                  # 인벤토리 칸 이름(`mcp` · `plugins`)
    noun: str                                 # 화면 · 감사의 낱말
    called: str                               # 라우트의 마지막 칸이 그 줄의 무엇인가(`named` · `with the id`)
    method: str                               # 모듈의 길 선언
    setter: str
    refuse: str
    on: Callable[[Any], Optional[bool]]       # 수집기 줄(Server · Plugin)의 켜짐, 모르면 None
    on_json: Callable[[dict], Optional[bool]]  # 인벤토리 JSON 줄의 켜짐
    ident: Callable[[Any], str]               # 수집기 줄의 주소 - 라우트의 마지막 칸
    ident_json: Callable[[dict], Optional[str]]


KINDS = {
    "mcp": Kind("mcp", "server", "named", "SET_MCP", "set_mcp", "refuse_mcp",
                lambda s: s.status != "disabled", lambda row: row.get("status") != "disabled",
                lambda s: s.name, lambda row: row.get("name")),
    "plugins": Kind("plugins", "plugin", "with the id", "SET_PLUGIN", "set_plugin", "refuse_plugin",
                    lambda p: p.enabled, lambda row: row.get("enabled"),
                    lambda p: p.ident, lambda row: row.get("id")),
}

#: 라우트의 한 칸이 될 수 없는 주소 - `/` 는 칸을 가르고 `.` · `..` 는 브라우저가 주소에서 접는다
_NOT_A_SEGMENT = "This name can't be part of a web address, so Nabla has no switch for it"


def plugin_refusal(source: Optional[str]) -> Optional[str]:
    """수집기가 `plugin <이름>` 으로 적은 출처면 그 플러그인 스위치를 가리키는 까닭. 플러그인 서버는 플러그인과 같이 켜지고 꺼진다."""
    if not source or not source.startswith("plugin"):
        return None
    name = source[len("plugin "):].strip() if source.startswith("plugin ") else ""
    return f"Turn the {name} plugin off under Plugins" if name else "Turn its plugin off under Plugins"


def _no_switch(mod: ModuleType) -> str:
    return getattr(mod, "NO_SWITCH", None) or f"{mod.NAME} has no supported way to switch this for all of its sessions"


def _label(decl: Any, ctx: Ctx) -> str:
    return decl.label if isinstance(decl, Method) else decl(ctx).label


def refusal(mod: ModuleType, ctx: Ctx, kind: Kind, item: Any) -> Optional[str]:
    """그 줄의 스위치를 쓸 수 없는 까닭. 쓸 수 있으면 None."""
    if getattr(mod, kind.method, None) is None:
        return _no_switch(mod)
    if kind.on(item) is None:
        return UNKNOWN_STATE
    ident = kind.ident(item)
    if "/" in ident or ident in (".", ".."):
        return _NOT_A_SEGMENT
    hook = getattr(mod, kind.refuse, None)
    if hook is None:
        return None
    try:
        return hook(ctx, item)
    except (InventoryError, SwitchError) as e:
        return str(e)
    except Exception as e:      # 거절 확인 하나가 목록 전체를 500 으로 만들지 않는다 - 벤더 출력이 판마다 바뀌는 경계다. 이유는 형 이름만
        log.warning("harness switch: %s refusal check failed with %s", mod.NAME, type(e).__name__)
        return f"Nabla couldn't check this switch ({type(e).__name__})"


def listing_json(mod: ModuleType, ctx: Ctx, kind_key: str, listing: Listing) -> dict:
    """한 구역의 JSON 에 길(`change`)과 줄마다의 `toggle` 을 더한다."""
    kind = KINDS[kind_key]
    out = listing.to_json()
    decl = getattr(mod, kind.method, None)
    out["change"] = ({"available": True, "label": _label(decl, ctx), "reason": None} if decl is not None
                     else {"available": False, "label": None, "reason": _no_switch(mod)})
    idents = [kind.ident(item) for item in listing.items]
    for item, ident, row in zip(listing.items, idents, out["items"]):
        # 같은 주소의 줄이 둘이면(사용자 · 프로젝트 범위에 같은 플러그인) 누르기 전에 잠근다 - 라우트가 어느 줄인지 가르지 못해 늘 409 다
        why = _ambiguous(kind, ident) if idents.count(ident) > 1 else refusal(mod, ctx, kind, item)
        row["toggle"] = {"available": why is None, "reason": why}
    return out


def _ambiguous(kind: Kind, ident: str) -> str:
    return f"There is more than one {kind.noun} {kind.called} {ident}, so Nabla can't tell which to change"


_GUARD = threading.Lock()
_tools: dict[str, threading.Lock] = {}


def _tool_lock(family: str) -> threading.Lock:
    """한 CLI 에 하나 - 같은 설정 홈을 나눠 쓰는 에이전트 둘(같은 홈의 둘째 계정)의 스위치가 겹치면, 설정 파일을 통째로 다시 쓰는 벤더
    명령 둘 가운데 하나의 변경이 사라진다. 설정 홈은 그 CLI 의 것이라 홈마다가 아니라 CLI 마다 잠가도 같은 홈의 둘은 늘 같은 잠금이다
    (다른 홈의 둘이 함께 기다리는 값이고, 스위치는 사람이 하나씩 누른다)."""
    with _GUARD:
        return _tools.setdefault(family, threading.Lock())


def _read(mod: ModuleType, ctx: Ctx, kind: Kind) -> list:
    try:
        return list(getattr(mod, kind.key)(ctx))
    except InventoryError as e:
        raise SwitchError(502, f"Nabla couldn't read {mod.NAME}'s {kind.noun}s: {e}") from None
    except Exception as e:      # 벤더 출력이 판마다 바뀌는 경계다 - 이유는 형 이름만
        raise SwitchError(502, f"Nabla couldn't read {mod.NAME}'s {kind.noun}s ({type(e).__name__})") from None


_OUTCOME_TEXT = {"changed": "", "no_effect": " did not take effect", "unverified": ", but Nabla could not read it back"}


def _outcome(body: dict, kind: Kind, ident: str, enabled: bool) -> tuple[str, Optional[str]]:
    """다시 읽은 인벤토리에서 그 줄의 결과(`_OUTCOME_TEXT` 의 열쇠)와, `unverified` 면 그 까닭."""
    section = body.get(kind.key) or {}
    if section.get("error"):
        return "unverified", section["error"]
    rows = [r for r in section.get("items") or () if kind.ident_json(r) == ident]
    if not rows:
        return "unverified", f"it no longer lists a {kind.noun} {kind.called} {ident}"
    if len(rows) > 1:
        return "unverified", f"it lists more than one {kind.noun} {kind.called} {ident}"
    on = kind.on_json(rows[0])
    if on is None:
        return "unverified", f"it doesn't say whether this {kind.noun} is on"
    return ("changed", None) if on is enabled else ("no_effect", None)


def _record(agent_id: str, kind: Kind, ident: str, enabled: bool, method: str, result: str) -> None:
    from backend import audit

    detail = {"agent_id": agent_id, "kind": kind.noun, "item": ident, "enabled": enabled, "method": method, "result": result}
    verb = "on" if enabled else "off"
    audit.record("harness.tool_switch", f"{kind.noun.capitalize()} turned {verb} in the agent's own settings{_OUTCOME_TEXT[result]}",
                 detail=detail)


def set_enabled(agent_id: str, kind_key: str, ident: str, enabled: bool) -> dict:
    """한 줄(서버는 이름, 플러그인은 `id`)을 켜거나 끄고 새로 읽은 인벤토리를 돌려준다. 에이전트가 없으면 KeyError, 거절은 `SwitchError`."""
    from backend import harness_inventory as inventory
    from backend import roster

    kind = KINDS[kind_key]
    doc = roster.get_agent(agent_id)
    if doc is None:
        raise KeyError(agent_id)
    why = inventory.unsupported_reason(doc)
    if why:
        raise SwitchError(409, why)
    family = inventory.family_of(doc)
    mod = inventory.module_for(family)
    decl = getattr(mod, kind.method, None)
    if decl is None:
        raise SwitchError(409, _no_switch(mod))
    lock = _tool_lock(family)
    if not lock.acquire(timeout=_WAIT):
        raise SwitchError(409, f"Another {mod.NAME} switch is still being changed. Try again")
    try:
        with inventory.context_for(doc, "inventory-switch") as ctx:
            rows = [i for i in _read(mod, ctx, kind) if kind.ident(i) == ident]
            if not rows:
                raise SwitchError(404, f"This agent's setup has no {kind.noun} {kind.called} {ident}")
            if len(rows) > 1:
                raise SwitchError(409, _ambiguous(kind, ident))
            item = rows[0]
            if kind.on(item) is enabled:
                inventory.invalidate(agent_id, live=False)
                return inventory.inventory(agent_id)
            why = refusal(mod, ctx, kind, item)
            if why:
                raise SwitchError(409, why)
            method = _label(decl, ctx)
            try:
                edited = getattr(mod, kind.setter)(ctx, item, enabled)
            except InventoryError as e:
                raise SwitchError(502, str(e)) from None
        inventory.invalidate(agent_id)
        body = inventory.inventory(agent_id)
        result, why = _outcome(body, kind, ident, enabled)
        _record(agent_id, kind, ident, enabled, method, result)
        if result == "no_effect":
            restored = edited is not None and write.restore(edited)
            inventory.invalidate(agent_id)
            tail = " Nabla put the file back." if restored else ""
            raise SwitchError(409, f"{NO_EFFECT}.{tail}")
        if result == "unverified":
            inventory.invalidate(agent_id)      # 실패한 읽기를 캐시에 두지 않는다 - 다음 읽기가 다시 본다
            return {**body, "note": f"Saved, but Nabla could not read {mod.NAME}'s setup back: {why}"}
        return body
    finally:
        lock.release()
