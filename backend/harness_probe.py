"""하네스 프로브 — 이 기계에서 그 CLI 의 **headless argv 를 실측한다** (D106).

## 왜 실측인가

`registry/harnesses.json` 은 Orca 의 **TUI launch 표**다. Orca 는 TUI 를 띄운 뒤 프롬프트를
주입하므로 그 표에는 "한 번 묻고 끝내는 argv" 가 없다. 그런데 Nabla 의 노드 사이 데이터
흐름에는 그것이 필요하다.

옛 `registry/agent_presets.json` 은 이 문제를 **비워 두는 것**으로 풀었다 — *"확인 못 한
템플릿을 실으면 가져왔는데 안 도는 항목이 생기고, 그건 안 찾은 것보다 나쁘다."* 그 판단은
맞다. 여기서 바꾸는 것은 그 다음이다: 비워 두는 대신 **재서 채운다.**

## 짐작하지 않는다 — 두 겹의 문

1. **도움말에서 근거를 찾는다.** `<cmd> --help` 는 안전하고, 거기 없는 플래그는 시도하지
   않는다. 서브커맨드는 더 좁게 건다 — 그 줄이 `message`·`prompt`·`task`·`query` 를 말할
   때만 후보가 된다. `run` 이라는 이름만 보고 던지면 남의 CLI 에서 무슨 일이 날지 모른다.
2. **실제로 돌려 확인한다.** 고른 후보 하나를 돌려 **우리가 준 토큰이 답에 있는지** 본다.
   종료코드 0 만 보면 안 된다 — 도움말을 뱉고 0 으로 끝나는 CLI 가 흔하다.

⚠️ 실측이 왜 필요한지 보여 주는 실례: `opencode` 의 도움말에 `-p` 가 있는데 그것은
`--password` 다. 플래그 이름만 보고 "print 겠지" 하면 비밀번호 자리에 프롬프트를 밀어 넣는다.

## ⚠️ 모델을 부른다

성공하는 후보는 실제로 한 번 답한다 — 과금이 붙는다. 그래서 **사용자가 누를 때만** 돈다.
실패하는 후보는 대개 인자 파싱에서 죽어 공짜다.

## ⚠️ 스크래치 워크스페이스에서 돈다 (불변식 7)

노드 cwd 가 홈 트리 안이면 벤더 CLI 가 조상 `CLAUDE.md`·`AGENTS.md` 를 자동으로 읽어
개인 컨텍스트가 들어온다. 프로브도 예외가 아니다 — 오히려 여기가 **처음 만나는 CLI** 를
돌리는 자리라 더 위험하다.
"""
from __future__ import annotations

import asyncio
import logging
import re
import time
from pathlib import Path
from typing import Any, Optional

from backend import answer_source, api_errors
from backend import _winexec
from backend import harness_catalog, model_catalog, opencode_cli, roster, spend_diagnostic, storage
from backend.executor.failure import probe_auth_hint
from backend.executor.adapters import isolation
from backend.executor.adapters.cli_common import agy_env, clean_env, grok_env, run_cli, strip_ansi
from backend.private_text import clip_outside_emails
from backend.usage_limit import USAGE_LIMITED_STATUS, classify_usage_limit

_log = logging.getLogger("nabla.harness_probe")

# 프로브가 던지는 질문. 짧고, 답을 기계가 판정할 수 있고, 도구를 안 쓰게 만든다.
PROBE_TOKEN = "NABLA_PROBE_OK"
PROBE_TASK = f"Reply with exactly this and nothing else:\n{PROBE_TOKEN}"
# 답 표시용 정리 — 앞의 불릿·마크다운 표식·백틱을 벗긴다. kimi 의 stream-json 텍스트 조각은
# `• NABLA_PROBE_OK` 로 오고(검토 루프 3 #6), 판정은 토큰 포함 여부라 표시만 손본다.
_ANSWER_LEAD = re.compile(r"^[\s•·\-\*>#`|]+")
# 장식 가운데 메일 로컬 부분에도 드는 글자(RFC 5322 atext) - 바로 뒤 낱말이 주소면 그 낱말에 붙은 이 글자들은 주소의 일부다(D703).
# `#@example.test` 의 `#` 을 벗기면 `@example.test` 만 남아 화면이 주소로 못 알아보고 가리지 않는다
_LOCAL_LEAD = re.compile(r"[\-\*#`|]+$")


def _strip_lead(line: str) -> str:
    lead = _ANSWER_LEAD.match(line)
    if not lead:
        return line
    rest = line[lead.end():]
    words = rest.split(None, 1)
    keep = _LOCAL_LEAD.search(lead.group(0)) if words and "@" in words[0] else None
    return (keep.group(0) if keep else "") + rest


def _clean_answer(text: str, token: str = PROBE_TOKEN) -> str:
    """프로브 답 한 줄 — 토큰이 든 첫 줄을 고르고 앞뒤 장식을 벗긴다. 토큰이 없으면 첫 줄. 주소에 붙은 장식 글자는 남긴다."""
    lines = [ln for ln in (text or "").splitlines() if ln.strip()]
    pick = next((ln for ln in lines if token in ln), lines[0] if lines else "")
    return _strip_lead(pick).strip().rstrip("`*").strip()


_CONTROL = re.compile(r"[\x00-\x1f\x7f]+")


def _quoted(text: str) -> str:
    r"""에이전트 답 조각을 따옴표에 넣어 한 줄로 싣는다(D703). `!r` 는 역슬래시를 겹쳐 써서 따옴표 로컬 부분(`"review-owner\"workspace! test"@…`)을
    `\\"` 로 깨뜨리고, 화면은 그 뒤쪽만 주소로 집어 앞머리(`review-owner`)를 가림 밖에 둔다. 줄바꿈 · 제어 글자만 빈칸 하나로 바꾸고 나머지는 그대로 싣는다."""
    return '"' + _CONTROL.sub(" ", text) + '"'

HELP_TIMEOUT = 20.0
CALL_TIMEOUT = 90.0

# 후보 하나 = (argv 꼬리, 근거를 찾는 방법). `{prompt}` 는 external 어댑터의 자리표시자다.
#
# ⚠️ 순서가 뜻을 갖는다 — 위가 먼저 시도된다. 좁은 것(서브커맨드)이 넓은 것(맨 위치 인자)
#    보다 앞이다: 맨 위치 인자는 거의 모든 CLI 가 뭔가로 받아들여서, 먼저 두면 엉뚱한
#    해석이 통과해 버린다.
#
# 힌트 어휘는 **실측으로 넓혔다.** 처음엔 `message|prompt|task|query` 뿐이었는데
# `codex exec   Run Codex non-interactively` 를 놓쳤다(2026-08-26 실측) — 그 줄은 무엇을
# 받는지가 아니라 **어떻게 도는지**로 자기를 설명한다. 둘 다 헤드리스의 근거다.
_SUBCOMMAND_HINT = re.compile(
    r"\b(message|messages|prompt|task|query|instruction"
    r"|non-?interactive(?:ly)?|headless|one[- ]shot|batch mode)\b", re.I)

