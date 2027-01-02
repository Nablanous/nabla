"""The question an assistant shows its person before work starts in Nabla (D763).

The person's answer is the only approval, so the question says in plain words what the work is, who does it, where, and what
it may change. What nobody knows is left out. A Korean particle never follows a name, because it would change with the name's
last letter. Every question is `(English, Korean)`."""
from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Any, Optional

from backend import text_clean

Words = tuple[str, str]
WORK_CHARS = 160
AGENTS_MAX = 4

ACCESS: dict[str, Words] = {
    "plan": ("It plans and changes nothing.", "계획만 세우고 아무것도 바꾸지 않습니다."),
    "research": ("It reads and searches, and changes nothing.", "읽고 찾기만 하고 아무것도 바꾸지 않습니다."),
    "ask": ("It asks you in Nabla before it edits or runs commands.", "고치거나 명령을 실행하기 전에 Nabla에서 묻습니다."),
    "edits": ("It can edit files.", "파일을 고칠 수 있습니다."),
    "worktree": ("It can edit files in a new worktree.", "새 워크트리에서 파일을 고칠 수 있습니다."),
    "full": ("It can run commands on this PC and edit files without asking again. It has full access.", "추가 확인 없이 이 PC에서 명령을 실행하고 파일을 고칠 수 있습니다."),
}


# ── Who does the work ────────────────────────────────────────────────────────

def picked(name: str, execution: Mapping[str, Any]) -> str:
    """The agent with its model and effort. A part that is only the default is not named."""
    chosen = " · ".join(str(execution[key]) for key in ("model", "effort") if execution.get(key) not in (None, "", "default", "none"))
    return f"{name} ({chosen})" if chosen else name


def team(name: str) -> Words:
    """A team works with several models, so only its name is said."""
    name = _quoted(name)
    return f'the team "{name}"', f'"{name}" 팀'


def agent_name(agent_id: Any, names: Optional[Mapping[str, str]] = None) -> str:
    """The name the person knows. On the gateway `names` comes from the person's own computer."""
    if names and names.get(str(agent_id)):
        return names[str(agent_id)]
    from backend import roster

    try:
        doc = roster.get_agent(str(agent_id))
    except (KeyError, ValueError, OSError):
        doc = None
    name = doc.get("name") if isinstance(doc, Mapping) else None
    return name if isinstance(name, str) and name.strip() else str(agent_id)


def names_in(listed: Any) -> dict[str, str]:
    """`chat_agents` rows of the person's own computer, as id -> name. This install's roster does not know those agents."""
    rows = listed.get("agents") if isinstance(listed, Mapping) else None
    return {row["agent_id"]: row["name"] for row in rows or [] if isinstance(row, Mapping) and isinstance(row.get("agent_id"), str)
            and isinstance(row.get("name"), str)}


def who(execution: Mapping[str, Any], names: Optional[Mapping[str, str]] = None) -> str:
    """The agents of one run, such as `Claude (opus · high), Codex (gpt-5.6 · medium) +2`."""
    rows = execution.get("nodes") or [execution]
    seen = list(dict.fromkeys(picked(agent_name(row.get("agent"), names), row) for row in rows))
    more = len(seen) - AGENTS_MAX
    return ", ".join(seen[:AGENTS_MAX]) + (f" +{more}" if more > 0 else "")


# ── The questions ────────────────────────────────────────────────────────────

def _quoted(text: Any) -> str:
    """One line that stands in quotes. The sentence around it brings its own period."""
    return text_clean.in_quotes(text, WORK_CHARS).rstrip(". ")


def _ask(lead: Words, *, work: Any = None, message: Any = None, agents: str = "", access: Optional[str] = None) -> Words:
    parts = [lead]
    if brief := _quoted(work):
        parts.append((f'Task: "{brief}".', f'할 일: "{brief}".'))
    if said := _quoted(message):
        parts.append((f'Message: "{said}".', f'메시지: "{said}".'))
    if agents:
        parts.append((f"Agents: {agents}.", f"에이전트: {agents}."))
    if access in ACCESS:
        parts.append(ACCESS[access])
    return " ".join(part[0] for part in parts), " ".join(part[1] for part in parts)


def on_computer(asked: Words, computer: str) -> Words:
    """The same question when several computers are linked (D870): it also says which one the work runs on."""
    name = _quoted(computer)

    def labeled(question: str, label: str) -> str:
        header, newline, fields = question.partition("\n")
        return f'{header} {label}: "{name}".{newline}{fields}'

    return labeled(asked[0], "Computer"), labeled(asked[1], "컴퓨터")


