"""하네스 인벤토리 — 에이전트가 자기 하네스에 들고 있는 MCP 서버와 플러그인을 하네스마다 맞는 방식으로 읽는다.

에이전트 상세의 `MCP & plugins` 보기가 부른다. 사람이 각 CLI 에서 `/mcp` 를 쳐서 보던 것을 한 화면에 모으는 것이고,
무엇을 어떻게 읽었는지(`Method.label`)를 결과와 같이 낸다. 수집기는 읽기만 한다. 줄마다의 켜고 끄기(D693)는 모듈의 `set_mcp` ·
`set_plugin` 과 `switches` · `write` 가 맡고, 각 구역 JSON 에 그 길(`change`)과 줄마다의 `toggle` 을 싣는다.

## 두 층

- **설정 층**(`inventory`) — 서버를 띄우지 않는다. 설정 파일을 읽거나 설정만 읽는 목록 명령을 돌린다. 화면이 열려 있는 동안
  주기적으로 다시 부르므로 짧은 캐시(`_CONFIG_TTL`)를 둔다. 에이전트 상세의 Apps(`native_apps.view`)는 그 가운데 MCP 만 읽는다
  (`inventory(..., plugins=False)`) - 플러그인 목록을 기다리지 않는다. 쉬던 PC 에서 `codex plugin list --json` 이 처음 한 번 43 초 걸렸고
  (2026-11-19 실측, 다음은 0.6 초) Apps 보기는 그동안 뼈대만 그렸다.
- **연결 확인 층**(`check`) — 서버를 실제로 띄워 붙어 본다(`claude mcp list` 는 stdio 서버를 모두 실행하고 `.credentials.json` 을
  다시 쓴다, `npx -y` 서버는 내려받는다). 그래서 사람이 버튼을 누를 때만 돌고, 마지막 결과를 메모리에 남겨 다시 열었을 때 보인다.
  비대화형 확인 수단이 없는 하네스는 `LIVE = None` 이다.

## 범위

사용자 범위만 읽는다. 명령은 어느 레포에도 속하지 않는 빈 스크래치 폴더(`isolation.scratch_workspace`)에서 돈다 —
프로젝트 범위 서버(`.mcp.json` · `.cursor/mcp.json` …)는 그 폴더에서 돌 때만 붙기 때문이다. 화면이 그렇게 밝힌다.

특화 에이전트(만든 길의 표지 `provenance.made_as: custom` - Agent Hub · Studio · Del)는 읽지도 바꾸지도 않는다(`SPECIALIZED`). 그 에이전트는 기반 계정의
사용자 범위 MCP 서버 · 플러그인 없이 빈 채로 시작하고, 그 에이전트의 도구는 거기에 붙인 것(스킬 · `harness.mcp` · 앱 다리)이다 - Chat 의 Claude 세션도 사용자
설정을 싣지 않는다(엔진 계약 9). 전에는 기반 계정의 설정을 그 에이전트의 것처럼 보이고 스위치가 그 계정 설정을 고쳐, 같은 기반의 모든 특화 에이전트가 한 벌을 나눠
썼다. 한계: 상속 모드(`harness_mode: inherit`)로 도는 팀 · run 과 Codex 기반의 Chat 은 아직 그 계정의 CLI 설정을 읽는다(불변식 7 · 엔진 계약 9a).

## 수집기 모듈의 계약

`_FAMILIES` 의 값이 `backend/harness_inventory/<모듈>.py` 이고 각 모듈은 다음을 낸다.

- `NAME` — 화면에 쓰는 하네스 이름.
- `ISOLATION_STRIPS_MCP` — 격리 홈에서 도는 실행이 이 하네스의 개인 MCP 를 걷어 내는가. 그 에이전트가 정말 격리 홈에서 도는지는 `strips_mcp` 가 함께 본다
  (걷으면 화면이 "Nabla 실행에는 안 넘어간다" 고 쓴다).
- `MCP` 와 `mcp(ctx) -> list[Server]` — 설정 층.
- `PLUGINS` 와 `plugins(ctx) -> list[Plugin]` — 플러그인 개념이 없는 하네스는 `PLUGINS = None`.
- `LIVE` 와 `live(ctx) -> list[Server]` — 없으면 `LIVE = None`.

`MCP` · `PLUGINS` · `LIVE` 는 `Method` 이거나 `Ctx` 를 받아 `Method` 를 내는 함수다(프로필 이름처럼 에이전트마다 다른 라벨).
스위치의 계약(`SET_MCP` · `SET_PLUGIN` · `NO_SWITCH` · `set_*` · `refuse_*`)은 `switches` 머리말에 있다.

## 쓰는 쪽

에이전트 자기 설정에 앱을 넣고 빼는 `backend/native_apps.py` 가 같은 맥락(`context_for`)으로 공식 명령을 돌리고, 쓴 뒤에는
`invalidate` 로 이 모듈의 캐시를 버린다. 수집기 자신은 여전히 읽기만 한다.
"""
from __future__ import annotations

