"""`nabla engine setup | status | agents` — 채팅 엔진(D648)이 Nabla 를 부를 준비와 그 상태.

`setup` 은 멱등이다: local 연결 `chat-engine`(능력은 `chat_engine` 하나), 그 연결 열쇠와 열쇠 파일(`<데이터 뿌리>/config/engine/connection.key`, 이 계정만 여는
폴더), embed 비밀 파일을 둔다. 이미 다 있으면 아무것도 바꾸지 않고, `--rotate-key` 는 열쇠를 갈아 파일을 다시 쓴다. **열쇠는 찍지 않는다** — 화면(표준 출력)에는
파일 경로 둘과 엔진이 읽을 환경 줄 다섯만 나간다(엔진은 열쇠 파일을 경로로만 받는다, 계약 3). 바꾼 것은 한 줄씩 stderr 에 말한다. 데이터 뿌리의 파일을 직접 쓰는
사람의 길이라 서버가 없어도 된다. 사람이 끈 능력은 다시 켜고 거둔 열쇠는 새로 낸다 - `--no-repair`(사람 없이 도는 상주 띄우개 `serve-engine.ps1` 의 길)는 그 둘을
하지 않고 `EXIT_REFUSED` 로 거절한다(`chat_engine.setup` 의 `repair`). 종료 코드: 0 준비됨 · 1 실패 · 3 거절(손으로 돌리는 setup 만 다시 연다).

`status` 는 서버 라우트 `GET /api/engine/status` 와 같은 값이다(같은 함수) — 준비 상태와 엔진 서버의 생존 확인(2초). `agents` 는 `GET /api/engine/agents` 와
같은 목록이다(특화 에이전트마다 채팅에 있는가 · 그 까닭). 무거운 모듈은 명령을 돌릴 때만 읽는다.

`teams`(D656)는 엔진의 에이전트가 실행을 청할 수 있는 팀과 그 상한이다 — `list`(기본) · `allow <id>…` · `deny <id>…` · `limit --max-permission plan|edits`. 화면과 같은
REST(`GET /api/engine/teams` · `PUT /api/engine/teams/{id}` · `PUT /api/engine/team-limits`)를 이 PC 주인의 토큰으로 부른다(`backend/cli_api.Client`) — 쓰기는 서버의
사람 확인 문(`require_human`)과 연결 저장의 검증을 그대로 지나고 CLI 는 판정을 다시 짓지 않는다. 그래서 서버가 떠 있어야 하고, 승인 정책이 켜져 있으면 쓰기는 브라우저 세션을
달라는 서버의 거절이다. 토큰 · 연결 열쇠는 찍지 않는다. 종료 코드: 0 결과 · 1 서버가 거절함 · 2 서버에 닿지 않음.

`threads`(D651 3단계)는 Nabla 가 엔진에 만든 대화 - TUI 의 대화와 위임 Task 의 스레드 - 의 읽기 짝(D587)이다. `list`(기본)가 `GET /api/engine/threads` 를 같은 주인의
토큰으로 부르고(`--caller tui|task` 로 거른다), 서버가 아는 엔진의 상태를 같이 보인다. 메시지 글은 기록에 없어 보이지 않는다 - 대화는 Chat 탭이나 TUI 에서 연다.
종료 코드는 `teams` 와 같다.
"""
from __future__ import annotations

import argparse
import json
import sys
from typing import Any
from urllib.parse import quote

DEFAULT_SERVER = "http://127.0.0.1:8000"
TEAM_LIMITS = ("plan", "edits")                  # 엔진 연결의 권한 어휘(`tasks.PERMISSIONS`) - `full` 은 어떤 연결에도 없다(D200)
THREAD_CALLERS = ("tui", "task", "routine")       # 엔진 스레드의 호출자(`engine_threads.CALLERS`) - CLI 가 무거운 모듈을 읽지 않게 같은 낱말을 둔다
EXIT_REFUSED = 3                                  # `setup --no-repair` 가 사람이 끈 연결 · 거둔 열쇠를 되살리지 않고 멈췄다(argparse 의 2 와 가른다)
# setup 이 바꾼 것(`chat_engine.setup` 의 `changed`) → stderr 의 한 줄. 사람이 손으로 돌렸을 때 무엇을 다시 열었는지 그 자리에서 본다
CHANGE_NOTES = {
    "connection": "Created the chat-engine connection",
    "capability": "Turned the chat engine routes back on for the chat-engine connection",
    "key": "Wrote a new connection key to the key file",
    "embed_secret": "Wrote a new embed secret file",
}