def _in(folder: Optional[str]) -> str:
    return f" in the {folder} folder" if folder else ""


def _of(folder: Optional[str]) -> str:
    return f"{folder} 폴더의 " if folder else ""


def chat(agent: str, folder: Optional[str], work: Any, access: Optional[str]) -> Words:
    return _ask((f"May I start a chat with {agent}{_in(folder)}?", f"{agent}에게 {_of(folder)}새 대화를 맡겨도 될까요?"), work=work, access=access)


def chat_message(title: str, message: Any, agent: str) -> Words:
    title = _quoted(title)
    return _ask((f'May I continue the chat "{title}" with {agent}?', f'"{title}" 대화를 {agent}에게 이어서 맡겨도 될까요?'), message=message)


def _said(agent: str | Words) -> Words:
    """An agent has one name in both languages, a `team` has a word beside it."""
    return (agent, agent) if isinstance(agent, str) else agent


def thread(title: Optional[str], work: Any, agent: str | Words, folder: Optional[str], access: str) -> Words:
    """`title` only when the assistant gave one. The work itself always stands beside it. `agent` is one agent or a `team`."""
    where, where_ko = (_in(folder), f"{folder} 폴더") if folder else (" in an empty folder", "빈 폴더")
    named, named_ko = (f'the coding thread "{title}"', f' 제목: "{title}".') if (title := _quoted(title)) else ("a coding thread", "")
    agent, agent_ko = _said(agent)
    return _ask((f"May I open {named}{where} with {agent}?", f"{agent_ko}에게 {where_ko}의 새 코딩 스레드를 맡겨도 될까요?{named_ko}"),
                work=work, access=access)


def thread_message(title: str, message: Any, agent: str | Words, folder: Optional[str], access: str) -> Words:
    title = _quoted(title)
    agent, agent_ko = _said(agent)
    return _ask((f'May I message {agent} in the coding thread "{title}"{_in(folder)}?',
                 f'{_of(folder)}코딩 스레드 "{title}"에서 {agent_ko}에게 메시지를 보내도 될까요?'), message=message, access=access)


def task(agent: str, folder: Optional[str], work: Any, access: Optional[str]) -> Words:
    return _ask((f"May I give {agent} a task{_in(folder)}?", f"{agent}에게 {_of(folder)}작업을 맡겨도 될까요?"), work=work, access=access)


def follow_up(agent: str, message: Any, access: Optional[str]) -> Words:
    return _ask((f"May I send {agent} a follow-up?", f"{agent}에게 이어서 할 일을 보내도 될까요?"), work=message, access=access)


def team_run(team: str, folder: Optional[str], work: Any, agents: str, access: Optional[str]) -> Words:
    team = _quoted(team)
    return _ask((f'May I run the team "{team}"{_in(folder)}?', f'"{team}" 팀을 {f"{folder} 폴더에서 " if folder else ""}실행해도 될까요?'),
                work=work, agents=agents, access=access)


def hand_over(agent: str, work: Any) -> Words:
    return _ask((f"May I hand this task over to {agent}?", f"{agent}에게 이 작업을 넘겨도 될까요?"), work=work)


def create_routine(name: str, agents: str) -> Words:
    name = _quoted(name)
    return _ask((f'May I create and turn on the routine "{name}"?', f'"{name}" 루틴을 만들고 켜도 될까요?'), agents=agents)


def routine(name: str, agents: str) -> Words:
    name = _quoted(name)
    return _ask((f'May I change the routine "{name}"?', f'"{name}" 루틴을 바꿔도 될까요?'), agents=agents)


def every(cadence: str, at: Optional[str] = None) -> Words:
    """`P1D` with `18:00` as `every day at 18:00`. A time of day stands only beside days."""
    number, days = int(re.sub(r"\D", "", cadence)), cadence.endswith("D")
    unit, unit_ko = ("day", "일") if days else ("hour", "시간")
    lead, lead_ko = (f"every {unit}", "매일" if days else "1시간마다") if number == 1 else (f"every {number} {unit}s", f"{number}{unit_ko}마다")
    return (f"{lead} at {at}", f"{lead_ko} {at}에") if days and at else (lead, lead_ko)


