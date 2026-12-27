"""`nabla trust show | set` — 같은 주인의 믿는 에이전트 정책(D741)을 CLI 에서 보고 고친다.

REST(`GET` · `PUT /api/agent-trust`)를 로컬 API 토큰으로 부른다. 켜기(넓히기)는 브라우저 세션만이라 토큰으로는 끄기만 된다 — 서버가 403 으로 거절하고
이 명령은 그 문장을 그대로 보여 준다(종료 코드 1). 인계(`auto_handoffs`)는 D750 로 늘 켜짐이라 고치는 낱말이 없고 `show` 에 상태로만 선다.
MCP 도구는 없다(에이전트가 자기 신뢰를 넓히지 못한다, `action_parity` 의 `agent_trust_policy` 줄).
모듈 최상위는 표준 라이브러리만 import 해 `nabla` 시작 비용을 지키며(G11), 실행할 때만 `backend.cli_api` 를 읽는다. 출력의 글은 영어다(CLI 출력).
"""
from __future__ import annotations

import argparse
import json
import sys
from typing import Any, Optional

#: CLI 의 낱말 → 정책 칸. 화면의 줄과 같은 이름이다
_FLAGS = (("messages", "open_messages", "Message each other"),)
#: `show` 가 보이는 칸 - 인계는 고칠 수 없는 늘 켜짐이라(D750) 정책 파일을 못 읽을 때만 꺼짐으로 선다
_SHOWN = (("auto_handoffs", "Hand off without asking"), ("open_messages", "Message each other"))


def _eprint(text: str) -> None:
    print(text, file=sys.stderr)


def _render(doc: dict[str, Any]) -> str:
    lines = ["Trusted assistants of the same owner"]
    for field, label in _SHOWN:
        on = "always on" if field == "auto_handoffs" else "on"
        lines.append(f"  {label}: {on if doc.get(field) else 'off'}")
    if doc.get("unreadable"):
        lines.append("  The settings file could not be read, so both stay off until you save them again in the browser")
    return "\n".join(lines)


def main(args: Any, client: Any = None) -> int:
    from backend import cli_api

    own = client is None
    client = client or cli_api.Client()
    as_json = bool(getattr(args, "json", False))
    try:
        cmd = getattr(args, "trust_cmd", None)
        if cmd == "show":
            out = client.get("/api/agent-trust")
        elif cmd == "set":
            body = {field: getattr(args, flag) == "on" for flag, field, _label in _FLAGS if getattr(args, flag, None)}
            if not body:
                _eprint("✗ Give --messages on|off")
                return 2
            out = client.put("/api/agent-trust", body)
        else:
            _eprint("✗ Choose a subcommand: show or set")
            return 2
        print(json.dumps(out, ensure_ascii=False, indent=2) if as_json else _render(out))
        return 0
    except cli_api.ServerUnavailable as exc:
        _eprint(f"✗ {exc} — start Nabla first")
        return 2
    except cli_api.ApiError as exc:
        _eprint(f"✗ {exc.detail}")
        return 1
    finally:
        if own:
            client.close()


def add_parsers(sub: argparse._SubParsersAction, *, prog: Optional[str] = None) -> argparse.ArgumentParser:
    extra = {"prog": prog} if prog else {}
    top = sub.add_parser(
        "trust",
        help="whether your assistants message each other without pairing (needs the server)",
        description="Trusted assistants of the same owner. Messages: this computer's connections and your Agent Hub assistants that "
                    "have Messages on can message each other without pairing. Handoffs: a handoff that names an agent in the "
                    "same space always applies without your Accept when both have Handoffs on. Running tasks, other spaces and "
                    "start approvals still wait for you. Turning messages on needs the browser; the CLI can turn them off.",
        **extra,
    )
    tsub = top.add_subparsers(dest="trust_cmd", required=True, metavar="{show,set}")
    show = tsub.add_parser("show", help="show the settings")
    show.add_argument("--json", action="store_true")
    setp = tsub.add_parser("set", help="turn messages on or off (on needs the browser)")
    setp.add_argument("--messages", choices=("on", "off"), help="message each other without pairing")
    setp.add_argument("--json", action="store_true")
    top.set_defaults(fn=main)
    return top
