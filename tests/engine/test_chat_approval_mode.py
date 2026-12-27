"""Chat 의 Approve everything 과 승인 결정의 감사(D520 · owner 결정 2026-10-29).

잠그는 것:
  ① 승인 대기열이 한 run 을 `all` 로 묶으면(`ApprovalQueue.bind_run`) 전역 정책이 무엇이든 그 run 의 행동은 모두 승인을 기다리고, 다른 run 은 종전대로다.
     묶음은 좁히기만 한다(`all` 밖의 값은 거절) · run 이 끝나면 풀린다.
  ② 결정마다 감사 칸이 선다 — 승인 id · 대화 · 결정 · 주체의 종류와 비밀 아닌 식별자 · 출발 IP · 시각. 토큰 값은 어디에도 없다. 토큰 승인도 그대로 된다.
  ③ 러너의 좁힘은 그 인스턴스에만 걸리고(`TeamRunner.tighten_approvals`) 정적 정책 읽기는 그대로다.
  ④ `RunManager.start(approval_mode="all")` 이 대기열에 run 을 묶고 러너를 좁히며, run.json 에 `approval_mode` 를 남기고, 끝나면 묶음을 푼다.
"""
from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest
from fastapi import FastAPI

from backend import approvals_api, audit, storage
from backend.approvals import ApprovalQueue, now
from backend.executor import team_runner
from backend.executor.team_runner import TeamRunner
from backend.run_manager import RunManager
from _m2_helpers import MODELS
from _teams import pipeline

CONVERSATION = "20261029-120000-ab12"


def _queue(mode: str = "none") -> ApprovalQueue:
    policy = {"mode": mode, "categories": {"delete": True, "external_send": True, "payment": True, "credential_use": True},
              "rules": [], "timeout_sec": 60}
    return ApprovalQueue(policy_loader=lambda: dict(policy))


READ = {"source": "claude", "tool": "Read", "paths": ["notes.md"]}


async def test_a_run_bound_to_all_waits_for_every_action_even_with_approvals_off():
    q = _queue("none")
    assert q.request(dict(READ), run_id="run-a")["state"] == "allowed"           # 전역 정책이 꺼져 있으면 종전대로 허락
    q.bind_run("run-a", mode="all", conversation=CONVERSATION)
    record = q.request(dict(READ), run_id="run-a", node="agent")
    assert record["state"] == "pending" and record["policy_mode"] == "all" and record["conversation"] == CONVERSATION
    assert q.request(dict(READ), run_id="run-b")["state"] == "allowed"            # 다른 run 은 그대로다
    q.release_run("run-a")
    assert q.request(dict(READ), run_id="run-a")["state"] == "allowed"            # 끝나면 풀린다
    q.close()


async def test_binding_only_narrows_and_a_conversation_alone_keeps_the_policy():
    q = _queue("all")
    for wider in ("auto", "none", "everything"):
        with pytest.raises(ValueError):
            q.bind_run("run-a", mode=wider)
    q.bind_run("run-c", conversation=CONVERSATION)                               # Chat 의 run — 정책은 그대로(전역 all), 대화 id 만 실린다
    record = q.request(dict(READ), run_id="run-c")
    assert record["state"] == "pending" and record["conversation"] == CONVERSATION
    q.close()


async def test_rebinding_a_run_never_loosens_it():
    """다시 묶어도 앞의 제한은 풀리지 않는다(PR #285 6차 리뷰) — 대화 id 만 실은 두 번째 묶음이 `all` 을 덮어써 지우면 전역 정책이 Off 일 때 그 run 의 요청이
    그냥 허락된다. 칸은 합쳐지기만 한다."""
    q = _queue("none")
    q.bind_run("run-a", mode="all")
    q.bind_run("run-a", conversation=CONVERSATION)
    assert q._runs["run-a"] == {"mode": "all", "conversation": CONVERSATION}
    assert q.request(dict(READ), run_id="run-a")["state"] == "pending"
    q.close()


