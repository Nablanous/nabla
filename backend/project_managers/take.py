"""비서가 프로젝트를 맡고 놓는다(D813) - 도구 `project_manage` 의 본체다.

사람은 화면의 칸을 채우지 않는다. 제 비서에게 "web-app 관리해 줘" 라고 말하면, 비서가 목표와 주기를 여기에 적고 답으로 받은 두 일정(`routines`)을 제 앱에 더한다.

- **사람의 답이 허락이다(D763).** 처음 맡을 때 비서는 제 대화에서 한 번 묻는다 - 무엇을, 얼마나 자주, 어디까지 하는지가 물음에 있다. 연결이 "Don't ask" 면 이미 답한 것이고, 다른 비서의
  프로젝트를 넘겨받을 때는 그래도 묻는다.
- **넓어지는 것은 없다.** 이 연결이 쓸 수 있는 폴더의 프로젝트만 맡는다. 그 밖의 프로젝트는 없는 것과 같은 404 다. 파일을 고칠 수 있는지도 연결의 상한 그대로다.
- **묻지 않는 것.** 맡은 비서가 목표나 주기를 고치는 것과 그만두는 것이다 - 그것으로 더 할 수 있게 되는 것이 없다.
"""
from __future__ import annotations

from dataclasses import replace
from typing import Any, Mapping, Optional

from backend import assistant_threads, audit, chat_operate, pa_confirmation, pa_questions, project_room, reports, storage, tasks
from backend.assistant_threads import Caller
from backend.project_managers import routines, rule, store, who
from backend.project_managers.rule import Charge

FIELDS = ("request_id", "project", "goal", "check", "report_every", "report_at", "stop", "confirmation_id", "human_confirmed")
NAME_MAX = 200
WHICH = "project is the name or the project_id of a project from project_status"
UNKNOWN = ("This project is not among the projects you can use. project_status lists them. If it is missing, your person can add it in Nabla (Workspace) "
           "or choose Allow all for you (Agent Hub › your name)")
SEVERAL = "Several projects have this name. Use the project_id of one of them from project_status"
NOT_YOURS = "You do not manage this project"
DO_NOW = ("Now add both routines to your own schedule in this app, in place of older ones for this project - Nabla does not wake you. Then do the first check. "
          "Tell your person what you set up. They change or stop it by telling you")
READ_ONLY = ". Your threads can only read and plan there until your person allows edits in Nabla (Workspace › the project › Manager). Tell them that too"
STOPPED = "Delete both routines of this project from your own schedule. The threads and reports stay in Nabla"


def manage(caller: Caller, body: Any) -> dict[str, Any]:
    """맡거나, 목표 · 주기를 고치거나(`stop` 이면), 놓는다. 답의 `routines` 가 비서의 일정에 들어갈 글이다."""
    body = chat_operate._only(body, FIELDS, ("request_id", "project"))
    request_id, work = chat_operate._request_id(body["request_id"]), store.parse(body)
    if body.get("stop") not in (None, True, False):
        raise tasks.Invalid("stop must be true or false")
    charge = _find(caller, body["project"])
    record, me = store.load().get(charge.id), rule.assistant_of(caller)
    mine = record if store.holder(record) == me else None
    if body.get("stop"):
        return _stop(caller, charge, mine)
    if not charge.folders:
        raise tasks.NotFound(UNKNOWN)
    job = store.drafted(mine, work)
    assistant_threads._room(caller)
    answered = "confirmed" if mine else _ask(caller, charge, job, record, request_id, body.get("confirmation_id"))
    saved = store.put(charge.id, job, me, bot=caller.bot, instead_of=store.holder(record), now=reports.utc_now())
    _note(caller, charge, "project_manager_saved", "A personal agent manages a project", answered=answered)
    edits, charge = assistant_threads.edits(caller), replace(charge, record=saved)
    return {"project_id": charge.id, "name": charge.project["name"], "managing": True, "goal": assistant_threads._shown(saved["goal"]),
            "check": pa_questions.every(saved["check"])[0], "report": pa_questions.every(saved["report"]["every"], saved["report"]["at"])[0],
            "you_may": charge.may(edits=edits), "workspaces": list(charge.folders), "routines": routines.both(charge.project, saved),
            "note": DO_NOW + ("" if edits else READ_ONLY)}


def _find(caller: Caller, wanted: Any) -> Charge:
    """id 나 이름으로 이 비서가 쓸 수 있는 프로젝트를 찾는다. 이미 맡은 것은 폴더를 더 쓸 수 없어도 찾는다 - 그만둘 수 있어야 한다."""
    if not isinstance(wanted, str) or not wanted.strip() or len(wanted) > NAME_MAX:
        raise tasks.Invalid(WHICH)
    known, held = wanted.strip().casefold(), {charge.id for charge in caller.charges}
    found = [charge for charge in rule.reachable(caller, rule.registered(include_hidden=True))
             if charge.id in held or (charge.folders and not charge.project.get("hidden"))]
    same = [charge for charge in found if charge.id == known] or [charge for charge in found if charge.project["name"].casefold() == known]
    if not same:
        raise tasks.NotFound(UNKNOWN)
    if len(same) > 1:
        raise tasks.Conflict(SEVERAL)
    return same[0]


def _ask(caller: Caller, charge: Charge, job: Mapping[str, Any], record: Optional[store.Row], request_id: str, confirmation_id: Any) -> str:
    """사람의 답(`confirmed`), 또는 묻지 않는 연결이라는 말(`full_access`). 답이 아직이면 물을 말을 올린다(`ConfirmationRequired`)."""
    report = job["report"]
    question = pa_questions.manage(charge.project["name"], assistant_threads._shown(job["goal"]), pa_questions.every(job["check"]),
                                   pa_questions.every(report["every"], report["at"]), works=charge.works, edits=assistant_threads.edits(caller),
                                   instead_of=who.of(record)["name"] if record else None)
    return pa_confirmation.enforce_pa_gate(
        caller.policy, tool="project_manage", execution=None, confirmation_id=confirmation_id, request_id=request_id, question=question,
        args_for_hash={"project": charge.id, **job, "instead_of": list(store.holder(record) or ()), "works": charge.works, "edits": assistant_threads.edits(caller)},
        always=record is not None)["mode"]


def _stop(caller: Caller, charge: Charge, mine: Optional[store.Row]) -> dict[str, Any]:
    if mine is None:
        raise tasks.Conflict(NOT_YOURS)
    store.drop(charge.id)
    _note(caller, charge, "project_manager_removed", "A personal agent stopped managing a project")
    return {"project_id": charge.id, "name": charge.project["name"], "managing": False, "note": STOPPED}


def _note(caller: Caller, charge: Charge, kind: str, summary: str, **more: str) -> None:
    project_room.poke(charge.id)
    audit.record(kind, summary, data_root=storage.root(), actor={"type": "connection", "id": caller.id},
                 detail={"project": charge.id, "assistant": caller.key, **more}, connection=caller.id)
