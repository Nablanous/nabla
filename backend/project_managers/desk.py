"""프로젝트를 맡은 비서의 도구(D813) - `project_status`(지금 어떤가)와 `project_report`(주인에게 보고한다). 늦은 보고(`late`)도 여기서 잰다. 맡고 놓는 것은 `take` 다.

- **읽기 하나로 다 온다.** 정기 실행마다 비서가 처음 부르는 것이라, 목표 · 무엇을 스스로 해도 되는가 · 팀 · 스레드와 그 답 · 주인의 말 · 다음 보고의 때가 한 답에 있다. `new` 는 지난
  확인 뒤에 생긴 것이다.
- **보고에는 사실이 붙는다.** 비서는 말과 다음 할 일만 적고, 무엇이 끝났고 무엇이 도는지는 Nabla 가 적는다(`facts`).
- Nabla 는 비서를 깨우지 않는다. 비서의 일정이 부르고, 보고가 늦으면 Inbox 가 말한다.
"""
from __future__ import annotations

import hashlib
import importlib
from datetime import datetime, tzinfo
from typing import Any, Callable, Mapping, Optional

from backend import assistant_threads, audit, chat_operate, engine_threads, project_room, projects, reports, storage, tasks
from backend.assistant_threads import Caller
from backend.chat_engine import EngineError
from backend.project_managers import RETURNED_TEXT, facts, rule, store, take, who
from backend.project_managers.rule import Charge

THREADS = 30
ANSWERS = 12                  # 마지막 답을 함께 싣는 스레드
ANSWER_CHARS = 600
NOTED = 5                     # 메모를 찾는 최근 보고
OTHERS = 50
VISIBLE_ONLY = "Only organizations with projects this app can use appear here"
NONE = "You manage no projects yet. When your person asks you to manage one of the others, call project_manage"
NOT_YOURS = "You do not manage this project. project_status without project_id lists the ones you manage. If your person asks you to, call project_manage"
LISTED = "Call project_status with a project_id before you start work or report on that project"
GUIDE = ("Review new owner_notes first. Read a thread with thread_get, continue it with thread_send, or use thread_start in one of the workspaces "
         "with a team_id from teams or an agent_id from thread_agents. Avoid duplicating work in progress. " + RETURNED_TEXT)
WATCHING = "Read a thread with thread_get. Ask your person before you start or message one. " + RETURNED_TEXT
REPORTED = "Your person reads this in Nabla. Tell them the same in this chat, in their language"


def serve(caller: Caller, op: str, args: Mapping[str, Any], *, recheck: Optional[Callable] = None) -> dict[str, Any]:
    if op in ("project_todos", "project_todo_add"):
        try:
            todos = importlib.import_module("backend.people_assistant_todos")
        except ImportError:
            raise tasks.NotFound("This installation of Nabla does not include organizations") from None
        return todos.serve(caller, op, args, recheck=recheck)
    if op == "project_manage":
        return take.manage(caller, args.get("body"))
    if op == "project_report":
        return report(caller, args.get("project_id"), args.get("body"))
    if op != "project_status":
        raise tasks.Invalid("Unsupported project operation")
    return overview(caller) if args.get("project_id") is None else status(caller, args["project_id"])


def _charge(caller: Caller, project_id: Any) -> Charge:
    charge = next((one for one in caller.charges if one.id == project_id), None)
    if charge is None:
        raise tasks.NotFound(NOT_YOURS)
    return charge


# ── 보고의 때 ─────────────────────────────────────────────────────────────────
def last_report(project_id: str, record: Mapping[str, Any]) -> Optional[datetime]:
    """이 비서가 맡은 뒤에 보낸 마지막 보고의 때."""
    started = reports.parse_stamp(record["created_at"])
    sent = (reports.parse_stamp(doc.get("received_at")) for doc in reports.project_reports(project_id, limit=1))
    return next((at for at in sent if at is not None and (started is None or at >= started)), None)


def timing(project_id: str, record: Mapping[str, Any], *, now: datetime, zone: Optional[tzinfo] = None) -> dict[str, Any]:
    """`{every, at, last_at, due_at, late}` - 기한은 마지막 보고나 일정을 정한 때 가운데 늦은 쪽부터 잰다."""
    last, asked = last_report(project_id, record), reports.parse_stamp(record["report_since"]) or now
    due = reports.duty_due({"cadence": record["report"]["every"], "expected_at": record["report"]["at"]}, last=max(last or asked, asked), fallback=now, zone=zone)
    return {**record["report"], "last_at": last and reports.stamp(last), "due_at": due and reports.stamp(due),
            "late": due is not None and now > due + reports.OVERDUE_GRACE}


