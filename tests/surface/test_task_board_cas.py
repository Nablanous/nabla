"""보드 쓰기의 CAS(D609, 패키지 2 첫 조각) - 승인 · 거절 · 후속은 선택 칸 `base_revision`(그 사람이 본 보드 줄의 `revision`)을 싣고, 서버는 그 Task 의
잠금 안에서 주인 판의 지금 줄을 다시 재어 다르면 409 와 지금 `revision` 을 돌려준다. 칸이 없으면 오늘과 같다. 멈춤은 받지 않는다(가정 - 도는 일의 줄은 계속
바뀐다). 앱 전체 대신 `tasks_api.make_router` 만 얹은 작은 앱이다(보드 라우트와 같은 서비스 · 같은 잠금). 모델 호출 0."""
from __future__ import annotations

import asyncio
import json
import time
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from backend import storage, task_board, tasks, tasks_api
from backend.api_auth import require_human

REQUEST = "req-0001"
TASK = tasks.task_id_for("grok-bot", REQUEST)        # 멱등 키(연결 + request_id)에서 나온 진짜 id
STALE = "This task changed since you opened it. Reload it and try again."


@pytest.fixture
def root(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "root", lambda: tmp_path)
    monkeypatch.setattr(storage, "runs_dir", lambda: tmp_path / "runs")
    monkeypatch.setattr(storage, "structures_dir", lambda: tmp_path / "structures")
    monkeypatch.setattr(storage, "registry_dir", lambda: tmp_path / "registry")
    (tmp_path / "structures").mkdir()
    (tmp_path / "registry" / "roster").mkdir(parents=True)
    (tmp_path / "registry" / "roster" / "codex.json").write_text(json.dumps({"id": "codex", "name": "Codex"}), encoding="utf-8")
    task_board._view_cache.clear()
    task_board._name_cache.clear()
    return tmp_path


@pytest.fixture
def app(root):
    manager = SimpleNamespace(handles={}, approvals=None, launchers=None)
    application = FastAPI()
    application.include_router(tasks_api.make_router(manager), prefix="/api")
    application.state.manager = manager
    # 승인 문의 사람 확인은 이 시험의 대상이 아니다(그 문은 `test_approval_human.py` 가 잰다) - 세션의 증거로 둔다
    application.dependency_overrides[require_human] = lambda: {"by": "session", "proof": "session", "session": "", "at": time.time()}
    return application


def _task(root, task_id=TASK, *, status="requested", **fields):
    folder = root / "inbox" / "tasks"
    folder.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    doc = {"schema": 1, "id": task_id, "connection": "grok-bot", "service": "grok", "request_id": REQUEST if task_id == TASK else task_id[-8:], "assignee": {"agent_id": "codex"},
           "brief": {"task": "Fix the login race", "context": "", "completion_criteria": []}, "workspace_ref": None, "workspace": None,
           "permission": "plan", "origin": None, "source": {"kind": "chat"}, "parent_task": None,
           "approval": {"state": "pending", "by": None, "at": None, "comment": None, "fingerprint": None},
           "runs": [], "status": status, "result": {"summary": "", "run_status": status}, "created_at": stamp, "updated_at": stamp, **fields}
    (folder / f"{task_id}.json").write_text(json.dumps(doc), encoding="utf-8")


def _stored(root, task_id=TASK):
    return json.loads((root / "inbox" / "tasks" / f"{task_id}.json").read_text(encoding="utf-8"))


def _client(app):
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://t")


async def _revision(api, ref=TASK):
    res = await api.get(f"/api/task-board/{ref}")
    assert res.status_code == 200, res.text
    return res.json()["revision"]


async def test_a_reject_on_the_row_you_saw_goes_through_and_a_stale_one_is_409_with_the_current_revision(app, root):
    _task(root)
    async with _client(app) as api:
        seen = await _revision(api)
        stale = "0" * 16 if seen != "0" * 16 else "1" * 16
        res = await api.post(f"/api/tasks/{TASK}/reject", json={"base_revision": stale, "comment": "no"})
        assert res.status_code == 409 and res.json() == {"detail": STALE, "revision": seen}
        assert _stored(root)["status"] == "requested"                          # 아무것도 쓰지 않았다
        res = await api.post(f"/api/tasks/{TASK}/reject", json={"base_revision": seen, "comment": "no"})
        assert res.status_code == 200, res.text
        assert _stored(root)["status"] == "rejected" and _stored(root)["approval"]["comment"] == "no"


