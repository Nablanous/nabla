"""컨텍스트 열쇠(D715) — `team:<구조 id>` · `project:<project_id>` 과제 기억이 run · 재개 · 채팅 엔진 스레드를 넘어 나뉘고, 주인 · Workspace 경계를 넘지 않는다.

호출자는 러너 · 채팅 엔진이 짓는 꼴 그대로다(`TeamRunner._memory_caller` · `chat_engine.memory_caller`) — 묶인 과제에 컨텍스트 열쇠가 더해진다.
Workspace 가 적힌 행은 공유 범위(Pro)를 켜지 않고 표의 칸을 직접 채워 만든다 — 코어의 읽기 조건만 잰다.
"""
from __future__ import annotations

import pytest
import sqlalchemy as sa

from _optional import needs
from backend import db
from backend.memory import contexts
from backend.memory import database as memory_database
from backend.memory.injection import session_pack
from backend.memory.models import Caller, MemoryDenied, MemoryNotFound, SearchQuery, WriteRequest
from backend.memory.store import MemoryStore

TEAM = "team:research-team"
OTHER_TEAM = "team:design-review"
PROJECT = "project:0123456789abcdef"
OTHER_PROJECT = "project:fedcba9876543210"
ALICE = "usr_" + "a" * 32
BOB = "usr_" + "b" * 32
WS = "ws_" + "1" * 32


def _run(run: str, *contexts: str, owner: str | None = None, agent: str = "claude", ancestors: tuple[str, ...] = ()) -> Caller:
    """러너의 노드 호출자 — 그 run(과 재개면 조상 run)의 열쇠에 컨텍스트 열쇠가 더해진 꼴."""
    tasks = {f"run:{run}", *(f"run:{a}" for a in ancestors), *contexts}
    return Caller(kind="agent", owner_id=owner, agent_id=agent, task_ids=frozenset(tasks), session_id=f"run:{run}/n1", run_id=run)


def _engine(thread: str, *contexts: str, owner: str | None = None) -> Caller:
    """채팅 엔진의 호출자 — 연결이고 묶인 과제는 그 스레드와 스레드의 프로젝트다."""
    return Caller(kind="agent", owner_id=owner, agent_id="basic:codex", connection="chat-engine",
                  task_ids=frozenset({f"engine:{thread}", *contexts}), session_id=f"engine:{thread}")


@pytest.fixture
def store(memdb, clock):
    return MemoryStore(clock=clock, decay_every=0, closed_tasks=lambda: {}, embedder=None)


def _save(store: MemoryStore, caller: Caller, body: str, task_id: str | None = None) -> dict:
    return store.write(caller, WriteRequest(scope="task", body=body, task_id=task_id))


def _bodies(store: MemoryStore, caller: Caller, **query) -> set[str]:
    return {e["body"] for e in store.search(caller, SearchQuery(mode="keyword", limit=50, **query))["results"]}


def _row(mid: str):
    with memory_database.engine().connect() as c:
        return c.execute(sa.select(db.memory_entries).where(db.memory_entries.c.id == mid)).first()


def _place(mid: str, workspace: str) -> None:
    """그 행을 Workspace 에서 쓴 행으로 만든다 — 조직 Workspace 에 든 run 의 쓰기가 남기는 꼴(`TaskPolicy.write_columns`)."""
    with memory_database.engine().begin() as c:
        c.execute(sa.update(db.memory_entries).where(db.memory_entries.c.id == mid).values(workspace_id=workspace))


# ── 팀 · 재개 ────────────────────────────────────────────────────────
def test_a_later_run_of_the_same_team_reads_what_an_earlier_run_shared(store):
    first = _save(store, _run("r1", TEAM), "The staging database is read-only on Fridays.", task_id=TEAM)
    assert _row(first["id"]).task_id == TEAM
    assert _bodies(store, _run("r2", TEAM)) == {"The staging database is read-only on Fridays."}
    assert _bodies(store, _run("r3", OTHER_TEAM)) == set()          # 다른 팀은 못 읽는다
    assert _bodies(store, _run("r4")) == set()                       # 팀이 아닌 run 도
    section, ids = session_pack(_run("r2", TEAM), "staging", store=store, mark_used=False)
    assert ids == [first["id"]] and "team:research-team" in section