import importlib
import logging
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from types import ModuleType
from typing import Any, Callable, Iterator, Optional

from backend import hostpath, roster
from backend.harness_inventory import safe, switches
from backend.harness_inventory.context import Ctx, InventoryError
from backend.harness_inventory.model import Listing, Method

log = logging.getLogger(__name__)

#: 실행 파일 이름(확장자 뺀 소문자) → 수집기 모듈 이름.
_FAMILIES: dict[str, str] = {
    "claude": "claude",
    "codex": "codex",
    "opencode": "opencode",
    "grok": "grok",
    "kimi": "kimi",
    "hermes": "hermes",
    "cursor": "cursor",
    "cursor-agent": "cursor",
    "droid": "droid",
    "devin": "devin",
    "agy": "agy",
    "prime-agent": "prime_agent",
    "pi": "pi",
    "dsh": "dsh",
    "gemini": "gemini",
}

_CONFIG_TTL = 10.0
_GUARD = threading.Lock()
_config_locks: dict[str, threading.Lock] = {}
_live_locks: dict[str, threading.Lock] = {}
_configured: dict[str, tuple[float, dict]] = {}
#: MCP 만 읽은 설정 층(플러그인 칸이 없다) - Apps 보기의 캐시. 잠금도 따로라 전체 수집(플러그인까지)이 도는 동안 기다리지 않는다
_mcp_locks: dict[str, threading.Lock] = {}
_mcp_only: dict[str, tuple[float, dict]] = {}
_live: dict[str, dict] = {}


#: 특화 에이전트의 보기 · 스위치 · 연결 확인 · 네이티브 앱이 서지 않는 까닭(화면에 뜨는 영어 한 줄)
SPECIALIZED = "Specialized agents don't share their provider's MCP servers or plugins. Attach skills, MCP servers and apps to this agent"


#: 사람의 MCP 서버를 싣지 않게 하는 명령줄 인자 - Studio 의 폼이 제 등록에 적는다(Claude Code · Codex · pi 계열)
_ONLY_ITS_OWN = frozenset({"--strict-mcp-config", "--ignore-user-config", "--no-mcp"})


class NoLiveCheck(ValueError):
    """이 에이전트에는 연결 확인 수단이 없다."""


def is_specialized(doc: Any) -> bool:
    """특화 에이전트인가 - 만든 길이 찍는 표지(`provenance.made_as: custom`)만 본다. `roster.agent_class` 는 가져오기 기록 같은 파일을 열어
    CLI 설정 읽기의 경계(알려진 파일만 연다)를 넘으므로 부르지 않는다(`resolved_account_doc` 와 같은 까닭)."""
    prov = doc.get("provenance") if isinstance(doc, dict) and isinstance(doc.get("provenance"), dict) else {}
    return prov.get("made_as") == roster.CUSTOM


def family_of(doc: dict[str, Any]) -> Optional[str]:
    if doc.get("runtime") == "dsh":
        return "dsh"
    if doc.get("runtime") != "cli":
        return None
    name = (safe.exe_name(roster.command_of(doc)) or "").lower()
    if name not in _FAMILIES:
        # 명령이 없는 로스터(가리키는 models.json 행이 없는 dsh 따위)는 PTY 전송로와 같은 조인으로 카탈로그 행을 찾는다
        row = roster.harness_row(doc) or {}
        name = (safe.exe_name(row.get("command") or row.get("detect")) or "").lower()
    return name if name in _FAMILIES else None


def module_for(family: str) -> ModuleType:
    return importlib.import_module(f"backend.harness_inventory.{_FAMILIES[family]}")