async def test_without_a_base_revision_the_writes_are_what_they_were(app, root):
    _task(root)
    async with _client(app) as api:
        res = await api.post(f"/api/tasks/{TASK}/reject", json={})
    assert res.status_code == 200, res.text
    assert _stored(root)["status"] == "rejected"


@pytest.mark.parametrize("value", ["", "ABCDEF0123456789", "abc", 42, None, "0" * 17])
async def test_a_malformed_base_revision_is_400_and_nothing_is_written(app, root, value):
    _task(root)
    async with _client(app) as api:
        res = await api.post(f"/api/tasks/{TASK}/reject", json={"base_revision": value})
    assert res.status_code == 400 and res.json()["detail"] == "base_revision must be the revision you read from the task board"
    assert _stored(root)["status"] == "requested"


async def test_two_people_deciding_on_the_same_row_cannot_both_win(app, root):
    """같은 줄을 본 두 거절이 겹친다 - Task 의 잠금 안에서 재므로 하나만 지나고 다른 하나는 바뀐 줄에 걸린다."""
    _task(root)
    async with _client(app) as api:
        seen = await _revision(api)
        first, second = await asyncio.gather(*(api.post(f"/api/tasks/{TASK}/reject", json={"base_revision": seen, "comment": who})
                                               for who in ("ana", "ben")))
    assert sorted([first.status_code, second.status_code]) == [200, 409]
    loser = first if first.status_code == 409 else second
    assert loser.json()["revision"] != seen


async def test_a_stale_approve_stops_before_anything_starts(app, root):
    _task(root)
    async with _client(app) as api:
        seen = await _revision(api)
        res = await api.post(f"/api/tasks/{TASK}/approve", json={"base_revision": "f" * 16 if seen != "f" * 16 else "e" * 16})
    assert res.status_code == 409 and res.json()["revision"] == seen
    stored = _stored(root)
    assert stored["status"] == "requested" and stored["approval"]["state"] == "pending" and stored["runs"] == []


@pytest.mark.parametrize("same_id", [False, True])
async def test_a_stale_follow_up_makes_no_child_and_never_hangs(app, root, same_id):
    """후속의 멱등 키가 부모 자신이어도(같은 연결 · 같은 request_id) 잠금이 겹쳐 멈추지 않는다 - 그 길은 잠금 없이 잰다."""
    _task(root, status="completed", approval={"state": "approved", "by": "human", "at": None, "comment": None, "fingerprint": None})
    request_id = REQUEST if same_id else "follow-1"
    assert (tasks.task_id_for("grok-bot", request_id) == TASK) is same_id
    async with _client(app) as api:
        seen = await _revision(api)
        res = await asyncio.wait_for(api.post(f"/api/tasks/{TASK}/follow-up", json={
            "connection": "grok-bot", "request_id": request_id, "message": "And the logout race",
            "base_revision": "0" * 16 if seen != "0" * 16 else "1" * 16}), timeout=10)
    assert res.status_code == 409 and res.json()["revision"] == seen
    assert sorted(p.name for p in (root / "inbox" / "tasks").glob("task_*.json")) == [f"{TASK}.json"]


async def test_stop_takes_no_revision_and_still_stops(app, root):
    """멈춤은 CAS 밖이다(D609 의 가정) - 도는 일의 줄은 단계 · 진행으로 계속 바뀐다. 본문에 무엇이 와도 오늘처럼 철회 · 정지한다."""
    _task(root)
    async with _client(app) as api:
        res = await api.post(f"/api/tasks/{TASK}/stop", json={"base_revision": "0" * 16})
    assert res.status_code == 200, res.text
    assert _stored(root)["status"] == "withdrawn"


async def test_a_task_that_left_the_board_answers_409_with_a_null_revision(app, root, monkeypatch):
    _task(root)

    async def gone(self, ref):
        return None

    monkeypatch.setattr(task_board.Board, "revision", gone)
    async with _client(app) as api:
        res = await api.post(f"/api/tasks/{TASK}/reject", json={"base_revision": "0" * 16})
    assert res.status_code == 409 and res.json() == {"detail": STALE, "revision": None}
    assert _stored(root)["status"] == "requested"


