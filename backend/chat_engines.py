"""채팅 엔진이 Chat 에 쓸 엔진의 목록(D672, 포크 계약 `docs/nabla/interface.md` 4.8 · 6c · 8a) - Agent Hub 가 엔진마다의 `Use in Chat` 을 쥔다.

- **누가 쥐는가.** 엔진의 provider instance 를 켜고 끄는 일은 Nabla 의 Agent Hub 가 한다. 엔진(포크의 `NablaEngineRegistry`)이 연결 열쇠로
  `GET /api/connections/{conn}/engine/engines`(`control_listing`)를 `NABLA_AGENT_POLL_SECONDS` 마다 읽어 그대로 적용한다. 끄기는 목록에서 빼는 것이
  아니라 `enabled: false` 로 싣는 것이다(계약 4.8) - 빼면 엔진은 그 instance 를 건드리지 않는다.
- **줄 넷.** `default` 는 드라이버의 기본 instance(id 가 드라이버 id)이고, 로스터에 그 CLI 의 기본 계정 에이전트가 살아 있고 스위치가 켜졌을 때만 켬이다 -
  새로 깐 판은 모두 꺼짐이라 composer 가 "Connect an agent in Agent Hub" 를 말한다. 로스터 행이 없는 엔진 전용 드라이버(`localModel`)는 스위치만 본다(기본
  꺼짐). 엔진이 스스로 깔고 로그인하는 드라이버(`MANAGED_INSTALL_DRIVERS` - Antigravity)도 로스터에 그 에이전트가 없으면 스위치만 본다 - 사람이 켜고 엔진 설정의
  Install · Sign in 으로 들인다. `second` 는 Claude Code · Codex 의 둘째 계정(D173)이고 id 는 `hub-<로스터 id>`, `homePath` 는 그 계정 폴더다. `added` 는 엔진의 추가 화면
  (`/nabla/engines/add`)이 만든 instance 이고 엔진의 목록(`GET /api/nabla/engines`)이 알린 것을 그대로 싣되 사람이 켜기 전까지 꺼짐이다.
  `harness` 는 엔진에 드라이버가 없어 Nabla 가 띄우는 명령까지 주는 하네스(`harness_acp` 의 표 - DeepSeek, D880)이고 id 는 둘째 계정처럼 `hub-<로스터 id>` 다.
  엔진의 목록이 그 줄을 받는다고 할 때만(`drivers[].harnesses`) 싣는다 - 모르는 줄이 하나라도 있으면 옛 엔진은 목록 전체를 버린다.
- **특화 에이전트의 기반은 여기서 켜지 않는다.** 특화 에이전트(`nabla-*`, 계약 4.1)는 제 편의 `Use in chat` 으로 켜지고, 이 목록의 스위치와 상관없이 돈다 - 이 PC 의
  모델로 도는 편(D768)도 `localModel` 을 켜지 않고 쓴다. 이 모듈은 로스터의
  기본(설치된) 에이전트를 엔진의 드라이버에 잇는다(`engine_driver` - 계정 폴더는 `chat_engine._home_of`, D173) - 격리 하네스는 엔진이 격리를 풀 수 없어
  거절이다(불변식 7). 드라이버도 띄우는 명령도 없는 하네스(Kimi · Copilot · Gemini CLI, D685 가 엔진에서 걷은 Cursor · Grok · Kiro · Pi …)는 Chat 에서 돌 수 없고
  Agent Hub 카드가 "Runs in teams, not in Chat" 이라고 말한다.
- **스위치의 자리.** `config/chat-engines.json`(이 PC 의 사실 - gitignore 된 `/config/`)에 instance id 마다 `enabled` 와, 데스크톱 셸의 Power 스위치를 비춘
  `keep_awake`(엔진의 `keepAwakeWhileAgentsWork` 로 간다)와, 엔진 목록에서 마지막으로 본 드라이버 · 추가 instance(`known` - 엔진이 닿지 않을 때의 대신)를 둔다.
  `known.names` 는 그 목록이 알린 instance 의 사람이 읽는 이름이다 - Usage 의 Agent 칸과 Workspace Sessions 의 Agent 칸이 `display_name` 으로 읽는다(플랫폼 N7).
  `known.given` 은 사람이 첫 계정에 붙인 이름이다(D884) - 그 이름을 읽을 때마다 로스터를 다시 읽지 않게 적어 둔다.
- **경로 · 문장은 감사에 싣지 않는다.** 엔진 목록의 `message` 는 폴더 이름을 품을 수 있는 화면 글이다(D649 5) - 주인 화면에만 그대로 싣는다. 주인 목록에는 계정
  폴더 경로가 없다(엔진이 읽는 `control_listing` 에만 `homePath` 가 선다).
"""
from __future__ import annotations

import contextlib
import hashlib
import json
import math
import os
import re
import time
from datetime import datetime
from functools import cached_property
from pathlib import Path
from typing import Any, Callable, Optional

from backend import agent_status, atomic_io, ended_sign_ins, filelock, harness_acp, read_scope, repository_edit, roster, storage
from backend import chat_engine
from backend.chat_engine import EngineError

STORE_FILE = "chat-engines.json"
STORE_SCHEMA = 1
LISTING_PATH = "/api/nabla/engines"      # 계약 6c - 엔진이 내는 목록(루프백 · embed 비밀)
READ_LISTS_PATH = "/api/nabla/lists/read"  # 계약 6c - 엔진이 4.1 과 4.8 을 지금 읽는다
READ_LISTS_TIMEOUT = 5.0                  # 엔진이 두 목록을 읽어 적용하는 동안이다 - 넘으면 다음 읽기에 맡긴다
LISTING_TIMEOUT = 2.0                     # 엔진이 `GET /engines` 를 부르는 중에도 다시 묻는다 - 엔진 쪽 한 호출의 상한(5초) 안이다
FIRST_CHECK_WAIT = 2.5                    # 초 - 첫 로그인 확인을 기다리는 상한(`settle_first_checks`). `LISTING_TIMEOUT` 과 더해도 그 상한 안이다
OUTSIDE_SIGN_IN_EVERY = 60.0              # 초 - 볼 파일이 없는 CLI 의 밖 로그인을 다시 묻는 간격. 엔진이 로그아웃된 Antigravity 를 다시 묻는 간격(`SIGNED_OUT_FOR_MS`)과 같다
_FEEDBACK_TTL = 60.0                      # 상태 읽기에는 새 엔진 호출을 넣지 않는다 - 최근 목록 폴링의 답만 쓴다
_CLOSED_TTL = 600.0                       # 일을 받지 못하는 계정도 최근에 들은 답만 믿는다 - 오래된 답으로 되살아난 계정을 막지 않는다
HUB_PREFIX = "hub-"
#: 엔진 드라이버 가운데 기본 instance 가 있는 것(계약 4.8 의 목록) - 엔진의 목록을 아직 못 읽었을 때의 표다. 엔진 `BUILT_IN_DRIVERS` 에서 기본 instance 가
#: 없는(`hasDefaultInstance: false`) `acpRegistry` 를 뺀 것이고, 엔진이 기본 줄로 받는 드라이버(`NablaEngineRegistry` 의 `DEFAULT_DRIVERS`)와 같다.
#: `acpRegistry` 의 instance 는 엔진의 추가 화면이 만들고 엔진 목록의 `added` 로 들어온다. D685 가 엔진에서 걷은 드라이버(Cursor · Grok · Kiro · Pi · Muse · fx)는
#: 없다 - 옛 스위치 파일이 그 id 를 품어도 그 줄은 싣지 않거나(스위치) 꺼짐으로 싣고(옛 `known.drivers`), 엔진은 모르는 드라이버의 기본 줄을 버린다
DEFAULT_DRIVERS = ("claudeAgent", "codex", "opencode", "antigravity", "localModel")
#: Nabla 하네스 카탈로그 id(`registry/harnesses.json`) → 엔진 드라이버. Claude Code · Codex 는 벤더(`accounts.vendor_of`)로 따로 가른다(계정 폴더가 있다).
#: 여기 없는 하네스는 Kimi 처럼 `unsupported_base`(Runs in teams, not in Chat)다 - 엔진 드라이버가 없는 CLI 를 기본 instance 에 이으면 엔진이 그 줄을 버려 말없이 빠진다(D691)
HARNESS_DRIVERS = {"opencode": "opencode", "antigravity": "antigravity"}
#: 로스터 행이 없는 엔진 전용 드라이버 - Agent Hub 의 Other providers 가 그 스위치를 싣는다(D705)
ENGINE_ONLY = ("localModel",)
#: 엔진이 스스로 깔고 로그인하는 드라이버(엔진 설정의 Install · Sign in) - 로스터에 그 CLI 의 에이전트가 아직 없어도 `Use in Chat` 을 켤 수 있다. 그때 기본은
#: 꺼짐이고, 로스터에 그 CLI 의 에이전트가 있으면 지금처럼 그 에이전트를 따른다(꺼진 에이전트는 켜기를 막는다)
MANAGED_INSTALL_DRIVERS = ("antigravity",)
SECOND_DRIVERS = ("claudeAgent", "codex")
DRIVER_NAMES = chat_engine.BASIC_NAMES
#: 둘째 계정 이름의 앞 - 엔진 화면의 제품 이름이다(계약 4.8 의 보기 `Claude Code (work)`)
PRODUCT_NAMES = {"claudeAgent": "Claude Code", "codex": "Codex"}
STATUSES = ("ready", "warning", "error", "disabled", "unknown")
KINDS = ("default", "second", "harness", "added")
TEAMS_ONLY = "Runs in teams, not in Chat"
TEAMS_ONLY_WHY = "Chat has no engine for this agent's CLI, so it works in teams."
OWN_COMMAND_WHY = "This agent runs with its own command line, so it works in teams."
OLD_ENGINE_WHY = "Restart or update Nabla to use this agent in Chat."
STARTING_WHY = "Chat is still starting."
CHAT_ONLY_WHY = "Only you can start a chat with this agent for now."

