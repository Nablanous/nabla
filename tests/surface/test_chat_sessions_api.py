"""D29 검증: 대화 보관함의 읽기 · 지우기 라우트 + backend.sessions 의 저장 규칙 ↔ CLI 상호운용.

새 대화를 열고 통째로 저장하던 라우트(`POST` · `PUT /api/chat/sessions`)는 Nabla 의 채팅 턴과 함께 D651 3단계에 걷었다 - 대화 문서는 저장소 함수
(`sessions.save_doc`)로 쓰고 라우트로 읽는다. 그 라우트만의 판정(모르는 권한 칸의 400 · 칸을 싣지 않은 본문)은 라우트와 함께 걷혔다.
"""
from __future__ import annotations

import json

import pytest
from httpx import ASGITransport, AsyncClient

from backend import sessions, storage
from backend.main import create_app

from _paths import REPO_ROOT


@pytest.fixture(autouse=True)
def isolated_data_root(tmp_path, monkeypatch):
    monkeypatch.setenv("NABLA_ROOT", str(tmp_path))


@pytest.fixture
def app(tmp_path):
    import shutil

    real_registry = REPO_ROOT / "registry"
    shutil.copytree(real_registry, tmp_path / "registry")
    (tmp_path / "structures").mkdir(parents=True, exist_ok=True)
    return create_app()


async def _c(app):
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://t")


def _save(sid=None, **over):
    """대화 문서 하나를 저장소 함수로 쓴다 — 지운 통째 저장 라우트의 몸 그대로다. 저장한 문서의 요약을 돌려준다."""
    return sessions.summary(sessions.save_doc({**_doc(**over), "id": sid or sessions.new_session_id()}))


def _doc(**over):
    d = {
        "history": [["질문", "답변"]],
        "messages": [{"role": "user", "text": "질문"},
                     {"role": "assistant", "text": "답변", "run_id": "r1"}],
        "structure": None, "project": "default",
        "model": {"id": "claude-code", "submodel": "claude-fable-5"},
        "effort": "high",
    }
    d.update(over)
    return d


# ── REST CRUD ────────────────────────────────────────────────────────
async def test_a_saved_chat_reads_back_whole_and_its_summary_has_no_body(app):
    async with await _c(app) as c:
        sid = sessions.new_session_id()
        assert sid and "/" not in sid

        summ = _save(sid)
        assert summ["id"] == sid and summ["title"] == "질문" and summ["turns"] == 1
        assert "messages" not in summ and "history" not in summ  # 요약엔 본문 없음

        full = (await c.get(f"/api/chat/sessions/{sid}")).json()
        assert full["history"] == [["질문", "답변"]]
        assert full["messages"][1] == {"role": "assistant", "text": "답변", "run_id": "r1"}
        assert full["model"] == {"id": "claude-code", "submodel": "claude-fable-5"}
        assert full["effort"] == "high" and full["auto"] is False


async def test_list_newest_first_and_summary_only(app):
    async with await _c(app) as c:
        import os

        a = _save(messages=[{"role": "user", "text": "A"}])["id"]
        b = _save(messages=[{"role": "user", "text": "B"}])["id"]
        os.utime(sessions.sessions_dir() / f"{a}.json", (1, 1))  # 같은 틱 mtime 동률 방지
        rows = (await c.get("/api/chat/sessions")).json()["sessions"]
        assert [r["id"] for r in rows] == [b, a]
        assert all("messages" not in r for r in rows)


async def test_message_timestamps_roundtrip_without_changing_legacy_messages(app):
    messages = [
        {"role": "user", "text": "Old question"},
        {"role": "assistant", "text": "Old answer"},
        {"role": "user", "text": "New question", "timestamp": "2026-10-26T02:00:00.000Z"},
        {"role": "assistant", "text": "New answer", "timestamp": "2026-10-26T11:01:00+09:00", "speaker": "del"},
    ]
    async with await _c(app) as c:
        sid = _save(messages=messages)["id"]
        full = (await c.get(f"/api/chat/sessions/{sid}")).json()
        assert full["messages"] == messages