async def test_reading_the_revision_writes_nothing_even_when_a_wait_has_expired(app, root):
    """CAS 의 읽기는 쓰기가 없다(Codex D609 1차 3) - 기한이 지난 시작 승인도 낡은 기준의 409 앞에서 닫히지(`withdrawn`) 않는다. 닫기는 사람의 다음 읽기가 한다."""
    _task(root, start_approval=True, expires_at="2020-01-01T00:00:00Z")
    before = (root / "inbox" / "tasks" / f"{TASK}.json").read_bytes()
    async with _client(app) as api:
        res = await api.post(f"/api/tasks/{TASK}/reject", json={"base_revision": "0" * 16})
    assert res.status_code == 409
    assert (root / "inbox" / "tasks" / f"{TASK}.json").read_bytes() == before


async def test_writes_on_two_tasks_of_one_row_take_turns(app, root, monkeypatch):
    """부모와 후속은 한 줄(사슬)이다 - 두 Task 에 온 CAS 쓰기가 같은 판을 보고 둘 다 지나지 못한다(Codex D609 1차 2). 줄의 revision 과 후속 만들기는 가짜다."""
    state = {"revision": "a" * 16, "made": 0}

    async def revision(self, ref):
        return state["revision"]

    async def follow_up(self, task_id, body, *, check=None):
        if check is not None:
            await check()
        await asyncio.sleep(0.05)                                     # 검사와 만들기 사이 - 다른 쓰기가 끼면 둘 다 지난다
        state["made"] += 1
        state["revision"] = "b" * 16                                  # 자식이 생겨 줄이 바뀐다
        return {"id": "task_" + "c" * 32}

    monkeypatch.setattr(task_board.Board, "revision", revision)
    monkeypatch.setattr(tasks.TaskService, "follow_up", follow_up)
    body = {"connection": "grok-bot", "request_id": "next-1", "message": "More", "base_revision": "a" * 16}
    async with _client(app) as api:
        first, second = await asyncio.gather(api.post(f"/api/tasks/{TASK}/follow-up", json=body),
                                             api.post(f"/api/tasks/task_{'d' * 32}/follow-up", json={**body, "request_id": "next-2"}))
    assert sorted([first.status_code, second.status_code]) == [200, 409]
    assert state["made"] == 1


async def test_crossing_follow_ups_never_wait_on_each_other(app, root):
    """두 끝난 Task 의 후속이 서로의 request_id 를 쓴다 - 후속이 부모의 잠금을 쥐면 서로를 기다렸다(Codex D609 1차 1). 결과가 무엇이든 끝나야 한다."""
    tasks.put_connection("grok-bot", {"kind": "local", "service": "grok", "transport": "stdio",
                                      "allow": {"agents": ["codex"], "teams": [], "workspace_roots": [], "max_permission": "plan"},
                                      "auto_accept": []})
    done = {"state": "approved", "by": "human", "at": None, "comment": None, "fingerprint": None}
    other = tasks.task_id_for("grok-bot", "req-0002")
    _task(root, status="completed", approval=done)
    _task(root, other, status="completed", approval=done, request_id="req-0002")
    async with _client(app) as api:
        seen = {ref: await _revision(api, ref) for ref in (TASK, other)}
        calls = [api.post(f"/api/tasks/{TASK}/follow-up", json={"connection": "grok-bot", "request_id": "req-0002", "message": "A",
                                                                 "base_revision": seen[TASK]}),
                 api.post(f"/api/tasks/{other}/follow-up", json={"connection": "grok-bot", "request_id": REQUEST, "message": "B",
                                                                  "base_revision": seen[other]})]
        results = await asyncio.wait_for(asyncio.gather(*calls), timeout=20)
    assert all(r.status_code < 500 for r in results), [r.text for r in results]


class _Queue:
    """승인 대기열 대역 - `pending()` 은 기한 지난 요청을 닫으며 쓰는 읽기, `pending_view()` 는 쓰기 없는 읽기다(D609)."""

    def __init__(self):
        self.calls = {"pending": 0, "pending_view": 0}

    def pending(self):
        self.calls["pending"] += 1
        return []

    def pending_view(self):
        self.calls["pending_view"] += 1
        return []


