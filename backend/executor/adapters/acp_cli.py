"""ACP 어댑터 — ACP(Agent Client Protocol)를 말하는 에이전트를 **선언만으로** 붙인다(D135).

범용 외부 CLI 어댑터(`external_cli`, D62)의 형제다. 그쪽은 프롬프트를 argv 로 넘기고 stdout 의 글을 답으로 읽는다. 이쪽은
에이전트를 ACP 서버로 띄워(`kimi acp`·`grok agent stdio`·`opencode acp`·`hermes acp` …) 세션을 열고 프롬프트를 보낸다. 얻는 것은 넷이다.

1. **노드의 MCP 서버가 닿는다** — `session/new` 의 `mcpServers` 로 싣는다. argv 어댑터로는 이 에이전트들에 노드 MCP 를 줄 길이 없었다.
2. **승인 요청에 노드의 권한 단으로 답한다** — 에이전트가 `session/request_permission` 으로 물으면 `decide` 가 답한다.
3. **세션을 id 로 다시 연다** — `session/resume`(이력 재생 없음) 또는 `session/load`.
4. **도구 호출·생각·답이 구조로 온다** — 화면의 진행 표시와 기록의 실행 사실(`native`)이 거기서 나온다.

registry 엔트리의 선언(`acp`):

    "acp": {
      "args": ["agent", ["-m", "{model}"], ["--reasoning-effort", "{effort}"], "stdio"],
      "env": {"NAME": "value"},
      "family": "grok",
      "modes": {"plan": "plan"},
      "new_meta": {"edits": {"yoloMode": false}},
      "permission_levels": {"full": "enforced", "edits": "enforced", "plan": "partial"},
      "usage_path": "_meta.usage"
    }

- `args`(필수) — 명령 뒤의 argv. 문자열은 그대로 가고, **리스트는 묶음**이라 그 안의 자리표시(`{model}`·`{effort}`·`{emptydir}`)에
  값이 없으면 통째로 빠진다. argv 에 `{model}`·`{effort}` 자리가 없으면 그 값은 세션 설정으로 보낸다.
- `family` — 격리 모드에서 쓸 격리 홈의 가족(`kimi`·`grok`·`hermes`·`opencode` …, 벤더 어댑터와 같은 격리 환경). 없으면 `clean_env` 만.
- `isolate_home` — 격리 모드에서 HOME 도 빈 폴더로 바꾼다. kimi 는 ACP 모드에서 `--skills-dir` 를 읽지 않아 개인 스킬을 막을
  길이 이것뿐이다(2026-09-28 실측).
- `modes` — 노드 권한 → 세션 모드 id. 적힌 모드를 에이전트가 광고하지 않으면 호출이 실패한다(다른 모드로 조용히 돌지 않는다).
- `new_meta` — 노드 권한 → `session/new` 의 `_meta`(벤더 확장. grok 의 `yoloMode` 가 사용자 설정의 자동 승인을 세션 단위로 끈다).
- `permission_levels` — 그 에이전트에서 **실측한** 강제 수준. 없는 단은 `partial` 이다. 설계 대화(Del)의 자동 배정은 plan 이
  `enforced` 이고 격리 홈(`family`·`isolate_home`)이 있는 엔트리만 스스로 고른다(`guards_plan_for`) — 사람은 무엇이든 고를 수 있다.
- `asks_all_tools` — 권한 단(`full`·`edits`·`plan`) → bool. 그 단에서 셸 명령·파일 쓰기·삭제를 각각 시켜
  모든 행동 전에 `session/request_permission`이 오는지 실측했을 때만 True를 적는다. `permission_levels.enforced`와
  다른 선언이며 없는 단은 False다. 아직 잰 엔트리가 없어 현재는 모두 노드 시작 승인과 도구 승인을 함께 받는다.
- `usage_path` — 표준 `usage` 가 없을 때 프롬프트 응답에서 사용량을 읽을 점 경로.
- `auth_method` · `authenticate` — 세션 열기가 `auth_required` 이면 한 번 인증하고 다시 연다(D711 U10). 방법은 `auth_method`
  이거나 에이전트가 광고한 `agent` 방법 중 첫째이고, `authenticate: false` 면 인증하지 않고 실패한다.

판은 1 · 2 를 받는다 — 협상과 v2 모양은 `acp_wire` 가 맡고 이 모듈은 v1 모양만 본다.

⚠️ **권한은 에이전트가 물을 때만 걸린다.** 프로토콜에 "이 세션은 읽기 전용" 을 선언하는 칸이 없다 — 묻지 않고 실행하는 에이전트
(opencode 의 build 모드, 자동 승인을 켠 grok)에는 `decide` 가 불리지 않는다. 그래서 강제 수준은 어댑터가 아니라 **엔트리가**
말하고(`permission_levels`), 묻게 만드는 설정(`modes`·`new_meta`)도 엔트리에 있다. 값은 2026-09-28 에
이 기계에서 쟀고 grok 은 2026-12-25 에 다시 쟀다(분야 10, D862). grok 은 벤더 자신의 거절 규칙을 함께 건다(`_grok_limits`) - 엔트리에 적지 않는다: 손으로 고친 행에서
그 칸이 빠지면 제한 없이 떴다.

`decide` 의 규칙(도구의 `kind` 로 가른다 — 경로는 승인 요청 뒤에 오는 에이전트가 있어 kind 가 먼저다):

| 권한 | 허용 | 거절 |
|---|---|---|
| `full` | 전부 | - |
| `edits` | 읽기(`read`·`search`·`think`·`fetch`), 작업 폴더 **안**의 편집(`edit`·`delete`·`move`) | 명령(`execute`)·모드 바꾸기·그 밖(MCP 도구 포함), 폴더 밖이거나 경로를 모르는 편집 |
| `plan` | 읽기 | 나머지 전부 |

같은 도구를 거듭 거절당하고도 다시 묻는 에이전트는 턴을 끊는다(`REFUSAL_LIMIT`) — kimi 의 plan 모드가 plan 종료 승인을
상한 시간까지 되물었다(2026-09-28 실측, 200초).

`AdapterResult` 계약은 다른 어댑터와 같다: 던지지 않는다, 실패는 `text=""`·`ok=False`·`error`. 턴이 `end_turn` 이 아닌 까닭으로
끝나면(`max_tokens`·`refusal`·`cancelled`·`max_turn_requests`) 글이 있어도 답이 아니다(D116).
"""
from __future__ import annotations

import asyncio
import contextlib
import copy
import json
import re
import shlex
import shutil
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Awaitable, Callable, Optional

from backend import folder_trust, harness_acp, harness_launch, opencode_cli, safepath, spend_gate, storage
from backend.adapter_trace import InvocationTrace, error_kind
from backend.executor import acp, step_clock
from backend.executor.adapters import acp_wire, grok_settings, progress
from backend.executor.adapters.anthropic_api import AnthropicAdapter, MessagesRelay
from backend.executor.adapters.base import (
    COST_BOUND_UNAVAILABLE, DEFAULT_PERMISSION, PERMISSION_ENFORCEMENT, Adapter, AdapterResult, network_of, placeholders_in,
    substitute_placeholders)
from backend.executor.adapters.cli_common import (
    clean_env, dig_path as _dig, grok_env, positive_int as _whole, preamble_prompt)
from backend.executor.adapters.isolation import (
    INHERIT, SOURCE_ENV_FAMILIES, grok_binary, harness_mode_of, home_name, isolation_env, kept_sessions, person_grok_home)
from backend.executor.adapters.progress_redaction import ProgressRedactor
from backend.single import fanout_limits, native_fanout
from backend.spend_guard import guard_of

#: 단계별 상한(초) — 노드의 `timeout_seconds` 는 호출 전체의 상한이고 이것들은 그 안에서 더 짧게 건다
HANDSHAKE_TIMEOUT = 60.0
SESSION_TIMEOUT = 120.0
DIAL_TIMEOUT = 30.0
#: 프롬프트 요청을 stdin 파이프로 보내는 상한(초) — 무제한 노드여도 입력을 안 읽는 에이전트 앞에서 멈추지 않는다
PROMPT_SEND_TIMEOUT = 30.0
#: 그만두라고 말한 뒤 턴이 닫히기를 기다리는 시간(초) — 채팅 엔진의 `defaultCancelTimeout` 과 같은 값이다
CANCEL_GRACE = 15.0
#: 취소 알림(`session/cancel`) 송신 상한(초) — 입력을 안 읽는 에이전트에는 짧게 끊고 바로 프로세스를 거둔다
CANCEL_SEND_TIMEOUT = 2.0
#: 오류 문구에 싣는 stderr 꼬리의 길이(가린 뒤)
_ERROR_TAIL = 300
#: 같은 도구의 승인 요청을 이만큼 거절했는데 또 물으면 턴을 끊는다
REFUSAL_LIMIT = 3
#: 진행 이벤트 한 줄의 상한 — 벤더 어댑터가 접어 내는 생각 줄(`progress.THINK_CHARS`)과 같은 값
_LINE_CAP = 200

_READ_KINDS = frozenset({"read", "search", "think", "fetch"})
_EDIT_KINDS = frozenset({"edit", "delete", "move"})
#: 도구 인자에서 경로를 찾을 키(벤더마다 다르다)
_PATH_KEYS = ("path", "file_path", "filePath", "notebook_path", "target_file", "absolute_path", "filename")
_STOPPED = {
    "max_tokens": "the answer was cut off at the token limit",
    "max_turn_requests": "the agent reached its request limit for one turn",
    "refusal": "the agent refused to continue",
    "cancelled": "the turn was cancelled",
}

#: 이 판부터 `grok agent stdio` 가 거절 규칙(`--deny`)을 듣는다. 1.0.13 은 받기만 하고 무시해, plan 이 묻지 않고 작업 폴더 밖에 폴더를 만들었다(2026-12-25 실측 1.0.13 · 1.0.116 · 2.0.25)
_GROK_LIMITS_SINCE = (1, 0, 116)

Ask = Callable[[str, str, dict, float], Awaitable[dict]]


class _Stalled(Exception):
    """에이전트가 한 단계에 답하지 않았다(노드의 상한은 아직 남았다)."""


class _SignInFailed(Exception):
    """`auth_required` 뒤의 인증을 부를 수 없거나 실패했다."""


class _NotStarted(Exception):
    """에이전트를 띄우지 않은 까닭 - 그 글이 곧 오류다."""


def _clip(text: str, cap: int) -> str:
    """긴 글을 **가운데서** 줄인다. 도구의 제목과 경로는 끝에 파일 이름이 있다 — 앞만 남기면 무엇이 거절됐는지가 잘린다
    (임시 폴더처럼 경로가 긴 자리에서 `…\\ws\\hello.t` 가 됐다)."""
    if len(text) <= cap:
        return text
    head = (cap - 1) // 2
    return text[:head] + "…" + text[len(text) - (cap - 1 - head):]