_FLAG_CANDIDATES: tuple[tuple[str, ...], ...] = (
    ("--print", "{prompt}"),
    ("--prompt", "{prompt}"),
    ("--message", "{prompt}"),
    ("--non-interactive", "{prompt}"),
    ("--headless", "{prompt}"),
    ("-p", "{prompt}"),
    ("-q", "{prompt}"),
)

_SUBCOMMANDS = ("run", "exec", "chat", "ask", "prompt", "query")


class ProbeError(ValueError):
    """호출측이 400 으로 매핑한다."""


async def _help_text(command: str) -> str:
    """`--help` 는 안전하다. 실패하면 `-h` 로 한 번 더 — 둘 다 안 되면 빈 문자열.

    cwd 도 홈 트리 밖의 스크래치다 — Windows 의 `%TEMP%` 는 홈 안이라 처음 만나는 CLI 가 조상의 개인
    컨텍스트를 읽을 수 있다(불변식 7, A-14)."""
    with isolation.scratch_workspace("probe-help") as cwd:
        for flag in ("--help", "-h"):
            try:
                res = await run_cli([command, flag], cwd=cwd, env=_plain_env(command), timeout=HELP_TIMEOUT)
            except (OSError, ValueError):
                continue
            text = (res.stdout or "") + (res.stderr or "")
            if text.strip():
                return text
    return ""


def candidates(help_text: str) -> list[list[str]]:
    """도움말에서 **근거가 있는** 후보만 만든다. 근거가 없으면 시도하지 않는다.

    맨 위치 인자(`<cmd> "<질문>"`)는 언제나 마지막 후보다 — 근거를 요구하지 않는 유일한
    형태라서다. dsh·pi·prime-agent 가 그 모양이고, 도움말에 근거가 하나도 없으면 그것이
    남은 유일한 해석이다.
    """
    out: list[list[str]] = []
    low = help_text.lower()

    # 1) 서브커맨드 — 그 줄이 **명령 목록의 줄**이고 메시지를 말할 때만.
    #
    # ⚠️ 조건 셋이 다 필요하다. 느슨하게 걸었더니 `--prompt   prompt to use` 라는 **옵션
    #    줄**에서 `prompt` 를 서브커맨드로 뽑아냈다(2026-08-26, opencode 실측). 옵션은
    #    서브커맨드가 아니다 — 그걸로 후보를 만들면 남의 CLI 에 없는 명령을 던지게 된다.
    for line in help_text.splitlines():
        stripped = line.strip()
        if stripped.startswith("-"):
            continue                              # 옵션 줄이다
        for sub in _SUBCOMMANDS:
            m = re.search(rf"\b{re.escape(sub)}\b", stripped)
            if not m:
                continue
            hint = _SUBCOMMAND_HINT.search(stripped)
            if not hint or hint.start() < m.end():
                continue                          # 설명이 토큰 **뒤에** 와야 명령 목록이다
            cand = [sub, "{prompt}"]
            if cand not in out:
                out.append(cand)

    # 2) 플래그 — 도움말에 그 토큰이 있을 때만.
    for cand in _FLAG_CANDIDATES:
        flag = cand[0]
        if re.search(rf"(^|[\s,])({re.escape(flag)})([\s,=]|$)", low, re.M):
            if list(cand) not in out:
                out.append(list(cand))

    out.append(["{prompt}"])          # 맨 위치 인자 — 언제나 마지막
    return out


def _looks_like_help(text: str) -> bool:
    """도움말을 뱉고 종료코드 0 으로 끝나는 CLI 가 흔하다. 답으로 세면 안 된다."""
    head = "\n".join(text.strip().splitlines()[:6]).lower()
    return ("usage:" in head or "commands:" in head
            or head.startswith("options:") or "--help" in head)


def _diagnose(attempts: list[dict[str, Any]], help_text: str) -> str:
    """왜 못 찾았나를 한 줄로. **"못 찾았다"만 내면 다음에 뭘 할지 알 수 없다.**"""
    joined = " ".join(str(a.get("why") or "") for a in attempts)
    if probe_auth_hint(joined):
        return ("the CLI is installed but does not look logged in — sign in with it "
                "once, then probe again")
    if not help_text.strip():
        return "the CLI printed no help, so there was nothing to base a guess on"
    return ("no argv shape answered the probe — this CLI may have no one-shot mode. "
            "It can still be used through a terminal session.")


def _diagnose_single(attempts: list[dict[str, Any]]) -> str:
    """로스터 프로브(한 번 호출)의 실패 한 줄 — 후보를 하나만 돌렸으니 "어떤 모양도 답하지 않았다" 고 말하지 않는다.

    로그인 실패는 `_diagnose` 의 로그인 안내를 그대로 쓴다. 그 밖에는 실패의 갈래만 붙이고 다음 행동(명령 인자 확인)을 말한다 —
    다른 후보를 이어 부르지 않는 것이 이 프로브의 약속이다(한 번의 실제 호출).
    ⚠️ CLI 의 원문(stderr · 답 조각)은 싣지 않는다 — 이 줄은 `last_probe.warnings` 로 로컬 상태 파일에
    남는다(계정 · 경로가 든 오류 문장이 커밋된다). 원문은 응답의 `attempts` 에만 있다.
    """
    joined = " ".join(str(a.get("why") or "") for a in attempts)
    if probe_auth_hint(joined):
        return _diagnose(attempts, "")
    last = next((a for a in reversed(attempts) if not a.get("ok")), {})
    why = str(last.get("why") or "")
    if why in ("timed out", "printed its help instead of answering"):
        kind = why
    elif why.startswith("answered without the token"):
        kind = "answered without the token"
    elif "rc" not in last:
        kind = "could not start"                  # 프로세스를 못 띄웠다 — 그 시도 기록에는 종료 코드가 없다(_Runner.run)
    elif last.get("rc"):
        kind = "stopped with an error"
    else:
        kind = "no answer"
    return f"Probe failed ({kind}). Check agent settings and try again."


# ══════════════════════════════════════════════════════════════════════════
# 로스터 에이전트 프로브 — 실제 모델 호출 하나로 headless 응답만 잰다
# ══════════════════════════════════════════════════════════════════════════
#
# 가족별 정형과 선언된 argv 에서 후보 하나를 골라 딱 한 번 부른다. 실패해도 다른 후보를
# 이어 부르지 않는다. stream·resume 은 이 호출로 검증할 수 없으므로 기존 실측을 보존한다.
#
# ⚠️ 격리는 어댑터와 **같은 손잡이**를 쓴다(불변식 7 · D20 · D52 · D89). 프로브가 실홈으로
#    돌면 그 CLI 가 개인 CLAUDE.md·스킬·MCP 를 물고 답한다 — 그 답으로 argv 를 굳히면
#    실행 때와 다른 조건에서 잰 것이 된다.

import json
from datetime import datetime

# 자리표시자 — argv 꼬리 안에서 실행 직전에 치환된다. 문자열 분해는 하지 않는다(D62).
#   {prompt}   질문 · {session} 재개 토큰 · {cwd} 작업 폴더 · {outfile} 답 파일 ·
#   {emptydir} 빈 디렉터리(kimi --skills-dir 용)
RESUME_TOKEN = "PINEAPPLE"

