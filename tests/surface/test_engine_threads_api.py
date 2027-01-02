"""Nabla 가 만든 엔진 스레드의 주인 라우트(D651 3단계 - 설계 §5.1 · §4.8) — 진짜 앱(`create_app()`)의 미들웨어 · 능력표 · 처리기를 지난다.

엔진 서버 자리에는 메모리 가짜(`tests/_engine_fake.py`, httpx `MockTransport`)가 있다 - 실제 엔진 · 모델 · CLI · 소켓은 하나도 뜨지 않는다. 감시자(`app.state.engine_watch`)는
수명 없이 `poll_once` 로 한 박자씩 돌린다.

`no_api_auth` 마커: 자동 Bearer 주입을 끈다 - 토큰 · 세션 · 열쇠를 요청마다 명시한다.
"""
from __future__ import annotations

import json

import pytest
from starlette.testclient import TestClient

from starlette.requests import Request

from backend import (approval_policy, atomic_io, audit, chat_engine, chat_engine_api, cli, cli_api, connection_keys, engine_threads, engine_threads_api,
                     ingress, roster, route_capabilities, tasks)
from backend.automations import store
from backend.chat_engine_cli import render_threads
from backend.main import create_app
from conftest import TEST_API_TOKEN

from _agent_specs import base_doc
from _chat_engine_world import account, custom
from _engine_fake import QUESTION, delegated_task, engine_runner, engine_world, nabla_door, task_connection

pytestmark = pytest.mark.no_api_auth

LOCAL = {"base_url": "http://127.0.0.1:8100", "client": ("127.0.0.1", 50000)}
TOKEN = {"Authorization": "Bearer " + TEST_API_TOKEN}


@pytest.fixture
def world(tmp_path, monkeypatch):
    return engine_world(tmp_path, monkeypatch)


@pytest.fixture
def client(world):
    return TestClient(create_app(), **LOCAL)


def session(client) -> dict:
    """브라우저 세션 자격 - 진짜 로그인(`AuthStore.login`)으로 만든 쿠키만 싣는다. 토큰 머리는 없다."""
    store = client.app.state.api_auth
    status, raw = store.login(TEST_API_TOKEN, "pytest human")
    assert status == 200 and raw
    return {"Cookie": f"{store.cookie_name}={raw}"}


def policy(mode: str) -> None:
    atomic_io.write_json(approval_policy.path(), {**approval_policy.DEFAULT, "mode": mode})


def audit_rows(root, kind: str) -> list[dict]:
    audit.flush()
    out = []
    for path in sorted((root / "audit").glob("*.jsonl")):
        out += [row for row in map(json.loads, path.read_text(encoding="utf-8").splitlines()) if row.get("kind") == kind]
    return out


def start_tui(client, headers=TOKEN, **body):
    return client.post("/api/engine/threads", headers=headers,
                       json={"agent": "claude", "workspace": {"scratch": True}, "text": "Fix the login redirect", **body})


def start_task(root, agent: str = "claude"):
    """연결이 맡긴 Task 의 스레드 - Task 줄기(B1)가 시작 승인 길에서 부르는 것과 같은 함수다."""
    task_connection(root, agents=(agent,))
    target, _ = engine_threads.target_for(agent)
    verdict = engine_threads.resolve_targets([target.body])[0]                     # 요청 때의 실행 자리와 같은 물음(`task_threads.placement`)
    task = delegated_task(root, agent=agent, runner=engine_runner(agent, model=verdict["model"], instance_id=verdict["instanceId"]))
    answer = engine_threads.start(caller_kind="task", caller_key=task["id"], sender="nabla", target=target,
                                  workspace={"path": None, "alias": None, "strategy": "root", "scratch": True},
                                  runtime_mode="auto-accept-edits", interaction_mode="default", title="Fix the login redirect", text="Go")
    return task, answer


# ── 만들기 · 읽기 ──────────────────────────────────────────────────────────────
def test_the_terminal_route_keeps_the_prompt_out_of_nablas_record_and_list(client, world):
    """TUI 는 제목 없이 말을 보낸다 - 라우트가 첫 줄로 대화 이름을 지어 엔진에 보낸다. 그 이름(곧 말의 앞머리)은 Nabla 의 메타데이터 기록 · 목록에 남지 않는다(R2)."""
    import uuid

    root, fake = world
    marker = "synthetic-secret-" + uuid.uuid4().hex
    made = start_tui(client, text=f"{marker} is the password, fix the login\nmore lines")
    assert made.status_code == 201, made.text
    thread_id = made.json()["threadId"]
    assert marker in fake.threads[thread_id]["title"]                                          # 엔진은 그 이름을 쥔다
    raw = engine_threads.record_path(thread_id).read_text(encoding="utf-8")
    assert marker not in raw
    listed = client.get("/api/engine/threads", headers=TOKEN)
    assert listed.status_code == 200 and marker not in listed.text
    assert marker not in client.get(f"/api/engine/threads/{thread_id}", headers=TOKEN).json()["nabla"].__repr__()


def test_the_create_route_answers_a_conflict_when_a_request_key_comes_back_with_other_settings(client, world):
    root, fake = world
    first = start_tui(client, requestKey="tui-retry-1")
    assert first.status_code == 201, first.text
    again = start_tui(client, requestKey="tui-retry-1")
    assert again.status_code == 201 and again.json()["threadId"] == first.json()["threadId"] and again.json()["replayed"] is True
    wider = start_tui(client, requestKey="tui-retry-1", permission="edits")
    assert wider.status_code == 409 and wider.json()["error"]["code"] == "request_key_reused"
    folder = root.parent / "another-folder"
    folder.mkdir()
    moved = start_tui(client, requestKey="tui-retry-1", workspace={"path": str(folder)})
    assert moved.status_code == 409 and moved.json()["error"]["code"] == "request_key_reused"
    assert len(fake.threads) == 1


def test_a_request_key_on_a_create_record_without_a_fingerprint_is_never_replayed(client, world):
    """R6-A A7 - 지문(`fingerprint`)이 생기기 전에 적힌 만들기 기록은 모델 · 강도 · 이름 · 첨부를 싣지 않아 명령 전체가 같은지 알 수 없다. 글이 같아도 그 열쇠의
    다시 하기는 409 `request_key_reused` 다 - 예전에는 넘겨받은 지문을 제 자신과 견줘 바뀐 설정의 다시 하기가 앞 스레드에 섞였다."""
    _, fake = world
    first = start_tui(client, requestKey="tui-legacy-1")
    assert first.status_code == 201, first.text
    thread_id = first.json()["threadId"]

    def legacy(doc):
        doc["dispatches"][0].pop("fingerprint", None)

    engine_threads._update(thread_id, legacy)
    assert "fingerprint" not in engine_threads.read_record(thread_id)["dispatches"][0]
    for changed in ({"permission": "edits"}, {}):
        again = start_tui(client, requestKey="tui-legacy-1", **changed)
        assert again.status_code == 409 and again.json()["error"]["code"] == "request_key_reused", again.text
    assert list(fake.threads) == [thread_id]