def _client_info() -> dict[str, str]:
    from backend.version import app_version  # 판의 정본 한 곳(D145) — 설치 메타데이터가 없는 실행에서도 돈다

    return {"name": "nabla", "title": "Nabla", "version": app_version()}


def _argv(template: Any, values: dict[str, Optional[str]]) -> Optional[list[str]]:
    """`acp.args` → argv. 문자열 항목의 자리표시에 값이 없으면 None(띄울 수 없다), 리스트 항목(묶음)은 값이 없으면 빠진다.
    치환은 한 번에 한다 — 넣은 값 안의 `{…}` 를 다시 훑지 않는다(A-9)."""
    if not isinstance(template, list) or not template:
        return None
    out: list[str] = []
    for item in template:
        filled: Optional[list[str]] = []
        for raw in (item if isinstance(item, list) else [item]):
            text = str(raw)
            keys = placeholders_in(text, values)
            if any(not values.get(k) for k in keys):
                filled = None
                break
            filled.append(substitute_placeholders(text, values) if keys else text)
        if filled is None:
            if isinstance(item, list):
                continue
            return None
        out += filled
    return out


def _flat_args(template: Any) -> list[str]:
    """`acp.args` 의 글자 그대로(자리표시를 채우지 않는다) - 격리 홈이 argv 의 프로필 플래그(Hermes `--profile`)를 읽는 데만 쓴다."""
    return [str(a) for item in (template if isinstance(template, list) else [])
            for a in (item if isinstance(item, list) else [item])]


def acp_env(model_entry: dict[str, Any], *, isolated: bool, build_isolated: bool = True,
            node_spec: Optional[dict[str, Any]] = None) -> Optional[dict[str, str]]:
    """ACP 자식 환경. 격리 모드(불변식 7)에서는 벤더 어댑터·프로브와 같은 격리 홈을 쓰고(`acp.family`, 단 `agy-acp` 는
    print용 `isolated_antigravity_home()` 을 피하는 전용 `acp_isolated_env` 를 탄다), 개인 스킬을 HOME
    기준으로 찾는 에이전트는 HOME 도 빈 폴더로 바꾼다(`acp.isolate_home` — kimi). 상속 모드는 `clean_env` 뿐이다. 그 위에 `acp.env` 를 얹는다.
    격리 홈을 줄지는 `isolates_for` 가 정한다 — 서버의 자동 배정이 같은 판정을 읽는다.

    `build_isolated=False` 면 격리 홈을 만들어야 하는 갈래에서 None 이다 — 과금 판정(`agent_billing`, D527)은 폴더를 만들지 않는다
    (PR #294 리뷰 3회차 P1: 판정이 `cli.env` 로 Hermes 홈을 풀었지만 실제 ACP 실행은 이 환경 — `acp.env` — 으로 돈다).

    Hermes · OpenCode 가족(D721, `SOURCE_ENV_FAMILIES`)은 순서가 반대다 - `clean_env` + `acp.env` 로 실제 프로필을 찾은 뒤 그 위에 격리 홈을 얹는다
    (`acp.env` 의 `HERMES_HOME` 이 격리를 되돌리지 못하게). 그 격리 홈은 실제 프로필의 자격 · 모델 키를 잇기만 하므로 `build_isolated=False` 면
    원래 환경을 돌려준다 - 과금 판정이 읽는 프로필이 실행이 쓰는 자격과 같다.
    `node_spec` 은 Kimi 계정 폴더(D173 · D721, 세션이 `_account` 로 싣는다)를 읽는 데만 쓴다 - 상속 모드는 그 폴더를 `KIMI_CODE_HOME` 으로, 격리 모드는 그 폴더의
    자격을 잇는 계정별 격리 홈을 준다."""
    spec = model_entry.get("acp") if isinstance(model_entry.get("acp"), dict) else {}
    family = spec.get("family")
    selected = None
    if family == "kimi" and node_spec is not None:
        from backend.accounts import store as accounts

        selected = accounts.selected(node_spec, "kimi")
    if isolated and AcpCLIAdapter.isolates_for(model_entry) and family in SOURCE_ENV_FAMILIES:
        env = clean_env()
        for key, value in (spec.get("env").items() if isinstance(spec.get("env"), dict) else ()):
            env[str(key)] = str(value)
        if not build_isolated:
            return env
        return isolation_env(str(family), env=env, argv=_flat_args(spec.get("args")),
                             instance=(node_spec or {}).get("id"))
    if isolated and AcpCLIAdapter.isolates_for(model_entry):
        if not build_isolated:
            return None
        if family == "agy-acp":
            from backend.executor.adapters import antigravity_cli

            env = antigravity_cli.acp_isolated_env(spec)
        else:
            account = {"real": selected, "instance": accounts.isolated_instance(node_spec, selected)} if selected is not None else {}
            env = isolation_env(str(family) if family else None, empty_home=bool(spec.get("isolate_home")), **account)
    else:
        env = clean_env()
        if selected is not None:
            env["KIMI_CODE_HOME"] = str(selected)
        if family == "grok":
            grok_env(env)           # 격리 갈래는 `isolation_env` 가 싣는다. Remote Control 이 세는 것이 바로 이 `agent stdio` 라 상속 모드에도 끈다(D862)
    extra = spec.get("env")
    for key, value in (extra.items() if isinstance(extra, dict) else ()):
        env[str(key)] = str(value)
    return env


def preview_command(model_entry: dict[str, Any]) -> str:
    """등록 폼이 보여 줄 '이렇게 띄웁니다' 문자열 — 실행은 안 한다. 프롬프트는 argv 에 없다(세션으로 간다). 기본 모델로 부를 때의
    모양이라 값이 없는 묶음(강도 등)은 빠져 있다."""
    spec = model_entry.get("acp") if isinstance(model_entry.get("acp"), dict) else {}
    model = model_entry.get("cli_model")
    argv = _argv(spec.get("args"), {"model": None if model == "agent-default" else model, "effort": None,
                                    "emptydir": "<empty dir>"})
    return " ".join(shlex.quote(a) for a in [str(model_entry.get("command") or "<command>"), *(argv or [])])


def _mentions(template: Any, name: str) -> bool:
    flat = [a for item in (template if isinstance(template, list) else [])
            for a in (item if isinstance(item, list) else [item])]
    return any("{" + name + "}" in str(a) for a in flat)


def _title_path(title: Any) -> Optional[str]:
    """제목에 실린 절대 경로(grok 의 ``Write `C:\\…\\a.txt` ``, hermes 의 `Approve edit: C:\\…\\a.txt`). 없으면 None."""
    text = str(title or "")
    candidates = []
    if text.count("`") >= 2:
        candidates.append(text.split("`")[1])
    if ": " in text:
        candidates.append(text.split(": ", 1)[1])
    for candidate in candidates:
        candidate = candidate.strip()
        try:
            if candidate and Path(candidate).is_absolute():
                return candidate
        except (OSError, ValueError):
            continue
    return None


def _argument_paths(source: Any, depth: int = 0) -> list[str]:
    """도구 인자에서 경로를 찾는다 — 인자가 한 겹 안에 든 에이전트가 있다(hermes 의 `rawInput.arguments.path`)."""
    if not isinstance(source, dict):
        return []
    found = [str(source[k]) for k in _PATH_KEYS if isinstance(source.get(k), str) and source[k]]
    if not found and depth < 1:
        for value in source.values():
            found += _argument_paths(value, depth + 1)
    return found


def paths_of(call: dict[str, Any]) -> list[str]:
    """도구 호출이 건드리는 경로. 에이전트마다 싣는 자리가 다르다(2026-09-28 실측) — `locations`(grok·opencode), diff 블록의
    `path`(hermes 의 승인 요청), 인자(`rawInput`, kimi 는 글로 흘러온 인자 JSON), 그래도 없으면 제목의 절대 경로."""
    found = [str(loc["path"]) for loc in (call.get("locations") or [])
             if isinstance(loc, dict) and isinstance(loc.get("path"), str) and loc["path"]]
    if found:
        return found
    sources: list[Any] = [call.get("rawInput")]
    for block in call.get("content") or []:
        if not isinstance(block, dict):
            continue
        if block.get("type") == "diff" and isinstance(block.get("path"), str) and block["path"]:
            found.append(block["path"])
        inner = block.get("content")
        if isinstance(inner, dict) and inner.get("type") == "text":
            try:
                sources.append(json.loads(inner.get("text") or ""))
            except ValueError:
                pass
    if found:
        return found
    for source in sources:
        found += _argument_paths(source)
    if found:
        return found
    in_title = _title_path(call.get("title"))
    return [in_title] if in_title else []


def _about(call: dict[str, Any]) -> str:
    """경로도 명령도 없는 호출이 무엇에 대한 것인가 - 주소, 찾는 글, 맡긴 일. 제목이 이미 말하면 비운다."""
    given = call.get("rawInput") if isinstance(call.get("rawInput"), dict) else {}
    found = next((given[key] for key in ("url", "pattern", "query", "description") if isinstance(given.get(key), str) and given[key].strip()), "")
    return "" if found in str(call.get("title") or "") else found


def _diff_changes(call: dict[str, Any]) -> Optional[tuple[int, int]]:
    """호출 내용의 diff 블록(`oldText` → `newText`, 새 파일은 `oldText` 가 없다)에서 센 (더한 줄, 지운 줄). diff 가 없거나 세지 못한 블록이 있으면 None."""
    diffs = [block for block in call.get("content") or []
             if isinstance(block, dict) and block.get("type") == "diff" and isinstance(block.get("newText"), str)]
    counts = [progress.line_changes(block["oldText"] if isinstance(block.get("oldText"), str) else "", block["newText"])
              for block in diffs]
    if not counts or None in counts:
        return None
    return sum(added for added, _ in counts), sum(removed for _, removed in counts)


def decide(permission: str, call: dict[str, Any], roots: list[Path], network: Optional[bool] = None) -> tuple[bool, str]:
    """이 도구 호출을 허용하는가 — (허용, 사유). `roots` 의 첫째가 작업 폴더다(상대 경로의 기준).

    `network` 가 False 면(노드의 네트워크 차단, D402) 어떤 권한 단에서도 `fetch`(외부 데이터 가져오기) 도구를 거절한다 — 에이전트가 **물을 때만**
    걸리는 부분 강제다(D135 와 같은 한계). True·None 은 종전 그대로다.
    """
    kind = str(call.get("kind") or "other")
    if network is False and kind == "fetch":
        return False, "network access is not allowed for this node"
    if permission == "full":
        return True, "full permission"
    if kind in _READ_KINDS:
        return True, "read-only tool"
    if permission == "edits" and kind in _EDIT_KINDS:
        paths = paths_of(call)
        if not paths:
            return False, "the edit does not say which file it touches"
        for raw in paths:
            # 읽는 쪽마다 뜻이 다른 꼴 - grok 은 앞의 빈칸과 따옴표를 떼고 `~` 를 홈으로 펴서 쓰는데(세 판 실측, D862) 그대로 읽으면 작업 폴더 안의 이름이다
            if raw.startswith("~") or raw != raw.strip().strip("\"'`") or "://" in raw:
                return False, f"the path is not written plainly: {raw}"
            target = Path(raw)
            if not target.is_absolute():
                target = roots[0] / target
            if not any(safepath.inside(root, target) for root in roots):
                return False, f"outside the workspace: {raw}"
        return True, "edit inside the workspace"
    return False, f"'{kind}' is not allowed with permission '{permission}'"