def late(*, now: datetime, zone: Optional[tzinfo] = None) -> list[dict[str, Any]]:
    """늦은 프로젝트 보고 - `reports.overdue_duties` 와 같은 칸의 줄이다. 멈춘 프로젝트와 연결이 끊긴 비서는 기다리지 않는다."""
    records = store.load()
    rows = []
    for project in projects.list_projects(include_hidden=True) if records else []:
        record = records.get(project["project_id"])
        if record is None or project["autonomy"]["paused"]:
            continue
        when = timing(project["project_id"], record, now=now, zone=zone)
        if when["late"] and (assistant := who.of(record))["connected"]:
            rows.append({"personal_agent": assistant["id"], "name": assistant["name"], "duty": None, "title": project["name"],
                         "project_id": project["project_id"], "cadence": when["every"], "expected_at": when["at"], "due_at": when["due_at"],
                         "overdue_since": reports.stamp(reports.parse_stamp(when["due_at"]) + reports.OVERDUE_GRACE), "last_report_at": when["last_at"]})
    return rows


# ── project_status ────────────────────────────────────────────────────────────
def _goal(charge: Charge) -> str:
    """주인이 적은 목표 - 이 PC 의 경로와 비밀은 가린다."""
    return assistant_threads._shown(charge.record["goal"])


def _show_organization(org: Any, book: Any, live: set[str]) -> bool:
    """D895. 메일 초대는 명단에 있고, 주소 없는 초대는 링크 장부에만 있다."""
    return not org.members and live.isdisjoint(book.links_of(org.id))


def solo_organizations(root, orgs, now: datetime):
    """초대와 조직 장부를 읽기만 한다. 이미 쓴 링크도 기한까지는 다시 들어올 수 있다."""
    people = importlib.import_module("backend.people")
    book = importlib.import_module("backend.people_guests").GuestBook(root)
    # 수락할 때 링크를 먼저 쓰고 명단을 바꾸므로 이쪽도 링크부터 읽는다.
    live = {link["id"] for link in people.for_root(root).list_invite_links()
            if link["email"] is None and not link.get("project_scope")
            and link["revoked_at"] is None and people.parse_iso(link["expires_at"]) > now.timestamp()}
    found = orgs.for_root(root).load()
    return found, [org for org in found if _show_organization(org, book, live)]


def _organizations(visible: Mapping[str, dict[str, Any]], *, now: datetime) -> dict[str, Any]:
    """이미 허락한 프로젝트 줄에만 조직 이름을 붙인다. 저장소의 키와 담당 정보는 조직 목록에 싣지 않는다."""
    try:
        license_module = importlib.import_module("backend.tenancy_license")
        orgs = importlib.import_module("backend.tenancy_orgs")
    except ImportError:
        return {"organizations": [], "organizations_note": "This installation of Nabla does not include organizations"}
    try:
        root = storage.root()
        if not license_module.organizations_allowed(root):
            return {"organizations": [], "organizations_note": "Access to organizations is disabled on this computer"}
        found, allowed = solo_organizations(root, orgs, now)
    except Exception:  # noqa: BLE001 - 조직을 읽지 못해도 나머지 답은 보낸다. 예외에 든 경로는 내보내지 않는다.
        return {"organizations": [], "organizations_note": "Nabla could not read organization or invitation records on this computer"}

    rows = []
    for org in allowed:
        name = assistant_threads._shown(org.name)
        listed = []
        for key in org.projects:
            if key in visible:
                project = visible[key]
                project["organization"] = name
                listed.append({"project_id": project["project_id"], "name": project["name"]})
        if listed:
            rows.append({"name": name, "projects": listed})
    if len(allowed) != len(found):
        return {"organizations": rows, "organizations_note": "Some organizations are shared with others and hidden from this app"}
    return {"organizations": rows} if rows else {"organizations": [], "organizations_note": VISIBLE_ONLY}


def overview(caller: Caller) -> dict[str, Any]:
    """맡은 프로젝트와 맡을 수 있는 프로젝트, 그 조직과 쓸 수 있는 팀."""
    now, records, mine = reports.utc_now(), store.load(), {charge.id for charge in caller.charges}
    rows, others, visible = [], [], {}
    # 숨기거나 폴더를 닫아도 담당은 남는다. 조직 이름을 붙일 때만 지금의 폴더 허락을 본다.
    for charge in caller.charges:
        row = {"project_id": charge.id, "name": assistant_threads._shown(charge.project["name"]), "goal": _goal(charge)[:200], "paused": charge.paused,
               "report": timing(charge.id, charge.record, now=now)}
        rows.append(row)
        if charge.folders:
            visible[charge.project["project_key"]] = row
    for charge in rule.reachable(caller, rule.registered()):
        if not charge.folders or charge.id in mine:
            continue
        row = {"project_id": charge.id, "name": assistant_threads._shown(charge.project["name"])}
        if charge.id in records:
            row["managed_by"] = who.of(records[charge.id])["name"]
        others.append(row)
        visible[charge.project["project_key"]] = row
    return {"projects": rows, "others": others[:OTHERS], **_organizations(visible, now=now), "teams": assistant_threads._team_rows(caller), "note": LISTED if rows else NONE}