_ID_RE = re.compile(r"^[a-zA-Z][a-zA-Z0-9_-]{0,63}$")           # 엔진의 provider instance id 규칙(계약 6c 의 `engine` 칸과 같다)
_TEXT_MAX = 300


def _store_path() -> Path:
    return storage.root() / "config" / STORE_FILE


def _empty() -> dict[str, Any]:
    return {"schema": STORE_SCHEMA, "engines": {}, "keep_awake": None, "known": {"drivers": None, "added": [], "names": {}, "given": {}, "harnesses": None}}


#: 스위치 파일이 있는데 읽을 수 없을 때(깨짐 · 읽기 실패 · 모르는 판)의 거절 - 모든 엔진이 꺼짐이고 쓰기는 그 파일을 덮지 않는다(R1 P1 과 같은 규칙)
STORE_UNREADABLE = "unreadable"
_STORE_UNREADABLE_MESSAGE = (f"Nabla could not read config/{STORE_FILE}, where the Use in Chat switches live, "
                             "so every engine stays out of Chat until it is fixed.")
_STORE_UNREADABLE_HINT = f"Fix or remove config/{STORE_FILE}, then try again"


def store_state() -> tuple[dict[str, Any], Optional[str]]:
    """(스위치 파일, 문제). 파일이 없으면 처음 설치라 (`_empty()`, None) 이다. 있는데 읽을 수 없거나(읽기 실패 · 인코딩 · JSON) 이 판이 모르는 꼴(다른 `schema` ·
    `engines` 가 객체가 아님)이면 (`_empty()`, `STORE_UNREADABLE`) 이다 - 처음 설치와 같은 빈 판으로 읽으면 기본이 켬인 엔진이 사람이 끈 스위치를 넘어 다시 켜지고
    `read_engine` 의 기억 쓰기가 그 파일을 덮어쓴다. 그 판은 목록에서 모두 꺼짐이고 쓰기는 거절된다(`_require_readable`)."""
    out = _empty()
    try:
        raw = atomic_io.read_bytes(_store_path())
    except FileNotFoundError:
        return out, None
    except OSError:
        return out, STORE_UNREADABLE
    try:
        doc = json.loads(raw.decode("utf-8"))
    except (ValueError, RecursionError):
        return out, STORE_UNREADABLE
    if not isinstance(doc, dict) or doc.get("schema") != STORE_SCHEMA or not isinstance(doc.get("engines"), dict):
        return out, STORE_UNREADABLE
    for iid, row in doc["engines"].items():
        if not (isinstance(iid, str) and is_instance_id(iid) and isinstance(row, dict) and isinstance(row.get("enabled"), bool)):
            return _empty(), STORE_UNREADABLE
        out["engines"][iid] = {"enabled": row["enabled"]}
    if isinstance(doc.get("keep_awake"), bool):
        out["keep_awake"] = doc["keep_awake"]
    known = doc.get("known") if isinstance(doc.get("known"), dict) else {}
    drivers = known.get("drivers")
    if isinstance(drivers, list) and all(isinstance(d, str) and _ID_RE.fullmatch(d) for d in drivers):
        out["known"]["drivers"] = list(dict.fromkeys(drivers))
    # None 은 아직 못 물은 것이다 - 처음 켠 앱, 이 칸이 없던 판에서 온 파일
    out["known"]["harnesses"] = known["harnesses"] if isinstance(known.get("harnesses"), bool) else None
    added = known.get("added")
    seen: set[str] = set()
    for row in added if isinstance(added, list) else []:
        # `{instanceId, driver}` 짝이다 - 엔진이 닿지 않을 때도 그 instance 의 드라이버로 싣는다(드라이버가 틀린 줄은 엔진이 적용하지 않는다 - 계약 8a)
        if not isinstance(row, dict) or not is_instance_id(row.get("instanceId")) or row["instanceId"].startswith(HUB_PREFIX):
            continue
        if not isinstance(row.get("driver"), str) or not _ID_RE.fullmatch(row["driver"]) or row["instanceId"] in seen:
            continue
        seen.add(row["instanceId"])
        out["known"]["added"].append({"instanceId": row["instanceId"], "driver": row["driver"]})
    for kept in ("names", "given"):
        names = known.get(kept)
        for iid, name in (names.items() if isinstance(names, dict) else ()):
            # 이름은 화면 글 한 줄이다 - 꼴이 틀린 줄은 버린다(없던 칸이라 옛 파일에는 없다)
            text = chat_engine._text(name, 120) if isinstance(name, str) else ""
            if is_instance_id(iid) and text:
                out["known"][kept][iid] = text
    return out, None


def read_store() -> dict[str, Any]:
    """스위치 파일 - 없거나 깨졌으면 빈 판이다. 읽을 수 없는 판을 가려야 하는 쪽(목록 · 쓰기)은 `store_state` 를 쓴다."""
    return store_state()[0]


def _require_readable(problem: Optional[str]) -> None:
    """읽을 수 없는 스위치 파일에는 쓰지 않는다 - 되살릴 수 있는 파일 · 더 새 판의 파일을 덮어 저장된 스위치 · `keep_awake` 를 지우지 않는다."""
    if problem is not None:
        raise EngineError(409, "settings_unreadable", _STORE_UNREADABLE_MESSAGE, _STORE_UNREADABLE_HINT)


def _write(change) -> dict[str, Any]:
    """읽고 고치고 쓰기를 파일 잠금 하나 안에서 한다(`atomic_io`). `change(doc)` 가 거짓을 돌려주면 쓰지 않는다.
    기존 파일이 깨졌거나 읽을 수 없으면 덮어쓰지 않고 409 `settings_unreadable` 이다."""
    path = _store_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    with filelock.exclusive(path.parent / "chat-engines.lock"):
        doc, problem = store_state()
        _require_readable(problem)
        if change(doc) is False:
            return doc
        atomic_io.write_json(path, {"schema": STORE_SCHEMA, "engines": {k: doc["engines"][k] for k in sorted(doc["engines"])},
                                    "keep_awake": doc["keep_awake"], "known": doc["known"]})
    return doc


def is_instance_id(value: Any) -> bool:
    """Agent Hub 가 켜고 끌 수 있는 엔진 instance id 인가 - 엔진의 id 규칙이고 특화 에이전트(`nabla-*`)가 아니다."""
    return isinstance(value, str) and bool(_ID_RE.fullmatch(value)) and not value.startswith(chat_engine.NABLA_INSTANCE_PREFIX)


def hub_instance_id(agent_id: str) -> str:
    """둘째 계정의 instance id - `hub-` + 로스터 id(로스터 id 는 `[a-z][a-z0-9_-]{0,31}` 이라 그대로 엔진의 id 규칙 안이다). 엔진은 짓지 않는다(계약 4.8)."""
    return HUB_PREFIX + agent_id


def check_settings_for_delete() -> dict[str, Any]:
    """관리 파일 · 잠금 파일의 경계를 검사하고 네이티브 스위치를 엄격하게 읽는다."""
    from backend.accounts import store as accounts

    path = _store_path()
    for target in (path, path.parent / "chat-engines.lock"):
        accounts.validate_managed_file_for_delete(
            target.parent, target.name, root=storage.root(), label="Chat settings",
        )
    data, problem = store_state()
    _require_readable(problem)
    return data