def _opencode_grants(permission: str, network: Optional[bool]) -> Callable[[str], bool]:
    """OpenCode 가 물었을 때 `decide` 가 허락하는 도구인가 - 프로젝트가 묻게 해 둔 도구를 그 설정 없이 띄울 때 막을지 정한다(D890)."""
    def granted(tool: str) -> bool:
        if tool == "webfetch":
            return network is not False
        return permission == "full" or tool in ("read", "glob", "grep", "list") or tool == "edit" and permission == "edits"

    return granted


def _grok_limits(permission: str, *, alone: bool) -> list[str]:
    """grok 자신이 막게 하는 거절 규칙(D862) - 명령 바로 뒤, `args` 앞에 붙는다. 사람의 설정에 든 허용 규칙은 에이전트가 묻지 않고 지나가게 해 `decide` 가 불리지 않는다. 벤더의 거절
    규칙은 그보다 앞서고, 거절당해도 턴이 이어진다. MCP 도구는 `decide` 도 모두 거절한다. 모르는 권한은 가장 좁게 건다. `alone` 은 자식을 끈 노드다 - 1.x 의 예약 도구는 자식을 꺼도 새
    에이전트를 띄웠고, 이 길에서는 도구를 빼는 플래그(`--disallowed-tools`)가 듣지 않아 규칙으로 막는다(1.0.116 실측)."""
    rules = [*([] if permission == "full" else ["Bash", "MCPTool"]), *([] if permission in ("full", "edits") else ["Edit"]), *(["scheduler_create"] if alone else [])]
    return [arg for rule in rules for arg in ("--deny", rule)]


def _older(version: Any, floor: tuple[int, int, int]) -> bool:
    """이 판이 `floor` 보다 옛것인가. 판을 모르면 옛것으로 다룬다."""
    found = re.match(r"(\d+)\.(\d+)\.(\d+)", str(version or ""))
    return found is None or tuple(map(int, found.groups())) < floor


class _Lines:
    """연속된 글 블록을 정확한 append 조각으로 낸다. 짧은 토큰은 묶되 글과 줄바꿈을 버리지 않는다."""

    def __init__(self, kind: str, tell: Callable[[dict], None], redaction_values=()):
        self.kind, self.tell, self.buf = kind, tell, ""
        self.block = 0
        self.active = False
        self.last_emit = 0.0
        self.redaction_values = tuple(redaction_values)
        self.redactor = ProgressRedactor(self.redaction_values)

    def _emit(self, text: str, *, done: bool = False) -> None:
        safe = self.redactor.feed(text, complete=done)
        for offset in range(0, max(1, len(safe)), _LINE_CAP):
            self.tell({"kind": self.kind, "text": safe[offset:offset + _LINE_CAP], "block_id": f"{self.kind}-{self.block}",
                       "text_mode": "append", "block_done": done and offset + _LINE_CAP >= len(safe)})
        self.last_emit = time.monotonic()

    def _drain(self, *, done: bool = False) -> None:
        while len(self.buf) > _LINE_CAP:
            head, self.buf = self.buf[:_LINE_CAP], self.buf[_LINE_CAP:]
            self._emit(head)
        if self.buf or done:
            self._emit(self.buf, done=done)
            self.buf = ""

    def add(self, text: str) -> None:
        if not text:
            return
        first = not self.active
        if first:
            self.block += 1
            self.active = True
            self.redactor = ProgressRedactor(self.redaction_values)
        self.buf += text
        if first or "\n" in self.buf or len(self.buf) >= _LINE_CAP or time.monotonic() - self.last_emit >= 0.05:
            self._drain()

    def flush(self) -> None:
        if self.active:
            self._drain(done=True)
            self.active = False


class _Turn:
    """한 호출 동안 에이전트가 보낸 것 — 답의 조각, 도구 호출, 승인 요청과 우리의 답."""

    def __init__(self, permission: str, roots: list[Path], node_id: Any,
                 on_progress: Optional[Callable[[dict], None]], approval_request=None,
                 network: Optional[bool] = None, trace=None, redaction_values=(), judge: Optional[Callable[..., tuple[bool, str]]] = None,
                 tool_call: Optional[Callable[[dict[str, Any]], dict[str, Any]]] = None):
        self.permission = permission
        self.judge = judge or decide
        self.tool_call = tool_call or dict
        self.network = network
        self.roots = roots
        self.node_id = node_id
        self.on_progress = on_progress
        self.approval_request = approval_request
        self.collecting = False
        self.segments: list[list[str]] = [[]]
        self._message_id: Any = None
        self.said = _Lines("say", self._tell, redaction_values)
        self.thought = _Lines("think", self._tell, redaction_values)
        self.progress_redactor = ProgressRedactor(redaction_values)
        self.tools: dict[str, dict[str, Any]] = {}
        self._told: dict[str, tuple] = {}       # toolCallId → 진행 이벤트에 실어 보낸 값(대상, 종류, 인자, 줄 수, 단계, 제목, 명령이나 주소)
        self._resulted: set[str] = set()        # 결과를 이미 낸 toolCallId
        self.asked = 0
        self.denials: list[dict[str, str]] = []
        self.refused: dict[str, int] = {}
        self.gave_up: Optional[str] = None
        self.usage_update: Optional[dict[str, Any]] = None
        self.cancel: Optional[Callable[[], Any]] = None
        self.trace = trace
        self.generation = 1                     # 협상한 세대 — v2 의 모양은 `acp_wire` 가 v1 로 바꾼다
        self.completion: Optional[asyncio.Future] = None   # v2 의 턴 끝(`state_update` idle)을 받는 자리

    # ── 진행 표시 ────────────────────────────────────────────────────
    def _tell(self, event: dict[str, Any]) -> None:
        if self.on_progress is None:
            return
        try:
            # 어댑터가 span 을 쓸 때만 단다(추적이 꺼진 호출이면 러너의 Activity 행이 span 을 지킨다)
            marker = {"_trace_observed": True} if (self.trace is not None and self.trace.enabled
                                                    and event.get("kind") in {"tool", "write"}) else {}
            self.on_progress({**event, "node": self.node_id, **marker})
        except Exception:  # noqa: BLE001 — 표시 콜백이 호출을 죽이면 안 된다
            pass

    def flush(self) -> None:
        self.thought.flush()
        self.said.flush()

    def _tool_event(self, tool_id: str) -> None:
        """도구 호출 하나에 이벤트 하나 — 대상(경로)이나 종류, 편집의 바뀐 줄 수가 뒤늦게 알려지면 그때 한 번 더 낸다(kimi 는 인자를
        흘려보내고 grok 은 kind 를 다음 알림에 싣는다). 같은 호출의 조각은 `call_id`(toolCallId)가 같아 화면이 한 줄로 접는다(D533)."""
        call = self.tools.get(tool_id) or {}
        paths = paths_of(call)
        told = self._told.get(tool_id)
        # 결과 글이 diff 를 덮어써도(나중 알림의 content) 알던 줄 수는 남긴다 — 다시 낼 까닭이 아니다
        changes = _diff_changes(call) or (told[3] if told is not None else None)
        from backend.approval_actions import acp_action
        from backend.redact import audit_text

        action = acp_action(call, paths)
        execute = call.get("kind") == "execute"
        about = action.get("command") if execute else "" if paths else _about(call)
        about = audit_text(self.progress_redactor.snapshot(about, complete=True), data_root=Path("."),
                           workspace=self.roots[0] if self.roots else None) if about else ""
        title = self.progress_redactor.snapshot(str(call.get("title") or call.get("kind") or "tool"), complete=True)
        phase = {"pending": "pending", "in_progress": "running"}.get(call.get("status"))
        if phase is None and told is not None:
            phase = told[4]  # 종료는 result 가 알린다. 끝났다는 이유만으로 호출을 한 번 더 그리지 않는다.
        now = (bool(paths), call.get("kind") in _EDIT_KINDS, json.dumps(call.get("rawInput"), sort_keys=True),
               changes, phase, title, about if execute else "", about)
        if now == told:
            return
        self._told[tool_id] = now

        event: dict[str, Any] = {"kind": "write" if now[1] else "tool",
                                 "tool": "shell" if execute else _clip(title, 80),
                                 "target": _clip(paths[0] if paths and not execute else about, 120), "call_id": tool_id}
        if execute:
            event["desc"] = audit_text(title, data_root=Path("."))[:120]
        if phase:
            event["tool_status"] = phase
        if now[1] and changes is not None:
            event["added"], event["removed"] = changes
        if told is not None and now[:3] == told[:3] and now[6] == told[6]:
            # 늦게 안 것이 줄 수나 제목뿐이면 같은 호출을 다시 그리기만 한다 — 감사 칸을 다시 실으면 편집 하나가 감사 기록 둘이 된다
            self._tell({**event, "_display_only": True})
            return
        self._tell({**event, "detail": call, "action": action})

    def _result_event(self, tool_id: str) -> None:
        """호출의 상태가 `completed` · `failed` 가 되면 결과 하나 — 글은 호출 내용의 글 블록이다."""
        call = self.tools.get(tool_id) or {}
        status = call.get("status")
        if status not in ("completed", "failed") or tool_id in self._resulted:
            return
        self._resulted.add(tool_id)
        texts = [block["content"]["text"] for block in call.get("content") or []
                 if isinstance(block, dict) and block.get("type") == "content" and isinstance(block.get("content"), dict)
                 and block["content"].get("type") == "text" and isinstance(block["content"].get("text"), str)]
        output = self.progress_redactor.snapshot("\n".join(texts), complete=True) if texts else None
        self._tell(progress.result(tool_id, ok=status == "completed", output=output))

    def kinds(self) -> dict[str, int]:
        """도구 호출 수를 종류별로 — 알림이 다 온 뒤의 종류로 센다(첫 알림에는 kind 가 없는 에이전트가 있다)."""
        counts: dict[str, int] = {}
        for call in self.tools.values():
            name = str(call.get("kind") or "other")
            counts[name] = counts.get(name, 0) + 1
        return counts

    # ── 알림 ─────────────────────────────────────────────────────────
    def on_notification(self, method: str, params: dict) -> None:
        if method != "session/update":
            return                                   # 벤더 확장 알림(`_x.ai/…`)은 읽지 않는다
        update = params.get("update") if isinstance(params.get("update"), dict) else {}
        update = acp_wire.session_update(self.generation, update, self.tools)
        kind = update.get("sessionUpdate")
        if kind == "tool_call":
            update = self.tool_call(update)
        done = acp_wire.prompt_completion(update) if self.generation >= 2 else None
        if done is not None:
            if self.completion is not None and not self.completion.done():
                self.completion.set_result(done)
            return
        if kind == "usage_update":
            self.usage_update = update
            return
        if not self.collecting:
            return                                   # 세션을 다시 열 때 재생되는 옛 이력
        if self.trace is not None:
            self.trace.acp(update)
        content = update.get("content") if isinstance(update.get("content"), dict) else {}
        if kind == "agent_message_chunk":
            text = content.get("text") if content.get("type") == "text" else None
            if not isinstance(text, str) or not text:
                return
            message_id = update.get("messageId")
            if message_id is not None and message_id != self._message_id and self.segments[-1]:
                self.flush()
                self.segments.append([])
            self._message_id = message_id if message_id is not None else self._message_id
            self.thought.flush()
            self.segments[-1].append(text)
            self.said.add(text)
        elif kind == "agent_thought_chunk":
            if isinstance(content.get("text"), str):
                self.said.flush()
                self.thought.add(content["text"])
        elif kind in ("tool_call", "tool_call_update"):
            tool_id = update.get("toolCallId")
            if not isinstance(tool_id, str):
                return
            known = self.tools.setdefault(tool_id, {})
            for key, value in update.items():
                if key not in ("sessionUpdate", "_meta") and value not in (None, [], ""):
                    known[key] = value
            if kind == "tool_call":
                self.flush()
                if self.segments[-1]:
                    # 도구 호출 앞의 글은 곁말이다 — 답은 마지막 도구 호출 뒤의 글(다른 어댑터의 "마지막 assistant 메시지")
                    self.segments.append([])
            self._tool_event(tool_id)
            self._result_event(tool_id)

    # ── 에이전트의 요청 ──────────────────────────────────────────────
    async def on_request(self, method: str, params: dict) -> dict:
        if method != "session/request_permission":
            # 파일·터미널·질문 창은 광고하지 않았다 — 에이전트가 자기 도구로 한다
            raise acp.AcpError(acp.METHOD_NOT_FOUND, f"Method not found: {method}")
        params = acp_wire.permission_request(self.generation, params, self.asked)
        asked = params.get("toolCall") if isinstance(params.get("toolCall"), dict) else {}
        known = self.tools.get(str(asked.get("toolCallId")), {})
        call = {**known, **{k: v for k, v in asked.items() if v not in (None, [], "")}}
        # 요청에 실린 글("Requesting approval to …")이 흘러온 인자 글을 가리지 않게 — 경로는 인자에 있다
        if known.get("content") and not paths_of({"content": asked.get("content")}):
            call["content"] = known["content"]
        title = str(call.get("title") or "tool")
        self.asked += 1
        allow, _why = self.judge(self.permission, call, self.roots, self.network)
        if allow and self.approval_request is not None:
            from backend.approval_actions import acp_action

            decision = await self.approval_request(acp_action(call, paths_of(call)))
            allow = decision.get("state") == "allowed"
        options = [o for o in (params.get("options") or []) if isinstance(o, dict)]
        # 한 번만 허용한다 — "항상" 을 고르면 에이전트가 다음부터 묻지 않아 뒤의 호출이 `decide` 를 비껴 간다
        wanted = ("allow_once",) if allow else ("reject_once",)
        chosen = next((o for kind in wanted for o in options if o.get("kind") == kind), None)
        if not allow:
            self.denials.append({"tool": _clip(title, 120)})
            self.refused[title] = self.refused.get(title, 0) + 1
            if self.refused[title] > REFUSAL_LIMIT:
                self.gave_up = title
                chosen = None
                if self.cancel is not None:
                    self.cancel()
        if chosen is None or not chosen.get("optionId"):
            return {"outcome": {"outcome": "cancelled"}}
        return {"outcome": {"outcome": "selected", "optionId": chosen["optionId"]}}

    # ── 결과 ─────────────────────────────────────────────────────────
    def answer(self) -> str:
        for segment in reversed(self.segments):
            text = "".join(segment).strip()
            if text:
                return text
        return ""


