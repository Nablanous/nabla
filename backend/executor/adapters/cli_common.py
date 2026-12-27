"""CLI 서브프로세스 실행 공통 헬퍼."""
from __future__ import annotations

import asyncio
import codecs
import contextlib
import errno
import os
import re
import signal
import subprocess
import threading
import time
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Awaitable, Callable, Iterator, Mapping, Optional
from urllib.parse import urlsplit

from backend import _program_lookup, _winexec, hostpath, proc_watch
from backend.env import is_nabla_env, private_view
from backend.executor import step_clock
from backend.scratch_trust import TRUST_ENV


# 모델·추론강도를 바꾸는 벤더 CLI 환경변수. 상속하면 **구조가 고른 값이 조용히 뒤집힌다** — 예를 들어 Claude Code 세션 안에서
# nabla 를 띄우면 그 셸의 `CLAUDE_CODE_EFFORT_LEVEL`(사용자 settings.json 의 `env` 블록이 Claude Code 의 셸마다 내보낸다)이
# 노드에 실린다. 이 변수는 `--effort` 보다 **세다**(2026-09-29 실측, claude 2.1.284 · claude-sonnet-5): 부모의 max 가 있으면 노드가
# `--effort low` 를 보내도 transcript 의 강도가 max 였고 한 낱말 답에 출력 1,817 토큰을 썼다. 둘 다 없으면 그 모델의 기본은 high
# 였다. `CLAUDE_EFFORT` 는 재지 않은 예방이다. 어댑터는 필요한 값을 clean_env() **뒤에** 직접 넣으므로 여기서 지워도 정상 경로는
# 영향받지 않는다(claude 는 노드가 정한 강도를 `--settings` env 로도 싣는다 — 상속 모드에서 사용자 설정 파일의 값을 이기려고).
_MODEL_CONTROL_ENV = {
    "CLAUDE_EFFORT", "CLAUDE_CODE_EFFORT_LEVEL", "CLAUDE_MODEL", "ANTHROPIC_MODEL", "ANTHROPIC_SMALL_FAST_MODEL",
    "KIMI_MODEL", "KIMI_MODEL_THINKING_EFFORT",
    "CODEX_MODEL", "OPENAI_MODEL", "OPENAI_REASONING_EFFORT",
    "GROK_MODEL", "XAI_MODEL", "GEMINI_MODEL",
}

# nabla 를 띄운 **Claude Code 세션 자신**의 표지·자격(2026-09-29, 그 셸이 모든 자식에게 내보내는 이름을 실측). 노드는 그 세션의
# 자식이 아니다. 메시징 토큰(`CLAUDE_CODE_MESSAGING_TOKEN`)은 이름으로 보아 부모 세션에 말을 거는 자격인데(추정)
# `--dangerously-skip-permissions` 로 도는 에이전트까지 받았다. 격리 모드는 `CLAUDE_CONFIG_DIR` 가 세션 목록을 갈라 노드가 부모를
# 찾지 못했다(ListAgents 가 두 조건 모두 동료 0 — 상속 모드는 재지 않았다). 그래도 자격을 넘길 이유가 없고, 다 지운 자식 claude 는
# 정상으로 돌았다. `CLAUDE_CODE_CHILD_SESSION` 은 TUI 에서 transcript 저장을 끄는 표지였다(PTY 는 `sessions.py` 가 따로 지운다,
# 2026-09-07). `AI_AGENT` 는 그 셸이 자기 이름(`claude-code_<판>_agent`)을 알리는 표지다. 사용자가 설정한 `CLAUDE_CODE_*`
# (`GIT_BASH_PATH` 등)는 둔다. 신뢰 표지(`TRUST_ENV`, D450)도 여기에 든다 — 그 표지는 **호출마다 Nabla 가** 스크래치 노드의 claude 에만
# 얹는 것이라(`PtySession.send`) 부모(서버 · 이 노드가 띄운 nabla CLI · 사람의 셸)가 물려준 값이 다른 폴더의 자식에게 남으면 거절이
# 전달되지 않는다.
_PARENT_SESSION_ENV = {
    "CLAUDECODE", "CLAUDE_CODE_SESSION_ID", "CLAUDE_CODE_MESSAGING_SOCKET", "CLAUDE_CODE_MESSAGING_TOKEN",
    "CLAUDE_CODE_CHILD_SESSION", "CLAUDE_CODE_SESSION_ATTENDED", "CLAUDE_CODE_ENTRYPOINT", "CLAUDE_CODE_EXECPATH",
    "CLAUDE_PID", "AI_AGENT", TRUST_ENV,
    # 2026-12-25 실측(2.1.355 의 셸)에서 더한 넷. 할 일 목록의 이름이 넘어가면 한 설정 폴더로 도는 일꾼들이 목록 하나를 함께 쓴다(D853)
    "CLAUDE_AGENT_SDK_VERSION", "CLAUDE_CODE_CHILD_NOTES_DIR", "CLAUDE_CODE_STARTER_READS_FOLDER_SETTINGS", "CLAUDE_CODE_TASK_LIST_ID",
}

# nabla 를 띄운 **Orca 창**의 표지와 훅 자격(2026-09-29, 이 기계의 Orca 가 셸에 내보낸 이름). Orca 의 에이전트 훅은 이 이름으로
# 그 창에 상태를 보고한다 — 사용자 설정의 훅을 그대로 쓰는 상속 모드 노드가 받으면 부모 창의 이름과 토큰으로 보고할 수 있다(재지
# 않았다). 앱 전체의 설정(`ORCA_APP_VERSION`·`ORCA_USER_DATA_PATH`·`CODEX_HOME` 등)은 둔다.
_PARENT_PANE_ENV = {
    "ORCA_AGENT_HOOK_ENDPOINT", "ORCA_AGENT_HOOK_ENV", "ORCA_AGENT_HOOK_PORT", "ORCA_AGENT_HOOK_TOKEN",
    "ORCA_AGENT_HOOK_TRANSPORT", "ORCA_AGENT_HOOK_VERSION", "ORCA_AGENT_LAUNCH_TOKEN", "ORCA_PANE_KEY", "ORCA_TAB_ID",
    "ORCA_TERMINAL_HANDLE", "ORCA_WORKSPACE_ID", "ORCA_WORKTREE_ID",
}