async def test_the_cas_read_skips_every_reader_that_writes(app, root, monkeypatch):
    """하트비트 읽기(죽은 CLI run 복구)와 승인 대기열의 `pending()`(만료 닫기)은 쓰는 읽기라 CAS 의 재기에서 부르지 않는다(Codex D609 2차 1)."""
    _task(root)
    queue = _Queue()
    app.state.manager.approvals = queue
    beats = []
    monkeypatch.setattr(task_board, "_heartbeat_views", lambda seen: beats.append(seen) or {})
    async with _client(app) as api:
        res = await api.post(f"/api/tasks/{TASK}/reject", json={"base_revision": "0" * 16})
    assert res.status_code == 409
    assert beats == [] and queue.calls == {"pending": 0, "pending_view": 1}


def test_closing_a_wait_returns_what_was_stored_last(root, monkeypatch):
    """비용 승인을 닫는 길이 Task 를 한 번 더 저장하면 닫기의 답도 그 마지막 판이다 - 보드의 GET 과 CAS 가 같은 `updated_at` 을 본다(Codex D609 2차 2)."""
    _task(root, start_approval=True, expires_at="2020-01-01T00:00:00Z")

    def mirror(task, state, reason):
        doc = _stored(root)
        doc["updated_at"] = "2099-01-01T00:00:00Z"
        (root / "inbox" / "tasks" / f"{TASK}.json").write_text(json.dumps(doc), encoding="utf-8")

    monkeypatch.setattr(tasks, "_close_cost", mirror)
    closed = tasks._close_waiting(TASK, tasks.REASON_EXPIRED, "task_expired")
    assert closed["status"] == "withdrawn" and closed["updated_at"] == "2099-01-01T00:00:00Z" == _stored(root)["updated_at"]


async def test_the_list_the_detail_and_the_write_agree_on_the_revision(app, root):
    """목록의 줄 · 상세 · CAS 가 같은 값을 잰다 - 목록에서 읽은 값으로 쓰면 지난다."""
    _task(root)
    async with _client(app) as api:
        listed = (await api.get("/api/task-board")).json()
        row = next(item for item in listed["items"] if item["ref"] == TASK)
        assert row["revision"] == await _revision(api)
        res = await api.post(f"/api/tasks/{TASK}/reject", json={"base_revision": row["revision"]})
    assert res.status_code == 200, res.text


async def test_a_refused_write_leaves_the_data_root_exactly_as_it_was(app, root, monkeypatch):
    """CAS 의 읽기는 DB 색인을 지나는 run 읽기(`storage.get_run` - 첫 바인딩을 쓸 수 있다)와 대화 목록(폴더를 만든다)을 부르지 않는다(Codex D609 3차).
    거절된 쓰기 뒤의 데이터 뿌리는 파일 하나 · 폴더 하나 다르지 않다."""
    _task(root, status="running", runs=["r_live"])
    folder = root / "runs" / "2026-11-09" / "run_r_live"
    folder.mkdir(parents=True)
    (folder / "run.json").write_text(json.dumps({"run_id": "r_live", "status": "completed", "timestamp": "2026-11-09T01:00:00"}), encoding="utf-8")
    called = []
    monkeypatch.setattr(storage, "get_run", lambda *a, **k: called.append("get_run"))
    monkeypatch.setattr(task_board.sessions, "list_summaries", lambda: called.append("chats") or [])

    def tree():
        return sorted((str(p.relative_to(root)), p.is_dir() or p.read_bytes()) for p in root.rglob("*"))

    before = tree()
    async with _client(app) as api:
        res = await api.post(f"/api/tasks/{TASK}/reject", json={"base_revision": "0" * 16})
    assert res.status_code == 409
    assert called == [] and tree() == before


async def test_the_human_detail_carries_the_row_revision_and_a_card_can_send_it_back(app, root):
    """D609 A안 - Inbox 카드가 결정에 쓰는 상세(`GET /api/tasks/{id}`, 연결 거름 없음)는 보드 줄의 revision 을 `board.revision` 으로 싣는다. 보드의 상세와
    같은 값이고, 그대로 돌려보내면 지난다. 연결 범위의 상세(MCP 다리 - `connection` 을 늘 보낸다)와 목록에는 싣지 않는다(목록은 3초마다 읽혀 비싸다)."""
    _task(root)
    async with _client(app) as api:
        detail = (await api.get(f"/api/tasks/{TASK}")).json()
        assert detail["board"]["revision"] == await _revision(api)
        scoped = (await api.get(f"/api/tasks/{TASK}", params={"connection": "grok-bot"})).json()
        assert "revision" not in scoped["board"]
        listed = (await api.get("/api/tasks")).json()["tasks"]
        assert listed and all("revision" not in row["board"] for row in listed)
        res = await api.post(f"/api/tasks/{TASK}/reject", json={"base_revision": detail["board"]["revision"]})
    assert res.status_code == 200, res.text