def account_switch_cleanup(agent_id: str, doc: dict[str, Any]) -> tuple[dict[str, Optional[bool]], dict[str, Optional[bool]]]:
    """지울 등록이 소유한 hub-* 스위치의 복원 원본과 새 값.
    기본/추가 instance 는 건드리지 않는다. 같은 폴더의 다른 등록이 이어받는 경우에는
    현재 공유 instance 의 스위치 값을 새 대표의 ID 로 옮긴다.
    """
    data = check_settings_for_delete()
    iid = hub_instance_id(agent_id)
    before = {iid: (data["engines"].get(iid) or {}).get("enabled")}
    after = {iid: None}
    if chat_engine._vendor_of(doc) not in chat_engine.DRIVERS or roster.agent_class(doc) != roster.BASE:
        return before, after
    info = engine_driver(doc)
    if info["driver"] not in SECOND_DRIVERS or info["home"] is None:
        return before, after
    # _accounts 와 같은 로스터 차례와 드라이버/폴더 비교다. 상태 조회는 하지 않는다.
    members = []
    for other in roster.list_agents():
        if roster.agent_class(other) != roster.BASE or chat_engine._vendor_of(other) not in chat_engine.DRIVERS:
            continue
        mapped = engine_driver(other)
        if mapped["driver"] == info["driver"] and _same_folder(mapped["home"], info["home"]):
            members.append(other["id"])
    if len(members) > 1 and members[0] == agent_id:
        successor = hub_instance_id(members[1])
        before[successor] = (data["engines"].get(successor) or {}).get("enabled")
        after[successor] = before[iid]  # 명시하지 않은 기본 켬도 그대로 이어받는다
    return before, after


def apply_account_switches(values: dict[str, Optional[bool]]) -> None:
    """삭제 트랜잭션 안에서 소유 스위치만 갱신하거나 되돌린다. 다른 설정·이력은 보존한다."""
    check_settings_for_delete()

    def change(data):
        changed = False
        for iid, enabled in values.items():
            if enabled is None:
                if iid in data["engines"]:
                    data["engines"].pop(iid)
                    changed = True
            elif data["engines"].get(iid) != {"enabled": enabled}:
                data["engines"][iid] = {"enabled": enabled}
                changed = True
        return changed

    _write(change)


# ── 로스터의 기본 에이전트 → 엔진 드라이버 ────────────────────────────────────
def _default_home(vendor: str) -> Optional[str]:
    """엔진의 기본 instance 가 쓰는 계정 폴더 - 엔진이 받는 환경(`cli_common.clean_env()`, 감독의 `base_env` 의 바탕)의 `CLAUDE_CONFIG_DIR` · `CODEX_HOME`,
    없으면 `~/.claude` · `~/.codex` 다. Nabla 자신의 `os.environ` 이 아니다 - Nabla 의 `.env` 가 올린 이름은 엔진에 가지 않으므로 그것으로 재면 엔진의 기본
    계정과 다른 폴더를 기본으로 여겨 그 instance 를 끄게 된다(D672 검토). 설정 화면의 Environment 로 기본 instance 의 폴더를 바꾼 판은 재지 못한다(D672 남은 일)."""
    from backend.accounts import store as accounts
    from backend.executor.adapters import cli_common

    name = accounts.ENV_NAMES.get(vendor)
    if name is None:
        return None
    try:
        return cli_common.clean_env().get(name) or str(accounts.default_folder(vendor))
    except (RuntimeError, OSError):
        return None


def _same_folder(a: Optional[str], b: Optional[str]) -> bool:
    if not a or not b:
        return False
    norm = lambda p: os.path.normcase(os.path.normpath(os.path.abspath(p)))  # noqa: E731 - 두 줄의 비교 하나
    try:
        return norm(a) == norm(b)
    except (OSError, ValueError):
        return False


def engine_driver(doc: Any) -> dict[str, Any]:
    """로스터의 기본 에이전트 하나 → `{driver, home, harness, refusal}`. `home` 은 Claude Code · Codex 의 둘째 계정 폴더(D173)이고, 기본 폴더(`~/.claude` ·
    `~/.codex` 또는 그 환경 이름)면 None 이다 - 기본 instance 가 그 계정이다. `harness` 는 Nabla 가 띄우는 하네스의 id 다(`harness_acp`). 드라이버가 없거나
    엔진이 돌릴 수 없으면 `driver` 는 None 이고 `refusal` 이 까닭이다."""
    from backend.executor.adapters.isolation import ISOLATED

    out: dict[str, Any] = {"driver": None, "home": None, "harness": None, "refusal": None}
    if not isinstance(doc, dict) or roster.agent_class(doc) != roster.BASE:
        out["refusal"] = chat_engine._refusal("unknown_agent", "This is not an installed agent.")
        return out
    if roster.is_studio_form(doc):
        # 엔진의 기본 instance 는 이 편의 지시 · 도구 제한을 모른다 - 고르면 평범한 CLI 가 열리므로 넣지 않는다
        out["refusal"] = chat_engine._refusal("unsupported_base", OWN_COMMAND_WHY)
        return out
    vendor = chat_engine._vendor_of(doc)
    driver, harness = chat_engine.DRIVERS.get(vendor) if vendor else None, None
    if driver is None:
        catalog_id = _catalog_id(doc)
        harness = harness_acp.get(catalog_id)
        driver = harness_acp.DRIVER if harness is not None else HARNESS_DRIVERS.get(catalog_id)
    if driver is None:
        out["refusal"] = chat_engine._refusal("unsupported_base", TEAMS_ONLY_WHY)
        return out
    if roster.default_harness_mode(doc) == ISOLATED:
        out["refusal"] = chat_engine._refusal("isolated_harness", "This agent runs in an isolated harness, and the chat engine never turns isolation off.")
        return out
    if vendor in chat_engine.DRIVERS:
        home, why = chat_engine._home_of(doc, vendor)
        if why is not None:
            out["refusal"] = why
            return out
        out["home"] = None if (home is None or _same_folder(home, _default_home(vendor))) else home
    out["driver"] = driver
    out["harness"] = harness.id if harness is not None else None
    return out


def harness_of(instance_id: str) -> Optional[harness_acp.AcpHarness]:
    """`hub-*` instance → 그것을 띄우는 하네스(`harness_acp`). 로스터에 그 에이전트가 없거나 하네스가 아니면 None 이다."""
    if not instance_id.startswith(HUB_PREFIX):
        return None
    return harness_acp.get(engine_driver(roster.get_agent(instance_id[len(HUB_PREFIX):]))["harness"])


def persons_only(instance_id: Any, driver: Any) -> Optional[str]:
    """그 instance 의 대화를 사람만 시작하면(사람의 키로 도는 하네스, D880) 그것을 부르는 이름, 아니면 None(둘째 계정의 `hub-*` 도 None 이다). 로스터에서 지운 편과 그
    하네스로 지은 특화 에이전트(`nabla-*`)는 어느 하네스인지 몰라도 사람만의 것으로 본다. 막는 것은 비용 문이고(`spend_chat_engine.key_owners_turn`), 이것은 그 까닭을
    먼저 말하는 곳의 것이다."""
    if not isinstance(instance_id, str) or not instance_id.startswith((HUB_PREFIX, chat_engine.NABLA_INSTANCE_PREFIX)):
        return None
    harness = harness_of(instance_id)
    if harness is not None:
        return harness.name
    return "this agent" if driver == harness_acp.DRIVER else None


def _catalog_id(doc: dict[str, Any]) -> Optional[str]:
    """Claude Code · Codex 밖의 CLI 의 하네스 카탈로그 id - 엔진 드라이버를 이것으로 찾는다. CLI 런타임이고 WSL 이 아니며 종량 끝점이 아닌 행만이다(같은 CLI 라도
    다른 끝점의 API 호출은 엔진의 구독 instance 가 아니다 - `usage._provider_id` 와 같은 규칙)."""
    from backend import model_catalog

    engine = doc.get("engine") if isinstance(doc.get("engine"), dict) else {}
    if doc.get("runtime") not in (None, "cli") or engine.get("wsl_distro"):
        return None
    entry = roster.declared_entry(doc) or {}
    if entry.get("interface") not in (None, "cli") or model_catalog.endpoint_of(entry) is not None:
        return None
    command = engine.get("command")
    try:
        harness = (roster.harness_row(doc, entry, command.strip() if isinstance(command, str) else None) or {}).get("id")
    except Exception:  # noqa: BLE001 - 하네스를 모르면 엔진이 없는 것이다(넓히지 않는다)
        return None
    return harness if isinstance(harness, str) else None


def setup_refusal(doc: dict[str, Any]) -> Optional[dict[str, str]]:
    """화면 스냅숏과 계정 고유성 캐시로 판정한다. 폴링 중 벤더 명령을 띄우지 않는다."""
    snap = agent_status.snapshot(doc, purpose="screen")
    if snap.installed is False:
        return chat_engine._refusal("not_installed", "Install this agent's CLI before using it in Chat.")
    harness = harness_acp.get(_catalog_id(doc)) if snap.auth.source == "harness_key" else None
    if harness is not None:
        if why := harness_acp.start_refusal(harness):
            return chat_engine._refusal("cannot_start", why)
        return chat_engine._refusal("key_missing", f"Add your {harness.key_name} before using it in Chat.") if snap.logged_in is False else None
    if snap.logged_in is False and snap.auth.source != "endpoint_key":
        return chat_engine._refusal("signed_out", "Sign in to this agent before using it in Chat.")
    if snap.auth.source != "endpoint_key" and chat_engine._vendor_of(doc) in chat_engine.DRIVERS:
        from backend import usage
        from backend.accounts import store as accounts

        # Hub 와 같은 읽기 전용 판정이다. 대기 표지나 미확정 신원/피어가 남으면
        # 엔진의 옛 인증 성공과 무관하게 Chat 에서 열지 않는다.
        with read_scope.scope():
            recent = accounts.recent_duplicate_outcome(doc.get("id"))
            dup, verified = accounts.account_uniqueness(
                doc, official=snap.official, email_hint=usage.agent_identity(doc, cached_only=True).get("email"),
                cached_only=True,
            )
        if recent is not None or dup is not None:
            return chat_engine._refusal("duplicate_account", accounts.DUPLICATE_ACCOUNT_MSG)
        if not verified:
            return chat_engine._refusal("account_unverified", "Checking sign-in")
    return None


