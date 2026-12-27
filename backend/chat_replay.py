"""Chat 이 다시 실은 앞 대화(D535)를 Windows 명령줄에 맞춘다 — 프롬프트를 argv 로 받는 CLI(Grok · Kimi · 외부 명령)의 마지막 문.

옛 입력창(`frontend/src/lib/chatReplay.js`, D654 에 걷혔다)은 앞 대화를 서버가 정한 글자 상한까지 실었고, 지금은 봇 대화 · 공유 세션의 구동기가 앞 대화를 실은 질문을
짓는다(`chat_operate.replay_query` · `people_sessions.replay_query`). 그런데 명령줄에는 그 밖에도 정체성 ·
역할 · 기억 꾸러미 · 질문 · 플래그가 들고, Windows 는 인자를 `subprocess.list2cmdline` 으로 감싸며 큰따옴표마다 역슬래시를 더한다 — 글자 상한만으로는
명령줄 한도(`_winexec.CMDLINE_MAX`)를 지키지 못한다(PR #303 Codex 검토: 큰따옴표 18,000개짜리 답 · 1,000자 시스템 프롬프트 · 질문 `next` 가 기록을
잘라도 33,093 단위였다). 명령줄 전체를 아는 곳은 띄우기 직전의 `cli_common.run_cli` 하나다(실행 파일 경로를 풀고 cmd shim 을 편 뒤다).

앞 대화가 어디인지는 글로 짐작하지 않고 요청에서부터 명시적으로 나른다(PR #303 Codex 2차 검토 — 표지 글로 찾았더니 첫 질문에 붙여 넣은 글이 잘렸다).
입력창이 앞 대화를 실은 턴에는 사람이 친 질문(`question`)을 같이 싣는다. 서버는 질문이 입력창의 꼬리(`QUESTION`) 뒤에 그대로 있을 때만 그 앞을 앞 대화로
보고 글자 수를 run 의 `replay_chars` 로 남긴다(`history_chars`) — 재개 · 복구도 같은 칸을 잇는다(`chat_permissions.carried`). 러너는 호출마다 그 글
(`query[:replay_chars]`)을 노드 사본의 `REPLAY_KEY` 로 싣고, argv 어댑터가 새 벤더 세션을 여는 호출에서만 `run_cli(replay=…)` 로 넘긴다. `run_cli` 는
명령줄이 한도를 넘을 때만 `fit` 을 부른다 — 인자 안에서 그 글을 찾아 머리 줄 다음의 턴들의 가운데만 줄인다. 처음과 끝(처음 요구와 가장 최근 턴)을 남기고
줄인 자리를 한 줄로 알린다. 남길 몫은 실제 명령줄 길이로 이분 탐색한다(이스케이프 · UTF-16 단위까지 정확하다). 앞 대화가 없거나 다 줄여도 넘으면(앞 대화가
아닌 것이 이미 넘는다) None 이고 `run_cli` 는 종전처럼 무엇이 몇 자인지 말하는 실패로 낸다. run 기록의 `prompt_composed` 는 Nabla 가 지은 그대로다 —
프리앰블처럼 전송로의 일이다. 줄였다는 것은 서버 기록(`nabla.chat_replay`)에 남는다.
"""
from __future__ import annotations

import logging
from typing import Callable, Optional

_log = logging.getLogger("nabla.chat_replay")

HEADER = "[이전 대화 — 맥락 참고용]"         # lib/chatReplay.js 의 HEADER 와 같은 글
QUESTION = "\n\n[현재 질문]\n"               # lib/chatReplay.js 의 QUESTION 과 같은 글
CUT = "\n[중간 대화 일부는 명령줄 길이 한도로 생략했습니다]\n"
REPLAY_KEY = "_chat_replay"                  # 러너가 호출마다 노드 사본에 싣는 앞 대화의 글 — 기록 · 구조에는 남지 않는다


def history_chars(query: str, question: Optional[str]) -> int:
    """입력창이 보낸 질문 전문(`query`)과 사람이 친 질문(`question`) → 앞 대화(머리 줄부터 꼬리 앞까지)의 글자 수. 앞 대화가 아니면 0 —
    전문이 머리 줄로 시작하고 꼬리 뒤가 그 질문 그대로일 때만이다."""
    if not isinstance(query, str) or not isinstance(question, str):
        return 0
    tail = QUESTION + question
    if not query.startswith(HEADER + "\n") or not query.endswith(tail):
        return 0
    size = len(query) - len(tail)
    return size if size > len(HEADER) + 1 else 0


def fit(args: list[str], too_long: Callable[[list[str]], Optional[str]], replay: str) -> Optional[list[str]]:
    """명령줄이 한도를 넘는 `args` 와 앞 대화의 글(`replay` — 머리 줄과 턴들) → 그 글이 든 인자에서 턴들의 가운데를 줄여 `too_long` 이 None 을 내는
    argv 중 앞 대화를 가장 많이 남긴 것. 그 글이 인자에 없거나 다 줄여도 넘으면 None. `too_long` 은 `_winexec.command_line_problem` 이다(시험이 바꿔 끼운다)."""
    if not isinstance(replay, str) or not replay.startswith(HEADER + "\n"):
        return None
    for i, arg in enumerate(args):
        at = arg.find(replay)
        if at < 0:
            continue
        start, end = at + len(HEADER) + 1, at + len(replay)
        body = arg[start:end]

        def keeping(n: int) -> list[str]:
            head = n // 2
            return [*args[:i], arg[:start] + body[:head] + CUT + body[len(body) - (n - head):] + arg[end:], *args[i + 1:]]

        if too_long(keeping(0)) is not None:
            return None
        low, high = 0, len(body) - 1
        while low < high:
            mid = (low + high + 1) // 2
            if too_long(keeping(mid)) is None:
                low = mid
            else:
                high = mid - 1
        _log.warning("replayed chat cut to fit the command line: kept %d of %d characters", low, len(body))
        return keeping(low)
    return None