async def test_question_ids_and_reply_links_roundtrip(app):
    """다시 연 대화가 앞 대화를 실을 때 답을 제 질문에 붙이는 칸(D535) — 질문의 `id` 와 답의 `reply_to` 가 저장 · 다시 읽기를 지난다. 다른 줄의 칸(질문의
    `reply_to` · 답의 `id`)과 꼴이 틀린 값은 버린다. 칸이 없는 옛 기록은 그대로다."""
    messages = [
        {"role": "user", "text": "A", "id": "m_0123456789abcdef"},
        {"role": "user", "text": "B", "id": "m_fedcba9876543210", "reply_to": "m_0123456789abcdef"},
        {"role": "assistant", "text": "answer B", "run_id": "r2", "reply_to": "m_fedcba9876543210", "id": "m_x"},
        {"role": "assistant", "text": "answer A", "run_id": "r3", "reply_to": "m_0123456789abcdef"},
        {"role": "user", "text": "bad ids", "id": "../../etc"},
        {"role": "assistant", "text": "bad link", "reply_to": 42},
        {"role": "user", "text": "old question"},
    ]
    async with await _c(app) as c:
        sid = _save(messages=messages)["id"]
        full = (await c.get(f"/api/chat/sessions/{sid}")).json()
    assert full["messages"] == [
        {"role": "user", "text": "A", "id": "m_0123456789abcdef"},
        {"role": "user", "text": "B", "id": "m_fedcba9876543210"},
        {"role": "assistant", "text": "answer B", "run_id": "r2", "reply_to": "m_fedcba9876543210"},
        {"role": "assistant", "text": "answer A", "run_id": "r3", "reply_to": "m_0123456789abcdef"},
        {"role": "user", "text": "bad ids"},
        {"role": "assistant", "text": "bad link"},
        {"role": "user", "text": "old question"},
    ]


@pytest.mark.parametrize("timestamp", [None, True, 42, {}, [], "", "not a date", "2026-10-26", "2026-13-26T11:00:00Z", "T" * 41])
def test_invalid_message_timestamps_are_ignored(timestamp):
    doc = sessions.sanitize_doc({"messages": [{"role": "user", "text": "Question", "timestamp": timestamp}]})
    assert doc["messages"] == [{"role": "user", "text": "Question"}]


async def test_delete_and_404(app):
    async with await _c(app) as c:
        sid = _save()["id"]
        assert (await c.delete(f"/api/chat/sessions/{sid}")).json()["ok"] is True
        assert (await c.get(f"/api/chat/sessions/{sid}")).status_code == 404
        assert (await c.delete(f"/api/chat/sessions/{sid}")).status_code == 404
        assert (await c.get("/api/chat/sessions/nope")).status_code == 404


async def test_a_save_sanitizes_bad_fields(app):
    async with await _c(app) as c:
        sid = _save(
            history=[["q", "a"], "쓰레기", [1, 2, 3]],
            messages=[{"role": "user", "text": "q"}, {"role": "system", "text": "x"},
                      {"role": "assistant"}, "쓰레기"],
            effort="x" * 30, model={"id": 42},  # effort 는 모델별 자유값 — 형태(str·≤20자)만 검증
        )["id"]
        full = (await c.get(f"/api/chat/sessions/{sid}")).json()
        assert full["history"] == [["q", "a"]]
        assert full["messages"] == [{"role": "user", "text": "q"}]
        assert full["effort"] is None and full["model"] is None


