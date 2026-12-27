"""호스트의 비서가 짝지은 PC 에서 읽는 기억의 범위(D771) - `pc_home_forward` 의 세 길(찾기 · 한 건 읽기 · 핵심 메모)이 같은 규칙(`_Reader`)을 지난다.

호스트와의 왕복(서명 · 릴레이 · OAuth)은 `tests/surface/test_bot_permissions_identity_memory.py` 가 잰다. 여기는 그 끝에서 무엇이 나가는가만 본다."""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from backend import atomic_io, pc_home, pc_home_callers, pc_home_forward, projects, sessions, storage, tasks
from backend.memory import contexts, core, policy
from backend.memory.models import Caller, MemoryUnavailable, write_request
from backend.memory.store import default_store

DUET, GROK = "claude-duet-seat", "grok-seat"
CONN = {"id": "pc-home", "kind": "personal", "can": {"memory_read": True}}
KEYS = {"site": "git:me/site", "shop": "git:me/shop", "acme": "git:acme/app"}
SITE, SHOP, ACME = (contexts.project_of_key(KEYS[name]) for name in KEYS)
PERSON = Caller(kind="human")


@pytest.fixture
def pc(memdb, tmp_path, monkeypatch):
    """주인의 PC - 프로젝트 둘(site · shop)과 회사 프로젝트 하나(acme)."""
    for name in KEYS:
        (tmp_path / name).mkdir()
    monkeypatch.setattr(projects, "key_for_path", lambda folder: KEYS.get(Path(folder).name))
    monkeypatch.setattr(policy, "org_workspace_for_path", lambda folder: "wsp_acme" if folder and Path(folder).name == "acme" else None)
    monkeypatch.setattr(policy, "org_projects", lambda: frozenset({ACME}))
    ran = {"20261220-1": None, "r-site": tmp_path / "site", "r-acme": tmp_path / "acme", "r-gone": tmp_path / "removed"}
    monkeypatch.setattr(storage, "list_runs", lambda: [{"run_id": run, "workspace": folder and str(folder)} for run, folder in ran.items()])
    return tmp_path


def connection(root: Path) -> dict:
    return {**CONN, "allow": {"workspace_roots": [{"name": name, "path": str(root / name)} for name in ("site", "shop")]}}


def reader(root: Path, *, who: str = DUET, chosen: list[str] | None = None) -> pc_home_forward._Reader:
    return pc_home_forward._Reader(connection(root), who, None if chosen is None else {"id": who, "allowed_workspaces": chosen})


def search(root: Path, **kw) -> dict:
    asked = {key: kw.pop(key) for key in ("who", "chosen") if key in kw}
    return pc_home_forward._memory_search(connection(root), {"limit": 50, **kw}, reader(root, **asked))


def bodies(answer: dict) -> set[str]:
    return {row["body"] for row in answer["results"] if row["source_location"] == "pc"}


def threads(answer: dict) -> set[str]:
    return {row["task_id"][len("chat:"):] for row in answer["results"] if row["source_location"] == "pc_thread"}


def keep(body: str, caller: Caller = PERSON, **doc) -> str:
    return default_store().write(caller, write_request({"scope": "personal", "body": body, **doc}))["id"]


def chat(sid: str, *, folder: Path | None = None, by: str | None = None, seat: str = DUET, **doc) -> None:
    operated = {"operator": {"kind": "connection", "id": by, "service": "other", "name": by}, "start_request": pc_home_forward._caller_prefix(seat) + sid} if by else {}
    record = {"id": sid, "title": "Release plan", "agent": "claude", "updated_at": "2026-12-20T10:00:00Z", **operated,
              **({"workspace": str(folder)} if folder else {}), "messages": [{"role": "user", "text": f"Release plan of {sid}."}], **doc}
    sessions.update_doc(sid, lambda _: record)