def add_parsers(sub: Any) -> None:
    # 맨 위 도움말(`nabla --help`)의 이 줄은 그대로 둔다(동결된 CLI 계약의 꼴) - `threads` 는 `nabla engine --help` 에 선다
    engine = sub.add_parser("engine", help="the chat engine's connection to Nabla: setup · status · agents · teams")
    esub = engine.add_subparsers(dest="engine_cmd", required=True, metavar="{setup,status,agents,teams,threads}")
    setup = esub.add_parser("setup", help="create the chat engine's connection, key file and embed secret (safe to run again; the key is never printed)")
    setup.add_argument("--rotate-key", action="store_true", help="replace the connection key and rewrite the key file")
    setup.add_argument("--no-repair", action="store_true", dest="no_repair",
                       help="never turn a switched-off connection back on or issue a key after a revoke; refuse instead (exit code 3)")
    setup.add_argument("--server", default=DEFAULT_SERVER, metavar="URL",
                       help="the Nabla API the engine calls (loopback only, default %(default)s)")
    setup.set_defaults(fn=_cmd_setup)
    status = esub.add_parser("status", help="show whether the chat engine is set up and whether its server answers")
    status.add_argument("--json", action="store_true", help="print the status (JSON) to stdout")
    status.set_defaults(fn=_cmd_status)
    agents = esub.add_parser("agents", help="specialized agents and whether each one can run in chat")
    agents.add_argument("--json", action="store_true", help="print the list (JSON) to stdout")
    agents.set_defaults(fn=_cmd_agents)
    _add_teams(esub)
    _add_threads(esub)


def _add_threads(esub: Any) -> None:
    """`nabla engine threads [list] [--caller tui|task|routine] [--json]`(D651 3단계) - 하위 명령이 없으면 목록이다. `teams` 처럼 두 자리의 선택지를 함께 받는다."""
    which = "only terminal chats (tui), delegated tasks (task) or Routines (routine)"
    threads = esub.add_parser("threads", help="chat engine conversations Nabla started (terminal chats, delegated tasks and Routines; needs the server)",
                              description="Chat engine conversations Nabla started: your terminal chats, the tasks it delegated to the engine and "
                                          "the Routines that run in Chat. Open a conversation in the Chat tab to read it. Needs the server.")
    threads.add_argument("--json", action="store_true", help="print the list (JSON) to stdout")
    threads.add_argument("--caller", choices=THREAD_CALLERS, help=which)
    tsub = threads.add_subparsers(dest="threads_cmd", metavar="{list}")
    listing = tsub.add_parser("list", help="every conversation, newest first (the default)")
    listing.add_argument("--json", action="store_true", default=argparse.SUPPRESS, help="print the list (JSON) to stdout")
    listing.add_argument("--caller", choices=THREAD_CALLERS, default=argparse.SUPPRESS, help=which)
    threads.set_defaults(fn=_cmd_threads)


def _add_teams(esub: Any) -> None:
    """`nabla engine teams [list|allow|deny|limit]`(D656) - 하위 명령이 없으면 목록이다. `--json` 은 `teams` 와 `list` 가 함께 받는다(아래 것의 기본값은 감춘다 -
    그러지 않으면 `--json list` 처럼 앞에 준 값을 아래 명령의 기본값이 덮는다)."""
    teams = esub.add_parser("teams", aliases=["squads"], help="teams chat agents can ask to run, and their limits: list · allow · deny · limit (needs the server)",
                             description="Teams chat agents can ask to run. Every run still waits for your approval in the Nabla Inbox. "
                                         "Needs the server.")
    teams.add_argument("--json", action="store_true", help="print the list (JSON) to stdout")
    ssub = teams.add_subparsers(dest="teams_cmd", metavar="{list,allow,deny,limit}")
    listing = ssub.add_parser("list", help="every saved team, whether chat agents can request runs of it, and the limits (the default)")
    listing.add_argument("--json", action="store_true", default=argparse.SUPPRESS, help="print the list (JSON) to stdout")
    allow = ssub.add_parser("allow", help="let chat agents request runs of these teams (each run still needs your approval in the Nabla Inbox)")
    allow.add_argument("team_ids", nargs="+", metavar="ID", help="a team id from `nabla engine teams`")
    deny = ssub.add_parser("deny", help="stop chat agents from requesting runs of these teams")
    deny.add_argument("team_ids", nargs="+", metavar="ID", help="a team id from `nabla engine teams`")
    limit = ssub.add_parser("limit", help="the highest permission chat agents can ask for in a team run")
    limit.add_argument("--max-permission", required=True, choices=TEAM_LIMITS, dest="max_permission",
                       help="plan reads and plans only; edits also lets the run edit files (full is never available)")
    teams.set_defaults(fn=_cmd_teams)


