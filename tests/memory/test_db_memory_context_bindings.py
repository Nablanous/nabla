"""컨텍스트 열쇠의 바인딩(D719) — 채팅 엔진이 스레드의 프로젝트 · 엔진 연결에 묶인 열쇠로 쓰고, 바깥 MCP 연결이 사람이 묶은 열쇠(`allow.memory_contexts`)로
읽고 쓴다. 그 행은 주인 본인의 것이고 Workspace 가 적히지 않는다(P10) — 다른 주인 · Workspace 에서 쓴 행 · 공유 세션으로 새지 않는다.

엔진은 실제 함수(`chat_engine.memory_write` · `memory_search`)를, 연결은 실제 앱의 `/api/memory` 를 부른다. Workspace 가 적힌 행은 공유 범위(Pro)를 켜지 않고
표의 칸을 직접 채워 만든다 — 코어의 읽기 조건만 잰다.
"""
from __future__ import annotations

import shutil

import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient

from _optional import has
from _paths import REPO_ROOT
from backend import chat_engine, db, engine_threads, projects, storage, tasks
from backend.main import create_app
from backend.memory import database as memory_database
from backend.memory import policy
from backend.memory.models import Caller, MemoryDenied, SearchQuery, WriteRequest
from backend.memory.store import default_store

PROJECT_KEY = "git:example/repo"
OTHER_KEY = "git:example/other"
PROJECT = "project:" + projects.project_id(PROJECT_KEY)
OTHER_PROJECT = "project:" + projects.project_id(OTHER_KEY)
TEAM = "team:research-team"
ALICE = "usr_" + "a" * 32
WS = "ws_" + "1" * 32
ENGINE = {"id": chat_engine.CONNECTION_ID, "kind": "local"}


def _run(run: str, *contexts: str, owner: str | None = None) -> Caller:
    return Caller(kind="agent", owner_id=owner, agent_id="claude", task_ids=frozenset({f"run:{run}", *contexts}),
                  session_id=f"run:{run}/n1", run_id=run)


def _row(mid: str):
    with memory_database.engine().connect() as c:
        return c.execute(sa.select(db.memory_entries).where(db.memory_entries.c.id == mid)).first()


def _place(mid: str, workspace: str) -> None:
    with memory_database.engine().begin() as c:
        c.execute(sa.update(db.memory_entries).where(db.memory_entries.c.id == mid).values(workspace_id=workspace))


def _bodies(caller: Caller) -> set[str]:
    return {e["body"] for e in default_store().search(caller, SearchQuery(mode="keyword", limit=50))["results"]}


@pytest.fixture
def threads(memdb, monkeypatch, tmp_path):
    """스레드 셋 — `t-repo` · `t-repo2` 는 등록 프로젝트의 폴더, `t-other` 는 다른 프로젝트, `t-loose` 는 프로젝트가 아닌 폴더에서 돈다(Nabla 의 기록)."""
    folders = {"t-repo": tmp_path / "repo", "t-repo2": tmp_path / "repo", "t-other": tmp_path / "other", "t-loose": tmp_path / "loose"}
    keys = {str(tmp_path / "repo"): PROJECT_KEY, str(tmp_path / "other"): OTHER_KEY}
    monkeypatch.setattr(projects, "key_for_path", lambda path: keys.get(str(path)))
    monkeypatch.setattr(engine_threads, "read_record",
                        lambda thread: {"workspace": {"path": str(folders[thread])}, "caller": {"kind": "tui", "key": thread}}
                        if thread in folders else None)
    monkeypatch.setattr(engine_threads, "configured", lambda: False)


def _write(thread: str, body: str, kind: str, conn: dict = ENGINE, **more) -> dict:
    return chat_engine.memory_write(conn, {"threadId": thread, "body": body, "kind": kind, **more})["entry"]


def _note(thread: str, body: str, conn: dict = ENGINE) -> dict:
    """어디에 쓸지 고르지 않은 저장 - 엔진의 도구가 `kind` 없이 부른다."""
    return chat_engine.memory_write(conn, {"threadId": thread, "body": body})["entry"]