def test_the_terminal_starts_a_conversation_with_the_owner_token_and_reads_it_back(client, world):
    root, fake = world
    made = start_tui(client)
    assert made.status_code == 201, made.text
    body = made.json()
    thread_id = body["threadId"]
    assert body["thread"]["caller"] == {"kind": "tui", "key": thread_id, "label": "Terminal chat"}     # 기록은 중립 이름이다
    assert body["thread"]["title"] == "Fix the login redirect" == fake.threads[thread_id]["title"]    # 대화 이름은 엔진이 쥐고 이 답이 되돌려 줄 뿐이다
    assert body["runtimeMode"] == "approval-required" and body["interactionMode"] == "default"   # 고르지 않으면 가장 좁은 모드
    sent = fake.calls[-1][2]
    assert sent["sender"] == "person" and sent["target"] == {"driver": "claudeAgent", "homePath": None}
    listed = client.get("/api/engine/threads?caller=tui", headers=TOKEN).json()["threads"]
    assert [row["threadId"] for row in listed] == [thread_id]
    assert client.get("/api/engine/threads?caller=task", headers=TOKEN).json()["threads"] == []
    assert client.get("/api/engine/threads?caller=nobody", headers=TOKEN).status_code == 400
    second = start_tui(client, text="Another chat").json()["threadId"]
    assert [row["threadId"] for row in client.get("/api/engine/threads?limit=1", headers=TOKEN).json()["threads"]] == [second]
    assert client.get("/api/engine/threads?limit=501", headers=TOKEN).status_code == 400
    fake.finish(thread_id, "The redirect now keeps the next page.")
    view = client.get(f"/api/engine/threads/{thread_id}?afterPosition=0&maxCharsPerItem=10", headers=TOKEN)
    assert view.status_code == 200, view.text
    doc = view.json()
    assert [item["type"] for item in doc["items"]] == ["assistant_message"] and doc["items"][0]["text"] == "The redire"
    assert doc["runs"][0]["finalText"] == "The redirect now keeps the next page." and doc["nabla"]["threadId"] == thread_id
    waited = client.get(f"/api/engine/threads/{thread_id}?waitMs=1000", headers=TOKEN)
    assert waited.status_code == 200 and any(path.endswith("/wait") for _, path, _ in fake.calls)
    assert client.get(f"/api/engine/threads/{thread_id}?waitMs=20001", headers=TOKEN).status_code == 400
    for query in ("limit=101", "maxCharsPerItem=20001"):                                       # 엔진의 범위 밖(계약 6a)은 엔진에 묻기 전에 400
        sent = len(fake.calls)
        assert client.get(f"/api/engine/threads/{thread_id}?{query}", headers=TOKEN).status_code == 400 and len(fake.calls) == sent
    started = audit_rows(root, engine_threads.ENGINE_THREAD)
    assert [json.loads(row["detail"])["threadId"] for row in started] == [thread_id, second]
    assert not any("Fix the login" in row["detail"] or "Another chat" in row["detail"] for row in started)   # 메시지 글은 감사에 없다


def test_a_specialized_agent_starts_at_its_ceiling_or_below_and_a_refused_one_says_why(client, world):
    _, fake = world
    custom("reviewer")
    assert start_tui(client, agent="reviewer").json()["error"]["code"] == "disabled"
    chat_engine.write_setting("reviewer", enabled=True, ceiling="plan")
    fake.agent("reviewer", ceiling="approval-required")
    above = start_tui(client, agent="reviewer", permission="edits")
    assert above.status_code == 400 and above.json()["error"]["code"] == "runtime_mode_above_ceiling"
    planned = start_tui(client, agent="reviewer", permission="plan")
    assert planned.status_code == 201 and planned.json()["instanceId"] == "nabla-reviewer" and planned.json()["interactionMode"] == "plan"
    assert start_tui(client, agent="nobody").status_code == 404
    assert start_tui(client, agent="agy").json()["error"]["code"] == "no_matching_instance"           # Antigravity 는 Chat 에 켜지 않았다(D672)
    roster.save_agent(base_doc("kimi", "kimi-code"))
    assert start_tui(client, agent="kimi").json()["error"]["code"] == "unsupported_base"               # 엔진에 그 CLI 의 드라이버가 없다


@pytest.mark.parametrize("body", [{"agent": "claude", "workspace": {"scratch": True}, "extra": 1}, {"agent": "claude"},
                                  {"agent": "claude", "workspace": {"path": "relative"}}, {"agent": "claude", "workspace": {"scratch": True}, "permission": "root"},
                                  {"agent": "claude", "workspace": {"scratch": True}, "title": "two\nlines"}])
def test_a_malformed_new_conversation_is_a_400_and_starts_nothing(client, world, body):
    _, fake = world
    refused = client.post("/api/engine/threads", headers=TOKEN, json=body)
    assert refused.status_code == 400, refused.text
    assert engine_threads.list_records() == [] and fake.calls == []


def test_the_routes_take_the_owners_token_or_session_only(client, world):
    _, fake = world
    assert start_tui(client, headers=session(client)).status_code == 201
    assert start_tui(client, headers={}).status_code == 401
    engine_key = connection_keys.rotate(chat_engine.CONNECTION_ID)["key"]                     # `nabla engine setup` 이 낸 엔진 연결의 열쇠
    for method, path in (("GET", "/api/engine/threads"), ("POST", "/api/engine/threads"), ("GET", "/api/engine/requests"),
                         ("GET", "/api/engine/targets"), ("POST", "/api/engine/rest"), ("GET", "/api/engine/rest"), ("DELETE", "/api/engine/rest")):
        refused = client.request(method, path, headers={connection_keys.HEADER: engine_key}, json={})
        assert refused.status_code == 403, (method, path, refused.text)
    lan = start_tui(client, headers={**TOKEN, "X-Nabla-Ingress": "lan"})
    assert lan.status_code in (401, 403), lan.text
    assert len(engine_threads.list_records()) == 1


@pytest.mark.parametrize("trace", [{"X-Forwarded-For": "100.101.102.103"}, {"Forwarded": "for=203.0.113.9"}])
def test_starting_sending_and_stopping_happen_only_from_this_computer(client, world, trace):
    """만들기 · 보내기 · 멈춤 · 업데이트 앞의 쉼은 이 PC 의 루프백에서만이다(계약 5 의 `this computer`) - 다른 기기 · 프록시 · 터널을 거친 요청은 토큰이 있어도
    403 이다. 읽기는 그대로다."""
    _, fake = world
    thread_id = start_tui(client).json()["threadId"]
    remote = TestClient(client.app, base_url="http://127.0.0.1:8100", client=("10.0.0.5", 50000))
    for target, headers in ((remote, TOKEN), (client, {**TOKEN, **trace})):
        sent = len(fake.calls)
        for method, path, body in (("POST", "/api/engine/threads", {"agent": "claude", "workspace": {"scratch": True}}),
                                   ("POST", f"/api/engine/threads/{thread_id}/messages", {"text": "x"}),
                                   ("POST", f"/api/engine/threads/{thread_id}/stop", {}),
                                   ("POST", "/api/engine/rest", {}), ("GET", "/api/engine/rest", None), ("DELETE", "/api/engine/rest", None)):
            refused = target.request(method, path, headers=headers, json=body)
            assert refused.status_code == 403 and refused.json()["error"]["code"] == "loopback_only", (method, path, refused.text)
        assert len(fake.calls) == sent                                                       # 엔진에 아무것도 가지 않았다
    assert remote.get("/api/engine/threads", headers=TOKEN).status_code == 200
    assert len(engine_threads.list_records()) == 1


def test_thread_create_passes_sanitized_workspace_project_title(client, world, monkeypatch):
    """포크 3파(계약 6a `projectTitle`) - Workspace 에 등록된 폴더에서 스레드를 열면 그 프로젝트의 표시 이름을 다듬어(최대 80자, 제어·양방향 문자 제거)
    `POST /api/nabla/threads` 에 싣고, Scratch 나 미등록 폴더는 생략한다."""
    from backend import projects

    assert engine_threads.sanitize_project_title("  My\nApp\u202e\x00\tName  ") == "My App Name"
    assert engine_threads.sanitize_project_title("   \u200e\u061c\x7f  ") is None
    assert engine_threads.sanitize_project_title("가" * 95) == "가" * 80
    assert engine_threads.sanitize_project_title(123) is None

    root, fake = world
    repo = root.parent / "my-workspace-repo"
    repo.mkdir()
    unregistered = root.parent / "plain-folder"
    unregistered.mkdir()
    long_name = "  Alpha\u202e " + ("X" * 90)
    monkeypatch.setattr(projects, "list_projects", lambda include_hidden=False: [
        {"project_key": "k-1", "name": long_name, "clones": [{"path": str(repo)}]},
    ])
    # 등록된 Workspace 폴더 -> sanitized projectTitle 전송
    made = start_tui(client, workspace={"path": str(repo)})
    assert made.status_code == 201, made.text
    sent_registered = fake.calls[-1][2]
    assert sent_registered["projectTitle"] == engine_threads.sanitize_project_title(long_name)
    assert len(sent_registered["projectTitle"]) == 80 and "\u202e" not in sent_registered["projectTitle"]
    # Scratch · 미등록 폴더 -> projectTitle 생략
    scratch = start_tui(client, workspace={"scratch": True})
    assert scratch.status_code == 201 and "projectTitle" not in fake.calls[-1][2]
    plain = start_tui(client, workspace={"path": str(unregistered)})
    assert plain.status_code == 201 and "projectTitle" not in fake.calls[-1][2]


