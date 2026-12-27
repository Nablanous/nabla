"""끝난 실행 기록(`run.json`)을 한 번만 풀어 여러 읽기가 나눠 쓴다.

실행 목록 · 팀 전적 · Usage 장부 · 대화의 실행 · Task 보드는 같은 파일에서 저마다 다른 몇 칸을 꺼내 제 기억에 둔다. 저마다 풀면 갓 켠 서버가 같은 실행을
읽기의 수만큼 되풀이해 푼다(2026-12-24 실측: 실행 2,000건, 여섯 읽기에 3.6초. 앱을 여는 바로 그때다). 여기서는 누가 파일을 풀든 나머지의 몫도 그 자리에서 함께 뽑는다.

기억과 그 열쇠(수정 시각 · 크기), 못 읽은 파일을 다루는 규칙은 각 읽기의 것 그대로다. 파일은 읽기만 한다(불변식 5).
"""
from __future__ import annotations

import os
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

from backend import run_record

Take = Callable[[str, os.stat_result, dict[str, Any]], object]

_takers: list[Take] = []
#: 파일을 푸는 차례. 쥔 뒤에 제 기억을 다시 본다 - 기다리는 사이 다른 읽기가 내 몫까지 뽑아 두었을 수 있다
turn = threading.RLock()


def also(take: Take) -> Take:
    """파일이 풀릴 때 함께 불릴 읽기를 등록한다. `take(경로, 읽기 전에 잰 stat, 문서)` 는 문서를 고치지 않고 제 몫만 뽑아 둔다."""
    _takers.append(take)
    return take


def parse(key: str, st: os.stat_result, *, mine: Take | None = None) -> Any:
    """파일을 풀고 다른 읽기의 몫을 뽑게 한다. `mine` 은 부른 쪽 자신이라 건너뛴다. 못 읽으면 예외 그대로다. `turn` 을 쥐고 부른다."""
    doc = run_record.read(Path(key))
    if isinstance(doc, dict):
        for take in _takers:
            if take is mine:
                continue
            try:
                take(key, st, doc)
            except Exception:  # noqa: BLE001 - 그 읽기가 스스로 물을 때 제 규칙으로 다시 푼다
                continue
    return doc