@pytest.mark.parametrize("reads, settled, builds", [
    (["a" * 16, "a" * 16], "a" * 16, 1),                                           # 바뀐 것이 없다 - 한 번
    (["a" * 16, "b" * 16, "b" * 16, "b" * 16], "b" * 16, 2),                         # 첫 만들기 사이에 바뀌었다 - 다시 만들어 가라앉은 값
    (["a" * 16, "b" * 16, "c" * 16, "d" * 16, "e" * 16, "f" * 16], None, 3),        # 세 번 내내 흔들린다 - null
    ([None, None, None, None, None, None], None, 3),                               # 줄이 없다 - null
])
async def test_the_detail_and_its_revision_come_from_one_settled_read(reads, settled, builds):
    """상세의 본문과 revision 은 한 판이어야 한다(Codex D609 A 1차 1) - 만들기 앞뒤로 잰 revision 이 같을 때만 싣고, 다르면 다시 만든다."""
    queue = list(reads)
    made = []

    async def build():
        made.append(len(made))
        return {"build": len(made)}

    async def revision():
        return queue.pop(0)

    out, value = await tasks_api.settled_detail(build, revision)
    assert value == settled and len(made) == builds and out == {"build": builds}


async def test_concurrent_approve_and_reject_cannot_both_win(app, root, monkeypatch):
    """같은 보드 줄의 revision 으로 승인 · 거절이 동시에 오면 하나만 이기고 나머지는 409 와 갱신된 revision 을 받는다."""
    _task(root)
    started = []

    async def fake_approve(self, task_id, body=None, *, proof=None, check=None):
        if check is not None:
            await check()
        await asyncio.sleep(0.02)
        doc = _stored(root, task_id)
        doc["status"] = "running"
        comment = body.get("comment") if isinstance(body, dict) else None
        doc["approval"] = {"state": "approved", "by": "session", "at": "2026-12-06T00:00:00Z", "comment": comment, "fingerprint": None}
        doc["updated_at"] = "2026-12-06T00:00:01Z"
        (root / "inbox" / "tasks" / f"{task_id}.json").write_text(json.dumps(doc), encoding="utf-8")
        started.append(task_id)
        return doc

    monkeypatch.setattr(tasks.TaskService, "approve", fake_approve)
    async with _client(app) as api:
        seen = await _revision(api)
        approve_res, reject_res = await asyncio.gather(
            api.post(f"/api/tasks/{TASK}/approve", json={"base_revision": seen}),
            api.post(f"/api/tasks/{TASK}/reject", json={"base_revision": seen, "comment": "nope"}),
        )
    assert sorted([approve_res.status_code, reject_res.status_code]) == [200, 409]
    loser = approve_res if approve_res.status_code == 409 else reject_res
    assert loser.json()["detail"] == STALE and loser.json()["revision"] != seen


async def test_stale_hand_off_and_retry_return_409_without_mutating_task(app, root):
    """인계(`POST /task-board/{ref}/assignee`)와 재시도(`POST /task-board/{ref}/retry`)도 낡은 base_revision 이면 409 와 지금 revision 을 돌려주고 아무것도 쓰지 않는다."""
    _task(root, status="failed", approval={"state": "approved", "by": "session", "at": None, "comment": None, "fingerprint": None})
    before = (root / "inbox" / "tasks" / f"{TASK}.json").read_bytes()
    async with _client(app) as api:
        seen = await _revision(api)
        stale = "0" * 16 if seen != "0" * 16 else "1" * 16
        handoff = await api.post(
            f"/api/task-board/{TASK}/assignee",
            json={"assignee": {"kind": "agent", "id": "codex"}, "base_revision": stale},
        )
        assert handoff.status_code == 409 and handoff.json() == {"detail": STALE, "revision": seen}
        retry = await api.post(f"/api/task-board/{TASK}/retry", json={"base_revision": stale})
        assert retry.status_code == 409 and retry.json() == {"detail": STALE, "revision": seen}
    assert (root / "inbox" / "tasks" / f"{TASK}.json").read_bytes() == before