def test_existing_squad_memory_keeps_its_owner_and_is_found_by_both_spellings(store):
    old = "squad:research-team"
    body = "The research archive closes on Fridays."
    saved = _save(store, _run("r1", old, owner=ALICE), body, task_id=old)
    assert _row(saved["id"]).task_id == TEAM
    # 이 시험의 임시 DB에서 이전 버전이 남긴 행을 재현한다.
    with memory_database.engine().begin() as conn:
        conn.execute(sa.update(db.memory_entries).where(db.memory_entries.c.id == saved["id"]).values(task_id=old))
    for key in (TEAM, old):
        assert _bodies(store, _run("r2", TEAM, owner=ALICE), task_id=key) == {body}
        assert not _bodies(store, _run("r3", TEAM, owner=BOB), task_id=key)
    assert not _bodies(store, _run("r4", OTHER_TEAM, owner=ALICE))
    assert _row(saved["id"]).task_id == old


def test_the_default_write_stays_in_the_run_and_the_team_key_is_chosen(store):
    """컨텍스트 열쇠는 쓰기의 기본 과제가 아니다 — 에이전트가 공유할 것만 골라 쓴다."""
    kept = _save(store, _run("r1", TEAM, PROJECT), "Scratch note for this run only.")
    assert _row(kept["id"]).task_id == "run:r1"
    assert _bodies(store, _run("r2", TEAM, PROJECT)) == set()


def test_a_resumed_run_reads_the_task_memory_of_the_run_it_resumes(store):
    """재개는 새 run id 로 돈다 — 조상 run 의 열쇠가 묶여 그 run 이 쓴 과제 기억을 잇는다. 쓰기의 기본 과제는 재개한 run 이다."""
    _save(store, _run("r1"), "Step two is half done; the migration file exists.")
    resumed = _run("r2", ancestors=("r1",))
    assert _bodies(store, resumed) == {"Step two is half done; the migration file exists."}
    later = _save(store, resumed, "Step two is finished.")
    assert _row(later["id"]).task_id == "run:r2"
    assert _bodies(store, _run("r9")) == set()


def test_an_agent_cannot_write_to_a_team_it_is_not_bound_to(store):
    with pytest.raises(MemoryDenied):
        _save(store, _run("r1", TEAM), "Leak into another team.", task_id=OTHER_TEAM)


# ── 주인 ────────────────────────────────────────────────────────────────
def test_context_rows_carry_their_owner_and_stay_with_that_owner(store):
    alice = _save(store, _run("r1", TEAM, owner=ALICE), "Alice prefers short reports.", task_id=TEAM)
    assert _row(alice["id"]).owner_id == ALICE
    assert _bodies(store, _run("r2", TEAM, owner=ALICE)) == {"Alice prefers short reports."}
    assert _bodies(store, _run("r3", TEAM, owner=BOB)) == set()
    assert _bodies(store, _run("r4", TEAM)) == set()                # 로컬 주인도 남의 것이다
    with pytest.raises(MemoryDenied):
        store.read(_run("r3", TEAM, owner=BOB), alice["id"])
    # 같은 글을 다른 주인이 쓰면 합쳐지지 않고 두 행이다 — 합치기의 열쇠도 주인마다 갈린다
    bob = _save(store, _run("r3", TEAM, owner=BOB), "Alice prefers short reports.", task_id=TEAM)
    assert bob["id"] != alice["id"] and not bob["merged"] and _row(bob["id"]).owner_id == BOB


def test_a_person_writing_a_context_key_is_the_local_owner_and_reads_every_owner(store):
    _save(store, _run("r1", PROJECT, owner=ALICE), "Alice's project note.", task_id=PROJECT)
    mine = _save(store, Caller(), "The project ships from the main branch.", task_id=PROJECT)
    assert _row(mine["id"]).owner_id is None and _row(mine["id"]).status == "confirmed"
    assert _bodies(store, Caller(), task_id=PROJECT) == {"Alice's project note.", "The project ships from the main branch."}
    assert _bodies(store, _run("r2", PROJECT)) == {"The project ships from the main branch."}