async def test_every_decision_records_who_decided_from_where(monkeypatch):
    seen = []
    monkeypatch.setattr(audit, "record", lambda kind, summary, **kw: seen.append({"kind": kind, **kw}) or {})
    q = _queue("none")
    q.bind_run("run-a", mode="all", conversation=CONVERSATION)
    pending = q.request(dict(READ), run_id="run-a", node="agent")
    proof = {"by": "token", "proof": "token", "session": None, "at": now(), "actor_kind": "token", "actor_id": "api-token", "ip": "10.1.2.3"}
    decided = q.resolve(pending["id"], "allow", proof)
    assert decided["state"] == "allowed"                                         # 토큰으로도 승인된다(owner 결정 — 문을 좁히지 않는다)
    assert {k: decided["decision"][k] for k in ("by", "actor_kind", "actor_id", "ip")} == {
        "by": "token", "actor_kind": "token", "actor_id": "api-token", "ip": "10.1.2.3"}
    entry = seen[-1]
    assert entry["kind"] == "approval_decided" and entry["decision"] == "allowed"
    assert {k: entry[k] for k in ("approval_id", "conversation", "actor_kind", "actor_id", "ip", "run_id")} == {
        "approval_id": pending["id"], "conversation": CONVERSATION, "actor_kind": "token", "actor_id": "api-token",
        "ip": "10.1.2.3", "run_id": "run-a"}
    q.close()


@pytest.mark.parametrize("auth,want", [
    ({"kind": "session", "session": "0123456789abcdef"}, ("session", "01234567")),
    ({"kind": "token"}, ("token", "api-token")),
    ({"kind": "tailnet", "login": "owner@example.com"}, ("tailnet", "owner@example.com")),
    ({"kind": "account", "user_id": "usr_00000000000000000000000000000001"}, ("account", "usr_00000000000000000000000000000001")),
])
def test_the_decider_is_named_without_secrets(auth, want):
    """승인 · 거부 문이 `proof` 에 더하는 칸 — 종류 · 비밀 아닌 식별자 · TCP 상대 IP. 세션은 앞 8자뿐이고 토큰은 이름표뿐이다."""
    got = approvals_api._decider(dict(auth), SimpleNamespace(host="192.0.2.7"))
    assert (got["actor_kind"], got["actor_id"], got["ip"]) == (*want, "192.0.2.7")
    assert "0123456789abcdef" not in json.dumps(got)


def test_the_audit_ledger_keeps_the_approval_id_but_still_masks_other_hex(tmp_path):
    ident = "0123456789abcdef0123456789abcdef"
    stray = "f" * 40
    _, _, doc = audit._prepare_record("approval_decided", f"Bash {stray}: allowed", actor={"type": "token", "id": "api-token"},
                                      decision="allowed", policy={"mode": "none"}, data_root=tmp_path, approval_id=ident,
                                      conversation=CONVERSATION, actor_kind="token", actor_id="api-token", ip="192.0.2.7")
    assert doc["approval_id"] == ident and doc["conversation"] == CONVERSATION and doc["ip"] == "192.0.2.7"
    assert stray not in doc["summary"]                                           # 다른 긴 hex 는 여전히 가린다
    _, _, odd = audit._prepare_record("approval_decided", "x", policy={"mode": "none"}, data_root=tmp_path, approval_id=stray)
    assert odd.get("approval_id") != stray                                       # 승인 id 꼴이 아니면 되살리지 않는다


def test_tightening_is_per_runner_and_leaves_the_static_policy_alone(monkeypatch):
    monkeypatch.setattr(TeamRunner, "_approval_policy", staticmethod(lambda: {"mode": "none", "timeout_sec": 5}))
    runner = TeamRunner.__new__(TeamRunner)
    other = TeamRunner.__new__(TeamRunner)
    runner.tighten_approvals()
    assert runner._approval_policy() == {"mode": "all", "timeout_sec": 5} and runner.approval_mode == "all"
    assert other._approval_policy()["mode"] == "none" and TeamRunner._approval_policy()["mode"] == "none"