def strips_mcp(ctx: Ctx) -> bool:
    """이 에이전트의 실행에 사람의 MCP 서버가 안 가는가. 격리 모드여도 그 등록의 어댑터가 격리 홈을 주지 않으면 사람의 홈에서 돌아 그대로 간다(D62 - Studio 의 폼이
    지은 Claude Code · Codex 따위). 그 폼은 대신 제 명령줄로 막는다(`_ONLY_ITS_OWN`). 모델 행을 모르면 하네스의 말을 따른다."""
    if not ctx.isolated:
        return False
    entry = roster.model_entry(ctx.doc)
    declared = (entry or {}).get("cli")
    args = declared.get("args") if isinstance(declared, dict) else None
    if isinstance(args, list) and any(isinstance(arg, str) and arg in _ONLY_ITS_OWN for arg in args):
        return True
    from backend.executor.adapters import isolates_home

    return bool(getattr(module_for(ctx.family), "ISOLATION_STRIPS_MCP", False)) and (not entry or isolates_home(entry))


def _attached(doc: dict[str, Any]) -> list[str]:
    """Studio 의 폼에서 이 에이전트에 붙인 MCP 서버의 id - 로스터 문서가 아니라 그 폼의 설정에 산다."""
    if not roster.is_studio_form(doc):
        return []
    from backend import studio_harness_builders

    settings = (studio_harness_builders.get_spec(str(doc.get("id"))) or {}).get("settings")
    ids = settings.get("mcp") if isinstance(settings, dict) else None
    return [sid for sid in ids if isinstance(sid, str)] if isinstance(ids, list) else []


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def resolved_account_doc(doc: dict[str, Any]) -> tuple[dict[str, Any], Optional[dict[str, str]]]:
    """특화(커스텀) 에이전트의 실제 기반 계정 문서와 출처 요약 `{id, name}`.
    기본 에이전트거나 별도 기반 바인딩이 없으면 `(doc, None)` 그대로 돌려준다.
    기반을 가리키는 두 짓는 길(`agent_specs` · `chat_engine.create_agent`)은 `provenance.made_as: custom` 을 찍는다 - 그 표지가 있는 편만
    바인딩 · 엔진 설정을 읽는다. 표지 없는 편은 판정(`roster.agent_class`)도 하지 않는다: 그 판정은 가져오기 기록 같은 파일을 열고,
    CLI 설정 읽기(`harness_settings` · `harness_instructions`)는 그 CLI 의 알려진 파일 밖을 열지 않는다(`test_harness_settings.py`)."""
    if not isinstance(doc, dict):
        return doc, None
    prov = doc.get("provenance") if isinstance(doc.get("provenance"), dict) else {}
    if prov.get("made_as") != roster.CUSTOM:
        return doc, None
    aid = doc.get("id")
    if not isinstance(aid, str) or not aid:
        return doc, None
    base_id: Optional[str] = None
    try:
        if roster.is_custom_spec(doc):
            from backend import agent_bindings
            binding = agent_bindings.get(aid)
            if isinstance(binding, dict) and isinstance(binding.get("base_agent"), str):
                base_id = binding["base_agent"]
        else:
            from backend import chat_engine
            setting = chat_engine.read_settings().get(aid) or {}
            if isinstance(setting.get("base_agent"), str):
                base_id = setting["base_agent"]
    except Exception:  # noqa: BLE001 - 설정을 못 읽으면 자기 문서 그대로 둔다
        return doc, None
    if not base_id or base_id == aid:
        return doc, None
    base = roster.get_agent(base_id)
    if not isinstance(base, dict) or not isinstance(base.get("id"), str):
        return doc, None
    return base, {"id": base["id"], "name": str(base.get("name") or base["id"])}


def _env(doc: dict[str, Any]) -> dict[str, str]:
    """그 에이전트가 상속 모드로 돌 때와 같은 환경 — `.env` 키를 벗긴 사용자 환경 + 그 에이전트(특화 편이면 기반 계정)의 env 선언 + 계정 폴더."""
    from backend.accounts import store as accounts
    from backend.executor.adapters.cli_common import clean_env

    account_doc, _ = resolved_account_doc(doc)
    env = {**clean_env(), "NO_COLOR": "1"}
    for name in ("FORCE_COLOR", "CLICOLOR_FORCE"):
        env.pop(name, None)
    entry = roster.model_entry(account_doc) or roster.model_entry(doc) or {}
    declared = [((entry.get("cli") or {}).get("env") or {}), ((account_doc.get("engine") or {}).get("env") or {})]
    if account_doc is not doc:
        declared.append(((doc.get("engine") or {}).get("env") or {}))
    for block in declared:
        if isinstance(block, dict):
            env.update({k: v for k, v in block.items() if isinstance(k, str) and isinstance(v, str) and "{" not in v})
    env.update(accounts.launch_env(account_doc))
    return env