def setup_code(doc: dict[str, Any]) -> Optional[str]:
    """`setup_refusal` 의 까닭 하나 - 상태를 다시 잰 뒤 계산이 Chat 의 스위치가 바뀌었는지 본다(`roster_api._refresh_status`). Chat 에 없는 편은 None 이다."""
    try:
        if doc.get("enabled") is False or engine_driver(doc)["refusal"] is not None:
            return None
        return (setup_refusal(doc) or {}).get("code")
    except Exception:  # noqa: BLE001 - 알리는 일의 오류가 뒤 계산을 깨지 않는다(엔진은 다음 읽기에서 본다)
        return None


def _refresh_blocked_accounts(accounts) -> None:
    """Chat 만 열린 상태에서도 로그인 확인이 복구되게 기존 상한 있는 상태 뒤 계산을 깨운다. 목록 응답은 기다리지 않고, 명령 실행이나 대기 표지 승격은 그 뒤
    계산만 한다. 자격 파일이 바뀌어 마지막 답으로 켜 둔 계정은 바로 다시 확인한다. 로그아웃으로 들은 편 가운데 볼 파일이 없는 CLI(Antigravity 는 OS 가 로그인을
    쥔다)는 로그아웃을 들은 뒤 10분 동안 `OUTSIDE_SIGN_IN_EVERY` 마다 다시 묻고, 그 뒤로는 여느 답처럼 5분을 지킨다(`availability._AUTH_PROBE_OUT_FOR` - 엔진은
    보는 사람이 없는 밤에도 이 목록을 읽는다). Claude Code · Codex 의 밖 로그인은 파일이 알린다(D864)."""
    from backend import roster_api

    for doc in roster.list_agents():
        row = accounts[2].get(doc.get("id")) if isinstance(doc, dict) and isinstance(doc.get("id"), str) else None
        if row is None or not row["live"]:
            continue
        code = (row["setup"] or {}).get("code")
        if agent_status.official_due(doc):
            roster_api._refresh_status(doc, urgent=True)
        elif code in ("account_unverified", "duplicate_account"):
            roster_api._refresh_status(doc, urgent=False)
        elif code == "signed_out" and not agent_status.official_asks(doc):
            roster_api._refresh_status(doc, urgent=False, every=OUTSIDE_SIGN_IN_EVERY)


def settle_first_checks() -> None:
    """엔진에 목록을 답하기 전에, 이 앱이 아직 한 번도 확인하지 못한 로그인의 첫 확인을 잠깐 기다린다(D759). 확인 전인 편은 꺼짐(`account_unverified`)이고 엔진은 그 답을
    다음 조회까지 지킨다 - 기다리지 않으면 앱을 다시 켤 때마다 엔진이 쓰던 계정을 몇 초 동안 꺼, 앱과 함께 끊긴 차례를 잇지 못하고 그 사이에 온 말을 거절한다. 확인이 늦거나
    실패하면 지금처럼 꺼짐이다(넓히지 않는다)."""
    settled(lambda: None)


def settled(answer: Callable[[], Any]) -> Any:
    """첫 확인을 기다린 뒤의 답(`settle_first_checks`). 기다릴 편이 없으면 그것을 가리려고 읽은 계정 목록을 답에도 그대로 쓴다(D797) - 엔진은 이 답을
    10초마다 읽고, 계정의 고유성 확인이 그 답에서 가장 비싸다. 기다렸으면 새로 읽는다."""
    from backend import roster_api

    with read_scope.scope():
        blocked = {aid for aid, row in _accounts()[2].items() if (row.get("setup") or {}).get("code") == "account_unverified"}
        first = [doc for doc in roster.list_agents() if doc.get("id") in blocked and roster_api._first_answer_missing(doc)]
        if not first:
            return answer()
    until = time.monotonic() + FIRST_CHECK_WAIT
    for check in [roster_api._refresh_status(doc, urgent=False) for doc in first]:
        if check is not None:
            check.known.wait(max(0.0, until - time.monotonic()))
    return answer()


def _accounts(*, assess_setup: bool = True) -> tuple[dict[str, list[dict[str, Any]]], list[dict[str, Any]], dict[str, dict[str, Any]]]:
    """(드라이버 → 그 기본 instance 에 이어지는 로스터 에이전트들, `hub-*` instance 를 갖는 편들 - 둘째 계정과 Nabla 가 띄우는 하네스, 로스터 id → 그 에이전트의
    엔진 칸). 같은 계정 폴더의 둘째 계정이 둘이면 로스터의 앞 편 하나만 instance 이고 뒤 편은 그 instance 를 가리킨다(한 폴더에 instance 하나). 하네스도 같다."""
    from backend.accounts import names

    def _build() -> tuple[dict[str, list[dict[str, Any]]], list[dict[str, Any]], dict[str, dict[str, Any]]]:
        defaults: dict[str, list[dict[str, Any]]] = {}
        seconds: list[dict[str, Any]] = []
        agents: dict[str, dict[str, Any]] = {}
        for doc in roster.list_agents():
            if not isinstance(doc, dict) or not isinstance(doc.get("id"), str) or roster.agent_class(doc) != roster.BASE:
                continue
            aid = doc["id"]
            info = engine_driver(doc)
            live = doc.get("enabled") is not False and info["refusal"] is None
            setup = setup_refusal(doc) if live and assess_setup else None
            ended = setup is not None and setup["code"] == "signed_out" and ended_sign_ins.ended_at(doc) is not None
            row: dict[str, Any] = {"agentId": aid, "name": chat_engine._text(doc.get("name"), 120) or aid, "driver": info["driver"],
                                   "harness": info["harness"], "home": info["home"],
                                   "label": chat_engine._text(names.given(doc), 80) or None, "instanceId": None,
                                   "account": None, "refusal": info["refusal"], "live": live, "setup": setup, "ended": ended}
            if info["driver"] is not None and info["home"] is None and info["harness"] is None:
                row.update(instanceId=info["driver"], account="default")
                defaults.setdefault(info["driver"], []).append(row)
            elif info["driver"] is not None:
                row["account"] = "second" if info["harness"] is None else "harness"
                same = next((s for s in seconds if s["harness"] == info["harness"] and s["driver"] == info["driver"]
                             and (info["harness"] is not None or _same_folder(s["home"], info["home"]))), None)
                if same is None:
                    row["instanceId"] = hub_instance_id(aid)
                    seconds.append(row)
                else:
                    row["instanceId"] = same["instanceId"]
                    same.setdefault("others", []).append(row)
            agents[aid] = row
        return defaults, seconds, agents

    return read_scope.once(("chat_engines._accounts", str(storage.registry_dir()), assess_setup), _build)


# ── 엔진의 목록(계약 6c) ──────────────────────────────────────────────────────
_feedback: tuple[Optional[Path], float, dict[tuple[str, str], dict[str, Any]]] = (None, 0.0, {})


def instance_feedback(doc: dict[str, Any]) -> Optional[dict[str, Any]]:
    """그 에이전트가 도는 엔진 instance 의 최근 관측. 자격·스위치 판정을 바꾸지 않는다. Nabla 가 띄우는 하네스(DeepSeek) 위에 지은 에이전트는 그 하네스의 기본 에이전트가 받은
    관측을 함께 쓴다 - 같은 프로그램이 같은 키로 돌고, 엔진은 특화 에이전트의 instance 를 이 목록에 싣지 않는다(계약 6c)."""
    root, observed, instances = _feedback
    if not instances or root != storage.root() or time.monotonic() - observed > _FEEDBACK_TTL:
        return None
    if doc.get("enabled") is False:
        return None
    if roster.agent_class(doc) != roster.BASE:
        harness = harness_acp.get(_catalog_id(doc))
        rows = _accounts(assess_setup=False)[2].values() if harness is not None else ()
        return next((instances.get((row["instanceId"], row["driver"])) for row in rows if row["harness"] == harness.id), None)
    info = engine_driver(doc)
    driver = info["driver"]
    if driver is None:
        return None
    if info["home"] is None and info["harness"] is None:
        return instances.get((driver, driver))
    agent = _accounts(assess_setup=False)[2].get(doc.get("id"))
    return instances.get((agent["instanceId"], driver)) if agent else None


#: 엔진이 마지막 목록에서 일을 받지 못한다고 한 계정들(D906) - 엔진이 부르는 이름 → `{why, until}`
_closed: tuple[Optional[Path], float, dict[str, dict[str, Any]]] = (None, 0.0, {})