async def test_a_run_of_many_nodes_reads_the_policy_less_often_and_still_obeys_a_tighter_one(monkeypatch):
    """노드가 많은 run 은 승인 정책을 노드마다 새로 읽지 않는다(D851) - 그래도 사람이 전역 정책을 조인 것은 잠깐 안에, 이 run 을 좁힌 것은 바로 걸린다."""
    saved, clock, asked = {"mode": "none", "timeout_sec": 5}, [100.0], []
    monkeypatch.setattr(TeamRunner, "_approval_policy", staticmethod(lambda: dict(saved)))
    monkeypatch.setattr(team_runner, "time", SimpleNamespace(monotonic=lambda: clock[0]))

    async def approval_request(action, **_):
        asked.append(action["tool"])
        return {"state": "denied"}

    def big_run():
        runner = TeamRunner.__new__(TeamRunner)
        runner.many, runner._read_once = True, {}
        runner.run_id, runner.run_dir, runner.approval_request = "run-a", None, approval_request
        return runner

    async def allowed(runner):
        return (await runner._ask_permission(dict(READ), {"id": "a"}, 1))["state"] == "allowed"

    runner, other = big_run(), big_run()
    assert await allowed(runner) and await allowed(other) and asked == []
    saved["mode"] = "all"
    clock[0] += team_runner.APPROVALS_FRESH_S + 0.01
    assert not await allowed(runner) and asked == ["Read"]                        # 전역 정책을 조였다
    saved["mode"] = "none"
    clock[0] += team_runner.APPROVALS_FRESH_S + 0.01
    assert await allowed(runner) and await allowed(other)
    runner.tighten_approvals()                                                    # 시계가 그대로여도 이 run 은 바로 묻는다
    assert not await allowed(runner) and await allowed(other)


@pytest.fixture
def manager(tmp_path, monkeypatch):
    from backend.executor.adapters.mock import MockAdapter

    monkeypatch.setattr(storage, "runs_dir", lambda: tmp_path / "host-runs")
    monkeypatch.setenv("NABLA_MOCK", "1")
    app = FastAPI()
    app.state.bg_tasks = set()
    app.state.adapter_factory = lambda entry: MockAdapter(entry)
    return RunManager(app)


async def test_the_manager_binds_tightens_records_and_releases(manager):
    """실제 러너(가짜 어댑터)로 돈다 — 도구를 하나하나 볼 수 없는 실행체는 노드 시작부터 승인을 기다리므로(`node_needs_approval`) 사람처럼 하나씩 허락한다.
    전역 정책은 꺼져 있다(시험의 봉인) — 승인이 하나라도 생겼다는 것이 이 run 이 좁혀졌다는 증거다."""
    rid = manager.start(pipeline(), "q", "chat", models=MODELS, source="chat", chat_session_id=CONVERSATION, approval_mode="all")
    assert manager.approvals._runs[rid] == {"mode": "all", "conversation": CONVERSATION}
    handle = manager.handles[rid]
    assert handle.runner._approval_policy()["mode"] == "all"
    asked = []

    async def approve_like_a_person():
        while not handle.done.is_set():
            for item in manager.approvals.pending():
                asked.append(item)
                manager.approvals.resolve(item["id"], "allow", {"by": "human", "proof": "session", "session": "abcd1234", "at": now(),
                                                               "actor_kind": "session", "actor_id": "abcd1234", "ip": "127.0.0.1"})
            await asyncio.sleep(0.01)

    await asyncio.wait_for(approve_like_a_person(), 10)
    assert asked and all(a["policy_mode"] == "all" and a["conversation"] == CONVERSATION and a["run_id"] == rid for a in asked)
    assert handle.result["status"] == "completed"
    assert handle.runner is None
    saved = json.loads((handle.run_dir / "run.json").read_text(encoding="utf-8"))
    assert saved["approval_mode"] == "all"
    assert rid not in manager.approvals._runs                                    # 끝나면 묶음이 풀린다