def tokens_of(usage: Any) -> dict[str, Any]:
    """ACP 의 사용량 → `{input, output, total, cached}`. 어댑터 공통 규약: input 은 캐시 포함 총 입력이고 cached 가 그 부분집합.

    벤더마다 `inputTokens` 의 뜻이 다르다(2026-09-28 실측) — opencode 는 캐시를 뺀 값이고 생각 토큰을 출력과 따로 주며
    (`total = input + output + thought + cachedRead`), hermes·grok 은 캐시를 포함한다(`total = input + output`). 그래서 합에서
    거꾸로 센다: 출력(생각이 합에 따로 들었으면 더한다)을 빼고 남는 것이 입력이다.
    """
    if not isinstance(usage, dict):
        return {}
    total = _whole(usage.get("totalTokens"))
    inp, out = _whole(usage.get("inputTokens")), _whole(usage.get("outputTokens"))
    thought = _whole(usage.get("thoughtTokens")) or _whole(usage.get("reasoningTokens"))
    if not (total or inp or out):
        return {}
    if thought and inp + out + thought <= total:
        out += thought
    inp = max(inp, total - out)
    cached = min(inp, _whole(usage.get("cachedReadTokens")) + _whole(usage.get("cachedWriteTokens"))
                 + _whole(usage.get("cacheCreationTokens")))
    tokens: dict[str, Any] = {"input": inp, "output": out, "total": max(total, inp + out)}
    if cached:
        tokens["cached"] = cached
    calls = _whole(usage.get("modelCalls"))
    if calls:
        tokens["requests"] = calls
    return tokens


def _offers(options: Any, value: str) -> bool:
    """설정 옵션의 선택지에 이 값이 있나(묶음 없는 목록과 묶음 목록 둘 다)."""
    for item in options if isinstance(options, list) else []:
        if not isinstance(item, dict):
            continue
        if item.get("value") == value:
            return True
        if isinstance(item.get("options"), list) and _offers(item["options"], value):
            return True
    return False


def _valid_config_options(raw: Any) -> list[dict[str, Any]]:
    """`configOptions` 목록에서 비어 있지 않은 문자열 `id` 를 가진 딕셔너리 항목만 추린다."""
    if not isinstance(raw, list):
        return []
    return [opt for opt in raw if isinstance(opt, dict) and isinstance(opt.get("id"), str) and opt["id"]]


def _config_option(session: dict[str, Any], category: str) -> Optional[dict[str, Any]]:
    """`configOptions` 에서 `category` 가 맞는 항목을 찾는다. `category` 를 생략하고 `id` 만 싣는 런타임(`agy acp` 의 `model` 등, D682)은 `id` 로 폴백한다."""
    raw = session.get("configOptions")
    raw = raw if isinstance(raw, list) else []
    options = _valid_config_options(raw)
    for option in options:
        if option.get("category") == category:
            return option
    for option in options:
        if option.get("category") in (None, "") and option.get("id") == category:
            return option
    return None


def _refresh_config_options(session: dict[str, Any], updated: Any) -> None:
    """옵션 변경 응답에 유효한 `configOptions` 목록이 있으면 딕셔너리 항목만 추려 세션 상태를 갱신한다."""
    if not isinstance(updated, dict):
        return
    raw = updated.get("configOptions")
    if not isinstance(raw, list):
        return
    cleaned = _valid_config_options(raw)
    if cleaned or not raw:
        session["configOptions"] = cleaned


async def _set_option(ask: Ask, session: dict[str, Any], session_id: str, category: str, value: str,
                      what: str, generation: int = 1) -> Optional[str]:
    """세션 설정 하나를 맞춘다. 못 맞추면 오류 문구. 에이전트가 **광고한 목록과 먼저 대조한다** — 없는 이름도 받아들이는
    에이전트가 있다(hermes 는 모르는 모델·모드에 빈 성공으로 답했다, 2026-09-28)."""
    option = _config_option(session, category)
    if option is not None:
        if option.get("currentValue") == value:
            return None
        if _offers(option.get("options"), value):
            updated = await ask(what, "session/set_config_option", acp_wire.config_option_params(
                generation, {"sessionId": session_id, "configId": option["id"], "value": value}), DIAL_TIMEOUT)
            updated = acp_wire.session_reply(generation, updated) if isinstance(updated, dict) else updated
            # 모델 전환 등으로 후속 옵션 목록(`thought_level` 등)이 바뀌는 에이전트(`agy acp`, D682)는 응답의 `configOptions` 를 반영한다.
            _refresh_config_options(session, updated)
            return None
    listed, current, method, key = {
        "model": ("models", "currentModelId", "session/set_model", "modelId"),
        "mode": ("modes", "currentModeId", "session/set_mode", "modeId"),
    }.get(category, (None, None, None, None))
    state = session.get(listed) if listed and isinstance(session.get(listed), dict) else {}
    if state:
        raw_items = state.get("availableModels" if category == "model" else "availableModes")
        items = raw_items if isinstance(raw_items, list) else []
        ids = [m.get("modelId" if category == "model" else "id") for m in items if isinstance(m, dict)]
        if state.get(current) == value:
            return None
        if value in ids and generation < 2:   # v2 에는 set_model · set_mode 가 없다
            updated = await ask(what, method, {"sessionId": session_id, key: value}, DIAL_TIMEOUT)
            _refresh_config_options(session, updated)
            return None
    return f"acp: {what} '{value}' is not offered by the agent"


