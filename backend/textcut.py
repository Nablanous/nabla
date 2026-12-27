"""글 자르기 — 상한으로 자를 때 끝의 미완 토큰(마지막 공백 뒤)을 뗀다(hub02-task-core).

경로 한가운데서 잘린 조각(`C:\\Users\\so`)은 MCP 다리의 경로 거름망(`redact.path_redactor`)이 그 경로로 알아보지 못해
사용자 이름 조각이 클라우드 모델로 간다. 서버(`tasks.derive` — Task 의 결과 요약)와 다리(가린 뒤 자르기)가 같은 규칙을 쓴다 —
서로를 import 하지 않게 이 모듈에 따로 둔다.
"""
from __future__ import annotations

#: 떼는 끝 토큰의 상한 — 경로는 이보다 짧다. 공백 없는 긴 글(압축 JSON · base64)을 통째로 버리지 않게, 그보다 긴 토큰은 끝의 이만큼만 뗀다
TAIL_MAX = 1_024


def cut_at_token(text: str, limit: int) -> tuple[str, bool]:
    """`limit` 글자로 자른다 → (글, 잘렸는가). 잘린 자리가 토큰 한가운데면 그 토큰을 뗀다(앞의 공백은 남긴다). 잘린 자리가 토큰 경계면
    떼지 않는다. 뒤에서부터 공백을 찾되 `TAIL_MAX` 글자까지만 본다 — 정규식 역추적 없이 늘 짧게 끝난다."""
    if len(text) <= limit:
        return text, False
    cut = text[:limit]
    if not text[limit].isspace():
        end, floor = len(cut), max(0, len(cut) - TAIL_MAX)
        while end > floor and not cut[end - 1].isspace():
            end -= 1
        cut = cut[:end]
    return cut, True