def closed_accounts() -> dict[str, dict[str, Any]]:
    """다 찼거나 회사가 거절해 어느 모델로도 일을 받지 못하는 계정들 - 로스터 id → `{why, until}`. 새로 묻지 않고, 들은 지 오래면 빈 것이다."""
    root, observed, instances = _closed
    if not instances or root != storage.root() or time.monotonic() - observed > _CLOSED_TTL:
        return {}
    return {aid: instances[row["instanceId"]] for aid, row in _accounts(assess_setup=False)[2].items() if row["instanceId"] in instances}


def _opt_text(value: Any, limit: int = _TEXT_MAX) -> Optional[str]:
    return chat_engine._text(value, limit) or None if isinstance(value, str) else None


def _iso_ts(value: Any) -> Optional[str]:
    text = _opt_text(value, 40)
    if not text:
        return None
    try:
        datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    return text


def _clean_usage_limits(raw: Any) -> Optional[dict[str, Any]]:
    """엔진 인스턴스의 `usageLimits` 를 검사해 읽은 시각과 유효한 창(id · label · usedPercent · resetsAt)만 남긴다."""
    if not isinstance(raw, dict) or raw.get("unavailable") is not None:
        return None
    checked_at = _iso_ts(raw.get("checkedAt"))
    raw_windows = raw.get("windows")
    if checked_at is None or not isinstance(raw_windows, list):
        return None
    windows: list[dict[str, Any]] = []
    for item in raw_windows[:32]:
        if not isinstance(item, dict):
            continue
        wid = _opt_text(item.get("id"), 80)
        label = _opt_text(item.get("label"), 120)
        used = item.get("usedPercent")
        if not wid or not label or isinstance(used, bool) or not isinstance(used, (int, float)):
            continue
        if not math.isfinite(used) or not 0 <= used <= 100:
            continue
        resets_raw = item.get("resetsAt")
        if resets_raw is None:
            resets_at = None
        else:
            resets_at = _iso_ts(resets_raw)
            if resets_at is None:
                continue
        entry: dict[str, Any] = {"id": wid, "label": label, "usedPercent": float(used)}
        if resets_at is not None:
            entry["resetsAt"] = resets_at
        windows.append(entry)
    if not windows:
        return None
    return {"checkedAt": checked_at, "windows": windows}


def _clean_listing(doc: Any) -> Optional[dict[str, Any]]:
    """엔진의 답을 읽는 꼴로 - 읽을 수 없는 줄은 버린다(넓히지 않는다). 답 자체가 객체가 아니면 None."""
    if not isinstance(doc, dict):
        return None
    drivers = []
    for row in doc.get("drivers") if isinstance(doc.get("drivers"), list) else []:
        if not isinstance(row, dict) or not isinstance(row.get("driver"), str) or not _ID_RE.fullmatch(row["driver"]):
            continue
        default = row.get("defaultInstanceId")
        drivers.append({"driver": row["driver"], "displayName": _opt_text(row.get("displayName"), 80) or DRIVER_NAMES.get(row["driver"], row["driver"]),
                        "defaultInstanceId": default if isinstance(default, str) and _ID_RE.fullmatch(default) else None,
                        "secondAccounts": row.get("secondAccounts") is True, "harnesses": row.get("harnesses") is True})
    instances = []
    for row in doc.get("instances") if isinstance(doc.get("instances"), list) else []:
        if not isinstance(row, dict) or not is_instance_id(row.get("instanceId")) or not isinstance(row.get("driver"), str):
            continue
        if row.get("kind") not in KINDS or not _ID_RE.fullmatch(row["driver"]):
            continue
        pending = row.get("pendingEnabled")
        usage_limits = _clean_usage_limits(row.get("usageLimits"))
        inst: dict[str, Any] = {
            "instanceId": row["instanceId"], "driver": row["driver"], "kind": row["kind"], "displayName": _opt_text(row.get("displayName"), 120),
            "enabled": row.get("enabled") is True, "installed": row.get("installed") is True, "version": _opt_text(row.get("version"), 64),
            "status": row.get("status") if row.get("status") in STATUSES else "unknown", "message": _opt_text(row.get("message")),
            "checkedAt": _opt_text(row.get("checkedAt"), 40),
            "auth": _opt_text(row.get("auth"), 40), "authEnded": row.get("authEnded") is True,
            "authLabel": _opt_text(row.get("authLabel"), 120), "signInInChat": row.get("signInInChat") is True,
            "running": row.get("running") is True, "listed": row.get("listed") is True,
            "pendingEnabled": pending if isinstance(pending, bool) else None,
        }
        if usage_limits is not None:
            inst["usageLimits"] = usage_limits
        closed = row.get("closed")
        if isinstance(closed, dict) and closed.get("why") in ("limit", "refused"):
            clean_closed: dict[str, Any] = {"why": closed["why"], "until": _iso_ts(closed.get("until"))}
            if closed.get("because") == "plan":
                clean_closed["because"] = "plan"
            inst["closed"] = clean_closed
        instances.append(inst)
    applied = doc.get("appliedRevision")
    return {"drivers": drivers, "instances": instances, "keepAwake": doc.get("keepAwake") if isinstance(doc.get("keepAwake"), bool) else None,
            "runningKnown": doc.get("runningKnown") is True, "appliedRevision": applied if isinstance(applied, str) and len(applied) <= 128 else None}


def tell_engine() -> None:
    """엔진에 에이전트와 엔진의 목록을 지금 읽으라고 한다(계약 6c). 엔진은 둘을 10초마다 읽으므로, 사람이 방금 만들거나 옮긴 에이전트에게 곧바로 말을 걸면 목록에 없거나 옛
    모습이라 거절된다. 저장한 라우트가 답하기 전에 부르므로, 사람이 답을 받을 때 Chat 도 새 모습이다. 저장소 잠금을 쥔 채 부르지 않는다 - 엔진이 그 목록을 Nabla 에게
    되묻는다. 엔진이 꺼졌거나 이 길을 모르는 판이어도 잘못이 아니다 - 다음 읽기가 대신한다."""
    from backend import engine_threads

    if engine_threads.configured():
        with contextlib.suppress(EngineError):
            engine_threads._call("POST", READ_LISTS_PATH, timeout=READ_LISTS_TIMEOUT)


def read_engine(timeout: float = LISTING_TIMEOUT) -> tuple[Optional[dict[str, Any]], Optional[EngineError]]:
    """(엔진의 목록, 못 읽은 까닭). 읽었으면 본 드라이버 · 추가 instance 를 기억한다(바뀌었을 때만 쓴다) - 엔진이 닿지 않을 때 `control_listing` 이 그것을 쓴다."""
    from backend import engine_threads

    global _closed, _feedback
    root = storage.root()
    try:
        listing = _clean_listing(engine_threads._call("GET", LISTING_PATH, timeout=timeout))
    except EngineError as exc:
        _feedback = _closed = (root, time.monotonic(), {})
        _note_usage_limits(None, root)
        return None, exc
    if listing is None:
        _feedback = _closed = (root, time.monotonic(), {})
        _note_usage_limits(None, root)
        return None, EngineError(502, "engine_bad_answer", "The chat engine answered in a shape Nabla does not read.")
    _feedback = (root, time.monotonic(), {
        (row["instanceId"], row["driver"]): {key: row[key] for key in ("checkedAt", "status", "installed", "auth", "kind")}
        for row in listing["instances"]
        if row["kind"] in ("default", "second", "harness") and row["enabled"] and row["listed"] and row["checkedAt"]
    })
    _closed = (root, time.monotonic(), {row["instanceId"]: row["closed"] for row in listing["instances"] if "closed" in row})
    _note_sign_ins([row for row in listing["instances"] if (row["instanceId"], row["driver"]) in _feedback[2]])
    _note_usage_limits(listing["instances"], root)
    drivers = [d["driver"] for d in listing["drivers"] if d["defaultInstanceId"] == d["driver"]]
    added = [{"instanceId": i["instanceId"], "driver": i["driver"]} for i in listing["instances"] if i["kind"] == "added"]
    known = {"drivers": drivers, "added": added, "names": listing_names(listing), "harnesses": takes_harnesses(listing)}

    _remember(known)
    return listing, None


def _remember(seen: dict[str, Any]) -> None:
    """본 것을 `known` 에 적는다 - 바뀌었을 때만 쓴다."""
    def change(doc: dict[str, Any]) -> bool:
        known = {**doc["known"], **seen}
        if doc["known"] == known:
            return False
        doc["known"] = known
        return True

    with contextlib.suppress(OSError, EngineError):      # 기억은 대신일 뿐이다 - 못 쓰거나 파일이 깨졌으면 덮지 않는다
        _write(change)


def _note_given(rows: list[dict[str, Any]], store: dict[str, Any]) -> None:
    """첫 계정에 붙은 이름을 적어 둔다(D884) - `display_name` 이 Agent Hub 와 같은 이름을 말하게."""
    given = {row["instanceId"]: row["displayName"] for row in rows if row["account"] == "default" and row["displayName"]}
    if given != store["known"]["given"]:
        _remember({"given": given})


