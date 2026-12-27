"""API 에이전트의 세션 = 기억 파일(S13 api-agents, D111 S13 단락).

API 어댑터(`openai_compat` · `anthropic`)에는 벤더 세션이 없다. 대신 세션 층(`HeadlessSession`)이 이 모듈의 파일을 세션으로 삼고
그 id 를 **토큰**으로 낸다 — `api:<hex12>`. 토큰은 S11 배관(`node_executions[].session_token` → Chat 의 `resume_token` → `TeamRunner(session_tokens=)`)을
그대로 옮겨 다니므로 Chat 의 둘째 턴(다른 run)이 첫 턴을 기억한다. 그래서 파일은 run 폴더 밖 `<runs_root>/api-sessions/` 에 산다(마스터 플랜의
`<run_dir>/sessions/<node>.json` 을 이렇게 좁혔다 — 어긋나면 결정이 이긴다). `runs/` 는 gitignore 다.

파일 모양: `{"token", "created_at", "turns": [{"ts", "user", "assistant"}]}`. `load(window)` 가 마지막 `window` 쌍을 어댑터의 `history`
(`[{"role": "user", …}, {"role": "assistant", …}]*`)로 낸다. 쓰기는 원자적(tmp + `os.replace`, LF). 값(프롬프트·답)은 run 기록에도 있는 것이라
새 비밀이 아니다 — 키는 절대 여기 없다.
"""
from __future__ import annotations

import json
import re
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from backend import atomic_io, storage

DEFAULT_WINDOW = 5                       # n8n Simple Memory 의 contextWindowLength 기본을 참고했다
# 파일에 남기는 쌍의 상한 — 노드 `memory_window` 의 최대(1~50, 스키마)와 같다. 그 너머는 어떤 창도 다시 읽지 않는데
# 예전엔 쌍을 끝없이 덧붙여 파일이 매 턴 전체 합성 프롬프트만큼 자랐다(E-16).
MAX_TURNS = 50
TOKEN_PREFIX = "api:"
# 끝은 `\Z` — `$` 는 끝의 개행 하나를 허용해서 "api:<hex12>" 뒤에 개행이 붙은 값이 토큰으로 통과하고 그 개행이 파일
# 이름에 들어갔다(2차 감사 V2-S-10).
_TOKEN_RE = re.compile(r"^api:[0-9a-f]{12}\Z")


def root() -> Path:
    return storage.runs_dir() / "api-sessions"


def new_token() -> str:
    return TOKEN_PREFIX + uuid.uuid4().hex[:12]


def is_token(token: Optional[str]) -> bool:
    return bool(token) and bool(_TOKEN_RE.match(str(token)))


def path_for(token: str) -> Path:
    """`<runs_root>/api-sessions/<hex12>.json` — 접두 `api:` 를 뗀다(Windows NTFS 는 `:` 를 파일명에 못 쓴다, 설계 회차 1).
    `is_token` 이 아니면 ValueError — 토큰이 경로 조각이 되는 자리라 모양을 좁게 잡는다."""
    if not is_token(token):
        raise ValueError(f"not an api memory token: {token!r}")
    return root() / f"{str(token)[len(TOKEN_PREFIX):]}.json"


def _read(token: str) -> dict[str, Any]:
    if not is_token(token):                      # CLI 토큰이 씨앗으로 들어온 경우 — 기억이 없는 것이지 실패가 아니다
        return {"token": token, "created_at": None, "turns": []}
    p = path_for(token)
    if not p.is_file():
        return {"token": token, "created_at": None, "turns": []}
    try:
        doc = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"token": token, "created_at": None, "turns": []}
    turns = doc.get("turns") if isinstance(doc, dict) else None
    return {"token": token, "created_at": (doc or {}).get("created_at") if isinstance(doc, dict) else None,
            "turns": [t for t in (turns or []) if isinstance(t, dict)]}


def load(token: str, *, window: int = DEFAULT_WINDOW) -> list[dict[str, str]]:
    """마지막 `window` 쌍 → 어댑터 `history`. 파일이 없거나 깨졌으면 [] — 기억이 없는 것이지 실패가 아니다."""
    try:
        n = max(1, int(window))
    except (TypeError, ValueError):
        n = DEFAULT_WINDOW
    out: list[dict[str, str]] = []
    for t in _read(token)["turns"][-n:]:
        out.append({"role": "user", "content": str(t.get("user") or "")})
        out.append({"role": "assistant", "content": str(t.get("assistant") or "")})
    return out


def append(token: str, prompt: str, answer: str) -> None:
    """한 쌍을 덧붙인다 — 원자적으로. 실패(OSError)는 호출자가 삼킨다(기억이 안 남는 것이 답을 죽이면 안 된다).
    깨진 파일은 `<hex12>.json.corrupt` 로 비켜 두고 새로 시작한다 — `_read` 가 [] 로 읽은 것을 그대로 덮어쓰면 옛 턴이 조용히 사라진다."""
    p = path_for(token)
    if p.is_file():
        try:
            json.loads(p.read_text(encoding="utf-8"))
        except ValueError:
            atomic_io.replace(p, p.with_suffix(".json.corrupt"))
    doc = _read(token)
    now = datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
    doc["created_at"] = doc.get("created_at") or now
    doc["turns"].append({"ts": now, "user": str(prompt), "assistant": str(answer)})
    doc["turns"] = doc["turns"][-MAX_TURNS:]
    # tmp 이름은 쓰는 쪽마다 다르다(`atomic_io`) — 예전의 고정 `<hex12>.json.tmp` 는 같은 토큰의 두 턴이 겹치면 서로의 tmp 를
    # 가로채 한쪽이 FileNotFoundError 로 죽었다(2차 감사 V2-S-10). Windows 공유 위반 재시도·tmp 정리·LF 도 거기 있다.
    atomic_io.write_json(p, doc)


def turn_count(token: str) -> int:
    return len(_read(token)["turns"])