async def test_a_plain_run_records_no_approval_mode_and_binds_only_its_conversation(manager):
    rid = manager.start(pipeline(), "q", "chat", models=MODELS, source="chat", chat_session_id=CONVERSATION)
    assert manager.approvals._runs[rid] == {"conversation": CONVERSATION}
    handle = manager.handles[rid]
    await asyncio.wait_for(handle.done.wait(), 5)
    saved = json.loads((handle.run_dir / "run.json").read_text(encoding="utf-8"))
    assert "approval_mode" not in saved
    with pytest.raises(ValueError):
        manager.start(pipeline(), "q", "chat", models=MODELS, approval_mode="none")


def _solo(model_id: str) -> dict:
    node = {"id": "agent", "agent_ref": "probe", "model": {"id": model_id}, "harness_mode": "isolated", "transport": "headless"}
    return {"meta": {"id": "agent_probe"}, "graph": {"nodes": [node], "edges": [], "final_output": "agent"}, "policy": {}}


def test_cli_resume_refuses_approve_everything_and_rechecks_the_picked_mode(monkeypatch, capsys):
    """CLI 재개(PR #285 5차 리뷰) — CLI 의 승인은 서버 대기열의 전역 정책을 따라 한 run 만 좁힐 길이 없다. 그래서 Approve everything 으로 시작한 run 은 이어
    받지 않고(웹 재개로 보낸다) 종료 코드 2 다. 입력창이 고른 다른 칸은 웹 재개와 같은 판정을 다시 한다. 칸이 없는 옛 run 은 종전 그대로다. 거절 줄은 노드 끝 줄의
    동결된 꼴(`✗ <노드> <상태>`)로 읽히지 않는다(불변식 6)."""
    import re

    from backend import cli

    started = []

    async def fake_execute(struct, query, args, *, resume_from=None):
        started.append(resume_from["run_id"])
        return 0

    monkeypatch.setattr(cli, "_execute", fake_execute)
    # 카탈로그에 없는 외부 명령 — Nabla 가 넘길 플래그가 하나도 없어 어느 칸도 못 건다
    local_tool = {"id": "local-tool", "interface": "cli", "adapter": "external", "command": "local-tool", "cli": {"args": ["{prompt}"]}}
    monkeypatch.setattr(storage, "list_models", lambda: [*storage.read_model_rows(), local_tool])
    runs = {"aaaaaaaaaaaa": {"run_id": "aaaaaaaaaaaa", "status": "stopped", "structure": _solo("claude-code"), "query": "q",
                             "permission": "full", "approval_mode": "all", "chat_permission": "approve"},
            "bbbbbbbbbbbb": {"run_id": "bbbbbbbbbbbb", "status": "stopped", "structure": _solo("local-tool"), "query": "q",
                             "permission": "full", "chat_permission": "agent"},
            "cccccccccccc": {"run_id": "cccccccccccc", "status": "stopped", "structure": _solo("claude-code"), "query": "q",
                             "permission": "plan", "chat_permission": "plan"},
            "dddddddddddd": {"run_id": "dddddddddddd", "status": "stopped", "structure": _solo("hermes"), "query": "q",
                             "permission": "full"}}
    monkeypatch.setattr(storage, "get_run", lambda rid: runs.get(rid))
    node_end = re.compile(r"^[✓✗]\s+(\S+)\s+(ok|failed|timeout|parse_error|stopped)(?:\s|$)")

    assert cli._cmd_resume(SimpleNamespace(run_id="aaaaaaaaaaaa")) == 2
    refused = capsys.readouterr().err.strip().splitlines()[-1]
    assert refused == "✗ Run asks for approval before every action — resume it in the web app" and not node_end.match(refused)
    assert cli._cmd_resume(SimpleNamespace(run_id="bbbbbbbbbbbb")) == 2
    refused = capsys.readouterr().err.strip().splitlines()[-1]
    assert refused == ("✗ Run can't resume with its permission mode: "
                       "Nabla can't enforce any mode for this agent, so it can't run in Chat.") and not node_end.match(refused)
    assert started == []
    assert cli._cmd_resume(SimpleNamespace(run_id="cccccccccccc")) == 0
    assert cli._cmd_resume(SimpleNamespace(run_id="dddddddddddd")) == 0          # 칸이 없는 run 은 종전 그대로
    assert started == ["cccccccccccc", "dddddddddddd"]
