"""`nabla trace` — Chat 턴의 작업 기록(D588)을 서버 없이 읽는다.

데이터 뿌리의 run 파일을 HTTP 라우트(`GET /api/runs/{run_id}/trace` · `GET /api/chat/sessions/{sid}/trace`)와 **같은 함수**로 접는다
(`backend/turn_trace.py`) — `--json` 은 그 응답과 같은 JSON 이다(만든 때 `generated_at` 만 다르다). 글 출력은 턴마다 머리 · 생각 출처 ·
단계 줄 · 가장 느린 셋이고, 줄 머리에 불변식 6 의 `▸ ✓ ✗ ↺` 를 쓰지 않는다. 종료 코드는 0 결과 · 1 없음 · 2 사용법.
"""
from __future__ import annotations

import json
import sys

from backend import turn_trace


def _say(message: str) -> None:
    print(message, file=sys.stderr, flush=True)


def run(args) -> int:
    if bool(args.run_id) == bool(args.session):
        _say("Give a run id, or --session <chat id> (not both).")
        return 2
    if args.session and args.node:
        _say("--node works with a run id, not with --session.")
        return 2
    if not 1 <= args.limit <= turn_trace.SESSION_LIMIT_MAX:
        _say(f"--limit must be between 1 and {turn_trace.SESSION_LIMIT_MAX}.")
        return 2
    if args.before is not None and args.before < 1:
        _say("--before must be a turn number (1 or more).")
        return 2
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError, OSError):
        pass
    if args.session:
        trace = turn_trace.session_trace(args.session, limit=args.limit, before=args.before)
        if trace is None:
            _say(f"Chat not found: {args.session}")
            return 1
        lines = turn_trace.session_lines(trace)
    else:
        trace = turn_trace.run_trace(args.run_id, node=args.node)
        if trace is None:
            _say(f"Run not found: {args.run_id}")
            return 1
        lines = turn_trace.text_lines(trace)
    print(json.dumps(trace, ensure_ascii=False, indent=2) if args.json else "\n".join(lines))
    return 0
