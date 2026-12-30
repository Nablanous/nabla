"""Workspace 의 방 읽기(D766, `backend/project_room.py`) — 진짜 앱의 라우트와 메모리 가짜 엔진 위에서 잰다.

시험하는 것: 한 번의 읽기에 보이는 세션이 다 선다(보관한 것 · 폴더 경로는 없다) · 같은 내용이면 `unchanged` 다 · 끝난 차례의 마지막 답이 뒤따르고 run 마다 한 번만
읽는다 · 쓰기와 엔진의 알림이 기다리는 읽기를 곧바로 깨운다 · 보는 사람이 없으면 엔진에 묻지 않는다 · 몇 창이 보든 엔진 읽기는 하나다 · 엔진이 꺼져도
마지막 줄이 남는다 · 계정 세션은 이 길을 못 쓴다.
"""
from __future__ import annotations

import asyncio
import subprocess
import time
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from backend import chat_engine, engine_threads, project_room, project_sessions, projects
from backend.main import create_app
from conftest import TEST_API_TOKEN

from _chat_engine_world import custom, saved_team
from _engine_fake import engine_world
from _git_template import copy_repo

pytestmark = pytest.mark.no_api_auth

LOCAL = {"base_url": "http://127.0.0.1:8100", "client": ("127.0.0.1", 50000)}
TOKEN = {"Authorization": "Bearer " + TEST_API_TOKEN}


@pytest.fixture
def world(tmp_path, monkeypatch):
    git_config = tmp_path / "gitconfig"
    git_config.write_text("", encoding="utf-8")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(git_config))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    for cache in (project_sessions._count_cache, project_sessions._read_cache, project_sessions._threads_cache):
        cache.clear()
    monkeypatch.setattr(project_room, "BUSY", 0.05)
    monkeypatch.setattr(project_room, "IDLE", 0.2)
    monkeypatch.setattr(project_room, "FRESH", 0.0)
    return engine_world(tmp_path, monkeypatch)


@pytest.fixture
def project(tmp_path, world):
    return projects.add_project(copy_repo(tmp_path / "web-app", branch="main", message="Initial",
                                          author=("Room test", "room@example.test"), allow_empty=True))


@pytest.fixture
def client(world):
    return TestClient(create_app(), **LOCAL)


def folder(project) -> str:
    return project["clones"][0]["path"]


def finished(fake, project, text: str, title: str = "Fix the login redirect") -> str:
    thread = fake.web_thread(folder(project), title, running=True)
    fake.finish(thread, text)
    return thread


async def settled(project, **kw) -> dict:
    """마지막 답까지 다 읽은 방."""
    await project_room.read(project, **kw)
    room = project_room._room(project)
    if room.reader:
        await room.reader
    return room.answer("")


# ── 라우트 ───────────────────────────────────────────────────────────────────
def test_one_read_holds_every_open_session_without_paths_or_archived_ones(client, world, project):
    _, fake = world
    running = fake.web_thread(folder(project), "Add tests", running=True)
    fake.web_thread(folder(project), "Old work", archived=True)
    side = fake.web_thread(folder(project) + "/.worktrees/login", "In a worktree")
    url = f"/api/projects/{project['project_id']}/room"
    doc = client.get(url, headers=TOKEN).json()
    assert doc["engine"] == {"state": "ok", "message": None, "truncated": False}
    by_id = {row["threadId"]: row for row in doc["sessions"]}
    assert set(by_id) == {running, side}
    assert by_id[running]["title"] == "Add tests" and by_id[running]["agentName"] and by_id[running]["worktree"] is None
    assert by_id[side]["worktree"] == "login"
    assert folder(project).replace("\\", "/") not in str(doc).replace("\\\\", "/").replace("\\", "/")
    assert client.get(url, headers=TOKEN, params={"after": doc["cursor"]}).json() == {"cursor": doc["cursor"], "unchanged": True}


def test_the_room_names_the_team_and_gives_its_id(client, world, project):
    _, fake = world
    custom("reader", name="Review Lead")
    team = fake.web_thread(folder(project), "Look for new models", agent_id=saved_team("repo_care", "Repository care", lead="reader"))
    claude = fake.web_thread(folder(project), "Fix the login redirect")
    doc = client.get(f"/api/projects/{project['project_id']}/room", headers=TOKEN).json()
    assert next(row for row in doc["sessions"] if row["threadId"] == team)["lead"] == {"id": "reader", "name": "Review Lead"}
    assert {row["threadId"]: (row["agentName"], row["teamId"]) for row in doc["sessions"]} == {team: ("Repository care", "repo_care"), claude: ("Claude", None)}


