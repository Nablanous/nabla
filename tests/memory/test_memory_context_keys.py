"""컨텍스트 열쇠(D715)의 꼴과 묶는 쪽 — 과제 열쇠의 문법, 열쇠 발급, 재개 사슬, 세션을 시작할 때의 안내 줄, 채팅 엔진 스레드 · 위임 Task 의 프로젝트.

저장소의 읽기 · 쓰기 경계는 `test_db_memory_context_keys.py` 가 잰다.
"""
from __future__ import annotations

import pytest

from backend import chat_engine, engine_threads, projects
from backend.memory import brief, contexts
from backend.memory.injection import told
from backend.memory.keys import MemoryKeys
from backend.memory.models import Caller, MemoryInvalid, check_task_id, valid_task_id

CONN = {"id": chat_engine.CONNECTION_ID, "kind": "local"}
PROJECT_KEY = "git:example/repo"
PROJECT = "project:" + projects.project_id(PROJECT_KEY)


@pytest.mark.parametrize("task_id", ["team:research-team", "team:리서치.v2", "team:" + "a" * 80, "project:0123456789abcdef"])
def test_context_keys_are_task_ids(task_id):
    assert valid_task_id(task_id) and contexts.is_context(task_id) and check_task_id(task_id) == task_id


@pytest.mark.parametrize("task_id", ["team:", "team:a/b", "team:" + "a" * 81, "project:0123", "project:0123456789ABCDEF",
                                     "project:../0123456789abcdef", "teams:x", "project:0123456789abcdef "])
def test_malformed_context_keys_are_refused(task_id):
    assert not valid_task_id(task_id)
    with pytest.raises(MemoryInvalid, match="team:<team id> or project:<project id>"):
        check_task_id(task_id)


def test_run_and_chat_keys_are_not_context_keys():
    assert not any(contexts.is_context(t) for t in ("run:r1", "chat:c1", "engine:t1", "task_" + "a" * 32, None, 3))


def test_a_memory_key_carries_context_keys_and_refuses_malformed_ones():
    keys = MemoryKeys()
    key = keys.issue(run_id="r1", agent_id="claude", task_ids=["run:r1", "team:research-team", PROJECT], session_id="run:r1/n")
    assert keys.context(key)["task_ids"] == sorted(["run:r1", "team:research-team", PROJECT])
    with pytest.raises(MemoryInvalid):
        keys.issue(run_id="r1", agent_id="claude", task_ids=["project:nope"], session_id="run:r1/n")


def test_the_default_task_of_a_resumed_run_is_that_run_and_never_a_context_key():
    resumed = Caller(kind="agent", task_ids=frozenset({"run:r3", "run:r2", "run:r1", "team:s", PROJECT}), run_id="r3")
    assert resumed.primary_task == "run:r3"
    assert Caller(kind="agent", task_ids=frozenset({"team:s", PROJECT})).primary_task is None
    chat = Caller(kind="agent", task_ids=frozenset({"run:r2", "run:r1", "chat:c1"}), run_id="r2")
    assert chat.primary_task == "chat:c1"                   # 대화가 run 보다 먼저인 규칙은 그대로다


def test_lineage_walks_back_through_resumed_runs_and_stops_on_cycles_and_gaps():
    docs = {"b": {"run_id": "b", "resumed_from": "a"}, "a": {"run_id": "a"}}
    assert contexts.lineage({"run_id": "c", "resumed_from": "b"}, docs.get) == ["c", "b", "a"]
    assert contexts.lineage({"run_id": "c", "resumed_from": "gone"}, docs.get) == ["c", "gone"]
    loop = {"y": {"run_id": "y", "resumed_from": "x"}}
    assert contexts.lineage({"run_id": "x", "resumed_from": "y"}, loop.get) == ["x", "y"]
    assert contexts.lineage(None, docs.get) == [] and contexts.lineage({"run_id": "c"}, docs.get) == ["c"]

    def broken(_rid):
        raise OSError("unreadable")

    assert contexts.lineage({"run_id": "c", "resumed_from": "b"}, broken) == ["c", "b"]


def test_a_project_lookup_failure_adds_no_key(monkeypatch, tmp_path):
    def fails(_path):
        raise projects.ProjectError("Could not look up the project of this folder with git")

    monkeypatch.setattr(projects, "key_for_path", fails)
    assert contexts.project_of_path(tmp_path) is None and contexts.for_run(None, tmp_path) == frozenset()
    monkeypatch.setattr(projects, "key_for_path", lambda _path: PROJECT_KEY)
    assert contexts.for_run(None, tmp_path) == frozenset({PROJECT})
    assert contexts.for_run(None, None, project_key=PROJECT_KEY) == frozenset({PROJECT})