def _search(thread: str, conn: dict = ENGINE) -> dict[str, dict]:
    return {e["body"]: e for e in chat_engine.memory_search(conn, {"threadId": thread, "query": "", "limit": 20})["entries"]}


# ── 채팅 엔진 ────────────────────────────────────────────────────────────
def test_a_chat_engine_thread_writes_its_projects_memory_as_an_owner_only_row_outside_any_workspace(threads):
    entry = _write("t-repo", "Release notes live in docs/releases.", "project")
    assert entry["kind"] == "project" and entry["context"] == PROJECT and entry["source"] == "engine:t-repo"
    row = _row(entry["id"])
    # P10 - 주인 본인(이 설치의 주인, 엔진 연결은 구역이 없다) · Workspace 없음 · 후보
    assert (row.scope, row.task_id, row.owner_id, row.workspace_id, row.status) == ("task", PROJECT, None, None, "inferred")
    seen = _search("t-repo2")
    assert seen["Release notes live in docs/releases."]["kind"] == "project"            # 같은 프로젝트의 다른 스레드
    assert "Release notes live in docs/releases." in _bodies(_run("r1", PROJECT))       # 같은 프로젝트의 run
    assert _search("t-other") == {} and _search("t-loose") == {}
    assert _bodies(_run("r2", PROJECT, owner=ALICE)) == set()                            # 다른 주인의 run 은 못 읽는다


def test_the_engine_names_only_the_project_its_thread_is_bound_to(threads):
    for thread, kind, more, status in (("t-loose", "project", {}, 403),                      # 프로젝트가 아닌 폴더
                                       ("t-repo", "project", {"context": OTHER_PROJECT}, 403),  # 묶이지 않은 프로젝트
                                       ("t-repo", "project", {"context": TEAM}, 400),        # 꼴이 다른 열쇠
                                       ("t-repo", "task", {"context": PROJECT}, 400),         # task 에는 context 가 없다
                                       ("t-repo", "workspace", {}, 403 if has("backend.memory.shared") else 501),   # 회사의 프로젝트가 아니다(D788). 그 기억이 없는 설치는 없다고 답한다
                                       ("client:dot", "project", {}, 400)):                   # 바깥 MCP 클라이언트의 스레드는 개인 범위만
        with pytest.raises(chat_engine.EngineError) as caught:
            _write(thread, "Claimed project note.", kind, **more)
        assert caught.value.status == status, (thread, kind, more)
    assert _bodies(Caller()) == set()
    # 기본 쓰기는 그대로다 - task 는 그 스레드의 열쇠, 엔트리의 kind 도 task 다
    plain = _write("t-repo", "Scratch note for this thread.", "task")
    assert plain["kind"] == "task" and "context" not in plain and _row(plain["id"]).task_id == "engine:t-repo"


def test_the_engine_never_reads_a_project_row_written_in_a_workspace_or_by_another_owner(threads):
    placed = default_store().write(_run("r1", PROJECT), WriteRequest(scope="task", body="Org-only rollout plan.", task_id=PROJECT))
    _place(placed["id"], WS)
    default_store().write(_run("r2", PROJECT, owner=ALICE), WriteRequest(scope="task", body="Alice's project note.", task_id=PROJECT))
    default_store().write(_run("r3", PROJECT), WriteRequest(scope="task", body="Owner's project note.", task_id=PROJECT))
    assert set(_search("t-repo")) == {"Owner's project note."}
    with pytest.raises(chat_engine.EngineError) as caught:
        chat_engine.memory_read(ENGINE, placed["id"], {"threadId": "t-repo"})
    assert caught.value.status == 403


