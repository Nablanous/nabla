"""Claude Code CLI 어댑터.

헤드리스: `claude -p --output-format json`. 격리: CLAUDE_CONFIG_DIR 를 크레덴셜만 담은
throwaway dir 로 지정(개인 CLAUDE.md 미주입) + --strict-mcp-config(MCP 차단) +
--disable-slash-commands. cwd=노드 워크스페이스.

effort: 네이티브 `--effort` 플래그. 동적 워크플로 값(ultracode)은 `--settings '{"ultracode":true}'` 로 켠다 —
registry dynamic_workflow 참조(`--effort ultracode` 도 v2.1.203 부터 받지만 격리 플래그와 함께 확인된 길은 설정 쪽이다).

네이티브 팬아웃(D130): 끄면 `--disallowedTools Agent,Workflow` + `CLAUDE_CODE_DISABLE_WORKFLOWS=1`, 상한은 env.
토큰: 결과의 `usage` 는 주 에이전트 루프만 센다 — 자식·보조 모델까지의 합은 `modelUsage` 다. 재개(`--resume`)한 호출의
`modelUsage`·`total_cost_usd` 는 세션 누계라 세션마다 커서를 두고 그 차를 싣는다(아래 「재개한 세션의 계량 커서」).
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import math
import os
import re
import sys
import threading
import time
import uuid
from collections import Counter
from pathlib import Path
from typing import Any, Callable, Iterable, Optional

from backend import api_errors, atomic_io, env as nabla_env, folder_trust, inproc_ids, safepath
from backend.adapter_trace import InvocationTrace
from backend.executor.adapters import progress
from backend.executor.adapters.base import (
    DEFAULT_PERMISSION, Adapter, AdapterResult, engine_hint, fill_args, human_cli_error, network_of, research_of, tell_status)
from backend.executor.adapters.cli_common import (
    CLIStreamAbort, clean_env, memory_url, positive_int as _int, run_cli, strip_audit_fields)
from backend.executor.adapters.progress_redaction import ProgressRedactor
from backend.executor.adapters.isolation import (
    INHERIT, cli_home_root, endpoint_claude_config, harness_mode_of, home_name, isolated_claude_config,
    isolation_args, isolation_env)
from backend.executor.output_parser import native_schema
from backend import optional_modules
from backend.model_catalog import config_dir_for, endpoint_of
from backend.single import allowed_efforts, dynamic_workflow, fanout_limits, native_fanout

# 실행 권한(D80) → claude 네이티브 플래그. `--permission-mode` 는
# acceptEdits|auto|bypassPermissions|manual|dontAsk|plan 을 받는다(2026-08-04 `claude --help` 실측).
# full 만 `--dangerously-skip-permissions` 를 그대로 쓴다 — bypassPermissions 와 같은 뜻이지만
# 이 플래그가 지금까지 검증된 헤드리스 경로다(바꿀 이유가 없다).
_PERM_ARGS: dict[str, list[str]] = {
    "full": ["--dangerously-skip-permissions"],
    "edits": ["--permission-mode", "acceptEdits"],
    "plan": ["--permission-mode", "plan"],
}

# 조사 모드(D400) — 읽기 전용으로 **결과를 내는** 호출. 네이티브 plan 모드는 계획 파일·ExitPlanMode 흐름을 시켜 모델이 결과 대신 계획을
# 내거나 "계획 모드 절차는 생략했습니다" 라고 덧붙인다(2026-10-19 실측, claude 2.1.302 · haiku — 같은 조사 지시에 plan 3턴·$0.014, dontAsk 2턴·$0.006,
# plan 쪽 답에만 그 군말이 붙었다). 그래서 읽기 전용을 **도구 허용 목록**으로 건다 — `--tools` 에 없는 도구는 모델에 보이지도 않으므로 셸·편집 도구가
# 아예 없고(같은 날 실측: 파일을 지우고 만들라 시켰더니 도구가 없다고 답했고 작업 폴더는 그대로였다), `dontAsk` 는 사전 허락 없는 호출을 묻지 않고
# 거절한다(작업 폴더 밖 Read 도 거절됐다). `--json-schema` 의 구조화 출력은 이 허용 목록과 함께 돈다(같은 날 실측).
_RESEARCH_PERM_ARGS = ["--permission-mode", "dontAsk"]
_RESEARCH_TOOLS = ("Read", "Glob", "Grep")
# 네트워크(D402)에 걸리는 claude 의 내장 도구. `-p` 에는 물을 사람이 없어 plan·edits 에서는 이름을 허락해야 돌고(`--allowedTools`),
# 막을 때는 `--disallowedTools` 로 목록에서 뺀다. 2026-10-19 실측: dontAsk·plan 둘 다 `--allowedTools WebSearch,WebFetch` 로 WebFetch 가 돌았다.
_WEB_TOOLS = ("WebSearch", "WebFetch")


#: 도는 동안 바뀐 설정을 막는 훅(D890). Claude Code 는 설정 파일이 바뀌면 곧바로 다시 읽고, 그사이 프로젝트에 생긴 훅을 묻지 않고 돌린다(2.1.355 실측). 종료 코드 2 가
#: "들이지 않는다" 이고, 바뀐 것은 다음 걸음부터 센다. 어느 파일이든 막는다 - 사람의 설정이 바뀌는 것만 들여도, 막아 둔 프로젝트의 것이 함께 들어온다(실측)
_HOLD = {"hooks": {"ConfigChange": [{"hooks": [{"type": "command", "command": "exit 2"}]}]}}

#: 켜면(앞의 것) 또는 끄면(뒤의 것) 무언가를 끄기만 하는 칸. 훅을 모두 끄는 `disableAllHooks` 와 플러그인을 끄는 `enabledPlugins` 는 넣지 않는다 - 사람이 스스로 걸어 둔 훅까지 끈다
_SWITCHES = (("disableAgentView", "disableArtifact", "disableBundledSkills", "disableClaudeAiConnectors", "disableRemoteControl", "disableSkillShellExecution",
              "disableWorkflows", "isolatePeerMachines"), ("autoMemoryEnabled", "enableArtifact"))

#: Claude Code 는 받지 않는 값이 하나만 있어도 `--settings` 전부를, Nabla 의 훅까지 말없이 버린다(2.1.40, 2.1.100, 2.1.355 실측). 그래서 어느 판이나 받는 꼴만 옮긴다
_SERVER_NAME, _VARIABLE, _PATH = re.compile(r"[a-zA-Z0-9_-]+"), re.compile(r"[a-zA-Z_][a-zA-Z0-9_]*"), re.compile(r"[^\0]+")

#: 이 도구들의 규칙은 경로를 적는다. 맨 앞의 빗금 하나는 `.claude` 를 든 폴더라는 뜻이다
_RULE_FROM_THERE = re.compile(r"^(Edit|Glob|Grep|LS|MultiEdit|NotebookEdit|Read|Write)\(/(?!/)")


def _rule_folder(folder: str) -> str:
    """규칙에 적는 폴더 전체(`//c/work/app/`). 이름에 든 무늬 글자는 글자 그대로다."""
    names = [name for name in re.split(r"[/\\]+", folder) if name]
    if names and re.fullmatch(r"[A-Za-z]:", names[0]):
        names[0] = names[0][0].lower()
    return "/".join(["/", *(re.sub(r"([*?!\[\]#])", r"\\\1", name) for name in names), ""])


def _table(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _names_a_server(row: Any) -> bool:
    """막을 MCP 서버를 가리키는 한 줄인가 - 이름, 주소, 명령 가운데 하나만 적는다."""
    [(name, value)] = row.items() if isinstance(row, dict) and len(row) == 1 else [("", None)]
    return isinstance(value, str) if name in ("serverName", "serverUrl") else (
        name == "serverCommand" and isinstance(value, list) and bool(value) and all(isinstance(word, str) for word in value))


def _server_tools(name: str) -> str:
    """그 서버의 도구를 모두 가리키는 규칙. Claude Code 가 도구의 이름을 짓는 법과 같다."""
    tools = re.sub(r"[^a-zA-Z0-9_-]", "_", name)
    return "mcp__" + (re.sub("_+", "_", tools).strip("_") if name.startswith("claude.ai ") else tools)


def _file_limits(said: dict[str, Any], base: Path, roots: Iterable[str]) -> dict[str, Any]:
    """설정 파일 하나(`base/.claude/…`)가 막거나 묻게 하는 것만."""
    def rows(value: Any) -> list[Any]:
        return value if isinstance(value, list) else []

    def texts(value: Any) -> list[str]:
        return [item for item in rows(value) if isinstance(item, str)]

    def on(held: dict[str, Any], *names: str) -> dict[str, bool]:
        return {name: True for name in names if held.get(name) is True}

    def whole(path: str) -> str:
        return path if re.match(r"[~/\\]|[A-Za-z]:", path) else f"{base}/{path.removeprefix('./')}"

    def denied(value: Any, name: str, fits: re.Pattern[str], word: Callable[[str], str]) -> list[dict[str, str]]:
        return [{name: word(text), "mode": "deny"} for text in texts([_table(row).get(name) for row in rows(value)]) if fits.fullmatch(text)]

    def locked(held: dict[str, Any], name: str) -> dict[str, str]:
        return {name: "disable"} if held.get(name) == "disable" else {}

    asked, box = _table(said.get("permissions")), _table(said.get("sandbox"))
    files, keys = _table(box.get("filesystem")), _table(box.get("credentials"))
    rules = {name: list(dict.fromkeys(_RULE_FROM_THERE.sub(lambda found: f"{found[1]}({_rule_folder(root)}", rule) for rule in texts(asked.get(name)) for root in roots))
             for name in ("deny", "ask")}
    # 앞선 판이 받지 않는 이름(빈칸, 점)의 서버는 그 도구를 막는 규칙으로 옮긴다
    servers = [row for row in rows(said.get("deniedMcpServers")) if _names_a_server(row)]
    named = [row for row in servers if _SERVER_NAME.fullmatch(row.get("serverName", "-"))]
    rules["deny"] += dict.fromkeys(_server_tools(row["serverName"]) for row in servers if row not in named and row["serverName"].strip())
    # 먼저 물으라는 자리는 막는다. `--settings` 의 물음은 프로젝트의 것과 달라, 한 번 허락하면 거기에 쓰는 일까지 연다
    first = [row if isinstance(row, dict) else {"path": row} for row in rows(files.get("ask"))]
    shut = {"denyRead": [*rows(files.get("denyRead")), *(row.get("path") for row in first if row.get("access") != "write")],
            "denyWrite": [*rows(files.get("denyWrite")), *(row.get("path") for row in first)]}
    turns_on, turns_off = _SWITCHES
    return _spoken({
        "permissions": {**rules, **on(asked, "blockReadsOutsideWorkingDirectories", "blockWritesOutsideWorkingDirectories", "denyInsteadOfPrompting"),
                        **locked(asked, "disableBypassPermissionsMode")},
        "sandbox": {**on(box, "failIfUnavailable"),
                    **{name: False for name in ("allowUnsandboxedCommands", "autoAllowBashIfSandboxed") if box.get(name) is False},
                    "filesystem": {name: [whole(path) for path in texts(places)] for name, places in shut.items()},
                    "network": {"deniedDomains": texts(_table(box.get("network")).get("deniedDomains"))},
                    "credentials": {"files": denied(keys.get("files"), "path", _PATH, whole), "envVars": denied(keys.get("envVars"), "name", _VARIABLE, str)}},
        "deniedMcpServers": named,
        **locked(asked, "disableAutoMode"), **locked(said, "disableAutoMode"), **on(said, *turns_on), **{name: False for name in turns_off if said.get(name) is False},
        # 다른 세션이 보내는 말: 여기 적은 말이 사람의 설정보다 앞서므로, 붙들어 두라는 것(`hold`)도 거절로 옮겨야 사람이 거절해 둔 것을 풀지 않는다
        **({"crossSessionInbound": "refuse"} if said.get("crossSessionInbound") in ("hold", "refuse") else {}),
    }) or {}


def _spoken(value: Any) -> Any:
    """빈 표와 빈 목록을 뺀 것. 남는 것이 없으면 None."""
    if isinstance(value, dict):
        return {name: kept for name, inner in value.items() if (kept := _spoken(inner)) is not None} or None
    return (value or None) if isinstance(value, list) else value


def _joined(given: Any, added: Any) -> Any:
    if isinstance(given, list) and isinstance(added, list):
        return [*given, *added]
    if isinstance(given, dict) and isinstance(added, dict):
        return {**given, **{name: _joined(given.get(name), value) for name, value in added.items()}}
    return added


def project_limits(folder: str | Path) -> dict[str, Any]:
    """프로젝트의 설정을 빼고 띄울 때 `--settings` 로 옮기는 것 - 막고, 묻게 하고, 가두는 칸만이다(D890). 여는 칸까지 옮기면 남의 프로젝트가 권한을 연다.

    Chat 의 `claudeProjectLimits`(`claudeAgentOverlay.ts`)와 같은 규칙이다. 파일은 Claude Code 가 이기게 하는 차례이고, 샌드박스를 켜고 끄는 말은 맨 앞의 것만 센다."""
    place = folder_trust.where(folder)
    local = [place.local] if place.local is not None and os.name != "nt" else []
    places = [*((base, ".claude/settings.local.json") for base in dict.fromkeys((*local, place.cwd))), (place.cwd, ".claude/settings.json")]
    files = [(base, _table(folder_trust.settings(base, name))) for base, name in places]
    switches = (_table(said.get("sandbox")).get("enabled") for _, said in files)
    boxed = next((word for word in switches if isinstance(word, bool)), False)
    limits: dict[str, Any] = {"sandbox": {"enabled": True, "autoAllowBashIfSandboxed": False}} if boxed else {}
    for base, said in files:
        # 저장소의 꼭대기에 있는 파일의 규칙은 거기서도, 작업 폴더에서도 센다
        limits = _joined(limits, _file_limits(said, base, dict.fromkeys((str(base), str(place.cwd), os.path.normpath(folder)))))
    return limits


def _limits_for(command: str, folder: str | Path) -> dict[str, Any]:
    """이 실행 파일에 옮길 `project_limits`. 2.1.100 보다 앞의 판은 틀린 규칙 하나 때문에도 `--settings` 를 모두 버려(2.1.40 실측), 옮길 것이 있으면 시작하지 않는다."""
    limits = project_limits(folder)
    if limits:
        folder_trust.needs(command, "Claude Code", "2.1.100")
    return limits


def _keep(settings: dict[str, Any], folder: Optional[Path] = None, stem: str = "") -> str:
    """이 호출의 설정을 파일로 두고 그 자리를 준다. 이름이 내용의 지문이라 나란히 도는 호출이 서로의 설정을 바꾸지 않고, 같은 설정이면 같은 파일이라 쌓이지 않는다(D853)."""
    text = json.dumps(settings, ensure_ascii=False, indent=2) + "\n"
    path = (folder or cli_home_root() / "run-settings") / f"{stem}{hashlib.sha256(text.encode('utf-8')).hexdigest()[:16]}.json"
    atomic_io.keep_text(path, text, mode=0o600)
    return str(path)


def _with_settings(words: list[str], added: dict[str, Any]) -> Optional[list[str]]:
    """`--settings` 에 이것을 더한 말. 그 깃발은 한 번만 듣는다: 터미널의 훅처럼 글로 실려 있으면 거기에 합치고, 줄이 스스로 파일을 가리키면 None 이다(그 파일이 무엇을 여는지 모른다)."""
    if not any(word.partition("=")[0] == "--settings" for word in words):
        return ["--settings", _keep(added), *words]
    at = words.index("--settings") + 1 if "--settings" in words else len(words)
    try:
        given = json.loads(words[at]) if at < len(words) else None
    except ValueError:
        given = None
    return [*words[:at], json.dumps(_joined(given, added)), *words[at + 1:]] if isinstance(given, dict) else None


def without_project(argv: list[str], env: dict[str, str], folder: str | Path) -> tuple[list[str], dict[str, str]]:
    """프로젝트의 설정 없이 띄우는 (명령, 환경) - 이 어댑터를 지나지 않는 Claude Code(터미널 걸음, Studio 와 사람이 더한 줄)의 것이다(D890)."""
    words, limits = argv[1:], _limits_for(argv[0], folder)
    said = _with_settings(words, limits) if limits else words
    if said is None or any(word.partition("=")[0] == "--setting-sources" for word in words):
        raise folder_trust.FolderTrustError(folder_trust.NO_WAY)
    return ([argv[0], "--add-dir", str(folder), "--setting-sources", "user", *said],
            {**env, "CLAUDE_CODE_ADDITIONAL_DIRECTORIES_CLAUDE_MD": "1"})


def holding(argv: list[str]) -> list[str]:
    """도는 동안 바뀐 설정을 막아 두고 띄우는 명령(`_HOLD`). 스스로 설정 파일을 가리키는 줄은 그대로 둔다."""
    said = _with_settings(argv[1:], _HOLD)
    return argv if said is None else [argv[0], *said]


def _has_platform_tools(node_spec: dict[str, Any]) -> bool:
    """이 호출에 Del 의 플랫폼 가상 서버가 붙었는가."""
    return any(inproc_ids.is_virtual(item) for item in node_spec.get("mcp") or ())


# `CLAUDE_CODE_EFFORT_LEVEL` 로 실어도 되는 강도 이름은 모델 카탈로그의 그 조합 목록이다(`single.allowed_efforts`) — env 는 플래그보다
# 너그럽다(2.1.284 바이너리): 모르는 이름은 무시하고, `auto`·`unset` 은 "강도를 보내지 않음" 이며, 숫자는 사고 예산이 된다(`--effort 12`
# 는 거부된다). 그래서 카탈로그가 이 모델이 받는다고 적은 이름만 싣는다.

# 비-네이티브 끝점(DeepSeek 따위)으로 향하는 호출의 환경 — 이름과 값 규약은 DeepSeek 의 Claude Code 통합 문서(2026-10-20)를 따른다.
# `ANTHROPIC_AUTH_TOKEN` 은 Bearer 헤더 값이다(`ANTHROPIC_API_KEY` 는 X-Api-Key 로 간다). 컨텍스트가 1M 이상인 모델에는 `[1m]` 접미를 붙여 클라이언트가
# 200K 에서 일찍 압축하지 않게 하고, 보조 모델(haiku)과 서브에이전트는 접미 없이 같은 모델이다 — 이름을 안 맞추면 클라이언트가 Anthropic 의
# 이름(claude-haiku-*)으로 보조 호출을 보내 끝점이 다른 모델로 매핑해 버린다.
_LONG_CONTEXT = 1_000_000

# 끝점 호출의 자식 환경에서 벗기는 이름(접두) — 구독 · 다른 공급자의 자격을 이 호출로 끌어오거나, 끝점 주소를 우회하거나, 남의 머리를 끝점에 실어 보내는 변수.
# Claude Code 의 인증 순서(공식 Authentication 문서, 2026-10-20)에서 클라우드 공급자 스위치(`CLAUDE_CODE_USE_*`)는 `ANTHROPIC_AUTH_TOKEN` 보다 앞이라
# 끝점 주소를 건너뛰고, `CLAUDE_CODE_OAUTH_TOKEN` · Anthropic 프로필 · 연합 변수는 Bearer 토큰이 없을 때 뒤를 잇는다. `ANTHROPIC_CUSTOM_HEADERS` 같은
# 머리 변수는 게이트웨이 인증 머리를 흔히 싣는다. 서버를 띄운 셸에 그것들이 있어도(`clean_env` 는 사용자가 셸에서 정한 변수를 그대로 둔다) 구독 자격이나
# 다른 서비스의 머리가 남의 끝점으로 가는 길은 없어야 한다. `CLAUDE_CODE_GIT_BASH_PATH` 처럼 자격이 아닌 `CLAUDE_CODE_*` 는 그대로 둔다.
_ENDPOINT_STRIPPED_PREFIXES = ("ANTHROPIC_", "CLAUDE_CODE_USE_", "CLAUDE_CODE_OAUTH", "CLAUDE_CODE_SKIP_")
# 키가 없는 끝점(루프백)에도 Bearer 자리표시자를 준다 — `ANTHROPIC_AUTH_TOKEN` 이 인증 순서 2번이라 이것이 있으면 아래 순위(구독 OAuth 포함)는 아예 보지 않는다.
# 로컬 Anthropic 호환 서버 문서들이 쓰는 관례와 같다(값은 비밀이 아니다).
_KEYLESS_TOKEN = "nabla-keyless-endpoint"

# 생각 요약(D646). Claude 5 계열 · Opus 4.7 이후의 API 기본은 생각 글을 비우는 `display: omitted` 라 Trace 의 생각 단계가 글 없이 남았다. Agent SDK 가
# 쓰는 숨은 플래그 `--thinking-display summarized` 가 요약을 켠다. `--help` 에 없는 플래그라 판마다 사라질 수 있어 그 실행 파일이 받는지 모델 · 자격 없이
# 먼저 잰다: 모르는 값을 주면 고름 목록을 오류로 내고, 플래그가 없는 판은 `--version` 이 먼저 돌아 판 번호만 낸다(2026-11-14 실측 2.1.325 — 없는 플래그
# `--no-such-flag-xyz --version` 도 판 번호만 냈고, 빈 `CLAUDE_CONFIG_DIR` 에 아무것도 쓰지 않았다).
THINKING_DISPLAY = "summarized"
_THINKING_PROBE_TIMEOUT = 20.0
# 열쇠(`_probe_key`) → (받는가, 그 값을 버릴 때 — None 이면 그 파일들이 바뀔 때까지)
_thinking_probe: dict[tuple[tuple[str, int, int], ...], tuple[bool, Optional[float]]] = {}
# 대상을 못 보는 래퍼(펴지 못하는 `.cmd` shim · 셸 스크립트)는 갱신을 알아챌 수 없어 이만큼만 믿는다
_THINKING_PROBE_UNSEEN_TTL = 300.0
# 첫 병렬 팀의 호출들이 같은 바이너리를 한 번만 잰다 — 늦게 끝난 실패가 먼저 끝난 성공을 덮지 않게. 잠금은 열쇠마다라 다른 실행 파일의 조회를 막지 않는다
_thinking_probe_locks: dict[tuple[tuple[str, int, int], ...], threading.Lock] = {}
_thinking_probe_guard = threading.Lock()


def thinking_display_listed(output: str) -> bool:
    """프로브 출력에 `--thinking-display` 의 고름 목록이 있고 그 안에 `summarized` 가 있는가."""
    for line in output.splitlines():
        head, sep, choices = line.partition("Allowed choices are")
        if sep and "--thinking-display" in head:
            return THINKING_DISPLAY in re.findall(r"[a-z-]+", choices)
    return False


def _wrapper_script(path: str) -> bool:
    """대상을 따로 띄우는 셸 래퍼인가 — `#!` 로 시작하고 그 줄에 node 가 없다(npm 이 까는 POSIX `claude` 는 node 스크립트 자신이라 아니다)."""
    try:
        with open(path, "rb") as handle:
            head = handle.readline(256)
    except OSError:
        return False
    return head.startswith(b"#!") and b"node" not in head


def _probe_key(found: str) -> Optional[tuple[tuple[tuple[str, int, int], ...], bool]]:
    """프로브 캐시의 열쇠와, 그 열쇠가 실제로 도는 프로그램까지 보는가. 열쇠는 실행이 띄우는 파일들(찾은 경로와, `.cmd` shim 이면 `run_sync` 가 편
    대상 · 스크립트)의 경로 · 수정 시각 · 크기다 — shim 을 두고 대상만 갱신해도 다시 잰다. 펴지 못하는 shim 과 셸 래퍼는 대상을 못 본다."""
    import stat

    from backend import _winexec, hostpath

    try:
        launched = _winexec.resolve([hostpath.resolve_exe(found)])
    except (OSError, ValueError, RuntimeError):
        launched = []
    parts = []
    for item in dict.fromkeys([found, *launched]):
        try:
            info = os.stat(item)
        except (OSError, ValueError):
            continue
        if stat.S_ISREG(info.st_mode):
            parts.append((str(item), info.st_mtime_ns, info.st_size))
    if not parts:
        return None
    program = launched[0] if launched else found
    seen = Path(program).suffix.lower() not in _winexec._SHIM_SUFFIXES and not _wrapper_script(program)
    return tuple(parts), seen


def _probe(found: str) -> bool:
    """`<found> --thinking-display nabla-probe --version` 의 고름 목록 오류 — 설정 폴더 · 홈은 일회용 작업 폴더다. 못 띄우거나 시간이 넘으면 받지 않는다."""
    import subprocess

    from backend.executor.adapters.cli_common import run_sync
    from backend.executor.adapters.isolation import scratch_workspace

    try:
        with scratch_workspace("thinking-probe") as cwd:
            alone = {"CLAUDE_CONFIG_DIR": str(cwd), "HOME": str(cwd), "USERPROFILE": str(cwd)}
            res = run_sync([found, "--thinking-display", "nabla-probe", "--version"], timeout=_THINKING_PROBE_TIMEOUT,
                           env={**clean_env(), **alone}, cwd=cwd)
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
        return False
    return thinking_display_listed(f"{res.stdout or ''}\n{res.stderr or ''}")


def _cached_probe(key) -> Optional[bool]:
    hit = _thinking_probe.get(key)
    if hit is None or (hit[1] is not None and time.monotonic() >= hit[1]):
        return None
    return hit[0]


def accepts_thinking_display(command: str) -> bool:
    """이 실행 파일이 `--thinking-display summarized` 를 받는가 — 실제로 띄우는 파일들이 바뀌지 않는 한 한 번 잰다(`_probe_key`). 대상을 못 보는 래퍼는
    `_THINKING_PROBE_UNSEEN_TTL` 마다 다시 잰다. 못 찾거나 못 띄우거나 시간이 넘으면 받지 않는다고 본다 — 플래그 없이 도는 종전 호출이다."""
    import shutil

    found = shutil.which(command)
    probed = _probe_key(found) if found else None
    if probed is None:
        return False
    key, seen = probed
    hit = _cached_probe(key)
    if hit is not None:
        return hit
    with _thinking_probe_guard:
        lock = _thinking_probe_locks.setdefault(key, threading.Lock())
    with lock:
        hit = _cached_probe(key)
        if hit is None:
            hit = _probe(found)
            _thinking_probe[key] = (hit, None if seen else time.monotonic() + _THINKING_PROBE_UNSEEN_TTL)
        return hit


# 도구 인자에서 "어디를 건드리는가"를 찾을 후보 키(2026-08-06 stream-json 실측).
# kimi 어댑터의 _TARGET_KEYS 와 같은 역할이지만 도구 이름·키가 달라 따로 둔다.
_TARGET_KEYS = ("file_path", "path", "notebook_path", "pattern", "command", "url",
                "query", "prompt")
# 파일을 **바꾸는** 도구 — 화면에서 읽기와 구분해 표시한다(tui.event_line 의 ✎ 대 ·)
_WRITE_TOOLS = frozenset({"edit", "write", "multiedit", "notebookedit", "applypatch", "artifact"})
# 바뀐 줄 수를 인자에서 셀 수 있는 도구(공식 도구 문서의 인자 — Edit 은 old_string · new_string, MultiEdit 은 그 목록, Write 는 파일 전체)
_LINE_COUNTERS = {"edit": progress.replaced, "multiedit": progress.replaced_each, "write": progress.written}
# `/compact` 가 돌았는데 결과 글이 빈 턴의 답(D533) — 실패가 아니다
COMPACTED_ANSWER = "Compacted the conversation."


def _settings_env(env: dict[str, str]) -> dict[str, str]:
    """그 호출의 설정 폴더에 든 `settings.json` 의 `env` — claude 는 이것을 자기 환경에 얹는다(상속 모드에서는 사람의 것). 없거나 못 읽으면 빈 dict."""
    folder = Path(env.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
    try:
        doc = json.loads((folder / "settings.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    given = doc.get("env") if isinstance(doc, dict) else None
    return {str(k): str(v) for k, v in given.items()} if isinstance(given, dict) else {}


#: 서버에 바로 붙지 못한 설정 폴더와 그 자리에서 다리를 쓸 때까지(D853). 회사의 관리 설정이나 작업 폴더의 설정이 켠 프록시는 우리가 미리 알 수 없다 —
#: claude 가 시작할 때 "failed" 라고 말하면 그 폴더의 다음 호출부터 다리로 붙인다
_UNREACHED: dict[str, float] = {}
_UNREACHED_S = 600.0


def _memory_declaration(bridge: dict[str, Any], handoff: Any, env: dict[str, str]) -> dict[str, Any]:
    """이 호출의 MCP 문서에 적을 기억 도구 — 서버에 바로 닿으면 그 주소(D853), 아니면 다리 프로세스. 열쇠는 적지 않는다(자리표시자). 그래서 문서가 호출마다 같고 여러 호출이
    나눠 쓰는 설정 폴더에 파일이 쌓이지 않는다."""
    from backend.memory.keys import ENV, HEADER

    if not (value := (bridge.get("env") or {}).get(ENV)):
        return bridge                       # 열쇠 없이는 서버가 받지 않는다 — 받은 선언 그대로 둔다
    key = handoff.add(ENV, value)
    url = memory_url(bridge, env) if _UNREACHED.get(env.get("CLAUDE_CONFIG_DIR", ""), 0.0) < time.monotonic() else None
    if url:
        return {"name": bridge["name"], "type": "http", "url": url, "headers": {HEADER: key}}
    return {**bridge, "env": {**bridge["env"], ENV: key}}


def _note_unreached(line: str, name: str, env: dict[str, str]) -> None:
    """시작 줄(`system/init` 의 `mcp_servers`)이 그 서버에 붙지 못했다고 하면 적어 둔다."""
    try:
        first = json.loads(line)
    except ValueError:
        return
    if isinstance(first, dict) and any(isinstance(s, dict) and s.get("name") == name and s.get("status") == "failed" for s in first.get("mcp_servers") or ()):
        _UNREACHED[env.get("CLAUDE_CONFIG_DIR", "")] = time.monotonic() + _UNREACHED_S


def _tool_free_result(res) -> AdapterResult:
    """도구가 없었음을 CLI가 밝힌 답 하나만 돌려준다. 실패 원문과 스트림은 버린다."""
    def failed(reason):
        return AdapterResult("", res.duration, ok=False, error=reason)

    def unique(pairs):
        obj = dict(pairs)
        return obj if len(obj) == len(pairs) else None

    if res.timed_out:
        return failed("timeout")
    init = tried = False
    result = None
    for line in res.stdout.split("\n"):
        if not line.strip():
            continue
        try:
            event = json.loads(line, object_pairs_hook=unique)
        except (ValueError, RecursionError):
            return failed("stream")
        if not isinstance(event, dict):
            return failed("stream")
        if event.get("type") == "system" and event.get("subtype") == "init":
            if event.get("tools") not in ([], ["StructuredOutput"]) or event.get("mcp_servers"):
                return failed("tools")
            init = True
        elif event.get("type") == "assistant":
            message = event.get("message")
            blocks = message.get("content") if isinstance(message, dict) else None
            tried |= any(isinstance(block, dict) and block.get("type") == "tool_use" and block.get("name") != "StructuredOutput"
                         for block in (blocks if isinstance(blocks, list) else ()))
        elif event.get("type") == "result":
            if result is not None:
                return failed("stream")
            result = event
    if result and result.get("subtype") == "error_max_structured_output_retries" and init:
        return AdapterResult("", res.duration)
    if res.returncode or result is None or result.get("is_error") or str(result.get("subtype")).startswith("error"):
        return failed("call")
    if not init:
        return failed("tools")
    text = (json.dumps(result["structured_output"]) if "structured_output" in result else result.get("result"))
    # 일반 계량과 달리 모델이 하나여도 이름이 필요하다.
    models = result.get("modelUsage")
    return AdapterResult(text if isinstance(text, str) else "", res.duration,
                         native={"models": models if isinstance(models, dict) else {}, "tried_tools": tried})


def _last_result_obj(stdout: str) -> Optional[dict[str, Any]]:
    """stream-json(NDJSON)에서 마지막 `{"type":"result"}` 객체. 없으면 None.

    뒤에서부터 훑는다 — 앞에서부터 전부 파싱하면 도구 결과에 실린 파일 전문까지 매 줄
    json.loads 를 태우게 된다(긴 런에서 수 MB).
    """
    for ln in reversed(stdout.splitlines()):
        ln = ln.strip()
        if not ln.startswith("{") or '"result"' not in ln:
            continue
        try:
            obj = json.loads(ln)
        except json.JSONDecodeError:
            continue
        if isinstance(obj, dict) and obj.get("type") == "result":
            return obj
    return None


def stream_events(line: str, *, audit: bool = False) -> list[dict[str, Any]]:
    """stream-json 한 줄 → 진행 조각들(블록 순서대로, D533). 표시할 게 없으면 빈 목록. `audit` 이 거짓이면 감사 칸을 뺀다.

    실측 형태(2026-08-06 · 2026-10-30, `claude -p --output-format stream-json --verbose`):
      {"type":"system","subtype":"init","slash_commands":["compact",…], …}   # 이번 세션의 `/` 명령 → `commands`
      {"type":"system","subtype":"status","status":"compacting", …}          # `/compact` 가 도는 중 → `status`
      {"type":"system","subtype":"compact_boundary","compact_metadata":{"pre_tokens":…}}  # 압축이 끝났다 → `status`
      {"type":"system","subtype":"task_notification","tool_use_id":…,"status":"completed",…}  # 뒤에서 돌던 것이 끝났다 → 띄운 호출의 `result`
      {"type":"assistant","message":{"content":[{"type":"thinking"|"text"|"tool_use", …}, …]}}
      {"type":"user","message":{"content":[{"type":"tool_result","tool_use_id":…,"content":…,"is_error":…}]}}
      {"type":"result","result":"…","usage":{…}}                        # 최종 답(_parse 담당)

    `/context` 같은 로컬 명령의 답은 `message.model` 이 `<synthetic>` 인 assistant 글로 온다 — 보통 글과 같이 `say` 다.
    훅 줄(`hook_started` · `hook_response`)과 실패한 압축의 상태 줄은 내지 않는다(실패 사유는 뒤따르는 글이 싣는다).
    """
    try:
        obj = json.loads(line)
    except (json.JSONDecodeError, TypeError):
        return []
    if not isinstance(obj, dict):
        return []
    if obj.get("type") == "system":
        events = _system_events(obj)
    else:
        events = progress.messages_events(obj, source="claude", target_keys=_TARGET_KEYS, write_tools=_WRITE_TOOLS,
                                          counters=_LINE_COUNTERS)
    return [strip_audit_fields(event, audit=audit) for event in events]


def _system_events(obj: dict[str, Any]) -> list[dict[str, Any]]:
    subtype = obj.get("subtype")
    if subtype == "init" and isinstance(obj.get("slash_commands"), list):
        return [{"kind": "commands", "commands": obj["slash_commands"]}]
    if subtype == "status" and obj.get("status") == "compacting":
        return [{"kind": "status", "text": "Compacting the conversation…"}]
    if subtype == "compact_boundary":
        meta = obj.get("compact_metadata") if isinstance(obj.get("compact_metadata"), dict) else {}
        before = _int(meta.get("pre_tokens"))
        return [{"kind": "status", "text": "Compacted the conversation" + (f" · {before:,} tokens before" if before else "")}]
    if subtype == "task_notification" and isinstance(obj.get("tool_use_id"), str):
        return [progress.result(obj["tool_use_id"], ok=obj.get("status") == "completed", output=str(obj.get("summary") or ""))]
    return []


class ClaudeStreamProgress:
    """Reconcile native partial blocks with their later assistant snapshots.

    Native message/block identities keep streamed text and the full message in
    the same displayed row. Signatures and redacted-thinking payloads never
    become display content. Old message-only CLIs keep the original parser.
    """

    def __init__(self, values=()):
        self._values = tuple(values)
        self._current: dict[str, str] = {}
        self._messages: set[tuple[str, str]] = set()
        self._blocks: dict[tuple[str, str, int], dict] = {}
        self._snapshots: set[tuple[str, str, str]] = set()

    @staticmethod
    def _parent(obj):
        value = obj.get("parent_tool_use_id")
        return value if isinstance(value, str) and len(value) <= 256 else ""

    def _block(self, parent, message_id, index, block):
        kind = block.get("type")
        if kind not in {"thinking", "redacted_thinking", "text", "tool_use"}:
            return None
        ident = hashlib.sha256((parent + "\n" + message_id).encode()).hexdigest()[:32]
        state = {"kind": kind, "id": f"claude:{ident}:{index}", "text": "", "done": False, "snapshot": False,
                 "redactor": ProgressRedactor(self._values), "last": None}
        if kind == "tool_use":
            state.update(tool=block.get("name"), call_id=block.get("id"))
        self._blocks[parent, message_id, index] = state
        return state

    def _snapshot_block(self, parent, message_id, index, block, *, whole_message):
        kind = block.get("type")
        candidates = [(key[2], state) for key, state in self._blocks.items()
                      if key[:2] == (parent, message_id) and state["kind"] == kind]
        state = None
        if kind == "tool_use":
            state = next((s for _, s in candidates if s.get("call_id") == block.get("id")), None)
        elif whole_message:
            state = next((s for at, s in candidates if at == index), None)
        if state is None:
            state = next((s for _, s in sorted(candidates) if not s["snapshot"]), None)
        if state is None and candidates and kind != "tool_use":
            state = max(candidates, key=lambda pair: pair[0])[1]
        if state is None:
            if (parent, message_id, index) in self._blocks:
                index = max(key[2] for key in self._blocks if key[:2] == (parent, message_id)) + 1
            state = self._block(parent, message_id, index, block)
        if state is not None:
            state["snapshot"] = True
        return state

    @staticmethod
    def _bounded(text):
        return text if len(text) <= progress.THOUGHT_CHARS else text[:progress.THOUGHT_CHARS - 1] + "…"

    def _text(self, state, piece="", *, done=False, snapshot=None):
        if state["done"] and not done:
            return []
        if snapshot is None:
            safe = state["redactor"].feed(piece, complete=done)
            value = state["text"] + safe
        else:
            value = ProgressRedactor(self._values).snapshot(snapshot, complete=True)
        state["text"] = value if state["kind"] == "text" else self._bounded(value)
        text = state["text"]
        if done:
            state["done"] = True
            if state["kind"] == "text":
                text = (progress.say(text) or {"text": ""})["text"]
            else:
                text = (progress.think(text) or {"text": ""})["text"]
        previous = state["last"]
        if previous == (text, done):
            return []
        append = previous is None or text.startswith(previous[0])
        piece = text[len(previous[0]):] if previous is not None and append else text
        state["last"] = (text, done)
        event = {"kind": "say" if state["kind"] == "text" else "think", "text": piece,
                 "block_id": state["id"], "text_mode": "append" if append else "replace", "block_done": done}
        return [event]

    def feed(self, line: str, *, audit=False):
        """한 줄 → 조각들. 하위 에이전트가 낸 줄이면 그것을 띄운 호출의 id(`parent_id`)를 조각마다 단다 — 화면이 누구의 일인지 가른다(D765)."""
        try:
            obj = json.loads(line)
        except (ValueError, TypeError):
            return []
        if not isinstance(obj, dict):
            return []
        parent = self._parent(obj)
        events = self._feed(line, obj, parent, audit)
        return [{**event, "parent_id": parent} for event in events] if parent else events

    def _feed(self, line, obj, parent, audit):
        if obj.get("type") == "result":
            return [event for state in self._blocks.values() if not state["done"] and state["kind"] != "tool_use"
                    for event in self._text(state, done=True)]
        if obj.get("type") == "stream_event":
            event = obj.get("event")
            if not isinstance(event, dict):
                return []
            kind = event.get("type")
            if kind == "message_start":
                message = event.get("message")
                ident = message.get("id") if isinstance(message, dict) else None
                self._current.pop(parent, None)
                if isinstance(ident, str) and ident and len(ident) <= 256:
                    self._current[parent] = ident
                    self._messages.add((parent, ident))
                return []
            message_id = self._current.get(parent)
            index = event.get("index")
            if not message_id or type(index) is not int or not 0 <= index <= 4096:
                return []
            state = self._blocks.get((parent, message_id, index))
            if kind == "content_block_start":
                if state is not None:
                    return []
                block = event.get("content_block")
                if not isinstance(block, dict):
                    return []
                if state is None:
                    state = self._block(parent, message_id, index, block)
                if state is None:
                    return []
                if state["kind"] == "tool_use":
                    if not isinstance(state["tool"], str) or not isinstance(state["call_id"], str):
                        return []
                    return [{"kind": "write" if state["tool"].lower() in _WRITE_TOOLS else "tool",
                             "tool": state["tool"], "call_id": state["call_id"], "tool_status": "pending", "_display_only": True}]
                value = block.get("text" if state["kind"] == "text" else "thinking", "")
                return self._text(state, value if isinstance(value, str) else "")
            if state is None or state["kind"] == "tool_use":
                return []
            if kind == "content_block_delta":
                if state["kind"] == "redacted_thinking":
                    return []
                delta = event.get("delta")
                if not isinstance(delta, dict):
                    return []
                field = "text" if state["kind"] == "text" else "thinking"
                if delta.get("type") != field + "_delta" or not isinstance(delta.get(field), str):
                    return []
                return self._text(state, delta[field])
            if kind == "content_block_stop":
                return self._text(state, done=True)
            return []
        if obj.get("type") == "assistant":
            message = obj.get("message")
            message_id = message.get("id") if isinstance(message, dict) else None
            blocks = message.get("content") if isinstance(message, dict) else None
            if isinstance(message_id, str) and (parent, message_id) in self._messages and isinstance(blocks, list):
                uuid = obj.get("uuid")
                if isinstance(uuid, str) and uuid:
                    snapshot_key = (parent, message_id, uuid)
                    if snapshot_key in self._snapshots:
                        return []
                    self._snapshots.add(snapshot_key)
                events = []
                for index, block in enumerate(blocks):
                    if not isinstance(block, dict):
                        continue
                    state = self._snapshot_block(parent, message_id, index, block, whole_message=len(blocks) > 1)
                    if state is None:
                        continue
                    if state["kind"] == "tool_use":
                        if state["done"]:
                            continue
                        state["done"] = True
                        one = {**obj, "message": {**message, "content": [block]}}
                        events.extend({**e, "tool_status": "running"} for e in stream_events(json.dumps(one), audit=audit))
                    else:
                        value = block.get("text" if state["kind"] == "text" else "thinking", "")
                        events.extend(self._text(state, done=True, snapshot=value if isinstance(value, str) else ""))
                return events
        return stream_events(line, audit=audit)


def _compacted(stdout: str) -> bool:
    """스트림에 압축 경계 줄(`system/compact_boundary`)이 있었나 — 압축이 실제로 돌았을 때만 온다(공식 문서)."""
    for ln in stdout.splitlines():
        if '"compact_boundary"' not in ln:
            continue
        try:
            obj = json.loads(ln)
        except json.JSONDecodeError:
            continue
        if isinstance(obj, dict) and obj.get("type") == "system" and obj.get("subtype") == "compact_boundary":
            return True
    return False


class _NoMcpSecrets:
    """MCP 처리 코드가 없는 설치의 토큰 넘기기 — 넘길 MCP 토큰이 없으니 자식 env 에 더할 것도, 출력에서 가릴 것도 없다."""

    def child_env(self) -> dict:
        return {}

    def redact(self, text):
        return text


_NO_MCP_SECRETS = _NoMcpSecrets()


class ApprovalHookTripwire:
    """훅의 사후 감시. 사건에 호출 id가 없어 도구 이름별 건수만 비교한다."""

    def __init__(self):
        self.responses = Counter()
        self.results = Counter()
        self.tools: dict[str, str] = {}
        self.seen_results: set[str] = set()

    def feed(self, line: str) -> None:
        try:
            obj = json.loads(line)
        except ValueError:
            return
        if not isinstance(obj, dict):
            return
        if obj.get("type") == "system" and obj.get("subtype") == "hook_response":
            name = str(obj.get("hook_name") or "")
            if name.startswith("PreToolUse:"):
                self.responses[name.removeprefix("PreToolUse:")] += 1
        content = (obj.get("message") or {}).get("content", [])
        blocks = content if isinstance(content, list) else []
        if obj.get("type") in {"tool_use", "tool_result"}:
            blocks = [obj]
        for block in blocks:
            if not isinstance(block, dict):
                continue
            if block.get("type") == "tool_use" and block.get("id"):
                self.tools[block["id"]] = str(block.get("name") or "")
            elif block.get("type") == "tool_result":
                ident = block.get("tool_use_id")
                if ident in self.seen_results:
                    continue
                name = self.tools.get(ident)
                if not name:
                    raise CLIStreamAbort("approval_hook_missing")
                self.seen_results.add(ident)
                self.results[name] += 1
                if self.results[name] > self.responses[name]:
                    raise CLIStreamAbort("approval_hook_missing")


class ClaudeCLIAdapter(Adapter):
    # manifest `engine.resume`(M1 프로브 실측)를 argv 에 **실제로** 적용한다는 선언. 세션 층은 이것이
    # 있어야 재개 가능으로 내건다 — 토큰을 받기만 하고 버리는 어댑터가 재개를 광고하면 루프 노드가
    # 조용히 기억을 잃는다(검토 루프 2 #1).
    supports_manifest_resume = True
    # `--resume <id> --model <새 모델>` 은 같은 세션을 새 모델로 잇는다(D535) — 2026-10-30 실측(2.1.312): 세션 id 그대로, 트랜스크립트의 assistant
    # `message.model` 이 턴마다 haiku → sonnet 이고 둘째 턴이 첫 턴의 답을 되풀이했다
    resume_switches_model = True
    # 능력 선언(A-13) — 프롬프트는 stdin, 노드 `mcp` 는 `--mcp-config` 로 소비, 권한 세 단 모두 벤더 플래그
    prompt_channel = "stdin"
    consumes_mcp = True
    bundle_mcp_transports = ("stdio", "http")
    enforces_permission = "enforced"
    # 네트워크(D403) — 읽기 전용에서는 웹 도구 둘이 허락·제거로 갈리고 셸이 없다(plan 은 셸 승인이 거절되고, 조사 모드는 도구 목록에 셸이 없다).
    # edits·full 에서 차단은 웹 도구만 뺀다 — full 의 셸 명령(curl)은 못 막는다.
    network_levels = {"read": {"allow": "enforced", "deny": "enforced"},
                      "write": {"allow": "enforced", "deny": "partial"}}
    fanout_controls = ("off", "max_concurrent", "max_depth")
    # `/` 명령을 글 그대로(D533) — 상속 모드에는 `--disable-slash-commands` 가 없고, stdin 은 프롬프트 그대로이며, 정체성(`system_prompt`)은
    # 상속 노드에 없고 역할 파일(`--append-system-prompt-file`)은 역할이 있을 때만이라 raw 노드의 메시지 맨 앞은 사용자의 글이다
    passes_slash_commands = True

    def __init__(self, model_entry: dict[str, Any]):
        super().__init__(model_entry)
        self.command = model_entry.get("command", "claude")
        self.cli_model = model_entry.get("cli_model")  # 특정 모델명(옵션); 없으면 CLI 기본

    @classmethod
    def switches_model_on_resume(cls, model_entry: dict[str, Any]) -> bool:
        """실측은 Anthropic 모델이었다 — 다른 벤더의 끝점으로 향한 행(D487)은 그 끝점이 앞 모델의 생각 블록을 받는지 재지 않았다(D535)."""
        return cls.resume_switches_model and endpoint_of(model_entry) is None

    # ── 비-네이티브 끝점(Claude Code → 다른 벤더의 Anthropic 형식 API) ─────────────────────────────
    @staticmethod
    def _endpoint_problem(endpoint: dict[str, Any]) -> Optional[str]:
        """끝점 키가 환경에 없으면 호출 전에 거절하는 사유(영어, 화면에 뜬다). 없으면 None.

        키 없이 띄우면 claude 가 로그인을 물어 멈추거나 다른 자격을 찾는다 — 구독 로그인이 이 호출에 실리는 일이 없어야 한다."""
        name = endpoint.get("api_key_env")
        if name and not nabla_env.api_key(name):
            return (f"No API key: {name} is not set. Add it to your .env or in Settings › API keys — "
                    f"this model is billed per token by {endpoint.get('label') or 'its endpoint'}")
        return None

    def _context_of(self, model: Optional[str]) -> Optional[int]:
        combos = (self.model_entry.get("catalog") or {}).get("combos")
        row = combos.get(model) if isinstance(combos, dict) and model else None
        value = row.get("context") if isinstance(row, dict) else None
        return value if isinstance(value, int) and not isinstance(value, bool) else None

    def _model_arg(self, endpoint: Optional[dict[str, Any]], model: str) -> str:
        """`--model` 값 — 끝점 모델은 컨텍스트가 1M 이상이면 `[1m]` 접미(클라이언트가 200K 에서 압축하지 않게). 구독 모델은 그대로."""
        if endpoint is None:
            return model
        ctx = self._context_of(model)
        return f"{model}[1m]" if ctx is not None and ctx >= _LONG_CONTEXT and not model.endswith("[1m]") else model

    def _endpoint_env(self, endpoint: dict[str, Any], model: Optional[str], effort: Any) -> dict[str, str]:
        """끝점으로 향하는 환경 — 주소 · 키(이름이 가리키는 환경변수의 값을 **이 호출의 자식에게만**) · 보조 모델 이름.

        키는 `clean_env` 가 이미 벗긴 Nabla 의 이름이 아니라 끝점이 선언한 변수 하나이고, 값은 이 끝점의 주소로만 나간다. 구독의 로그인 ·
        토큰은 어디에도 들어오지 않는다(설정 폴더는 비어 있다)."""
        out: dict[str, str] = {"ANTHROPIC_BASE_URL": str(endpoint["base_url"])}
        key = nabla_env.api_key(endpoint.get("api_key_env"))
        out["ANTHROPIC_AUTH_TOKEN"] = key or _KEYLESS_TOKEN
        if model:
            main = self._model_arg(endpoint, model)
            out.update({"ANTHROPIC_DEFAULT_OPUS_MODEL": main, "ANTHROPIC_DEFAULT_SONNET_MODEL": main,
                        "ANTHROPIC_DEFAULT_HAIKU_MODEL": model, "CLAUDE_CODE_SUBAGENT_MODEL": model})
        if effort:
            out["CLAUDE_CODE_EFFORT_LEVEL"] = str(effort)       # 끝점 통합 문서가 쓰는 길 — 설정 폴더가 우리 것이라 사용자 설정을 이길 일은 없다
        return out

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
        endpoint = endpoint_of(self.model_entry)
        no_tools = node_spec.get("_no_tools") is True
        if no_tools:
            # 러너 전용 일회 호출이다. 선언, 세션, 훅, 네트워크 허용 등 다른 노드의 설정을 받지 않는다.
            if (permission != "plan" or endpoint is not None or harness_mode_of(node_spec) == INHERIT
                    or context_md or resume_token or on_progress or native_schema(node_spec) is None):
                return AdapterResult("", 0, ok=False, error="tools")
            node_spec = {key: node_spec.get(key) for key in ("model", "effort", "output_schema", "output_contract")}
            node_spec["dynamic_workflow"] = "off"
        # 끝점 행은 `inherit` 를 받지 않는다 - 상속은 "이 기계의 하네스 그대로(자기 로그인 · 설정)" 인데 이 호출은 구독 로그인이 없고, 키를 든 채 남의 주소로 나가므로
        # 작업 폴더의 `.claude/settings.json`(env 로 주소를 덮거나 apiKeyHelper 를 더할 수 있다)과 개인 메모리는 격리 모드의 차단 플래그가 막는다
        inherit = harness_mode_of(node_spec) == INHERIT and endpoint is None
        # 작업 폴더의 설정이 스스로 시작하는 것(D890). 사람이 믿지 않은 프로젝트에서는 그 설정을 빼고, 거기서 막아 둔 것만 옮긴다. 격리 모드는 본디 읽지 않는다
        left_out, refusals = None, {}
        if inherit:
            try:
                left_out = await asyncio.to_thread(folder_trust.left_out, workspace_dir, "claude")
                refusals = await asyncio.to_thread(_limits_for, self.command, workspace_dir) if left_out else {}
            except folder_trust.FolderTrustError as exc:
                return AdapterResult(text="", duration=0.0, ok=False, error=exc.detail)
        # 조사 모드(D400) · 네트워크(D402) — 러너가 이 호출의 노드 사본에 싣은 표지. 조사 모드는 어댑터에 plan 으로 내려오고 표지가 붙는다.
        network = network_of(node_spec)
        # Del 턴(플랫폼 가상 서버가 붙은 호출)도 조사 모드의 모양으로 돈다. 네이티브 plan 은 `--allowedTools` 가 있어도 MCP 호출을 거부하므로(D561 실측)
        # 쓰기 · 셸은 도구 목록에서 빼고, 플랫폼 서버만 아래에서 허락한다. 저장 도구는 서버가 승인 상태를 다시 잰다.
        platform_turn = permission == "plan" and _has_platform_tools(node_spec)
        research = permission == "plan" and (research_of(node_spec) or platform_turn)
        from backend.accounts import store as accounts
        # 비-네이티브 끝점이면 구독 계정은 고르지 않는다 — 이 호출은 구독 로그인을 쓰지도, 그 폴더를 가리키지도 않는다
        selected = accounts.selected(node_spec, "claude") if endpoint is None else None
        if selected is not None and not selected.is_dir():
            return AdapterResult(text="", duration=0.0, ok=False, error=accounts.MISSING_FOLDER)
        if endpoint is not None:
            problem = self._endpoint_problem(endpoint)
            if problem:
                return AdapterResult(text="", duration=0.0, ok=False, error=problem)
            # 설정 폴더는 사용자 소유의 이 끝점 전용 폴더다(`model_catalog.config_dir_for`). 구독의 `.credentials.json` · `.claude.json` 을 복사하지 않는다.
            base = config_dir_for(self.model_entry)
            env = clean_env()
            for name in [n for n in env if n.upper().startswith(_ENDPOINT_STRIPPED_PREFIXES)]:
                env.pop(name, None)
            cfg = await asyncio.to_thread(endpoint_claude_config, base, instance=home_name(node_spec, context_md), context_md=context_md)
            env = await asyncio.to_thread(isolation_env, "claude", home=cfg, env=env)
        elif inherit:
            # D111 — 데스크탑 에이전트는 자기 하네스 그대로: 격리 설정 dir 도 HOME 치환도 없다.
            # 역할(context_md)은 아래에서 `--append-system-prompt-file` 로 그 호출에만 실린다.
            cfg = None
            env = clean_env()  # Nabla 의 .env 키는 상속 모드에서도 안 준다 — 에이전트는 자기 자격증명을 쓴다
            if selected is not None:
                env["CLAUDE_CONFIG_DIR"] = str(selected)
        else:
            # context_md(노드 role)가 있으면 노드별 격리 설정 dir 의 CLAUDE.md 로 네이티브 주입
            cfg = await asyncio.to_thread(isolated_claude_config,
                **({"real": selected} if selected is not None else {}),
                instance=accounts.isolated_instance({"id": home_name(node_spec, context_md)}, selected)
                if selected is not None or context_md or node_spec.get("_approval_hook") is not None else None,
                context_md=context_md,
            )
            env = await asyncio.to_thread(isolation_env, "claude", home=cfg, env=clean_env())
        # 빠른 모드는 요금제가 아니라 usage credits 로 과금된다(공식 fast-mode 문서). 비용 문은 이 호출을 구독으로 세므로, 사람이 자기 터미널에서 켜 둔 값을 물려받지 않는다.
        env["CLAUDE_CODE_DISABLE_FAST_MODE"] = "1"

        # on_progress 가 있으면 stream-json 으로 돌려 **도는 동안**의 생각·도구·편집을
        # 흘려보낸다. 없으면 기존 단일 json 경로 그대로 — 스트리밍을 켤 이유가 없는 자리
        # (증류·ingest 등 표시 대상이 아닌 호출)에서 파싱만 복잡해지는 걸 막는다.
        # ⚠️ `-p` + stream-json 은 `--verbose` 가 필수다(없으면 CLI 가 거부한다).
        approval_hook = node_spec.get("_approval_hook")
        streaming = no_tools or on_progress is not None or approval_hook is not None
        args = [
            self.command, "-p",
            *(["--output-format", "stream-json", "--verbose"] if streaming
              else ["--output-format", "json"]),
            # 실행 권한(D80) — plan=읽기전용 · edits=편집만 · full=헤드리스 우회(기본). 조사 모드는 plan 모드가 아니라 도구 허용 목록이다(아래)
            *(_RESEARCH_PERM_ARGS if research else _PERM_ARGS[permission]),
        ]
        if streaming and not no_tools and endpoint is None and await asyncio.to_thread(accepts_thinking_display, self.command):
            # 생각 요약(D646) — 스트림으로 읽는 호출만 생각 글을 Trace 에 싣는다. 다른 벤더의 끝점(D487)은 그 요청 칸을 받는지 재지 않았다
            args += ["--thinking-display", THINKING_DISPLAY]
        if no_tools:
            args += ["--tools", ""]
        elif research:
            # 읽기 전용을 도구 목록으로 건다(`_RESEARCH_PERM_ARGS` 주석). 웹 도구는 네트워크 요청이 허용일 때만 든다 — 조사 모드의 기본은 차단이다(D402)
            args += ["--tools", ",".join((*_RESEARCH_TOOLS, *(_WEB_TOOLS if network else ())))]
        if not inherit:
            args += isolation_args("claude")
        if left_out:
            # 사람의 설정만 읽는다. 작업 폴더를 "더한 폴더" 로도 주고 이 스위치를 켜면 CLAUDE.md 는 그대로 읽는다(2.1.355 실측)
            args += ["--setting-sources", "user", "--add-dir", str(workspace_dir)]
            env["CLAUDE_CODE_ADDITIONAL_DIRECTORIES_CLAUDE_MD"] = "1"
        if approval_hook is not None:
            args += ["--include-hook-events"]
            env["NABLA_APPROVAL_KEY"] = approval_hook["key"]
            env["NABLA_API_BASE"] = approval_hook["api_base"]
        # MCP(D63) — claude CLI 는 자기가 이미 MCP 호스트라, 여기서 할 일은 루프가 아니라
        # 선언 주입이다. ⚠️ 위의 --strict-mcp-config 를 **지우지 않는다**: 그건 차단 장치가
        # 아니라 "내가 넘긴 것만 쓰고 나머지 MCP 설정은 전부 무시" 레버다. 지우면 개인
        # ~/.claude.json 의 서버들이 --dangerously-skip-permissions 로 도는 노드에 붙는다.
        # 지금까지는 --mcp-config 없이 strict 라 결과가 'MCP 0개'였을 뿐이다.
        # 상속 모드에는 격리 dir 이 없다 — 노드가 고른 MCP 선언은 run 폴더(artifacts)에 쓴다. `--strict-mcp-config`
        # 가 없으므로 사용자의 자기 MCP 서버에 **더해진다**(D111 — 자기 하네스 그대로).
        memory_mcp = node_spec.get("_memory_mcp")
        app_mcp = node_spec.get("_app_mcp")
        model_mcp = node_spec.get("_model_mcp")          # 로컬 모델 도구(`mcp/model_bridge.py`) - 비밀 없는 선언이다
        # MCP 처리 코드(backend/mcp)가 없는 설치(공개판, 2026-11-14 결정)는 MCP 선언을 쓰지 않는다 — 위의 --strict-mcp-config 가 그대로라 MCP 0개로 돈다
        handoff = _NO_MCP_SECRETS
        memory = None
        # 이 호출의 설정 파일 자리 - MCP 선언과 승인 훅 설정(아래)이 같이 쓴다. MCP 가 없는 설치에서도 승인 훅은 이 자리가 있어야 한다(D663 - 전에는 그 길이
        # 이름 없는 `mcp_dir` 로 넘어졌다). 폴더는 쓸 때 만든다
        mcp_dir = cfg if cfg is not None else Path(artifacts_dir or workspace_dir)
        if not no_tools and optional_modules.present("backend.mcp.registry"):
            from backend.mcp import registry

            mcp_dir.mkdir(parents=True, exist_ok=True)
            from backend.repository_runtime import selection_for

            selection, bundle_servers = await asyncio.to_thread(selection_for, node_spec, permission=permission)
            # MCP 토큰은 파일에 쓰지 않는다 — 파일에는 `${NABLA_MCP_SECRET_<이름>}` 자리표시자만 쓰고 값은 이 호출의 자식 env(사본)에만 싣는다. Claude Code
            # 가 그 자리표시자를 자기 환경에서 풀어 서버에 넘긴다(`mcp.registry.SecretHandoff`). 이 프로세스의 `os.environ` 은 바꾸지 않는다.
            handoff = registry.SecretHandoff()
            try:
                # 노드의 기억 도구(D175) — 러너가 이 호출의 노드 사본에만 싣는다. 열쇠도 위와 같은 길로 간다
                # 앱 다리(agent-apps-gallery PRD §5.2) - 비밀 없는 선언이다(토큰은 다리 프로세스가 키링에서 읽는다). 사람의 전역 설정은 쓰지 않고 이 호출의 문서에만 얹는다
                memory = _memory_declaration(memory_mcp, handoff, {**env, **await asyncio.to_thread(_settings_env, env)}) if memory_mcp else None
                extra = [spec for spec in (memory, app_mcp, model_mcp) if spec]
                mcp_options = {**({"extra": extra} if extra else {}),
                               **({"extra_servers": bundle_servers} if bundle_servers else {})}
                mcp_cfg = await asyncio.to_thread(registry.write_cli_mcp_config, mcp_dir, selection, handoff=handoff, **mcp_options)
            except ValueError as exc:
                # 키링을 읽지 못했거나(`SecretUnavailable`) 선언이 Nabla 의 변수를 끌어 쓴다 — 토큰 없이 · 새는 채로 띄우지 않는다(문장에 값이 없다)
                return AdapterResult(text="", duration=0.0, ok=False, error=f"mcp: {exc}")
            if mcp_cfg is not None:
                args += ["--mcp-config", str(mcp_cfg)]
                env.update(handoff.child_env())
        allowed_tools: list[str] = []
        disallowed_tools: list[str] = []
        if network is not None:
            if network:
                # `-p` 에는 물을 사람이 없다 — plan·edits·조사 모드의 웹 도구는 이름을 허락해야 돈다. full 은 이미 돈다
                if permission != "full":
                    allowed_tools += _WEB_TOOLS
            elif not research:
                # 막는다 — 목록에서 뺀다(조사 모드는 위의 `--tools` 목록에 애초에 없다). full 의 셸 명령은 못 막는다(partial, D403)
                disallowed_tools += _WEB_TOOLS
        if memory_mcp and permission != "full":
            # `-p` 에는 물을 사람이 없다 — 우회(full)가 아니면 MCP 도구는 허락 규칙이 있어야 돈다. 기억 도구만 허락한다 — plan 노드의
            # 읽기 전용 다리면 찾기 · 읽기 둘만(쓰기 · 잊기는 서버도 거절한다, 2026-10-13 결정)
            from backend.memory.keys import bridge_access, tools_for

            allowed_tools += [f"mcp__{memory_mcp['name']}__{tool}" for tool in tools_for(bridge_access(memory_mcp))]
        if (app_mcp or model_mcp) and permission != "full":
            # 앱 도구의 이름은 호출 때 정해지므로 서버 단위로 허락한다. 읽기 전용 호출에는 다리가 읽기 도구만 내놓는다 - 경계는 다리다(PRD §5.3)
            from backend.mcp.app_server import tool_rules

            for spec in filter(None, (app_mcp, model_mcp)):
                allowed_tools += tool_rules(spec)
        if platform_turn:
            from backend.mcp.app_server import tool_rules

            allowed_tools += tool_rules({"name": inproc_ids.SERVER_ID})
        # Nabla 정체성 등 system 지시 — CLI 기본 시스템 프롬프트에 덧붙임(사용자 발화는 verbatim 유지).
        # 상속 노드에는 러너가 None 을 준다(identity_for — 자기 인격이 있는 비서를 덮지 않는다).
        if system_prompt:
            args += ["--append-system-prompt", system_prompt]
        if inherit and context_md:
            # 역할은 호출 한 번에만 실린다 — run 폴더의 파일을 `--append-system-prompt-file` 로.
            # 실홈 `~/.claude` 에는 아무것도 쓰지 않는다(D111).
            role_path = Path(artifacts_dir or workspace_dir) / "nabla-role.md"
            role_path.parent.mkdir(parents=True, exist_ok=True)
            role_path.write_text(context_md, encoding="utf-8")
            args += ["--append-system-prompt-file", str(role_path)]
        # 노드별 submodel 이 registry 기본(cli_model)보다 우선. 상속 모드는 **비우면 자기 설정** —
        # 노드가 안 정하면 `--model` 자체를 안 보낸다(D111).
        submodel = (node_spec.get("model") or {}).get("submodel") or (None if inherit else self.cli_model)
        if endpoint is not None:
            env.update(self._endpoint_env(endpoint, submodel, node_spec.get("effort")))
        if submodel:
            args += ["--model", self._model_arg(endpoint, submodel)]
        # 노드별 추론 강도(effort) — claude CLI 네이티브 플래그
        effort = node_spec.get("effort")
        picked_by_adapter = False          # 워크플로 정의가 정한 강도(requires_effort)는 노드가 고른 값이 아니라 카탈로그 목록으로 재지 않는다
        # 호출 한 번에만 얹는 설정 — `--settings` 는 한 번만 보낸다(키를 한 JSON 에 모은다).
        settings: dict[str, Any] = {}
        if permission == "plan" and not research:
            # plan 의 천장(D130). plan 모드는 편집 도구를 막지만 **셸 명령은 auto 분류기가 심사해 통과시킬 수 있다**
            # (`useAutoModeDuringPlan`, 기본 켜짐 — 공식 permission-modes 문서). 읽기 전용으로 시킨 노드가 셸로 파일을
            # 쓰는 길이라 끈다. 끄면 plan 의 셸 명령은 승인을 묻고, `-p` 에는 물을 사람이 없어 거부된다.
            settings["useAutoModeDuringPlan"] = False
        if no_tools:
            settings["disableAllHooks"] = True
        # 동적 워크플로(ultracode) = effort 축의 특별값. 설정 키로 켠다(2026-08-03 실측 — `--effort ultracode` 도
        # v2.1.203 부터 받지만 격리 플래그와 함께 확인된 길은 이쪽이다). 정의 자체가 "xhigh + 상시 워크플로
        # 오케스트레이션"이라 실제 강도는 requires_effort(=xhigh)로 함께 보낸다.
        declared = dynamic_workflow(self.model_entry) or {}
        fanout = native_fanout(self.model_entry, node_spec)
        if fanout == "on":
            settings["ultracode"] = True
            effort, picked_by_adapter = declared.get("requires_effort") or "xhigh", True
            if permission == "edits":
                # `-p` 에서 워크플로 호출은 권한 평가를 거친다(공식 workflows 문서) — 우회(full)가 아니면 물을 사람이 없어
                # 거부된다. 켜라고 한 노드가 조용히 못 켜는 자리라 그 도구만 허용한다. plan 에서는 허용하지 않는다.
                allowed_tools.append("Workflow")
        elif fanout == "off":
            # 자식을 못 띄우게 한다(D130). 2026-09-28 실측(2.1.283, 스트림 init 의 tools): 기본 27개에 `Task`·`Workflow` 가
            # 있고 아래 둘을 주면 둘 다 빠진다 — 규칙 이름은 `Agent` 이고 도구 목록의 이름은 `Task` 다.
            disallowed_tools += ["Agent", "Workflow"]
            env["CLAUDE_CODE_DISABLE_WORKFLOWS"] = "1"
            if effort and effort == declared.get("effort"):
                # 강도 칸에 워크플로 이름(ultracode)이 남아 있으면 그 이름이 곧 켜는 스위치다(v2.1.203+) — 강도만 남긴다
                effort, picked_by_adapter = declared.get("requires_effort") or "xhigh", True
        if fanout != "off":
            # 상한은 env 다(공식 env-vars 문서). 워크플로의 동시 실행과 서브에이전트의 동시 실행은 상한이 따로라 둘 다 건다.
            limits = fanout_limits(node_spec)
            if "max_concurrent" in limits:
                env["CLAUDE_CODE_MAX_CONCURRENT_SUBAGENTS"] = str(limits["max_concurrent"])
                env["CLAUDE_CODE_WORKFLOW_MAX_CONCURRENT_AGENTS"] = str(min(limits["max_concurrent"], 256))
            if "max_depth" in limits:
                env["CLAUDE_CODE_MAX_SUBAGENT_SPAWN_DEPTH"] = str(limits["max_depth"])
        if allowed_tools:
            args += ["--allowedTools", ",".join(dict.fromkeys(allowed_tools))]
        if disallowed_tools:
            # 자식 에이전트(`Agent`·`Workflow` — 팬아웃 끔, D130)와 웹 도구(네트워크 차단, D402)를 한 플래그로 보낸다
            args += ["--disallowedTools", ",".join(dict.fromkeys(disallowed_tools))]
        if effort and inherit and (
                picked_by_adapter or str(effort) in allowed_efforts(self.model_entry, submodel, harness_mode=INHERIT)):
            # `CLAUDE_CODE_EFFORT_LEVEL` 이 있으면 그 값이 `--effort` 를 이긴다(2026-09-29 실측, claude 2.1.284 · claude-sonnet-5, 한
            # 낱말 답). 부모 셸이 물려준 값은 두 모드 모두 `clean_env` 가 지운다. 격리 모드는 그것으로 끝이다 — 격리 설정 폴더에는 env
            # 블록이 없어 플래그가 정한다(벗기고 `--effort low` 만: transcript 의 강도 low, 출력 7 토큰). 상속 모드는 사용자 자신의
            # settings.json `env` 블록이 자식 안에서 그 변수를 다시 넣는다(벗기고 `--effort low` 만: max, 출력 5,201 토큰 — 이 기계의
            # 그 블록이 max 다). 그래서 노드의 값을 이 호출의 `--settings` env 로 실어 그 파일을 이긴다(low, 출력 7 토큰). 격리 모드에
            # 싣지 않는 까닭: 이 env 는 그 프로세스의 자식 에이전트·워크플로 에이전트의 강도까지 누르고(CLI 의 강도 결정 순서가 env
            # 먼저다), 인라인 JSON 인자는 못 펴는 cmd shim 이 거부한다(`_winexec`). 노드가 강도를 정하지 않으면 얹지 않는다(D111).
            settings["env"] = {"CLAUDE_CODE_EFFORT_LEVEL": str(effort)}
        if approval_hook is not None:
            command = f'"{Path(sys.executable).resolve().as_posix()}" -I -B "{(Path(__file__).resolve().parents[2] / "approval_hook.py").as_posix()}"'
            settings.update(disableAllHooks=False, hooks={"PreToolUse": [{"matcher": "*", "hooks": [
                {"type": "command", "command": command, "timeout": approval_hook["timeout_sec"] + 30,
                 "onFailure": "block"}]}]})
        # 프로젝트의 설정을 뺀 호출은 바뀐 것도 읽지 않고, 격리한 호출은 본디 읽지 않는다
        settings = _joined(settings, refusals if left_out or not inherit else _HOLD)
        if settings and (inherit or approval_hook is not None):
            # 열쇠는 환경으로만 간다. 실홈에도 사람의 프로젝트에도 쓰지 않는다. 훅과 옮긴 규칙은 못 펴는 cmd shim 에 인자로 줄 수 없어 파일로 준다
            args += ["--settings", await asyncio.to_thread(_keep, settings, *((mcp_dir, "nabla-approval-") if approval_hook is not None else ()))]
        elif settings:
            args += ["--settings", json.dumps(settings)]
        if effort:
            args += ["--effort", str(effort)]
        # JSON 노드의 출력 계약을 벤더가 강제하게 한다(D130) — 답은 `result` 에 JSON 글로, `structured_output` 에 객체로 온다
        # (2026-09-28 실측). 프롬프트의 출력 계약과 파서의 검사는 그대로 남는다.
        schema = native_schema(node_spec)
        if schema is not None:
            args += ["--json-schema", json.dumps(schema, ensure_ascii=False)]

        session_token = None
        resumed = False
        # 세션 기억을 쓰는 호출(= `--session-id`·`--resume` 을 붙이는 조건)만 계량 커서를 둔다 — `_parse` 의 재개 분기
        tracked = node_spec.get("memory") == "session" and self.supports_session
        if tracked:
            if resume_token:
                # 실측 manifest(engine.resume.args)가 있으면 그것 — `{prompt}` 자리는 비운다
                # (프롬프트는 stdin). 없으면 `--resume <id>`(2026-08 실측 경로).
                hint = engine_hint(node_spec, "resume")
                tpl = fill_args((hint or {}).get("args"), {"session": resume_token, "prompt": ""},
                                drop_empty=("prompt",))
                args += tpl if tpl else ["--resume", resume_token]
                session_token = resume_token
                resumed = True
            else:
                session_token = str(uuid.uuid4())
                args += ["--session-id", session_token]
        elif not inherit:
            # 상속 모드는 세션을 남긴다 — 그 비서의 자기 세션 저장소에 이 턴이 기록되는 것이 원하는 동작이고
            # (D111), S9·S11 이 그 저장소에서 답을 읽고 이어 말한다.
            args += ["--no-session-persistence"]

        if no_tools:
            # 진행 표시, 추적, 실패 로그에 원문이 들어갈 수 있는 일반 파서를 거치지 않는다.
            res = await run_cli(args, cwd=workspace_dir, env=env, input_text=prompt, timeout=timeout)
            return _tool_free_result(res)

        tripwire = ApprovalHookTripwire() if approval_hook is not None else None
        trace = InvocationTrace(node_spec, transport="headless", model=submodel, cache_hits_only=endpoint is not None)
        # The CLI exposes these partial events publicly. Keep their parser local
        # to this call so snapshots and resumed/parallel messages cannot mix.
        if on_progress is not None:
            args.append("--include-partial-messages")
        display = ClaudeStreamProgress([*handoff.child_env().values(), *([approval_hook["key"]] if approval_hook else [])])

        direct = memory["name"] if memory and memory.get("url") and memory.get("type") == "http" else None

        def _line(ln: str) -> None:
            if tripwire:
                tripwire.feed(ln)
            if direct and '"mcp_servers"' in ln and '"init"' in ln:
                _note_unreached(ln, direct, env)
            # 표시·감사 인자를 자르기 전에 호출별 자격을 가린다 — 승인 열쇠와 이 호출에 넘긴 MCP 토큰(에이전트가 자기 환경을 읽어 옮겨 적을 수 있다)
            ln = handoff.redact(ln)
            if approval_hook:
                ln = ln.replace(approval_hook["key"], "<approval-key>")
            # 추적도 가린 줄만 읽는다 — span 에는 본문이 없지만 상관 키 · 이름 칸을 고르는 입력에서부터 넘긴 값을 뺀다
            trace.claude(ln)
            if on_progress is None:
                return
            for ev in display.feed(ln, audit=True):
                # 어댑터가 span 을 쓸 때만 단다 — 러너는 표지 달린 Activity 도구 행에서 span 을 빼므로, 추적이 꺼진 호출에 달면 그 도구가 Trace 에서 사라진다
                marker = {"_trace_observed": True} if trace.enabled and ev.get("kind") in {"tool", "write"} else {}
                on_progress({**ev, "node": node_spec.get("id"), **marker})

        tell_status(on_progress, node_spec, left_out)
        try:
            res = await run_cli(
                args, cwd=workspace_dir, env=env, input_text=prompt, timeout=timeout,
                on_line=_line if streaming else None,
            )
        except BaseException as exc:
            trace.finish("cancelled" if isinstance(exc, asyncio.CancelledError) else "failed",
                         "cancelled" if isinstance(exc, asyncio.CancelledError) else "failed")
            raise
        res.stdout = handoff.redact(res.stdout)
        res.stderr = handoff.redact(res.stderr)
        if approval_hook:
            res.stdout = res.stdout.replace(approval_hook["key"], "<approval-key>")
            res.stderr = res.stderr.replace(approval_hook["key"], "<approval-key>")
        if trace.enabled and streaming and not trace.lines:
            for line in res.stdout.splitlines():
                trace.claude(line)
        trace.finish("timeout" if res.timed_out else "unknown", "timeout" if res.timed_out else None)
        if res.timed_out:
            # 시간 초과한 호출은 읽지 않는다 — 커서도 그대로다. 그 호출의 몫은 기록되지 않는다. CLI 는 세션 누계를 호출이 끝날 때
            # 남기므로 다음 재개의 차에도 실리지 않을 공산이 크다(재지 않았다).
            return AdapterResult(text="", duration=res.duration, ok=False, error="timeout", raw=res.stderr)
        # 세션 사용량 커서도 CLI 홈을 처음 보호할 수 있으므로 파서의 파일 IO는 루프 밖에서 한다.
        result = await asyncio.to_thread(self._parse, res, session_token, requested=submodel,
                                         streaming=streaming, resumed=resumed, tracked=tracked)
        self._report_answering_model(on_progress, node_spec, result.native)
        return result

    def _parse(self, res, session_token, *, streaming: bool = False, resumed: bool = False,
               tracked: bool = False, requested: Optional[str] = None) -> AdapterResult:
        """CLI 출력 → 결과. `tracked` = 세션 기억을 쓰는 호출(계량 커서를 둔다), `resumed` = 그 세션을 `--resume` 으로 이었다
        (`session_token` 이 이은 세션 id). 둘 다 기본 False — 세션을 모르는 호출은 종전 그대로 읽는다."""
        text, tokens, err, cost_usd = res.stdout.strip(), {}, None, None
        native: dict[str, Any] = {}
        # 비-네이티브 끝점 행인가 - 캐시 **적중**만 `cached` 로 세고(아래), 보고 비용을 버린다(아래 끝)
        on_endpoint = endpoint_of(self.model_entry) is not None
        obj = None
        try:
            obj = json.loads(res.stdout)
        except json.JSONDecodeError:
            # stream-json(NDJSON)이면 전문 파싱이 실패한다 — 마지막 `type:result` 줄이 곧
            # 단일 json 모드의 그 객체다(키 동일: result·usage·total_cost_usd·session_id).
            # 그래서 아래 파싱 로직은 손대지 않고 여기서 객체만 갈아끼운다.
            obj = _last_result_obj(res.stdout)
        if isinstance(obj, list) and obj:
            obj = obj[-1]
        if streaming and not (isinstance(obj, dict) and obj.get("type") == "result"):
            # 스트림에서 답은 `type:result` 줄뿐이다 — 한 줄(init)만 남기고 죽은 스트림은 전문이 JSON 한 개라
            # 위 json.loads 가 init 이벤트를 결과로 읽었다(A-19 회귀 테스트에서 드러남)
            obj = _last_result_obj(res.stdout)
        if streaming and not isinstance(obj, dict):
            # 스트림인데 result 줄이 없다 = 중간에 죽었다. `res.stdout` 폴백을 그대로 두면
            # **NDJSON 덩어리가 노드 출력으로 실려** ok=True 로 통과한다(하류가 그걸 답으로
            # 읽는다). 빈 텍스트로 두어 아래 `bool(text)` 게이트가 실패로 잡게 한다.
            text = ""
        if isinstance(obj, dict):
            # 결과 객체를 읽었으면 답은 result(없으면 text)뿐이다. 예전엔 비스트림에서 둘 다 비면 stdout JSON
            # 전문을 답으로 폴백해 `ok` 로 넘겼다(A-19 — node_chat 경로). 비어 있으면 아래 게이트가 실패로 잡는다.
            text = str(obj.get("result") or obj.get("text") or "").strip()
            if not text and isinstance(obj.get("structured_output"), dict):
                text = json.dumps(obj["structured_output"], ensure_ascii=False)
            usage = obj.get("usage") if isinstance(obj.get("usage"), dict) else {}
            # 토큰 의미 표준화(감사 [14]): tokens.input = **캐시 포함** 총 입력,
            # tokens.cached = 그중 캐시(read+creation) 부분집합 — codex/kimi 의
            # 실보고 의미와 동일하게 맞춘다. claude CLI 는 Anthropic 의미론대로
            # input_tokens 에서 캐시를 제외해 보고하므로 여기서 더해 통일한다(안 더하면
            # 모델별 tokens_total 비교에서 claude 만 수십 배 과소 표시). 비용은 무영향 —
            # 비용은 러너가 토큰 × 카탈로그 단가로만 센다(`TeamRunner._call_cost`) - 여기서 보고한 total_cost_usd 는 비용이 아니라
            # 진단 값이다(단가표 기반 모델은 input 에 캐시가 원래 포함).
            # 끝점 행은 캐시를 **쓴** 토큰을 캐시 적중 단가로 세지 않는다 - Anthropic 형식을 말하는 게이트웨이가 쓰기 토큰을 따로 보고해도(Anthropic 은 입력의
            # 1.25 배) 그것은 적중이 아니다. 비캐시 입력으로 남겨 입력 단가로 센다(과소 계상보다 보수적인 쪽). 읽기 · 쓰기 구분은 이 `usage` 갈래만이 아니라
            # 아래의 `modelUsage` 합과 세션 커서(`hits_only`)에서도 지켜진다 - 합이 `usage` 보다 크면 합의 `cached` 가 이 값을 덮어쓰기 때문이다.
            cache_all = (usage.get("cache_read_input_tokens") or 0) + (usage.get("cache_creation_input_tokens") or 0)
            cache_tk = (usage.get("cache_read_input_tokens") or 0) if on_endpoint else cache_all
            # usage 가 없으면 input 은 0 이 아니라 None — 0 으로 두면 "실측 0" 으로 계상된다(A-17).
            # cached 0 은 구버전 호환으로 남긴다(test_usage_accuracy).
            tokens = {
                "input": ((usage.get("input_tokens") or 0) + cache_all) if usage else None,
                "output": usage.get("output_tokens"),
                "cached": cache_tk,
                "requests": obj.get("num_turns"),
            }
            # `usage` 는 **주 에이전트 루프만** 센다 — 자식 세션과 보조 모델 호출은 `modelUsage` 에만 있다(공식 headless
            # 문서가 비용 계산에 `modelUsage` 를 쓰라고 적는다). 자식을 띄운 노드의 토큰이 주 루프 몫만 보이던 자리다(D130).
            whole = _model_usage_totals(obj.get("modelUsage"), hits_only=on_endpoint)
            native = _native_facts(obj)
            # CLI 가 직접 보고하는 API 환산 비용 — 진단 값이다. 러너가 `reported_cost_usd` 로만 남기고 비용(`cost_usd`)으로 쓰지 않는다
            cost_usd = _money(obj.get("total_cost_usd"))
            now = _cumulative(obj, hits_only=on_endpoint) if tracked else None
            if tracked and resumed:
                # 재개한 호출의 `modelUsage`·`total_cost_usd` 는 세션 누계다 — 이번 몫은 커서(지난 호출의 누계)와의 차다.
                part = _usage_delta(now, _read_cursor(session_token, hits_only=on_endpoint))
                if part and part["tokens"] is not None and (part["tokens"]["input"] + part["tokens"]["output"]
                                                            < (tokens["input"] or 0) + (tokens["output"] or 0)):
                    # 누계의 차는 이번 호출의 주 루프(`usage`)보다 작을 수 없다 — 작으면 전제가 깨졌다. CLI 가 이번 몫만 냈거나
                    # (2026-09-08 의 재개 기록 run a73a8bfcf4da 는 비용이 이번 몫이었다) 커서가 틀렸다. 그 차를 믿지 않는다.
                    part = None
                if part is not None:
                    whole, cost_usd = part["tokens"], part["cost_usd"]
                    shares = {name: row for name, row in part["models"].items() if any(row.values())}
                    if len(shares) > 1:
                        native["models"] = shares
                    else:
                        native.pop("models", None)
                elif now is not None and now["tokens"] is not None and (
                        now["tokens"]["input"], now["tokens"]["output"]) == (tokens["input"], tokens["output"]):
                    # 누계가 이번 호출의 주 루프와 똑같다 — CLI 가 앞 누계를 되살리지 않았다(이번 몫만 냈다). 비용도 이번 몫이라 둔다.
                    whole = None
                else:
                    # 가를 수 없다(커서가 없다·깨졌다·차가 음수다·차가 주 루프보다 작다) — `usage`(이번 호출의 주 루프)만 둔다. 자식·
                    # 보조 모델의 몫은 모르므로 그 합은 하한이고(`incomplete`), 비용은 미상, 모델별 몫은 뺀다.
                    whole, cost_usd = None, None
                    if tokens["input"] is not None:
                        tokens["incomplete"] = True
                    native.pop("models", None)
            # 합이 `usage` 보다 작으면 `usage` 를 둔다 — 아는 것을 덜 세지 않는다(D130)
            if whole is not None and whole["input"] + whole["output"] > (tokens["input"] or 0) + (tokens["output"] or 0):
                tokens.update(whole)
            # 실제 실패 subtype 은 `error_max_turns`·`error_during_execution` 류다 — `== "error"` 로는 안 걸렸다(A-19)
            subtype = str(obj.get("subtype") or "")
            if obj.get("is_error") or subtype.startswith("error"):
                err = text or (f"claude error ({subtype})" if subtype else "claude error")
            elif not text and _compacted(res.stdout):
                # `/compact` 를 글 그대로 넘긴 턴(D533)은 결과 글이 비어 온다 — 압축 경계 줄이 있었으면 돈 것이라 빈 답 실패로 읽지 않는다
                text = COMPACTED_ANSWER
            session_token = obj.get("session_id", session_token)
            if tracked:
                # 커서 = 이 세션에서 **이미 기록한** 누계. 다음 재개는 이 세션 id 로 온다(`session_token` 을 돌려준다).
                if now is not None and now["tokens"] is not None:
                    # 누계를 알면 그것으로 갈아 둔다. 실패한 호출도 갈아 둔다 — 세션의 누계는 이미 늘었다.
                    _write_cursor(session_token, now, hits_only=on_endpoint)
                elif (tokens.get("input") or 0) + (tokens.get("output") or 0) > 0:
                    # 누계를 모르는데 이번 몫을 주 루프 값(하한)으로 적었다 — 옛 커서를 두면 다음 재개의 차가 이 몫을 한 번 더 센다.
                    # 지워서 다음 재개를 폴백으로 보낸다(덜 세되 `incomplete` 로 알린다).
                    _drop_cursor(session_token, hits_only=on_endpoint)
                # 아무것도 적지 못한 호출은 커서를 둔다 — 그 몫은 다음 재개의 차에 한 번 실린다. `usage` 가 없는 결과도, 0 만 든 결과도
                # 그렇다(CLI 가 도중에 죽은 결과는 `usage` 를 0 으로 채워 온다 — 러너도 0 만 든 호출을 "토큰 모름" 으로 센다).
        if on_endpoint:
            # 비-네이티브 끝점에서는 CLI 가 보고한 비용을 어댑터 결과에도 싣지 않는다 — Claude Code 는 가격표에 없는 모델 이름을 Opus 단가로 매긴다(자기 안의
            # 표에 없는 이름이라서). 실제 청구도 아니고 다른 모델의 값이다. 비용은 어느 행이나 토큰 × 카탈로그 단가 하나이고(`TeamRunner._call_cost`),
            # 이 값은 참고로만 `native` 에 남긴다. 모델별 몫의 `cost_usd` 도 같은 값이라 뺀다.
            if cost_usd is not None:
                native["reported_cost_usd"] = cost_usd
            cost_usd = None
            if isinstance(native.get("models"), dict):
                native["models"] = {name: {k: v for k, v in row.items() if k != "cost_usd"} for name, row in native["models"].items()}
        ok = res.returncode == 0 and err is None and bool(text)
        if ok and isinstance(obj, dict):
            models = _answer_models(requested, res.stdout if streaming else None, obj, on_endpoint)
            _record_answer_model(native, requested, *models)
        raw_err: Optional[str] = err
        if not ok:
            if raw_err is None:
                # 실패인데 사유가 없으면 러너가 빈 오류를 싣는다(A-19) — 비-JSON 실패는 stderr·stdout 이 사유다
                # (스트림 stdout 은 NDJSON 전문이라 사유로 싣지 않는다)
                if res.returncode != 0:
                    plain = not (isinstance(obj, dict) or streaming)
                    said = res.stderr.strip() or (res.stdout.strip() if plain else "")
                    raw_err = said or f"claude exited with code {res.returncode}"
                elif streaming and not isinstance(obj, dict):
                    raw_err = "claude: the stream ended without a result"
                else:
                    raw_err = "claude: empty response"
            full_raw_err = raw_err
            raw_err = full_raw_err[:500]
            logging.getLogger("nabla.executor.claude_cli").warning(
                "claude CLI failed (exit_code=%s): %s",
                res.returncode,
                api_errors.redact_log_text(full_raw_err),
            )
            err = human_cli_error(
                "Claude",
                raw_err,
                returncode=res.returncode,
                empty_message="No response returned. Try again.",
            )
        return AdapterResult(
            text=text, duration=res.duration, tokens=tokens, cost_usd=cost_usd,
            raw=res.stdout + res.stderr,
            ok=ok, error=err if not ok else None, session_token=session_token, native=native,
            exit_code=res.returncode, raw_error=raw_err if not ok else None,
        )

    def report_terminal_answer(self, on_output: Optional[Callable[[dict], None]], node_spec: dict[str, Any],
                               native: dict[str, Any], requested: str, model: str) -> None:
        on_endpoint = endpoint_of(self.model_entry) is not None
        models = _answer_models(requested, None, {}, on_endpoint, terminal_model=model)
        _record_answer_model(native, (node_spec.get("model") or {}).get("submodel"), *models)
        self._report_answering_model(on_output, node_spec, native)


def _record_answer_model(native: dict[str, Any], requested: Optional[str],
                         asked: Optional[str], actual: Optional[str]) -> None:
    if asked and actual and _model_key(asked) != _model_key(actual):
        native["answered_by"] = actual
        if asked != requested:
            native["requested_model"] = asked


def _model_key(name: str) -> str:
    return re.sub(r"[-@]\d{8}$", "", name.lower().removesuffix("[1m]"))


def _answer_models(requested: Optional[str], stream: Optional[str], result: dict[str, Any], endpoint: bool,
                   *, terminal_model: Optional[str] = None) -> tuple[Optional[str], Optional[str]]:
    """주 대화의 답만 본다. 옛 CLI의 알림은 자식의 것일 수 있고, 끝점은 모델 이름을 바꿔 돌려줄 수 있다.
    사람이 제 CLI에 걸어 둔 관문이나 다른 클라우드도 같은 모델을 제 표기로 돌려준다(`us.anthropic.claude-…`). 그래서 `claude-`로 시작하는 이름끼리만 견준다."""
    def name(value: Any) -> Optional[str]:
        return value if isinstance(value, str) and value.strip() and value.isprintable() and not value.startswith("<") and value != "unknown" else None

    def full(value: Any) -> Optional[str]:
        model = name(value)
        return model if model and (endpoint or model.startswith("claude-")) else None

    asked = full(requested)
    if terminal_model is not None:
        # 터미널 기록에는 별칭을 풀어 줄 init 줄이 없다.
        return asked, None if endpoint else full(terminal_model)
    if stream is None:
        models = _table(result.get("modelUsage"))
        actual = next(iter(models)) if not endpoint and len(models) == 1 else None
        return asked, full(actual) if isinstance(models.get(actual), dict) else None

    start = answer = fallback = None
    seen = False
    for line in reversed(stream.splitlines()):
        if '"assistant"' not in line and '"model_refusal_fallback"' not in line and '"init"' not in line:
            continue
        try:
            event = _table(json.loads(line))
        except json.JSONDecodeError:
            continue
        if event.get("parent_tool_use_id") or event.get("agent_id"):
            continue
        if event.get("type") == "assistant" and not endpoint and not seen:
            model = _table(event.get("message")).get("model")
            if model != "<synthetic>":
                seen = True
                answer = full(model)
                if asked and answer:
                    return asked, answer
        elif event.get("type") == "system":
            if event.get("subtype") == "init":          # 차례마다 온다. 넘어간 뒤의 것에는 바뀐 모델이 적히므로 맨 앞의 것이 부른 모델이다
                start = full(event.get("model")) or start
            elif not fallback and event.get("subtype") == "model_refusal_fallback" and event.get("scope") != "local" and event.get("direction") != "revert":
                fallback = name(event.get("fallback_model"))
    return asked or start, answer or fallback


def _money(value: Any) -> Optional[float]:
    """CLI 가 말한 금액(달러) — 숫자가 아니면 None(모른다, 0 이 아니다)."""
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def _model_usage_totals(model_usage: Any, *, hits_only: bool = False) -> Optional[dict[str, int]]:
    """`modelUsage`(모델별 합계) → 어댑터 규약의 토큰 합(`input` 은 캐시 포함). 표가 없거나 비었으면 None.

    `cached` 는 캐시 읽기 + 쓰기가 기본이다(구독 행의 종전 의미). `hits_only` 면 읽기(적중)만이다 - 끝점 행은 캐시를 **쓴** 토큰을 적중 단가로 세지 않는다
    (`_parse` 의 `usage` 갈래와 같은 규칙). 쓰기는 `input` 에는 남아 입력 단가로 센다. 이 합이 `usage` 보다 크면 `_parse` 가 합의 `cached` 로 `usage` 의
    것을 덮어쓰므로, 여기서 쓰기가 섞이면 같은 호출이 `usage` 갈래에서 지킨 구분이 무너진다."""
    if not isinstance(model_usage, dict) or not model_usage:
        return None
    inp = out = cached = 0
    for row in model_usage.values():
        if not isinstance(row, dict):
            continue
        read, wrote = _int(row.get("cacheReadInputTokens")), _int(row.get("cacheCreationInputTokens"))
        inp += _int(row.get("inputTokens")) + read + wrote
        out += _int(row.get("outputTokens"))
        cached += read if hits_only else read + wrote
    return {"input": inp, "output": out, "cached": cached}


def _native_facts(obj: dict[str, Any]) -> dict[str, Any]:
    """결과 객체에서 CLI 가 스스로 보고한 실행 사실(`AdapterResult.native`) — 있는 것만.

    모양은 2026-09-28 실측(2.1.283): `subagent_stats` 는 자식을 안 띄워도 0 으로 채워져 오므로 0 이 아닌 것만 옮긴다.
    """
    facts: dict[str, Any] = {}
    stats = obj.get("subagent_stats")
    if isinstance(stats, dict):
        refused = stats.get("refused") if isinstance(stats.get("refused"), dict) else {}
        sub = {"spawned": _int(stats.get("spawned")), "completed": _int(stats.get("completed")),
               "failed": _int(stats.get("failed")), "refused": sum(_int(v) for v in refused.values()),
               "max_depth": _int(stats.get("max_depth"))}
        if sub["spawned"] or sub["refused"]:
            facts["subagents"] = sub
    models = obj.get("modelUsage")
    if isinstance(models, dict) and len(models) > 1:
        facts["models"] = _model_rows(models)
    denials = obj.get("permission_denials")
    if isinstance(denials, list) and denials:
        facts["permission_denials"] = [
            {"tool": str(d.get("tool_name") or d.get("tool") or "?")} for d in denials[:20] if isinstance(d, dict)]
    return facts


def _model_rows(model_usage: Any) -> dict[str, dict[str, Any]]:
    """`modelUsage` → 모델별 몫(`input` 은 캐시 포함, `cost_usd` 는 CLI 가 말했을 때만)."""
    if not isinstance(model_usage, dict):
        return {}
    return {
        str(name): {"input": _int(row.get("inputTokens")) + _int(row.get("cacheReadInputTokens"))
                    + _int(row.get("cacheCreationInputTokens")),
                    "output": _int(row.get("outputTokens")),
                    **({"cost_usd": row["costUSD"]} if _money(row.get("costUSD")) is not None else {})}
        for name, row in model_usage.items() if isinstance(row, dict)}


# ── 재개한 세션의 계량 커서 ─────────────────────────────────────────────
# `--resume` 한 호출의 결과에서 `modelUsage` 와 `total_cost_usd` 는 **세션 누계**다(2026-09-29 실측, 2.1.284, 격리 플래그를
# 단 실제 어댑터 경로): 새 세션 A1 은 입력 28,864·출력 454·$0.0180664, 그 세션을 이은 A2 는 58,322·549·$0.0226248 을 냈고
# A2 의 `usage` 는 29,458·95 — 이번 호출 몫이었다. `usage` 는 호출마다 새로 세지만 주 에이전트 루프만 센다(D130). 예전엔 누계를
# 이번 몫으로 실어 재개할 때마다 앞 호출들을 다시 셌다(실 run 15cd146ebcc2 에서 비용이 45%, 토큰 합계가 23% 부풀었다). 그래서
# 세션마다 마지막 누계를 커서로 두고 그 차를 싣는다. 커서는 Nabla 의 격리 홈 뿌리(`cli_home_root`) 아래다 — 상속 모드에서도
# 사용자의 실 `~/.claude` 에는 쓰지 않는다.
_CURSOR_VERSION = 1
# 세션 id 는 CLI 가 주는 정규형 uuid 다 — 이름으로 경로를 만드는 자리라 그 모양만 받는다(D117)
_SESSION_UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")


def _cumulative(obj: dict[str, Any], *, hits_only: bool = False) -> Optional[dict[str, Any]]:
    """결과 객체가 말한 세션 누계 — 커서에 두는 모양. 합계(`modelUsage`)도 비용(`total_cost_usd`)도 없으면 None.
    `hits_only` 는 `_model_usage_totals` 와 같다 - 누계의 `cached` 가 읽기만인가(끝점), 읽기 + 쓰기인가(구독)."""
    tokens = _model_usage_totals(obj.get("modelUsage"), hits_only=hits_only)
    cost = _money(obj.get("total_cost_usd"))
    if tokens is None and cost is None:
        return None
    return {"tokens": tokens, "models": _model_rows(obj.get("modelUsage")), "cost_usd": cost}


def _usage_delta(now: Optional[dict[str, Any]], before: Optional[dict[str, Any]]) -> Optional[dict[str, Any]]:
    """두 누계의 차 = 이번 호출 몫. 가를 수 없으면 None — 커서가 없거나, 지금 있는 칸이 커서에 없거나, 줄어든 칸이 있다
    (누계가 되감겼다 = CLI 가 새로 셌거나 커서가 다른 세션의 것이다)."""
    if now is None or before is None:
        return None
    part: dict[str, Any] = {"tokens": None, "models": {}, "cost_usd": None}
    if now["tokens"] is not None:
        if before["tokens"] is None:
            return None
        part["tokens"] = {k: now["tokens"][k] - before["tokens"][k] for k in ("input", "output", "cached")}
    if now["cost_usd"] is not None:
        if before["cost_usd"] is None:
            return None
        part["cost_usd"] = round(now["cost_usd"] - before["cost_usd"], 10)   # 부동소수 꼬리(…99999)를 걷는다
    if set(before["models"]) - set(now["models"]):
        return None                                                        # 누계에서 모델 행이 사라졌다
    for name, row in now["models"].items():
        old = before["models"].get(name, {})
        share = {"input": row["input"] - old.get("input", 0), "output": row["output"] - old.get("output", 0)}
        if "cost_usd" in row and (name not in before["models"] or "cost_usd" in old):
            share["cost_usd"] = round(row["cost_usd"] - old.get("cost_usd", 0), 10)
        part["models"][name] = share
    figures = [*(part["tokens"] or {}).values(), part["cost_usd"] or 0,
               *(v for share in part["models"].values() for v in share.values())]
    return None if any(v < 0 for v in figures) else part


def _cursor_path(session: Any, *, hits_only: bool = False) -> Optional[Path]:
    """세션 id → 커서 파일. 정규형 uuid 가 아니면 None(커서 없음).

    끝점 행(`hits_only`)의 커서는 자기 폴더(`claude-endpoint`)에 둔다 - 그 누계의 `cached` 는 읽기만이라 읽기 + 쓰기인 구독 행의 커서와 한 파일을 나누면
    차(`_usage_delta`)가 서로 다른 뜻의 수를 뺀다."""
    if not isinstance(session, str) or not _SESSION_UUID.fullmatch(session):
        return None
    folder = "claude-endpoint" if hits_only else "claude"
    return safepath.child(cli_home_root() / "usage-cursors" / folder, session, ".json")


def _count(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _amount(value: Any) -> bool:
    """커서의 금액 칸 — 유한한 0 이상의 수만 받는다(NaN·무한·음수·float 로 못 바꾸는 큰 정수는 깨진 커서다)."""
    try:
        return _money(value) is not None and math.isfinite(value) and value >= 0
    except OverflowError:
        return False


def _read_cursor(session: Any, *, hits_only: bool = False) -> Optional[dict[str, Any]]:
    """세션의 마지막 누계. 없거나 깨졌으면 None — 커서가 없는 재개와 같게 다룬다.

    커서는 계량의 참고값이다 — 어떤 모양으로 깨져 있어도(깊게 중첩된 JSON 의 RecursionError 따위) 값을 받은 호출을 실패시키지
    않는다. 예전엔 검사 도중의 예외가 `_parse` 밖으로 나가 호출이 실패로 기록되고, 재시도가 같은 파일을 다시 읽었다.
    """
    try:
        return _cursor_doc(_cursor_path(session, hits_only=hits_only))
    except Exception:
        return None


def _cursor_doc(path: Optional[Path]) -> Optional[dict[str, Any]]:
    """커서 파일을 읽어 검사한다 — 모양이 틀리면 None, 읽기·해석 오류는 부르는 쪽(`_read_cursor`)이 삼킨다."""
    if path is None:
        return None
    doc = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(doc, dict) or type(doc.get("v")) is not int or doc.get("v") != _CURSOR_VERSION:
        return None
    tokens, models, cost = doc.get("tokens"), doc.get("models"), doc.get("cost_usd")
    if tokens is not None and not (isinstance(tokens, dict)
                                   and all(_count(tokens.get(k)) for k in ("input", "output", "cached"))):
        return None
    if not isinstance(models, dict) or not all(
            isinstance(row, dict) and _count(row.get("input")) and _count(row.get("output"))
            and ("cost_usd" not in row or _amount(row["cost_usd"])) for row in models.values()):
        return None
    if cost is not None and not _amount(cost):
        return None
    return {"tokens": tokens, "models": models, "cost_usd": cost}


def _write_cursor(session: Any, snapshot: dict[str, Any], *, hits_only: bool = False) -> None:
    """이 세션의 누계를 남긴다 — 다음 재개가 뺄 값이다. 실패는 삼킨다: 커서 때문에 호출이 실패하지 않는다."""
    try:
        path = _cursor_path(session, hits_only=hits_only)
        if path is not None:
            atomic_io.write_json(path, {"v": _CURSOR_VERSION, **snapshot})
    except OSError:
        # 옛 커서가 남으면 다음 재개가 이번 몫을 한 번 더 센다 — 지울 수 있으면 지워 폴백(주 루프만·비용 미상)으로 보낸다
        _drop_cursor(session, hits_only=hits_only)


def _drop_cursor(session: Any, *, hits_only: bool = False) -> None:
    """이 세션의 커서를 지운다 — 다음 재개는 폴백(주 루프만·비용 미상)으로 간다. 실패는 삼킨다."""
    try:
        path = _cursor_path(session, hits_only=hits_only)
        if path is not None:
            atomic_io.unlink(path, missing_ok=True)
    except OSError:
        pass