def test_unknown_or_broken_leads_do_not_replace_a_team(world, monkeypatch):
    from backend import chat_engine_leads

    def team(key, nodes):
        return {"meta": {"id": key}, "graph": {"nodes": nodes, "edges": []}}

    node = {"id": "one", "kind": "agent", "agent_ref": "missing"}
    teams = [team("empty", []), team("unknown", [node]), team("broken", [node, node])]
    monkeypatch.setattr(chat_engine_leads, "_saved_teams", lambda: teams)
    assert chat_engine_leads.team_leads({"empty", "unknown", "broken", "deleted"}) == {}


def test_without_chat_set_up_the_room_says_off_and_asks_nothing(client, world, project, monkeypatch):
    _, fake = world
    monkeypatch.setattr(engine_threads, "configured", lambda: False)
    doc = client.get(f"/api/projects/{project['project_id']}/room", headers=TOKEN).json()
    assert doc["engine"]["state"] == "off" and doc["sessions"] == [] and not fake.folder_reads


def test_only_the_owner_reads_the_room(client, project):
    url = f"/api/projects/{project['project_id']}/room"
    assert client.get(url).status_code == 401
    assert client.get("/api/projects/nope/room", headers=TOKEN).status_code == 404
    assert client.get(url, headers=TOKEN, params={"wait_ms": 60_000}).status_code == 422


# ── 마지막 답 ─────────────────────────────────────────────────────────────────
def test_the_last_reply_follows_and_is_read_once_per_run(world, project, monkeypatch):
    _, fake = world
    thread = finished(fake, project, "Found it: the callback drops the query. " + "x" * 700)
    peeks = []
    real = engine_threads.peek
    monkeypatch.setattr(engine_threads, "peek", lambda tid, **kw: (peeks.append(tid), real(tid, **kw))[1])

    async def scene():
        first = await project_room.read(project)
        assert first["sessions"][0]["reply"] is None              # 껍데기가 먼저 선다
        doc = await settled(project)
        reply = doc["sessions"][0]["reply"]
        assert reply["text"].startswith("Found it: the callback drops the query.") and len(reply["text"]) == project_room.REPLY_MAX + 1
        assert reply["at"]
        await settled(project)
        await settled(project)
        assert peeks == [thread]

    asyncio.run(scene())


@pytest.mark.parametrize("warm", [True, False])
def test_running_turn_keeps_the_last_reply_until_the_next_answer(world, project, monkeypatch, warm):
    _, fake = world
    thread = finished(fake, project, "First.")
    peeks = []
    real = engine_threads.peek
    monkeypatch.setattr(engine_threads, "peek", lambda tid, *, runs: (peeks.append(runs), real(tid, runs=runs))[1])

    async def scene():
        if warm:
            await settled(project)
        await asyncio.to_thread(project_sessions.message, project, thread, text="Next", request_key="m2")
        for _ in range(3):
            row = (await settled(project))["sessions"][0]
            assert row["status"] in engine_threads.RUNNING
            assert row["reply"] and row["reply"]["text"] == "First."
        assert peeks == ([1] if warm else [2])
        fake.finish(thread, "Second.")
        assert (await project_room.read(project))["sessions"][0]["reply"]["text"] == "First."
        assert (await settled(project))["sessions"][0]["reply"]["text"] == "Second."
        assert peeks == ([1, 1] if warm else [2, 1])

    asyncio.run(scene())


def test_first_turn_without_a_reply_is_read_only_once(world, project, monkeypatch):
    _, fake = world
    fake.web_thread(folder(project), running=True)
    peeks = []
    monkeypatch.setattr(engine_threads, "peek", lambda tid, *, runs: (peeks.append(runs), {"runs": []})[1])

    async def scene():
        for _ in range(3):
            assert (await settled(project))["sessions"][0]["reply"] is None
        assert peeks == [2]

    asyncio.run(scene())


def test_a_reply_that_could_not_be_read_is_asked_again_but_a_missing_thread_is_not(world, project, monkeypatch):
    _, fake = world
    finished(fake, project, "Done.")
    failures = [chat_engine.EngineError(503, "engine_unreachable", "down"), chat_engine.EngineError(404, "thread_not_found", "gone")]
    asked = []

    def peek(tid, **kw):
        asked.append(tid)
        raise failures[min(len(asked), len(failures)) - 1]

    monkeypatch.setattr(engine_threads, "peek", peek)

    async def scene():
        for _ in range(4):
            await settled(project)

    asyncio.run(scene())
    assert len(asked) == 2


