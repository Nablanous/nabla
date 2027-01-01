"""`nabla network team | send | inbox | status` — Nabla network(D592)를 CLI 에서 다룬다(연결 모드).

MCP 도구(`backend/mcp/message_tools.py`)와 **같은 `TaskDelegation` 메서드**를 부르므로 결과의 꼴이 `nabla mcp call` 과 같다(`--json`). 연결로만 행동한다 — `--connection ID` 와
`--key-file`(그 연결의 열쇠 파일 — 값은 명령줄로 받지 않는다) 또는 전역 토큰. 사람은 받는 대화(Chat)에서 메일을 보고, 대화를 Nabla network 에 여는 것은 브라우저 세션만이다.

종료 코드는 `nabla chat` 과 같다: 0 결과 · 1 도구 · 서버의 거절(보내기가 `refused` 이면 1 — 보내지 않았다. 받는 이가 여럿이면 하나라도 거절되면(`partial`) 1) · 2 사용법 · 파일 · 설정.
`--to` 는 되풀이하거나 쉼표로 이어 최대 8명에게 한 번에 보낸다(D741 - MCP `send_message` 의 쉼표 주소와 같은 글로 넘긴다). 출력의 글은 영어다(CLI 출력).
메시지 입력(위치 인자 · `--task-file PATH` · `--task -`)과 request_id 짓기는 `nabla chat` 의 것을 그대로 쓴다. 무거운 모듈(httpx · 다리)은 실행할 때만 읽는다.
"""
from __future__ import annotations

import argparse
import json
import sys
from typing import Any

from backend import chat_cli

SUBCOMMANDS = ("team", "send", "inbox", "status")
#: 시험이 서버 앱으로 바로 잇는 httpx 전송 - 실제 명령에서는 None(진짜 loopback 연결)이다
TRANSPORT: Any = None


def add_parsers(sub: argparse._SubParsersAction) -> None:
    """`nabla` 의 하위 명령 묶음에 `network` 를 단다."""
    net = sub.add_parser("network", help="Nabla network: message other agents' chats and inboxes as a connection (team · send · inbox · status)",
                         description="Act as a Nabla connection on Nabla network: list who you can message, send a message to up to 8 chats or "
                                     "agents at once, read your inbox and check your sent messages. A chat run by a connection paired with yours answers "
                                     "a message at once; any other chat's agent reads it at that chat's next turn. The same calls as the MCP tools list_team, send_message, "
                                     "check_inbox and message_status.")
    nsub = net.add_subparsers(dest="network_cmd", required=True, metavar="{team,send,inbox,status}")

    def common(parser: argparse.ArgumentParser) -> None:
        parser.add_argument("--connection", required=True, metavar="ID", help="act as this Nabla connection")
        parser.add_argument("--key-file", metavar="PATH", help="the connection's key file (never put the key itself on the command line)")
        parser.add_argument("--token-file", metavar="PATH", help="read the API token from this file instead (NABLA_API_TOKEN wins)")
        parser.add_argument("--server", default=chat_cli.DEFAULT_SERVER, metavar="URL", help="running Nabla API (HTTP loopback only, default %(default)s)")
        parser.add_argument("--json", action="store_true", help="print the JSON answer")
        parser.set_defaults(fn=run)

    team = nsub.add_parser("team", help="list who this connection can message: chats (chat:ID) and agents (pa:ID)")
    common(team)
    team.add_argument("--filter", metavar="TEXT", help="only recipients whose name, agent, workspace or address contains this text")
    send = nsub.add_parser("send", help="send a message to one or more recipients from `nabla network team`")
    common(send)
    send.add_argument("message", nargs="?", help="the message (or use --task-file PATH, or --task - to read standard input)")
    send.add_argument("--task-file", metavar="PATH", help="read the message from this UTF-8 or UTF-16 (with BOM) file")
    send.add_argument("--task", metavar="-", help="give - to read the message from standard input")
    send.add_argument("--to", required=True, action="append", metavar="ADDRESS",
                      help="an address from `nabla network team`, such as chat:ID or pa:ID. Repeat it or separate addresses with commas "
                           "to reach up to 8 recipients at once")
    send.add_argument("--reply-to", metavar="ID", help="the id of a message you received, when this answers it")
    send.add_argument("--request-id", metavar="ID", help="your own unique ID for this message; reuse it only to retry the identical message")
    inbox = nsub.add_parser("inbox", help="read the messages other agents sent this connection, oldest first")
    common(inbox)
    inbox.add_argument("--wait", type=int, default=0, metavar="S", help="wait up to S seconds (at most 30) for a message when none is waiting")
    inbox.add_argument("--ack", action="append", metavar="ID", help="mark a message from your previous inbox read as read (repeatable)")
    status = nsub.add_parser("status", help="check messages you sent: queued, handed, read, replied, expired or unknown")
    common(status)
    status.add_argument("ids", nargs="+", metavar="ID", help="message ids from `nabla network send`")


