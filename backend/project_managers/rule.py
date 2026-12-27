"""맡은 프로젝트에서 비서가 언제 묻는가(D813). 기록(`store`)과 그 프로젝트의 자율 단계를 부를 때마다 읽어 `assistant_threads.Caller` 에 얹는다.

- **더하는 것은 하나다.** 사람이 맡겨도 되겠냐는 물음에 한 번 답했으므로, 그 프로젝트에서 이 비서가 연 스레드의 일은 매번 묻지 않는다. 폴더 · 에이전트 · 팀 · 권한 상한은 연결의 것
  그대로다. 빌려주는 것이 없으므로 맡은 프로젝트를 거두면 물음만 돌아온다. 모든 권한(`full`)과 병합 · 배포는 없다.
- **묻지 않는 것은 주인의 폴더를 건드리지 않는 일이다**(`alone`) - 계획만 하거나 제 worktree 에서 고친다. 주인의 폴더를 그 자리에서 고치는 일과 남이 연 스레드에 하는 말은 연결의 규칙대로다.
- **멈춤과 관찰이 더 좁은 말이다.** 멈춘 프로젝트와 N0 에서는 연결을 "Don't ask" 로 두었어도 늘 먼저 묻는다.
- **어느 프로젝트의 폴더인가는 이름이 아니라 해석한 경로로 잰다.** 대소문자나 링크로 다르게 적은 이름이 규칙을 비켜 가지 않는다.
- 무엇을 스스로 시작해도 되는지(N1 목표 · N2 고침 · N3 작은 개선 · N4 새 기능, workspace.prd.md §5.2)는 말로 정한다(`may`). 코드가 막는 것은 폴더 · 접근 · 멈춤이다.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any, Iterable, Mapping, Optional

from backend import pa_confirmation, projects
from backend.project_managers import store

if TYPE_CHECKING:
    from backend.assistant_threads import Caller

PAUSED = ("Work in this project is paused. Read it and report on it, and ask your person before you start or message a thread. They can resume it "
          "in Nabla (Workspace › the project › Manager)")
OUT_OF_REACH = "You may not use the folder of this project any more. Your person can choose Allow all for you in Nabla (Agent Hub › your name)"
READ_ONLY = " Your threads can only read and plan here until your person allows edits in Nabla (Workspace › the project › Manager)."

_N0 = "Read the project and report. Ask your person before you start or message a thread."
_N1 = "Work on the goal and on what your person asked you for. Start your threads and message them without asking each time."
_N2 = _N1 + " Also fix what is broken: failing checks, reported bugs and review comments."
_N3 = _N2 + " Also make small improvements, and clean up without changing behavior."
_N4 = _N3 + " Also add features that fit the goal. Before a large one, send your person the plan and wait for their yes."
_MAY = {"N0": _N0, "N1": _N1, "N2": _N2, "N3": _N3, "N4": _N4}
_LIMITS = " Propose anything else under next in your report. Edit in new worktrees. Merging, releasing and deploying stay with your person."


@dataclass(frozen=True)
class Charge:
    """비서가 맡은 프로젝트 하나 - 기록과 등록부를 지금 읽은 것. 이 연결이 쓸 수 있는 클론마다 연결이 부르는 이름(`folders`)과 해석한 폴더(`places`)가 하나씩이다."""
    project: Mapping[str, Any]
    record: Mapping[str, Any]
    folders: tuple[str, ...] = ()
    places: tuple[Path, ...] = ()

    @property
    def id(self) -> str:
        return self.project["project_id"]

    @property
    def paused(self) -> bool:
        return self.project["autonomy"]["paused"]

    @property
    def works(self) -> bool:
        """묻지 않고 일을 이어 가는가."""
        return bool(self.folders) and not self.paused and self.project["autonomy"]["stage"] != "N0"

    def depth(self, place: Optional[Path]) -> int:
        """이 프로젝트의 클론 안이면 그 클론이 얼마나 깊은가이고, 아니면 0 이다."""
        return max((len(root.parts) for root in self.places if place is not None and (root == place or root in place.parents)), default=0)

    def may(self, *, edits: bool) -> str:
        """비서에게 하는 말 - 무엇을 스스로 시작해도 되는가. `edits` 는 이 연결이 파일을 고칠 수 있는가다."""
        if not self.folders:
            return OUT_OF_REACH
        return PAUSED if self.paused else _MAY[self.project["autonomy"]["stage"]] + ((_LIMITS + ("" if edits else READ_ONLY)) if self.works else "")


def registered(*, include_hidden: bool = False) -> list[dict[str, Any]]:
    """등록된 프로젝트. 지금 읽지 못하면 없는 것이 아니라 503 이다."""
    try:
        return projects.list_projects(include_hidden=include_hidden)
    except (projects.ProjectError, OSError) as exc:
        raise store.Unreadable("Nabla could not read its projects. Try again in a moment") from exc


def assistant_of(caller: "Caller") -> store.Assistant:
    """기록이 이 비서를 적는 두 칸. 원격 앱의 열쇠는 게이트웨이가 서명한 것이라 이 PC 의 연결을 다시 만들어도 같은 비서다."""
    return caller.key, None if caller.remote else caller.since


def reachable(caller: "Caller", found: Iterable[Mapping[str, Any]]) -> list[Charge]:
    """프로젝트마다 이 연결이 쓸 수 있는 클론을 이름과 폴더로 편다. 쓸 수 있는 클론이 없는 프로젝트는 빈 `folders` 로 온다. `record` 는 부르는 쪽이 채운다."""
    from backend import assistant_threads, project_sessions

    named, out = assistant_threads._Folders(caller.conn), []
    for project in found:
        clones = [(name, place) for path in project_sessions.roots(dict(project), all_clones=True)
                  if (name := named.name(path)) is not None and (place := assistant_threads._place(path)) is not None]
        out.append(Charge(project, {}, tuple(name for name, _ in clones), tuple(place for _, place in clones)))
    return out


def in_charge(caller: "Caller") -> "Caller":
    """맡은 프로젝트를 얹은 호출자. 등록부에서 사라진 프로젝트는 없다."""
    me = assistant_of(caller)
    mine = {project_id: row for project_id, row in store.load().items() if store.holder(row) == me}
    if not mine:
        return replace(caller, charges=()) if caller.charges else caller
    held = reachable(caller, (project for project in registered(include_hidden=True) if project["project_id"] in mine))
    return replace(caller, charges=tuple(replace(charge, record=mine[charge.id]) for charge in held))


def at(caller: "Caller", place: Optional[Path]) -> Optional[Charge]:
    """이 폴더가 든 맡은 프로젝트. 클론이 겹치면 더 안쪽 클론의 것이다."""
    charge = max(caller.charges, key=lambda one: one.depth(place), default=None)
    return charge if charge is not None and charge.depth(place) else None


def under(caller: "Caller", place: Optional[Path], *, own: bool, alone: bool) -> "Caller":
    """이 폴더의 일을 할 때의 호출자 - 맡은 프로젝트면 물을지가 이 일의 것이다."""
    charge = at(caller, place)
    if charge is None:
        return caller
    if not charge.works:
        return replace(caller, charge=charge, policy=_asking(caller.policy))
    return replace(caller, charge=charge, policy=_free(caller.policy) if own and alone else caller.policy)


def held(caller: "Caller") -> bool:
    """맡았지만 지금은 멈춘(또는 보기만 하는) 프로젝트의 일인가 - 앞서 허락받은 스레드에도 다시 묻는다."""
    return caller.charge is not None and not caller.charge.works


def _asking(policy: Mapping[str, Any]) -> dict[str, Any]:
    return {**policy, "permission_tier": pa_confirmation.ASK_FIRST, "full_access_expires_at": None, "full_access_scope": None}


def _free(policy: Mapping[str, Any]) -> dict[str, Any]:
    return {**policy, "permission_tier": pa_confirmation.DONT_ASK, "full_access_expires_at": None, "full_access_scope": {"work": pa_confirmation.ALL_WORK}}