def test_an_agent_forgets_only_its_own_context_candidates(store):
    mine = _save(store, _run("r1", TEAM, agent="claude"), "Claude's team note.", task_id=TEAM)
    with pytest.raises(MemoryDenied):
        store.forget(_run("r2", TEAM, agent="codex"), mine["id"])
    store.forget(_run("r2", TEAM, agent="claude"), mine["id"])
    assert _bodies(store, _run("r3", TEAM)) == set()


# ── 프로젝트 · 채팅 엔진 ─────────────────────────────────────────────────
def test_runs_and_chat_engine_threads_of_one_project_share_its_memory(store):
    from_run = _save(store, _run("r1", PROJECT), "Use pnpm, not npm, in this repository.", task_id=PROJECT)
    assert _bodies(store, _engine("t1", PROJECT)) == {"Use pnpm, not npm, in this repository."}
    from_thread = _save(store, _engine("t1", PROJECT), "The API base path is /v2.", task_id=PROJECT)
    assert _row(from_thread["id"]).workspace_id is None and _row(from_thread["id"]).owner_id is None
    assert _bodies(store, _engine("t2", PROJECT)) == {"Use pnpm, not npm, in this repository.", "The API base path is /v2."}
    assert _bodies(store, _run("r2", PROJECT)) == {"Use pnpm, not npm, in this repository.", "The API base path is /v2."}
    assert _bodies(store, _engine("t3", OTHER_PROJECT)) == set()
    assert _bodies(store, _engine("t4")) == set()
    assert store.read(_engine("t2", PROJECT), from_run["id"])["task_id"] == PROJECT


def test_a_chat_engine_thread_reads_only_its_owners_project_rows(store):
    _save(store, _run("r1", PROJECT, owner=ALICE), "Alice's deploy checklist.", task_id=PROJECT)
    assert _bodies(store, _engine("t1", PROJECT)) == set()
    assert _bodies(store, _engine("t1", PROJECT, owner=ALICE)) == {"Alice's deploy checklist."}
    assert _bodies(store, _engine("t1", PROJECT, owner=BOB)) == set()


def test_a_chat_engine_thread_never_reads_a_project_row_written_in_a_workspace(store):
    """조직 Workspace 에 든 run 이 쓴 프로젝트 기억은 연결(채팅 엔진)에 닿지 않는다 — 주인이 같아도. 그 run 의 Workspace 안의 세션은 그대로 읽는다."""
    placed = _save(store, _run("r1", PROJECT), "Acme's customer list lives in the CRM.", task_id=PROJECT)
    _place(placed["id"], WS)
    plain = _save(store, _run("r2", PROJECT), "Run the linter before each commit.", task_id=PROJECT)
    engine = _engine("t1", PROJECT)
    assert _bodies(store, engine) == {"Run the linter before each commit."}
    with pytest.raises(MemoryDenied):
        store.read(engine, placed["id"])
    section, ids = session_pack(engine, "customer CRM linter", store=store, mark_used=False)
    assert ids == [plain["id"]] and "CRM" not in (section or "")
    # 자리가 없는(Workspace 밖의) run 세션도 그 행을 못 읽는다 — 원래 과제 기억의 규칙(자리가 같을 때만)이다
    assert _bodies(store, _run("r3", PROJECT)) == {"Run the linter before each commit."}


def test_an_unbound_chat_engine_thread_cannot_name_a_project_key(store):
    with pytest.raises(MemoryDenied):
        _save(store, _engine("t1"), "Claimed project note.", task_id=PROJECT)
    _save(store, _run("r1", PROJECT), "A project note.", task_id=PROJECT)
    assert _bodies(store, _engine("t1"), task_id=PROJECT) == set()


def test_members_never_reach_context_keys(store):
    note = _save(store, _run("r1", PROJECT, owner=ALICE), "Alice's project note.", task_id=PROJECT)
    with pytest.raises(MemoryNotFound):
        store.read(Caller(kind="member", owner_id=ALICE, access_role="editor"), note["id"])


# ── 공유 세션(D582) ──────────────────────────────────────────────────────
SHARED_CHAT = "20261202-090000-0123456789abcdef"