async def test_mode_agent_fields_roundtrip(app):
    """D34: 웹 4모드(mode)·선택 에이전트(agent)가 세션 문서·요약 양쪽으로 왕복한다."""
    async with await _c(app) as c:
        summ = _save(mode="agent", agent="phi")
        sid = summ["id"]
        assert summ["mode"] == "agent" and summ["agent"] == "phi"  # summary 에 포함
        full = (await c.get(f"/api/chat/sessions/{sid}")).json()
        assert full["mode"] == "agent" and full["agent"] == "phi"
        rows = (await c.get("/api/chat/sessions")).json()["sessions"]
        assert rows[0]["mode"] == "agent" and rows[0]["agent"] == "phi"

        # nabla 모드 왕복 + agent 미지정
        _save(sid, mode="nabla", agent=None)
        full2 = (await c.get(f"/api/chat/sessions/{sid}")).json()
        assert full2["mode"] == "nabla" and full2["agent"] is None

        # 알 수 없는 mode·빈 agent 는 버려진다(형태 강제)
        _save(sid, mode="weird", agent="")
        full3 = (await c.get(f"/api/chat/sessions/{sid}")).json()
        assert full3["mode"] is None and full3["agent"] is None


async def test_empty_session_not_archived(app):
    async with await _c(app) as c:
        sid = _save(history=[], messages=[])["id"]
        assert (await c.get(f"/api/chat/sessions/{sid}")).status_code == 404


# ── 저장소 단위 동작 ─────────────────────────────────────────────────
def test_prune_keeps_newest(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "runs_dir", lambda: tmp_path)
    monkeypatch.setattr(sessions, "SESSIONS_KEEP", 3)
    for i in range(5):
        sessions.save_doc(_doc(id=f"s-{i}", messages=[{"role": "user", "text": f"q{i}"}]))
    assert len(list((tmp_path / "chat" / "sessions").glob("*.json"))) == 3


def test_corrupt_file_skipped(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "runs_dir", lambda: tmp_path)
    sessions.save_doc(_doc(id="s-ok"))
    (sessions.sessions_dir() / "s-bad.json").write_text("{파손", encoding="utf-8")
    assert [d["id"] for d in sessions.list_docs()] == ["s-ok"]
    assert sessions.load_doc("s-bad") is None


def test_path_escape_rejected(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "runs_dir", lambda: tmp_path)
    assert sessions.load_doc("../evil") is None
    assert sessions.delete_doc("..\\evil") is False


def test_cli_save_preserves_web_messages(tmp_path, monkeypatch):
    """CLI(messages 미기록)가 웹 세션을 덮어써도 웹 트랜스크립트는 보존된다."""
    monkeypatch.setattr(storage, "runs_dir", lambda: tmp_path)
    sessions.save_doc(_doc(id="s-web"))
    # CLI 식 저장 — messages 없는 doc (같은 id, history 만 갱신)
    sessions.save_doc({"id": "s-web", "history": [["질문", "답변"], ["추가", "답2"]]})
    d = sessions.load_doc("s-web")
    assert len(d["history"]) == 2
    assert d["messages"] and d["messages"][0]["text"] == "질문"  # 보존됨


# ── CLI 상호운용 ─────────────────────────────────────────────────────
def _chat_state(**over):
    st = {"structure": "solo", "model": {"id": "claude-code", "submodel": None},
          "effort": None, "auto": False, "plan": False, "mock": True, "workspace": None,
          "project": "default", "history": [],
          "session": {"turns": 0, "calls": 0, "tokens": 0, "cost": 0.0},
          "session_id": "s-cli", "last_run": None}
    st.update(over)
    return st


def test_title_stable_from_messages_not_sliding_history(tmp_path, monkeypatch):
    """9턴+ 세션: history 는 8쌍 슬라이딩이라 제목이 드리프트하면 안 됨 — messages 첫 질문이 진실."""
    monkeypatch.setattr(storage, "runs_dir", lambda: tmp_path)
    msgs = []
    for i in range(10):
        msgs += [{"role": "user", "text": f"질문{i}"}, {"role": "assistant", "text": f"답{i}"}]
    hist = [[f"질문{i}", f"답{i}"] for i in range(2, 10)]  # 슬라이딩 윈도우(첫 질문 탈락)
    d = sessions.save_doc(_doc(id="s-long", history=hist, messages=msgs))
    assert d["title"] == "질문0"