# nabla 를 띄운 셸의 현재 폴더 표지. 자식의 작업 폴더는 `cwd` 가 정하는데 이 값을 그대로 물려주면 작업 폴더 대신 이 값을 믿는 CLI 가 엉뚱한 폴더에서 돈다 — opencode 가
# 임시 작업 폴더가 아니라 서버를 띄운 폴더에 파일을 썼다(2026-11-02 실측, Git Bash 에서 띄운 서버). PowerShell 은 이 변수를 내보내지 않아 상주에서는 안 보였다.
_PARENT_DIR_ENV = {"PWD", "OLDPWD"}

# Git 의 실행 중 설정(`git -c` 가 싣는 `GIT_CONFIG_PARAMETERS`, 번호 붙은 `GIT_CONFIG_COUNT` · `GIT_CONFIG_KEY_<n>` · `GIT_CONFIG_VALUE_<n>`). 부모 셸이나
# 그 도구가 넣은 `http.extraHeader` 가 인증 머리(bearer 토큰)를 자식의 모든 git 호출에 싣는다(#663 재검토 R6-A A3) - 파일에 없는 설정이라 사람이 보지도 못한다.
# 한 가족으로 모두 걷는다(이름은 대소문자 없이 - Windows 의 환경 이름이 그렇다). 설정 파일을 가리키는 이름(`GIT_CONFIG_GLOBAL` 등)은 둔다.
_GIT_RUNTIME_CONFIG = frozenset({"GIT_CONFIG_PARAMETERS", "GIT_CONFIG_COUNT"})
_GIT_RUNTIME_CONFIG_PREFIXES = ("GIT_CONFIG_KEY_", "GIT_CONFIG_VALUE_")


def is_git_runtime_config(name: str) -> bool:
    upper = name.upper()
    return upper in _GIT_RUNTIME_CONFIG or upper.startswith(_GIT_RUNTIME_CONFIG_PREFIXES)


# ── ANSI (2026-08-26) ─────────────────────────────────────────────────
# **한 곳에서만 정의한다.** 표시용으로 한 줄을 다듬는 쪽(external_cli)과 화면 전체를
# 재구성하는 쪽(terminal/scrape)이 각자 정규식을 들고 있다가 **같은 버그를 두 벌로**
# 갖고 있었다 — 파라미터 바이트를 `[0-9;?]` 로 좁게 잡아 `\x1b[>0q` 같은 것을 못 벗겼다
# (claude TUI 실측). 소비자가 둘이어도 "무엇이 ANSI 인가"는 하나다.
#
# ECMA-48 대로 잡는다: CSI = `\x1b[` + 파라미터(0x30-0x3F) + 중간(0x20-0x2F) + 최종(0x40-0x7E).
# OSC 는 `\x1b]` … BEL 또는 ST 로 끝난다. 나머지 단일문자 이스케이프도 함께.
ANSI_RE = re.compile(
    r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\)|[@-Z\\-_])")


def strip_ansi(text: str) -> str:
    return ANSI_RE.sub("", text or "")


def clean_env() -> dict[str, str]:
    """CLI 서브프로세스용 환경 — .env 의 API 키류와 모델 제어 변수를 제거한 사본.

    CLI 모델은 구독 OAuth(격리 config/HOME 의 크레덴셜)만 필요하다. os.environ 을
    그대로 상속하면 load_env() 가 올린 DEEPSEEK/GEMINI/ANTHROPIC/OPENAI 키가
    --dangerously-skip-permissions 로 도는 에이전트 환경에 노출된다(감사 수정).
    모델·effort 제어 변수도 같은 이유로 뺀다 — 실행 모델은 구조가 정한다.

    `*_API_KEY` 규칙만으로는 모자랐다(D117, 2026-09-25 감사): `.env` 의 `NABLA_DATABASE_URL`(로컬
    Postgres 비밀번호를 품는다)과 MCP 토큰(`GITHUB_TOKEN` 류)이 그대로 실렸다. 그래서 **Nabla 가 올린
    이름 전부**(`env.load_env`·등록 폼이 기록한 것)와 DB URL 을 함께 벗긴다. 사용자가 셸에서 직접 설정한
    변수는 그대로 둔다 — 그것은 그 사람의 환경이다. 예외는 nabla 를 띄운 Claude Code 세션과 Orca 창의 표지·자격이다
    (`_PARENT_SESSION_ENV`·`_PARENT_PANE_ENV`) — 사용자의 설정이 아니라 그 세션·창의 것이다.
    """
    # 환경과 Nabla 의 이름 기록은 한 잠금 안에서 함께 읽는다(`env.private_view` — 환경을 먼저). 이름 목록을 먼저 따로 읽으면 그 사이에 처음
    # 올라온 사용자 정의 키(`_API_KEY` 로 끝나지 않는 이름 — 키링의 올리기 · 키 저장)가 목록에는 없고 환경에는 있어 자식에게 그 값이 갔다(#295 리뷰)
    environ, private = private_view()
    return {
        k: v for k, v in environ.items()
        if not k.endswith("_API_KEY") and k != "ANTHROPIC_AUTH_TOKEN"
        and k not in _MODEL_CONTROL_ENV and k not in _PARENT_SESSION_ENV and k not in _PARENT_PANE_ENV and k not in _PARENT_DIR_ENV
        and not is_git_runtime_config(k) and not is_nabla_env(k, private)
    }