def takes_harnesses(listing: dict[str, Any]) -> bool:
    """이 엔진이 `harness` 줄을 받는가(계약 6c 의 `drivers[].harnesses`) - D880 앞의 엔진은 그 칸이 없다."""
    return any(d["driver"] == harness_acp.DRIVER and d["harnesses"] for d in listing["drivers"])


def _note_sign_ins(rows: list[dict[str, Any]]) -> None:
    """엔진의 확인이 회사의 서버에서 들은 로그인의 끝을 상태 판정에 알린다(`ended_sign_ins`). 통과한 확인은 서버까지 묻는 Codex 의 것만 앞의 표시를 지운다."""
    told = [row for row in rows if row["authEnded"] or (row["driver"] == "codex" and row["status"] == "ready" and row["auth"] == "authenticated")]
    vendors = {driver: vendor for vendor, driver in chat_engine.DRIVERS.items()}
    homes = {s["instanceId"]: s["home"] for s in _accounts(assess_setup=False)[1]} if any(r["kind"] == "second" for r in told) else {}
    for row in told:
        vendor = vendors.get(row["driver"])
        folder = _default_home(vendor) if vendor and row["kind"] == "default" else homes.get(row["instanceId"])
        if vendor and folder:
            ended_sign_ins.note_check(vendor, folder, row["checkedAt"], ended=row["authEnded"])


def _note_usage_limits(rows: Optional[list[dict[str, Any]]], root: Path) -> None:
    """엔진이 읽은 Claude 인스턴스의 사용량 창을 `usage` 에 넘긴다. 엔진이 닿지 않았으면 활성 값을 비운다."""
    from backend import usage

    if rows is None:
        usage.note_engine_claude_limits(None, root=root)
        return
    claude_rows = [
        row for row in rows
        if row["driver"] == "claudeAgent" and row["kind"] in ("default", "second")
    ]
    homes = (
        {s["instanceId"]: s["home"] for s in _accounts(assess_setup=False)[1]
         if s["driver"] == "claudeAgent" and s["account"] == "second" and s["home"]
         and any(m["live"] for m in (s, *s.get("others", ())))}
        if any(r["kind"] == "second" for r in claude_rows) else {}
    )
    usage.note_engine_claude_limits(claude_rows, homes=homes, root=root)


def listing_names(listing: dict[str, Any]) -> dict[str, str]:
    """엔진 목록에서 읽은 instance 의 이름 - `engine_name` 이 읽는 표다(Agent Hub 와 Usage · Sessions 가 같은 표를 쓴다, 플랫폼 N7).
    기본 instance 는 그 드라이버의 `displayName`(instance 의 이름이 아니다 - Agent Hub 의 카드가 드라이버 이름을 그린다), 추가 instance 는 그 `displayName`,
    없으면 그 드라이버의 `displayName`. 둘째 계정(`hub-*`)의 이름은 Nabla 의 계정 이름표가 이기므로 로스터에서 그 계정이 사라졌을 때만 쓰는 대신이다.
    특화 에이전트(`nabla-*`)는 `_clean_listing` 이 이미 걸렀다."""
    drivers = {d["driver"]: d["displayName"] for d in listing["drivers"] if d["displayName"]}
    out = {d["defaultInstanceId"]: d["displayName"] for d in listing["drivers"] if d["defaultInstanceId"] == d["driver"] and d["displayName"]}
    for row in listing["instances"]:
        if row["kind"] == "default":
            continue
        name = row["displayName"] or (drivers.get(row["driver"]) if row["kind"] == "added" else None)
        if name:
            out[row["instanceId"]] = name
    return dict(sorted(out.items()))


def engine_name(instance_id: str, driver: str, account: str, names: dict[str, str], second_name: Optional[str] = None) -> str:
    """엔진 instance 의 사람이 읽는 이름 - 규칙은 이 하나다(Agent Hub 의 `owner_listing` · Usage 와 Sessions 의 `display_name`, 플랫폼 N7).
    계정에 붙은 이름표(`_second_name`), 엔진 목록에서 읽은 이름(`listing_names`), 그 드라이버의 이름, Nabla 의 드라이버 표, 그 id 차례다.
    지운 특화 에이전트의 instance 는 id 를 낱말로 읽는다(`chat_engine.gone_agent_name`)."""
    if account in ("default", "second", "harness") and second_name:
        return second_name
    known = names.get(instance_id) or names.get(driver) or DRIVER_NAMES.get(driver)
    return known or (chat_engine.gone_agent_name(instance_id) if instance_id.startswith(chat_engine.NABLA_INSTANCE_PREFIX) else instance_id)


_KNOWN_SEEN: tuple[Any, dict[str, Any]] = (None, {"names": {}, "added": {}})


def _known() -> dict[str, Any]:
    """마지막으로 본 엔진 목록의 이름과 추가 instance 의 드라이버 `{names, added}` - 파일이 바뀌지 않았으면 다시 읽지 않는다(Usage 의 한 읽기가 엔진 턴마다 부른다)."""
    global _KNOWN_SEEN
    path = _store_path()
    try:
        stat = path.stat()
    except OSError:
        return {"names": {}, "added": {}}
    mark = (str(path), stat.st_mtime_ns, stat.st_size)
    if _KNOWN_SEEN[0] != mark:
        store, problem = store_state()
        if problem is not None:
            return {"names": {}, "added": {}}
        known = store["known"]
        _KNOWN_SEEN = (mark, {"names": {**known["names"], **known["given"]}, "added": {a["instanceId"]: a["driver"] for a in known["added"]}})
    return _KNOWN_SEEN[1]


class InstanceReader:
    """한 읽기 안에서 쓰는 엔진 instance 의 이름(`name` = `display_name`)과 그 계정의 에이전트(`agent`). instance 마다 이름을 한 번만 짓고, 로스터(`_accounts`)는
    둘째 계정(`hub-*`)의 이름이나 에이전트를 처음 물을 때 한 번만 읽는다. Usage 의 한 읽기는 엔진 턴마다, Sessions 의 한 읽기는 줄마다 이름을 묻는다 - 둘째 계정의 턴마다
    로스터 전체를 읽으면 수백 턴에 수십 초가 든다(플랫폼 N7 수정 2). 읽기 하나가 끝나면 버린다(다음 읽기는 바뀐 로스터 · 표를 다시 본다)."""

    def __init__(self) -> None:
        self._named: dict[str, str] = {}

    @cached_property
    def _roster(self) -> tuple[dict[str, dict[str, Any]], dict[str, str]]:
        _defaults, seconds, agents = _accounts(assess_setup=False)
        owners: dict[str, str] = {}
        for aid, row in sorted(agents.items(), key=lambda item: not item[1]["live"]):
            if row["instanceId"]:
                owners.setdefault(row["instanceId"], aid)
        return {s["instanceId"]: s for s in seconds}, owners

    def agent(self, instance: str) -> Optional[str]:
        """그 instance 의 계정을 쓰는 설치된 에이전트의 로스터 id - 여럿이면 켜진 것, 그 가운데 로스터의 앞 편이다. 없으면 None 이다."""
        return self._roster[1].get(instance)

    def name(self, instance: Any) -> str:
        if not isinstance(instance, str) or not instance:
            return ""
        if instance in self._named:
            return self._named[instance]
        second = self._roster[0].get(instance) if instance.startswith(HUB_PREFIX) else None
        known = _known()
        if second is not None:
            out = engine_name(instance, second["driver"], second["account"], known["names"], _hub_name(second))
        else:
            added = known["added"].get(instance)
            out = engine_name(instance, added or instance, "added" if added else "default", known["names"])
        self._named[instance] = out
        return out


def display_namer() -> Callable[[Any], str]:
    """한 읽기 안에서 여러 번 부르는 `display_name`(`InstanceReader`)."""
    return InstanceReader().name


def display_name(instance: Any) -> str:
    """엔진 provider instance 의 사람이 읽는 이름 - Usage 의 Agent 칸과 Workspace Sessions 의 Agent 칸이 읽는 하나이고, Agent Hub 가 그 instance 에 그리는
    이름과 같다(같은 `engine_name` · 같은 표 - 마지막으로 본 엔진 목록, 플랫폼 N7). 둘째 계정(`hub-*`)은 로스터의 그 계정 이름표다. instance 를 모르면
    빈 글이다(화면이 `An agent` 로 쓴다). 엔진을 부르지 않는다 - 표는 엔진의 읽기(`GET /engines`)와 Agent Hub 의 읽기가 늘 새로 적는다.
    이름을 여러 번 묻는 읽기는 `display_namer()` 하나를 만들어 쓴다(로스터를 한 번만 읽는다)."""
    return display_namer()(instance)


# ── 엔진이 읽는 목록(계약 4.8) ────────────────────────────────────────────────
def _switch(store: dict[str, Any], iid: str, default: bool, *, problem: Optional[str] = None) -> bool:
    if problem is not None:
        return False
    row = store["engines"].get(iid)
    return row["enabled"] if row is not None else default