def test_save_no_longer_writes_the_cli_last_session_pointer(tmp_path, monkeypatch):
    """`last_session.json` 은 D108 이 걷어낸 CLI 채팅(`nabla -c`)의 복원 포인터였다 — 읽는 코드가 없어져 쓰지도 않는다(감사 S-21)."""
    monkeypatch.setattr(storage, "runs_dir", lambda: tmp_path)
    sessions.save_doc(_doc(id="s-del"))
    assert not (tmp_path / "chat" / "last_session.json").exists()
    assert sessions.delete_doc("s-del") is True
    assert sessions.load_doc("s-del") is None


def test_web_put_preserves_cli_project(tmp_path, monkeypatch):
    """웹 저장(project 미전송)이 CLI 세션의 project 바인딩을 지우지 않는다."""
    monkeypatch.setattr(storage, "runs_dir", lambda: tmp_path)
    sessions.save_doc(_doc(id="s-proj", project="rocket"))
    sessions.save_doc(_doc(id="s-proj", project=None))  # 웹 PUT 시뮬레이션
    assert sessions.load_doc("s-proj")["project"] == "rocket"


def test_atomic_write_no_tmp_leftover(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "runs_dir", lambda: tmp_path)
    sessions.save_doc(_doc(id="s-atomic"))
    leftovers = list((tmp_path / "chat" / "sessions").glob("*.tmp"))
    assert leftovers == []
    # 파일이 유효 JSON 으로 통째로 존재
    d = json.loads((tmp_path / "chat" / "sessions" / "s-atomic.json").read_text(encoding="utf-8"))
    assert d["id"] == "s-atomic"


def test_workspace_unbind_persists(tmp_path, monkeypatch):
    """채팅 칩의 X(프로젝트 해제)가 세션 파일에 반영된다 — 다음에 열면 일반 세션이어야 한다.

    workspace 를 '항상 보존' 으로 두면 해제가 조용히 무시돼 프로젝트가 되살아난다(D58 재분류).
    """
    from backend import sessions, storage

    monkeypatch.setattr(storage, "runs_dir", lambda: tmp_path / "runs")
    sid = sessions.new_session_id()
    sessions.save_doc({"id": sid, "messages": [{"role": "user", "text": "q"}],
                       "mode": "agent", "agent": "delta", "workspace": "Nabla"})
    assert sessions.load_doc(sid)["workspace"] == "Nabla"

    # 웹이 명시적으로 null 을 보냄 = 해제
    sessions.save_doc({"id": sid, "messages": [{"role": "user", "text": "q"}],
                       "mode": "agent", "agent": "delta", "workspace": None})
    assert sessions.load_doc(sid)["workspace"] is None, "해제가 저장되지 않았다"


def test_workspace_preserved_when_key_absent(tmp_path, monkeypatch):
    """CLI 처럼 workspace 를 모르는 표면이 한 턴 이어가도 귀속은 유지된다(키 부재 = 보존)."""
    from backend import sessions, storage

    monkeypatch.setattr(storage, "runs_dir", lambda: tmp_path / "runs")
    sid = sessions.new_session_id()
    sessions.save_doc({"id": sid, "messages": [{"role": "user", "text": "q"}],
                       "workspace": "Nabla"})
    sessions.save_doc({"id": sid, "history": [["q", "a"]]})   # workspace 키 없음
    assert sessions.load_doc(sid)["workspace"] == "Nabla"