def test_an_assistant_reads_what_the_person_kept_and_nothing_private(pc, monkeypatch):
    task = "task_" + "a" * 32
    open_ids = [
        keep("Prefers short replies."),
        keep("The site deploys on Fridays.", scope="task", task_id=SITE),
        keep("The review team checks links.", scope="task", task_id="team:review"),
        keep("The import took nine minutes.", scope="task", task_id="run:20261220-1"),
    ]
    closed_ids = [
        keep("Claude keeps a private note.", scope="agent", owner_agent_id="roster:claude"),
        keep("The task is half done.", scope="task", task_id=task),
        keep("A tenant's own note.", Caller(kind="agent", owner_id="tenant:other", agent_id="dot", connection="dot")),
    ]
    session = Caller(kind="agent", agent_id="claude", project_key=KEYS["acme"], task_ids=frozenset({"run:20261220-2"}), run_id="20261220-2")
    with monkeypatch.context() as company:
        company.setattr(policy, "session_workspace", lambda caller: "wsp_acme")
        closed_ids += [keep("Acme pays by invoice.", session), keep("Acme's billing run failed.", session, scope="task", task_id="run:20261220-2")]

    assert bodies(search(pc)) == {"Prefers short replies.", "The site deploys on Fridays.", "The review team checks links.", "The import took nine minutes."}
    assert bodies(search(pc, query="note")) == set()
    assert search(pc, scopes=["agent"])["results"] == []
    assert bodies(search(pc, task_id=task)) == set()
    for mid in open_ids:
        assert pc_home_forward._memory_read(connection(pc), {"id": mid}, reader(pc))["entry"]["id"] == mid
    for mid in closed_ids:
        with pytest.raises(tasks.NotFound):
            pc_home_forward._memory_read(connection(pc), {"id": mid}, reader(pc))


def by_run(run: str, *keys: str, **kw) -> Caller:
    """그 run 의 노드에서 도는 에이전트. 공유 범위가 꺼진 설치라 회사 폴더에서도 Workspace 표지가 찍히지 않는다."""
    return Caller(kind="agent", agent_id="claude", run_id=run, session_id=f"run:{run}/n1", task_ids=frozenset({f"run:{run}", *keys}), **kw)


def test_work_in_a_company_folder_stays_on_the_pc_without_a_workspace_mark(pc, monkeypatch):
    """회사 폴더의 일은 표지 없이도 가른다 - 프로젝트 열쇠, 아니면 그것을 쓴 run 의 폴더로 본다. 모르면 회사의 것이다."""
    team = "team:review"
    keep("Acme ships on Mondays.", by_run("r-acme", ACME), scope="task", task_id=ACME)
    keep("Acme's build failed twice.", by_run("r-acme"), scope="task", task_id="run:r-acme")
    keep("The review team fixed Acme's invoice code.", by_run("r-acme", team), scope="task", task_id=team)
    keep("A removed folder held the parser.", by_run("r-gone"), scope="task", task_id="run:r-gone")
    keep("Nobody knows where this ran.", by_run("r-lost"), scope="task", task_id="run:r-lost")
    keep("A coding thread moved the parser.", Caller(kind="agent", agent_id="claude", connection="chat-engine", session_id="engine:t1", task_ids=frozenset({"engine:t1"})),
         scope="task", task_id="engine:t1")
    keep("The site moved to Vite.", by_run("r-site", SITE), scope="task", task_id=SITE)
    keep("The review team reads the site first.", by_run("r-site", team), scope="task", task_id=team)
    keep("The review team meets at ten.", scope="task", task_id=team)
    mixed = default_store().write(by_run("r-site", team), write_request({"scope": "task", "task_id": team, "body": "Now on the site menu."}))
    open_here = {"The site moved to Vite.", "The review team reads the site first.", "The review team meets at ten."}
    assert bodies(search(pc)) == {*open_here, "Now on the site menu."}

    # 회사 폴더의 run 이 고쳐 쓰면 그 글은 회사의 것이다 - 행에는 처음 쓴 run 만 남는다
    default_store().write(by_run("r-acme", team), write_request({"operation": "replace", "id": mixed["id"], "expected_version": 1, "body": "Now on Acme's invoices."}))
    assert bodies(search(pc)) == open_here
    with pytest.raises(tasks.NotFound):
        pc_home_forward._memory_read(connection(pc), {"id": mixed["id"]}, reader(pc))

    with monkeypatch.context() as lost:
        def unreadable():
            raise MemoryUnavailable("The organizations file could not be read")
        lost.setattr(policy, "org_projects", unreadable)
        assert bodies(search(pc)) == set()
    monkeypatch.setattr(policy, "org_projects", frozenset)          # 조직이 없는 설치는 볼 것이 없다
    assert {"Acme ships on Mondays.", "Nobody knows where this ran."} <= bodies(search(pc))