def _managed_without_agent(driver: str, defaults: dict[str, list[dict[str, Any]]]) -> bool:
    """엔진이 스스로 깔 수 있는 드라이버(`MANAGED_INSTALL_DRIVERS`)인데 로스터에 그 기본 instance 의 에이전트가 하나도 없는가 - 그 줄은 스위치만 본다(기본 꺼짐)."""
    return driver in MANAGED_INSTALL_DRIVERS and not defaults.get(driver)


def _engine_row(iid: str, driver: str, account: str, on: bool, members: list[dict[str, Any]],
                *, name: Optional[str] = None, home: Optional[str] = None) -> dict[str, Any]:
    live = [a for a in members if a["live"]]
    refusal = None
    if on and live and all(a["setup"] and not a["ended"] for a in live):
        # 같은 instance 를 쓰는 로스터 편 중 하나라도 준비됐으면 그 instance 는 열어 둔다. 회사의 서버가 끝낸 로그인도 열어 둔다 - 끄면 그 대화가 까닭 없이
        # 다른 제공자로 옮겨 가고, 엔진이 다시 확인하지도 않는다. 켜 두면 Chat 이 로그아웃과 `Sign in` 을 보인다.
        refusal = next((a["setup"] for a in live if a["setup"]["code"] == "not_installed"), live[0]["setup"])
    row = {"instanceId": iid, "driver": driver, "displayName": name, "homePath": home,
           "enabled": on and refusal is None, "account": account}
    if refusal is not None:
        row["refusal"] = refusal
    return row


def _rows(store: dict[str, Any], listing: Optional[dict[str, Any]], *, problem: Optional[str] = None,
          accounts: Optional[tuple[dict[str, list[dict[str, Any]]], list[dict[str, Any]], dict[str, dict[str, Any]]]] = None) -> list[dict[str, Any]]:
    """`GET /engines` 의 줄들(계약 4.8) - 기본 instance 마다 하나, 둘째 계정마다 하나, 추가 instance 마다 하나.
    스위치 파일이 읽히지 않으면(`problem`) 모두 꺼짐으로 닫는다. 이미 지은 `_accounts()` 를 받으면 로스터를 다시 읽지 않는다."""
    defaults, seconds, _ = accounts if accounts is not None else _accounts()
    if listing is not None:
        drivers = [d["driver"] for d in listing["drivers"] if d["defaultInstanceId"] == d["driver"]]
        added = [{"instanceId": i["instanceId"], "driver": i["driver"]} for i in listing["instances"] if i["kind"] == "added"]
        harnesses = takes_harnesses(listing)
    else:
        drivers = store["known"]["drivers"] if store["known"]["drivers"] is not None else list(DEFAULT_DRIVERS)
        added, harnesses = store["known"]["added"], store["known"]["harnesses"]
    rows: list[dict[str, Any]] = []
    for driver in drivers:
        members = defaults.get(driver, [])
        if driver in ENGINE_ONLY or _managed_without_agent(driver, defaults):
            on = _switch(store, driver, False, problem=problem)
        else:
            on = any(a["live"] for a in members) and _switch(store, driver, True, problem=problem)
        rows.append(_engine_row(driver, driver, "default", on, members, name=_first_name(members)))
    for second in seconds:
        harness = harness_acp.get(second["harness"])
        if harness is not None and not harnesses:
            continue
        members = [second, *second.get("others", [])]
        iid = second["instanceId"]
        on = any(a["live"] for a in members) and _switch(store, iid, True, problem=problem)
        rows.append(_engine_row(iid, second["driver"], second["account"], on, members, name=_hub_name(second), home=second["home"]))
        if harness is not None:
            rows[-1].update(harness=harness.id, launch=harness_acp.launch(harness))
    taken = {row["instanceId"] for row in rows}
    for one in added:
        iid = one["instanceId"]
        if iid in taken or iid.startswith(HUB_PREFIX):
            continue
        taken.add(iid)
        rows.append({"instanceId": iid, "driver": one["driver"], "displayName": None, "homePath": None,
                     "enabled": _switch(store, iid, False, problem=problem), "account": "added"})
    return rows


@read_scope.scoped
def chat_installed() -> list[dict[str, Any]]:
    """계약 4.1 의 `installed` - 로스터의 설치된(기본) 에이전트마다 `{agentId, name, instanceId, driver, refusal}` 한 줄, 로스터 차례다(D691 - Chat 의
    Agents 탭이 Agent Hub 를 비춘다). `instanceId` 는 그 줄을 고르면 고르는 엔진 instance 이고 Nabla 가 그 instance 를 엔진에 실을 때(`_rows`)만 선다.
    `driver` 는 로고의 드라이버다. 엔진은 이 줄을 등록하지 않는다 - `nabla-*` instance 를 등록하는 `agents` 와 다른 칸이다.

    엔진이 4.1 을 부르는 중이라 엔진을 되부르지 않고(`read_engine` 은 엔진의 `GET /api/nabla/engines` 를 부른다) 마지막으로 본 드라이버로 줄을 짓는다.
    스위치 파일이 읽히지 않으면 `_rows` 가 모두 꺼짐으로 닫으므로 모든 줄이 거절이고, 그 까닭은 "켜라" 가 아니라 그 파일이다(`settings_unreadable` - 그 파일이
    고쳐질 때까지 Agent Hub 의 스위치는 409 로 거절된다). 로스터는 한 번만 읽는다(`_accounts()` 를 `_rows` 와 나눠 쓴다)."""
    store, problem = store_state()
    accounts = _accounts()
    _refresh_blocked_accounts(accounts)
    sent = {row["instanceId"]: row for row in _rows(store, None, problem=problem, accounts=accounts)}
    out = []
    for agent in accounts[2].values():
        row = sent.get(agent["instanceId"]) if agent["instanceId"] else None
        out.append({"agentId": agent["agentId"], "name": agent["name"], "instanceId": row["instanceId"] if row else None,
                    "accountVersion": chat_engine.account_version(agent["agentId"], agent["driver"], agent["agentId"], (row or {}).get("homePath")),
                    "driver": agent["driver"],
                    "refusal": agent["refusal"] or _installed_refusal(agent, row, problem, store["known"]["harnesses"])})
    return out


def _installed_refusal(agent: dict[str, Any], row: Optional[dict[str, Any]], problem: Optional[str],
                       harnesses: Optional[bool]) -> Optional[dict[str, str]]:
    """엔진 칸이 맞는 설치된 에이전트가 Chat 에서 돌지 못하는 까닭 - 꺼진 로스터 에이전트, Nabla 가 싣지 않는 instance(마지막으로 본 엔진 목록에 그 드라이버의
    기본 instance 가 없다), 읽히지 않는 스위치 파일, Agent Hub 가 끈 instance, 설치와 로그인 차례다. 돌 수 있으면 None."""
    from backend import engine_threads

    if not agent["live"]:
        return chat_engine._refusal("disabled", chat_engine.BASIC_OFF)
    if row is None:
        return _no_engine(agent, harnesses)
    if problem is not None:
        return chat_engine._refusal("settings_unreadable", _STORE_UNREADABLE_MESSAGE)
    if not row["enabled"] and "refusal" not in row:         # 사람이 끈 편은 로그인보다 그 스위치가 먼저다 - Chat 이 로그인하라고 되풀이하지 않는다
        return chat_engine._refusal("disabled", engine_threads.NO_INSTANCE_ON)
    return agent["setup"]


def _no_engine(agent: dict[str, Any], harnesses: Optional[bool]) -> dict[str, str]:
    """이 Chat 판의 엔진 목록에 그 instance 가 없는 까닭 - Nabla 가 띄우는 하네스는 드라이버가 없는 것이 아니라 엔진이 옛 판이거나(`harnesses` 가 거짓)
    아직 한 번도 답하지 않은 것이다(None - 앱을 처음 켠 몇 초)."""
    if agent["harness"]:
        return chat_engine._refusal("engine_starting", STARTING_WHY) if harnesses is None else chat_engine._refusal("engine_outdated", OLD_ENGINE_WHY)
    return chat_engine._refusal("unsupported_base", TEAMS_ONLY_WHY)


def _hub_name(row: dict[str, Any]) -> str:
    """`hub-*` instance 의 이름 - 하네스는 그 에이전트의 이름이고, 둘째 계정은 제품과 계정 이름표다."""
    return row["name"] if row["harness"] is not None else _second_name(row)


def _first_name(members: list[dict[str, Any]]) -> Optional[str]:
    """기본 instance 의 이름 - 사람이 그 계정에 이름표를 붙였을 때만 둘째 계정과 같은 꼴이다(D884). 없으면 엔진이 제 이름을 쓴다. 같은 계정의 등록이 여럿이면
    이름표가 없는 편이 하나라도 있을 때 CLI 의 이름 그대로다."""
    here = [a for a in members if a["live"]] or members
    return _second_name(here[0]) if here and all(a["label"] for a in here) else None