def status(caller: Caller, project_id: Any) -> dict[str, Any]:
    """맡은 프로젝트 하나의 지금. 읽었다는 것(`store.checked`)도 여기서 적는다."""
    charge, now = _charge(caller, project_id), reports.utc_now()
    assistant_threads._ready(caller)
    when, checked = timing(charge.id, charge.record, now=now), reports.parse_stamp(store.last_check(charge.id, caller.key))
    since = reports.parse_stamp(when["last_at"] or charge.record["created_at"]) or now
    seen = checked or since
    rows, truncated = assistant_threads.open_rows(caller, charge)
    counts = {word: sum(row["status"] == word for row in rows) for word in assistant_threads.STATUSES}
    threads = _threads(rows[:THREADS], since=since, seen=seen)
    out = {
        "project_id": charge.id, "name": assistant_threads._shown(charge.project["name"]), "goal": _goal(charge), "paused": charge.paused,
        "you_may": charge.may(edits=assistant_threads.edits(caller)), "workspaces": list(charge.folders),
        "teams": assistant_threads._team_rows(caller) if charge.works else [],
        "since": reports.stamp(since), "threads": threads, "counts": {word: n for word, n in counts.items() if n},
        **({"truncated": True} if truncated or len(rows) > THREADS else {}),
        "events": facts.events(charge.project, since=since), "report": when, "owner_notes": _notes(charge, since=min(since, seen), seen=seen),
        "note": GUIDE if charge.works else WATCHING}
    store.checked(charge.id, caller.key, now=now)
    return out


def _threads(rows: list[dict[str, Any]], *, since: datetime, seen: datetime) -> list[dict[str, Any]]:
    """스레드의 머리와, 지난 보고 뒤에 끝난 것의 마지막 답."""
    out, answers = [], 0
    for row in rows:
        at = row["last_activity_at"]
        row = {**row, **({"new": True} if facts.after(at, seen) else {})}
        if row["status"] == "idle" and facts.after(at, since) and answers < ANSWERS:
            answers += 1
            row.update(_answer(row["thread_id"]))
        out.append(row)
    return out


def _answer(thread_id: str) -> dict[str, Any]:
    try:
        turns = assistant_threads._turns(engine_threads.peek(thread_id, runs=1), None)
    except EngineError:
        return {}                       # 답 하나를 읽지 못했다고 전체를 버리지 않는다 - thread_get 으로 다시 읽을 수 있다
    if not turns:
        return {}
    last = turns[-1]
    text = last["answer"].strip()
    return {"last_turn": last["status"], "answer": text[:ANSWER_CHARS] + ("…" if len(text) > ANSWER_CHARS else ""),
            **({"reason": last["reason"]} if "reason" in last else {})}


def _notes(charge: Charge, *, since: datetime, seen: datetime) -> list[dict[str, Any]]:
    """주인이 맡은 비서에게 남긴 말과 보고에 단 메모, 먼저 적은 것부터."""
    said = [(note, {}) for note in charge.record["notes"]]
    said += [(note, {"on_report": doc["title"]}) for doc in reports.project_reports(charge.id, limit=NOTED) for note in doc.get("notes") or []]
    return [{"at": note["at"], "text": note["text"], **where, **({"new": True} if facts.after(note["at"], seen) else {})}
            for note, where in sorted(said, key=lambda row: row[0]["at"]) if facts.after(note["at"], since)]


# ── project_report ────────────────────────────────────────────────────────────
def report(caller: Caller, project_id: Any, body: Any) -> dict[str, Any]:
    """맡은 프로젝트의 보고 한 건. 같은 `request_id` 의 같은 말은 한 번이다. 멈춘 프로젝트도 보고는 받는다."""
    charge, now = _charge(caller, project_id), reports.utc_now()
    body = chat_operate._only(body, ("request_id", "summary", "next", "title"), ("request_id", "summary"))
    request_id = chat_operate._request_id(body["request_id"])
    since = last_report(charge.id, charge.record) or reports.parse_stamp(charge.record["created_at"]) or now
    found, mine = facts.gather(charge.project, since=since), who.of(charge.record)
    key = hashlib.sha256(f"{caller.key}\n{charge.id}\n{request_id}".encode("utf-8")).hexdigest()[:40]
    doc, created = reports.submit_project_report(
        caller.conn["id"], sender=_sender(caller), key=f"project:{key}", project={"id": charge.id, "name": charge.project["name"]},
        by={key: mine[key] for key in ("name", "service")}, title=body.get("title"), summary=body["summary"], next_steps=body.get("next"),
        made_title=facts.headline(found), facts=found, now=now)
    if created:
        project_room.poke(charge.id)
        audit.record("project_report_received", "A project report arrived", data_root=storage.root(), actor={"type": "connection", "id": caller.id},
                     detail={"project": charge.id, "report": doc["id"]}, connection=caller.id)
    return {"report_id": doc["id"], "created": created, "title": doc["title"], "facts": doc["source"]["facts"],
            "report": timing(charge.id, charge.record, now=now), "note": REPORTED}


def _sender(caller: Caller) -> str:
    """보고의 `personal_agent` - 이 PC 의 연결이면 그 연결에 묶인 개인 에이전트다. 그래야 주인의 메모가 그 에이전트의 `get_updates` 로도 간다. 그 밖은 개인 에이전트의 id 와 겹치지
    않는 글자다."""
    bound = None if caller.remote else reports.agent_for_connection(caller.id)
    return bound["id"] if bound else caller.key if caller.remote else f"connection:{caller.id}"