# 가족 = 명령 이름으로 고른다. 각 항목의 꼬리는 **command 뒤 argv 전체**(격리·권한 플래그 포함)이고
# `canonical` 이 manifest 에 굳는 의미 부분이다 — 실제 돌린 꼬리는 `measured_with` 로 같이 남긴다.
# 권한은 전부 읽기 전용 단이다: 프로브는 도구가 필요 없고, 처음 만나는 CLI 에 쓰기 권한을
# 주는 것은 우리가 고를 일이 아니다.
_CLAUDE_FLAGS = ["--permission-mode", "plan"]
_CODEX_FLAGS = ["--skip-git-repo-check", "--sandbox", "read-only", "-o", "{outfile}"]
_GROK_FLAGS = ["--no-alt-screen", "--permission-mode", "plan"]
_AGY_FLAGS = ["--disable-slash-commands", "--print-timeout", "120s", "--add-dir", "{cwd}"]

FAMILIES: dict[str, dict[str, Any]] = {
    "cursor": {
        # 새 스크래치만 신뢰하며 읽기 전용 ask 모드로 한 번 답한다. 플래그는 2026.10.01 CLI 도움말로 확인했다.
        "canonical": ["--model", "auto", "--print", "--trust", "{prompt}"],
        "headless": [["--model", "auto", "--print", "--mode", "ask", "--trust", "{prompt}"]],
        "format": "text", "env": None,
    },
    "claude": {
        "canonical": ["-p", "{prompt}"],
        "headless": [_CLAUDE_FLAGS + ["--no-session-persistence", "-p", "{prompt}"]],
        "format": "text",
        "stream": {"format": "claude-stream-json",
                   "args": ["--output-format", "stream-json", "--verbose",
                            "--include-partial-messages"]},
        # 세션을 남겨야 하므로 --no-session-persistence 없이, stream-json 으로 session_id 를 읽는다
        "session_start": _CLAUDE_FLAGS + ["-p", "{prompt}"],
        "resume": [{"args": _CLAUDE_FLAGS + ["--resume", "{session}", "-p", "{prompt}"],
                    "canonical": ["--resume", "{session}", "-p", "{prompt}"],
                    "token_path": "session_id"}],
        "env": "claude",
    },
    "codex": {
        "canonical": ["exec", "{prompt}"],
        "headless": [["exec"] + _CODEX_FLAGS + ["{prompt}"]],
        "format": "codex-outfile",
        "stream": {"format": "codex-jsonl", "args": ["--json"]},
        "session_start": ["exec"] + _CODEX_FLAGS + ["{prompt}"],
        # 실측(2026-09-03): resume 도 --skip-git-repo-check 가 없으면 "Not inside a trusted
        # directory" 로 거부한다. exec 와 같은 격리 플래그를 받는다(`codex exec resume --help`).
        "resume": [{"args": ["exec", "resume", "--skip-git-repo-check", "{session}", "{prompt}"],
                    "canonical": ["exec", "resume", "{session}", "{prompt}"],
                    "token_path": "thread_id"}],
        "env": "codex",
    },
    "kimi": {
        "canonical": ["-p", "{prompt}"],
        "headless": [["-p", "{prompt}"]],
        "format": "text",
        "stream": {"format": "kimi-stream-json", "args": ["--output-format", "stream-json"]},
        "session_start": ["-p", "{prompt}"],
        "resume": [{"args": ["-S", "{session}", "-p", "{prompt}"],
                    "canonical": ["-S", "{session}", "-p", "{prompt}"],
                    "token_path": "session_id"},
                   # print 모드가 세션 id 를 안 알려 주면 "같은 작업 폴더의 직전 세션" 으로 잇는다
                   {"args": ["-c", "-p", "{prompt}"],
                    "canonical": ["-c", "-p", "{prompt}"], "token_path": "cwd"}],
        "env": "kimi",
    },
    "grok": {
        "canonical": ["-p", "{prompt}"],
        "headless": [_GROK_FLAGS + ["--output-format", "json", "-p", "{prompt}"]],
        "format": "grok-json",
        # Messages wire 형식 — claude 의 stream-json 과 같은 모양이다(2026-09-28 실측, grok 1.0.13). 옛 선언
        # (`grok-acp-ndjson` · `streaming-json`)은 ACP 의 `session/update` 줄을 기다렸는데 그 형식은 지금 `type` 태그가
        # 붙은 다른 이벤트를 낸다 — 2026-09-27 프로브가 "not readable here" 로 떨어진 까닭이다(D130).
        "stream": {"format": "grok-messages-json", "args": ["--output-format", "streaming-messages-json"]},
        "session_start": _GROK_FLAGS + ["--output-format", "json", "-p", "{prompt}"],
        "resume": [{"args": _GROK_FLAGS + ["--output-format", "json", "--resume", "{session}",
                                           "-p", "{prompt}"],
                    "canonical": ["--resume", "{session}", "-p", "{prompt}"],
                    "token_path": "sessionId"}],
        "env": "grok",
    },
    "hermes": {
        "canonical": ["-z", "{prompt}"],
        "headless": [["-z", "{prompt}"]],
        "format": "text",
        "stream": {"format": "hermes-text", "args": []},
        "session_start": ["-z", "{prompt}"],
        # `-z` 는 세션 id 를 안 찍는다. 대신 hermes 는 작업 폴더별 최근 세션을 안다 —
        # `--in <dir> --resume latest` 가 그 문이다(`hermes --help` 실측).
        "resume": [{"args": ["--in", "{cwd}", "--resume", "latest", "-z", "{prompt}"],
                    "canonical": ["--in", "{cwd}", "--resume", "latest", "-z", "{prompt}"],
                    "token_path": "cwd"},
                   {"args": ["-c", "-z", "{prompt}"], "canonical": ["-c", "-z", "{prompt}"],
                    "token_path": "last"}],
        "env": None,
    },
    "opencode": {
        "canonical": ["run", "{prompt}"],
        "headless": [["run", "{prompt}"]],
        "format": "text",
        "stream": {"format": "opencode-json", "args": ["--format", "json"]},
        "session_start": ["run", "{prompt}"],
        "resume": [{"args": ["run", "-s", "{session}", "{prompt}"],
                    "canonical": ["run", "-s", "{session}", "{prompt}"],
                    "token_path": "sessionID"},
                   {"args": ["run", "-c", "{prompt}"], "canonical": ["run", "-c", "{prompt}"],
                    "token_path": "last"}],
        "env": None,
    },
    "dsh": {
        # 선언된 argv(프로필·패치)만 쓴다 — dsh 는 프로필 밖 headless 형태가 없다(D104).
        "canonical": None, "headless": [], "format": "text",
        "stream": {"format": "dsh-text", "args": []},
        "session_start": None, "resume": [], "env": None,
    },
    "agy": {
        "canonical": ["-p", "{prompt}"],
        "headless": [["-p", "{prompt}"] + _AGY_FLAGS],
        "format": "text",
        "stream": {"format": "agy-stream-json", "args": ["--output-format", "stream-json"]},
        "session_start": ["-p", "{prompt}"] + _AGY_FLAGS,
        "resume": [{"args": ["--conversation", "{session}", "-p", "{prompt}"] + _AGY_FLAGS,
                    "canonical": ["--conversation", "{session}", "-p", "{prompt}"],
                    "token_path": "conversation_id"},
                   {"args": ["-c", "-p", "{prompt}"] + _AGY_FLAGS,
                    "canonical": ["-c", "-p", "{prompt}"], "token_path": "last"}],
        "env": "agy",
    },
    # 아래 셋은 카탈로그에 실측 argv 가 없어 터미널(pty) 편으로만 들어오는 CLI 다(D518). 꼴은 이 PC 에 깔린 판의 `--help` 원문에서만 읽었다
    # (2026-10-28 — devin · droid · prime-agent). 가족이 없으면 Test 는 도움말 짐작의 첫 후보 하나로 끝난다(위 `probe_agent_async` 는 한 번만
    # 부른다) — 가족은 그 한 번이 그 CLI 의 문서가 적은 꼴이고 읽기 전용 단이게 한다. 스트림 · 재개는 재지 않았으니 선언하지 않는다(dsh 와 같은 빈 칸).
    "devin": {
        # `-p, --print` 는 비대화형이다. 권한 기본 `auto` 는 읽기 전용 도구만 자동 승인한다(프로브는 그 단을 명시한다).
        # ⚠️ Devin 의 작업 폴더 신뢰 검사는 끄지 않는다 — owner 결정(2026-10-29, D518). 도움말이 "Non-interactive (print) mode cannot
        # show the trust prompt and fails in an untrusted directory; pass --respect-workspace-trust false to skip the check" 라고 적지만
        # 그 플래그는 실행 선언에도 프로브에도 넣지 않는다(cursor 의 `--trust` 와 다른 결정이다). 그래서 Test 의 새 스크래치 — 신뢰한 적
        # 없는 폴더 — 에서는 Devin 이 스스로 거절하고, Devin 은 사람이 Devin 에서 신뢰한 폴더에서 돈다.
        "canonical": ["-p", "{prompt}"],
        "headless": [["--permission-mode", "auto", "-p", "{prompt}"]],
        "format": "text", "stream": None, "session_start": None, "resume": [], "env": None,
    },
    "droid": {
        # `droid exec [prompt]` — "Run non-interactively (for scripts/automation)". 플래그 없는 exec 는 도움말의 Autonomy Levels 에서
        # DEFAULT "Read-only mode" 다 — 프로브에도 실행에도 쓰기 권한을 따로 주지 않는다.
        "canonical": ["exec", "{prompt}"],
        "headless": [["exec", "{prompt}"]],
        "format": "text", "stream": None, "session_start": None, "resume": [], "env": None,
    },
    "prime-agent": {
        # `-p, --print` — "Print a response and exit". `--no-session`("Do not save the session")은 프로브가 저장 세션을 남기지 않게만
        # 붙인다 — 실행 선언에는 남기지 않는다(세션은 그 CLI 의 것이다).
        "canonical": ["-p", "{prompt}"],
        "headless": [["--no-session", "-p", "{prompt}"]],
        "format": "text", "stream": None, "session_start": None, "resume": [], "env": None,
    },
}


