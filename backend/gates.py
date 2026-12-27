"""게이트 인계 전문 파일의 이름 규칙 — 러너가 쓰고(`TeamRunner._write_gate_context`) 서버 라우트가 읽는다(한 벌).

`approval_required` 는 인계의 앞 2,000자만 싣고 전문은 `<run_dir>/gates/` 에 둔다(E-21). 화면은 그 파일을
`GET /api/runs/{run_id}/gates/{node}/{iteration}` 으로 읽는다(V2-F-1).

- 그 회차의 첫 질문: `<node_segment>-<회차>.md`.
- 거절 되돌리기 뒤 같은 회차에 다시 묻는 것: `<node_segment>-<회차>.ask<번호>.md`(2부터, V2-E-19 — 예전엔 재질문이 첫
  파일을 덮어써 사람이 무엇을 거절했는지가 사라졌다).

재질문 번호를 `-<번호>` 로 붙이면 이름이 겹친다 — 노드 `a` 1회차의 두 번째 질문과 노드 `a-1` 2회차의 첫 질문이 둘 다
`a-1-2.md` 다(통합 검토). 첫 질문 파일은 언제나 `-<숫자>.md` 로 끝나고 재질문 파일은 `.ask<숫자>.md` 로 끝나므로 둘은 섞이지
않는다. 노드 이름은 `safepath.node_segment` 를 지난다(V2-S-1).
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Optional

from backend import safepath

_ASK_RE = re.compile(r"[0-9]+")


def stem(nid: str, iteration: int, ask: int = 1) -> str:
    """확장자 없는 파일 이름 — `safepath.child(gates, stem(...), ".md")` 로 경로를 만든다."""
    seg = f"{safepath.node_segment(nid)}-{int(iteration)}"
    return seg if ask <= 1 else f"{seg}.ask{int(ask)}"


def path(gates: Path, nid: str, iteration: int, ask: int = 1) -> Optional[Path]:
    """그 질문의 파일 경로(없어도 경로는 준다) — gates 폴더 밖이면 None."""
    return safepath.child(gates, stem(nid, iteration, ask), ".md")


def latest(gates: Path, nid: str, iteration: int) -> tuple[Optional[Path], int]:
    """그 회차의 가장 최근 질문 파일과 그 번호 — 재질문이 있으면 가장 큰 번호, 없으면 첫 질문(1). 아무것도 없으면 (None, 0)."""
    first = path(gates, nid, iteration)
    best: tuple[Optional[Path], int] = (first, 1) if first is not None and first.is_file() else (None, 0)
    prefix = f"{stem(nid, iteration)}.ask"
    try:
        names = [p.name for p in Path(gates).iterdir()]
    except OSError:
        return best
    for name in names:
        if not (name.startswith(prefix) and name.endswith(".md")):
            continue
        num = name[len(prefix):-3]
        if _ASK_RE.fullmatch(num) and int(num) > best[1]:
            p = path(gates, nid, iteration, int(num))
            if p is not None and p.is_file():
                best = (p, int(num))
    return best
