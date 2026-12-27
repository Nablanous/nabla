"""PTY 층 — 에이전트를 **살아 있는 터미널**에 띄운다 (D107).

## 왜 필요한가

Nabla 의 실행 단위는 지금까지 "1회성 서브프로세스"였다 — argv 로 묻고 stdout 을 받는다.
그것으로 안 되는 것이 둘이다.

1. **도는 중에 볼 수 없다.** dsh 가 그 예다 — `--profile headless` 의 도움말이
   *"Answer one task, print the final assistant message, and exit"* 라고 적고 스트리밍
   플래그가 없다(D105 실측: 세 줄짜리 답이 전부 같은 순간에 왔다). 도는 중에 보려면
   `--profile tui` 를 유사 터미널에 띄우는 길뿐이다.
2. **1회성 모드가 아예 없는 에이전트가 있다.** Orca 표 36행 중 다수가 그렇다 — 그쪽의
   `promptInjectionMode` 가 `stdin-after-start` 인 것이 곧 "TUI 를 띄우고 나서 넣어라"다.

⇒ 그리고 하나 더: **사람이 끼어들 자리**가 생긴다. 노드가 도는 중에 그 터미널에 직접
타이핑해 방향을 바꾸는 것 — orca 가 하는 일이 그것이고, 이 층이 그것을 Nabla 안으로 들인다.

## ⚠️ PTY 는 headless 를 대체하지 않는다

화면은 ANSI 로 **다시 그려지고** 기계가 읽을 완료 신호가 없다. 그래서 노드 사이 데이터
흐름의 기본은 계속 headless 다 — 정확한 최종 텍스트·토큰·세션 id 가 거기서 나온다.
PTY 는 **관전·개입·headless 가 없는 에이전트**의 자리다. 그 노드에는 화면이
`screen-scraped` 라고 적는다(조용히 근사값을 주지 않는다).

## 모듈

- `session` — 유사 터미널 하나. 스폰·링버퍼·구독·리사이즈·회수.
- `idle`    — "지금 답이 끝났나". 정적 구간 + 프로세스 생존의 논리곱.
- `inject`  — Orca 의 `promptInjectionMode` 다섯 가지를 옮긴 것.
- `scrape`  — ANSI 를 벗겨 마지막 답 블록을 뽑는다. 실패하면 **실패했다고 말한다.**
- `hooks`   — 턴 신호 훅(S9) — 러너가 argv 로 주입하고 `POST /api/terminals/{sid}/turn` 에 닿는다.
- `api`     — HTTP·WS 라우트(`/api/terminals…`)와 사람이 연 터미널의 유휴 회수(main.py 에서 분리).
"""
from __future__ import annotations

from backend.terminal.session import (          # noqa: F401
    TerminalSession, SessionError, registry,
)