def person_env() -> dict[str, str]:
    """사람의 셸과 사람이 적은 명령이 받는 환경 - `clean_env()` 에서 Nabla 가 자기에게 켠 스위치(`_program_lookup`, D821)를 뺀 것이다."""
    return _program_lookup.without(clean_env())


def _straight(url: str, env: Mapping[str, str]) -> bool:
    """이 환경으로 도는 CLI 가 이 PC 안의 주소에 프록시를 거치지 않고 닿는가. 분명하지 않으면 아니라고 본다."""
    import urllib.request

    seen, host = {name.lower(): value for name, value in env.items() if value}, urlsplit(url).hostname or ""
    if {"*", host} & {part.strip().lower() for part in seen.get("no_proxy", "").split(",")}:
        return True
    if any(seen.get(name) for name in ("http_proxy", "https_proxy", "all_proxy")):      # 주소가 http 여도 https 쪽 값을 쓰는 CLI 가 있다
        return False
    # 환경에 없으면 OS 의 프록시 설정(Windows 레지스트리 · macOS)을 읽는 CLI 가 있다
    return not (urllib.request.getproxies().keys() - {"no"}) or bool(urllib.request.proxy_bypass(host))


def memory_url(bridge: Optional[Mapping[str, Any]], env: Mapping[str, str]) -> Optional[str]:
    """기억 도구를 서버에 바로 붙일 주소(D853). 없거나 바로 닿지 않으면 None 이고, 어댑터는 다리 프로세스를 띄운다.

    프록시를 쓰는 환경에서는 다리를 쓴다 — CLI 가 이 PC 안의 주소까지 프록시로 보내면 도구가 붙지 않고, 열쇠가 든 요청이 이 PC 밖으로 나간다."""
    url = (bridge or {}).get("url")
    return url if url and _straight(url, env) else None


# agy 의 자기 업데이트 스위치(S19). 값이 정확히 소문자 `true` 여야 먹는다 — `1`·`TRUE`·`yes` 는 무시된다(scripts/windows/README.md §2).
AGY_SELF_UPDATE_ENV = "AGY_CLI_DISABLE_AUTO_UPDATE"


def agy_env(env: dict[str, str]) -> dict[str, str]:
    """agy 의 자기 업데이트를 끈다 — 업데이터가 새 콘솔 창을 띄운다(scripts/windows/README.md §2 의 실측, 2026-09-13). 사용자가 둔 값은 둔다.

    agy 를 부르는 자리(어댑터 · 사용량 조회 · 인증 프로브와 목록 명령 · 하네스 프로브 · 에이전트 자기 설정의 `agy mcp add` · `remove`)가 `clean_env()` 뒤에 부른다. 격리가 아니라
    `NO_WINDOW` 와 같은 프로세스 위생이라 상속 모드에도 싣는다. 다른 벤더에는 싣지 않는다 — 가족마다 프로브 env 와 어댑터 env 가 같다."""
    env.setdefault(AGY_SELF_UPDATE_ENV, "true")
    return env


def grok_env(env: dict[str, str]) -> dict[str, str]:
    """Nabla 가 띄우는 grok 의 두 스위치(D862). 격리가 아니라 프로세스 위생이라 상속 모드에도 싣는다(`agy_env` 와 같은 자리).

    - `GROK_DISABLE_AUTOUPDATER`: 노드가 도는 동안 CLI 가 자기 실행 파일을 갈아 끼우지 않게 한다. 갈아타기와 업데이트는 사람이 누른다. 사람이 둔 값은 둔다.
    - `GROK_REMOTE_CONTROL`: `grok agent stdio` 는 켜 둔 Remote Control 의 "이 PC 에서 도는 Grok" 으로 친다(공식 문서, 2026-12-25) - 짝지은 휴대폰이 그 세션을 읽고
      도구 승인에 답할 수 있다. 노드의 승인은 Nabla 의 권한 단이 답하므로 늘 끈다. 사람이 손으로 연 Grok 에는 닿지 않는다."""
    env.setdefault("GROK_DISABLE_AUTOUPDATER", "1")
    env["GROK_REMOTE_CONTROL"] = "0"
    return env


def no_browser_env(env: dict[str, str]) -> dict[str, str]:
    """백그라운드 사용량 조회 · 인증 프로브에서 어떤 벤더 CLI 도 대화형 OAuth 브라우저를 띄우지 못하게 막는 방어선 환경.

    - `NO_BROWSER`: 비대화형 모드에서 브라우저 열기를 끄는 CLI 규약.
    - `BROWSER`: 셸의 브라우저 지정값을 비워 외부 브라우저 실행을 막는다.
    - `GIT_TERMINAL_PROMPT`: 하위 git 호출의 대화형 자격 입력을 막는다.

    `SSH_CONNECTION` 은 싣지 않는다 - agy 는 SSH 세션이면 OS 키링의 로그인을 보지 않아, 로그인된 계정도 "Please sign in" 이라고 답한다(2026-12-04 agy 1.5.21 실측).
    """
    env.setdefault("NO_BROWSER", "1")
    env["BROWSER"] = ""
    env.setdefault("GIT_TERMINAL_PROMPT", "0")
    return env


def preamble_prompt(prompt: str, system_prompt: Optional[str] = None,
                    context_md: Optional[str] = None) -> str:
    """system_prompt(Nabla 정체성) + context_md(노드 role) 를 프롬프트 앞 프리앰블로 결합.

    print/headless 모드에 system 채널이 없는 CLI(kimi·grok·agy)용. graph_runner 가 기록한
    prompt_composed 는 불변이고, 이 결합은 어댑터 경계에서만 일어난다(verbatim 계약 유지 —
    codex 어댑터가 system_prompt 를 프리앰블로 붙이는 것과 동일 원리).
    """
    parts = [p for p in (system_prompt, context_md) if p]
    return ("\n\n".join(parts) + "\n\n" + prompt) if parts else prompt