def test_a_row_leaves_without_naming_who_else_works_here(pc):
    keep("Prefers short replies.")
    mid = keep("The site deploys on Fridays.", Caller(kind="agent", agent_id="grok", connection="grok-bot", session_id="connection:grok-bot", task_ids=frozenset({SITE})),
               scope="task", task_id=SITE)
    keep("The import took nine minutes.", by_run("20261220-1"), scope="task", task_id="run:20261220-1")
    chat("duet", by="pc-home")
    rows = search(pc, query="")["results"]
    rows.append(pc_home_forward._memory_read(connection(pc), {"id": mid}, reader(pc))["entry"])
    assert len(rows) == 5 and "grok" not in json.dumps(rows)
    assert {key for row in rows for key in row["provenance"]} == {"origin", "agent", "created_at"}
    assert {row["body"]: row["provenance"]["agent"] for row in rows if row["source_location"] == "pc"} == {
        "Prefers short replies.": None, "The site deploys on Fridays.": None, "The import took nine minutes.": "claude"}
    assert not {"sources", "owner_id"} & {key for row in rows for key in row}


def test_time_agent_and_status_narrow_the_answer_from_the_pc(pc, monkeypatch):
    keep("Prefers short replies.")
    keep("The import took nine minutes.", by_run("20261220-1"), scope="task", task_id="run:20261220-1")
    for sid, agent, day in (("mine", "claude", 10), ("codex", "codex", 20)):
        monkeypatch.setattr(sessions, "_now", lambda day=day: f"2026-01-{day}T12:00:00")       # 시간대 없는 이 PC 의 시각
        chat(sid, agent=agent)
    noon = datetime(2026, 1, 10, 12).astimezone(timezone.utc)
    ask = lambda **kw: (bodies(search(pc, **kw)), threads(search(pc, **kw)))      # noqa: E731
    everything = {"Prefers short replies.", "The import took nine minutes."}
    assert ask() == (everything, {"mine", "codex"})
    assert ask(until=(noon + timedelta(minutes=1)).isoformat()) == (set(), {"mine"})
    assert ask(until=noon.isoformat()) == (set(), set())
    assert ask(since=noon.isoformat(), until=(noon + timedelta(days=1)).isoformat()) == (set(), {"mine"})
    assert ask(since=(noon + timedelta(days=1)).isoformat()) == (everything, {"codex"})
    assert ask(agent="claude") == ({"The import took nine minutes."}, {"mine"})
    assert ask(statuses=["confirmed"]) == ({"Prefers short replies."}, set())
    assert ask(statuses=["retired"]) == (set(), set()) and ask(statuses=[]) == ask()
    with pytest.raises(tasks.TaskError):
        search(pc, since="yesterday")


def test_settings_that_cannot_be_read_close_the_door_and_are_not_written_over(pc, monkeypatch):
    """주인이 건 제한은 읽지 못했다고 풀리지 않는다. 없는 파일만 비어 있는 것이다."""
    seen = {"id": DUET, "name": "Duet", "service": "claude"}
    assert pc_home_callers.effective_caller(DUET) is None
    pc_home_callers.record_seen(seen)
    pc_home_callers.update_caller(DUET, permission_tier="supervised_strict", allowed_workspaces=["site"])
    path = pc_home_callers._path()
    kept = path.read_bytes()

    def refused(*_args, **_kw):
        raise PermissionError("in use")

    asks = (lambda: pc_home_callers.record_seen(seen), lambda: pc_home_callers.effective_caller(DUET, seen), pc_home_callers.list_callers,
            lambda: pc_home_callers.claim_persona(DUET, "duet"), lambda: pc_home_callers.update_caller(DUET, name="Duo"))
    with monkeypatch.context() as locked:
        locked.setattr(atomic_io, "read_text", refused)
        for ask in asks:
            with pytest.raises(pc_home.HomeUnavailable):
                ask()
    assert path.read_bytes() == kept and pc_home_callers.effective_caller(DUET, seen)["allowed_workspaces"] == ["site"]
    for damaged in ("{broken", "[]"):
        path.write_text(damaged, encoding="utf-8")
        for ask in asks:
            with pytest.raises(pc_home.HomeUnavailable, match="callers.json"):
                ask()
        assert path.read_text(encoding="utf-8") == damaged