def _eprint(text: str) -> None:
    print(text, file=sys.stderr)


def _cmd_setup(args: Any) -> int:
    from backend import chat_engine, tasks

    try:
        done = chat_engine.setup(rotate_key=bool(args.rotate_key), server=args.server, repair=not args.no_repair)
    except chat_engine.EngineError as exc:
        _eprint(f"✗ {exc.message}" + (f" — {exc.hint}" if exc.hint else ""))
        return EXIT_REFUSED if exc.code in chat_engine.REPAIR_REFUSALS else 1
    except (tasks.TaskError, ValueError, OSError) as exc:
        _eprint(f"✗ Could not set up the chat engine connection ({type(exc).__name__}: {exc})")
        return 1
    for change in done["changed"]:
        _eprint("✓ " + CHANGE_NOTES.get(change, change))
    print(f"Connection key file: {done['key_file']}")
    print(f"Embed secret file: {done['embed_secret_file']}")
    print()
    for name, value in done["env"].items():
        print(f"{name}={value}")
    return 0


def _cmd_status(args: Any) -> int:
    from backend import chat_engine

    state = chat_engine.status()
    if args.json:
        print(json.dumps(state, ensure_ascii=False, indent=2))
        return 0
    print("Chat engine: " + ("set up" if state["configured"] else "not set up"))
    print(f"Web origin: {state['webOrigin'] or '(invalid)'}")
    print(f"Server origin: {state['serverOrigin'] or '(invalid)'}")
    # 갖추지 않은 설치는 엔진을 두드리지 않는다(chat_engine.status) - "답하지 않음" 이 아니라 확인하지 않았다고 쓴다. 두드렸는지는 status() 와 같은 조건
    # (서버 출처가 바르고 `nabla engine setup` 이 만든 것이 다 있다)으로 가린다 - 웹 출처만 틀린 판은 `configured` 가 거짓이어도 두드렸다(플랫폼 N7 수정 2)
    checked = state["reachable"] or state.get("managed") is not None or bool(state["serverOrigin"]) and not chat_engine.setup_problems()
    print("Engine server: " + (f"answering (version {state['version']})" if state["reachable"] and state["version"]
                               else "answering" if state["reachable"] else "not answering" if checked else "not checked until setup is done"))
    print(f"Connection: {chat_engine.CONNECTION_ID}")
    print(f"Connection key file: {chat_engine.key_file()}")
    print(f"Embed secret file: {chat_engine.embed_secret_file()}")
    for problem in state["problems"]:
        print(f"- {problem}")
    return 0


def _cmd_agents(args: Any) -> int:
    """`GET /api/engine/agents` 와 같은 목록(같은 함수) - 특화 에이전트마다 채팅의 선택기에 있는지, 없으면 그 까닭."""
    from backend import chat_engine

    listed = chat_engine.owner_listing()
    if args.json:
        print(json.dumps(listed, ensure_ascii=False, indent=2))
        return 0
    if not listed["agents"]:
        print("No specialized agents yet. Create one in Agent Hub.")
        return 0
    for row in listed["agents"]:
        where = "in chat" if row["eligibility"]["inChat"] else "not in chat"
        print(f"{row['agentId']}  {where}  ({row['instanceId']})")
        for reason in row["eligibility"]["reasons"]:
            print(f"  - {reason}")
    return 0


# ── `nabla engine teams`(D656) ─────────────────────────────────────────────────
def render_teams(view: dict[str, Any]) -> str:
    """`GET /api/engine/teams` 의 답 → 사람이 읽는 글. 허락한 팀이 앞이고, 저장된 파일이 없는 허락은 그 말을 붙인다. 폴더는 이름과 경로다(이 PC 주인의 화면이다)."""
    rows = [row for row in view.get("teams") or [] if isinstance(row, dict) and isinstance(row.get("id"), str)]
    lines = ["Teams chat agents can ask to run. Every run still waits for your approval in the Nabla Inbox."]
    if not rows:
        lines.append("  No saved teams yet. Make one in Agent Hub or Studio.")
    width = max((len(row["id"]) for row in rows), default=0)
    for row in sorted(rows, key=lambda r: not r.get("allowed")):
        mark = "allowed" if row.get("allowed") else "-      "
        name = str(row.get("name") or row["id"])
        note = "" if row.get("saved", True) else "  (no saved team with this id)"
        lines.append(f"  {mark}  {row['id']:<{width}}  {name}{note}")
    limit = view.get("max_permission")
    lines += ["", "Highest permission chat agents can ask for: "
              + (limit if isinstance(limit, str) else "not set (every request is refused)")]
    roots = [root for root in view.get("workspace_roots") or [] if isinstance(root, dict)]
    if roots:
        lines.append("Workspace roots:")
        lines += [f"  {root.get('name')}  {root.get('path')}" for root in roots]
    else:
        lines.append("Workspace roots: none (chat agents can ask only for runs without a workspace)")
    return "\n".join(lines)