def _shared_turn(owner: str | None = ALICE) -> Caller:
    """공유 세션의 차례 하나 — 같은 주인의 run 이 팀 · 프로젝트에 묶였어도 그 대화의 답은 세션의 모든 사람이 읽는다."""
    from backend import sessions

    sessions.update_doc(SHARED_CHAT, lambda _: {
        "id": SHARED_CHAT, "visibility": sessions.SHARED, "owner": ALICE, "created_at": "2026-12-02T00:00:00Z",
        "agent": "claude", "mode": "agent", "permission": "plan", "queue": [], "running": None, "messages": []})
    return Caller(kind="agent", owner_id=owner, agent_id="claude", task_ids=frozenset({"run:r9", f"chat:{SHARED_CHAT}", TEAM, PROJECT}),
                  session_id=f"chat:{SHARED_CHAT}", run_id="r9")


def test_a_shared_session_turn_neither_reads_nor_writes_team_or_project_memory(store):
    team_note = _save(store, _run("r1", TEAM, owner=ALICE), "Alice's team note.", task_id=TEAM)
    project_note = _save(store, _run("r1", PROJECT, owner=ALICE), "Alice's project note.", task_id=PROJECT)
    turn = _shared_turn()
    assert _bodies(store, turn) == set() and _bodies(store, turn, task_id=PROJECT) == set()
    for note in (team_note, project_note):
        with pytest.raises(MemoryDenied):
            store.read(turn, note["id"])
    for key in (TEAM, PROJECT):
        with pytest.raises(MemoryDenied, match="team and project memory stay out"):
            _save(store, turn, "Leaked into the owner's memory.", task_id=key)
    own = _save(store, turn, "This chat's own note.", task_id=f"chat:{SHARED_CHAT}")
    assert _bodies(store, turn) == {"This chat's own note."} and own["task_id"] == f"chat:{SHARED_CHAT}"
    live = _live()
    _save(live, _run("r2", TEAM, owner=ALICE), "Alice's fresh team note.", task_id=TEAM)
    seen, _ids = session_pack(_run("r3", TEAM, owner=ALICE), "Alice fresh team note", store=live, mark_used=False)
    assert "Alice's fresh team note." in seen                         # 대조군 — 같은 주인의 private run 에는 실린다
    section, _ids = session_pack(turn, "Alice fresh team note", store=live, mark_used=False)
    assert "Alice's" not in (section or "")


def test_a_shared_session_turn_gets_no_team_or_project_core_block(store):
    from backend.memory import core

    block = core.create(store, Caller(), {"agent_id": "claude", "label": "team", "body": "Team core note.", "mutability": "agent_owned",
                                          "scope": "task", "task_id": TEAM})
    private = _run("r1", TEAM, owner=None)
    assert [b["id"] for b in core.for_session(store, private)] == [block["id"]]
    turn = _shared_turn(owner=None)
    assert core.for_session(store, turn) == []
    with pytest.raises(MemoryDenied, match="team and project memory stay out"):
        core.write(store, turn, {"label": "team", "body": "Overwritten from a shared chat.", "expected_version": 1, "scope": "task", "task_id": TEAM})


# ── 실제 러너 ────────────────────────────────────────────────────────────
OWN = "http://127.0.0.1:8123"


def _recording_keys(issued: list):
    from backend.memory.keys import MemoryKeys

    class Recording(MemoryKeys):
        def issue(self, **ctx):
            issued.append(ctx)
            return super().issue(**ctx)

    return Recording()


def _spy():
    from backend.executor.adapters.mock import MockAdapter

    class Spy(MockAdapter):
        """MCP 를 받는 어댑터 자리의 가짜 — 이름이 MockAdapter 가 아니어야 러너가 다리를 준비한다."""
        prompts: list[str] = []

        async def call(self, prompt, node_spec, ws, **kw):
            type(self).prompts.append(prompt)
            return await super().call(prompt, node_spec, ws, **kw)

    return Spy


def _saved(struct: dict) -> dict:
    """그 구조를 저장된 팀으로 만든다(`structures/<id>.json`) — 시험의 데이터 뿌리 아래다."""
    import json

    from backend import storage

    storage.structures_dir().mkdir(parents=True, exist_ok=True)
    (storage.structures_dir() / f"{struct['meta']['id']}.json").write_text(json.dumps(struct), encoding="utf-8")
    return struct


