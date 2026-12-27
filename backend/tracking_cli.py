"""파일 원장을 읽기만 하는 events 명령. 실행·서버·외부 관측을 시작하지 않는다.

`nabla events` 는 원장 전체를, `nabla chat audit`(D594)는 같은 리더 · 커서 · 팔로우로 연결이 MCP(와 그 CLI 짝)로 한 일만 — 도구 호출(`mcp.call`) · 봇 대화의 행 ·
그 차례 안에서 에이전트가 한 일(`origin.via`) — 보인다. 둘 다 이 프로세스의 `NABLA_ROOT` 원장을 읽는다(서버와 같은 뿌리여야 같은 줄이 보인다).
"""
from __future__ import annotations

import json
import re
import sys
import time
from datetime import datetime, timezone

from backend import storage, tracking

MCP_HEADER = "Time\tKind\tConnection\tTool\tSession\tResult\tms\tSummary"


def _since(value: str | None) -> str | None:
    if value is None:
        return None
    stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=timezone.utc)
    return stamp.astimezone(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _cell(value) -> str:
    # 과거 자유 글의 줄바꿈과 터미널 제어 문자를 표의 구분자로 해석하지 않는다.
    return re.sub(r"[\x00-\x1f\x7f-\x9f]", " ", str(value or ""))


def _event_cells(event: dict) -> list:
    return [event.get(key) for key in ("ts", "kind", "agent_id", "task_id", "summary")]


def _print_events(events: list[dict], *, as_json: bool, cells=_event_cells) -> None:
    for event in events:
        if as_json:
            print(json.dumps(event, ensure_ascii=False), flush=True)
        else:
            print("\t".join(_cell(value) for value in cells(event)), flush=True)


def _limit_problem(args) -> bool:
    if 1 <= args.limit <= 500:
        return False
    print("Events limit must be between 1 and 500.", file=sys.stderr)
    return True


def _serve(args, filters: dict, *, header: str, cells=_event_cells) -> int:
    try:
        page = tracking.read(**filters)
        if args.json and not args.follow:
            print(json.dumps(page, ensure_ascii=False))
            return 0
        if not args.json:
            print(header)
        _print_events(page["events"], as_json=args.json, cells=cells)
        if not args.follow:
            return 0
        cursor = page["next"]
        while True:
            page = tracking.read(**filters, after=cursor)
            _print_events(page["events"], as_json=args.json, cells=cells)
            cursor = page["next"]
            # 같은 틱에 쌓인 행이 한 페이지보다 많으면 먼저 전부 비운다.
            if len(page["events"]) < args.limit:
                time.sleep(1.0)
    except KeyboardInterrupt:
        return 130
    except ValueError:
        print("Invalid event filter or date.", file=sys.stderr)
        return 2
    except OSError:
        print("The local agent events ledger could not be read.", file=sys.stderr)
        return 1


def run(args) -> int:
    if _limit_problem(args):
        return 2
    try:
        filters = {"agent_id": args.agent_id, "task": args.task, "session": args.session,
                   "kind": args.kind, "since": _since(args.since), "limit": args.limit,
                   "data_root": storage.root()}
    except ValueError:
        print("Invalid event filter or date.", file=sys.stderr)
        return 2
    return _serve(args, filters, header="Time\tKind\tAgent\tTask\tSummary")


class _Names:
    """연결 id → 사람이 정한 표시 이름(그 연결의 개인 에이전트 이름). 줄에 실린 `origin.name` 이 먼저이고, 못 읽으면 id 만 보인다(원장은 고치지 않는다)."""

    def __init__(self):
        self._seen: dict[str, str] = {}

    def __call__(self, connection: str, origin: dict) -> str:
        if not connection:
            return ""
        name = origin.get("name") if origin.get("connection") == connection and isinstance(origin.get("name"), str) else None
        if name is None:
            if connection not in self._seen:
                try:
                    from backend import reports

                    agent = reports.agent_for_connection(connection)
                    found = (agent or {}).get("name") if isinstance(agent, dict) else None
                except Exception:  # noqa: BLE001 - 이름을 못 읽어도 줄은 보인다
                    found = None
                self._seen[connection] = found.strip() if isinstance(found, str) and found.strip() else ""
            name = self._seen[connection]
        return f"{connection} ({name})" if name and name != connection else connection


def mcp_cells(names: _Names):
    """`nabla chat audit` 의 표 한 줄 — 시각 · 종류 · 연결 · 도구 · 대화 · 결과 · 걸린 시간(ms) · 요약."""
    def cells(event: dict) -> list:
        origin = event.get("origin") if isinstance(event.get("origin"), dict) else {}
        actor = event.get("actor") if isinstance(event.get("actor"), dict) else {}
        connection = (event.get("connection") or origin.get("connection")
                      or (actor.get("id") if actor.get("type") == "connection" else None) or "")
        detail = tracking.mcp_detail(event) if event.get("kind") == "mcp.call" else {}
        payload = event.get("payload") if isinstance(event.get("payload"), dict) else {}
        task = event.get("task_id") if isinstance(event.get("task_id"), str) else ""
        session = detail.get("session_id") or (task[5:] if task.startswith("chat:") else "")
        if detail:
            result = "ok" if detail.get("ok") else detail.get("error_code") or "error"
            spent = detail.get("duration_ms")
        else:
            result = payload.get("status") or ""
            seconds = payload.get("seconds")
            spent = round(seconds * 1000, 1) if isinstance(seconds, (int, float)) and not isinstance(seconds, bool) else ""
        return [event.get("ts"), event.get("kind"), names(str(connection), origin), detail.get("tool"), session, result, spent,
                event.get("summary")]
    return cells


def run_mcp(args) -> int:
    """`nabla chat audit` — 연결이 MCP 로 한 일(D594). 거름은 `tracking.read` 의 MCP 거름이다(REST 의 `GET /api/audit?kind=mcp` 와 같은 원장)."""
    if _limit_problem(args):
        return 2
    try:
        session = args.session[5:] if args.session and args.session.startswith("chat:") else args.session
        filters = {"task": f"chat:{session}" if session else None, "connection": args.connection, "tool": args.tool,
                   "via": args.via, "kind": "mcp.call" if args.calls else None, "mcp": True,
                   "since": _since(args.since), "limit": args.limit, "data_root": storage.root()}
    except ValueError:
        print("Invalid event filter or date.", file=sys.stderr)
        return 2
    return _serve(args, filters, header=MCP_HEADER, cells=mcp_cells(_Names()))