def test_a_team_bound_to_the_engine_connection_is_shared_with_that_teams_runs(threads):
    bound = {**ENGINE, "allow": {"memory_contexts": [TEAM]}}
    entry = _write("t-loose", "The weekly digest goes out on Mondays.", "team", conn=bound)
    assert entry["kind"] == "team" and entry["context"] == TEAM and _row(entry["id"]).owner_id is None
    assert "The weekly digest goes out on Mondays." in _bodies(_run("r1", TEAM))
    assert _bodies(_run("r2", TEAM, owner=ALICE)) == set()
    with pytest.raises(chat_engine.EngineError) as caught:                     # 묶지 않은 엔진 연결은 팀에 쓰지 못한다
        _write("t-loose", "Unbound team note.", "team")
    assert caught.value.status == 403
    # 사람이 다른 프로젝트를 묶어 두었어도 고르지 않으면 스레드가 도는 프로젝트다(D770). 스레드의 프로젝트가 없고 묶인 것이 둘이면 고르게 한다
    one = {**ENGINE, "allow": {"memory_contexts": [OTHER_PROJECT]}}
    assert _write("t-repo", "Which project?", "project", conn=one)["context"] == PROJECT
    assert _write("t-repo", "Picked the other project.", "project", conn=one, context=OTHER_PROJECT)["context"] == OTHER_PROJECT
    two = {**ENGINE, "allow": {"memory_contexts": [PROJECT, OTHER_PROJECT]}}
    with pytest.raises(chat_engine.EngineError) as caught:
        _write("t-loose", "Which of the two?", "project", conn=two)
    assert caught.value.status == 400 and "pass context" in caught.value.message


def test_a_note_without_a_kind_stays_with_the_threads_project(threads):
    """일하다 남긴 사실은 그 프로젝트의 것이다(D770) - 주인의 개인 기억에 섞여 다른 일의 스레드로 가지 않는다."""
    entry = _note("t-repo", "The parser lives in src/parse.")
    assert (entry["kind"], entry["context"]) == ("project", PROJECT) and _row(entry["id"]).scope == "task"
    assert "The parser lives in src/parse." in _search("t-repo2")
    assert _search("t-other") == {} and _search("t-loose") == {}
    # 프로젝트가 아닌 폴더와 바깥 MCP 클라이언트의 스레드는 주인의 개인 기억이다
    for thread, body in (("t-loose", "Prefers answers in Korean."), ("client:dot", "Works from Seoul.")):
        assert _note(thread, body)["kind"] == "personal"
    assert {"Prefers answers in Korean.", "Works from Seoul."} <= set(_search("t-repo"))


def test_nothing_is_saved_when_a_company_folder_cannot_be_ruled_out(threads, monkeypatch):
    """엔진이 답하지 않아 스레드의 폴더를 모른다 - 회사에 배정된 프로젝트가 있는 설치에서는 개인 기억으로 넘기지 않고 저장을 거절한다(D770). 자리를 고른 저장도 그렇다(D788): 회사의 대화라면
    찍혀야 할 자리를 찍지 못한다."""
    assert _note("t-unknown", "No company project here.")["kind"] == "personal"
    monkeypatch.setattr(policy, "_org_places", lambda: {OTHER_KEY: WS})
    for save in (_note, lambda thread, body: _write(thread, body, "personal")):
        with pytest.raises(chat_engine.EngineError) as caught:
            save("t-unknown", "Acme's launch date is 3 May.")
        assert caught.value.status == 503 and "nothing was saved" in caught.value.message
    assert "Acme's launch date is 3 May." not in _bodies(Caller())
    assert _note("t-loose", "This folder is known to be mine.")["kind"] == "personal"


def test_what_a_chat_thread_finds_counts_as_used(threads):
    """찾아 쓴 기억은 쇠퇴하지 않는다(D770) - 목록으로 훑은 것은 쓰인 것이 아니다."""
    entry = _note("t-repo", "The parser lives in src/parse.")
    saved = _row(entry["id"]).last_used_at
    assert _search("t-repo2") and _row(entry["id"]).last_used_at == saved
    found = chat_engine.memory_search(ENGINE, {"threadId": "t-repo2", "query": "parser", "limit": 5})["entries"]
    assert [e["id"] for e in found] == [entry["id"]] and _row(entry["id"]).last_used_at > saved