def family_of(command: str) -> str:
    """명령 이름 → 가족. 모르면 `""` — 그때는 도움말 기반 후보(`candidates`)로 떨어진다."""
    # 호스트 중립 — POSIX 의 Path 는 백슬래시를 구분자로 안 봐서 `C:\...\grok.CMD` 가 통째로 이름이 된다
    # (CI ubuntu 러너에서 2026-09-03 실측). 양쪽 구분자를 다 자른다.
    base = re.split(r"[\\/]", command or "")[-1].lower()
    for suf in (".exe", ".cmd", ".bat", ".ps1"):
        if base.endswith(suf):
            base = base[: -len(suf)]
    if base == "cursor-agent":
        base = "cursor"
    return base if base in FAMILIES else ""


def _family_env(kind: Optional[str], doc: Optional[dict] = None) -> dict[str, str]:
    """프로브의 계정 선택을 공용 격리 환경에 넘긴다."""
    from backend.accounts import store as accounts

    account = accounts.effective(doc) if doc and accounts.launch_env(doc) else None
    chosen = Path(account["config_dir"]) if account and account["vendor"] == kind else None
    instance = accounts.isolated_instance({"id": "probe"}, chosen) if chosen is not None else None
    if kind in isolation.SOURCE_ENV_FAMILIES:
        # Hermes · OpenCode(D721)는 실제 프로필을 그 에이전트의 env 선언과 프로필 플래그에서 찾는다 - 실행 어댑터와 같은 홈이다. 이 PC 에서 찾은 에이전트는 사람의 홈에서
        # 돌므로 시험도 거기서 한다. OpenCode 2 의 로그인은 데이터베이스에만 있어 격리 홈에 이어지지 않는다 - 잘 도는 것을 로그인이 없다고 했다(2.6.7 실측)
        from backend import roster
        from backend.executor.adapters import external_cli

        env = clean_env()
        cli = (_model_entry_of(doc) or {}).get("cli") if doc else None
        cli = cli if isinstance(cli, dict) else {}
        for declared in (cli.get("env"), ((doc or {}).get("engine") or {}).get("env")):
            env.update({k: v for k, v in (declared.items() if isinstance(declared, dict) else ())
                        if isinstance(k, str) and isinstance(v, str) and "{" not in v})
        if doc is None or roster.default_harness_mode(doc) != isolation.INHERIT:
            profile = roster.hermes_profile_of_agent(doc) if kind == "hermes" and doc else None
            env = isolation.isolation_env(kind, env=env, argv=["--profile", profile] if profile else None, instance="probe")
        return {**env, **external_cli.own_definition(cli)}
    return isolation.isolation_env(kind, real=chosen, instance=instance)


def _plain_env(command: str) -> dict[str, str]:
    """도움말(`_help_text`)의 환경 — 격리 없는 clean_env 다. agy 와 grok 가족이면 어댑터처럼
    자기 업데이트를 끈다(S19, `cli_common.agy_env` — 업데이터가 새 콘솔 창을 띄운다 · D862, `cli_common.grok_env`)."""
    env = clean_env()
    family = family_of(command)
    return agy_env(env) if family == "agy" else grok_env(env) if family == "grok" else env


def _fill(tail: list[str], **vals: str) -> list[str]:
    """꼬리의 자리표시를 한 번에 치환한다(어댑터와 같은 규칙 — 넣은 값 안의 `{…}` 는 다시 훑지 않는다, A-9)."""
    from backend.executor.adapters.base import substitute_placeholders

    return [substitute_placeholders(a, vals) for a in tail]


def _json_lines(stdout: str) -> list[Any]:
    objs: list[Any] = []
    for ln in (stdout or "").splitlines():
        ln = ln.strip()
        if not ln or ln[0] not in "{[":
            continue
        try:
            objs.append(json.loads(ln))
        except json.JSONDecodeError:
            continue
    if not objs:
        try:
            whole = json.loads((stdout or "").strip())
            objs = whole if isinstance(whole, list) else [whole]
        except (json.JSONDecodeError, ValueError):
            pass
    return objs


