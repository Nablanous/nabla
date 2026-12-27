"""xterm 6.0.0 의 자동 응답 모양. 사람 사건은 별도의 hold 가 먼저 보호한다.

한 onData 프레임 전체가 이 닫힌 표에 맞을 때만 자동 응답으로 본다. 묶인 응답이나
앞뒤 글자가 있는 프레임은 불확실하므로 사람이 입력한 세션으로 남긴다.
실제 xterm 응답과 판은 tests/fixtures/xterm_replies.json 및 프런트 시험이 묶는다.
"""
from __future__ import annotations

import re


_REPLY = re.compile(
    r"\x1b\[(?:"
    r"[?>][0-9]+(?:;[0-9]+)*c"             # 장치 속성 DA1 · DA2
    r"|0n"                                # 정상 상태
    r"|\??[0-9]+;[0-9]+R"                 # 커서 위치
    r"|\??[0-9]+;[0-4]\$y"               # ANSI · DEC 모드
    r"|[IO]"                              # 포커스 보고
    r")"
    r"|\x1bP(?:1\$r(?:[01]\"q|61;1\"p|[0-9]+;[0-9]+r|0m|[1-6] q)|0\$r)\x1b\\"  # 설정 보고 DECRQSS
    r"|\x1b\](?:4;[0-9]+|1[012]);rgb:[0-9a-fA-F]{4}/[0-9a-fA-F]{4}/[0-9a-fA-F]{4}(?:\x07|\x1b\\)"
)


def is_automatic_reply(data: str) -> bool:
    """알고 있는 자동 응답 하나인가. 일치해도 앞선 hold 를 되돌리지는 않는다."""
    return _REPLY.fullmatch(data) is not None
