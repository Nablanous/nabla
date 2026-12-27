"""`nabla tasks` · `nabla tasks list` · `nabla tasks show <ref>` — Tasks 보드(D590)의 CLI 짝.

화면과 같은 REST(`GET /api/task-board` · `GET /api/task-board/{ref}`)를 로컬 토큰으로 부른다(`backend/cli_api.Client`) — 묶음 · 상태 · 귀속의 판정을 CLI 에 다시 짓지 않는다.
`--json` 은 REST 응답 그대로(계약 `nabla.task_board/1`, D597)다. 종료 코드: 0 결과 · 1 서버가 거절함 · 2 사용법 · 서버에 닿지 않음. 글은 영어이고 경로는 찍지 않는다(폴더는 이름만).

목록은 화면과 같이 `In progress` · `Done` 두 묶음이고 줄마다 범위(`Personal` · 조직 이름)와 프로젝트가 선다. 파서는 D597 의 거름(범위 · 조직 · 묶음 · 상태 · 맡은 쪽 · 변경분 · 쪽)까지 받는
`add_parsers` 하나이고 `nabla tasks`(`backend/cli.py`)와 호환 입구 `python -m backend.task_board_cli` 가 함께 쓴다. 이 모듈은 머리에서 표준 라이브러리만 읽으므로
`nabla` 가 서브파서를 지을 때 불러도 HTTP · 보드 모듈을 읽지 않는다(G11 - `cli_api` 는 `main` 이 실행할 때 읽는다).
"""
from __future__ import annotations

import argparse
import json
import shlex
import string
import sys
import time
from datetime import datetime
from typing import Any, Optional
from urllib.parse import quote, urlencode

STATUS_WORD = {"waiting": "Waiting for you", "running": "Running", "failed": "Failed", "stopped": "Stopped", "done": "Done",
               "not_started": "Not started", "declined": "Declined", "withdrawn": "Withdrawn"}
WAITING_WORD = {"approval": "Approval", "cost_approval": "Cost approval", "run_request": "Run request", "permission": "Permission", "review": "Review"}
HISTORY_WORD = {"initial": "first run", "retry": "retry", "follow_up": "follow-up", "turn": "turn", "run": "run"}


def _eprint(text: str) -> None:
    print(text, file=sys.stderr)