def _ctx(doc: dict[str, Any], family: str, cwd) -> Ctx:
    return Ctx(agent_id=str(doc.get("id")), family=family, doc=doc, command=roster.command_of(doc) or family,
               env=_env(doc), cwd=cwd, home=Path.home(),
               isolated=roster.default_harness_mode(doc) != "inherit")


@contextmanager
def context_for(doc: dict[str, Any], label: str = "inventory") -> Iterator[Ctx]:
    """그 에이전트의 수집기 맥락 — 인벤토리와 같은 환경 · 실행 파일 · 격리 표지에, 어느 레포에도 속하지 않는 빈 스크래치 작업 폴더.

    폴더는 블록이 끝나면 지운다(OpenCode 만 늘 같은 빈 폴더다, `_same_folder`). 하네스를 모르는 에이전트(`family_of` 가 None)면 ValueError.
    """
    from backend.executor.adapters import isolation

    family = family_of(doc)
    if family is None:
        raise ValueError("Nabla doesn't know this agent's tool")
    if family == "opencode" and (same := _same_folder()) is not None:
        yield _ctx(doc, family, same)
        return
    with isolation.scratch_workspace(label) as cwd:
        yield _ctx(doc, family, cwd)


def _same_folder() -> Optional[Path]:
    """OpenCode 의 설정을 볼 때 늘 서는 빈 폴더. 2.x 는 선 폴더마다 사람의 프로젝트 목록에 한 줄을 남겨, 볼 때마다 새 폴더면 그 목록이 우리 스크래치로 찬다
    (2.6.7 실측: 하루에 88줄). 비어 있지 않으면 그 안의 설정이 사람의 것처럼 읽히므로 쓰지 않는다(None)."""
    folder = Path(hostpath.scratch_root()) / "nabla-settings-check"
    folder.mkdir(mode=0o700, exist_ok=True)
    return None if hostpath._is_link(folder) or any(folder.iterdir()) else folder


def invalidate(agent_id: str, *, live: bool = True) -> None:
    """에이전트의 MCP 설정을 바꾼 뒤 부른다 — 설정 층 캐시와(`live` 면) 마지막 연결 확인을 버린다. 둘 다 바뀌기 전의 설정을 그렸다.

    설정 층은 같은 에이전트의 수집이 끝나기를 기다렸다가 버린다 — 바꾸기 전에 시작한 수집이 낡은 결과를 새것처럼 캐시하지 않게.
    연결 확인은 기다리지 않는다(수 분 걸릴 수 있다).
    """
    with _lock(_config_locks, agent_id):
        _configured.pop(agent_id, None)
    with _lock(_mcp_locks, agent_id):
        _mcp_only.pop(agent_id, None)
    if live:
        _live.pop(agent_id, None)


def _method(decl: Any, ctx: Ctx) -> Method:
    if isinstance(decl, Method):
        return decl
    try:
        return decl(ctx)
    except Exception:  # 라벨 하나 때문에 목록 전체를 잃지 않는다
        return Method("Unknown method")


def _listing(decl: Any, fn: Callable[[Ctx], list], ctx: Ctx) -> Listing:
    method = _method(decl, ctx)
    try:
        items = list(fn(ctx))
    except InventoryError as e:
        return Listing(method, (), str(e))
    except Exception as e:  # 벤더 출력이 판마다 바뀌는 경계라 파서가 무엇이든 낼 수 있다 — 이유 한 줄로 접고 값은 싣지 않는다
        log.warning("harness inventory: %s collector failed with %s", ctx.family, type(e).__name__)
        return Listing(method, (), f"Could not read the result ({type(e).__name__})")
    return Listing(method, tuple(sorted(items, key=lambda i: i.name.lower())))


def _unsupported(doc: dict[str, Any], reason: str, family: Optional[str] = None) -> dict:
    return {"agent_id": doc.get("id"), "harness": family, "harness_name": None, "supported": False, "reason": reason,
            "isolated": False, "scope": "user", "checked_at": _now(), "mcp": None, "plugins": None}


def unsupported_reason(doc: dict[str, Any]) -> Optional[str]:
    """이 에이전트의 하네스 설정을 읽지 못하는 까닭(보기와 스위치가 같이 쓴다). 읽을 수 있으면 None."""
    if is_specialized(doc):
        return SPECIALIZED
    if (doc.get("engine") or {}).get("wsl_distro"):
        return "Agents that run inside WSL aren't checked yet"
    if family_of(doc) is None:
        if doc.get("runtime") not in ("cli", "dsh"):
            return "This agent is a model endpoint without a tool of its own"
        return "Nabla doesn't know how to read this agent's MCP setup"
    return None