@pytest.mark.parametrize("client_address, headers", [
    (("127.0.0.1", 50000), []), (("::1", 50000), []), (("::ffff:127.0.0.1", 50000), []),
    (("10.0.0.5", 50000), []), ((ingress.LISTENER_SOURCE, 50000), []), (("testclient", 50000), []), (None, []),
    (("127.0.0.1", 50000), [(ingress.MARKER.encode("ascii"), b"lan")]),
    (("127.0.0.1", 50000), [(b"x-forwarded-for", b"100.101.102.103")]),
    (("127.0.0.1", 50000), [(b"forwarded", b"for=203.0.113.9")]),
])
def test_this_computer_is_judged_the_same_way_the_engine_routes_judge_it(client_address, headers):
    """`_here` 는 엔진 라우트의 `chat_engine_api._on_this_computer` 를 부르지 않고 같은 판정을 다시 적는다(D610 - 가드를 품은 도우미를 파일 너머로 부르지 않는다).
    두 판정이 갈라지면 한쪽 라우트만 열린다 - 루프백 · IPv4-mapped · 원격 · 리스너 출발 주소 · 주소 아닌 상대 · 없는 상대 · 표식 · 전달 머리를 둘 다에 묻는다."""
    request = Request({"type": "http", "method": "POST", "path": "/api/engine/threads", "query_string": b"", "headers": headers, "client": client_address})
    try:
        engine_threads_api._here(request)
        allowed = True
    except chat_engine.EngineError as exc:
        assert (exc.status, exc.code) == (403, "loopback_only")
        allowed = False
    assert allowed is chat_engine_api._on_this_computer(request.scope)


def test_account_sessions_never_reach_the_engine_thread_routes():
    """공유 모드의 계정 세션(Owner · Editor · Viewer)은 이 라우트에 닿지 않는다 - 읽기 · 답은 `host` 라 역할의 능력 밖이고, 만들기 · 보내기 · 멈춤은 Editor 의 `run`
    능력 안이어도 PC 주인만의 실행(`local_runner`)이라 계정 문(`ApiAuth`)이 그다음에 닫는다."""
    routes = {key: row for key, row in route_capabilities.ROUTE_CAPABILITIES.items()
              if key[1].startswith(("/api/engine/threads", "/api/engine/requests", "/api/engine/targets", "/api/engine/rest"))}
    assert len(routes) == 11
    for key, row in routes.items():
        for role in ("owner", "editor", "viewer"):
            assert row.local_runner or not route_capabilities.account_route_allowed((*key, {}), role), (key, role)


def test_engine_down_is_a_503_and_an_unset_engine_a_409(client, world):
    _, fake = world
    fake.down = True
    down = start_tui(client)
    assert down.status_code == 503 and down.json()["error"]["code"] == "engine_unreachable"
    fake.down = False
    chat_engine.embed_secret_file().unlink()
    unset = start_tui(client)
    assert unset.status_code == 409 and unset.json()["error"]["code"] == "engine_not_configured"
    assert client.get("/api/engine/targets", headers=TOKEN).json()["error"]["code"] == "engine_not_configured"


# ── 끝내기 · 업데이트 앞의 물음(`?active=1`, R2 P1 · 포크 3파 `GET /api/nabla/threads/active`) ──
def test_active_threads_ask_the_engine_now_and_list_only_turns_in_flight(client, world):
    """셸의 끝내기 물음이 읽는 목록 - 포크 3파의 `GET /api/nabla/threads/active` 를 지금 묻고, 끝난 차례는 싣지 않는다. 위임 Task 의 차례도 든다."""
    root, fake = world
    running = start_tui(client).json()["threadId"]
    finished = start_tui(client, text="Another chat").json()["threadId"]
    fake.finish(finished, "Done.")
    _, task_answer = start_task(root)
    asked = len(fake.calls)
    got = client.get("/api/engine/threads?active=1", headers=TOKEN)
    assert got.status_code == 200, got.text
    doc = got.json()
    assert doc["engine"] == "on" and doc["unchecked"] == 0
    assert sorted(row["threadId"] for row in doc["threads"]) == sorted([running, task_answer["threadId"]])
    assert all(row["engine"]["activeRunId"] for row in doc["threads"])
    assert any((m, path) == ("GET", engine_threads.ACTIVE_PATH) for m, path, _ in fake.calls[asked:])
    fake.finish(running, "Done.")
    fake.finish(task_answer["threadId"], "Done.")
    assert client.get("/api/engine/threads?active=1", headers=TOKEN).json() == {"engine": "on", "threads": [], "unchecked": 0}


def test_active_threads_reads_unrecorded_chat_turns_and_handles_truncation_and_bad_answers(client, world, monkeypatch):
    """포크 3파(계약 6a `GET /api/nabla/threads/active`) - Nabla 기록이 없는 Chat 탭 대화도 `<threadId>#<activeRunId>` 로 직접 싣고, 끝난 뒤에는
    `unchecked: 0` 이다. `truncated: true` 면 `unchecked: 1` 이며, 관리 모드에서 `instanceId` 불일치 · 깨진 줄은 502 로 닫힌다."""
    from _engine_fake import managed_engine

    root, fake = world
    managed_engine(monkeypatch, fake)
    monkeypatch.setattr(engine_threads, "_admitted", {"instance": None, "threads": {}, "overflow": False})
    chat_live = fake.web_thread(str(root), "Chat tab conversation", running=True)
    chat_wait = fake.web_thread(str(root), "Waiting on approval", waiting=True)
    engine_threads.note_admitted_turn(chat_live)
    doc = client.get("/api/engine/threads?active=1", headers=TOKEN).json()
    assert doc["engine"] == "on" and doc["unchecked"] == 0
    by_id = {row["threadId"]: row for row in doc["threads"]}
    assert set(by_id) == {chat_live, chat_wait}
    assert by_id[chat_live]["caller"]["kind"] == "chat" and by_id[chat_live]["engine"]["activeRunId"]
    assert by_id[chat_wait]["engine"]["pendingRequestCount"] == 1
    # 다시 띄운 뒤 스스로 이어지는 대화인가(D903)는 엔진의 말 그대로다 - 말하지 않는 옛 엔진의 줄은 끊기는 것으로 읽는다
    assert by_id[chat_live]["engine"]["resumes"] is True and by_id[chat_wait]["engine"]["resumes"] is False
    told = fake._active_threads
    with monkeypatch.context() as older:
        older.setattr(fake, "_active_threads", lambda: {**told(), "threads": [{k: v for k, v in row.items() if k != "resumes"}
                                                                             for row in told()["threads"]]})
        silent = client.get("/api/engine/threads?active=1", headers=TOKEN).json()["threads"]
    assert len(silent) == 2 and not any(row["engine"]["resumes"] for row in silent)
    fake.finish(chat_live, "Done.")
    fake.threads[chat_wait]["requests"].clear()
    fake.finish(chat_wait, "Done.")
    assert client.get("/api/engine/threads?active=1", headers=TOKEN).json() == {"engine": "on", "threads": [], "unchecked": 0}

    # truncated: true -> unchecked == 1
    real_active = fake._active_threads
    monkeypatch.setattr(fake, "_active_threads", lambda: {**real_active(), "truncated": True})
    assert client.get("/api/engine/threads?active=1", headers=TOKEN).json()["unchecked"] == 1

    # 관리 모드에서 다른 instanceId 나 읽지 못할 줄은 502 (모름)
    monkeypatch.setattr(fake, "_active_threads", lambda: {**real_active(), "instanceId": "another-instance"})
    wrong_inst = client.get("/api/engine/threads?active=1", headers=TOKEN)
    assert wrong_inst.status_code == 502 and wrong_inst.json()["error"]["code"] == "engine_bad_answer"

    monkeypatch.setattr(fake, "_active_threads", lambda: {"instanceId": fake.instance, "truncated": False,
                                                          "threads": [{"threadId": "t-1", "status": "bogus", "activeRunId": None, "pendingRequestCount": 0}]})
    bad_row = client.get("/api/engine/threads?active=1", headers=TOKEN)
    assert bad_row.status_code == 502 and bad_row.json()["error"]["code"] == "engine_bad_answer"
    monkeypatch.setattr(fake, "_active_threads", lambda: {"instanceId": fake.instance, "truncated": False, "threads": [
        {"threadId": "t-1", "status": "running", "activeRunId": "r-1", "pendingRequestCount": 0, "resumes": "yes"}]})
    odd_word = client.get("/api/engine/threads?active=1", headers=TOKEN)
    assert odd_word.status_code == 502 and odd_word.json()["error"]["code"] == "engine_bad_answer"
    for row in (
        {"threadId": "t-1", "status": "running", "pendingRequestCount": 0, "resumes": False},
        {"threadId": "t-1", "status": "running", "activeRunId": "", "pendingRequestCount": 0, "resumes": False},
        {"threadId": "t-1", "status": "running", "activeRunId": " ", "pendingRequestCount": 0, "resumes": False},
    ):
        monkeypatch.setattr(fake, "_active_threads", lambda row=row: {"instanceId": fake.instance, "truncated": False, "threads": [row]})
        bad_run = client.get("/api/engine/threads?active=1", headers=TOKEN)
        assert bad_run.status_code == 502 and bad_run.json()["error"]["code"] == "engine_bad_answer", row