def _service(args: argparse.Namespace):
    from backend import connection_keys
    from backend.task_delegation import DelegationError, TaskDelegation

    if args.key_file is not None and connection_keys.looks_like_key(args.key_file):
        raise chat_cli._Usage("--key-file takes the path of a file that holds the key, not the key itself")
    try:
        return TaskDelegation(args.server, connection=args.connection, key_file=args.key_file, token_file=args.token_file, transport=TRANSPORT)
    except DelegationError as exc:
        raise chat_cli._Usage(str(exc)) from None


def _call(args: argparse.Namespace) -> dict:
    from backend.task_delegation import SubmissionUnknown

    service = _service(args)
    conn = service.connection_doc(timeout=5.0)
    cmd = args.network_cmd
    if cmd == "team":
        return service.list_team(filter=args.filter, conn=conn)
    if cmd == "inbox":
        if not 0 <= args.wait <= 30:
            raise chat_cli._Usage("--wait takes 0 to 30 seconds")
        return service.check_inbox(wait_secs=args.wait or None, ack=args.ack or None, conn=conn)
    if cmd == "status":
        return service.message_status(ids=list(args.ids), conn=conn)
    text, request_id = chat_cli._message(args), chat_cli._request_id(args)
    # 되풀이한 `--to` 는 MCP 와 같은 쉼표 글 하나로 넘긴다 - 하나면 지금까지와 같은 글이다. 나누기 · 중복 · 상한은 서버(`network_mail.recipients`)가 잰다
    to = ", ".join(part.strip() for part in args.to if part and part.strip())
    if not to:
        raise chat_cli._Usage("--to takes an address from `nabla network team`")
    try:
        out = service.send_message(to=to, message=text, request_id=request_id, reply_to=args.reply_to, conn=conn)
    except SubmissionUnknown as exc:
        # 응답을 잃었다 - 같은 request_id 로 다시 보내면 메일이 둘이 되지 않는다. 지은 id 를 알려야 다시 보낼 수 있다
        raise chat_cli._Refused(f"{exc} Use --request-id {request_id}") from None
    return {**out, "request_id": request_id}


def _render(args: argparse.Namespace, out: dict) -> str:
    if args.json:
        return json.dumps(out, ensure_ascii=False, indent=2)
    cmd = args.network_cmd
    if cmd == "team":
        lines = []
        for m in out.get("members") or []:
            extra = " · ".join(str(m[k]) for k in ("agent", "run_by", "status", "workspace") if m.get(k))
            mark = "  (you)" if m.get("you") else ""
            lines.append(f"{m.get('address')}  {m.get('name')}{('  ' + extra) if extra else ''}  [{m.get('tier')}]{mark}")
        return "\n".join(lines) or "No one to message yet. Ask the owner to pair this connection with another in Nabla"
    if cmd == "send":
        if isinstance(out.get("to"), list):
            lines = [f"queued {m.get('id')} to {m.get('to')}" if m.get("state") == "queued"
                     else f"refused {m.get('to')} ({m.get('code')}): {m.get('note')}"
                     for m in out.get("messages") or [] if isinstance(m, dict)]
            lines.append(f"{out.get('sent', 0)} sent, {out.get('refused', 0)} refused — {out.get('note')}")
            return "\n".join(lines)
        if out.get("state") == "refused":
            return f"refused ({out.get('code')}): {out.get('note')}"
        if out.get("state") == "posted":                             # 채널에서 불린 말의 답(D911)
            return f"posted {out.get('id')} to {out.get('to')} — {out.get('note')}"
        return f"queued {out.get('id')} to {out.get('to')} — {out.get('note')}"
    if cmd == "inbox":
        rows = out.get("messages") or []
        if not rows:
            return "No new messages"
        lines = []
        for m in rows:
            lines.append(f"{m.get('id')} from {m.get('from_name') or m.get('from')} ({m.get('from')}) at {m.get('sent_at')}"
                         + (f", replying to {m['reply_to']}" if m.get("reply_to") else ""))
            lines.extend("  " + line for line in str(m.get("text") or "").splitlines())
        lines.append("Mark them read with --ack ID")
        return "\n".join(lines)
    return "\n".join(f"{m.get('id')}  {m.get('state')}" + (f"  {m.get('to')}" if m.get("to") else "") for m in out.get("messages") or [])


def run(args: argparse.Namespace) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError, OSError):
            pass
    if chat_cli.bridge_missing(f"network {args.network_cmd}"):
        return 2
    from backend.task_delegation import DelegationError

    try:
        out = _call(args)
    except chat_cli._Usage as exc:
        print(f"✗ {exc}", file=sys.stderr)
        return 2
    except (chat_cli._Refused, DelegationError) as exc:
        message = str(exc)
        if args.json:
            print(json.dumps({"error": message}, ensure_ascii=False))
        else:
            print(f"✗ {message}", file=sys.stderr)
        return 1
    print(_render(args, out))
    return 1 if args.network_cmd == "send" and out.get("state") in ("refused", "partial") else 0