# ── 권한 모드(D520) — 입력창이 고른 단을 대화 문서가 기억한다 ───────────────────────────
async def test_the_permission_mode_roundtrips_and_null_means_default(app):
    async with await _c(app) as c:
        sid = _save(permission="research")["id"]
        assert (await c.get(f"/api/chat/sessions/{sid}")).json()["permission"] == "research"
        # Default 로 되돌리면 null 이다 — 칸을 null 로 실은 저장(키 부재만 보존이다)
        _save(sid, permission=None)
        assert (await c.get(f"/api/chat/sessions/{sid}")).json()["permission"] is None
        old = _save()["id"]                                                          # 권한을 모르는 옛 저장 — 앞 값이 없으니 Default
        assert (await c.get(f"/api/chat/sessions/{old}")).json()["permission"] is None
        # Approve everything 과 에이전트 자기 설정도 대화의 칸이다(owner 결정 2026-10-29)
        for value in ("approve", "agent"):
            _save(sid, permission=value)
            assert (await c.get(f"/api/chat/sessions/{sid}")).json()["permission"] == value


def test_the_permission_mode_survives_a_save_that_does_not_know_it(tmp_path, monkeypatch):
    """권한을 모르는 표면이 한 턴 이어가도(키 부재) 고른 단은 남는다. 파일에 손으로 적힌 모르는 값은 읽을 때 버린다(Default)."""
    monkeypatch.setattr(storage, "runs_dir", lambda: tmp_path / "runs")
    sid = sessions.new_session_id()
    sessions.save_doc({"id": sid, "messages": [{"role": "user", "text": "q"}], "permission": "edits"})
    sessions.save_doc({"id": sid, "history": [["q", "a"]]})             # permission 키 없음
    assert sessions.load_doc(sid)["permission"] == "edits"
    assert sessions.sanitize_doc({"permission": "sudo"})["permission"] is None
    assert sessions.sanitize_doc({"permission": "full"})["permission"] == "full"


# ── OR4b: dynamic_workflow="off" 세션 기록과 재개 게이트 · 후보 why 노출 ─────────────────
def test_session_preserves_dynamic_workflow_off_and_gates_resume(tmp_path, monkeypatch):
    """증거 기반으로 열린 Del 세션은 dynamic_workflow='off' 일 때만 같은 모양의 턴이 재개한다."""
    monkeypatch.setattr(storage, "runs_dir", lambda: tmp_path / "runs")
    sessions.save_doc(_doc(id="s-fanout-off", agent="codex", dynamic_workflow="off"))
    sessions.save_doc(_doc(id="s-default", agent="codex"))
    assert sessions.load_doc("s-fanout-off")["dynamic_workflow"] == "off"
    assert sessions.load_doc("s-default")["dynamic_workflow"] is False
    # 후속 저장에 dynamic_workflow 키가 빠져도 기존 'off' 는 보존된다
    sessions.save_doc({"id": "s-fanout-off", "history": [["질문", "답변"], ["q2", "a2"]]})
    assert sessions.load_doc("s-fanout-off")["dynamic_workflow"] == "off"

    assert sessions.can_resume_session("s-fanout-off", dynamic_workflow="off", agent_id="codex") is True
    assert sessions.can_resume_session("s-fanout-off", dynamic_workflow="off", agent_id="claude") is False
    assert sessions.can_resume_session("s-default", dynamic_workflow="off", agent_id="codex") is False
    assert sessions.can_resume_session("s-missing", dynamic_workflow="off", agent_id="codex") is False
    # 명시/고정 턴(dynamic_workflow=False)은 기존 재개 동작 그대로다
    assert sessions.can_resume_session("s-default", dynamic_workflow=False, agent_id="codex") is True

    # run.json 기록(벤더 resume_token)도 dynamic_workflow='off' 또는 fanout in ('off','none')로 열렸을 때만 재개 허용
    day_dir = tmp_path / "runs" / "2026-10-16"
    r_off = day_dir / "run_r1"
    r_off.mkdir(parents=True)
    (r_off / "run.json").write_text(json.dumps({
        "run_id": "r1",
        "structure": {"graph": {"nodes": [{"id": "agent", "agent_ref": "codex", "dynamic_workflow": "off"}]}},
        "node_executions": [{"node": "agent", "session_token": "vendor-tok-off", "fanout": "off"}],
    }), encoding="utf-8")
    r_on = day_dir / "run_r2"
    r_on.mkdir(parents=True)
    (r_on / "run.json").write_text(json.dumps({
        "run_id": "r2",
        "structure": {"graph": {"nodes": [{"id": "agent", "agent_ref": "codex", "dynamic_workflow": False}]}},
        "node_executions": [{"node": "agent", "session_token": "vendor-tok-on"}],
    }), encoding="utf-8")
    assert sessions.can_resume_session("vendor-tok-off", dynamic_workflow="off", agent_id="codex") is True
    assert sessions.can_resume_session("vendor-tok-off", dynamic_workflow="off", agent_id="claude") is False
    assert sessions.can_resume_session("vendor-tok-on", dynamic_workflow="off", agent_id="codex") is False