class AcpCLIAdapter(Adapter):
    # 능력 선언(A-13) — 프롬프트는 stdin 의 JSON 으로 간다(명령줄 한도와 무관), 노드 `mcp` 는 세션에 싣는다.
    # 권한의 강제 수준은 에이전트마다 달라 엔트리가 말한다(`permission_enforcement_for`).
    prompt_channel = "stdin"
    consumes_mcp = True
    # HTTP 지원은 원격 handshake가 말한다. 부착 전에 보장할 수 있는 첫 판의 Bundle 전송로는 stdio뿐이다.
    bundle_mcp_transports = ("stdio",)
    enforces_permission = "partial"
    # 네트워크(D403) — 권한과 같은 한계다. 에이전트가 승인을 **물을 때만** `fetch` 를 거절할 수 있고(차단), 허용은 에이전트에게 웹 도구가 있는지가 그 에이전트에 달렸다.
    network_levels = {"read": {"allow": "partial", "deny": "partial"},
                      "write": {"allow": "partial", "deny": "partial"}}

    @classmethod
    def network_enforcement(cls, model_entry: dict[str, Any], permission: str, network: bool) -> str:
        """차단은 에이전트가 **모든 도구를 묻는다고 잰** 단(`acp.asks_all_tools`)에서만 부분 강제다 — 묻지 않는 에이전트(opencode 의 build 모드, 자동 승인을 켠 grok)에는
        `decide` 가 불리지 않아 거절이 일어나지 않는다(D135 와 같은 한계, D406 — 예전에는 모든 ACP 에이전트를 차단 `partial` 로 적었다). 그런 단은 프롬프트의 부탁뿐이다.
        묻더라도 거절하는 것은 `fetch` 종류뿐이다(`search` 는 로컬 검색과 구분되지 않아 통과한다) — 그래서 잰 단도 `enforced` 가 아니라 `partial` 이다."""
        level = super().network_enforcement(model_entry, permission, network)
        if network or level != "partial":
            return level
        spec = (model_entry or {}).get("acp")
        asks = (spec.get("asks_all_tools") if isinstance(spec, dict) else None) or {}
        return "partial" if asks.get(permission) is True else "prompt-only"

    def __init__(self, model_entry: dict[str, Any]):
        super().__init__(model_entry)
        self.command = model_entry.get("command") or ""
        self.spec = model_entry.get("acp") if isinstance(model_entry.get("acp"), dict) else {}
        self.cli_model = model_entry.get("cli_model")

    @classmethod
    def permission_enforcement_for(cls, model_entry: dict[str, Any], permission: str) -> str:
        spec = (model_entry or {}).get("acp")
        levels = spec.get("permission_levels") if isinstance(spec, dict) else None
        level = levels.get(permission) if isinstance(levels, dict) else None
        return level if level in PERMISSION_ENFORCEMENT else cls.enforces_permission

    @classmethod
    def isolates_for(cls, model_entry: dict[str, Any]) -> bool:
        """격리 모드의 격리 홈이 있는가 — 가족(`acp.family`, 벤더 어댑터와 같은 홈) 또는 빈 HOME(`acp.isolate_home`). 둘 다
        없으면 외부 에이전트처럼 자기 홈·프로필로 돈다(hermes 는 개인 MCP 서버까지 올라온다). `_env` 가 같은 판정을 쓴다."""
        spec = (model_entry or {}).get("acp")
        spec = spec if isinstance(spec, dict) else {}
        return bool(spec.get("family") or spec.get("isolate_home"))

    @classmethod
    def guards_plan_for(cls, model_entry: dict[str, Any]) -> bool:
        """권한은 에이전트가 물을 때만 걸린다 — 적어 둔 `enforced`(plan 에서 묻는 것을 쟀다)와 격리 홈이 같이 있어야 한다.
        `partial` 은 일부 도구를 묻지 않는 에이전트(hermes 의 셸·MCP)이거나 재지 않은 값이다(적지 않은 단이 partial 이다)."""
        return cls.permission_enforcement_for(model_entry, "plan") == "enforced" and cls.isolates_for(model_entry)

    def _per_permission(self, key: str, permission: str) -> Any:
        table = self.spec.get(key)
        return table.get(permission) if isinstance(table, dict) else None

    def _env(self, node_spec: dict[str, Any]) -> dict[str, str]:
        """자식 환경 — 몸통은 `acp_env` 다(과금 판정 `agent_billing` 이 같은 함수로 Hermes 홈을 푼다, D527)."""
        return acp_env(self.model_entry, isolated=harness_mode_of(node_spec) != INHERIT, node_spec=node_spec)

    # ── 표의 하네스(`HarnessAcpAdapter`)가 덮어쓰는 자리 ─────────────────
    #: 승인 요청에 답하는 법. None 이면 `decide`
    judge: Optional[Callable[..., tuple[bool, str]]] = None
    #: 에이전트가 알린 도구 호출을 읽는 자리(`AcpHarness.tool_call`). 비면 말한 그대로다
    tool_call: Optional[Callable[[dict[str, Any]], dict[str, Any]]] = None

    def _refusal(self, said: Optional[str] = None) -> Optional[str]:
        """이 행을 돌리지 않는 까닭. 돌려도 되면 None. 띄우기 전에 한 번, 뜬 프로그램이 제 이름(`said`)을 말한 뒤에 한 번 묻는다."""
        return harness_acp.teams_refusal(self.model_entry, said) if self.command else "acp: no command specified"

    #: 사람이 고른 도구 서버를 전체 권한에서만 띄우는가
    servers_need_full = False

    def _startable(self, servers: list[dict[str, Any]], called: dict[str, str]) -> list[dict[str, Any]]:
        """세션에 실을 도구 서버들. 띄울 수 없는 것이 있으면 까닭을 `ValueError` 로 낸다. `called` 는 서버를 사람에게 부르는 이름이다."""
        return servers

    def _unopened(self, exc: acp.AcpError, called: dict[str, str]) -> Optional[str]:
        """세션을 열지 못한 까닭을 더 잘 아는가. 모르면 None - 에이전트의 말을 그대로 쓴다."""
        return None

    async def _program(self, node_spec: dict[str, Any], permission: str, *, model: Optional[str], effort: Optional[str],
                       emptydir: Optional[Path]) -> tuple[list[str], dict[str, str], Optional[Path]]:
        """띄울 것 - (명령과 인자, 환경, 뜰 폴더. None 이면 작업 폴더). 띄울 수 없으면 `_NotStarted`."""
        argv = _argv(self.spec.get("args"), {"model": model, "effort": effort, "emptydir": str(emptydir) if emptydir else None})
        if argv is None:
            raise _NotStarted("acp: acp.args is missing or needs a value this node does not set")
        command = self.command
        try:
            env = await asyncio.to_thread(self._env, node_spec)
        except (grok_settings.Unreadable, opencode_cli.BrokenSettings) as exc:      # 사람이 건 제한을 다 옮기지 못했다 - 제한 없이 돌지 않는다(D862 · D721)
            raise _NotStarted(str(exc)) from None
        if self.spec.get("family") == "grok":
            from backend.executor.adapters import grok_cli

            # plan · edits 에서 자식의 일은 `decide` 가 어차피 거절하고, 그 거절이 턴을 끝냈다
            alone = permission != "full" or native_fanout(self.model_entry, node_spec) == "off"
            argv = [*_grok_limits(permission, alone=alone), *argv]
            if harness_mode_of(node_spec) != INHERIT:
                command = await asyncio.to_thread(grok_binary, command)   # 격리 홈이 판을 바꾸지 않게(D862)
            if alone:
                env.update(grok_cli.NO_FANOUT_ENV)
            await asyncio.to_thread(grok_cli.fence_models, env, Path(env.get("GROK_HOME") or person_grok_home()), model)
        return [command, *argv], env, None

    async def _in_project(self, argv: list[str], env: dict[str, str], cwd: Path, node_spec: dict[str, Any],
                          permission: str) -> tuple[list[str], dict[str, str], Optional[str]]:
        """작업 폴더의 설정이 스스로 시작하는 것에 대한 사람의 답대로 고친 (명령, 환경)과 run 페이지에 남길 줄(D890). 띄울 수 없으면 `FolderTrustError` 다.

        격리 홈이 프로젝트의 설정까지 막는 두 가족(Hermes · OpenCode)은 보지 않는다. 다른 격리 홈은 사람의 것만 막으므로 폴더를 본다."""
        from backend.executor.adapters import external_cli

        isolated = harness_mode_of(node_spec) != INHERIT and self.isolates_for(self.model_entry)
        if isolated and self.spec.get("family") in SOURCE_ENV_FAMILIES:
            return argv, env, None
        agent = external_cli.project_agent(argv[0])
        state = await asyncio.to_thread(folder_trust.state, cwd, agent)
        granted = _opencode_grants(permission, network_of(node_spec))
        argv, env = await asyncio.to_thread(external_cli.in_project, state, agent, argv, env, cwd, granted=granted)
        return argv, env, None if isolated else folder_trust.LEFT_OUT.get(state)

    def _option(self, category: str, value: str) -> str:
        """세션 설정의 값 - 카탈로그의 이름과 다르게 부르는 에이전트의 어댑터가 덮어쓴다."""
        return value

    def _why(self, error: str) -> str:
        """실패한 턴의 까닭 - 에이전트의 말보다 나은 것을 아는 어댑터가 덮어쓴다."""
        return error

    def _spent(self, tokens: dict[str, Any]) -> dict[str, Any]:
        """이 턴의 토큰 - 스스로 센 어댑터가 덮어쓴다."""
        return tokens

    async def call(
        self,
        prompt: str,
        node_spec: dict[str, Any],
        workspace_dir: Path,
        *,
        resume_token: Optional[str] = None,
        timeout: Optional[float] = None,
        artifacts_dir: Optional[Path] = None,
        shared_workspace: bool = False,
        context_md: Optional[str] = None,
        permission: str = DEFAULT_PERMISSION,
        system_prompt: Optional[str] = None,
        on_progress: Optional[Callable[[dict], None]] = None,
    ) -> AdapterResult:
        started = time.time()
        deadline = None if timeout is None else started + float(timeout)
        cwd = Path(workspace_dir).resolve()
        roots = [cwd] + ([Path(artifacts_dir).resolve()] if artifacts_dir else [])
        trace = InvocationTrace(node_spec, transport="acp", model=(node_spec.get("model") or {}).get("submodel"))
        progress_values = ()
        memory_spec = node_spec.get("_memory_mcp")
        if isinstance(memory_spec, dict):
            from backend.memory.keys import ENV as _MEMORY_KEY_ENV

            value = (memory_spec.get("env") or {}).get(_MEMORY_KEY_ENV)
            progress_values = (value,) if isinstance(value, str) and value else ()
        turn = _Turn(permission, roots, node_spec.get("id"), on_progress, node_spec.get("_approval_request"),
                     network_of(node_spec), trace=trace, redaction_values=progress_values, judge=self.judge, tool_call=self.tool_call)
        facts: dict[str, Any] = {}
        resume = resume_token if node_spec.get("memory") == "session" else None

        def fail(error: str, *, raw: str = "", tokens: Optional[dict[str, Any]] = None) -> AdapterResult:
            error = self._why(error)
            trace.finish("timeout" if error == "timeout" else "failed", error_kind(error))
            return AdapterResult(text="", duration=time.time() - started, tokens=self._spent(tokens or {}), raw=raw[-4000:],
                                 ok=False, error=error[:500], native=_native(facts, turn))

        def left(cap: Optional[float] = None) -> Optional[float]:
            if deadline is None:
                return cap
            remaining = max(0.0, deadline - time.time())
            return remaining if cap is None else min(cap, remaining)

        if why := self._refusal():                # 표의 하네스를 표와 다르게 띄우는 행은 여기서 멈춘다(D880) - 권한과 비용이 걸리지 않는다
            return fail(why)
        inherit = harness_mode_of(node_spec) == INHERIT
        ref = node_spec.get("model") if isinstance(node_spec.get("model"), dict) else {}
        model = ref.get("submodel") or (None if inherit else self.cli_model)
        if model == "agent-default":
            model = None                          # 카탈로그의 "에이전트가 스스로 고른다" 표지
        trace.model = model
        effort = str(node_spec["effort"]) if node_spec.get("effort") else None
        template = self.spec.get("args")
        if self.spec.get("family") == "kimi":
            from backend.accounts import store as accounts

            chosen = accounts.selected(node_spec, "kimi")
            if chosen is not None and not chosen.is_dir():
                return fail(accounts.MISSING_FOLDER)
        emptydir = Path(tempfile.mkdtemp(prefix="nabla-acp-")) if _mentions(template, "emptydir") else None
        conn: Optional[acp.AcpConnection] = None
        killed = False
        ending: Optional[asyncio.Task] = None
        cancel_tasks: set[asyncio.Task] = set()
        cancel_attempted = False
        timed_out = False
        try:
            grok = self.spec.get("family") == "grok"
            try:
                argv, env, folder = await self._program(node_spec, permission, model=model, effort=effort, emptydir=emptydir)
                argv, env, left_out = await self._in_project(argv, env, cwd, node_spec, permission)
            except _NotStarted as exc:
                return fail(str(exc))
            except folder_trust.FolderTrustError as exc:
                return fail(exc.detail)
            if left_out:
                turn._tell({"kind": "status", "text": left_out})
            try:
                conn = await acp.AcpConnection.open(
                    argv, cwd=folder or cwd, env=env, on_notification=turn.on_notification, on_request=turn.on_request)
            except acp.AcpStartError as exc:
                return fail(f"acp: {exc}")
            link = conn

            async def ask(what: str, method: str, params: dict, cap: float) -> dict:
                """단계 하나 — 노드의 상한이 먼저 다 되면 시간 초과, 단계의 상한이면 그 단계가 답하지 않은 것이다."""
                budget = left(cap)
                node_limited = deadline is not None and budget is not None and budget < cap
                try:
                    return await link.request(method, params, timeout=budget)
                except asyncio.TimeoutError:
                    if node_limited or (deadline is not None and time.time() >= deadline):
                        raise
                    raise _Stalled(f"acp: the agent did not answer '{what}' within {int(cap)}s") from None

            try:
                negotiated = acp_wire.negotiate(await ask(
                    "initialize", "initialize", acp_wire.initialize_params(_client_info()), HANDSHAKE_TIMEOUT))
                if isinstance(negotiated, str):
                    return fail(negotiated)
                turn.generation, init = negotiated
                facts["protocol"] = turn.generation
                caps = init.get("agentCapabilities") if isinstance(init.get("agentCapabilities"), dict) else {}
                info = init.get("agentInfo") if isinstance(init.get("agentInfo"), dict) else {}
                facts["agent"] = {k: str(info[k]) for k in ("name", "version") if info.get(k)}
                if why := self._refusal(facts["agent"].get("name")):
                    return fail(why)
                if "version" not in facts["agent"] and (init.get("_meta") or {}).get("agentVersion"):
                    facts["agent"]["version"] = str(init["_meta"]["agentVersion"])      # grok 은 판을 `_meta` 에 싣는다
                if grok and permission != "full" and _older(facts["agent"].get("version"), _GROK_LIMITS_SINCE):
                    return fail(f"acp: Grok Build {facts['agent'].get('version') or '(unknown version)'} cannot keep an agent to '{permission}'."
                                " Update Grok Build, or give this agent full access.")
                facts["reopen"] = _reopen_method(caps)

                # MCP 처리 코드(backend/mcp)가 없는 설치(공개판, D663)는 세션에 MCP 서버를 싣지 않는다 - claude_cli 와 같은 길이다(MCP 0개로 돈다)
                servers, called = [], {}
                from backend import optional_modules

                if optional_modules.present("backend.mcp.registry"):
                    from backend.mcp import registry as mcp_registry

                    remote = caps.get("mcpCapabilities") if isinstance(caps.get("mcpCapabilities"), dict) else {}
                    from backend.repository_runtime import selection_for

                    selection, bundle_servers = await asyncio.to_thread(selection_for, node_spec, permission=permission)
                    called = await asyncio.to_thread(_server_names, mcp_registry, bundle_servers)
                    if self.servers_need_full and permission != "full":
                        if unused := [called[one] for one in selection if one in called]:     # 말없이 빠지면 모델이 도구를 두고 안 쓴 것으로 읽힌다
                            facts["servers_not_started"] = unused
                            turn._tell({"kind": "status", "text": f"MCP servers not started, because this step doesn't have full access: {', '.join(unused)}"[:400]})
                        selection, bundle_servers = [], []
                    # 노드의 기억 다리(D175)는 stdio 라 모든 ACP 에이전트가 받는다 — 열쇠는 파이프로만 간다(파일 · 로그에 남기지 않는다)
                    memory_mcp = node_spec.get("_memory_mcp")
                    # 앱 다리(agent-apps-gallery PRD §5.2)와 로컬 모델 도구의 다리도 stdio 라 모든 ACP 에이전트가 받는다 - 선언에 비밀이 없다(토큰은 다리가
                    # 키링에서 읽는다)
                    extra = [spec for spec in (memory_mcp, node_spec.get("_app_mcp"), node_spec.get("_model_mcp")) if spec]
                    mcp_options = {**({"extra": extra} if extra else {}),
                                   **({"extra_servers": bundle_servers} if bundle_servers else {})}
                    try:
                        servers, dropped = await asyncio.to_thread(mcp_registry.acp_servers, selection,
                                                                  http=bool(remote.get("http")), **mcp_options)
                        servers = await asyncio.to_thread(self._startable, servers, called)
                    except ValueError as exc:
                        # 키링의 MCP 토큰은 ACP 로 넘기지 않는다(자리표시자를 풀 설정 파일이 없다 — `SecureTokenUnsupported`), 키링을 못 읽었다
                        # (`SecretUnavailable`) — 토큰 없이 띄우지 않고 까닭을 말한다(문장에 값이 없다)
                        return fail(f"acp: {exc}")
                    if dropped:
                        return fail("acp: the agent cannot connect to MCP server(s) over HTTP: " + ", ".join(dropped))
                servers = acp_wire.mcp_servers(turn.generation, servers)
                try:
                    opened = await self._open_session(ask, init, cwd, servers, permission, resume, turn.generation)
                except acp.AcpError as exc:
                    if why := self._unopened(exc, called):
                        return fail(why, raw=conn.stderr_tail)
                    raise
                if isinstance(opened, str):
                    return fail(opened, raw=conn.stderr_tail)
                session_id, session = opened
                facts["session"] = session_id

                for category, value, what, in_argv in (
                        ("mode", self._per_permission("modes", permission), "mode", False),
                        ("model", model, "model", _mentions(template, "model")),
                        ("thought_level", effort, "reasoning effort", _mentions(template, "effort"))):
                    if value and not in_argv:
                        problem = await _set_option(ask, session, session_id, category, self._option(category, str(value)), what,
                                                    turn.generation)
                        if problem:
                            return fail(problem)
                        if category == "mode":
                            facts["mode"] = str(value)

                turn.collecting = True
                gave_up_event = asyncio.Event()
                gave_up_cancel: Optional[asyncio.Task] = None

                def _schedule_cancel() -> asyncio.Task:
                    nonlocal gave_up_cancel
                    task = asyncio.ensure_future(
                        _cancel(link, session_id, timeout=min(CANCEL_SEND_TIMEOUT, CANCEL_GRACE)))
                    gave_up_cancel = task
                    cancel_tasks.add(task)
                    task.add_done_callback(cancel_tasks.discard)
                    task.add_done_callback(_consume)
                    gave_up_event.set()
                    return task

                turn.cancel = _schedule_cancel
                if turn.generation >= 2:
                    turn.completion = asyncio.get_running_loop().create_future()
                send_budget = left(PROMPT_SEND_TIMEOUT)
                send_node_limited = (
                    deadline is not None and send_budget is not None and send_budget < PROMPT_SEND_TIMEOUT)
                try:
                    if send_budget is not None and send_budget <= 0:
                        raise asyncio.TimeoutError()
                    waiter = await asyncio.wait_for(
                        conn.start("session/prompt", {
                            "sessionId": session_id,
                            "prompt": [{"type": "text", "text": preamble_prompt(prompt, system_prompt, context_md)}]}),
                        timeout=send_budget,
                    )
                except asyncio.TimeoutError:
                    if send_node_limited or (deadline is not None and time.time() >= deadline):
                        raise
                    raise _Stalled(
                        f"acp: timed out sending 'session/prompt' within {int(PROMPT_SEND_TIMEOUT)}s"
                    ) from None
                ending = asyncio.ensure_future(_turn_end(conn, waiter, turn.completion))
                ending.add_done_callback(_consume)
                gave_up_waiter = asyncio.ensure_future(gave_up_event.wait())
                gave_up_waiter.add_done_callback(_consume)
                try:
                    # 승인은 이 기다림 안에서만 묻는다 — 사람을 기다린 시간은 노드의 상한에서 빠진다
                    with contextlib.suppress(asyncio.TimeoutError):
                        await step_clock.wait_for(
                            asyncio.wait({ending, gave_up_waiter}, return_when=asyncio.FIRST_COMPLETED), left())
                    finished = {task for task in (ending, gave_up_waiter) if task.done()}
                    if ending not in finished and gave_up_waiter in finished:
                        # 거듭 거절로 턴을 끊었다 — 취소 알림 송신과 에이전트의 정리를 CANCEL_GRACE 까지만 기다린다
                        cancel_attempted = True
                        loop = asyncio.get_running_loop()
                        cancel_deadline = loop.time() + CANCEL_GRACE
                        sent_cancel = False
                        if gave_up_cancel is not None:
                            if not gave_up_cancel.done():
                                await asyncio.wait({gave_up_cancel}, timeout=max(0.0, cancel_deadline - loop.time()))
                            sent_cancel = (
                                gave_up_cancel.done() and not gave_up_cancel.cancelled()
                                and gave_up_cancel.exception() is None and bool(gave_up_cancel.result()))
                        if sent_cancel and not ending.done():
                            wait_left = max(0.0, cancel_deadline - loop.time())
                            if wait_left > 0:
                                await asyncio.wait({ending}, timeout=wait_left)
                        if not ending.done():
                            killed = True
                            ending.cancel()
                            return fail(
                                f"acp: the agent kept asking for '{_clip(turn.gave_up or 'tool', 120)}' after it was "
                                f"refused — the turn was stopped (permission '{permission}')",
                                raw=conn.stderr_tail)
                        finished = {ending}
                    if ending not in finished:
                        # 시간이 다 됐다 — 턴을 끊으라고 말하고, 에이전트가 스스로 정리할 틈(도구 프로세스 회수)을 준다.
                        # 취소 송신(`stdin.drain()`)과 턴 종료 대기는 같은 CANCEL_GRACE 예산을 나누어 쓴다.
                        cancel_attempted = True
                        timed_out = True
                        loop = asyncio.get_running_loop()
                        cancel_deadline = loop.time() + CANCEL_GRACE
                        sent_cancel = await _cancel(conn, session_id, timeout=min(CANCEL_SEND_TIMEOUT, CANCEL_GRACE))
                        if sent_cancel and not ending.done():
                            wait_left = max(0.0, cancel_deadline - loop.time())
                            if wait_left > 0:
                                await asyncio.wait({ending}, timeout=wait_left)
                        killed = not ending.done()
                        ending.cancel()
                        return fail("timeout", raw=conn.stderr_tail)
                    done = ending.result()
                    turn.flush()
                finally:
                    if not gave_up_waiter.done():
                        gave_up_waiter.cancel()
            except asyncio.TimeoutError:
                killed = True
                return fail("timeout", raw=conn.stderr_tail)
            except _Stalled as exc:
                killed = True
                return fail(str(exc) + _tail_note(conn, cwd), raw=conn.stderr_tail)
            except _SignInFailed as exc:
                return fail(f"acp: authentication required — {exc}; log in to '{self.command}' first"
                            + _tail_note(conn, cwd), raw=conn.stderr_tail)
            except acp.AcpError as exc:
                if exc.code == acp.AUTH_REQUIRED:
                    return fail(f"acp: authentication required — log in to '{self.command}' first ({exc.message})",
                                raw=conn.stderr_tail)
                return fail(f"acp: {exc}", raw=conn.stderr_tail)
            except acp.AcpClosed:
                code = await conn.settled()
                return fail(f"acp: the agent exited before it answered (code {code})" + _tail_note(conn, cwd),
                            raw=conn.stderr_tail)
            except asyncio.CancelledError:
                if timed_out:
                    trace.finish("timeout", "timeout")
                else:
                    trace.finish("cancelled", "cancelled")
                # run 이 멈췄다 — 아직 취소를 시도하지 않았고 쓰기 파이프가 살아 있을 때만 짧게 끊기 알림을 보낸다
                killed = True
                if not cancel_attempted and facts.get("session") and not conn.write_broken:
                    cancel_task = asyncio.ensure_future(
                        _cancel(conn, facts.get("session"), timeout=min(CANCEL_SEND_TIMEOUT, CANCEL_GRACE)))
                    cancel_tasks.add(cancel_task)
                    cancel_task.add_done_callback(cancel_tasks.discard)
                    cancel_task.add_done_callback(_consume)
                    try:
                        await asyncio.shield(cancel_task)
                    except BaseException:  # noqa: BLE001 — 그만두기가 실패해도 아래에서 거둔다
                        pass
                raise

            stop = str(done.get("stopReason") or "")
            facts["stop_reason"] = stop
            tokens = tokens_of(done.get("usage") or _dig(done, str(self.spec.get("usage_path") or "")))
            if resume and tokens:
                # 다시 연 세션의 사용량이 이번 턴 것인지 세션 누계인지는 에이전트마다 다르다 — 하한이라고만 말한다
                tokens["incomplete"] = True
            tokens = self._spent(tokens)
            if turn.gave_up:
                return fail(f"acp: the agent kept asking for '{_clip(turn.gave_up, 120)}' after it was refused — the turn was "
                            f"stopped (permission '{permission}')", raw=conn.stderr_tail, tokens=tokens)
            if stop == "cancelled" and turn.denials:
                # 거절을 턴의 끝으로 받는 에이전트(grok 은 `cancellationCategory: PermissionRejected` 로 닫는다)
                return fail(f"acp: the agent stopped when '{turn.denials[-1]['tool']}' was refused "
                            f"(permission '{permission}')", raw=conn.stderr_tail, tokens=tokens)
            if stop != "end_turn":
                why = _STOPPED.get(stop, f"the turn ended as '{stop or 'unknown'}'")
                return fail(f"acp: {why} (stopReason={stop or 'unknown'})", raw=conn.stderr_tail, tokens=tokens)
            text = turn.answer()
            if not text:
                return fail("acp: empty response", raw=conn.stderr_tail, tokens=tokens)
            # 메시지 경계는 세션 응답으로 닫되 도구의 미보고 종료를 성공으로 채우지 않는다.
            if trace._acp_message is not None:
                trace.end("llm", trace._acp_message[1])
            return AdapterResult(text=text, duration=time.time() - started, tokens=tokens,
                                 cost_usd=_cost_of(turn.usage_update, resumed=bool(resume)),
                                 raw=conn.stderr_tail[-4000:], ok=True, session_token=session_id,
                                 native=_native(facts, turn))
        finally:
            trace.finish()
            if ending is not None and not ending.done():
                ending.cancel()
            for task in list(cancel_tasks):
                if not task.done():
                    task.cancel()
            if conn is not None:
                try:
                    await asyncio.shield(conn.close(kill=killed))
                except BaseException:  # noqa: BLE001 — 거두기의 오류가 결과를 뒤집으면 안 된다
                    pass
            if emptydir is not None:
                shutil.rmtree(emptydir, ignore_errors=True)

    async def _open_session(self, ask: Ask, init: dict[str, Any], cwd: Path, servers: list[dict[str, Any]],
                            permission: str, resume: Optional[str], generation: int = 1) -> Any:
        """세션을 열거나 다시 연다 → `(세션 id, 응답)`. 못 열면 오류 문구.

        에이전트가 `auth_required` 로 답하면 한 번 인증하고(`authenticate`, v2 는 `auth/login`) 다시 연다 — 채팅 엔진의
        `authenticateOnAuthRequired` 와 같다. 고르는 규칙은 `acp_wire.pick_auth_method`, 끄는 것은 `acp.authenticate: false` 다.
        두 번째도 `auth_required` 면 그대로 올린다."""
        caps = init.get("agentCapabilities") if isinstance(init.get("agentCapabilities"), dict) else {}
        try:
            return await self._setup_session(ask, caps, cwd, servers, permission, resume, generation)
        except acp.AcpError as exc:
            if exc.code != acp.AUTH_REQUIRED or self.spec.get("authenticate") is False:
                raise
            method_id, problem = acp_wire.pick_auth_method(init.get("authMethods"), self.spec.get("auth_method"))
            if problem:
                raise _SignInFailed(problem) from None
            if method_id is None:
                raise
            try:
                await ask("authenticate", acp_wire.method(generation, "authenticate"), {"methodId": method_id},
                          HANDSHAKE_TIMEOUT)
            except acp.AcpError as failed:
                raise _SignInFailed(f"signing in with '{method_id}' failed ({failed.message})") from None
            return await self._setup_session(ask, caps, cwd, servers, permission, resume, generation)

    async def _setup_session(self, ask: Ask, caps: dict[str, Any], cwd: Path, servers: list[dict[str, Any]],
                             permission: str, resume: Optional[str], generation: int) -> Any:
        params: dict[str, Any] = {"cwd": str(cwd), "mcpServers": servers}
        # 다시 열 때도 싣는다 — 빠지면 노드 권한이 세션을 처음 연 권한으로 남는다(grok 의 `yoloMode`, 엔진의 `sessionMeta` 와 같다)
        meta = self._per_permission("new_meta", permission)
        if isinstance(meta, dict) and meta:
            params["_meta"] = dict(meta)
        if resume:
            method = _reopen_method(caps)
            if method is None:
                return "acp: the agent cannot reopen a session (no session/resume, no session/load)"
            opened = await ask(method, method, {"sessionId": resume, **params}, SESSION_TIMEOUT)
            return resume, acp_wire.session_reply(generation, opened)
        opened = acp_wire.session_reply(generation, await ask("session/new", "session/new", params, SESSION_TIMEOUT))
        session_id = opened.get("sessionId")
        if not isinstance(session_id, str) or not session_id:
            return "acp: the agent opened a session without an id"
        return session_id, opened