# ── 기다리기 ──────────────────────────────────────────────────────────────────
def test_a_waiting_read_answers_as_soon_as_something_is_written(world, project, monkeypatch):
    _, fake = world
    monkeypatch.setattr(project_room, "IDLE", 60.0)                # 감시의 간격으로는 오지 않는다 - 쓰기가 깨운다
    thread = finished(fake, project, "Done.")

    async def scene():
        cursor = (await settled(project))["cursor"]
        waiting = asyncio.create_task(project_room.read(project, after=cursor, wait_ms=20_000))
        await asyncio.sleep(0.05)
        assert not waiting.done()
        started = time.monotonic()
        await asyncio.to_thread(project_sessions.message, project, thread, text="Also update the docs.", request_key="m1")
        doc = await asyncio.wait_for(waiting, 5)
        assert time.monotonic() - started < 3
        assert doc["sessions"][0]["status"] in engine_threads.RUNNING

    asyncio.run(scene())


@pytest.mark.parametrize("told", ["admitted", "ended"])
def test_a_turn_that_starts_or_ends_in_chat_wakes_the_room(world, project, monkeypatch, told):
    _, fake = world
    monkeypatch.setattr(project_room, "BUSY", 60.0)
    monkeypatch.setattr(project_room, "IDLE", 60.0)                # 감시의 간격으로는 오지 않는다 - 엔진의 알림이 깨운다

    async def scene():
        cursor = (await settled(project))["cursor"]
        waiting = asyncio.create_task(project_room.read(project, after=cursor, wait_ms=20_000))
        await asyncio.sleep(0.05)
        assert not waiting.done()
        thread = fake.web_thread(folder(project), "Opened in Chat", running=told == "admitted")
        await asyncio.to_thread(engine_threads.note_admitted_turn, thread) if told == "admitted" else await asyncio.to_thread(engine_threads.turn_moved)
        doc = await asyncio.wait_for(waiting, 5)
        assert [row["title"] for row in doc["sessions"]] == ["Opened in Chat"]

    asyncio.run(scene())


def test_the_watch_sees_work_done_in_chat_and_stops_when_nobody_looks(world, project):
    _, fake = world

    async def scene():
        cursor = (await settled(project))["cursor"]
        waiting = [asyncio.create_task(project_room.read(project, after=cursor, wait_ms=10_000)) for _ in range(5)]
        await asyncio.sleep(0.1)
        fake.web_thread(folder(project), "Opened in Chat")
        docs = await asyncio.wait_for(asyncio.gather(*waiting), 5)
        assert all(doc["sessions"][0]["title"] == "Opened in Chat" for doc in docs)
        await asyncio.sleep(0.3)
        reads = len(fake.folder_reads)
        await asyncio.sleep(0.6)
        assert len(fake.folder_reads) == reads                     # 아무도 기다리지 않는다

        idle = [asyncio.create_task(project_room.read(project, after=docs[0]["cursor"], wait_ms=1_000)) for _ in range(5)]
        answers = await asyncio.gather(*idle)
        assert all(answer.get("unchanged") for answer in answers)
        assert len(fake.folder_reads) - reads <= 7                 # 다섯 창이 봐도 간격마다 한 번(1초 / 0.2초)이다

    asyncio.run(scene())


def test_a_reader_who_left_is_let_go(world, project):
    async def scene():
        cursor = (await settled(project))["cursor"]
        left = []

        async def gone() -> bool:
            left.append(1)
            return True

        started = time.monotonic()
        await project_room.read(project, after=cursor, wait_ms=20_000, gone=gone)
        assert left and time.monotonic() - started < 5

    asyncio.run(scene())


def test_the_rows_stay_while_the_engine_restarts(world, project):
    _, fake = world
    finished(fake, project, "Done.")

    async def scene():
        before = await settled(project)
        fake.down = True
        after = await settled(project)
        assert after["engine"]["state"] == "unreachable" and after["engine"]["message"]
        assert after["sessions"] == before["sessions"]
        fake.down = False
        assert await settled(project) == before                    # 같은 내용이면 지문도 같다

    asyncio.run(scene())


def test_rooms_nobody_watches_are_forgotten(world, project, monkeypatch):
    monkeypatch.setattr(project_room, "ROOMS_MAX", 2)

    async def scene():
        for n in range(4):
            project_room._room({**project, "project_id": f"p{n}"})
        assert list(project_room._rooms[asyncio.get_running_loop()]) == ["p2", "p3"]

    asyncio.run(scene())