def _bound(*task_ids: str) -> Caller:
    return Caller(kind="agent", agent_id="claude", task_ids=frozenset(task_ids), session_id="run:r1/n", run_id="r1")


@pytest.fixture
def hears(monkeypatch):
    """세션을 시작할 때 듣는 말 가운데 열쇠의 줄 — 세어 줄 기억은 없다."""
    monkeypatch.setattr(brief, "start", lambda *a, **kw: ("", []))
    return lambda caller, writes=True: told(caller, "", writes=writes, store=object())[0]


def test_a_writing_session_hears_the_context_keys_it_may_write(hears):
    assert hears(_bound("run:r1")) == ""
    both = hears(_bound("run:r1", "team:s", PROJECT))
    # 범위를 주지 않으면 그 프로젝트로 간다(D770) - 열쇠를 외우게 하지 않는다. 팀의 열쇠는 골라서 쓴다
    assert contexts.HOME_NOTE in both and PROJECT not in both and "task_id team:s for later runs of this team" in both
    alone = hears(_bound("run:r1", PROJECT))
    assert contexts.HOME_NOTE in alone and "To share a memory beyond this run" not in alone
    assert hears(_bound("run:r1", "team:s", PROJECT), writes=False) == ""                 # 읽기만 하는 세션에는 쓸 자리를 말하지 않는다


def test_the_note_never_promises_the_project_when_a_plain_write_goes_elsewhere(hears):
    """바깥 연결과 Del 의 설계 턴은 범위를 주지 않으면 주인의 개인 기억이다 - 프로젝트의 열쇠는 골라서 쓴다."""
    outside = Caller(kind="agent", agent_id="dot", connection="dot", task_ids=frozenset({PROJECT}), session_id="connection:dot")
    designer = Caller(kind="agent", agent_id="del", task_ids=frozenset({"run:r1", PROJECT}), session_id="chat:c1", run_id="r1")
    for caller in (outside, designer):
        text = hears(caller)
        assert contexts.HOME_NOTE not in text and f"task_id {PROJECT} for other sessions in this project" in text


def test_a_shared_session_turn_is_not_told_about_keys_closed_to_it(hears, monkeypatch):
    from backend import sessions

    monkeypatch.setattr(sessions, "shared_or_unreadable", lambda sid: sid == "shared-1")
    shared = Caller(kind="agent", agent_id="claude", task_ids=frozenset({"run:r1", "chat:shared-1", "team:s"}), session_id="chat:shared-1", run_id="r1")
    assert hears(shared) == ""
    private = Caller(kind="agent", agent_id="claude", task_ids=frozenset({"run:r1", "chat:mine", "team:s"}), session_id="chat:mine", run_id="r1")
    assert "task_id team:s" in hears(private)


# ── 채팅 엔진 ────────────────────────────────────────────────────────────
@pytest.fixture
def repo(monkeypatch, tmp_path):
    folder = tmp_path / "repo"
    folder.mkdir()
    monkeypatch.setattr(projects, "key_for_path", lambda path: PROJECT_KEY if str(path) == str(folder) else None)
    return folder


def test_a_chat_engine_thread_in_a_project_is_bound_to_that_project(monkeypatch, repo):
    """엔진이 만든 스레드 — 엔진의 스레드 조회(`workspacePath`)로 폴더를 얻는다."""
    monkeypatch.setattr(engine_threads, "read_record", lambda thread: None)
    monkeypatch.setattr(engine_threads, "configured", lambda: True)
    monkeypatch.setattr(engine_threads, "peek", lambda thread, runs=3: {"thread": {"workspacePath": str(repo)}, "runs": []})
    caller = chat_engine.memory_caller(CONN, {"threadId": "t-1"})
    assert caller.task_ids == frozenset({"engine:t-1", PROJECT}) and caller.connection == chat_engine.CONNECTION_ID
    assert caller.primary_task == "engine:t-1"                       # 기본 쓰기는 그대로 스레드의 열쇠다


def test_a_thread_nabla_started_uses_its_record_and_never_asks_the_engine(monkeypatch, repo):
    asked = []
    monkeypatch.setattr(engine_threads, "read_record", lambda thread: {"workspace": {"path": str(repo)}, "caller": {"kind": "tui", "key": thread}})
    monkeypatch.setattr(engine_threads, "peek", lambda *a, **k: asked.append(a) or {})
    assert chat_engine.thread_project("t-2") == (PROJECT_KEY, True) and asked == []
    monkeypatch.setattr(engine_threads, "read_record", lambda thread: {"workspace": {"scratch": True}, "caller": {"kind": "tui", "key": thread}})
    assert chat_engine.thread_project("t-2") == (None, True)