def _ago(stamp: Any, now: Optional[float] = None) -> str:
    if not isinstance(stamp, str) or not stamp:
        return "—"
    try:
        moment = datetime.fromisoformat(stamp.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return "—"
    seconds = max(0, int((now if now is not None else time.time()) - moment))
    if seconds < 60:
        return "just now"
    if seconds < 3600:
        return f"{seconds // 60}m ago"
    if seconds < 86400:
        return f"{seconds // 3600}h ago"
    return f"{seconds // 86400}d ago"


def status_word(item: dict[str, Any]) -> str:
    word = STATUS_WORD.get(str(item.get("status")), str(item.get("status") or ""))
    waiting = WAITING_WORD.get(str(item.get("waiting_on") or ""))
    return f"{word} ({waiting})" if waiting and item.get("status") == "waiting" else word


def assignee_line(item: dict[str, Any]) -> str:
    who = item.get("assignee") if isinstance(item.get("assignee"), dict) else {}
    name = str(who.get("name") or who.get("id") or "—")
    return f"Team · {name}" if who.get("kind") == "team" else name


def manager_line(item: dict[str, Any]) -> str:
    who = item.get("manager") if isinstance(item.get("manager"), dict) else None
    if who is None:
        return "Unassigned"
    return str(who.get("name") or who.get("id") or "Unassigned")


def executor_line(item: dict[str, Any]) -> str:
    who = item.get("executor") if isinstance(item.get("executor"), dict) else None
    if who is None:
        return "—"
    name = str(who.get("name") or who.get("id") or "—")
    return f"Team · {name}" if who.get("kind") == "team" else name


def _cell(text: str, width: int) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= width else text[: max(1, width - 1)] + "…"


def scope_line(item: dict[str, Any]) -> str:
    """범위 · 프로젝트 한 칸 - `Personal · nabla-dev` · `Acme · acme-site` · 배정을 모르면 `Unknown scope`."""
    scope = item.get("scope") if isinstance(item.get("scope"), dict) else {}
    place = item.get("project") if isinstance(item.get("project"), dict) else None
    project = str(place.get("name") or place.get("id")) if place else "No project"
    if scope.get("kind") == "workspace":
        org = scope.get("org") if isinstance(scope.get("org"), dict) else {}
        return f"{org.get('name') or 'Organization'} · {project}"
    if scope.get("kind") == "unresolved":
        return f"Unknown scope · {project}"
    return f"Personal · {project}"


def requester_line(item: dict[str, Any]) -> str:
    """`From` 한 칸 - 맡긴 쪽의 이름이고, 채팅 엔진의 실행 요청(D655)이면 화면의 `Requested` 와 같은 글(`<에이전트> in Chat, in “<스레드 제목>”`, 제목이 없으면
    `… in an engine thread` - D657)이다. 엔진 스레드의 제목은 바깥에서 지은 글이라 그대로 싣는다."""
    who = item.get("requester") if isinstance(item.get("requester"), dict) else {}
    name = str(who.get("name") or "").strip()
    if who.get("kind") == "engine":
        title = who.get("thread_title").strip() if isinstance(who.get("thread_title"), str) else ""
        return f"{name or 'An agent'} in Chat, in " + (f"“{title}”" if title else "an engine thread")
    return name or "—"


_PHASE_WORD = {"in_progress": "In progress", "done": "Done"}


#: 다음 쪽 명령에 실을 거름 - `nabla tasks list` 의 플래그 이름이 REST 의 칸 이름과 같다
_PAGE_FLAGS = ("kind", "team", "project", "scope", "org", "phase", "status", "assignee", "manager", "executor", "since", "limit")
_PAGE_DEFAULTS = {"kind": "all", "limit": 100}
#: D597 의 거름과 쪽 커서 - 값이 있을 때만 REST 에 싣는다(차례가 질의 글의 차례다)
_CONTRACT_FLAGS = ("scope", "org", "phase", "status", "assignee", "manager", "executor", "since", "cursor")
_SHELL_PLAIN = frozenset(string.ascii_letters + string.digits + "_-.:,=+/@")


def next_page(query: Optional[dict[str, Any]], cursor: str) -> str:
    """다음 쪽의 명령 - 이 쪽과 같은 거름에 커서만 더한다. 커서는 정렬 자리만 들고 거름과 묶이지 않으므로(keyset), 거름을 빼면 다른 목록의 다음 쪽이 된다."""
    parts = ["nabla tasks list"]
    for name in _PAGE_FLAGS:
        value = (query or {}).get(name)
        if value in (None, "") or _PAGE_DEFAULTS.get(name) == value:
            continue
        parts.append(f"--{name} {_shell_word(str(value))}")
    parts.append(f"--cursor {_shell_word(str(cursor))}")
    return " ".join(parts)


def _shell_word(value: str) -> str:
    return value if value and set(value) <= _SHELL_PLAIN else shlex.quote(value)


def render_list(doc: dict[str, Any], *, now: Optional[float] = None, query: Optional[dict[str, Any]] = None) -> str:
    """두 묶음(`In progress` · `Done`)의 줄 - 상태 낱말은 결말 그대로다(실패 · 멈춤 · 거절 · 철회 · 만료는 Done 묶음에 들어도 그 낱말)."""
    items = [it for it in doc.get("items") or [] if isinstance(it, dict)]
    if not items:
        return "No tasks yet. Work you give to agents and teams shows up here."
    groups: dict[str, list[dict[str, Any]]] = {"in_progress": [], "done": []}
    for item in items:
        phase = item.get("phase") if item.get("phase") in groups else ("in_progress" if item.get("status") in ("waiting", "running", "not_started") else "done")
        groups[phase].append(item)
    lines: list[str] = []
    for phase in ("in_progress", "done"):
        rows = groups[phase]
        if not rows:
            continue
        lines.append(f"{_PHASE_WORD[phase]} · {len(rows)}")
        for item in rows:
            word = "Expired" if item.get("outcome") == "expired" else status_word(item)
            lines.append("  " + "  ".join([
                _cell(word, 28).ljust(28), _cell(item.get("title") or "", 40).ljust(40),
                _cell(assignee_line(item), 22).ljust(22), _cell(scope_line(item), 26).ljust(26),
                _ago(item.get("updated_at"), now).ljust(9), str(item.get("ref") or ""),
            ]).rstrip())
    total = doc.get("total") if isinstance(doc.get("total"), int) else len(items)
    lines.append(f"Showing {len(items)} of {total} tasks." if total != len(items) else f"{total} {'task' if total == 1 else 'tasks'}.")
    if doc.get("next_cursor"):
        # 쪽을 넘기는 명령을 이 쪽의 거름과 함께 그대로 적는다(Codex #427 2차 5)
        lines.append("More: " + next_page(query, str(doc["next_cursor"])))
    return "\n".join(lines)


def render_detail(doc: dict[str, Any], *, now: Optional[float] = None) -> str:
    lines = [str(doc.get("title") or "Task")]
    status = status_word(doc)
    if doc.get("failure"):
        status += f" — {doc['failure']}"
    place = doc.get("project") if isinstance(doc.get("project"), dict) else None
    folder = doc.get("folder") if isinstance(doc.get("folder"), dict) else {}
    facts = [("Status", status), ("Assignee", assignee_line(doc))]
    if "manager" in doc:
        facts.append(("Manager", manager_line(doc)))
    if isinstance(doc.get("executor"), dict):
        facts.append(("Executor", executor_line(doc)))
    facts += [("Scope", scope_line(doc).split(" · ", 1)[0]),
              ("Project", place["name"] if place else "No project"),
              ("Folder", folder.get("name") or "—"), ("From", requester_line(doc)), ("Updated", _ago(doc.get("updated_at"), now)),
              ("Ref", doc.get("ref") or "")]
    step = doc.get("step") if isinstance(doc.get("step"), dict) else None
    if step:
        facts.insert(2, ("Step", f"{step.get('role') or step.get('node')} ({STATUS_WORD.get(step.get('state') or '', step.get('state') or '')})"))
    upcoming = doc.get("next_step") if isinstance(doc.get("next_step"), dict) else None
    if upcoming:
        facts.insert(3 if step else 2, ("Next", str(upcoming.get("role") or upcoming.get("node"))))
    lines += [f"{label:<10} {value}" for label, value in facts]
    waiting = doc.get("waiting") if isinstance(doc.get("waiting"), dict) else None
    if waiting:
        lines += ["", "Needs you", f"  {waiting.get('summary') or 'Waiting for a person'}"]
        for node in waiting.get("nodes") or []:
            lines.append(f"  · {node.get('role') or node.get('node')}: {WAITING_WORD.get(node.get('on') or '', 'Review')}")
        for action in waiting.get("actions") or []:
            lines.append(f"  · {action.get('tool') or 'Action'}{(': ' + action['summary']) if action.get('summary') else ''}")
    steps = [s for s in doc.get("steps") or [] if isinstance(s, dict)]
    if steps and doc.get("kind") == "team":
        lines += ["", "Steps"]
        for step in steps:
            agent = (step.get("agent") or {}).get("name") if isinstance(step.get("agent"), dict) else None
            label = step.get("role") or step.get("node")
            text = f"  {str(step.get('status') or ''):<8} {label}{f' ({agent})' if agent else ''}"
            if step.get("error"):
                text += f" — {step['error']}"
            lines.append(text)
    code = doc.get("code") if isinstance(doc.get("code"), dict) else None
    if code:
        lines += ["", "Code"]
        for row in code.get("per_agent") or []:
            where = row.get("folder") or "shared folder"
            note = f" — worked in the shared folder: {row['fallback']}" if row.get("fallback") else ""
            lines.append(f"  Per-agent work · {row.get('role') or row.get('node')}: {row.get('status')} in {where}{note}")
        checks = code.get("integration") if isinstance(code.get("integration"), dict) else {}
        parts = []
        if checks.get("verdict"):
            parts.append(f"verdict {checks['verdict']}")
        if checks.get("unresolved"):
            parts.append(f"{len(checks['unresolved'])} unresolved {'check' if len(checks['unresolved']) == 1 else 'checks'}")
        if checks.get("verification_failed"):
            parts.append("checks did not pass")
        if checks.get("deadlocked"):
            parts.append(f"never ran: {', '.join(checks['deadlocked'])}")
        if parts:
            lines.append("  Integration and checks · " + " · ".join(parts))
    result = doc.get("result") if isinstance(doc.get("result"), dict) else {}
    if result.get("available") and result.get("text"):
        body = [ln for ln in str(result["text"]).splitlines() if ln.strip()][:12]
        lines += ["", "Result"] + [f"  {ln}" for ln in body]
        if result.get("artifacts"):
            lines.append(f"  Files: {', '.join(result['artifacts'][:10])}")
    history = [h for h in doc.get("history") or [] if isinstance(h, dict)]
    if history:
        lines += ["", "Run history"]
        for row in history:
            lines.append(f"  {HISTORY_WORD.get(row.get('kind') or '', 'run'):<10} {STATUS_WORD.get(row.get('status') or '', row.get('status') or ''):<16} "
                         f"{_ago(row.get('at'), now):<9} {row.get('run_id')}")
    assign_history = [h for h in doc.get("assignment_history") or [] if isinstance(h, dict)]
    if assign_history:
        lines += ["", "Assignment history"]
        for row in assign_history:
            role = str(row.get("role") or "")
            action = str(row.get("action") or "")
            prev = row.get("from") if isinstance(row.get("from"), dict) else None
            nxt = row.get("to") if isinstance(row.get("to"), dict) else None
            prev_label = str(prev.get("name") or prev.get("id")) if prev else "Unassigned"
            next_label = str(nxt.get("name") or nxt.get("id")) if nxt else "Unassigned"
            lines.append(f"  {role:<10} {action:<11} {prev_label} -> {next_label}  {_ago(row.get('at'), now)}")
    retry = doc.get("retry") if isinstance(doc.get("retry"), dict) else {}
    if retry.get("available") and retry.get("run_id"):
        lines += ["", f"Retry: nabla resume {retry['run_id']}"]
    elif retry.get("reason"):
        lines += ["", retry["reason"]]
    return "\n".join(lines)


def main(args: Any, client: Any = None) -> int:
    from backend import cli_api

    own = client is None
    client = client or cli_api.Client()
    try:
        if getattr(args, "tasks_cmd", None) == "show":
            doc = client.get(f"/api/task-board/{quote(str(args.ref), safe='')}")
            as_json = bool(getattr(args, "show_json", False) or getattr(args, "json", False))
            print(json.dumps(doc, ensure_ascii=False, indent=2) if as_json else render_detail(doc))
            return 0
        if getattr(args, "tasks_cmd", None) == "manager":
            if getattr(args, "manager_unassign", False):
                target: Any = None
            elif getattr(args, "manager_personal_agent", None):
                target = {"kind": "personal_agent", "id": args.manager_personal_agent}
            else:
                target = {"kind": "agent", "id": args.manager_agent}
            base_rev = getattr(args, "base_manager_revision", None)
            if not base_rev:
                current = client.get(f"/api/task-board/{quote(str(args.ref), safe='')}")
                base_rev = current.get("manager_revision") if isinstance(current, dict) else None
                if not isinstance(base_rev, str) or not base_rev:
                    _eprint("✗ Could not read manager_revision for this task — pass --base-manager-revision")
                    return 1
            payload: dict[str, Any] = {"manager": target, "base_manager_revision": base_rev}
            if getattr(args, "reason", None):
                payload["reason"] = args.reason
            out = client.post(f"/api/task-board/{quote(str(args.ref), safe='')}/manager", payload)
            as_json = bool(getattr(args, "manager_json", False) or getattr(args, "json", False))
            if as_json:
                print(json.dumps(out, ensure_ascii=False, indent=2))
            else:
                mgr_doc = out.get("manager") if isinstance(out, dict) else None
                label = f"{mgr_doc.get('kind')}:{mgr_doc.get('id')}" if isinstance(mgr_doc, dict) else "Unassigned"
                print(f"Manager for {out.get('ref') or args.ref}: {label} (manager_revision: {out.get('manager_revision') or '—'})")
            return 0
        params = {"kind": args.kind or "all", "limit": args.limit or 100}
        if args.team:
            params["team"] = args.team
        if args.project:
            params["project"] = args.project
        # 두 입구가 같은 파서(`add_parsers`)라 D597 의 거름 칸은 늘 있다
        for name in _CONTRACT_FLAGS:
            value = getattr(args, name, None)
            if value:
                params[name] = value
        doc = client.get("/api/task-board?" + urlencode(params))
        print(json.dumps(doc, ensure_ascii=False, indent=2) if args.json else render_list(doc, query=params))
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


def _list_flags(target: argparse.ArgumentParser, *, hide_defaults: bool) -> None:
    """목록의 거름 - `tasks` 와 그 아래 `list` 가 같은 칸을 받는다. `list` 의 기본값은 감춘다: 그러지 않으면 `--phase done list` 처럼 앞에 준 값을 아래 명령의 기본값이 덮는다."""
    def flag(*names: str, default: Any = None, **kw: Any) -> None:
        target.add_argument(*names, default=argparse.SUPPRESS if hide_defaults else default, **kw)

    flag("--kind", type=lambda k: "team" if k == "squad" else k, choices=("all", "personal", "team"), default="all", help="personal: one agent · team: an agent team")
    flag("--squad", dest="team", help=argparse.SUPPRESS)
    flag("--team", metavar="ID", help="only this team's tasks")
    flag("--project", metavar="ID", help="only this project's tasks (a project id, or none for tasks outside projects)")
    flag("--scope", choices=("all", "personal", "workspace"), help="personal, or workspace for organization projects")
    flag("--org", metavar="ID", help="with --scope workspace: one organization")
    flag("--phase", choices=("in_progress", "done"), help="in_progress or done")
    flag("--status", metavar="LIST", help="comma-separated status words, for example failed,stopped")
    flag("--assignee", metavar="KIND:ID", help="agent:<id> or team:<id>")
    flag("--manager", metavar="WHO", help="personal_agent:<id>, agent:<id>, or unassigned")
    flag("--executor", metavar="WHO", help="agent:<id>, team:<id>, or none")
    flag("--since", metavar="TIME", help="only tasks that moved at or after this ISO time (use generated_at)")
    flag("--cursor", metavar="C", help="the next_cursor of the page before")
    flag("--limit", type=int, default=100, metavar="N", help="how many tasks to show (default 100)")
    flag("--json", action="store_true", default=False, help="print the list as JSON")


def add_parsers(sub: argparse._SubParsersAction, *, prog: Optional[str] = None) -> argparse.ArgumentParser:
    """하위 명령 묶음에 `tasks` 를 달고 그 파서를 돌려준다 - `nabla tasks` 와 `python -m backend.task_board_cli` 가 함께 쓰는 파서 하나다.

    하위 명령이 없으면 목록이다(`list` 와 같다). 처리기는 `main` 이고, 이 함수는 HTTP · 보드 모듈을 읽지 않는다(G11).
    """
    extra = {"prog": prog} if prog else {}
    top = sub.add_parser("tasks", help="work you gave to agents and teams, grouped by project: list · show · manager (needs the server)",
                         description="Work you gave to agents and teams: list (default) · show · manager. Needs the server.", **extra)
    tasks = top.add_subparsers(dest="tasks_cmd", metavar="{list,show,manager}")
    listing = tasks.add_parser("list", help="tasks, newest first, in two groups: In progress and Done")
    _list_flags(top, hide_defaults=False)
    _list_flags(listing, hide_defaults=True)
    show = tasks.add_parser("show", help="one task: status, manager, executor, steps, result and history")
    show.add_argument("ref", help="the task's ref from `nabla tasks` (task_…, chat-…, run-…)")
    show.add_argument("--json", action="store_true", dest="show_json", help="print the task as JSON")
    mgr = tasks.add_parser("manager", help="assign, change or clear a task's managing agent")
    mgr.add_argument("ref", help="the task's ref from `nabla tasks` (task_…)")
    mgr_target = mgr.add_mutually_exclusive_group(required=True)
    mgr_target.add_argument("--personal-agent", metavar="ID", dest="manager_personal_agent", help="personal agent ID to manage the task")
    mgr_target.add_argument("--agent", metavar="ID", dest="manager_agent", help="registered agent ID to manage the task")
    mgr_target.add_argument("--unassign", action="store_true", dest="manager_unassign", help="clear the task's manager (leave Unassigned)")
    mgr.add_argument("--base-manager-revision", metavar="REV", dest="base_manager_revision", help="manager_revision read from the task board (CAS)")
    mgr.add_argument("--reason", metavar="TEXT", help="short reason recorded in assignment_history")
    mgr.add_argument("--json", action="store_true", dest="manager_json", help="print the response as JSON")
    top.set_defaults(fn=main)
    return top


def parser() -> argparse.ArgumentParser:
    """`python -m backend.task_board_cli` - `nabla tasks` 와 같은 파서(`add_parsers`)를 이 이름으로 세운 호환 입구다. 결과는 같은 REST 다."""
    name = "python -m backend.task_board_cli"
    return add_parsers(argparse.ArgumentParser(prog=name, add_help=False).add_subparsers(), prog=name)


if __name__ == "__main__":
    sys.exit(main(parser().parse_args()))