def test_an_assistant_reads_the_persons_chats_and_its_own(pc):
    chat("mine")
    chat("at-site", folder=pc / "site")
    chat("duet", by="pc-home")
    closed = {"other-seat": {"by": "pc-home", "seat": GROK}, "local-bot": {"by": "grok-bot"}, "at-acme": {"folder": pc / "acme"}}
    for sid, kw in closed.items():
        chat(sid, **kw)
    chat("damaged")
    path = storage.runs_dir() / "chat" / "sessions" / "damaged.json"
    path.write_text(json.dumps({**json.loads(path.read_text(encoding="utf-8")), "operator": {"id": "?"}}), encoding="utf-8")
    for sid in ("mine", "duet", *closed, "damaged"):
        keep(f"Learned in {sid}.", scope="task", task_id=f"chat:{sid}")

    answer = search(pc, query="release plan")
    assert threads(answer) == {"mine", "at-site", "duet"}
    assert bodies(search(pc)) == {"Learned in mine.", "Learned in duet."}
    assert threads(search(pc, query="release plan", who=GROK)) == {"mine", "at-site", "other-seat"}
    for sid, seen in (("mine", True), ("duet", True), *((sid, False) for sid in (*closed, "damaged"))):
        thread = "mem_" + hashlib.sha256(f"pc-thread:{sid}".encode()).hexdigest()[:32]
        if seen:
            assert "Release plan" in pc_home_forward._memory_read(connection(pc), {"id": thread}, reader(pc))["entry"]["body"]
        else:
            with pytest.raises(tasks.NotFound):
                pc_home_forward._memory_read(connection(pc), {"id": thread}, reader(pc))


def test_a_run_inside_another_assistants_chat_is_that_chats(pc):
    chat("other-seat", by="pc-home", seat=GROK)
    turn = Caller(kind="agent", agent_id="claude", session_id="chat:other-seat", run_id="r1", task_ids=frozenset({"run:r1"}))
    keep("Grok asked for a price list.", turn, scope="task", task_id="run:r1")
    assert bodies(search(pc)) == set()
    assert bodies(search(pc, who=GROK)) == {"Grok asked for a price list."}


def test_the_folders_a_person_chose_limit_projects_and_chats(pc):
    keep("Prefers short replies.")
    keep("The site deploys on Fridays.", scope="task", task_id=SITE)
    keep("The shop sells tea.", scope="task", task_id=SHOP)
    keep("The review team checks links.", scope="task", task_id="team:review")
    chat("at-site", folder=pc / "site")
    chat("at-shop", folder=pc / "shop")
    chat("nowhere")
    chat("duet", by="pc-home")

    chosen = search(pc, chosen=["site"])
    assert bodies(chosen) == {"Prefers short replies.", "The site deploys on Fridays."}
    assert threads(chosen) == {"at-site", "duet"}
    assert bodies(search(pc, chosen=[])) == {"Prefers short replies."}
    assert "The shop sells tea." in bodies(search(pc))


def test_core_notes_that_an_agent_rewrites_stay_on_the_pc(pc):
    locked = core.create(default_store(), PERSON, {"agent_id": "claude", "label": "human", "body": "Works in Korean."})
    own = core.create(default_store(), PERSON, {"agent_id": "claude", "label": "plan", "body": "Next: the tests.", "mutability": "agent_owned"})
    asked = lambda **args: pc_home_forward._memory_core(connection(pc), args, reader(pc))      # noqa: E731
    assert [block["id"] for block in asked()["blocks"]] == [locked["id"]]
    assert asked(block_id=locked["id"])["block"]["body"] == "Works in Korean."
    with pytest.raises(tasks.NotFound):
        asked(block_id=own["id"])


def test_private_memories_do_not_crowd_out_the_list(pc):
    keep("The site deploys on Fridays.", scope="task", task_id=SITE)
    for n in range(60):
        keep(f"Private step {n}.", scope="agent", owner_agent_id="roster:claude")
        keep(f"Task step {n}.", scope="task", task_id="task_" + "b" * 32)
    assert bodies(search(pc, limit=5)) == {"The site deploys on Fridays."}


def test_closed_task_memories_do_not_hide_a_personal_match(pc):
    keep("The release checklist lives in the wiki, next to many other pages about the office.")
    for n in range(60):
        keep(f"Release checklist step {n}.", scope="task", task_id="task_" + "c" * 32)
    assert bodies(search(pc, query="release checklist", limit=5, mode="keyword")) == {"The release checklist lives in the wiki, next to many other pages about the office."}