def _texts(o: Any, out: list[str], depth: int = 0) -> None:
    """`text` 키의 문자열을 등장 순서대로 모은다(ACP·opencode·agy 청크용)."""
    if depth > 8:
        return
    if isinstance(o, dict):
        for k, v in o.items():
            if k == "text" and isinstance(v, str):
                out.append(v)
            else:
                _texts(v, out, depth + 1)
    elif isinstance(o, list):
        for v in o:
            _texts(v, out, depth + 1)


def final_text(fmt: str, stdout: str, *, outfile: Optional[Path] = None) -> str:
    """형식별 최종 답. 파싱이 안 되면 빈 문자열 — 호출측이 실패로 센다."""
    fmt = fmt or "text"
    if fmt in ("text", "hermes-text", "opencode-text", "dsh-text"):
        return strip_ansi(stdout or "").strip()
    if fmt == "codex-outfile":
        if outfile is not None and outfile.is_file():
            return outfile.read_text(encoding="utf-8", errors="replace").strip()
        return strip_ansi(stdout or "").strip()
    objs = _json_lines(stdout)
    if fmt == "grok-json":
        for o in objs:
            if isinstance(o, dict) and isinstance(o.get("text"), str):
                return o["text"].strip()
        return ""
    if fmt in ("claude-stream-json", "grok-messages-json"):
        last = ""
        for o in objs:
            if not isinstance(o, dict):
                continue
            if o.get("type") == "result" and isinstance(o.get("result"), str):
                return o["result"].strip()
            if o.get("type") == "assistant":
                for b in ((o.get("message") or {}).get("content") or []):
                    if isinstance(b, dict) and b.get("type") == "text" and b.get("text"):
                        last = str(b["text"]).strip()
        return last
    if fmt == "codex-jsonl":
        last = ""
        for o in objs:
            if not isinstance(o, dict):
                continue
            item = o.get("item") if isinstance(o.get("item"), dict) else None
            if item and item.get("type") == "agent_message" and isinstance(item.get("text"), str):
                last = item["text"].strip()
            elif o.get("type") in ("agent_message", "message") and isinstance(o.get("text"), str):
                last = o["text"].strip()
        if not last and outfile is not None and outfile.is_file():
            last = outfile.read_text(encoding="utf-8", errors="replace").strip()
        return last
    if fmt == "kimi-stream-json":
        last = ""
        for o in objs:
            if not isinstance(o, dict) or o.get("role") != "assistant":
                continue
            c = o.get("content")
            parts = [c] if isinstance(c, str) else [
                str(b["text"]) for b in (c or []) if isinstance(b, dict)
                and b.get("type") == "text" and b.get("text")]
            joined = "".join(parts).strip()
            if joined:
                last = joined
        return last
    if fmt == "agy-stream-json":
        # 2026-09-07 실측(agy 1.1.27, `--output-format stream-json`): NDJSON, 줄마다 {"event": …}.
        # 최종 답은 event=result 의 result.response, 도중 조각은 event=step_update 의
        # step_update.text_delta(step_type=agent_response). `type`·`text` 키가 없어 범용 갈래가 못 읽었다 —
        # 그래서 15:44 프로브가 성공인데 "did not parse" 경고를 남겼다(S7).
        deltas: list[str] = []
        for o in objs:
            if not isinstance(o, dict):
                continue
            if o.get("event") == "result":
                res = o.get("result") if isinstance(o.get("result"), dict) else {}
                if isinstance(res.get("response"), str) and res["response"].strip():
                    return res["response"].strip()
            su = o.get("step_update") if isinstance(o.get("step_update"), dict) else None
            if su and su.get("step_type") == "agent_response" and isinstance(su.get("text_delta"), str):
                deltas.append(su["text_delta"])
        return "".join(deltas).strip()
    if fmt == "grok-acp-ndjson":
        chunks: list[str] = []
        for o in objs:
            if not isinstance(o, dict):
                continue
            params = o.get("params") if isinstance(o.get("params"), dict) else {}
            upd = params.get("update") if isinstance(params.get("update"), dict) else {}
            if upd and str(upd.get("sessionUpdate", "")).startswith("agent_message"):
                _texts(upd.get("content"), chunks)
            elif isinstance(o.get("text"), str):
                chunks.append(o["text"])
        return "".join(chunks).strip()
    # opencode-json · 그 밖의 JSON 스트림 — text 조각을 전부 잇는다(agy 는 위의 전용 갈래에서 돌아온다, S7).
    chunks = []
    for o in objs:
        if isinstance(o, dict) and o.get("type") == "result" and isinstance(o.get("result"), str):
            return o["result"].strip()
        _texts(o, chunks)
    return "".join(chunks).strip()


def _model_entry_of(doc: dict[str, Any]) -> Optional[dict[str, Any]]:
    return roster.model_entry(doc)


def _declared_tail(doc: dict[str, Any]) -> Optional[list[str]]:
    """models.json 의 external 선언(`cli.args`)이나 manifest 자체의 `engine.args` — 이미 도는
    것으로 알려진 꼬리라 첫 후보가 된다."""
    engine = doc.get("engine") or {}
    if isinstance(engine.get("args"), list) and engine["args"]:
        return list(engine["args"])
    cli = (_model_entry_of(doc) or {}).get("cli") or {}
    if isinstance(cli.get("args"), list) and cli["args"]:
        return list(cli["args"])
    return None


def _command_of(doc: dict[str, Any]) -> str:
    return roster.command_of(doc) or ""


def _prefix_of(declared: Optional[list[str]], canonical: Optional[list[str]]) -> list[str]:
    """선언된 꼬리가 가족의 정형으로 끝나면 그 앞부분(`--profile personal` 같은 것)을 모든
    후보에 앞세운다. 그렇지 않으면 선언은 선언대로 첫 후보가 될 뿐이다."""
    if not declared or not canonical:
        return []
    n = len(canonical)
    if len(declared) > n and declared[-n:] == canonical:
        return declared[:-n]
    return []