_AUDIT_EVENT_KEYS = frozenset({"detail", "action", "audit_actions"})


def strip_audit_fields(event: Optional[dict[str, Any]], *, audit: bool = False) -> Optional[dict[str, Any]]:
    """진행 이벤트에서 감사 전용 필드(`detail`·`action`·`audit_actions`)를 화면용 호출(`audit=False`)에서 걸러낸다."""
    if event and not audit:
        return {k: v for k, v in event.items() if k not in _AUDIT_EVENT_KEYS}
    return event


def positive_int(value: Any) -> int:
    """bool 을 제외한 양의 정수 — 아니면 0."""
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else 0


def nonneg_int(value: Any) -> Optional[int]:
    """bool 을 제외한 0 이상의 정수 — 아니면 None."""
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


def dig_path(obj: Any, path: str) -> Any:
    """'a.b.c' 점 경로로 중첩 dict/list 탐색 — 없으면 None."""
    cur = obj
    for part in (path or "").split("."):
        if not part:
            continue
        if isinstance(cur, dict):
            cur = cur.get(part)
        elif isinstance(cur, list) and part.isdigit():
            cur = cur[int(part)] if int(part) < len(cur) else None
        else:
            return None
    return cur


#: 자식이 끝난 뒤 파이프 EOF 를 더 기다리는 상한(초) — 그 뒤는 파이프를 쥔 후손이 있는 것으로 보고 끝낸다(A-11).
_EOF_GRACE_S = 3.0
#: 도는 동안 자식 종료를 확인하는 간격(초). `proc.wait()` 은 py3.12 에서 파이프가 닫혀야 끝나서 종료 신호로 못 쓴다.
_EXIT_POLL_S = 0.25


@dataclass
class ProcResult:
    returncode: int
    stdout: str
    stderr: str
    duration: float
    timed_out: bool = False


class CLIStreamAbort(RuntimeError):
    """표시 콜백과 달리 프로세스를 끊어야 하는 스트림 검증 실패."""


#: 프로세스를 새로 띄우는 대신 해 줄 이(D853) — `run_cli` 의 인자 · 작업 폴더 · 환경 · 입력 · 시간 · 줄 콜백을 받아 했으면 그 결과를, 맡지 않으면 None 을 낸다
StandIn = Callable[..., Awaitable[Optional[ProcResult]]]
_stand_in: ContextVar[Optional[StandIn]] = ContextVar("nabla_cli_stand_in", default=None)


@contextlib.contextmanager
def standing_in(stand_in: Optional[StandIn]) -> Iterator[None]:
    """이 안에서 부르는 `run_cli` 는 띄우기 전에 `stand_in` 에게 먼저 묻는다. 어댑터는 누가 했는지 모르고, 결과를 읽는 길은 하나다."""
    token = _stand_in.set(stand_in)
    try:
        yield
    finally:
        _stand_in.reset(token)


