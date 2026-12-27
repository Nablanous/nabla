"""노드 대화(S11 node-chat) — 재개 열쇠는 기록에 남고, solo 노드에 심기며, 세 국면으로 판정된다. 실 CLI 는 한 번도 안 띄운다."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

import _m2_helpers as H
from backend import node_chat, roster, storage
from backend.executor import team_runner
from backend.executor.adapters.base import AdapterResult
from backend.executor.adapters.mock import MockAdapter
from backend.node_chat import NodeChatError

from _m2_helpers import events_of, make_runner, node, run, team
from _optional import needs


class Sessioned(MockAdapter):
    """호출마다 받은 resume_token 을 기록하고 토큰을 돌려준다 — `test_session_scope` 의 것과 같은 모양."""
    calls: list[tuple[str, str | None]] = []

    def __init__(self, entry):
        super().__init__(entry)
        self.supports_session = True

    async def call(self, prompt, node_spec, workspace_dir, *, resume_token=None, **kw):
        Sessioned.calls.append((node_spec["id"], resume_token))
        res = await super().call(prompt, node_spec, workspace_dir, **kw)
        return AdapterResult(text=res.text, duration=res.duration, tokens=res.tokens,
                             session_token=resume_token or f"tok-{len(Sessioned.calls)}")


class Capturing(MockAdapter):
    """받은 프롬프트를 남긴다 — `context` 모드가 무엇을 붙이는지 본다. 재개는 못 한다(mock 기본)."""
    prompts: list[str] = []

    async def call(self, prompt, node_spec, workspace_dir, **kw):
        Capturing.prompts.append(prompt)
        return await super().call(prompt, node_spec, workspace_dir, **kw)


@pytest.fixture
def runs_at(tmp_path, monkeypatch):
    """`storage.get_run` 이 이 테스트의 run 폴더를 보게 한다 — 대화는 러너가 아니라 기록에서 시작한다."""
    monkeypatch.setattr(storage, "runs_dir", lambda: tmp_path)
    monkeypatch.setattr(storage, "list_models", lambda: list(H.MODELS))
    return tmp_path


# ── 기록 ─────────────────────────────────────────────────────────────────────
def test_pool_instance_chat_uses_the_last_assignees_pinned_harness():
    template = {"id": "worker", "kind": "agent", "is_template": True, "agent_ref": "original",
                "model": {"id": "original-model"}, "transport": "headless", "harness_mode": "isolated",
                "mcp": ["original-tools"], "soul": "original.md", "agent_skills": ["original.md"],
                "repository_context": {"mcp_servers": [{"id": "original-bundle"}]}}
    pinned = {"agent_ref": "pool-agent", "model": {"id": "pool-model"}, "transport": "pty",
              "agent_skills": ["pool.md"], "repository_context": {"mcp_servers": [{"id": "pool-bundle"}]}}
    doc = {"structure": {"graph": {"nodes": [template]}, "repository_pool_overlays": {"worker": {"pool-agent": pinned}}},
           "node_executions": [{"node": "worker#0", "agent_id": "pool-agent", "model_ref": {"id": "pool-model"}, "status": "ok"}]}
    result = node_chat.decide(doc, "worker#0")
    assert result.spec["id"] == "worker#0" and result.spec["agent_ref"] == "pool-agent"
    assert result.spec["repository_context"] == pinned["repository_context"]
    assert result.spec["agent_skills"] == ["pool.md"] and "mcp" not in result.spec and "soul" not in result.spec
    assert result.spec["transport"] == "headless" and result.spec["harness_mode"] == "isolated"
    assert doc["structure"]["graph"]["nodes"][0] == template


def test_the_runner_records_the_session_token_and_cwd(tmp_path):
    """headless 노드의 레코드에 어댑터가 돌려준 토큰과 그 노드의 작업 폴더가 남는다 — run 이 끝나면 세션은 닫히므로 이것이 유일한 열쇠."""
    Sessioned.calls = []
    s = team([node("a", memory="session")], [], "a")
    r = make_runner(s, tmp_path, factory=lambda e: Sessioned(e))
    out = asyncio.run(r.run())
    ex = out["node_executions"][0]
    assert ex["session_token"] == "tok-1"
    assert Path(ex["cwd"]).name.endswith("_a") and Path(ex["cwd"]).is_absolute()
    # 재개를 못 하는 어댑터(mock 기본)는 토큰이 None 이다 — 노드 대화가 `context` 로 내려가는 근거
    out2 = asyncio.run(make_runner(s, tmp_path / "b").run())
    assert out2["node_executions"][0]["session_token"] is None and "cwd" in out2["node_executions"][0]


def test_a_seeded_session_token_resumes_the_solo_node(tmp_path):
    """`TeamRunner(session_tokens={nid: tok})` — 첫 send 부터 그 토큰으로 재개한다(Chat 의 다음 턴)."""
    Sessioned.calls = []
    s = team([node("agent", memory="session")], [], "agent")
    r = make_runner(s, tmp_path, factory=lambda e: Sessioned(e), session_tokens={"agent": "seed-9"})
    out = asyncio.run(r.run())
    assert out["status"] == "completed"
    assert Sessioned.calls == [("agent", "seed-9")]
    assert out["node_executions"][0]["session_token"] == "seed-9"
    # 다른 노드의 토큰은 안 심는다
    Sessioned.calls = []
    asyncio.run(make_runner(s, tmp_path / "b", factory=lambda e: Sessioned(e), session_tokens={"other": "x"}).run())
    assert Sessioned.calls == [("agent", None)]


def test_before_a_run_the_solo_chat_carries_the_nodes_role():
    """`_agent_solo_structure` 가 Build 노드의 역할·파일·하네스 모드·모델·effort 를 싣고, 재개면 세션을 켠다. 준 것만 적는다."""
    from backend.main import _agent_solo_structure

    doc = {"id": "claude", "name": "Claude Code", "runtime": "cli", "engine": {"model_id": "claude-code"}}
    st = _agent_solo_structure("claude", doc, role_prompt="Plan first.", role_file="researcher.md", harness_mode="inherit",
                               model={"id": "claude-code", "submodel": "claude-opus-5", "junk": 1}, effort="low", resume=True)
    n = st["graph"]["nodes"][0]
    assert n["id"] == "agent" and n["agent_ref"] == "claude" and n["transport"] == "headless"
    assert n["role_prompt"] == "Plan first." and n["role_file"] == "researcher.md" and n["harness_mode"] == "inherit"
    assert n["model"] == {"id": "claude-code", "submodel": "claude-opus-5"} and n["effort"] == "low"
    assert n["memory"] == "session" and n["session_scope"] == "node"
    plain = _agent_solo_structure("claude", doc)["graph"]["nodes"][0]
    # memory 는 적지 않는다(S13) — 러너 기본(켜짐)이 첫 턴부터 세션을 켜야 API 에이전트의 기억 파일 토큰이 레코드에 남는다
    assert "memory" not in plain and "model" not in plain and "role_file" not in plain and "harness_mode" not in plain


def test_the_pty_resume_token_is_vendor_specific(tmp_path):
    """pty 노드의 열쇠 — claude 는 `--session-id` uuid, codex 는 rollout 첫 줄의 thread id, hermes 는 None(폴더가 열쇠)."""
    from backend.executor.sessions import resume_token_for

    class Ans:
        def __init__(self, session=None, path=None):
            self.session, self.path = session, path

    uuid = "0ead6e15-f211-445d-9035-244ffacd4f8d"
    assert resume_token_for("claude", Ans(session=uuid), "given-uuid") == "given-uuid"
    assert resume_token_for("claude", Ans(session=uuid), None) == uuid
    assert resume_token_for("claude", Ans(session="not-a-uuid"), None) is None
    roll = tmp_path / "rollout-2026-09-08.jsonl"
    roll.write_text(json.dumps({"type": "session_meta", "payload": {"id": "01a07c95-thread", "cwd": "x"}}) + "\n"
                    + json.dumps({"type": "response_item"}) + "\n", encoding="utf-8")
    assert resume_token_for("codex", Ans(path=roll), None) == "01a07c95-thread"
    assert resume_token_for("codex", Ans(path=tmp_path / "missing.jsonl"), None) is None
    assert resume_token_for("kimi", Ans(session="session_97b4dc30"), None) == "session_97b4dc30"
    assert resume_token_for("hermes", Ans(session="20260908_004724_fd9240"), None) is None
    assert resume_token_for(None, None, None) is None


def test_record_keys_are_a_get_fallback_for_old_runs():
    """옛 run 의 레코드에는 두 키가 없다 — `_resume_token_of` 는 세션·결과가 무엇이든 예외 없이 str 또는 None 을 낸다."""
    class Sess:
        capabilities = {"pty": True}
        resume_token = None
    assert team_runner._resume_token_of(Sess(), None) is None

    class Head:
        capabilities = {"pty": False, "resume": True}
        token = "__last__"
    assert team_runner._resume_token_of(Head(), None) == "__last__"

    class NoResume:
        capabilities = {"pty": False, "resume": False}
        token = "leak"
    assert team_runner._resume_token_of(NoResume(), None) is None


# ── 세 국면 ──────────────────────────────────────────────────────────────────
def test_after_a_run_the_chat_resumes_from_the_recorded_token(runs_at):
    """run 이 끝난 뒤 — 새 HeadlessSession 에 레코드의 토큰을 심어 어댑터가 그 세션을 잇는다(`mode: resume`)."""
    Sessioned.calls = []
    s = team([node("a", memory="session")], [], "a")
    out, r = run(s, runs_at, factory=lambda e: Sessioned(e))
    assert out["node_executions"][0]["session_token"] == "tok-1"
    res = asyncio.run(node_chat.chat(r.run_id, "a", "what did you do?", done=True, adapter_factory=lambda e: Sessioned(e)))
    assert res["mode"] == "resume" and res["ok"] and res["answer"]
    assert Sessioned.calls[-1] == ("a", "tok-1"), "어댑터가 레코드의 토큰으로 재개해야 한다"
    assert res["session_token"] == "tok-1" and res["error"] is None


def test_a_run_without_a_token_falls_back_to_the_last_exchange_as_context(runs_at):
    """토큰이 없으면(재개 못 하는 어댑터) 역할 + 마지막 교환의 꼬리를 맥락으로 붙인 새 호출이다(`mode: context`)."""
    Capturing.prompts = []
    s = team([node("a", "summarise the repo")], [], "a")
    out, r = run(s, runs_at, factory=lambda e: Capturing(e))
    rec = out["node_executions"][0]
    assert rec["session_token"] is None
    res = asyncio.run(node_chat.chat(r.run_id, "a", "why?", done=True, adapter_factory=lambda e: Capturing(e)))
    assert res["mode"] == "context" and res["ok"] and res["answer"]
    p = Capturing.prompts[-1]
    assert "summarise the repo" in p and "[그 일에 대한 사용자의 질문]\nwhy?" in p
    assert (rec["output_raw"] or "")[-40:] in p, "이전 답의 꼬리가 맥락에 있어야 한다"
    assert res["session_token"] is None


def test_a_running_headless_node_refuses_with_a_busy_error(runs_at):
    """headless 노드가 도는 중이면 409 — 러너가 그 세션을 쓰고 있다. run 이 안 끝났으면 done 노드도 같다(루프)."""
    s = team([node("a")], [], "a")
    out, r = run(s, runs_at)
    running = SimpleNamespace(done=asyncio.Event(), runner=SimpleNamespace(pty_session_for=lambda nid: None, node_states={"a": {"state": "running"}}))
    d = node_chat.decide(out, "a", handle=running, done=False)
    assert d.mode == "busy" and "running" in (d.reason or "")
    with pytest.raises(NodeChatError) as ei:
        asyncio.run(node_chat.chat(r.run_id, "a", "hi", manager=SimpleNamespace(handles={r.run_id: running}), done=False,
                                   adapter_factory=lambda e: MockAdapter(e)))
    assert ei.value.status == 409
    later = SimpleNamespace(done=asyncio.Event(), runner=SimpleNamespace(pty_session_for=lambda nid: None, node_states={"a": {"state": "done"}}))
    assert node_chat.decide(out, "a", handle=later, done=False).mode == "busy"
    assert node_chat.decide(out, "a", handle=later, done=True).mode == "context"


def test_a_pty_node_is_typed_into_while_running(runs_at, monkeypatch):
    """pty 노드가 살아 있으면 pane 에 타이핑만 한다(`mode: typed`, 답은 pane 이 보여 준다) — 러너의 리더와 경합하지 않는다."""
    from backend.terminal import inject

    typed: list[tuple[object, str]] = []

    async def fake_type(session, prompt, *, wait_boot=True, refuse=None):
        typed.append((session, prompt))
        return "idle"

    monkeypatch.setattr(inject, "type_prompt", fake_type)
    s = team([node("a")], [], "a")
    out, r = run(s, runs_at)
    term = SimpleNamespace(alive=True)
    live = SimpleNamespace(node_id="a", capabilities={"pty": True, "resume": True}, session=term, resume_token="uuid-1")
    h = SimpleNamespace(done=asyncio.Event(), runner=SimpleNamespace(pty_session_for=lambda nid: live if nid == "a" else None, node_states={"a": {"state": "running"}}))
    res = asyncio.run(node_chat.chat(r.run_id, "a", "change course: use the smaller model", manager=SimpleNamespace(handles={r.run_id: h}), done=False,
                                     adapter_factory=lambda e: MockAdapter(e)))
    # 공개 메서드가 없는 러너(내부 dict 만 있는 것)는 pty 를 못 찾는다 — busy
    h2 = SimpleNamespace(done=asyncio.Event(), runner=SimpleNamespace(_sessions={"k": live}, node_states={}))
    assert node_chat.decide(out, "a", handle=h2, done=False).mode == "busy"
    assert res["mode"] == "typed" and res["answer"] is None and res["session_token"] == "uuid-1"
    assert len(typed) == 1 and typed[0][0] is term
    assert "change course: use the smaller model" in typed[0][1] and "Untrusted feedback" in typed[0][1]
    # 터미널이 죽었으면 살아 있는 pty 가 아니다 → busy
    term.alive = False
    assert node_chat.decide(out, "a", handle=h, done=False).mode == "busy"


@needs("backend.del_quota", "backend.platform_agents")
@pytest.mark.parametrize("model", [None, {"id": "openrouter-api", "submodel": "openai/gpt-6-luna"}], ids=["subscription", "openrouter"])
def test_an_old_del_chat_runs_node_chat_is_refused_before_any_call_whether_del_is_on_or_off(runs_at, monkeypatch, model):
    """D651 3단계 — Nabla 실행기 위의 Del 턴이 없어졌으니 옛 Del 채팅 run 의 노드에는 말을 걸지 않는다. 이음매(`check_resume(run, "node_chat")`)가 비용 문 · 월간 몫
    (D581)보다 먼저 409 로 거절하고, 어댑터를 부르지도 몫 장부를 읽고 쓰지도 않는다 — Del 이 켜져 있어도(예전에는 켜면 실행체에 닿았다) 꺼져 있어도 같다."""
    from backend import del_quota, design_assistant, platform_agents

    out, r = run(team([node("a", **({"model": model} if model else {}))], [], "a"), runs_at)
    recorded = storage.get_run
    monkeypatch.setattr(storage, "get_run", lambda run_id: {**recorded(run_id), "platform_agent": "del"})   # Del 이 시작한 run 의 기록
    monkeypatch.setattr(del_quota, "ledger_path", lambda: (_ for _ in ()).throw(AssertionError("the quota ledger was read")))
    calls: list[str] = []

    class Counting(MockAdapter):
        async def call(self, prompt, node_spec, workspace_dir, **kw):
            calls.append(prompt)
            return await super().call(prompt, node_spec, workspace_dir, **kw)

    for on in (True, False):
        monkeypatch.setattr(platform_agents, "enabled", lambda on=on: on)
        with pytest.raises(NodeChatError) as refused:
            asyncio.run(node_chat.chat(r.run_id, "a", "explain", done=True, adapter_factory=lambda e: Counting(e)))
        assert refused.value.status == 409 and "Del turn from Nabla's old chat" in refused.value.message, on
    assert calls == []
    assert design_assistant.in_process()                                       # Del 이 있는 판의 거절이다(없는 판은 test_assistant_absent_node_chat)


def test_node_chat_is_recorded_in_the_event_log(runs_at):
    """질문·답·mode 가 `events.ndjson` 에 `node_chat` 으로 append 된다 — 러너 없이, `ts` 는 러너의 것과 같은 ISO UTC."""
    s = team([node("a")], [], "a")
    out, r = run(s, runs_at)
    before = len(events_of(r))
    res = asyncio.run(node_chat.chat(r.run_id, "a", "explain", done=True, adapter_factory=lambda e: MockAdapter(e)))
    evs = events_of(r)
    assert len(evs) == before + 1
    last = evs[-1]
    assert last["event"] == "node_chat" and last["node"] == "a" and last["mode"] == "context"
    assert last["message"] == "explain" and last["answer"] == res["answer"] and last["ok"] is True and last["error"] is None
    assert last["ts"].endswith("Z") and "T" in last["ts"] and last["ts"] == res["ts"]   # 응답과 같은 값 — 화면 dedupe 의 열쇠
    assert "structure" not in last
    # run.json 은 다시 쓰지 않는다
    assert storage.get_run(r.run_id)["node_executions"] == out["node_executions"]


def test_adapter_and_roster_failures_are_answers_not_500s(runs_at, monkeypatch):
    """어댑터가 던지거나 타임아웃이면 `ok: false · error`; 로스터에서 에이전트를 지웠어도 대화는 선다(manifest None)."""
    class Exploding(MockAdapter):
        async def call(self, prompt, node_spec, workspace_dir, **kw):
            raise RuntimeError("boom")

    s = team([node("a", agent_ref="ghost")], [], "a")
    monkeypatch.setattr(roster, "get_agent", lambda aid: (_ for _ in ()).throw(KeyError(aid)))
    out, r = run(s, runs_at)
    res = asyncio.run(node_chat.chat(r.run_id, "a", "hi", done=True, adapter_factory=lambda e: Exploding(e)))
    assert res["ok"] is False and res["error"].startswith("adapter: RuntimeError") and res["answer"] is None and res["logged"] is True
    # 타임아웃 — 대화 전용 상한이 있고(무제한 노드도) asyncio.wait_for 가 거둔다
    class Slow(MockAdapter):
        async def call(self, prompt, node_spec, workspace_dir, **kw):
            await asyncio.sleep(0.3)
            return await super().call(prompt, node_spec, workspace_dir, **kw)

    monkeypatch.setattr(node_chat, "TIMEOUT_GRACE", 0.0)
    monkeypatch.setattr(node_chat, "MAX_TIMEOUT", 0.05)
    monkeypatch.setattr(node_chat, "MIN_TIMEOUT", 0.01)
    s2 = team([node("b", timeout_seconds=None)], [], "b")       # `null` = 러너에선 무제한
    out2, r2 = run(s2, runs_at)
    assert node_chat.chat_timeout(node_chat.find_spec(out2, "b")) == 0.05
    res2 = asyncio.run(node_chat.chat(r2.run_id, "b", "hi", done=True, adapter_factory=lambda e: Slow(e)))
    assert res2["ok"] is False and res2["error"].startswith("timeout")


def test_a_failed_event_append_or_a_typing_error_does_not_lose_the_answer(runs_at, monkeypatch):
    """기록 실패는 답을 죽이지 않고(`logged: False`), 타이핑이 던지면 `ok: false · error: terminal: …` 이다 — 둘 다 500 이 아니다."""
    from backend.terminal import inject

    s = team([node("a")], [], "a")
    out, r = run(s, runs_at)
    real_append = node_chat.append_event
    monkeypatch.setattr(node_chat, "append_event", lambda run_dir, event: False)
    res = asyncio.run(node_chat.chat(r.run_id, "a", "hi", done=True, adapter_factory=lambda e: MockAdapter(e)))
    assert res["ok"] is True and res["answer"] and res["logged"] is False
    monkeypatch.setattr(node_chat, "append_event", real_append)      # undo() 는 runs_at 의 패치까지 되돌린다 — 되돌리지 않고 다시 심는다

    async def boom(session, prompt, *, wait_boot=True, refuse=None):
        raise RuntimeError("pane is gone")

    monkeypatch.setattr(inject, "type_prompt", boom)
    live = SimpleNamespace(node_id="a", capabilities={"pty": True, "resume": True}, session=SimpleNamespace(alive=True), resume_token="u-1")
    h = SimpleNamespace(done=asyncio.Event(), runner=SimpleNamespace(pty_session_for=lambda nid: live, node_states={"a": {"state": "running"}}))
    res2 = asyncio.run(node_chat.chat(r.run_id, "a", "hi", manager=SimpleNamespace(handles={r.run_id: h}), done=False,
                                      adapter_factory=lambda e: MockAdapter(e)))
    assert res2["mode"] == "typed" and res2["ok"] is False
    assert res2["error"] == "Could not send message. Try again."
    assert "RuntimeError" not in res2["error"] and "pane is gone" not in res2["error"]
    assert res2["session_token"] is None                                  # 실패한 턴의 토큰은 안 싣는다


def test_chat_timeout_is_bounded_on_both_sides():
    """`null` 은 대화 전용 상한, 0·음수는 아래로, 해석 불가 문자열은 기본 300, 큰 값은 위로 막는다."""
    assert node_chat.chat_timeout({"timeout_seconds": None}) == node_chat.MAX_TIMEOUT
    assert node_chat.chat_timeout({}) == node_chat.DEFAULT_TIMEOUT
    assert node_chat.chat_timeout({"timeout_seconds": 0}) == node_chat.MIN_TIMEOUT
    assert node_chat.chat_timeout({"timeout_seconds": -1}) == node_chat.MIN_TIMEOUT
    assert node_chat.chat_timeout({"timeout_seconds": "x"}) == node_chat.DEFAULT_TIMEOUT
    assert node_chat.chat_timeout({"timeout_seconds": 10_000}) == node_chat.MAX_TIMEOUT
    assert node_chat.chat_timeout({"timeout_seconds": 42}) == 42.0


def test_terminal_run_statuses_are_the_shared_set():
    """종결 run status 어휘는 main 과 node_chat 이 storage 의 한 집합을 본다 — 두 벌이면 갈라진다(노드 status 의 timeout·error 는 다른 축, 불변식 6)."""
    from backend import main as main_mod

    assert node_chat.TERMINAL_RUN_STATUSES is storage.DONE_RUN_STATUSES is main_mod._DONE_RUN_STATUSES
    assert "aborted_budget" in node_chat.TERMINAL_RUN_STATUSES and "timeout" not in node_chat.TERMINAL_RUN_STATUSES


def test_latest_chat_token_widens_the_tail_when_one_line_is_bigger_than_it(tmp_path, monkeypatch):
    """답 전문이 꼬리보다 큰 턴이 뒤에 붙어도 앞 턴의 토큰을 찾는다 — 조용히 레코드 토큰으로 강등되지 않는다."""
    monkeypatch.setattr(node_chat, "EVENT_TAIL_BYTES", 512)
    assert node_chat.append_event(tmp_path, {"event": "node_chat", "node": "a", "mode": "resume", "ok": True, "session_token": "tok-9"})
    assert node_chat.append_event(tmp_path, {"event": "node_chat", "node": "b", "mode": "context", "ok": True, "answer": "x" * 4_000})
    assert node_chat.latest_chat_token(tmp_path, "a") == "tok-9"
    assert node_chat.latest_chat_token(tmp_path, "b") is None            # 토큰 없는 context 턴은 후보가 아니다


def test_a_context_turn_on_a_resumable_adapter_seeds_the_next_turn(runs_at):
    """run 이 토큰을 못 남긴 노드라도 어댑터가 재개 가능하면 context 턴의 새 세션 토큰이 다음 턴을 잇는다."""
    Sessioned.calls = []
    s = team([node("a")], [], "a")
    out, r = run(s, runs_at)                                   # mock 기본 — 레코드 토큰 None
    assert out["node_executions"][0]["session_token"] is None
    one = asyncio.run(node_chat.chat(r.run_id, "a", "first?", done=True, adapter_factory=lambda e: Sessioned(e)))
    assert one["mode"] == "context" and one["session_token"] == "tok-1"
    two = asyncio.run(node_chat.chat(r.run_id, "a", "second?", done=True, adapter_factory=lambda e: Sessioned(e)))
    assert two["mode"] == "resume" and Sessioned.calls[-1] == ("a", "tok-1")


def test_a_second_node_chat_message_resumes_from_the_previous_turns_token(runs_at):
    """대화 턴이 토큰을 갱신하면 다음 턴은 레코드가 아니라 마지막 `node_chat` 의 토큰으로 잇는다 — 첫 질문 뒤에서 이어진다."""
    class Rolling(Sessioned):
        async def call(self, prompt, node_spec, workspace_dir, *, resume_token=None, **kw):
            Sessioned.calls.append((node_spec["id"], resume_token))
            res = await MockAdapter.call(self, prompt, node_spec, workspace_dir, **kw)
            return AdapterResult(text=res.text, duration=res.duration, tokens=res.tokens, session_token=f"tok-{len(Sessioned.calls)}")

    Sessioned.calls = []
    s = team([node("a", memory="session")], [], "a")
    out, r = run(s, runs_at, factory=lambda e: Rolling(e))
    assert out["node_executions"][0]["session_token"] == "tok-1"
    one = asyncio.run(node_chat.chat(r.run_id, "a", "first?", done=True, adapter_factory=lambda e: Rolling(e)))
    assert one["mode"] == "resume" and one["session_token"] == "tok-2" and Sessioned.calls[-1] == ("a", "tok-1")
    two = asyncio.run(node_chat.chat(r.run_id, "a", "second?", done=True, adapter_factory=lambda e: Rolling(e)))
    assert Sessioned.calls[-1] == ("a", "tok-2"), "둘째 턴은 첫 대화 턴의 토큰으로 이어야 한다"
    assert two["session_token"] == "tok-3"
    assert node_chat.latest_chat_token(Path(r.run_dir), "a") == "tok-3"


def test_unknown_run_or_node_is_a_404(runs_at):
    with pytest.raises(NodeChatError) as ei:
        asyncio.run(node_chat.chat("nope", "a", "hi", done=True))
    assert ei.value.status == 404
    s = team([node("a")], [], "a")
    _out, r = run(s, runs_at)
    with pytest.raises(NodeChatError) as ei2:
        asyncio.run(node_chat.chat(r.run_id, "zzz", "hi", done=True, adapter_factory=lambda e: MockAdapter(e)))
    assert ei2.value.status == 404


def test_context_prompt_keeps_the_role_and_trims_the_tails():
    spec = {"id": "a", "role_prompt": "You are the researcher."}
    rec = {"prompt_composed": "q" * 5_000, "output_raw": "a" * 10_000}
    p = node_chat.context_prompt(spec, rec, "and then?")
    assert p.startswith("You are the researcher.")
    assert p.count("q") == node_chat.CONTEXT_PROMPT_TAIL and p.count("a") >= node_chat.CONTEXT_OUTPUT_TAIL
    assert p.endswith("[그 일에 대한 사용자의 질문]\nand then?")
    assert node_chat.context_prompt({"id": "a"}, None, "hi").startswith("[그 일에 대한 사용자의 질문]")