def _second_name(second: dict[str, Any]) -> str:
    """둘째 계정 instance 의 이름 - `Claude Code (work)` 꼴(계약 4.8 의 보기). 괄호 안은 계정 이름표, 없으면 로스터 이름에서 앞의 제품 이름을 뗀 것이다.
    괄호가 늘 닫히도록 안쪽을 먼저 자른다(120자)."""
    product = PRODUCT_NAMES.get(second["driver"]) or DRIVER_NAMES.get(second["driver"], second["driver"])
    inner = (second.get("label") or "").strip()
    if not inner:
        inner = second["name"]
        for prefix in (product, DRIVER_NAMES.get(second["driver"], "")):
            rest = inner[len(prefix):].strip(" ·-:()") if prefix and inner.lower().startswith(prefix.lower()) else ""
            if rest:
                inner = rest
                break
    return f"{product} ({inner[:120 - len(product) - 3].rstrip()})"


@read_scope.scoped
def control_listing(listing: Any = None) -> dict[str, Any]:
    """`GET /api/connections/{conn}/engine/engines` 의 답 `{revision, engines, keepAwake}`(계약 4.8). 엔진의 목록을 다시 읽어 추가 instance 를 싣고, 못 읽으면
    마지막으로 본 것을 싣는다. 판(`revision`)은 줄과 `keepAwake` 의 지문이라 어느 스위치가 바뀌어도 바뀐다. 스위치 파일이 읽히지 않으면 모두 꺼짐이다."""
    if listing is None:
        listing, _ = read_engine()
    store, problem = store_state()
    accounts = _accounts()
    _refresh_blocked_accounts(accounts)
    rows = _rows(store, listing, problem=problem, accounts=accounts)
    _note_given(rows, store)
    body = {"engines": rows, "keepAwake": store["keep_awake"]}
    data = json.dumps(body, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return {"revision": hashlib.sha256(data.encode("utf-8")).hexdigest()[:16], **body}


# ── Agent Hub 의 목록과 스위치(주인 라우트) ───────────────────────────────────
@read_scope.scoped
def owner_listing() -> dict[str, Any]:
    """`GET /api/engine/engines` - Agent Hub 의 카드 · 상세가 읽는 한 벌. 계정 폴더 경로는 싣지 않는다.

    `{engine: {state, code, message}, runningKnown, keepAwake, appliedRevision, engines: [{instanceId, driver, account, name, useInChat, enabled, agents,
    engineOnly, instance}], agents: {로스터 id: {instanceId, driver, account, refusal, useInChat}}}` - `useInChat` 은 Agent Hub 의 스위치, `enabled` 는 Nabla 가
    엔진에 싣는 값(로스터 에이전트가 없거나 꺼졌으면 스위치가 켜져 있어도 거짓)이고, `instance` 는 엔진이 알린 그 instance 의 상태(못 읽었으면 null)다."""
    listing, problem = read_engine()
    store, store_problem = store_state()
    accounts = _accounts()
    _refresh_blocked_accounts(accounts)
    defaults, _, agents = accounts
    rows = _rows(store, listing, problem=store_problem, accounts=accounts)
    _note_given(rows, store)
    by_instance = {i["instanceId"]: i for i in (listing or {}).get("instances", [])}
    # 이름표 - 지금 읽은 목록, 못 읽었으면 마지막으로 본 것(Usage · Sessions 의 `display_name` 과 같은 표 · 같은 `engine_name`)
    names = listing_names(listing) if listing is not None else store["known"]["names"]
    harnesses = takes_harnesses(listing) if listing is not None else store["known"]["harnesses"]
    engines = []
    for row in rows:
        iid, driver = row["instanceId"], row["driver"]
        members = [a["agentId"] for a in agents.values() if a["instanceId"] == iid]
        # 로스터에 에이전트가 없는 엔진 관리 설치(Antigravity)는 엔진 전용 줄이다 - Providers 의 Other providers 가 그 스위치를 싣는다(구독 줄은 로스터의 등록이다)
        managed = row["account"] == "default" and _managed_without_agent(driver, defaults)
        default_on = (row["account"] == "default" and driver not in ENGINE_ONLY and not managed or row["account"] in ("second", "harness"))
        instance = by_instance.get(iid)
        engines.append({"instanceId": iid, "driver": driver, "account": row["account"],
                        "name": engine_name(iid, driver, row["account"], names, row["displayName"]),
                        "useInChat": _switch(store, iid, default_on, problem=store_problem), "enabled": row["enabled"], "agents": members,
                        "engineOnly": row["account"] == "added" or driver in ENGINE_ONLY or managed, "instance": instance})
        if "refusal" in row:
            engines[-1]["refusal"] = row["refusal"]
    shown = {e["instanceId"] for e in engines}
    hermes_engine = next(
        (e for e in engines
         if e.get("driver") == "hermes"
         or (e.get("driver") == "acpRegistry" and e.get("account") == "added"
             and ("hermes" in str(e.get("instanceId") or "").lower() or "hermes" in str(e.get("name") or "").lower()))),
        None,
    )
    out_agents = {}
    for aid, a in agents.items():
        iid = a["instanceId"]
        driver = a["driver"]
        account = a["account"]
        refusal = a["refusal"]
        if iid is None and hermes_engine is not None and (aid == "hermes" or aid.startswith("hermes-")):
            iid = hermes_engine["instanceId"]
            driver = hermes_engine["driver"]
            account = hermes_engine["account"]
            refusal = None
        # 드라이버 표에는 있지만 이 Chat 판의 엔진에 없는 instance(엔진 목록에 그 드라이버가 없다)는 Chat 에서 돌지 못한다 - 4.1 `installed` 와 같은 까닭(`_installed_refusal`)이다
        missing = None if iid in shown else _no_engine(a, harnesses)
        out_agents[aid] = {"instanceId": iid if iid in shown else None, "driver": driver, "account": account,
                           "refusal": refusal or missing or a["setup"],
                           "live": a["live"], "useInChat": _switch(store, iid, True, problem=store_problem) if iid else False}
    if listing is not None:
        state = {"state": "ready", "code": None, "message": None}
    else:
        state = {"state": "not_configured" if problem is not None and problem.code == "engine_not_configured" else "unreachable",
                 "code": problem.code if problem is not None else None, "message": problem.message if problem is not None else None}
    return {"engine": state, "runningKnown": bool(listing and listing["runningKnown"]), "keepAwake": store["keep_awake"],
            "appliedRevision": (listing or {}).get("appliedRevision"), "engines": engines, "agents": out_agents}


@repository_edit.serialized
def set_switch(instance_id: str, body: Any) -> dict[str, Any]:
    """`PUT /api/engine/engines/{instanceId}` - `{enabled}`. 지금 목록에 선 instance(기본 · 둘째 계정 · 추가)만 받는다. 끄기는 늘 된다(엔진이 도는 턴이 끝난 뒤
    적용한다 - 계약 8a). 답은 주인 목록 한 벌이다."""
    if not isinstance(body, dict) or set(body) != {"enabled"} or not isinstance(body.get("enabled"), bool):
        raise chat_engine._invalid("Send enabled as true or false")
    if not is_instance_id(instance_id):
        raise EngineError(404, "not_found", "Chat has no agent with this id")
    store, store_problem = store_state()
    _require_readable(store_problem)
    listing, _ = read_engine()
    rows = {row["instanceId"]: row for row in _rows(store, listing)}
    if instance_id not in rows:
        raise EngineError(404, "not_found", "Chat has no agent with this id")
    if body["enabled"] and rows[instance_id]["account"] in ("default", "second", "harness") and rows[instance_id]["driver"] not in ENGINE_ONLY:
        _, _, agents = _accounts()
        members = [a for a in agents.values() if a["instanceId"] == instance_id]
        if not any(a["live"] for a in members):
            if members:
                raise EngineError(409, "agent_off", "Turn this agent on in Agent Hub first")
            if rows[instance_id]["driver"] not in MANAGED_INSTALL_DRIVERS:
                raise EngineError(409, "no_agent", "Add this agent in Agent Hub before you use it in Chat")
    enabled = body["enabled"]

    def put(doc: dict[str, Any]) -> None:
        doc["engines"][instance_id] = {"enabled": enabled}

    _write(put)
    from backend import usage

    usage.notify_poll_config_changed()
    return owner_listing()


def set_keep_awake(body: Any) -> dict[str, Any]:
    """`PUT /api/engine/keep-awake` - `{enabled}`. 데스크톱 셸의 Power 스위치(keep the computer awake while agents work)를 비춘다 - 엔진은 이 값을 자기
    `keepAwakeWhileAgentsWork` 로 옮긴다(계약 4.8). 스위치가 없는 판(웹)은 부르지 않고 값은 null 로 남아 엔진이 제 값을 둔다."""
    if not isinstance(body, dict) or set(body) != {"enabled"} or not isinstance(body.get("enabled"), bool):
        raise chat_engine._invalid("Send enabled as true or false")
    enabled = body["enabled"]

    def put(doc: dict[str, Any]) -> bool:
        if doc["keep_awake"] is enabled:
            return False
        doc["keep_awake"] = enabled
        return True

    doc = _write(put)
    return {"keepAwake": doc["keep_awake"]}