def test_active_threads_falls_back_cleanly_when_engine_returns_404_for_active_route(client, world):
    """포크 3파 이전 엔진은 `GET /api/nabla/threads/active` 가 없어 404(`thread_not_found`)를 낸다 - 기존 `POST /api/nabla/threads/status` 로 매끄럽게 물러난다."""
    _, fake = world
    fake.active_route = False
    running = start_tui(client).json()["threadId"]
    asked = len(fake.calls)
    got = client.get("/api/engine/threads?active=1", headers=TOKEN)
    assert got.status_code == 200, got.text
    doc = got.json()
    assert doc["engine"] == "on" and doc["unchecked"] == 0 and [row["threadId"] for row in doc["threads"]] == [running]
    called_paths = [path for _, path, _ in fake.calls[asked:]]
    assert engine_threads.ACTIVE_PATH in called_paths and engine_threads.STATUS_PATH in called_paths


@pytest.mark.parametrize("shape", ["omitted", "unreadable"])
def test_a_status_reply_that_leaves_out_a_running_turn_counts_it_as_unchecked(client, world, monkeypatch, shape):
    """R6-A A5 - 폴백 경로에서 200 이 물은 id 일부만 답하면(빠뜨리거나 읽지 못할 꼴의 줄을 주면) 그 id 는 쉼이 아니다 - 확인하지 못한 차례로 센다. `missing` 에 든 id 는 끝난 것이다."""
    _, fake = world
    fake.active_route = False
    shown = start_tui(client).json()["threadId"]
    hidden = start_tui(client, text="Another chat").json()["threadId"]
    real = fake._status

    def partial(body):
        doc = real(body)
        doc["threads"] = [row if row["threadId"] != hidden else {"threadId": hidden, "state": "running"}
                          for row in doc["threads"] if shape == "unreadable" or row["threadId"] != hidden]
        return doc

    monkeypatch.setattr(fake, "_status", partial)
    doc = client.get("/api/engine/threads?active=1", headers=TOKEN).json()
    assert [row["threadId"] for row in doc["threads"]] == [shown] and doc["unchecked"] == 1
    fake.threads.pop(hidden)                                                     # 엔진이 그 스레드를 `missing` 으로 답한다 - 끝난 것이다
    assert client.get("/api/engine/threads?active=1", headers=TOKEN).json()["unchecked"] == 0


@pytest.mark.parametrize("shape", ["unknown", "blank", "duplicate", "contradicted"])
def test_a_status_row_outside_the_contract_or_doubled_counts_as_unchecked(client, world, monkeypatch, shape):
    """R7-A F4 - 폴백 경로에서 쉼은 계약의 닫힌 낱말 목록(Status words) 안의 줄 하나이거나 어느 줄도 반대하지 않는 `missing` 이다. 모르는 낱말 · 빈 낱말(run id 없이) ·
    한 id 에 두 줄(마지막 줄이 쉼이라도) · 줄과 `missing` 을 함께 받은 id 는 확인하지 못한 차례로 센다."""
    _, fake = world
    fake.active_route = False
    shown = start_tui(client).json()["threadId"]
    hidden = start_tui(client, text="Another chat").json()["threadId"]
    real = fake._status

    def odd(body):
        doc = real(body)
        rows = []
        for row in doc["threads"]:
            if row["threadId"] != hidden:
                rows.append(row)
            elif shape == "duplicate":
                rows += [row, {**row, "status": "idle", "activeRunId": None}]
            else:
                word = {"unknown": "thinking", "blank": " ", "contradicted": "idle"}[shape]
                rows.append({**row, "status": word, "activeRunId": None})
        doc["threads"] = rows
        if shape == "contradicted":
            doc["missing"] = [*doc.get("missing", []), hidden]
        return doc

    monkeypatch.setattr(fake, "_status", odd)
    doc = client.get("/api/engine/threads?active=1", headers=TOKEN).json()
    assert [row["threadId"] for row in doc["threads"]] == [shown] and doc["unchecked"] == 1, doc


def test_an_unanswered_engine_is_not_read_as_idle(client, world, monkeypatch):
    """데스크톱이 감독하는 엔진(관리 모드)이 답하지 않으면 모름(503 · 504)이다 - 끝내기는 묻고 업데이트는 설치하지 않는다."""
    from _engine_fake import managed_engine

    _, fake = world
    managed_engine(monkeypatch, fake)
    start_tui(client)
    fake.down = True
    down = client.get("/api/engine/threads?active=1", headers=TOKEN)
    assert down.status_code == 503 and down.json()["error"]["code"] == "engine_unreachable"
    fake.down, fake.slow = False, True
    slow = client.get("/api/engine/threads?active=1", headers=TOKEN)
    # 관리 모드는 비밀을 싣기 전에 건강 답으로 instance 를 잰다 - 그 답이 늦으면 닿지 않음(503)이고, 묻기가 늦으면 시간 초과(504)다. 둘 다 모름이다
    assert (slow.status_code, slow.json()["error"]["code"]) in ((503, "engine_unreachable"), (504, "engine_timeout"))
    for query in ("active=yes", "active=1&caller=tui", "active=1&limit=5"):
        assert client.get(f"/api/engine/threads?{query}", headers=TOKEN).status_code == 400