class _PosixProcessGroup:
    def __init__(self, pid, termination_grace=0):
        self.pid, self.termination_grace = pid, termination_grace

    async def reap(self):
        if self.termination_grace:
            try:
                os.killpg(self.pid, signal.SIGTERM)
            except ProcessLookupError:
                return
            # Hermes가 별도 세션의 도구 자식을 정리할 시간을 준다. asyncio 루프는 양보한다.
            await asyncio.sleep(self.termination_grace)
        self.terminate()

    def terminate(self):
        try:
            os.killpg(self.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass

    def close(self):
        pass


async def run_cli(
    args: list[str],
    *,
    cwd: Path,
    env: dict[str, str],
    input_text: Optional[str] = None,
    timeout: Optional[float] = 300.0,
    on_line: Optional[Callable[[str], None]] = None,
    on_stderr_line: Optional[Callable[[str], None]] = None,
    process_group: bool = False,
    termination_grace: float = 0,
    replay: Optional[str] = None,
) -> ProcResult:
    """서브프로세스를 실행하고 stdout/stderr 를 수거. 타임아웃 시 프로세스 트리를 회수한다.

    `replay` — 이 호출의 프롬프트에 든 Chat 이 다시 실은 앞 대화의 글(D535, 노드 사본의 `chat_replay.REPLAY_KEY`). 명령줄이 Windows 한도를 넘으면 인자 안의
    그 글의 가운데만 줄여 맞춘다(`backend/chat_replay.py`). 프롬프트를 argv 로 받는 어댑터가 새 벤더 세션을 여는 호출에서만 넘긴다 — 잇는 호출의 프롬프트에는
    입력창이 앞 대화를 싣지 않는다. 없으면 줄이지 않는다.

    타임아웃에도 이미 모은 stdout/stderr 를 반환하며 timed_out=True 로 표시한다.
    stderr 의 "timeout" 은 수거한 stderr 가 없을 때만 쓰는 자리표시다.

    timeout 에는 사람의 허락을 기다린 시간이 들지 않는다(`step_clock`).
    timeout=None = **무제한**(끝날 때까지 기다린다). `asyncio.wait_for` 가 None 을
    '감시하지 않음'으로 처리하므로 분기가 따로 필요 없다. 노드 `timeout_seconds: null`
    이 여기까지 그대로 내려온다 — 중간 어댑터가 `or 300.0` 으로 되살리면 안 된다.

    on_line 을 주면 stdout 을 **줄 단위로 흘려보내면서** 동시에 전문도 모은다. 없으면 모으기만
    한다. 진행 상황을 화면에 띄우려면 끝나고 나서가 아니라 도는 동안 봐야 하는데, communicate() 는
    프로세스가 죽을 때까지 아무것도 안 준다 — 65분짜리 노드가 통째로 깜깜했던 이유다. 수거는 두 경우
    모두 같은 길이다: stdin 은 읽기와 동시에 쓰고(A-10), 자식이 끝난 뒤에는 EOF 를 유한하게만 기다린다
    (파이프를 쥔 후손, A-11). communicate() 는 그 후손 앞에서 끝나지 않아 쓰지 않는다.
    ⚠️ readline() 을 쓰지 않는다: stream-json 한 줄이 기본 한도(64KB)를 넘으면 예외가 난다
    (도구 결과에 파일 전문이 실린다). 청크로 읽고 직접 쪼갠다.

    `on_stderr_line` 은 **stderr 쪽 같은 문**이다. 벤더 CLI 는 구조화 스트림을 stdout 으로
    내지만(claude·kimi), 범용 외부 에이전트는 사람이 읽을 진행 상황을 **stderr 로** 내는
    경우가 흔하다 — 그쪽을 안 보면 화면이 끝날 때까지 깜깜하다. 둘을 가른 이유는 소비자가
    다르기 때문이다: stdout 은 답이고 stderr 는 곁말이라, 한 콜백에 섞으면 파싱하는 쪽이
    무엇이 답인지 알 수 없게 된다. 안 주면 기존과 동일하게 stderr 는 모으기만 한다.
    """
    started = time.time()
    if (stand_in := _stand_in.get()) is not None:
        done = await stand_in(args, cwd=cwd, env=env, input_text=input_text, timeout=timeout, on_line=on_line)
        if done is not None:
            return done
    # Windows 에서 npm 계열(codex·grok)은 확장자 없는 셸 스크립트라 그대로는 못 뜬다 → .cmd
    args = (hostpath.resolve_exe(args[0]), *args[1:]) if args else args
    # ⚠️ 그런데 `.cmd` shim 은 cmd.exe 를 거치면서 **줄바꿈 인자에서 명령줄이 끊긴다** —
    # grok 의 `-p` 프롬프트가 첫 줄만 도착하고 뒤 플래그가 통째로 사라진 채 **성공으로**
    # 기록됐다(2026-08-18·08-21 실측, `winport/cmd-shim` 에서 M2 로 이식). `_winexec.resolve`
    # 가 shim 을 `[node, <스크립트>, *나머지]` 로 펴서 cmd.exe 를 뺀다. 못 펴는데 줄바꿈
    # 인자가 있으면 **조용히 폴백하지 않고** 실패로 낸다 — 잘린 프롬프트로 도는 것보다 낫다.
    # POSIX 에서는 항등이다.
    if args:
        try:
            args = _winexec.resolve(list(args))
        except _winexec.UnsafeShimError as e:
            return ProcResult(returncode=1, stdout="", stderr=str(e),
                              duration=time.time() - started, timed_out=False)
        # 명령줄 한도(A-4) — 넘으면 CreateProcess 가 "파일 이름이 너무 길다"(WinError 206)로 죽는다.
        # 띄우기 전에 무엇이 몇 자인지 말하는 실패로 바꾼다(어댑터는 stderr 를 노드 오류로 싣는다). Chat 이 다시 실은 앞 대화는 줄일 수 있는 몫이라
        # `replay` 가 오면 그 가운데만 줄여 맞춘다(D535, `backend/chat_replay.py`) — 앞 대화가 없거나 다 줄여도 넘으면 종전대로 실패다.
        too_long = _winexec.command_line_problem(list(args))
        if too_long:
            from backend import chat_replay

            fitted = chat_replay.fit(list(args), _winexec.command_line_problem, replay) if replay else None
            if fitted is None:
                return ProcResult(returncode=1, stdout="", stderr=too_long,
                                  duration=time.time() - started, timed_out=False)
            args = fitted
    try:
        proc = await asyncio.create_subprocess_exec(
            *args,
            cwd=str(cwd),
            env=env,
            stdin=asyncio.subprocess.PIPE if input_text is not None else asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            # 창 없이 띄운다 — 안 넘기면 노드를 실행할 때마다 벤더 CLI 콘솔 창이
            # 데스크탑에 뜨고 실행이 끝날 때까지 남는다(2026-09-12).
            creationflags=_winexec.NO_WINDOW,
            start_new_session=process_group and os.name != 'nt',
        )
    except OSError as e:
        # 사전 검사를 빠져나간 길이 초과(POSIX 의 인자당 한도 E2BIG 포함)만 실패로 접는다 — 미설치 등
        # 다른 OSError 는 종전대로 올린다(러너가 `adapter: …` 로 정규화한다).
        if getattr(e, "winerror", None) == 206 or e.errno == errno.E2BIG:
            return ProcResult(returncode=1, stdout="",
                              stderr=f"Command line too long to start the CLI: {e}",
                              duration=time.time() - started, timed_out=False)
        raise
    # Windows: 직계 자식을 호출 단위 Job Object 에 넣는다 — 타임아웃·정지 때 자손까지 끝내기 위해(E-4, D117).
    # 정상 종료 때는 핸들만 닫는다(성공한 호출이 에이전트의 백그라운드 프로세스를 죽이지 않는다). POSIX 는 None.
    tree = _winexec.ProcessTree.attach(getattr(proc, "pid", None))
    seen = proc_watch.begin(getattr(proc, "pid", None), tree)          # 지켜보는 이(스웜)가 있을 때만(D850)
    if process_group and os.name != 'nt':
        tree = _PosixProcessGroup(proc.pid, termination_grace)
    try:
        return await _collect(proc, tree, started, input_text=input_text, timeout=timeout,
                              on_line=on_line, on_stderr_line=on_stderr_line, on_first=seen.spoke if seen is not None else None)
    finally:
        if seen is not None:
            seen.end()
        if tree is not None:
            if process_group:
                tree.terminate()
            tree.close()


async def _collect(proc, tree, started: float, *, input_text: Optional[str], timeout: Optional[float],
                   on_line: Optional[Callable[[str], None]],
                   on_stderr_line: Optional[Callable[[str], None]], on_first: Optional[Callable[[], None]] = None) -> ProcResult:
    """띄운 자식의 출력을 모으고 타임아웃·취소 때 트리째 회수한다(`run_cli` 의 뒷부분). `on_first` 는 stdout 에 처음 무엇이 왔을 때 한 번 부른다."""
    # 타임아웃으로 _drive가 취소되어도 이미 수집한 답·진단은 호출자에게 돌려준다.
    o_chunks: list[str] = []
    e_chunks: list[str] = []

    async def _pump(stream, chunks: list, emit: Optional[Callable[[str], None]], first: Optional[Callable[[], None]] = None) -> None:
        # 개행을 아직 못 만난 조각들. 문자열 하나에 이어 붙이고 매번 `"\n" in buf`·`split("\n", 1)` 로 앞에서부터
        # 자르면 긴 줄(도구 결과에 파일 전문이 실린 stream-json 한 줄)이나 짧은 줄이 많은 청크에서 제곱으로
        # 느려진다(A-23). 새 청크에서만 개행을 찾고, 줄이 닫힐 때 한 번만 잇는다.
        pending: list[str] = []
        decoder = codecs.getincrementaldecoder("utf-8")("replace")

        def _emit_line(line: str) -> None:
            # CRLF의 CR만 제거하고 JSON/사용자 출력의 내용은 그대로 보존한다.
            line = line[:-1] if line.endswith(chr(13)) else line
            if line.strip() and emit is not None:
                try:
                    emit(line)
                except CLIStreamAbort:
                    raise
                except Exception:  # noqa: BLE001 — 표시용 콜백이 실행을 죽이면 안 된다
                    pass

        while True:
            data = await stream.read(65536)
            if data and first is not None:
                first()
                first = None
            # 파이프 청크는 UTF-8 문자 중간에서 나뉠 수 있다. 디코더가 미완성
            # 바이트를 다음 청크까지 유지하고 EOF에서만 나머지를 확정한다.
            text = decoder.decode(data, final=not data)
            chunks.append(text)
            if emit is not None and text:
                if "\n" in text:
                    head, *middle, tail = text.split("\n")
                    pending.append(head)
                    _emit_line("".join(pending))
                    for line in middle:
                        _emit_line(line)
                    pending = [tail] if tail else []
                else:
                    pending.append(text)
            if not data:
                # 종료 JSON/마지막 진단 메시지는 개행 없이 끝날 수도 있다.
                _emit_line("".join(pending))
                break

    async def _feed() -> None:
        """stdin 을 펌프와 **동시에** 쓴다(A-10).

        예전엔 다 쓰고 drain 한 **뒤에** 읽기 시작했다. 그래서 (1) 자식이 stdin 을 다 읽기 전에 죽으면(인자
        오류·신뢰 디렉터리 거부 등) 64KB 가 넘는 프롬프트에서 `BrokenPipeError` 가 올라와 자식의 진짜 stderr 를
        가렸고(한국어 약 2만 자부터, 2026-09-25 재현), (2) 자식이 stdin 을 읽기 전에 파이프 버퍼보다 많이
        출력하면 서로를 기다리며 멈췄다. 끊긴 파이프는 communicate() 와 같은 규약으로 삼킨다 — 판정은 종료
        코드와 stderr 가 한다.
        """
        stdin = proc.stdin
        try:
            stdin.write(input_text.encode("utf-8"))
            await stdin.drain()
        except (BrokenPipeError, ConnectionResetError):
            pass
        finally:
            try:
                stdin.close()
            except (BrokenPipeError, ConnectionResetError, OSError):
                pass

    async def _drive() -> tuple[str, str]:
        feeder = (asyncio.ensure_future(_feed())
                  if input_text is not None and proc.stdin is not None else None)
        pumps = asyncio.gather(_pump(proc.stdout, o_chunks, on_line, on_first),
                               _pump(proc.stderr, e_chunks, on_stderr_line))
        # 타임아웃·취소로 끊긴 gather 는 CancelledError 를 **예외로** 들고 끝난다 — 아무도 안 읽으면 GC 때
        # "_GatheringFuture exception was never retrieved" 가 호출마다 로그에 남았다(V2-A-4). 끝나는 순간 읽어 둔다.
        pumps.add_done_callback(_consume_outcome)
        if feeder is not None:
            feeder.add_done_callback(_consume_outcome)
        cut = False
        try:
            while not pumps.done():
                if proc.returncode is not None:
                    # 자식은 끝났는데 EOF 가 안 온다 = 파이프를 쥔 후손이 있다(A-11). Windows 는 리다이렉트
                    # 없이 띄운 콘솔 자식에게 부모의 표준 핸들을 복제해 주므로(close_fds 와 무관, 2026-09-25 실측)
                    # 에이전트가 띄운 백그라운드 서버 하나로 흔하게 생긴다. 예전엔 그 후손이 끝날 때까지 — 끝나지
                    # 않으면 타임아웃까지 — 답을 다 낸 노드가 안 끝났고, 타임아웃이면 답까지 버렸다. 유한하게만 더
                    # 기다리고 모은 것으로 끝낸다(후손은 죽이지 않는다 — 성공한 호출의 것이다).
                    done, _ = await asyncio.wait({pumps}, timeout=_EOF_GRACE_S)
                    if not done:
                        cut = True
                        pumps.cancel()
                        await asyncio.wait({pumps})
                        _close_transport(proc)
                    break
                await asyncio.wait({pumps}, timeout=_EXIT_POLL_S)
            # 펌프 자체의 오류(읽기 실패)는 종전처럼 올린다. 유예가 끊은 펌프의 취소는 오류가 아니다 — gather 는
            # 취소를 `cancelled()` 가 아니라 CancelledError **예외**로 들고 있으므로 따로 가른다.
            if not cut and not pumps.cancelled() and pumps.exception() is not None:
                raise pumps.exception()
        finally:
            if not pumps.done():
                pumps.cancel()
            if feeder is not None and not feeder.done():
                feeder.cancel()
        if feeder is not None:
            await asyncio.wait({feeder})
        if proc.returncode is None:
            await proc.wait()
        return "".join(o_chunks), "".join(e_chunks)

    try:
        # 스트리밍이든 아니든 같은 수거 길이다 — communicate() 는 파이프를 쥔 후손 앞에서 끝나지 않는다(A-11)
        out, err = await step_clock.wait_for(_drive(), timeout)
    except asyncio.TimeoutError:
        await _reap(proc, tree)
        return ProcResult(-1, "".join(o_chunks), "".join(e_chunks) or "timeout",
                          time.time() - started, timed_out=True)
    except asyncio.CancelledError:
        # 상위 취소(예산/타임아웃 grace)에서도 서브프로세스를 반드시 회수(고아 방지)
        await _reap(proc, tree)
        raise
    except CLIStreamAbort as exc:
        await _reap(proc, tree)
        return ProcResult(-1, "", str(exc), time.time() - started)
    return ProcResult(
        proc.returncode if proc.returncode is not None else -1,
        out,
        err,
        time.time() - started,
    )


def _consume_outcome(fut: "asyncio.Future") -> None:
    """끝난 퓨처의 예외를 읽어 둔다(판단은 호출측이 이미 했다) — '예외를 아무도 안 읽었다' 로그를 막는다."""
    if not fut.cancelled():
        fut.exception()


async def _taskkill_tree(pid: int) -> None:
    """잡에 못 넣은 자식의 트리를 부모 링크로 찾아 끝낸다(Windows `taskkill /T /F`). 실패는 무시."""
    try:
        killer = await asyncio.create_subprocess_exec(
            "taskkill", "/PID", str(pid), "/T", "/F",
            stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL, creationflags=_winexec.NO_WINDOW)
        await asyncio.wait_for(killer.wait(), timeout=5)
    except (OSError, asyncio.TimeoutError):
        pass


def _close_transport(proc) -> None:
    """우리 쪽 파이프 끝을 닫는다 — 잡 밖의 후손이 파이프를 쥐고 있으면 `proc.wait()` 가 끝나지 않는다."""
    transport = getattr(proc, "_transport", None)
    if transport is not None:
        try:
            transport.close()
        except Exception:  # noqa: BLE001 — 정리 실패가 결과를 뒤집으면 안 된다
            pass


async def _reap(proc, tree=None) -> None:
    """서브프로세스를 끝내고 bounded 로 회수한다.

    Windows 는 트리째다(E-4): 직계가 살아 있으면 먼저 `taskkill /T`(부모 링크로 트리를 찾는다)로, 그다음 호출 단위
    잡 전체를 끝낸다. 둘 다 거는 이유(V2-A-5): 잡은 자식이 들어간 **뒤에** 생긴 자손만 담는다 — 자식이 잡에 들어가기
    전에 띄운 손자는 잡 밖이라 예전엔 살아남았다(2차 감사: attach 를 0.8초 늦추면 재현). 부모 링크는 직계가 살아 있을
    때만 따라갈 수 있으므로 taskkill 이 먼저다. 직계가 이미 끝났어도 잡은 끝낸다 — 타임아웃·취소된 호출의 후손은
    그 호출의 것이다. POSIX 는 종전대로 직계만.
    """
    if _winexec.WINDOWS and proc.returncode is None and getattr(proc, "pid", None):
        await _taskkill_tree(proc.pid)
    if isinstance(tree, _PosixProcessGroup):
        await tree.reap()
    elif tree is not None:
        tree.terminate()
    if proc.returncode is None:
        try:
            proc.kill()
        except (ProcessLookupError, OSError):
            pass
    try:
        await asyncio.wait_for(proc.wait(), timeout=3)
    except (asyncio.TimeoutError, asyncio.CancelledError):
        _close_transport(proc)


# ── 동기 서브프로세스 한 번(프로브·목록 명령) ──────────────────────────────
def run_sync(args: list[str], *, timeout: float, env: Optional[dict[str, str]] = None,
             cwd: Optional[Path] = None, console: bool = True) -> subprocess.CompletedProcess:
    """벤더 CLI 의 짧은 동기 호출(인증 프로브·모델 목록·dsh 스택 덤프) — 스레드에서 부른다.

    세 자리(인증 프로브·목록 명령·dsh 스택)가 `subprocess.run` 을 제각각 불러 규칙이 갈렸다: 인증 프로브는
    `text=True` 로 로캘 인코딩(한국어 Windows 는 cp949)으로 읽었고(A-26), 셋 다 `.cmd` shim 을 cmd.exe 로 띄웠고,
    타임아웃은 Windows 에서 손자 앞에 무력했다 — kill 뒤 `communicate()` 가 파이프를 쥔 손자를 끝까지 기다린다
    (2026-09-25 모형 측정: 8초 사는 손자를 둔 자식에 timeout=1 → 8.2초). 여기서 한 벌로 맞춘다.

    - 실행 파일 해석(`hostpath.resolve_exe`)과 shim 펴기(`_winexec.resolve`) — cmd.exe 를 거치지 않는다.
    - 출력은 UTF-8(replace)로 읽는다 — 로캘로 읽다 `UnicodeDecodeError` 가 호출부 except 를 빠져나가지 않게.
    - 창 없음(`CREATE_NO_WINDOW`), stdin 은 즉시 닫은 파이프(EOF) — 대화형 프롬프트가 서버 뒤에서 뜨지 않게 한다(`DEVNULL`/`NUL` 은 Windows 에서 문자
      장치로 보여 일부 CLI 가 비대화형 판별을 놓치므로 닫힌 파이프를 쓴다).
    - `console=False` 는 숨은 콘솔(제어 터미널)까지 없앤다(Windows `DETACHED_PROCESS` · POSIX `start_new_session`). 콘솔이 있으면 로그인하려고 브라우저를 여는
      `agy -p` 만 쓴다 - 콘솔이 없으면 CLI 가 띄운 콘솔 손자가 새 콘솔을 만들어 우리 파이프에 쓰지 못한다(`.cmd` 로 도는 `cursor-agent status` 의 출력이 0줄이 됐다).
    - 타임아웃이면 프로세스 **트리**를 끝내고(`taskkill /T` 뒤 호출 단위 Job Object) `subprocess.TimeoutExpired` 를 올린다.
    - 판정은 **직계 자식의 종료**다(`run_cli` 의 A-11 과 같은 규칙, V2-A-6). 자식이 끝났는데 파이프를 쥔 후손(자식이 띄운
      백그라운드 프로세스)이 EOF 를 안 주면 몇 초만 더 기다리고 모은 것으로 돌려준다 — 예전엔 `communicate()` 가 그
      후손을 타임아웃까지 기다려, 정상 종료한 호출이 TimeoutExpired 가 되고 후손까지 죽였다(2차 감사: 8.0초).
    예외는 `subprocess.run` 과 같다(미설치 OSError·시간 초과 TimeoutExpired). 못 펴는 shim 에 cmd 메타문자가 든 인자면
    `_winexec.UnsafeShimError`(RuntimeError).
    """
    argv = [hostpath.resolve_exe(args[0]), *args[1:]] if args else list(args)
    argv = _winexec.resolve(argv)
    popen_kw: dict[str, Any] = {
        "stdin": subprocess.PIPE,
        "stdout": subprocess.PIPE,
        "stderr": subprocess.PIPE,
        "env": env,
        "cwd": str(cwd) if cwd else None,
    }
    if _winexec.WINDOWS:
        popen_kw["creationflags"] = _winexec.NO_WINDOW if console else _winexec.DETACHED
    elif not console:
        popen_kw["start_new_session"] = True
    proc = subprocess.Popen(argv, **popen_kw)
    if proc.stdin is not None:
        try:
            proc.stdin.close()
        except OSError:
            pass
    tree = _winexec.ProcessTree.attach(proc.pid)
    out_chunks: list[bytes] = []
    err_chunks: list[bytes] = []
    # 읽기는 스레드 둘이 한다 — 파이프가 가득 차 자식이 멈추지 않게, 그리고 EOF 를 안 주는 후손 앞에서 우리가 기다림을
    # 끊을 수 있게(끊긴 스레드는 데몬이라 후손이 끝나 EOF 가 오면 스스로 끝난다).
    readers = [threading.Thread(target=_drain_pipe, args=(proc.stdout, out_chunks), daemon=True),
               threading.Thread(target=_drain_pipe, args=(proc.stderr, err_chunks), daemon=True)]
    for t in readers:
        t.start()
    try:
        try:
            proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            _kill_sync_tree(proc, tree)
            _join_readers(readers)
            raise subprocess.TimeoutExpired(argv, timeout, output=b"".join(out_chunks),
                                            stderr=b"".join(err_chunks)) from None
        except BaseException:                   # KeyboardInterrupt 등 — subprocess.run 처럼 죽이고 올린다
            _kill_sync_tree(proc, tree)
            raise
        _join_readers(readers)
    finally:
        if tree is not None:
            tree.close()
    return subprocess.CompletedProcess(argv, proc.returncode, b"".join(out_chunks).decode("utf-8", "replace"),
                                       b"".join(err_chunks).decode("utf-8", "replace"))


def _drain_pipe(stream, sink: list[bytes]) -> None:
    """파이프를 EOF 까지 읽어 `sink` 에 쌓는다(읽기 스레드). 읽기 오류는 EOF 로 본다."""
    read = getattr(stream, "read1", None) or stream.read
    try:
        while True:
            data = read(65536)
            if not data:
                return
            sink.append(data)
    except (OSError, ValueError):
        return


def _join_readers(readers: list) -> None:
    """읽기 스레드를 합쳐서 `_EOF_GRACE_S` 까지만 기다린다 — 파이프를 쥔 후손이 있으면 그때까지 모은 것으로 끝낸다."""
    deadline = time.monotonic() + _EOF_GRACE_S
    for t in readers:
        t.join(max(0.0, deadline - time.monotonic()))


def _kill_sync_tree(proc: subprocess.Popen, tree) -> None:
    """`run_sync` 의 회수 — `taskkill /T`(잡에 들어가기 전의 손자까지, V2-A-5) 뒤 잡 전체, 그리고 직계."""
    if _winexec.WINDOWS and proc.poll() is None:
        try:
            subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True,
                           timeout=10, creationflags=_winexec.NO_WINDOW)
        except (OSError, subprocess.SubprocessError):
            pass
    if tree is not None:
        tree.terminate()
    if not _winexec.WINDOWS and getattr(proc, "pid", None):
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError, OSError):
            pass
    try:
        proc.kill()
    except OSError:
        pass
    try:
        proc.wait(timeout=_EOF_GRACE_S)
    except subprocess.TimeoutExpired:
        pass
