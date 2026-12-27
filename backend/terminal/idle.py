"""유휴 감지 — "이 터미널이 지금 답을 다 했나" (D107).

## 왜 어려운가

1회성 실행은 완료 신호가 명확하다: 프로세스가 죽는다. **TUI 는 안 죽는다.** 답을 다 하고
프롬프트로 돌아와 사람을 기다린다. 그래서 "끝났다"를 화면의 움직임으로 추정해야 한다.

⚠️ **이것은 추정이다.** 그래서 이 층을 쓰는 노드에는 화면이 `screen-scraped` 라고 적고,
노드 사이 데이터 흐름의 기본은 계속 headless 다. 추정을 사실처럼 쓰지 않는 것이 규칙이다.

## 판정은 **둘의 논리곱**이다

    출력이 N ms 동안 없다   그리고   프로세스가 살아 있다

둘째가 없으면 "죽어서 조용한 것"과 "다 해서 조용한 것"이 같아진다. 그 둘은 다음 행동이
정반대다 — 앞은 실패이고 뒤는 성공이다.

## ⚠️ 고정 `sleep` 으로 완료를 판정하지 않는다

`이만큼 기다리면 끝났겠지`는 느리고(빨리 끝나도 다 기다린다) 동시에 못 미덥다(오래 걸리면
안 끝났는데 끝났다고 한다). 여기서 기다리는 것은 **출력이 멎는 사건**이지 시간이 아니다.
"""
from __future__ import annotations

import asyncio
import time
from typing import Optional

from backend.terminal.session import TerminalSession

# 이만큼 조용하면 "말이 끝났다"로 본다. 모델이 생각하는 동안에도 TUI 는 스피너를 그려
# 출력이 계속 나므로, 이 값은 **글자와 글자 사이**의 정적을 재는 것이지 응답 시간이 아니다.
QUIET_MS = 1_200

# 처음 뜰 때 TUI 가 화면을 그리는 동안은 아직 프롬프트를 넣으면 안 된다.
# 그 판정도 같은 정적으로 한다 — 다만 더 짧게 본다(그리기는 한 번에 몰려 나온다).
BOOT_QUIET_MS = 700

# 훅이 `start` 를 보낸 뒤 이만큼 조용하면 훅이 유실된 것으로 보고 옛 규칙(정적)으로 돌아간다(S9).
# claude 가 생각하는 동안 스피너 없이 조용할 수 있으나, 훅이 살아 있으면 `stop` 이 결국 온다.
STALL_MS = 30_000


def idle_ms(session: TerminalSession) -> float:
    return (time.time() - session.last_output_at) * 1000.0


async def wait_idle(session: TerminalSession, *, quiet_ms: float = QUIET_MS,
                    timeout: Optional[float] = 300.0,
                    poll: float = 0.1,
                    since: Optional[float] = None,
                    stall_ms: float = STALL_MS) -> str:
    """조용해질 때까지 기다린다. 왜 끝났는지를 문자열로 낸다.

    넷 중 하나다.
      `idle`   — 조용해졌다(정상)
      `exited` — 프로세스가 죽었다. TUI 가 죽는 것은 대개 실패이지만 판정은 부르는 쪽 몫이다.
      `timeout`— 상한까지 안 조용해졌다
      `turn`   — 훅이 이 턴의 끝을 말했다(S9). `since` 를 줬을 때만 켜지는 갈래다.

    `since` 는 이 턴의 시작 시각이다. 훅 신호(`session.turn`·`turn_at`)는 `turn_at >= since` 일 때만 이
    턴의 것이다 — 직전 턴의 `waiting` 이 남아 있어도 무시한다. 훅이 `start`(working) 를 보낸 뒤에는 정적으로
    끝을 판정하지 않는다 — 단 `stall_ms` 를 넘는 정적은 훅이 유실된 것으로 보고 옛 규칙으로 돌아간다.
    **이 턴에 아직 아무 출력도 없었으면 정적을 세지 않는다** — TUI 는 뜨는 데 몇 초 조용하고(hermes 는 이 기계에서
    5초 넘게), 그 침묵을 "다 했다" 로 읽으면 빈 화면이 답이 된다(2026-09-07 실팀 1회차 `pty: empty screen`). 그것도
    `stall_ms` 가 상한이다. `since` 가 없으면 옛 동작 그대로다(훅이 없는 옛 호출자).

    ⚠️ **폴링이지만 재는 것은 시간이 아니다.** `last_output_at` 은 출력이 올 때만 움직이고,
    여기서는 그 값이 얼마나 오래 안 움직였는지를 본다.
    """
    deadline = None if timeout is None else time.time() + timeout
    while True:
        if not session.alive:
            return "exited"
        if since is not None:
            turn_at = getattr(session, "turn_at", None)
            if turn_at is not None and turn_at >= since:
                turn = getattr(session, "turn", None)
                if turn == "waiting":
                    return "turn"
                if turn == "working" and idle_ms(session) < stall_ms:
                    if deadline is not None and time.time() > deadline:
                        return "timeout"
                    await asyncio.sleep(poll)
                    continue                 # 정적은 무시한다 — 훅을 믿는다
            # 글자가 한 번도 안 그려진 턴 — `last_text_at` 은 생성 시각으로 시작하므로 "이 턴의 시작 이후에 움직였나" 로
            # 본다. 출력(`last_output_at`)이 아니라 글자인 이유: ConPTY 가 뜨자마자 내는 이스케이프 몇 바이트는 부팅이 아니다.
            floor = max(since, getattr(session, "started_at", since))
            text_at = getattr(session, "last_text_at", session.last_output_at)
            if text_at <= floor and idle_ms(session) < stall_ms:
                if deadline is not None and time.time() > deadline:
                    return "timeout"
                await asyncio.sleep(poll)
                continue
        if idle_ms(session) >= quiet_ms:
            return "idle"
        if deadline is not None and time.time() > deadline:
            return "timeout"
        await asyncio.sleep(poll)


async def wait_boot(session: TerminalSession, *,
                    timeout: float = 30.0) -> str:
    """TUI 가 화면을 다 그릴 때까지. 그 전에 타이핑하면 글자가 먹힌다.

    첫 출력이 올 때까지는 정적을 세지 않는다(`since=started_at`) — 뜨는 동안의 침묵을 "다 그렸다" 로 읽으면
    빈 TUI 에 타이핑해 프롬프트가 사라진다. 상한은 `timeout` 이다.
    """
    return await wait_idle(session, quiet_ms=BOOT_QUIET_MS, timeout=timeout,
                           since=getattr(session, "started_at", None), stall_ms=timeout * 1000.0)