def _cmd_teams(args: Any) -> int:
    """화면과 같은 REST 를 주인의 토큰으로 부른다. 쓰기는 id 마다 하나씩이고, 하나라도 거절되면 1 이다(나머지는 그대로 한다)."""
    from backend import cli_api

    client = cli_api.Client()
    try:
        legacy = args.engine_cmd == "squads"
        if legacy:
            _eprint("deprecated: engine squads is now engine teams")
        command = getattr(args, "teams_cmd", None) or "list"
        if command in ("allow", "deny"):
            wanted = command == "allow"
            failed = False
            for team_id in args.team_ids:
                try:
                    client.put("/api/engine/teams/" + quote(team_id, safe=""), {"allowed": wanted})
                except cli_api.ApiError as exc:
                    _eprint(f"✗ {team_id}: {exc.detail}")
                    failed = True
                    continue
                print(f"✓ {team_id}: " + ("chat agents can request runs" if wanted else "chat agents can no longer request runs"))
            return 1 if failed else 0
        if command == "limit":
            view = client.put("/api/engine/team-limits", {"max_permission": args.max_permission})
            print(f"✓ Highest permission chat agents can ask for: {view.get('max_permission')}")
            return 0
        view = client.get("/api/engine/teams")
        if legacy and args.json:
            from backend import team_compat

            view = team_compat.legacy_response(view)
        print(json.dumps(view, ensure_ascii=False, indent=2) if args.json else render_teams(view))
        return 0
    except cli_api.ServerUnavailable as exc:
        _eprint(f"✗ {exc} — start Nabla first")
        return 2
    except cli_api.ApiError as exc:
        _eprint(f"✗ {exc.detail}")
        return 1
    finally:
        client.close()


# ── `nabla engine threads`(D651 3단계) ──────────────────────────────────────────
def render_threads(view: dict[str, Any]) -> str:
    """`GET /api/engine/threads` 의 답 → 사람이 읽는 글. 줄마다 호출자(Terminal · Task · Routine) · 상대 · 엔진의 상태 · 마지막 걸음 시각과 스레드 id 다(Chat 탭에서 그 스레드를 연다)."""
    rows = [row for row in view.get("threads") or [] if isinstance(row, dict) and isinstance(row.get("threadId"), str)]
    if not rows:
        return "No chat engine conversations yet. Start one with nabla, or approve a delegated task that runs in Chat."
    lines = ["Chat engine conversations Nabla started (open one in the Chat tab):"]
    for row in rows:
        caller = row.get("caller") or {}
        target = row.get("target") or {}
        engine = row.get("engine") or {}
        who = "Terminal" if caller.get("kind") == "tui" else f"{str(caller.get('kind')).capitalize()} {caller.get('key')}"
        state = "closed" if row.get("closedAt") else (engine.get("status") or "unknown")
        waiting = f", {engine['pendingRequestCount']} waiting for you" if engine.get("pendingRequestCount") else ""
        agent = target.get("name") or target.get("agentId") or target.get("rosterAgent") or target.get("instanceId") or "an agent"
        title = row.get("title") or caller.get("label") or ""
        lines.append(f"  {row['threadId']}  {who}  {agent}  {state}{waiting}  {row.get('lastActivityAt') or ''}")
        if title:
            lines.append(f"      {title}")
    return "\n".join(lines)


def _cmd_threads(args: Any) -> int:
    """화면 · TUI 와 같은 REST 를 주인의 토큰으로 부른다(읽기만)."""
    from backend import cli_api

    client = cli_api.Client()
    try:
        caller = getattr(args, "caller", None)
        view = client.get("/api/engine/threads" + (f"?caller={caller}" if caller else ""))
        print(json.dumps(view, ensure_ascii=False, indent=2) if args.json else render_threads(view))
        return 0
    except cli_api.ServerUnavailable as exc:
        _eprint(f"✗ {exc} — start Nabla first")
        return 2
    except cli_api.ApiError as exc:
        _eprint(f"✗ {exc.detail}")
        return 1
    finally:
        client.close()