@dataclass
class _Step:
    """팀의 한 걸음 동안만 있는 것 - 모델 요청을 대신 보내는 중계와, 걸음이 끝나면 지우는 폴더."""
    harness: harness_acp.AcpHarness
    relay: MessagesRelay
    folder: Path
    workspace: Path


class HarnessAcpAdapter(AcpCLIAdapter):
    """Nabla 가 스스로 띄우는 하네스(`harness_acp.HARNESSES`)의 팀 한 걸음(D880). 세션을 열고 답을 받는 길은 보통의 ACP 에이전트와 같고, 다른 것은 넷이다.

    - **무엇을 어떻게 띄우는지는 표가 정한다.** 행의 `acp.args` · `acp.env` 는 읽지 않는다. 걸음마다 새 프로세스이고, 채팅과 같은 설정과 플러그인 위에 이 걸음의 것을 더 얹는다.
    - **권한은 하네스 안에서 걸린다.** 플러그인이 도구를 이름으로 거르므로 물을 것이 남지 않는다. 그래도 물어 오면 거절한다 - `decide` 는 읽기를 모두 허락한다.
    - **돈은 한 길로만 나간다.** 하네스가 받는 것은 중계의 주소와 한 번짜리 열쇠뿐이고, 진짜 키를 실은 요청은 이 프로세스가 비용 문을 지나 보낸다. 문이 없으면(`_spend_guard`) 띄우지 않는다.
      출력 상한의 측정과 연결 시험은 요청 하나뿐이라 하네스를 띄우지 않고 같은 자리로 바로 보낸다.
    - **사람의 하네스 폴더를 읽지 않는다**, 상속 모드에서도. 그 폴더의 설정은 요청의 주소를 바꾸고 플러그인을 더할 수 있다. 상속 모드에서 이어받는 것은 사람의 홈과 프로젝트의
      지침 · 스킬이다. 하네스의 홈은 걸음마다 새로 만들고, 이어 갈 대화만 따로 남긴다."""
    enforces_permission = "enforced"
    fanout_controls = ("off", "max_concurrent", "max_depth")
    _step: Optional[_Step] = None

    def __init__(self, model_entry: dict[str, Any], transport: Any = None):
        super().__init__(model_entry)
        self._transport = transport                 # 시험이 벤더를 대신한다

    @classmethod
    def permission_enforcement_for(cls, model_entry: dict[str, Any], permission: str) -> str:
        return "enforced"

    @classmethod
    def isolates_for(cls, model_entry: dict[str, Any]) -> bool:
        return True

    @classmethod
    def network_enforcement(cls, model_entry: dict[str, Any], permission: str, network: bool) -> str:
        """전체 권한의 명령은 네트워크에 닿는다. 그 아래에는 명령이 없어 차단이 온전하다. 허용은 웹 페이지 읽기뿐이다 - 웹 검색은 값을 미리 잡을 수 없어 늘 닫혀 있다."""
        return "partial" if network or permission == "full" else "enforced"

    def judge(self, *_asked: Any) -> tuple[bool, str]:
        return False, "nobody is asked during a step of a team"

    def tool_call(self, call: dict[str, Any]) -> dict[str, Any]:
        return self._step.harness.tool_call(call) if self._step is not None else call

    def _refusal(self, said: Optional[str] = None) -> Optional[str]:
        return None if self._step is not None else COST_BOUND_UNAVAILABLE

    #: 전체 권한이 아니면 그 도구는 어차피 거절된다(`dsh-access.mjs`). 띄우면 프로그램만 돌고 모델은 쓰지 못할 도구를 본다
    servers_need_full = True

    def _startable(self, servers: list[dict[str, Any]], called: dict[str, str]) -> list[dict[str, Any]]:
        """하네스는 서버의 명령을 절대 경로로만 받고, 하나라도 못 뜨면 세션을 열지 않는다. 이 PC 에 없는 것은 열기 전에 이름을 댄다."""
        out = []
        for server in servers:
            if "command" in server:
                argv = harness_acp.startable(server["command"], server["args"])
                if argv is None:
                    raise ValueError(harness_acp.needs_program(called.get(server["name"], server["name"]), server["command"]))
                server = {**server, "command": argv[0], "args": argv[1:]}
            out.append(server)
        return out

    def _unopened(self, exc: acp.AcpError, called: dict[str, str]) -> Optional[str]:
        server = self._step.harness.server_that_failed(exc.data) if self._step is not None else None
        if server is None:
            return None
        if server.startswith("nabla-"):
            return "acp: Nabla's own tools did not start. Run this again."
        return f"acp: {called.get(server, server)} did not start. Check this tool or remove it from the agent."

    def _why(self, error: str) -> str:
        """중계가 아는 까닭이 먼저다 - 하네스는 비용 거절도 벤더의 오류도 제 말로 바꿔 말한다. 벤더가 오류에 키를 되풀이했을 수 있어 그 글은 가린다."""
        relay = self._step.relay if self._step is not None else None
        return error if relay is None or error == "timeout" else relay.denied or relay.failure or relay.unsaid(error)

    def _spent(self, tokens: dict[str, Any]) -> dict[str, Any]:
        return self._step.relay.tokens() if self._step is not None else tokens

    async def _in_project(self, argv: list[str], env: dict[str, str], cwd: Path, node_spec: dict[str, Any],
                          permission: str) -> tuple[list[str], dict[str, str], Optional[str]]:
        """DeepSeek Harness 는 프로젝트의 설정으로 아무것도 시작하지 않고(0.3.0 실측) Nabla 의 빈 폴더에서 뜬다."""
        return argv, env, None

    def _option(self, category: str, value: str) -> str:
        return self._step.harness.model_option(value) if category == "model" and self._step is not None else value

    async def call(self, prompt: str, node_spec: dict[str, Any], workspace_dir: Path, **options: Any) -> AdapterResult:
        started = time.time()

        def refused(error: str) -> AdapterResult:
            return AdapterResult(text="", duration=time.time() - started, ok=False, error=error)

        harness, guard = harness_acp.of_entry(self.model_entry), guard_of(node_spec)
        ref = node_spec.get("model") if isinstance(node_spec.get("model"), dict) else {}
        model = str(ref.get("submodel") or self.cli_model or "")
        if harness is None or guard is None or guard.pair.get("model") != model:
            return refused(COST_BOUND_UNAVAILABLE)              # 승인한 짝과 부를 모델이 다르면 그 승인으로 보내지 않는다
        try:
            key = await asyncio.to_thread(harness_acp.read_key, harness, storage.root())
        except harness_acp.LaunchProblem as exc:
            return refused(str(exc))
        if key is None:
            return refused(f"Your {harness.key_name} is missing in Nabla. Add it in Agent Hub › Providers.")
        wire = model.partition("/")[2]
        if cap := getattr(guard, "output_cap", None):           # 측정과 연결 시험 - 사람이 창에서 본 그 요청 하나만 보낸다. 프로그램은 띄우지 않는다
            plain = AnthropicAdapter({"api": {**harness.api, "max_tokens": cap}}, self._transport, key=key)
            return await plain._once({"model": wire, "max_tokens": cap, "messages": [{"role": "user", "content": prompt}], **harness.thinks},
                                     options.get("timeout"), started, guard)
        relay = MessagesRelay(guard, model=wire, url=harness.api["base_url"], key=key,
                              output_cap=spend_gate.output_cap_of(self.model_entry), transport=self._transport)
        folder = await asyncio.to_thread(harness_launch.step_folder)
        try:
            async with relay:
                run = copy.copy(self)
                run._step = _Step(harness, relay, folder, Path(workspace_dir).resolve())
                return await AcpCLIAdapter.call(run, prompt, {**node_spec, "model": {**ref, "submodel": model}}, workspace_dir, **options)
        finally:
            await asyncio.shield(asyncio.to_thread(harness_launch.drop_step, folder))

    async def _program(self, node_spec: dict[str, Any], permission: str, *, model: Optional[str], effort: Optional[str],
                       emptydir: Optional[Path]) -> tuple[list[str], dict[str, str], Optional[Path]]:
        try:
            return await asyncio.to_thread(self._launch, node_spec, permission, str(model))
        except harness_acp.LaunchProblem as exc:
            raise _NotStarted(str(exc)) from None

    def _launch(self, node_spec: dict[str, Any], permission: str, model: str) -> tuple[list[str], dict[str, str], Path]:
        harness, relay, folder = self._step.harness, self._step.relay, self._step.folder
        isolated, network = harness_mode_of(node_spec) != INHERIT, network_of(node_spec)
        home = folder / "home"
        home.mkdir()
        environ = isolation_env(harness.id, home=home) if isolated else {**clean_env(), harness.own_credentials[0]: str(home)}
        keeps = node_spec.get("memory") == "session"
        persons = harness_acp.own_home(harness)
        step = harness_acp.TeamStep(
            address=relay.address, model=model, output_cap=relay.output_cap,
            web=network is not False if permission == "full" else network is True,
            subagents=native_fanout(self.model_entry, node_spec) != "off", limits=fanout_limits(node_spec),
            tools=_bridge_tools(node_spec), isolated=isolated, workspace=str(self._step.workspace), persons=str(persons) if persons else None,
            kept=str(kept_sessions(harness.id, home_name(node_spec, None)) if keeps else folder))
        argv = harness_launch.team_command(harness, step, folder, environ)
        return argv, harness_launch.team_environment(harness, permission, relay.token, environ), harness_launch.start_folder(harness, storage.root())


