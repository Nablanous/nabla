"""끝난 노드의 터미널 기록 — run 폴더의 `terminals/<노드>.<터미널 id>.ansi` 와 옆 파일 `.json`(WL1 세션 수명 정리).

러너가 연 PTY 세션은 처음 닫힐 때 화면 바이트를 그대로 쓰고 옆 파일에 터미널 id · 노드 · 크기 · 시각 · 종료 코드 · 잘림을 적는다
(`backend.terminal.session._write_transcript`). 노드 패널은 세션이 닫힌 뒤 이것으로 그 노드의 터미널을 다시 그린다.

노드에 속하는 기록은 옆 파일로 고른다 — `node` 는 세션을 연 노드이고 `nodes` 는 그 세션에 턴을 보낸 노드 모두다. 파일 이름의 노드 조각은
세션을 연 노드라 `session_scope: run` 의 다음 노드를 못 가린다. 경로는 `safepath.child` 로만 만들고(폴더 밖을 가리키는 링크는 거절) 응답에
절대 경로를 싣지 않는다.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Optional

from backend import safepath

#: 기록 하나에서 돌려주는 바이트 — 세션의 링버퍼(`BUFFER_CHARS`)가 이미 꼬리만 남기므로 보통은 전문이 온다. 넘치면 꼬리를 준다
LOG_TEXT_CAP = 2 * 1024 * 1024
#: 한 노드에서 돌려주는 기록 수 — 새 대화(`fresh_context`)로 세션을 여러 번 연 노드의 최근 것만. 옆 파일로 먼저 골라 그 본문만 읽는다
MAX_LOGS = 10


def _count(value: Any, default: int, low: int, high: int) -> int:
    return min(high, max(low, value)) if isinstance(value, int) and not isinstance(value, bool) else default


def _stamp(value: Any) -> Optional[float]:
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def _terminal_id(ansi: Path, meta: dict[str, Any]) -> str:
    return str(meta.get("terminal_id") or ansi.stem.rsplit(".", 1)[-1])


def _read(ansi: Path, meta: dict[str, Any]) -> dict[str, Any]:
    size = ansi.stat().st_size
    clipped = size > LOG_TEXT_CAP
    with ansi.open("rb") as fh:
        if clipped:
            fh.seek(size - LOG_TEXT_CAP)
        raw = fh.read(LOG_TEXT_CAP)
    exit_code = meta.get("exitstatus")
    return {
        "terminal_id": _terminal_id(ansi, meta),
        "started_at": _stamp(meta.get("started_at")),
        "exited_at": _stamp(meta.get("exited_at")),
        "exit_code": exit_code if isinstance(exit_code, int) and not isinstance(exit_code, bool) else None,
        "cols": _count(meta.get("cols"), 120, 20, 1000),
        "rows": _count(meta.get("rows"), 32, 5, 500),
        # 링버퍼가 세션의 앞부분을 버렸다(`truncated`) · 이 응답이 파일의 꼬리만 실었다(`clipped`)
        "truncated": meta.get("truncated") is True,
        "clipped": clipped,
        "bytes": size,
        # 꼬리를 잘랐으면 앞의 반쪽 UTF-8 글자를 버린다. 온전한 파일은 깨진 바이트를 대체 문자로 드러낸다
        "text": raw.decode("utf-8", errors="ignore" if clipped else "replace"),
    }


def for_node(run_dir: Optional[Path], node: str) -> list[dict[str, Any]]:
    """그 노드가 쓴 터미널의 기록들 — 세션을 연 시각 순, 많아야 `MAX_LOGS` 개. 기록이 없거나 읽을 수 없는 파일은 건너뛴다."""
    folder = safepath.child(run_dir, "terminals") if run_dir is not None else None
    if folder is None or not folder.is_dir():
        return []
    found = []
    for sidecar in folder.glob("*.json"):
        meta_path = safepath.child(folder, sidecar.stem, ".json")
        ansi = safepath.child(folder, sidecar.stem, ".ansi")
        if meta_path is None or ansi is None or not ansi.is_file():
            continue
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(meta, dict):
            continue
        nodes = meta.get("nodes") if isinstance(meta.get("nodes"), list) else []
        if node != meta.get("node") and node not in nodes:
            continue
        started = _stamp(meta.get("started_at"))
        found.append(((started is not None, started or 0.0, _terminal_id(ansi, meta)), ansi, meta))
    found.sort(key=lambda item: item[0])
    logs = []
    for _key, ansi, meta in found[-MAX_LOGS:]:
        try:
            logs.append(_read(ansi, meta))
        except OSError:
            continue
    return logs