@needs("backend.mcp")
def test_a_saved_teams_nodes_are_bound_to_the_team_and_its_project(store, tmp_path, monkeypatch):
    from _m2_helpers import node, run, team
    from backend import projects

    folder = tmp_path / "repo"
    folder.mkdir()
    monkeypatch.setattr(projects, "key_for_path", lambda path: "git:example/repo" if path == folder else None)
    project = "project:" + projects.project_id("git:example/repo")
    struct = _saved(team([node("writer", "write", transport="headless")], [], "writer"))
    _save(_live(), _run("earlier", "team:t-m2"), "Release notes go in CHANGELOG.md.", task_id="team:t-m2")
    issued: list = []
    spy = _spy()
    out, runner = run(struct, tmp_path, factory=lambda e: spy(e), api_base=OWN, memory_keys=_recording_keys(issued), workspace=folder,
                      query="Where do release notes go?")
    assert set(issued[0]["task_ids"]) == {f"run:{runner.run_id}", "team:t-m2", project}
    prompt = spy.prompts[0]
    assert "1 of this team" in prompt and "task_id team:t-m2" in prompt and contexts.HOME_NOTE in prompt
    assert "CHANGELOG" not in prompt and "received" not in out["node_executions"][0]                  # 글은 스스로 열 때 간다(D796)


@needs("backend.mcp")
def test_an_unsaved_structure_shares_only_through_its_project(store, tmp_path, monkeypatch):
    """에이전트 하나와 직접 대화하는 즉석 구조 · 단발 실행의 구조는 저장되지 않는다 — 팀 열쇠가 없고 그 프로젝트의 열쇠로만 나눈다. 프로젝트 밖이면 아무것도 더하지 않는다."""
    from _m2_helpers import node, run, team
    from backend import projects

    monkeypatch.setattr(projects, "key_for_path", lambda path: None)
    issued: list = []
    spy = _spy()
    struct = team([node("agent", "x", transport="headless")], [], "agent")
    struct["meta"]["id"] = "agent_claude"
    _out, runner = run(struct, tmp_path, factory=lambda e: spy(e), api_base=OWN, memory_keys=_recording_keys(issued), workspace=tmp_path)
    assert issued[0]["task_ids"] == [f"run:{runner.run_id}"]
    assert "task_id team:" not in spy.prompts[0] and "task_id project:" not in spy.prompts[0]


def test_a_resumed_run_is_bound_to_every_run_it_resumes(memdb, tmp_path):
    """재개의 재개(A → B → C) — C 의 노드가 A · B 가 쓴 과제 기억을 읽고, 쓰기의 기본 과제는 C 다. 재개는 끝난 노드를 건너뛰므로 C 의 호출자를 직접 잰다."""
    from _m2_helpers import make_runner, node, team

    import asyncio

    struct = team([node("writer", "write", transport="headless")], [], "writer")
    first = asyncio.run(make_runner(struct, tmp_path).run())
    second = asyncio.run(make_runner(struct, tmp_path, resume_from=first).run())
    assert second["resumed_from"] == first["run_id"]
    third = make_runner(struct, tmp_path, resume_from=second)
    caller = third._memory_caller(node("writer", "write"), {"id": "claude-code"})
    assert {f"run:{first['run_id']}", f"run:{second['run_id']}", f"run:{third.run_id}"} <= caller.task_ids
    assert caller.primary_task == f"run:{third.run_id}"
    live = _live()
    _save(live, _run(first["run_id"]), "Half of the files are converted.")
    _save(live, _run(second["run_id"]), "The other half needs a schema change.")
    assert _bodies(live, caller) == {"Half of the files are converted.", "The other half needs a schema change."}
    assert _row(_save(live, caller, "Converted the rest.")["id"]).task_id == f"run:{third.run_id}"


def _live() -> MemoryStore:
    """실제 시계의 저장소 — 러너는 지금 시각으로 읽으므로 픽스처의 시계(2026-10-12)로 쓴 후보는 쇠퇴 기한을 넘는다."""
    return MemoryStore(embedder=None, decay_every=0, closed_tasks=lambda: {})