def _server_names(registry: Any, carried: list[dict[str, Any]]) -> dict[str, str]:
    """켜 둔 도구 서버의 id → 사람에게 부르는 이름(등록할 때 적은 것). 묶음이 데려온 서버는 id 가 해시라 묶음 안의 이름으로 부른다."""
    own = {str(row["id"]): str(row.get("name") or row["id"]) for row in registry.list_servers(include_state=False) if row.get("id") and row.get("enabled") is not False}
    return {**{row["id"]: str(row["server_name"]) for row in carried}, **own}


def _bridge_tools(node_spec: dict[str, Any]) -> tuple[str, ...]:
    """전체 권한이 아닌 걸음도 쓰는 Nabla 자신의 다리 도구 - 기억은 이름으로, 앱과 로컬 모델은 서버로 허락한다. 읽기만 하는 걸음에는 다리가 읽는 도구만 낸다(경계는 다리다)."""
    from backend.memory.keys import bridge_access, tools_for

    memory = node_spec.get("_memory_mcp")
    named = [f"mcp__{memory['name']}__{tool}" for tool in tools_for(bridge_access(memory))] if memory else []
    return (*named, *(f"mcp__{spec['name']}__*" for spec in (node_spec.get("_app_mcp"), node_spec.get("_model_mcp")) if spec))