def _collect(doc: dict[str, Any], *, plugins: bool = True) -> dict:
    """`plugins` 가 거짓이면 MCP 만 읽고 돌려주는 판에 `plugins` 칸이 없다("플러그인 개념이 없다" 의 None 과 헷갈리지 않게)."""
    why = unsupported_reason(doc)
    if why:
        return _unsupported(doc, why)
    family = family_of(doc)
    mod = module_for(family)
    with context_for(doc) as ctx:
        mcp = switches.listing_json(mod, ctx, "mcp", _listing(mod.MCP, mod.mcp, ctx))
        listed = _listing(mod.PLUGINS, mod.plugins, ctx) if plugins and mod.PLUGINS is not None else None
        shown = switches.listing_json(mod, ctx, "plugins", listed) if listed is not None else None
    body = {"agent_id": doc.get("id"), "harness": family, "harness_name": mod.NAME, "supported": True, "reason": None,
            "isolated": strips_mcp(ctx), "attached": _attached(doc), "scope": "user", "checked_at": _now(), "mcp": mcp}
    if plugins:
        body["plugins"] = shown
    return body


def _lock(table: dict[str, threading.Lock], agent_id: str) -> threading.Lock:
    with _GUARD:
        return table.setdefault(agent_id, threading.Lock())


def _live_view(agent_id: str, body: dict) -> Optional[dict]:
    if not body.get("supported"):
        return None
    mod = module_for(body["harness"])
    if mod.LIVE is None:
        return None
    last = _live.get(agent_id)
    if last is not None:
        return last
    label = mod.LIVE.label if isinstance(mod.LIVE, Method) else None
    return {"method": {"label": label, "live": True}, "items": [], "error": None, "checked_at": None}


def inventory(agent_id: str, *, plugins: bool = True) -> dict:
    """설정 층. 에이전트가 없으면 KeyError.

    `plugins=False` 는 MCP 만이다(Apps 보기) - 전체 판의 캐시가 살아 있으면 그것을 쓰고, 아니면 플러그인을 읽지 않고 MCP 만 모아 따로 담는다.
    """
    doc = roster.get_agent(agent_id)
    if doc is None:
        raise KeyError(agent_id)
    if not plugins:
        hit = _configured.get(agent_id)
        if hit is not None and time.monotonic() - hit[0] < _CONFIG_TTL:
            return {**hit[1], "live": _live_view(agent_id, hit[1])}
        with _lock(_mcp_locks, agent_id):
            hit = _mcp_only.get(agent_id)
            if hit is not None and time.monotonic() - hit[0] < _CONFIG_TTL:
                body = hit[1]
            else:
                body = _collect(doc, plugins=False)
                _mcp_only[agent_id] = (time.monotonic(), body)
        return {**body, "live": _live_view(agent_id, body)}
    with _lock(_config_locks, agent_id):
        hit = _configured.get(agent_id)
        if hit is not None and time.monotonic() - hit[0] < _CONFIG_TTL:
            body = hit[1]
        else:
            body = _collect(doc)
            _configured[agent_id] = (time.monotonic(), body)
    return {**body, "live": _live_view(agent_id, body)}


def check(agent_id: str) -> dict:
    """연결 확인 층. 같은 에이전트의 확인이 이미 도는 중이면 새로 띄우지 않고 그 결과를 돌려준다."""
    doc = roster.get_agent(agent_id)
    if doc is None:
        raise KeyError(agent_id)
    family = family_of(doc)
    if family is None or unsupported_reason(doc) or module_for(family).LIVE is None:
        raise NoLiveCheck("This agent has no connection check")
    mod = module_for(family)
    lock = _lock(_live_locks, agent_id)
    if not lock.acquire(blocking=False):
        with lock:
            return inventory(agent_id)
    try:
        with context_for(doc, "inventory-live") as ctx:
            listing = _listing(mod.LIVE, mod.live, ctx)
        _live[agent_id] = {**listing.to_json(), "checked_at": _now()}
    finally:
        lock.release()
    return inventory(agent_id)


def _reset_for_tests() -> None:
    with _GUARD:
        _configured.clear()
        _mcp_only.clear()
        _live.clear()