@pytest.mark.parametrize("failure", ["down", "slow"])
def test_a_stopped_resident_engine_does_not_block_quit_or_update(client, world, failure):
    """R6-C 5 - 관리 밖의 엔진(상주판 - 데스크톱이 띄우지도 끝내지도 않는다)이 꺼져 있거나 답하지 않으면 끝내기 · 업데이트가 끊을 차례가 아니다. 모름(503)으로
    올리면 그 엔진이 꺼져 있는 동안 업데이트가 영영 설치되지 않았다 - `engine: unowned` 와 빈 목록, `unchecked: 0` 이다. 다시 켜지면 그 차례를 다시 센다."""
    _, fake = world
    running = start_tui(client).json()["threadId"]
    setattr(fake, failure, True)
    got = client.get("/api/engine/threads?active=1", headers=TOKEN)
    assert got.status_code == 200 and got.json() == {"engine": engine_threads.UNOWNED, "threads": [], "unchecked": 0}, got.text
    setattr(fake, failure, False)
    back = client.get("/api/engine/threads?active=1", headers=TOKEN).json()
    assert back["engine"] == "on" and [row["threadId"] for row in back["threads"]] == [running]


def test_no_engine_process_means_no_turns_and_a_live_unready_one_means_unknown(client, world, monkeypatch):
    """관리 모드(D659) - 감독의 엔진 프로세스가 없으면 끊길 차례도 없다(엔진에 묻지 않는다). 프로세스가 사는데 준비 전이면 묻지 못하므로 503 이다."""
    from backend import chat_engine_supervisor

    _, fake = world
    start_tui(client)
    starting = {"state": "starting", "code": None, "message": None, "hint": None, "origin": None, "port": None, "instance": None,
                "version": None, "log": None}
    monkeypatch.setattr(chat_engine_supervisor, "view", lambda: dict(starting))
    monkeypatch.setattr(chat_engine_supervisor, "engine_process_alive", lambda: False)
    asked = len(fake.calls)
    assert client.get("/api/engine/threads?active=1", headers=TOKEN).json() == {"engine": "off", "threads": [], "unchecked": 0}
    assert len(fake.calls) == asked
    monkeypatch.setattr(chat_engine_supervisor, "engine_process_alive", lambda: True)
    unready = client.get("/api/engine/threads?active=1", headers=TOKEN)
    assert unready.status_code == 503 and unready.json()["error"]["code"] == "engine_unreachable"


def test_the_chats_rest_before_the_app_restarts_and_go_on_when_it_does_not(client, world, monkeypatch):
    """업데이트 앞의 쉼(D903 결정 4) - 셸이 쉬게 하고, 하던 걸음이 끝났는지 묻고, 업데이트를 미루면 그만 쉬게 한다. 엔진의 답이 그대로 온다."""
    from _engine_fake import managed_engine

    _, fake = world
    managed_engine(monkeypatch, fake)
    fake.restart_pause = {"state": "resting", "waiting": 2, "paused": 1, "until": "2026-12-31T00:01:30.000Z"}
    asked = len(fake.calls)
    assert client.post("/api/engine/rest", headers=TOKEN, json={"seconds": 90}).json() == fake.restart_pause
    assert client.post("/api/engine/rest", headers=TOKEN).json() == fake.restart_pause
    assert client.get("/api/engine/rest", headers=TOKEN).json() == fake.restart_pause
    fake.restart_pause = {"state": "off", "waiting": 0, "paused": 0, "until": None}
    assert client.delete("/api/engine/rest", headers=TOKEN).json() == fake.restart_pause
    assert [call for call in fake.calls[asked:] if call[1] == engine_threads.REST_PATH] == [
        ("POST", engine_threads.REST_PATH, {"seconds": 90}), ("POST", engine_threads.REST_PATH, {}),
        ("GET", engine_threads.REST_PATH, None), ("DELETE", engine_threads.REST_PATH, None)]


@pytest.mark.parametrize("body", [{"seconds": 4}, {"seconds": 301}, {"seconds": True}, {"seconds": "90"}, {"seconds": 9.5}, {"minutes": 1}, [90]])
def test_a_rest_takes_a_wait_of_five_seconds_to_five_minutes(client, world, monkeypatch, body):
    from _engine_fake import managed_engine

    _, fake = world
    managed_engine(monkeypatch, fake)
    refused = client.post("/api/engine/rest", headers=TOKEN, json=body)
    assert refused.status_code == 400 and refused.json()["error"]["code"] == "invalid_request"
    assert fake.calls == []


def test_only_the_engine_the_app_restarts_is_asked_to_let_chats_rest(client, world, monkeypatch):
    """앱이 끝내지 않는 엔진(관리 밖)의 대화는 업데이트가 끊지 않는다 - 쉬게 하지 않는다. 감독의 엔진 프로세스가 없으면 쉴 대화가 없다."""
    from _engine_fake import managed_engine

    _, fake = world
    fake.restart_pause = {"state": "resting", "waiting": 1, "paused": 0, "until": "2026-12-31T00:01:30Z"}
    nothing = {"state": "off", "waiting": 0, "paused": 0, "until": None}
    assert client.post("/api/engine/rest", headers=TOKEN, json={"seconds": 90}).json() == nothing
    managed_engine(monkeypatch, fake, alive=False)
    assert client.post("/api/engine/rest", headers=TOKEN, json={"seconds": 90}).json() == nothing
    assert fake.calls == []


@pytest.mark.parametrize("answer", [{"state": "sleeping", "waiting": 0, "paused": 0, "until": None}, {"state": "resting", "waiting": -1, "paused": 0, "until": None},
                                    {"state": "resting", "waiting": 0, "until": None}, {"state": "rested", "waiting": 0, "paused": 0, "until": 5}, {}])
def test_an_answer_about_the_rest_nabla_cannot_read_is_an_error(client, world, monkeypatch, answer):
    from _engine_fake import managed_engine

    _, fake = world
    managed_engine(monkeypatch, fake)
    fake.restart_pause = answer
    odd = client.get("/api/engine/rest", headers=TOKEN)
    assert odd.status_code == 502 and odd.json()["error"]["code"] == "engine_bad_answer"
    fake.restart_pause = None                                                    # 이 라우트가 없는 엔진 - 셸은 적고 업데이트를 이어 간다
    assert client.post("/api/engine/rest", headers=TOKEN, json={"seconds": 90}).status_code == 404
    fake.down = True
    assert client.post("/api/engine/rest", headers=TOKEN, json={"seconds": 90}).status_code == 503


def test_an_engine_that_is_not_set_up_has_no_turns_outside_the_desktop(client, world):
    start_tui(client)
    chat_engine.embed_secret_file().unlink()
    assert client.get("/api/engine/threads?active=1", headers=TOKEN).json() == {"engine": "off", "threads": [], "unchecked": 0}


def _age_records(seconds: float) -> None:
    """기록 파일을 `seconds` 초 전에 쓰인 것으로 돌린다 - 감시자 · 끝내기 물음은 파일 시각으로 거른다."""
    import os
    import time

    for path in engine_threads.records_dir().glob("*.json"):
        os.utime(path, (time.time() - seconds, time.time() - seconds))


def live_thread(thread_id: str) -> dict:
    """가짜 엔진에서 지금 차례가 도는 스레드 - 상태 줄(`_thread_row`)이 읽는 칸만 있다."""
    return {"threadId": thread_id, "runs": [{"runId": f"run:thread:{thread_id}:ordinal:2", "status": "running", "completedAt": None}], "requests": {}}


def _status_asks(fake, since: int) -> list[list[str]]:
    return [body["threadIds"] for method, path, body in fake.calls[since:] if path == engine_threads.STATUS_PATH]