# ── 한 대화는 한 에이전트의 것이다(D635) ─────────────────────────────────
ANSWERED = [{"role": "user", "text": "q", "id": "m_1"}, {"role": "assistant", "text": "a", "speaker": "claude", "reply_to": "m_1", "run_id": "r1"}]


def test_a_chat_with_a_finished_turn_keeps_its_agent(tmp_path, monkeypatch):
    """끝난 턴이 있는 대화의 상대는 다른 에이전트로 바뀌지 않는다 — 옛 탭 · 대화 중에 상대를 바꾸는 표면의 저장이 기록의 이름을 바꾸지 못한다. 다른 칸은 그대로 받는다."""
    from backend import sessions, storage

    monkeypatch.setattr(storage, "runs_dir", lambda: tmp_path / "runs")
    sessions.save_doc({"id": "c1", "agent": "claude", "messages": ANSWERED, "permission": "plan"})
    more = [*ANSWERED, {"role": "user", "text": "next", "id": "m_2"}, {"role": "assistant", "text": "b", "speaker": "codex", "reply_to": "m_2"}]
    saved = sessions.save_doc({"id": "c1", "agent": "codex", "messages": more, "permission": "edits"})
    assert saved["agent"] == "claude" and sessions.load_doc("c1")["agent"] == "claude"
    assert sessions.load_doc("c1")["permission"] == "edits" and len(sessions.load_doc("c1")["messages"]) == 4
    assert sessions.save_doc({"id": "c1", "agent": None, "messages": more})["agent"] is None, "빈 값은 바꾸기가 아니다(D34 의 모드 전환)"


def test_a_chat_without_a_finished_turn_takes_the_agent_that_sends(tmp_path, monkeypatch):
    """첫 턴이 실패했거나 `Stopped before starting` 뿐인 대화는 아직 상대가 정해지지 않았다 — 다음에 보낸 상대가 대화의 상대다. 화면의 판정(`movesToNewChat`)과 같다.
    `/` 명령 턴의 답은 끝난 턴이다 — 그 답도 그 대화 상대의 말이다. 옛 이름 `nabla` 는 Del 과 같은 상대다."""
    from backend import sessions, storage

    monkeypatch.setattr(storage, "runs_dir", lambda: tmp_path / "runs")
    sessions.save_doc({"id": "c2", "agent": "claude", "messages": [{"role": "user", "text": "q", "id": "m_1"},
                                                                  {"role": "assistant", "text": "Stopped before starting.", "speaker": "claude", "reply_to": "m_1"}]})
    assert sessions.save_doc({"id": "c2", "agent": "codex", "messages": ANSWERED})["agent"] == "codex"
    sessions.save_doc({"id": "c3", "agent": "claude", "messages": [{"role": "user", "text": "/status", "id": "m_1", "command": True},
                                                                  {"role": "assistant", "text": "ok", "speaker": "claude", "reply_to": "m_1"}]})
    assert sessions.save_doc({"id": "c3", "agent": "codex", "messages": ANSWERED})["agent"] == "claude"
    sessions.save_doc({"id": "c4", "agent": "nabla", "messages": ANSWERED})
    assert sessions.save_doc({"id": "c4", "agent": "del", "messages": ANSWERED})["agent"] == "del"
    assert sessions.answered({"history": [["q", "a"]]}) and not sessions.answered({"messages": [{"role": "user", "text": "q"}]})