def manage(project: str, goal: Any, check: Words, report: Words, *, works: bool, edits: bool, instead_of: Optional[str]) -> Words:
    """An assistant asks to take charge of a project (D813). `works` is false while the project is paused or only watched, and
    `instead_of` is the assistant that manages it now."""
    project = _quoted(project)
    lead = (f'May I manage the project "{project}" in Nabla? Goal: "{_quoted(goal)}". I check it {check[0]} and report {report[0]}.',
            f'Nabla에서 "{project}" 프로젝트를 제가 관리해도 될까요? 목표: "{_quoted(goal)}". {check[1]} 확인하고 {report[1]} 보고합니다.')
    if not works:
        rest = ("I ask you before each piece of work.", "일을 시작하기 전에는 매번 먼저 묻습니다.")
    elif edits:
        rest = ("I start agents and teams there without asking each time. They can edit files in new worktrees.",
                "거기서는 매번 묻지 않고 에이전트와 팀에게 일을 맡깁니다. 새 워크트리에서 파일을 고칠 수 있습니다.")
    else:
        rest = ("I start agents and teams there without asking each time. They only read and plan.",
                "거기서는 매번 묻지 않고 에이전트와 팀에게 일을 맡깁니다. 읽고 계획만 세웁니다.")
    taken = (f" {instead_of} manages it now, and I take over.", f" 지금 담당은 {instead_of}, 이제 제가 이어받습니다.") if instead_of else ("", "")
    return f"{lead[0]} {rest[0]}{taken[0]}", f"{lead[1]} {rest[1]}{taken[1]}"


def project_todo(project: str, title: str, assigned: Optional[str], done_when: Sequence[str] = (), links: Sequence[str] = ()) -> Words:
    """사람이 에이전트와 같은 글을 끝까지 읽는다(D895). 칸은 따옴표 대신 줄바꿈으로 가른다."""
    def line(value: str) -> str:
        return text_clean.one_line(value, len(value))

    name = text_clean.in_quotes(project, 512)
    title = line(title)
    fields: list[Words] = [
        (f'May I add this to-do to project "{name}"? A team routine may start work on it.',
         f'"{name}" 프로젝트에 다음 할 일을 추가해도 될까요? 팀 루틴이 이 일을 시작할 수 있습니다.'),
        (f"Title: {title}", f"제목: {title}"),
    ]
    if assigned:
        team_name = line(assigned)
        fields.append((f"Team: {team_name}", f"담당 팀: {team_name}"))
    if done_when:
        fields.append(("Done when:", "완료 기준:"))
        for criterion in done_when:
            item = f"- {line(criterion)}"
            fields.append((item, item))
    for link in map(line, links):
        fields.append((f"Link: {link}", f"링크: {link}"))
    return "\n".join(en for en, _ in fields), "\n".join(ko for _, ko in fields)


def create_agent(name: str, description: str, runs_on: str, *, can_edit: bool, computer: Optional[str] = None) -> Words:
    """An assistant asks to create and turn on a specialized agent right away (D926)."""
    name_q = _quoted(name)
    desc_q = _quoted(description)
    runs_q = text_clean.in_quotes(runs_on, 120).rstrip(". ")
    access_en, access_ko = (
        ("It can edit files.", "파일을 고칠 수 있습니다.")
        if can_edit
        else ("It only reads and plans.", "읽고 계획만 세웁니다.")
    )
    asked = (
        f'May I create and turn on the agent "{name_q}"? Role: "{desc_q}". Runs on: {runs_q}. {access_en}',
        f'"{name_q}" 에이전트를 만들어 바로 켜도 될까요? 역할: "{desc_q}". 실행: {runs_q}. {access_ko}',
    )
    return on_computer(asked, computer) if computer else asked


def create_team(name: str, lead: str, members: Sequence[str], goal: str, *, computer: Optional[str] = None) -> Words:
    """An assistant asks to create a dynamic team right away (D926)."""
    name_q = _quoted(name)
    goal_q = _quoted(goal)
    lead_q = _quoted(lead)
    listed = ", ".join(f'"{_quoted(member)}"' for member in members)
    count = len(members)
    asked = (
        f'May I create the team "{name_q}"? Goal: "{goal_q}". Lead: "{lead_q}". Members ({count}): {listed}.',
        f'"{name_q}" 팀을 만들어도 될까요? 목표: "{goal_q}". 리더: "{lead_q}". 멤버 ({count}명): {listed}.',
    )
    return on_computer(asked, computer) if computer else asked


def workflow(name: str) -> Words:
    name = _quoted(name)
    return f'May I run the workflow "{name}" in Nabla?', f'Nabla에서 "{name}" 워크플로를 실행해도 될까요?'


def work(agents: str) -> Words:
    """Any other tool that starts work."""
    return f"May I run this in Nabla with {agents}?", f"Nabla에서 {agents}에게 이 작업을 맡겨도 될까요?"