def test_the_shutdown_question_asks_one_batch_however_many_records_pile_up(client, world, monkeypatch):
    """R2 P1 의 후속(P2) - 폴백 경로에서 기록은 쌓이기만 하고 TUI 의 기록은 닫히지 않는다. 열린 기록 모두를 50 개씩 물으면(한 번 5초) 셸의 8초를 넘겨 엔진 쪽이 늘 모름이
    되고 업데이트는 영영 설치되지 않는다. 묻는 것은 도는 차례가 있을 수 있는 스레드의 묶음 하나다 - 오래 조용한 기록은 열지도 묻지도 않는다."""
    from _engine_fake import write_record

    _, fake = world
    fake.active_route = False
    monkeypatch.setattr(engine_threads, "_admitted", {"instance": None, "threads": {}, "overflow": False})
    for _ in range(120):
        write_record(caller_kind="tui", at="2026-11-01T00:00:00Z", run_ids=True)
    _age_records(3 * 3600)
    asked = len(fake.calls)
    quiet = client.get("/api/engine/threads?active=1", headers=TOKEN)
    assert quiet.status_code == 200, quiet.text
    assert quiet.json() == {"engine": "on", "threads": [], "unchecked": 0}
    assert _status_asks(fake, asked) == []                                     # 오래 조용한 120 개는 묻지 않았다
    recent = [write_record(caller_kind="tui", run_ids=True)["thread_id"] for _ in range(70)]
    asked = len(fake.calls)
    busy = client.get("/api/engine/threads?active=1", headers=TOKEN).json()
    calls = _status_asks(fake, asked)
    assert len(calls) == 1 and len(calls[0]) == engine_threads.ACTIVE_MAX == 50 and set(calls[0]) <= set(recent)
    assert busy["unchecked"] == 20                                             # 묶음 밖의 20 개는 "돌지 않는다" 가 아니라 확인하지 못한 것이다


def test_turns_the_cost_door_admitted_are_asked_and_unrecorded_ones_are_unchecked(client, world, monkeypatch):
    """R2 P1 의 후속 - 폴백 경로에서 데스크톱(관리 모드)의 Chat 은 엔진 화면이라 사람이 거기서 연 대화는 Nabla 의 기록이 없다. 그 차례도 비용 문을 지나므로(`note_admitted_turn`)
    이 백엔드는 그 수를 안다: 기록이 있으면(닫힌 오래된 기록도) 엔진에 묻고, 없으면 `unchecked` 로 센다. 엔진 프로세스가 바뀌면 그 차례는 끝난 것이다."""
    from backend import chat_engine_supervisor
    from _engine_fake import managed_engine, write_record

    _, fake = world
    fake.active_route = False
    managed_engine(monkeypatch, fake)
    monkeypatch.setattr(engine_threads, "_admitted", {"instance": None, "threads": {}, "overflow": False})
    old = write_record(caller_kind="task", at="2026-11-01T00:00:00Z", run_ids=True)["thread_id"]
    engine_threads.close(old, reason="completed")
    # 닫힌 오래된 기록의 스레드에서 사람이 Chat 으로 차례를 시작했다 - 엔진에서 지금 돈다(R6-A: 그 id 가 도는 차례로 돌아오는지까지 잰다)
    fake.threads[old] = live_thread(old)
    _age_records(3 * 3600)
    assert client.get("/api/engine/threads?active=1", headers=TOKEN).json() == {"engine": "on", "threads": [], "unchecked": 0}
    engine_threads.note_admitted_turn(old)                                     # 사람이 끝난 Task 의 스레드를 Chat 에서 이어 갔다
    engine_threads.note_admitted_turn("thread:chat:7f1c")                     # 사람이 Chat 에서 연 대화(기록이 없다)
    asked = len(fake.calls)
    doc = client.get("/api/engine/threads?active=1", headers=TOKEN).json()
    assert doc["engine"] == "on" and doc["unchecked"] == 1
    assert _status_asks(fake, asked) == [[old]]
    assert [row["threadId"] for row in doc["threads"]] == [old] and doc["threads"][0]["engine"]["activeRunId"]
    # 관리 밖의 엔진은 Nabla 가 끝나도 끝나지 않는다 - 기록이 없는 대화는 끊기지 않으므로 세지 않는다
    monkeypatch.setattr(chat_engine_supervisor, "view", lambda: None)
    monkeypatch.setattr(chat_engine_supervisor, "engine_process_instance", lambda: None)
    engine_threads.note_admitted_turn("thread:chat:7f1c")
    assert client.get("/api/engine/threads?active=1", headers=TOKEN).json()["unchecked"] == 0
    # 다시 띄운 엔진 - 앞 프로세스에서 허락한 차례는 그 프로세스와 함께 끝났다
    managed_engine(monkeypatch, fake)
    monkeypatch.setattr(chat_engine_supervisor, "engine_process_instance", lambda: "a-new-engine-process")
    assert client.get("/api/engine/threads?active=1", headers=TOKEN).json() == {"engine": "on", "threads": [], "unchecked": 0}


def test_a_thread_nabla_did_not_start_is_not_found(client, world):
    for thread_id in (engine_threads.new_id(), "thread:project:abc", "not-a-uuid"):
        got = client.get(f"/api/engine/threads/{thread_id}", headers=TOKEN)
        assert got.status_code == 404 and got.json()["error"]["code"] == "thread_not_found"


# ── 보내기 · 멈춤 ──────────────────────────────────────────────────────────────
def test_messages_go_only_to_terminal_threads(client, world):
    root, fake = world
    thread_id = start_tui(client).json()["threadId"]
    sent = client.post(f"/api/engine/threads/{thread_id}/messages", headers=TOKEN, json={"text": "Add a test", "mode": "steer"})
    assert sent.status_code == 200 and sent.json()["delivery"] == "steered"
    assert fake.threads[thread_id]["items"][-1]["createdBy"] == "user"
    assert client.post(f"/api/engine/threads/{thread_id}/messages", headers=TOKEN, json={"text": ""}).status_code == 400
    assert client.post(f"/api/engine/threads/{thread_id}/messages", headers=TOKEN, json={"text": "x", "mode": "later"}).status_code == 400
    _, task_answer = start_task(root)
    refused = client.post(f"/api/engine/threads/{task_answer['threadId']}/messages", headers=TOKEN, json={"text": "Also do this"})
    assert refused.status_code == 409 and refused.json()["error"]["code"] == "task_thread"


def test_stop_interrupts_one_turn_or_the_whole_conversation(client, world):
    root, fake = world
    made = start_tui(client).json()
    turn = client.post(f"/api/engine/threads/{made['threadId']}/stop", headers=TOKEN, json={"runId": made["runId"]})
    assert turn.status_code == 200 and turn.json() == {"runId": made["runId"], "status": "interrupt_requested"}
    again = client.post(f"/api/engine/threads/{made['threadId']}/stop", headers=TOKEN)
    assert again.status_code == 200 and again.json() == {"runId": None, "status": "no_active_run"}   # 멈출 것이 없다(멱등)
    finished = client.post(f"/api/engine/threads/{made['threadId']}/stop", headers=TOKEN, json={"runId": made["runId"]})
    assert finished.json() == {"runId": made["runId"], "status": "interrupted"}             # 끝난 run 은 그 끝 낱말 그대로
    sent = [body for _, path, body in fake.calls if path.endswith("/interrupt")]
    assert sent[0]["runId"] == made["runId"] and "stop" not in sent[0] and sent[1]["stop"] is True
    task, task_answer = start_task(root)
    stopped = client.post(f"/api/engine/threads/{task_answer['threadId']}/stop", headers=TOKEN)
    assert stopped.status_code == 200
    rows = audit_rows(root, engine_threads.ENGINE_THREAD)
    assert rows[-1]["task_id"] == task["id"] and json.loads(rows[-1]["detail"])["caller"] == "task"


