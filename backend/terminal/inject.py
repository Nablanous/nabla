"""프롬프트 주입 — Orca 의 `promptInjectionMode` 를 옮긴 것 (D107).

## 다섯 가지가 두 갈래로 갈린다

| 모드 | 언제 넣나 | 어떻게 |
|---|---|---|
| `argv` | **띄울 때** | 질문이 launch argv 의 맨 뒤에 붙는다 |
| `flag-prompt` | 띄울 때 | `--prompt <질문>` 으로 붙는다 |
| `flag-prompt-interactive` | 띄울 때 | 같되 TUI 가 그대로 산다 |
| `flag-interactive` | 띄울 때 | 대화형 플래그와 함께 |
| `stdin-after-start` | **뜨고 나서** | TUI 가 다 그려진 뒤 타이핑한다 |
| `hermes-query` | 뜨고 나서 | hermes 전용 — 같은 타이핑 경로를 쓴다 |

앞 갈래는 argv 를 만드는 일이고 뒤 갈래는 **타이밍이 걸린 일**이다. 뒤 갈래가 이 층이
존재하는 이유다 — 화면을 다 그리기 전에 타이핑하면 글자가 먹힌다(`idle.wait_boot`).

## ⚠️ 여러 줄은 bracketed paste 로 넣는다

TUI 는 개행을 **전송**으로 읽는 것이 보통이다. 여러 줄짜리 프롬프트를 그냥 타이핑하면
첫 줄에서 제출돼 버리고 나머지가 다음 턴의 입력이 된다. `\\x1b[200~ … \\x1b[201~` 로 감싸면
그 사이는 "붙여넣기"라 개행이 전송이 아니다.

⚠️ **모든 TUI 가 bracketed paste 를 켜는 것은 아니다.** 안 켠 터미널에서는 감싼 이스케이프가
글자로 보인다. 그래서 한 줄은 프로그램이 붙여넣기를 따로 받는다고 말했을 때만 감싼다
(`takes_paste`). Kimi 는 사람보다 빠르게 친 글을 붙여넣은 것으로 보고 바로 뒤의 Enter 를
줄바꿈으로 받아, 감싸지 않은 한 줄은 보내지지 않는다(2.11.0 의 창으로 쟀다, 2026-12-29. 같은
규칙이 2.0.2 부터 있다).
"""
from __future__ import annotations

import re
from typing import Any, Callable, Optional

# 뜨고 나서 넣는 모드들. 나머지는 argv 를 만드는 쪽이다.
AFTER_START = frozenset({"stdin-after-start", "hermes-query"})

# argv 를 만드는 모드들 — 값은 질문 앞에 붙는 플래그(없으면 맨 위치 인자).
_FLAG_FOR_MODE = {
    "argv": None,
    "flag-prompt": "--prompt",
    "flag-prompt-interactive": "--prompt",
    "flag-interactive": "--prompt",
}

CR = "\r"
PASTE_START = "\x1b[200~"
PASTE_END = "\x1b[201~"
# 프로그램이 터미널에 하는 말 — 붙여넣기를 위의 두 표시로 감싸 달라 · 그만
PASTE_ON = "\x1b[?2004h"
PASTE_OFF = "\x1b[?2004l"


def needs_typing(mode: Optional[str]) -> bool:
    """뜨고 나서 넣어야 하나."""
    return (mode or "") in AFTER_START