def _reopen_method(caps: dict[str, Any]) -> Optional[str]:
    """세션을 다시 여는 메서드 — 이력을 재생하지 않는 `session/resume` 이 먼저, 없으면 `session/load`(이력을 다시 흘린다 —
    `_Turn.collecting` 이 그것을 버린다). 둘 다 없으면 None."""
    session_caps = caps.get("sessionCapabilities") if isinstance(caps.get("sessionCapabilities"), dict) else {}
    if isinstance(session_caps.get("resume"), dict):
        return "session/resume"
    return "session/load" if caps.get("loadSession") else None


async def _turn_end(conn: acp.AcpConnection, waiter: asyncio.Future, completion: Optional[asyncio.Future]) -> dict:
    """턴의 끝 — v1 은 `session/prompt` 의 응답, v2 는 그 응답(접수) 뒤의 `state_update` idle 이다. 기다리는 사이 연결이
    닫히면 `AcpClosed` 다(idle 이 다시는 오지 않는다)."""
    accepted = await waiter
    if completion is None:
        return accepted
    await asyncio.wait({completion, conn.ended}, return_when=asyncio.FIRST_COMPLETED)
    if completion.done():
        return completion.result()
    raise acp.AcpClosed(conn.returncode, conn.stderr_tail)


def _consume(task: asyncio.Future) -> None:
    if not task.cancelled():
        task.exception()


def _tail_note(conn: acp.AcpConnection, cwd: Path) -> str:
    """오류 문구 끝에 붙일 stderr 꼬리 — 기록(run.json)에 남으므로 경로 · 비밀을 가린 뒤 자른다. 없으면 빈 글."""
    from backend.redact import audit_text

    tail = conn.stderr_tail.strip()
    if not tail:
        return ""
    return " — " + audit_text(tail, data_root=Path("."), workspace=str(cwd))[-_ERROR_TAIL:]


async def _cancel(conn: acp.AcpConnection, session_id: Any, *,
                  timeout: Optional[float] = CANCEL_SEND_TIMEOUT) -> bool:
    if not session_id:
        return False
    try:
        await conn.notify("session/cancel", {"sessionId": session_id}, timeout=timeout)
        return True
    except (acp.AcpClosed, OSError, asyncio.TimeoutError):
        return False


def _cost_of(update: Optional[dict[str, Any]], *, resumed: bool) -> Optional[float]:
    """`usage_update` 의 비용 — 세션 **누계**라 새 세션의 첫 턴일 때만 이 호출의 비용이다. 0 은 모른다는 뜻으로 본다."""
    cost = (update or {}).get("cost")
    if resumed or not isinstance(cost, dict) or str(cost.get("currency") or "").upper() != "USD":
        return None
    amount = cost.get("amount")
    return float(amount) if isinstance(amount, (int, float)) and not isinstance(amount, bool) and amount > 0 else None


def _native(facts: dict[str, Any], turn: _Turn) -> dict[str, Any]:
    """기록에 싣는 실행 사실 — 에이전트가 말한 것만(없는 것을 0 으로 채우지 않는다)."""
    out: dict[str, Any] = {}
    detail = {k: v for k, v in facts.items() if v not in (None, "", {}, [])}
    if turn.asked:
        detail["permission_requests"] = turn.asked
    if turn.tools:
        detail["tool_calls"] = turn.kinds()
    if detail:
        out["acp"] = detail
    if turn.denials:
        out["permission_denials"] = turn.denials[:50]
    return out