def test_a_thread_whose_project_is_unknown_is_not_read_as_a_thread_without_one(monkeypatch, repo):
    """확인하지 못한 것(False)과 프로젝트가 아닌 것(True)은 다른 답이다(D770) - 어느 쪽이든 프로젝트의 열쇠는 묶이지 않는다."""
    monkeypatch.setattr(engine_threads, "read_record", lambda thread: None)
    monkeypatch.setattr(engine_threads, "configured", lambda: False)
    assert chat_engine.thread_project("t-3") == (None, False)
    assert chat_engine.memory_caller(CONN, {"threadId": "t-3"}).task_ids == frozenset({"engine:t-3"})
    monkeypatch.setattr(engine_threads, "configured", lambda: True)

    def unreachable(thread, runs=3):
        raise chat_engine.EngineError(503, "engine_unreachable", "The chat engine is not reachable.")

    monkeypatch.setattr(engine_threads, "peek", unreachable)
    assert chat_engine.thread_project("t-3") == (None, False)
    monkeypatch.setattr(engine_threads, "peek", lambda thread, runs=3: {"runs": []})
    assert chat_engine.thread_project("t-3") == (None, False)
    monkeypatch.setattr(engine_threads, "peek", lambda thread, runs=3: {"thread": {"workspacePath": None}, "runs": []})
    assert chat_engine.thread_project("t-3") == (None, True)
    monkeypatch.setattr(engine_threads, "peek", lambda thread, runs=3: {"thread": {"workspacePath": "C:/elsewhere"}, "runs": []})
    assert chat_engine.thread_project("t-3") == (None, True)

    def silent(_path):
        raise projects.ProjectError("Could not look up the project of this folder with git")

    monkeypatch.setattr(projects, "key_for_path", silent)
    assert chat_engine.thread_project("t-3") == (None, False)
    assert chat_engine.thread_project("client:dot") == (None, True)    # 바깥 MCP 클라이언트의 스레드에는 폴더가 없다


def test_a_delegated_tasks_first_message_counts_its_projects_memory(monkeypatch, repo):
    from backend import local_models, task_threads, tasks
    from backend.memory import injection

    seen = []
    monkeypatch.setattr(brief, "start", lambda store, caller, text, **kw: seen.append((caller, kw["search"])) or ("told", []))
    monkeypatch.setattr(injection, "session_pack", lambda caller, query, **kw: seen.append((caller, kw["read_tool"])) or ("the text", ["m1"]))
    task = {"id": "task_" + "c" * 32, "workspace": str(repo)}
    monkeypatch.setattr(tasks, "tasks_dir", lambda: repo / "tasks")
    tasks._write_task(task)
    planner = {"target": {"agent_id": "planner", "driver": "claudeAgent"}}
    assert task_threads.memory_section(task, planner, "q") == "told"
    caller, tool = seen[0]
    assert (caller.task_ids, caller.connection, tool) == (frozenset({task["id"], PROJECT}), chat_engine.CONNECTION_ID, "nabla_memory_search")
    task_threads.memory_section({"id": task["id"]}, planner, "q")
    assert seen[1][0].task_ids == frozenset({task["id"]})
    # 이 PC 의 모델은 글을 받는다(D796) — 이 PC 를 떠나지 않는다. Ollama 가 자기 서버에서 돌리는 모델은 아니다
    local = {"target": {"agent_id": "planner", "driver": "localModel"}, "model": "qwen3:8b", "permission": "edits"}
    assert task_threads.memory_section(task, local, "q") == f"the text\n{task_threads.MEMORY_WRITE}" and seen[2] == (caller, "nabla_memory_read")
    assert task_threads.memory_section(task, {**local, "model": "gpt-oss:120b-cloud"}, "q") == f"told\n{task_threads.MEMORY_WRITE}"
    # Labs 의 모델은 다른 컴퓨터로 옮길 수 있다(D811) — 지금 이 PC 에서 돌 때만 글을 받는다
    labs = {**local, "model": "ep_0123456789abcdef"}
    for place, said in (("local", "the text"), ("remote", "told")):
        monkeypatch.setattr(local_models, "find_model", lambda ref, place=place, **kw: {"locality": place} if ref == "labs:ep_0123456789abcdef" else None)
        assert task_threads.memory_section(task, labs, "q") == f"{said}\n{task_threads.MEMORY_WRITE}"