async def test_the_chat_it_continues_is_kept_from_the_first_save(app):
    """이어받은 앞 대화는 처음 쓴 값이 남는다 — 그 칸을 모르는 저장(TUI · 옛 탭)이 지우지 못하고, 뒤의 저장이 다른 대화로 바꾸지 못한다. 목록 요약도 싣는다."""
    async with await _c(app) as c:
        _save("c-new", agent="codex", continued_from="c-old")
        assert (await c.get("/api/chat/sessions/c-new")).json()["continued_from"] == "c-old"
        _save("c-new", agent="codex")
        _save("c-new", agent="codex", continued_from="c-other")
        assert (await c.get("/api/chat/sessions/c-new")).json()["continued_from"] == "c-old"
        rows = {row["id"]: row for row in (await c.get("/api/chat/sessions")).json()["sessions"]}
        assert rows["c-new"]["continued_from"] == "c-old"
        _save("c-plain", continued_from="c-plain")
        _save("c-bad", continued_from="a:b")
        for sid in ("c-plain", "c-bad"):
            assert "continued_from" not in (await c.get(f"/api/chat/sessions/{sid}")).json(), "자기 자신 · 꼴이 틀린 id 는 칸이 서지 않는다"


def test_clearing_the_agent_does_not_free_the_chat_for_another_one(tmp_path, monkeypatch):
    """모드 전환(D34)이 `agent` 를 비워도 대화의 주인은 남는다 — 비운 뒤 다른 에이전트로 채우는 저장(TUI 의 에이전트 → 워크플로 → 다른 에이전트)도 주인으로 돌아간다
    (교차 검토 1차 P2). 주인은 저장이 정하는 칸이 아니다."""
    from backend import sessions, storage

    monkeypatch.setattr(storage, "runs_dir", lambda: tmp_path / "runs")
    first = sessions.save_doc({"id": "c5", "agent": "claude", "messages": ANSWERED})
    assert first["owner_agent"] == "claude"
    cleared = sessions.save_doc({"id": "c5", "agent": None, "structure": "crew", "messages": ANSWERED})
    assert cleared["agent"] is None and cleared["owner_agent"] == "claude"
    assert sessions.save_doc({"id": "c5", "agent": "codex", "messages": ANSWERED})["agent"] == "claude"
    assert sessions.save_doc({"id": "c5", "agent": "codex", "owner_agent": "codex", "messages": ANSWERED})["owner_agent"] == "claude"
    assert sessions.load_doc("c5")["owner_agent"] == "claude"


def test_an_old_chat_without_an_owner_is_owned_by_its_agent(tmp_path, monkeypatch):
    """칸이 없는 옛 파일은 고쳐 쓰지 않는다 — 읽을 때 끝난 턴이 있으면 `agent` 가 주인이고, 다음 저장이 그 칸을 더한다."""
    import json

    from backend import sessions, storage

    monkeypatch.setattr(storage, "runs_dir", lambda: tmp_path / "runs")
    path = sessions._session_path("old")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"id": "old", "agent": "claude", "messages": ANSWERED}), encoding="utf-8")
    assert "owner_agent" not in sessions.load_doc("old") and sessions.owner_of(sessions.load_doc("old")) == "claude"
    assert sessions.owner_of({"agent": "claude", "messages": [{"role": "user", "text": "q"}]}) is None
    sessions.save_doc({"id": "old", "agent": None, "messages": ANSWERED})
    saved = sessions.save_doc({"id": "old", "agent": "codex", "messages": ANSWERED})
    assert saved["agent"] == "claude" and saved["owner_agent"] == "claude"