# ── 기다리는 요청(Inbox 의 엔진 줄) ────────────────────────────────────────────
def test_waiting_requests_reach_the_inbox_through_the_watcher(client, world):
    root, fake = world
    tui_id = start_tui(client).json()["threadId"]
    task, task_answer = start_task(root)
    secret = "sk-" + "Q7x" * 12
    asked_tui = fake.ask(tui_id, detail="npm test")
    asked_task = fake.ask(task_answer["threadId"], kind="file-change", detail=f"OPENAI_API_KEY={secret} write .env", answer="approve")
    watch = client.app.state.engine_watch
    report = watch.poll_once()
    assert report["polled"] == 2
    got = client.get("/api/engine/requests", headers=TOKEN).json()
    rows = {row["requestId"]: row for row in got["requests"]}
    assert set(rows) == {asked_tui, asked_task} and got["watching"] is False
    assert rows[asked_tui]["caller"]["kind"] == "tui" and rows[asked_tui]["acceptNeedsSession"] is False
    assert rows[asked_task]["caller"] == {"kind": "task", "key": task["id"], "label": "Fix the login redirect"}
    assert rows[asked_task]["acceptNeedsSession"] is True and rows[asked_task]["kind"] == "file-change"
    assert secret not in json.dumps(got) and "<redacted>" in rows[asked_task]["detail"]   # 요청 글은 비밀 꼴을 가려 화면에만 간다
    [seen] = client.get(f"/api/engine/threads/{task_answer['threadId']}", headers=TOKEN).json()["pendingRequests"]
    assert seen["detail"] == rows[asked_task]["detail"]                                   # 터미널의 승인 글도 같은 글이다
    raw = "".join(path.read_text(encoding="utf-8") for path in engine_threads.records_dir().glob("*.json"))
    assert "write .env" not in raw and "npm test" not in raw                             # 기록에는 요청 글이 없다
    policy("all")
    assert client.get("/api/engine/requests", headers=TOKEN).json()["requests"][0]["acceptNeedsSession"] is True


def test_a_task_threads_approval_takes_a_browser_session_and_a_decline_takes_the_token(client, world):
    root, fake = world
    task, answer = start_task(root)
    thread_id = answer["threadId"]
    first = fake.ask(thread_id)
    client.app.state.engine_watch.poll_once()
    url = f"/api/engine/threads/{thread_id}/requests/{first}"
    by_token = client.post(url, headers=TOKEN, json={"decision": "accept"})
    assert by_token.status_code == 403 and by_token.json()["needs"] == "session"
    assert fake.threads[thread_id]["requests"][first]["status"] == "pending"
    answers = client.post(url, headers=TOKEN, json={"answers": {"q1": "yes"}})
    assert answers.status_code == 403                                                        # 글 답도 넓히는 답이다
    by_session = client.post(url, headers=session(client), json={"decision": "accept"})
    assert by_session.status_code == 200 and by_session.json() == {"requestId": first, "status": "resolved"}
    assert client.get("/api/engine/requests", headers=TOKEN).json()["requests"] == []
    second = fake.ask(thread_id)
    declined = client.post(f"/api/engine/threads/{thread_id}/requests/{second}", headers=TOKEN, json={"decision": "decline",
                                                                                                    "feedback": "Not now"})
    assert declined.status_code == 200 and fake.threads[thread_id]["requests"][second]["decision"] == "decline"
    rows = audit_rows(root, engine_threads.ENGINE_REQUEST)
    assert [json.loads(row["detail"])["decision"] for row in rows] == ["accept", "decline"]
    assert all(row["task_id"] == task["id"] for row in rows) and "Not now" not in json.dumps(rows)


def test_a_choice_picked_in_the_inbox_reaches_the_agent_unchanged_and_only_from_a_person(client, world):
    root, fake = world
    thread_id = start_task(root)[1]["threadId"]
    asked = fake.ask(thread_id, kind="user_input", detail=QUESTION["question"], answer="questions", questions=[QUESTION])
    client.app.state.engine_watch.poll_once()
    [row] = client.get("/api/engine/requests", headers=TOKEN).json()["requests"]
    assert row["questions"] == [QUESTION] and row["acceptNeedsSession"] is True
    url, picked = f"/api/engine/threads/{thread_id}/requests/{asked}", {"answers": {QUESTION["id"]: "Postgres (Recommended)"}}
    by_token = client.post(url, headers=TOKEN, json=picked)
    assert by_token.status_code == 403 and by_token.json()["needs"] == "session"
    assert fake.threads[thread_id]["requests"][asked]["status"] == "pending"
    assert client.post(url, headers=session(client), json=picked).status_code == 200
    assert fake.threads[thread_id]["requests"][asked]["answers"] == picked["answers"]
    assert client.get("/api/engine/requests", headers=TOKEN).json()["requests"] == []


def test_a_routines_request_says_which_routine_asks_and_takes_a_browser_session(client, world):
    """사람이 앞에 없이 도는 대화다(D823) - 토큰을 읽는 에이전트가 제 일을 허락하지 못하고, 터미널이 그 대화에 말을 잇지 않는다."""
    _, fake = world
    atomic_io.write_json(store.path("definition", "tidy-up"), {"schema": 2, "id": "tidy-up", "kind": "routine", "name": "Tidy up"})
    target, _ = engine_threads.target_for("claude")
    thread_id = engine_threads.start(caller_kind="routine", caller_key="tidy-up", sender="person", target=target, title="Tidy up", text="Go",
                                     workspace={"path": None, "alias": None, "strategy": "root", "scratch": True},
                                     runtime_mode="approval-required", interaction_mode="default", request_key="r1")["threadId"]
    asked = fake.ask(thread_id)
    client.app.state.engine_watch.poll_once()
    [row] = client.get("/api/engine/requests", headers=TOKEN).json()["requests"]
    assert row["caller"] == {"kind": "routine", "key": "tidy-up", "label": "Tidy up"} and row["acceptNeedsSession"] is True
    url = f"/api/engine/threads/{thread_id}/requests/{asked}"
    by_token = client.post(url, headers=TOKEN, json={"decision": "accept"})
    assert by_token.status_code == 403 and by_token.json()["needs"] == "session" and "Routine" in by_token.json()["detail"]
    assert client.post(url, headers=session(client), json={"decision": "accept"}).status_code == 200
    said = client.post(f"/api/engine/threads/{thread_id}/messages", headers=TOKEN, json={"text": "Also do this"})
    assert said.status_code == 409 and said.json()["error"]["code"] == "routine_thread"
    listed = client.get("/api/engine/threads?caller=routine", headers=TOKEN).json()
    assert [row["threadId"] for row in listed["threads"]] == [thread_id] and "Routine tidy-up" in render_threads(listed)
    assert client.get("/api/engine/threads?caller=tui", headers=TOKEN).json()["threads"] == []


@pytest.mark.parametrize("mode", ["none", "all"])
def test_a_terminal_threads_approval_follows_the_approval_policy(client, world, mode):
    _, fake = world
    thread_id = start_tui(client).json()["threadId"]
    asked = fake.ask(thread_id)
    policy(mode)
    by_token = client.post(f"/api/engine/threads/{thread_id}/requests/{asked}", headers=TOKEN, json={"decision": "accept"})
    if mode == "none":
        assert by_token.status_code == 200
    else:
        assert by_token.status_code == 403 and by_token.json()["needs"] == "session"
        assert client.post(f"/api/engine/threads/{thread_id}/requests/{asked}", headers=session(client),
                           json={"decision": "accept"}).status_code == 200


def test_a_late_answer_is_a_409_and_clears_the_inbox_row(client, world):
    _, fake = world
    thread_id = start_tui(client).json()["threadId"]
    asked = fake.ask(thread_id)
    watch = client.app.state.engine_watch
    watch.poll_once()
    assert [row["requestId"] for row in client.get("/api/engine/requests", headers=TOKEN).json()["requests"]] == [asked]
    fake.threads[thread_id]["requests"][asked]["status"] = "resolved"                     # 사람이 엔진 화면에서 먼저 답했다
    late = client.post(f"/api/engine/threads/{thread_id}/requests/{asked}", headers=TOKEN, json={"decision": "accept"})
    assert late.status_code == 409 and late.json()["error"]["code"] == "request_not_pending"
    assert client.get("/api/engine/requests", headers=TOKEN).json()["requests"] == []