def launch_argv(row: dict[str, Any], prompt: Optional[str] = None, *,
                yolo: bool = True, extra: Optional[list[str]] = None,
                extra_head: Optional[list[str]] = None) -> list[str]:
    """하네스 행 → 띄울 argv.

    `prompt` 가 있고 모드가 argv 쪽이면 질문까지 붙여서 낸다. 타이핑 쪽이면 질문은
    안 붙이고 빈 TUI 를 띄운다 — 넣는 것은 `type_prompt` 가 한다.

    `extra_head` 는 `launch[0]` **바로 뒤**(hermes `--profile` 처럼 subcommand 앞이어야 하는 전역 옵션),
    `extra` 는 `yolo` 뒤·구분자 앞(S9 의 턴 훅·세션 id·폴더 신뢰). 구분자(`--`) 뒤에 두면 옵션이
    아니라 프롬프트가 된다.

    ⚠️ **배열로만 만든다.** 문자열로 만들어 나중에 쪼개면 셸 인용 규칙이 되살아난다(D62).
    """
    argv = list(row.get("launch") or [])
    if not argv:
        raise ValueError(f"'{row.get('id')}' has no launch argv "
                         "(it may only run inside Orca)")
    if extra_head:
        argv[1:1] = list(extra_head)
    if yolo and row.get("yolo"):
        # Orca 가 이 기계에서 쓰던 승인 우회 플래그. ⚠️ 이것을 켜면 그 에이전트는
        # 승인 없이 파일을 고친다 — 부르는 쪽이 켤지 정한다.
        argv += list(row["yolo"])
    if extra:
        argv += list(extra)
    # ⚠️ `row["env"]` 는 여기서 안 만진다 — 환경변수는 argv 가 아니라 세션이 받는다
    #    (`open_session(env=…)`). 여기서 섞으면 argv 에 `FOO=bar` 같은 토큰이 들어간다.

    mode = row.get("inject") or "argv"
    if prompt is None or needs_typing(mode):
        return argv
    if not isinstance(prompt, str) or "\0" in prompt:
        raise ValueError("Terminal prompt must be text without NUL characters")
    sep = row.get("inject_separator")
    flag = _FLAG_FOR_MODE.get(mode)
    # 대시로 시작하는 질문도 옵션이 아닌 한 값이다. 플래그의 값이면 = 로 붙이고, 위치 인자면 -- 뒤에 둔다.
    if sep:
        argv.append(sep)
    if prompt.startswith("-") and not sep:
        if flag:
            argv.append(f"{flag}={prompt}")
            return argv
        argv.append("--")
    if flag:
        argv.append(flag)
    argv.append(prompt)
    return argv


def takes_paste(session) -> bool:
    """이 창의 프로그램이 붙여넣기를 따로 받는가 — 마지막에 한 말이 켬이다."""
    said = session.buffer()
    return said.rfind(PASTE_ON) > said.rfind(PASTE_OFF)


# 글 안의 제어 문자는 창에서 글이 아니라 키다. `ESC[201~` 는 붙여넣기를 끝내고, `ESC[13;28;13;1;0;1_` 는 Windows 콘솔에서 진짜 Enter 다(2026-12-29 실측) - 앞 단계의 답이나 파일의
# 글이 스스로 보내지고 에이전트의 명령까지 칠 수 있었다. 탭과 줄바꿈만 남긴다
_KEYS_IN_TEXT = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")


def keystrokes(prompt: str, *, submit: bool = True, paste: bool = False) -> str:
    """타이핑할 문자열 — 여러 줄이거나 `paste` 일 때만 bracketed paste 로 감싼다. 제어 문자는 뺀다(`_KEYS_IN_TEXT`).

    ⚠️ 개행을 `\\n` 이 아니라 `\\r` 로 낸다. 터미널의 Enter 는 캐리지 리턴이다.
    `submit=False` 는 Enter 를 **사용자에게 남긴다**(S12 — 설치·로그인 명령은 셸 프롬프트에 놓기만 한다): `CR` 을 붙이지 않고,
    여러 줄이면 paste 괄호는 그대로다. 기본은 옛 동작 그대로라 러너·하네스 갈래는 바이트 단위로 무변경이다.
    """
    body = _KEYS_IN_TEXT.sub("", (prompt or "").replace("\r\n", "\n").replace("\r", "\n"))
    tail = CR if submit else ""
    if paste or "\n" in body:
        return PASTE_START + body + PASTE_END + tail
    return body + tail


class TypingRefused(RuntimeError):
    """타이핑하기 직전 화면이 넣으면 안 되는 상태다(승인·신뢰 대화상자) — 아무것도 쓰지 않았다."""


async def type_prompt(session, prompt: str, *, wait_boot: bool = True, submit: bool = True,
                      refuse: Optional[Callable[[], Optional[str]]] = None) -> str:
    """뜨고 나서 넣는 갈래. TUI 가 다 그려진 뒤에 타이핑한다.

    돌려주는 것은 부팅 대기의 결과다 — `idle` 이 아니면 **넣기는 넣되 그 사실을 알린다.**
    조용히 넣으면 글자가 먹혔는지 아닌지를 아무도 모른다.

    `refuse` 는 쓰기 **직전**(부팅 대기 뒤)에 부르는 검사다 — 사유를 돌려주면 한 글자도 쓰지 않고 `TypingRefused` 를
    올린다(V2-E-13). 대화상자 화면에 프롬프트와 Enter 를 치면 Enter 가 기본값("Yes, proceed")을 확정해, 사람에게 남긴
    결정(S9 §9)을 자동으로 넘긴다.
    """
    from backend.terminal import idle

    why = "skipped"
    if wait_boot:
        why = await idle.wait_boot(session)
    if refuse is not None:
        reason = refuse()
        if reason:
            raise TypingRefused(reason)
    session.write(keystrokes(prompt, submit=submit, paste=submit and takes_paste(session)))
    return why
