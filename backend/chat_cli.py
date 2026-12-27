"""`nabla chat agents | start | send | show | sessions | stop` — 봇 대화(D587)를 CLI 에서 다룬다. 인자 없는 `nabla chat` 은 그대로 채팅 TUI 다.

두 모드다(cli PRD §3.1 과 같은 규칙).

- **연결 모드**(`--connection ID`) — 그 연결로 행동한다. MCP 도구(`backend/mcp/chat_tools.py`)와 **같은 `TaskDelegation` 메서드**를 부르므로 결과의 꼴이 `nabla mcp call` 과 같다.
  자격은 `--key-file`(그 연결의 열쇠 파일 — 값은 명령줄로 받지 않는다) 또는 전역 토큰이다. 개인 비서의 연결은 사람에게 물을 말과 확인 번호를 먼저 받고, 사람이 허락하면
  `--confirmation-id` 로 다시 부른다(D763). 그 밖의 연결의 지시는 사람이 Nabla 에서 승인한 뒤에 돈다.
- **사람 모드**(연결 없음) — 전역 토큰으로 사람의 라우트(`/api/chat/sessions*`)를 부른다: 목록 · 보기 · 멈추기 · 닫기. 대화를 시작하거나 지시를 보내는 것은 연결의 일이고,
  승인은 브라우저 세션만이라(D551) 여기에 없다 — 승인을 기다리는 지시가 있으면 Nabla 에서 승인하라고 말한다.

종료 코드는 `nabla mcp call` 과 같다: 0 결과 · 1 도구 · 서버의 거절(`--json` 이면 stdout 에 `{"error": …}`) · 2 사용법 · 파일 · 설정. 출력의 글은 영어다(CLI 출력).
무거운 모듈(httpx · 다리)은 실행할 때만 읽는다 — `nabla` 의 다른 명령이 느려지지 않게.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from typing import Any, Optional

DEFAULT_SERVER = "http://127.0.0.1:8000"
WAIT_DEFAULT = 1800                 # `--wait` 의 기본 상한(초)
TASK_FILE_MAX = 1_048_576           # `--task-file` 을 통째로 읽지 않는다
# `--caller-avatar` 의 상한 - `bot_identity.AVATAR_BYTES` · `AVATAR_SIDE` 와 같다(파서를 만들 때 그 모듈을 읽지 않으려고 적어 둔다 - 시험이 맞댄다)
CALLER_AVATAR_KB = 256
CALLER_AVATAR_SIDE = 1024
SUBCOMMANDS = ("agents", "start", "send", "show", "sessions", "stop", "settle")
_CONNECTION_ONLY = ("agents", "start", "send")
#: 시험이 서버 앱으로 바로 잇는 httpx 전송 - 실제 명령에서는 None(진짜 loopback 연결)이다
TRANSPORT: Any = None


class _Usage(Exception):
    """사용법 · 파일 · 설정의 문제 — 종료 2."""


def add_parsers(chat: argparse.ArgumentParser) -> None:
    """`nabla chat` 파서에 하위 명령을 단다. 하위 명령이 없으면 부모의 기본값(채팅 TUI)이 그대로다."""
    sub = chat.add_subparsers(dest="chat_cmd", metavar="{agents,start,send,show,sessions,stop,settle,audit}")

    def common(parser: argparse.ArgumentParser) -> None:
        parser.add_argument("--connection", metavar="ID", help="act as this Nabla connection (connection mode); omit to act as the owner with the API token")
        parser.add_argument("--key-file", metavar="PATH", help="the connection's key file (never put the key itself on the command line)")
        parser.add_argument("--token-file", metavar="PATH", help="read the API token from this file (NABLA_API_TOKEN wins)")
        parser.add_argument("--server", default=DEFAULT_SERVER, metavar="URL", help="running Nabla API (HTTP loopback only, default %(default)s)")
        parser.add_argument("--json", action="store_true", help="print the JSON answer")
        parser.set_defaults(fn=run)

    def message(parser: argparse.ArgumentParser) -> None:
        parser.add_argument("message", nargs="?", help="the instruction (or use --task-file PATH, or --task - to read standard input)")
        parser.add_argument("--confirmation-id", metavar="ID", help="the ID you got with the question, once your person said yes")
        parser.add_argument("--task-file", metavar="PATH", help="read the instruction from this UTF-8 or UTF-16 (with BOM) file")
        parser.add_argument("--task", metavar="-", help="give - to read the instruction from standard input")
        parser.add_argument("--request-id", metavar="ID", help="your own unique ID for this request; reuse it only to retry the identical request")
        parser.add_argument("--wait", action="store_true", help="wait until the instruction's answer arrives and print it")
        parser.add_argument("--timeout", type=int, default=WAIT_DEFAULT, metavar="S", help="give up waiting after this many seconds (default %(default)s)")
        # 봇 대화의 화자 신원(D593) - MCP 인자 `caller` 와 같은 칸이다(`backend/bot_identity.py`). 그림 파일은 실행할 때 읽는다
        parser.add_argument("--caller-name", metavar="NAME",
                            help="your own name when several bots share this connection, for example \"Nablanous PM\"; the owner sees it with via MCP")
        parser.add_argument("--caller-id", metavar="ID", help="a stable ID for that name (lowercase letters, digits, hyphens); later --caller-id alone is enough")
        parser.add_argument("--caller-avatar", metavar="PATH",
                            help=f"a PNG, JPEG or WebP picture of you, at most {CALLER_AVATAR_KB} KB and {CALLER_AVATAR_SIDE} pixels a side")

    agents = sub.add_parser("agents", help="list the agents, workspaces and limits a connection may chat with")
    common(agents)
    start = sub.add_parser("start", help="start a chat as a connection; a personal assistant first gets the question to ask its person")
    common(start)
    message(start)
    start.add_argument("--agent", required=True, metavar="ID", help="an agent from `nabla chat agents`")
    start.add_argument("--workspace", metavar="NAME", help="a workspace name from `nabla chat agents`, or name/folder")
    start.add_argument("--permission", choices=("plan", "edits"), help="plan (default) or edits, at most the connection's limit")
    start.add_argument("--model", metavar="NAME", help="one of the agent's models from `nabla chat agents`")
    start.add_argument("--effort", metavar="NAME", help="one of the efforts for that model")
    start.add_argument("--title", metavar="TEXT", help="a short title the owner sees")
    send = sub.add_parser("send", help="send the next instruction to a chat a connection started")
    common(send)
    message(send)
    send.add_argument("--session", required=True, metavar="SID", help="the chat's session ID")
    show = sub.add_parser("show", help="show a chat: status, waiting instructions and the transcript")
    common(show)
    show.add_argument("session", metavar="SID")
    show.add_argument("--after", type=int, metavar="N", help="connection mode: read the messages after this next_after")
    sessions = sub.add_parser("sessions", help="list chats (a connection's own, or the owner's chats that connections run)")
    common(sessions)
    sessions.add_argument("--status", metavar="S,S", help="connection mode: only these statuses, for example pending_approval,running")
    stop = sub.add_parser("stop", help="stop a chat's running turn and withdraw its waiting instructions")
    common(stop)
    stop.add_argument("session", metavar="SID")
    stop.add_argument("--close", action="store_true", help="also close the chat so it takes no more instructions")
    settle = sub.add_parser("settle", help="settle (archive) a finished chat, or reopen a settled chat")
    common(settle)
    settle.add_argument("session", metavar="SID")
    settle.add_argument("--reopen", action="store_true", help="reopen a settled chat instead of settling it")
    settle.add_argument("--summary", metavar="TEXT", help="optional brief outcome note when settling")
    # MCP 감사(D594) - 서버 없이 이 PC 의 원장을 읽는다(`nabla events` 와 같은 리더). 연결 열쇠 · 토큰이 필요 없다
    look = sub.add_parser("audit", help="show what connections did over MCP: every tool call they made and what the agents did in their chats",
                          description="Show what connections did over MCP, read from this computer's audit log without the server: every MCP tool "
                                      "call a connection made (reads too), its result and how long it took, and what the agents did in the chats "
                                      "connections run. Use the same NABLA_ROOT as the running server.")
    look.add_argument("--connection", metavar="ID", help="only this connection's rows")
    look.add_argument("--tool", metavar="NAME[,NAME]", help="only calls of these MCP tools, for example chat_get,chat_list")
    look.add_argument("--session", metavar="SID", help="only this chat")
    look.add_argument("--via", choices=("mcp", "cli"), help="only rows that came over MCP, or from the nabla chat commands of a connection")
    look.add_argument("--calls", action="store_true", help="only the tool calls, not what happened inside the chats")
    look.add_argument("--since", metavar="DATE", help="UTC date or ISO timestamp (inclusive)")
    look.add_argument("--limit", type=int, default=100, metavar="N", help="initial rows, from 1 to 500 (default 100)")
    look.add_argument("--json", action="store_true", help="print the rows and a cursor; with --follow, print JSON lines")
    look.add_argument("--follow", action="store_true", help="keep reading new rows; Ctrl-C stops")
    look.set_defaults(fn=_audit)


def _audit(args: argparse.Namespace) -> int:
    from backend import tracking_cli

    return tracking_cli.run_mcp(args)


# ── 입력 ────────────────────────────────────────────────────────────────────────────────────
def _read_text_file(path: str) -> str:
    try:
        with open(path, "rb") as handle:
            raw = handle.read(TASK_FILE_MAX + 1)
    except OSError:
        raise _Usage("Could not read the --task-file") from None
    if len(raw) > TASK_FILE_MAX:
        raise _Usage("The --task-file is larger than 1 MiB")
    try:
        return raw.decode("utf-16" if raw.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig")
    except UnicodeError:
        raise _Usage("The --task-file must be UTF-8, or UTF-16 with a BOM") from None


def _message(args: argparse.Namespace) -> str:
    given = [name for name, value in (("message", args.message), ("--task-file", args.task_file), ("--task", args.task)) if value is not None]
    if len(given) != 1:
        raise _Usage("Give the instruction once: as text, with --task-file PATH, or with --task - (standard input)")
    if args.task is not None:
        if args.task != "-":
            raise _Usage("--task takes - to read standard input")
        text = sys.stdin.read()
    elif args.task_file is not None:
        text = _read_text_file(args.task_file)
    else:
        text = args.message
    if not text.strip():
        raise _Usage("The instruction is empty")
    return text.strip()


def _request_id(args: argparse.Namespace) -> str:
    if args.request_id:
        return args.request_id
    import secrets

    return "cli-" + secrets.token_hex(8)        # 응답을 잃으면 같은 id 로 다시 보내라고 알린다(아래 `_retry_hint`)


def _caller(args: argparse.Namespace) -> Optional[dict]:
    """`--caller-name` · `--caller-id` · `--caller-avatar` → MCP 인자 `caller` 와 같은 칸(D593). 하나도 없으면 None. 그림 파일은 여기서 읽어 data: URL 로 싣고, 꼴 · 크기는
    서버와 같은 규칙(`bot_identity`)으로 미리 잰다 - 틀리면 경로를 되비추지 않고 종료 2 다."""
    if args.caller_name is None and args.caller_id is None and args.caller_avatar is None:
        return None
    from backend import bot_identity

    out: dict[str, Any] = {k: v for k, v in (("id", args.caller_id), ("name", args.caller_name)) if v is not None}
    if args.caller_avatar is not None:
        try:
            with open(args.caller_avatar, "rb") as handle:
                raw = handle.read(bot_identity.AVATAR_BYTES + 1)
        except OSError:
            raise _Usage("Could not read the --caller-avatar file") from None
        try:
            out["avatar"] = bot_identity.data_url(raw)
        except bot_identity.CallerError:
            raise _Usage(f"--caller-avatar must be a PNG, JPEG or WebP picture of at most {bot_identity.AVATAR_BYTES // 1024} KB "
                         f"and {bot_identity.AVATAR_SIDE} pixels a side") from None
    try:
        bot_identity.parse(out)
    except bot_identity.CallerError as exc:
        raise _Usage(str(exc).replace("caller.id", "--caller-id").replace("caller.name", "--caller-name")
                     .replace("caller needs a name", "--caller-* needs --caller-name")) from None
    return out


# ── 연결 모드 ─────────────────────────────────────────────────────────────────────────────────
def _service(args: argparse.Namespace):
    from backend import connection_keys
    from backend.task_delegation import DelegationError, TaskDelegation

    if args.key_file is not None and connection_keys.looks_like_key(args.key_file):
        raise _Usage("--key-file takes the path of a file that holds the key, not the key itself")
    try:
        return _Audited(TaskDelegation(args.server, connection=args.connection, key_file=args.key_file, token_file=args.token_file,
                                       transport=TRANSPORT))
    except DelegationError as exc:
        raise _Usage(str(exc)) from None


class _Audited:
    """연결 모드의 다리 — 이 명령이 부르는 MCP 도구의 짝 메서드 하나가 감사 한 줄이다(D594, `backend/mcp/call_audit.py`). MCP 도구와 같은 줄(`mcp.call`)을 `via: cli` 로
    남긴다 — 봇이 MCP 대신 이 명령을 써도 원장에서 빠지지 않는다(동등). `--wait` 의 읽기도 한 번마다 한 줄이다(MCP 의 `chat_get` 폴링과 같다). 메서드는 이름으로 꺼내지 않고 하나씩 적는다."""

    def __init__(self, service):
        self._service = service
        self.connection = service.connection

    def connection_doc(self, **kwargs):
        return self._service.connection_doc(**kwargs)

    def chat_agents(self, **kwargs):
        return self._call("chat_agents", self._service.chat_agents, kwargs)

    def chat_start(self, **kwargs):
        return self._call("chat_start", self._service.chat_start, kwargs)

    def chat_send(self, **kwargs):
        return self._call("chat_send", self._service.chat_send, kwargs)

    def chat_get(self, **kwargs):
        return self._call("chat_get", self._service.chat_get, kwargs)

    def chat_list(self, **kwargs):
        return self._call("chat_list", self._service.chat_list, kwargs)

    def chat_stop(self, **kwargs):
        return self._call("chat_stop", self._service.chat_stop, kwargs)

    def chat_settle(self, **kwargs):
        return self._call("chat_settle", self._service.chat_settle, kwargs)

    def _call(self, tool: str, method, kwargs: dict):
        started = time.perf_counter()
        out, problem = None, {"error": "The command did not finish", "code": "interrupted"}
        try:
            out = method(**kwargs)
            problem = None
            return out
        except Exception as exc:  # noqa: BLE001 — 기록하고 그대로 올린다(종료 코드는 `run` 이 정한다)
            from backend.task_delegation import SubmissionUnknown

            problem = {"error": str(exc), **({"code": "submission_unknown"} if isinstance(exc, SubmissionUnknown) else {})}
            raise
        finally:
            from backend.mcp import call_audit

            call_audit.record(connection=self.connection, tool=tool, transport="cli", via="cli", ok=problem is None,
                              seconds=time.perf_counter() - started, arguments={"session_id": kwargs.get("session_id")}, structured=out,
                              error_text="" if problem is None else json.dumps(problem))


def _connection_call(args: argparse.Namespace) -> dict:
    service = _service(args)
    conn = service.connection_doc(timeout=5.0)
    cmd = args.chat_cmd
    if cmd == "agents":
        return service.chat_agents(conn=conn)
    if cmd == "sessions":
        return service.chat_list(status=args.status, conn=conn)
    if cmd == "show":
        return service.chat_get(session_id=args.session, after=args.after, conn=conn)
    if cmd == "stop":
        return service.chat_stop(session_id=args.session, close=args.close, conn=conn)
    if cmd == "settle":
        return service.chat_settle(session_id=args.session, settled=not bool(args.reopen), summary=args.summary, conn=conn)
    from backend.task_delegation import SubmissionUnknown

    text, request_id = _message(args), _request_id(args)
    caller = _caller(args)
    try:
        if cmd == "start":
            out = service.chat_start(request_id=request_id, agent_id=args.agent, message=text, workspace=args.workspace,
                                     permission=args.permission, model=args.model, effort=args.effort, title=args.title, caller=caller,
                                     confirmation_id=args.confirmation_id, conn=conn)
        else:
            out = service.chat_send(session_id=args.session, request_id=request_id, message=text, caller=caller,
                                    confirmation_id=args.confirmation_id, conn=conn)
    except SubmissionUnknown as exc:
        # 응답을 잃었다 - 같은 request_id 로 다시 보내면 지시가 둘이 되지 않는다. 만든 id 를 알려야 다시 보낼 수 있다
        raise _Refused(f"{exc} Use --request-id {request_id}") from None
    out = {**out, "request_id": request_id}
    if args.wait and out.get("status") != "confirmation_required":
        out = _wait(service, conn, out, request_id, args.timeout)
    return out


def _answer_for(view: dict, request_id: str) -> Optional[dict]:
    """그 지시의 답 줄 — 질문 줄(`request_id`)의 id 를 가리키는 답. 없으면 None."""
    messages = view.get("messages") or []
    asked = next((m.get("id") for m in messages if m.get("role") == "user" and m.get("request_id") == request_id), None)
    return next((m for m in messages if asked and m.get("role") == "assistant" and m.get("reply_to") == asked), None)


def _wait(service, conn: dict, first: dict, request_id: str, timeout: int) -> dict:
    """그 지시의 답이 설 때까지 `poll_after_seconds` 간격으로 읽는다. 승인을 기다리면 그렇다고 한 번 말한다(stderr). 상한을 넘으면 마지막 답에 `timed_out` 을 단다."""
    deadline = time.monotonic() + max(1, timeout)
    sid = first.get("session_id")
    told = False
    view = first
    while True:
        answer = _answer_for(view, request_id)
        if answer is not None:
            return {**view, "answer": answer, "request_id": request_id}
        if view.get("status") == "closed":
            return {**view, "request_id": request_id}
        # 앞선 차례가 아직 돌면 대화 상태는 running 이고 새 지시의 승인 대기는 waiting 에만 보인다.
        if not told and (view.get("status") == "pending_approval" or any(
            row.get("request_id") == request_id and row.get("status") == "pending_approval"
            for row in view.get("waiting") or []
        )):
            print("Waiting for the owner to approve this instruction in Nabla…", file=sys.stderr, flush=True)
            told = True
        if time.monotonic() >= deadline:
            return {**view, "request_id": request_id, "timed_out": True}
        time.sleep(min(max(1, int(view.get("poll_after_seconds") or 5)), max(1, int(deadline - time.monotonic()))))
        view = service.chat_get(session_id=sid, after=0, conn=conn)


# ── 사람 모드 ─────────────────────────────────────────────────────────────────────────────────
def _human_call(args: argparse.Namespace) -> Any:
    from urllib.parse import quote

    import httpx

    from backend import api_auth
    from backend.task_delegation import DelegationError, TaskDelegation

    if args.chat_cmd in _CONNECTION_ONLY:
        raise _Usage(f"`nabla chat {args.chat_cmd}` acts as a connection: give --connection ID (and its --key-file). "
                     "A person starts chats in the Nabla app")
    if args.key_file is not None:
        raise _Usage("--key-file is for --connection")
    try:
        TaskDelegation(args.server, connection="nabla-cli")          # 같은 주소 검사(HTTP loopback 만) - 연결 id 는 쓰지 않는다
        headers = api_auth.bearer_headers(args.token_file)
    except (DelegationError, api_auth.TokenError) as exc:
        raise _Usage(str(exc)) from None
    if args.chat_cmd == "sessions":
        method, path, body = "GET", "/api/chat/sessions", None
    elif args.chat_cmd == "show":
        method, path, body = "GET", "/api/chat/sessions/" + quote(args.session, safe=""), None
    elif args.chat_cmd == "settle":
        payload: dict[str, Any] = {"settled": not bool(args.reopen)}
        if args.summary:
            payload["summary"] = args.summary
        method, path, body = "POST", "/api/chat/sessions/" + quote(args.session, safe="") + "/settle", payload
    else:
        method, path, body = "POST", "/api/chat/sessions/" + quote(args.session, safe="") + "/stop", {"close": bool(args.close)}
    try:
        with httpx.Client(base_url=args.server.rstrip("/"), timeout=30.0, follow_redirects=False, trust_env=False, headers=headers,
                          transport=TRANSPORT) as client:
            res = client.request(method, path, json=body)
    except httpx.ConnectError:
        raise _Refused("Nabla is not reachable. Start Nabla, then try again") from None
    except httpx.RequestError:
        raise _Refused("Nabla did not answer in time. Try again") from None
    if res.status_code == 401:
        raise _Refused("Nabla authentication failed. Check NABLA_API_TOKEN or the API token file, then try again")
    try:
        doc = res.json()
    except ValueError:
        doc = None
    if not res.is_success:
        detail = doc.get("detail") if isinstance(doc, dict) else None
        raise _Refused(detail if isinstance(detail, str) and detail else f"Nabla refused the request (HTTP {res.status_code})")
    if args.chat_cmd == "sessions":
        return {"chats": [row for row in (doc or {}).get("sessions") or [] if isinstance(row, dict) and row.get("operator")]}
    return doc


class _Refused(Exception):
    """서버 · 도구의 거절 — 종료 1."""


# ── 그리기 ──────────────────────────────────────────────────────────────────────────────────
def _render(args: argparse.Namespace, out: Any) -> str:
    if args.json:
        return json.dumps(out, ensure_ascii=False, indent=2)
    cmd = args.chat_cmd
    if cmd == "agents":
        lines = [f"{a.get('agent_id')}  {a.get('name')}  models: {', '.join(m.get('model') for m in a.get('models') or []) or 'default'}"
                 for a in out.get("agents") or []]
        lines.append(f"Workspaces: {', '.join(out.get('workspaces') or []) or 'none (scratch folder)'} · permission up to {out.get('max_permission')}")
        return "\n".join(lines)
    if cmd == "sessions":
        rows = out.get("chats") or []
        if not rows:
            return "No chats"
        return "\n".join(f"{r.get('session_id') or r.get('id')}  {r.get('status') or ''}  {r.get('title') or ''}".rstrip() for r in rows)
    if out.get("status") == "confirmation_required":                   # 아직 아무것도 시작하지 않았다 - 사람에게 물을 말과 다시 부르는 법이다
        return (f"{out.get('question')}\n{out.get('question_ko')}\n"
                f"After a yes, run this again with --request-id {out['request_id']} --confirmation-id {out.get('confirmation_id')}")
    if "operated" in out or "operator" in out:                         # 사람 모드의 보기 · 멈춤 - 대화 문서 그대로
        return _render_owner(out)
    return _render_view(out)


def _render_view(view: dict) -> str:
    head = f"{view.get('session_id')} · {view.get('status')} · {(view.get('agent') or {}).get('name') or ''}"
    lines = [head]
    for m in view.get("messages") or []:
        who = "You" if m.get("from") == "you" else "Owner" if m.get("from") == "owner" else (m.get("agent") or "Agent")
        tail = f" [{m['status']}]" if m.get("status") else ""
        lines.append(f"{who}{tail}: {m.get('text')}")
    for q in view.get("waiting") or []:
        lines.append(f"Waiting ({q.get('status')}): {q.get('text')}")
    if view.get("timed_out"):
        lines.append("Stopped waiting: read it later with `nabla chat show`")
    if view.get("status") == "pending_approval":
        lines.append("The owner approves instructions in the Nabla app.")
    if view.get("control") == "owner":
        lines.append("The owner took over this chat. Ask the owner to hand it back.")
    elif view.get("owner_turn"):
        lines.append("The owner is writing in this chat. Wait for that turn before you send more.")
    return "\n".join(lines)


def _render_owner(doc: dict) -> str:
    op = doc.get("operator") or {}
    status = (doc.get("operated") or {}).get("status") or ""
    lines = [f"{doc.get('id')} · {status} · started by {op.get('name') or op.get('id')} via MCP"]
    for m in doc.get("messages") or []:
        who = f"{op.get('name') or op.get('id')} via MCP" if str(m.get("author") or "").startswith("conn:") else ("Agent" if m.get("role") == "assistant" else "You")
        tail = f" [{m['status']}]" if m.get("status") else ""
        lines.append(f"{who}{tail}: {m.get('text')}")
    for q in doc.get("queue") or []:
        lines.append(f"Waiting ({'approved' if q.get('approval') == 'approved' else 'needs your approval'}): {q.get('text')}")
    if any(q.get("approval") != "approved" and q.get("author") != "owner" for q in doc.get("queue") or []):
        lines.append("Approve or reject waiting instructions in the Nabla app (Chat).")
    if (doc.get("operated") or {}).get("control"):
        lines.append(f"You took over this chat. {op.get('name') or op.get('id')} cannot send instructions until you hand it back in the Nabla app.")
    return "\n".join(lines)


#: 연결 모드 · 사람 모드 둘 다 MCP 다리(`backend/task_delegation.py`)로 서버에 닿는다. 그 모듈은 공개판에 싣지 않으므로(2026-11-14 결정, D663) 없는 설치에서는
#: 이 명령도 없다 - `nabla network` 도 같은 것을 묻는다
BRIDGE = "backend.task_delegation"


def bridge_missing(command: str) -> bool:
    """다리가 없는 설치면 그렇다고 알리고 참 - 다리를 import 하다 `ModuleNotFoundError` 트레이스로 넘어지지 않게 먼저 묻는다."""
    from backend import optional_modules

    if optional_modules.present(BRIDGE):
        return False
    print(f"✗ `nabla {command}` is not available in this build of Nabla: it needs the MCP bridge, which this build does not include",
          file=sys.stderr)
    return True


def run(args: argparse.Namespace) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError, OSError):
            pass
    if bridge_missing(f"chat {args.chat_cmd}"):
        return 2
    from backend.task_delegation import DelegationError

    try:
        out = _connection_call(args) if args.connection else _human_call(args)
    except _Usage as exc:
        print(f"✗ {exc}", file=sys.stderr)
        return 2
    except (_Refused, DelegationError) as exc:
        message = str(exc)
        if args.json:
            print(json.dumps({"error": message}, ensure_ascii=False))
        else:
            print(f"✗ {message}", file=sys.stderr)
        return 1
    print(_render(args, out))
    return 0