class _Runner:
    """한 에이전트 프로브의 실행 문맥 — 작업 폴더·환경·자리표시자 값을 한 번만 만든다."""

    def __init__(self, command: str, kind: str, workspace: Path, doc: Optional[dict] = None):
        self.command = isolation.grok_binary(command) if kind == "grok" else command      # 실행 어댑터와 같은 판을 잰다(D862)
        self.kind = kind
        self.workspace = workspace
        self.env = _family_env(kind or None, doc)
        self.outfile = workspace / "probe_last.txt"
        emptydir = workspace / "skills-none"
        emptydir.mkdir(exist_ok=True)
        self.vals = {"cwd": str(workspace), "outfile": str(self.outfile),
                     "emptydir": str(emptydir)}
        self.isolation_args = isolation.isolation_args(
            kind, skills_dir="{emptydir}", codex_skill_config="{codex_skill_config}")
        if kind == "codex":
            self.vals["codex_skill_config"] = isolation.isolated_codex_skill_config()
        self.attempts: list[dict[str, Any]] = []

    def raw(self, argv: list[str], *, cwd: Optional[Path] = None, timeout: float = 60.0) -> str:
        """명령 kind 의 세션 저장소 리더(hermes `sessions list`·opencode `export`)용 원시 서브프로세스 — 모델 호출이
        아니고 같은 격리 env 로 돈다. 실패는 빈 문자열."""
        return answer_source._run_command(argv, cwd=cwd or self.workspace, timeout=timeout, env=self.env)

    async def run(self, tail: list[str], *, prompt: str, session: str = "",
                  fmt: str = "text", want: str, label: str) -> tuple[bool, str, Any]:
        """(통과, 최종 답, ProcResult). 판정 = 최종 답에 want 가 있는가."""
        # 선언된 argv도 같은 방어를 건다. 위치 인자와 옵션 종료자 앞에 넣고 프롬프트 옵션의 값은 붙여 둔다.
        index = next((i for i, arg in enumerate(tail) if arg == "--" or "{prompt}" in arg), len(tail))
        if index and index < len(tail) and tail[index - 1] in ("-p", "--prompt"):
            index -= 1
        tail = [*tail[:index], *self.isolation_args, *tail[index:]]
        argv = [self.command] + _fill(tail, prompt=prompt, session=session, **self.vals)
        if self.outfile.exists():
            self.outfile.unlink()
        try:
            argv, env = await opencode_cli.launch_async(argv, self.env, self.workspace)
        except ValueError as error:
            raise ProbeError(str(error)) from error
        try:
            res = await run_cli(argv, cwd=self.workspace, env=env, timeout=CALL_TIMEOUT)
        except (OSError, ValueError, _winexec.UnsafeShimError) as e:
            _log.warning(
                "harness probe could not start (step=%s, %s): %s",
                label, type(e).__name__, api_errors.redact_log_text(str(e)),
            )
            self.attempts.append({"step": label, "args": tail, "ok": False, "why": "could not start"})
            return False, "", None
        text = final_text(fmt, res.stdout, outfile=self.outfile)
        raw_why = ""
        if res.timed_out:
            why = "timed out"
        elif _looks_like_help(res.stdout):
            why = "printed its help instead of answering"
        elif want.lower() not in text.lower():
            raw_why = (f"answered without the token: {_quoted(clip_outside_emails(text, 120))}" if text
                       else clip_outside_emails((res.stderr or "").strip() or "no answer", 200))
            _log.warning(
                "harness probe attempt failed (step=%s, rc=%s): %s",
                label, res.returncode, api_errors.redact_log_text(raw_why),
            )
            raw_combined = "\n".join(filter(None, [res.stderr, res.stdout, text, raw_why]))
            ul_hint = classify_usage_limit(raw_combined, provider=self.kind or None)
            if probe_auth_hint(raw_why) or probe_auth_hint(res.stderr or ""):
                why = "sign-in required"
            elif ul_hint is not None:
                why = "usage limit reached"
            elif text:
                why = "answered without the token"
            elif res.returncode:
                why = "stopped with an error"
            else:
                why = "no answer"
        else:
            self.attempts.append({"step": label, "args": tail, "ok": True,
                                  "seconds": round(res.duration, 1)})
            return True, text, res
        attempt_rec: dict[str, Any] = {
            "step": label, "args": tail, "ok": False, "why": why,
            "rc": res.returncode,
        }
        raw_combined = "\n".join(filter(None, [res.stderr, res.stdout, text, raw_why, why]))
        ul = classify_usage_limit(raw_combined, provider=self.kind or None)
        if ul is not None:
            ul["message"] = "Usage limit reached. Try again later."
            attempt_rec["usage_limit"] = ul
        self.attempts.append(attempt_rec)
        return False, text, res


def _resolve_probe_email(doc: dict[str, Any]) -> Optional[str]:
    try:
        from backend import usage
        ident = usage.agent_identity(doc)
        if isinstance(ident, dict) and isinstance(ident.get("email"), str) and ident["email"].strip():
            return ident["email"].strip()
    except Exception:
        pass
    return None


def _persisted_usage_limit(ul: dict[str, Any]) -> dict[str, Any]:
    """Return a clean usage_limit dict safe for git-tracked roster JSON (no personal email or raw CLI text)."""
    return {
        "status": USAGE_LIMITED_STATUS,
        "label": ul.get("label"),
        "label_en": ul.get("label_en"),
        "provider": ul.get("provider"),
        "kind": ul.get("kind"),
        "resets_at": ul.get("resets_at"),
    }


#: Agents 의 Probe 의 종량 비용 문(Nebula N1 design §6.8) - 벤더 CLI 는 한 호출의 지출 상한을 구할 수 없어, 구독 · 로컬이 아니면 부르기 전에 거절한다. `None` 이면 문이 걸리지 않은 것이다.
COST_DOOR: Any = spend_diagnostic