# ── 바깥 MCP 연결 ────────────────────────────────────────────────────────
@pytest.fixture
def client(memdb, tmp_path, monkeypatch):
    shutil.copytree(REPO_ROOT / "registry", tmp_path / "registry")
    monkeypatch.setattr(storage, "root", lambda: tmp_path)
    monkeypatch.setattr(storage, "registry_dir", lambda: tmp_path / "registry")
    monkeypatch.setattr(storage, "structures_dir", lambda: tmp_path / "structures")
    monkeypatch.setattr(storage, "runs_dir", lambda: tmp_path / "runs")
    monkeypatch.setenv("NABLA_MOCK", "1")
    return TestClient(create_app())


def _connect(conn_id: str, *keys: str, write: bool = True) -> None:
    tasks.put_connection(conn_id, {"kind": "local", "service": "claude",
                                   "can": {"memory_read": True, "memory_write": write}, "allow": {"memory_contexts": list(keys)}})


def test_an_outside_mcp_connection_reads_and_writes_only_the_keys_a_person_bound(client):
    store = default_store()
    store.write(_run("r1", PROJECT), WriteRequest(scope="task", body="Owner's build uses pnpm.", task_id=PROJECT))
    store.write(_run("r2", PROJECT, owner=ALICE), WriteRequest(scope="task", body="Alice's build note.", task_id=PROJECT))
    placed = store.write(_run("r3", PROJECT), WriteRequest(scope="task", body="Org-only build secret path.", task_id=PROJECT))
    _place(placed["id"], WS)
    store.write(_run("r4", OTHER_PROJECT), WriteRequest(scope="task", body="Other project note.", task_id=OTHER_PROJECT))
    _connect("desk", PROJECT)
    seen = client.get("/api/memory/search", params={"connection": "desk", "scope": "task", "mode": "keyword"}).json()["results"]
    assert [r["body"] for r in seen] == ["Owner's build uses pnpm."]
    assert client.get(f"/api/memory/{placed['id']}", params={"connection": "desk"}).status_code == 403
    saved = client.post("/api/memory", json={"connection": "desk", "scope": "task", "task_id": PROJECT, "body": "CI runs on the self-hosted Windows runner."})
    assert saved.status_code == 200, saved.text
    row = _row(saved.json()["id"])
    assert (row.task_id, row.owner_id, row.workspace_id, row.status, row.connection) == (PROJECT, None, None, "inferred", "desk")
    assert "CI runs on the self-hosted Windows runner." in _bodies(_run("r5", PROJECT))
    refused = client.post("/api/memory", json={"connection": "desk", "scope": "task", "task_id": OTHER_PROJECT, "body": "Leak."})
    assert refused.status_code == 403 and "not bound" in refused.json()["detail"]
    # 바인딩을 빼면 다음 호출부터 닫힌다
    _connect("desk")
    assert client.get("/api/memory/search", params={"connection": "desk", "scope": "task"}).json()["results"] == []


def test_the_session_pack_tells_a_writing_connection_its_bound_keys(client):
    _connect("desk", PROJECT, TEAM)
    text = client.get("/api/memory/pack", params={"connection": "desk"}).json()["text"]
    assert f"task_id {PROJECT}" in text and f"task_id {TEAM}" in text
    _connect("reader", PROJECT, write=False)
    assert client.get("/api/memory/pack", params={"connection": "reader"}).json()["text"] is None


def test_a_hand_edited_tenant_connection_gets_no_bound_keys(client):
    store = default_store()
    store.write(_run("r1", PROJECT), WriteRequest(scope="task", body="Owner's project note.", task_id=PROJECT))
    tasks.put_connection("gw", {"kind": "personal", "service": "grok-bot", "tenant": "alice", "can": {"memory_read": True}})
    path = tasks.connection_path("gw")
    doc = tasks.get_connection("gw")
    doc["allow"]["memory_contexts"] = [PROJECT]
    from backend import atomic_io

    atomic_io.write_json(path, doc)
    assert client.get("/api/memory/search", params={"connection": "gw", "scope": "task"}).json()["results"] == []
    with pytest.raises(MemoryDenied):
        store.write(Caller(kind="agent", owner_id="tenant:alice", agent_id="gw", connection="gw", task_ids=frozenset()),
                    WriteRequest(scope="task", body="x", task_id=PROJECT))