def test_a_request_the_engine_no_longer_has_is_a_404_and_clears_the_inbox_row(client, world):
    _, fake = world
    thread_id = start_tui(client).json()["threadId"]
    asked = fake.ask(thread_id)
    watch = client.app.state.engine_watch
    watch.poll_once()
    del fake.threads[thread_id]["requests"][asked]
    gone = client.post(f"/api/engine/threads/{thread_id}/requests/{asked}", headers=TOKEN, json={"decision": "decline"})
    assert gone.status_code == 404 and gone.json()["error"]["code"] == "request_not_found"
    assert client.get("/api/engine/requests", headers=TOKEN).json()["requests"] == []


def test_an_answer_for_a_thread_nabla_did_not_start_is_not_found(client, world):
    refused = client.post(f"/api/engine/threads/{engine_threads.new_id()}/requests/req-1", headers=TOKEN, json={"decision": "decline"})
    assert refused.status_code == 404
    bad = client.post(f"/api/engine/threads/{engine_threads.new_id()}/requests/req-1", headers=TOKEN, json={"decision": "accept", "x": 1})
    assert bad.status_code == 400


# ── 상대 목록 ──────────────────────────────────────────────────────────────────
def test_targets_list_the_engines_verdict_without_account_folders(client, world):
    root, fake = world
    folder = account("claude-team", root)
    custom("reviewer")
    custom("helper")
    chat_engine.write_setting("helper", enabled=True)
    fake.agent("helper")
    got = client.get("/api/engine/targets", headers=TOKEN)
    assert got.status_code == 200, got.text
    rows = {row["id"]: row for row in got.json()["targets"]}
    assert rows["claude"]["available"] is True and rows["claude"]["instanceId"] == "claudeAgent" and rows["claude"]["kind"] == "basic"
    assert rows["codex"]["available"] is True and rows["codex"]["instanceId"] == "codex"
    assert rows["agy"]["refusal"]["code"] == "no_matching_instance" and rows["agy"]["available"] is False   # 엔진에 Antigravity instance 가 없다(D672)
    assert rows["claude-team"]["refusal"]["code"] == "no_matching_instance"               # 그 계정 폴더의 instance 가 엔진에 없다
    assert rows["reviewer"]["refusal"]["code"] == "disabled"
    assert rows["helper"]["available"] is True and rows["helper"]["instanceId"] == "nabla-helper" and rows["helper"]["kind"] == "specialized"
    assert str(folder) not in got.text and folder.name not in got.text and "_target" not in got.text
    if chat_engine.find("del") is not None:
        assert rows["del"]["kind"] == "assistant"


# ── Chat 탭에서 그 스레드 열기(계약 6) ─────────────────────────────────────────
def test_embed_opens_a_known_thread_and_refuses_a_malformed_one(client, world):
    _, fake = world
    thread_id = start_tui(client).json()["threadId"]
    opened = client.post("/api/engine/embed", headers=session(client), json={"threadId": thread_id})
    assert opened.status_code == 200, opened.text
    assert opened.json() == {"url": f"/api/runtime/env-test/{thread_id}#token=fake-one-time-token"}   # 단일 출처(D685 M3)
    assert fake.calls[-1] == ("POST", chat_engine.EMBED_TICKET_PATH, {"threadId": thread_id})
    home = client.post("/api/engine/embed", headers=session(client))
    assert home.json() == {"url": "/api/runtime/#token=fake-one-time-token"} and fake.calls[-1][2] is None
    engine_made = "thread:project:7630ab1d-3de6-41c4-843f-3d2a1518532e:b56a03a8-e5ad-438f-9467-e175291a73d8"
    assert client.post("/api/engine/embed", headers=session(client), json={"threadId": engine_made}).status_code == 200
    for body in ({"threadId": "../x"}, {"threadId": 7}, {"threadId": thread_id, "agent": "x"}, ["x"]):
        assert client.post("/api/engine/embed", headers=session(client), json=body).status_code == 400
    assert client.post("/api/engine/embed", headers=TOKEN, json={"threadId": thread_id}).status_code == 403


# ── 비용 문까지 끝에서 끝 ─────────────────────────────────────────────────────
def test_the_cost_door_reads_the_record_nabla_wrote_before_it_sent(client, world):
    """가짜 엔진의 입구에 Nabla 의 비용 문을 끼운다 - TUI 의 첫 차례는 사람의 일로 지나고, Task 스레드의 이어가기는 연결을 거둔 뒤 서지 않으며, 다른 에이전트가
    MCP 로 Task 스레드에 넣은 말은 거절이다."""
    root, fake = world
    fake.admit = nabla_door()
    custom("reviewer")
    chat_engine.write_setting("reviewer", enabled=True)                                     # 위임은 꺼져 있다
    fake.agent("reviewer")
    made = start_tui(client, agent="reviewer")
    assert made.status_code == 201 and fake.threads[made.json()["threadId"]]["runs"][0]["status"] == "running"
    row = json.loads(audit_rows(root, chat_engine.ENGINE_ADMISSION)[-1]["detail"])
    assert (row["caller"], row["decision"], row["agentId"]) == ("tui", "allow", "reviewer")
    task, answer = start_task(root)
    thread_id = answer["threadId"]
    assert fake.threads[thread_id]["runs"][0]["status"] == "running"
    injected = fake.inject(thread_id)
    assert injected["status"] == "failed" and injected["refusal"]["code"] == "nabla_thread_reserved"
    fake.finish(thread_id)
    tasks.revoke_connection(task["connection"])
    carried = fake.continuation(thread_id)
    assert carried["status"] == "failed" and carried["refusal"] == {"code": "nabla_caller_closed",
                                                                    "message": "The connection for this task was revoked."}


# ── `nabla engine threads` ───────────────────────────────────────────────────
class _Api:
    """`cli_api.Client` 의 자리 - 같은 메서드로 이 앱을 주인의 토큰으로 부른다."""

    def __init__(self, client: TestClient):
        self.client = client
        self.calls: list[str] = []

    def get(self, path: str):
        self.calls.append(path)
        answer = self.client.get(path, headers=TOKEN)
        if answer.status_code >= 400:
            raise cli_api.ApiError(answer.status_code, str(answer.json().get("detail")))
        return answer.json()

    def close(self) -> None:
        pass


def test_the_cli_lists_the_conversations_nabla_started(client, world, monkeypatch, capsys):
    root, fake = world
    thread_id = start_tui(client).json()["threadId"]
    task, answer = start_task(root)
    api = _Api(client)
    monkeypatch.setattr(cli_api, "Client", lambda *args, **kwargs: api)
    assert cli.main(["engine", "threads"]) == 0
    out = capsys.readouterr().out
    assert thread_id in out and answer["threadId"] in out and f"Task {task['id']}" in out and "Terminal" in out
    assert cli.main(["engine", "threads", "list", "--caller", "task", "--json"]) == 0
    listed = json.loads(capsys.readouterr().out)["threads"]
    assert [row["threadId"] for row in listed] == [answer["threadId"]]
    assert api.calls == ["/api/engine/threads", "/api/engine/threads?caller=task"]


def test_the_cli_says_when_the_server_is_not_running(world, monkeypatch, capsys):
    class Offline:
        def get(self, path):
            raise cli_api.ServerUnavailable("Nabla server is not reachable at http://127.0.0.1:1")

        def close(self):
            pass

    monkeypatch.setattr(cli_api, "Client", lambda *args, **kwargs: Offline())
    assert cli.main(["engine", "threads"]) == 2
    assert capsys.readouterr().err.strip() == "✗ Nabla server is not reachable at http://127.0.0.1:1 — start Nabla first"


def test_the_record_store_lives_under_the_inbox_folder(world):
    root, _ = world
    assert engine_threads.records_dir() == root / "inbox" / "engine-threads"