async def probe_agent_async(agent_id: str) -> dict[str, Any]:
    """로스터 한 편을 한 번만 부른다. headless 응답만 재고 추가 후보·stream·resume 호출은 하지 않는다."""
    doc = roster.get_agent(agent_id)
    if doc is None:
        raise KeyError(agent_id)
    from backend import repository_edit

    doc["base_version"] = repository_edit.version_of(doc)
    if doc.get("runtime") in roster.HTTP_RUNTIMES:
        raise ProbeError("HTTP agents are not probed with argv — check the endpoint instead")
    if doc.get("schema") == roster.SPEC_VERSION:
        # Builder Studio 에이전트(D195)는 자기 실행 선언이 없다 — 계정의 기반 등록을 잰다
        raise ProbeError("Agents built in Studio run on an installed agent — probe that agent instead")
    entry = await asyncio.to_thread(_model_entry_of, doc)
    if entry is not None and model_catalog.endpoint_of(entry) is not None:
        # 프로브는 하네스를 그대로 띄워 잰다 — 끝점의 주소 · 키가 없고 구독 로그인으로 돌아 이 에이전트를 재는 것이 아니게 된다.
        # 비용 문보다 먼저다 - 과금을 선언해도 열리지 않는 거절이라, 비용 문의 "과금을 선언하라" 안내를 먼저 받으면 막다른 길을 두 번 겪는다
        raise ProbeError("This agent runs through a custom endpoint — a probe would start the harness with the vendor's own sign-in. "
                         "Try it from Chat or a team node")
    if COST_DOOR is not None:
        refused = await asyncio.to_thread(COST_DOOR.agent_refusal, doc, entry)
        if refused:
            raise ProbeError(refused)
    if entry is not None and entry.get("adapter") == "acp":
        return await _probe_acp(doc, entry)
    command = _command_of(doc)
    if not command:
        raise ProbeError("Agent is not configured. Check agent settings.")
    if not harness_catalog.installed_path(command):
        _log.warning("agent probe command missing")
        raise ProbeError("Agent is unavailable. Install it and try again.")

    kind = family_of(command)
    fam = FAMILIES.get(kind) or {}
    declared = _declared_tail(doc)
    prefix = _prefix_of(declared, fam.get("canonical"))
    warnings: list[str] = []
    started = datetime.now()
    out: dict[str, Any] = {"id": agent_id, "command": command, "family": kind or None,
                           "ok": False, "headless": None, "stream": None, "resume": None,
                           "answer_source": None, "answer": None, "warnings": warnings}

    # 후보 꼬리: 선언된 것이 먼저(이미 도는 것), 그다음 가족 정형, 모르는 가족은 도움말 기반.
    cands: list[tuple[list[str], list[str], str]] = []      # (실제 꼬리, 굳힐 canonical, 형식)
    head_fmt = fam.get("format", "text")
    # Cursor 정형을 다시 재는 호출도 ask로 제한한다. 실행 선언에는 이 프로브 전용 모드를 남기지 않는다.
    if declared and (kind != "cursor" or declared != prefix + list(fam["canonical"])):
        cands.append((declared, declared, "text"))
    for tail in fam.get("headless") or []:
        cands.append((prefix + tail, prefix + list(fam["canonical"]), head_fmt))
    if not fam:
        for tail in candidates(await _help_text(command)):
            if all(tail != c[0] for c in cands):
                cands.append((tail, tail, "text"))

    with isolation.scratch_workspace("probe") as workspace:            # 불변식 7
        try:
            rn = await asyncio.to_thread(_Runner, command, kind, workspace, doc)
        except (isolation.grok_settings.Unreadable, opencode_cli.BrokenSettings) as error:      # 사람이 건 제한을 다 옮기지 못했다 - 제한 없이 부르지 않는다(D862 · D721)
            raise ProbeError(str(error)) from error
        passed: Optional[tuple[list[str], list[str]]] = None
        answer = ""
        for tail, canon, fmt in cands[:1]:
            ok, text, _res = await rn.run(tail, prompt=PROBE_TASK, fmt=fmt, want=PROBE_TOKEN,
                                          label="headless")
            if ok:
                passed, answer = (rn.attempts[-1]["args"], canon), text
                break
        out["attempts"] = rn.attempts
        if passed is None:
            out["reason"] = _diagnose_single(rn.attempts) if cands else _diagnose(rn.attempts, "")
            out["seconds"] = round((datetime.now() - started).total_seconds(), 1)
            ul = classify_usage_limit(rn.attempts, provider=kind or None, email=_resolve_probe_email(doc))
            if ul is not None:
                ul["message"] = "Usage limit reached. Try again later."
                out["status"] = USAGE_LIMITED_STATUS
                out["usage_limit"] = ul
            _record_failure(doc, out)
            return out

        tail_used, canon = passed
        out["headless"] = {"args": canon, "measured_with": tail_used,
                           "measured_on": started.date().isoformat()}
        out["answer"] = clip_outside_emails(_clean_answer(answer), 200)

        warnings.append("streaming and resume were not checked - this probe makes one model call")

        out["version"] = await cli_version(rn.command, rn.env, workspace)

    out["ok"] = True
    out["seconds"] = round((datetime.now() - started).total_seconds(), 1)
    out["attempts"] = rn.attempts
    _record_success(doc, out)
    return out


async def _probe_acp(doc: dict[str, Any], entry: dict[str, Any]) -> dict[str, Any]:
    """ACP 에이전트(D135)는 ACP 로 잰다 — argv 후보를 던지지 않는다.

    이 에이전트의 실행 선언은 카탈로그의 `acp` 다. 가족의 headless 후보(`-p {prompt}` …)를 돌리면 **다른 길**을 재서
    manifest 에 굳히게 된다. 그래서 실행과 같은 길(어댑터의 `call`)로 한 번 묻고 토큰이 답에 있는지만 본다. 권한은
    `plan` 이다 — 프로브의 질문은 도구가 필요 없고, 에이전트가 무언가 하려 들면 거절된다.
    manifest 의 `engine.headless`·`stream`·`resume` 은 건드리지 않는다(argv 의 것이다) — 판정과 판만 `last_probe` 에 남긴다.
    응답의 `headless`·`stream`·`resume` 은 화면의 한 줄(`ProbeResult`)이 읽는 모양으로 채운 것이다.
    """
    from backend.executor.adapters import build_adapter
    from backend.executor.adapters.acp_cli import acp_env

    agent_id = str(doc.get("id") or "")
    command = str(entry.get("command") or "").strip()
    if not command:
        raise ProbeError("Agent is not configured. Check agent settings.")
    if not harness_catalog.installed_path(command):
        _log.warning("acp probe command missing (agent=%s): %s", agent_id, api_errors.redact_log_text(command))
        raise ProbeError("Agent is unavailable. Install it and try again.")
    kind = family_of(command)
    started = datetime.now()
    warnings: list[str] = []
    node = {"id": "probe", "model": {"id": entry.get("id")}, "harness_mode": roster.default_harness_mode(doc)}
    isolated = isolation.harness_mode_of(node) == isolation.ISOLATED
    try:
        env = await asyncio.to_thread(acp_env, entry, isolated=isolated)
    except (isolation.grok_settings.Unreadable, opencode_cli.BrokenSettings) as error:
        raise ProbeError(str(error)) from error
    with isolation.scratch_workspace("probe") as workspace:            # 불변식 7
        res = await build_adapter(entry).call(PROBE_TASK, node, Path(workspace), timeout=CALL_TIMEOUT,
                                              permission="plan")
        ran = await asyncio.to_thread(isolation.grok_binary, command) if kind == "grok" and isolated else command
        version = await cli_version(ran, env, Path(workspace))
    facts = (res.native or {}).get("acp") if isinstance(res.native, dict) else None
    facts = facts if isinstance(facts, dict) else {}
    ok = bool(res.ok) and PROBE_TOKEN.lower() in (res.text or "").lower()
    spec = entry.get("acp") if isinstance(entry.get("acp"), dict) else {}
    argv = [str(a) for a in (spec.get("args") or []) if isinstance(a, str)]
    reopen = facts.get("reopen")
    if ok and not reopen:
        warnings.append("resume: the agent cannot reopen a session — sessions will restart each turn")
    raw_acp_error = str(res.error or "")
    raw_acp_source = str(getattr(res, "raw_error", None) or raw_acp_error)
    raw_acp_text = str(res.text or "")
    ul = (
        classify_usage_limit(
            "\n".join(filter(None, [raw_acp_source, raw_acp_error, raw_acp_text])),
            provider=kind or "acp",
            email=_resolve_probe_email(doc),
        )
        if not ok
        else None
    )
    acp_why = ""
    acp_reason = ""
    if not ok:
        if raw_acp_source:
            _log.warning("acp probe failed (agent=%s): %s", agent_id, api_errors.redact_log_text(raw_acp_source))
        if ul is not None:
            ul["message"] = "Usage limit reached. Try again later."
            acp_why = "usage limit reached"
            acp_reason = "Usage limit reached. Try again later."
        elif probe_auth_hint(raw_acp_source):
            acp_why = "sign-in required"
            acp_reason = "Sign in and try again."
        elif "timed out" in raw_acp_source.lower() or "timeout" in raw_acp_source.lower():
            acp_why = "timed out"
            acp_reason = "Probe timed out. Try again."
        elif raw_acp_error:
            acp_why = "stopped with an error"
            acp_reason = "Agent probe failed. Try again."
        else:
            acp_why = "answered without the token"
            acp_reason = "Agent did not respond as expected. Try again."
    out: dict[str, Any] = {
        "id": agent_id, "command": command, "family": kind or None, "transport": "acp", "ok": ok,
        "headless": {"args": argv, "measured_on": started.date().isoformat()} if ok else None,
        "stream": {"format": "acp", "args": []} if ok else None,
        "resume": {"method": reopen} if ok and reopen else None,
        "answer_source": None, "answer": clip_outside_emails(_clean_answer(res.text), 200) if ok else None,
        "warnings": warnings, "attempts": [{"step": "acp", "args": argv, "ok": ok,
                                            **({} if ok else {"why": acp_why})}],
        "seconds": round((datetime.now() - started).total_seconds(), 1),
        "version": version or (facts.get("agent") or {}).get("version"),
    }
    if not ok:
        out["reason"] = acp_reason
        if ul is not None:
            out["status"] = USAGE_LIMITED_STATUS
            out["usage_limit"] = ul
    doc["last_probe"] = {"at": datetime.now().isoformat(timespec="seconds"), "ok": ok, "seconds": out["seconds"],
                         "answer": out["answer"],
                         "warnings": ([] if ok else [out["reason"]]) + warnings}
    if not ok and isinstance(out.get("usage_limit"), dict):
        doc["last_probe"]["status"] = USAGE_LIMITED_STATUS
        doc["last_probe"]["usage_limit"] = _persisted_usage_limit(out["usage_limit"])
    if ok:
        if out["version"]:
            doc["last_probe"]["version"] = str(out["version"])
        doc.setdefault("capabilities", {})["supports_session"] = bool(reopen)
        doc.setdefault("surface", "headless")
    _save_measured(doc)
    return out


_VERSION_RE = re.compile(r"(?<![\w.])v?(\d+\.\d+(?:\.\d+)?(?:[-+][0-9A-Za-z.]+)?)(?![\w])")


def _version_text(command: str, env: dict[str, str], cwd: Path) -> str:
    """`<command> --version` 의 stdout — 실패는 빈 문자열. 테스트는 이 이음매를 봉인한다(`tests/conftest.py`).

    프로브의 모델 호출(`run_cli`)과 길을 나눈다 — 그쪽은 테스트가 호출마다 argv 의 모양을 단언한다.
    """
    return answer_source._run_command([command, "--version"], cwd=cwd, timeout=HELP_TIMEOUT, env=env)


def parse_version(text: str) -> Optional[str]:
    """`--version` 출력의 첫 줄에서 판 번호 — `2.1.283 (Claude Code)`·`kimi version 2.1.1`·`Hermes Agent v0.20.2 (…)`."""
    first = next((ln for ln in (text or "").splitlines() if ln.strip()), "")
    m = _VERSION_RE.search(first)
    return m.group(1) if m else None


def read_version(command: str, env: dict[str, str], cwd: Path) -> Optional[str]:
    """`<command> --version` 이 말한 판(동기) — 못 읽으면 None. 모델 호출이 아니다. 프로필의 켜짐 판정이 "지금 판" 으로 읽는다
    (`harness_capabilities.current_version`, D195). 시험 봉인은 `_version_text` 하나가 둘 다 막는다."""
    try:
        return parse_version(_version_text(command, env, cwd))
    except Exception:  # noqa: BLE001 — 판을 못 읽었다고 통과한 실측을 버리지 않는다
        return None


async def cli_version(command: str, env: dict[str, str], cwd: Path) -> Optional[str]:
    """`<command> --version` 이 말한 판 — 못 읽으면 None. 모델 호출이 아니다.

    굳힌 argv·스트림·재개는 **그 판의** 실측이다. 벤더 CLI 는 하루에도 한두 판씩 오르고 플래그의 뜻이 바뀐다
    (2026-09-28 조사: grok 은 한 달에 28개 판, claude 의 `--effort ultracode` 는 두 달 사이에 안 되던 것이 됐다).
    판을 같이 적어 두면 "이 실측이 지금 깔린 판의 것인가" 를 물을 수 있다(D130).
    """
    return await asyncio.to_thread(read_version, command, env, cwd)


def _save_measured(doc: dict[str, Any]) -> None:
    """잰 것을 적는다. 재는 동안 이름만 바뀌었으면(D884) 새 이름 위에 적고, 다른 것이 바뀌었으면 저장이 거절한다."""
    from backend import repository_edit

    with repository_edit.transaction():
        now = roster.get_agent(doc["id"])
        if now is not None and repository_edit.version_of(roster.named_like(now, doc)) == doc.get("base_version"):
            doc = {**roster.named_like(doc, now), "base_version": repository_edit.version_of(now)}
        roster.save_agent(doc)


def _record_failure(doc: dict[str, Any], out: dict[str, Any]) -> None:
    doc["last_probe"] = {"at": datetime.now().isoformat(timespec="seconds"), "ok": False,
                         "seconds": out.get("seconds"), "answer": None,
                         "warnings": [str(out.get("reason") or "")] + list(out.get("warnings") or [])}
    if isinstance(out.get("usage_limit"), dict):
        doc["last_probe"]["status"] = USAGE_LIMITED_STATUS
        doc["last_probe"]["usage_limit"] = _persisted_usage_limit(out["usage_limit"])
    _save_measured(doc)


def _record_success(doc: dict[str, Any], out: dict[str, Any]) -> None:
    """이번 호출에서 잰 headless 만 갱신한다. 기존 stream·resume·답 저장소 실측은 보존한다."""
    engine = doc.setdefault("engine", {})
    engine["headless"] = out["headless"]
    doc.setdefault("surface", "headless")
    doc["last_probe"] = {"at": datetime.now().isoformat(timespec="seconds"), "ok": True,
                         "seconds": out.get("seconds"), "answer": out.get("answer"),
                         "warnings": list(out.get("warnings") or [])}
    if out.get("version"):
        doc["last_probe"]["version"] = out["version"]          # 이 실측을 낸 CLI 의 판(D130)
    _save_measured(doc)
    # 카탈로그에서 들인 에이전트면 그 행도 같이 굳힌다 — scan() 이 `installed_measured` 를 낸다.
    if (doc.get("provenance") or {}).get("source") == "harness-catalog":
        row = next((r for r in harness_catalog.rows()
                    if r.get("detect") and family_of(r["detect"]) == family_of(out["command"])
                    and family_of(out["command"])), None)
        if row is not None:
            try:
                harness_catalog.record_headless(
                    row["id"], [out["command"]] + list(out["headless"]["args"]),
                    when=out["headless"]["measured_on"])
            except (KeyError, OSError):
                pass


def probe_agent(agent_id: str) -> dict[str, Any]:
    """동기 진입점(API·스크립트). 실제 CLI 를 부른다 — 사용자가 누를 때만."""
    return asyncio.run(probe_agent_async(agent_id))
