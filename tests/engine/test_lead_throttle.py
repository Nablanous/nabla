"""일을 나누는 노드가 부하를 보고 동시 수를 줄이고, 끝난 담당의 세션을 스스로 닫는다(D559).

고정 상한과 시간 기반 종료를 없앤 자리다. 리더 · 감독자는 호출 직전의 PC 부하를 과제 절로 받고 답의 `parallel` · `release` 로 조절한다. 벤더의 구조화 출력은 스키마 밖의 키를
못 내므로 두 칸은 스키마에 들어가야 한다. 실제 TUI 는 띄우지 않는다.
"""
from __future__ import annotations

import asyncio
import json

import pytest

from backend import system_load
from backend.executor import output_parser, team_runner
from backend.executor.adapters.mock import MockAdapter

from _m2_helpers import edge, events_of, make_runner, node, team
from _m2_helpers import run as _run

LEAD = {"subtasks": "list", "final_answer": "str"}
BUSY = {"state": "warning", "can_start": 1, "limited_by": ["memory"], "memory": {"total_gb": 62.0, "available_gb": 9.2, "used_percent": 85.0},
        "cpu": {"logical": 16, "used_percent": 66.0}, "gpus": None, "measured_at": "2030-01-01T00:00:00Z"}


@pytest.fixture(autouse=True)
def _no_real_tui(monkeypatch):
    def _refuse(*a, **k):
        raise AssertionError("a real TUI (PtySession) would launch here")

    monkeypatch.setattr(team_runner, "PtySession", _refuse)


def _j(nid, schema, **extra):
    return node(nid, output_contract="structured_json", output_schema=dict(schema), **extra)


def _fan_out(items=4, policy=None, pool=None, schema=LEAD):
    worker = node("worker", is_template=True, **({"pool": list(pool)} if pool else {}))
    return team([_j("lead", schema), worker],
                 [edge("lead", "worker", spawn={"from_field": "subtasks", "max_instances": items})],
                 "worker", policy={"max_parallel": 8, **(policy or {})})


def _split(count, **extra):
    return json.dumps({"subtasks": [f"part {i}" for i in range(count)], "final_answer": "", **extra})


def _peak(struct, tmp_path, lead_answer):
    """일꾼 호출이 동시에 몇 개 돌았는가 — 어댑터 안에서 직접 센다. 러너는 어댑터의 클래스 이름으로 mock 을 가리므로 인스턴스 메서드만 바꾼다."""
    state = {"now": 0, "peak": 0}

    def factory(entry):
        adapter = MockAdapter(entry, scripted={"lead": [lead_answer]})
        real = adapter.call

        async def call(prompt, spec, *args, **kwargs):
            if not str(spec.get("id", "")).startswith("worker#"):
                return await real(prompt, spec, *args, **kwargs)
            state["now"] += 1
            state["peak"] = max(state["peak"], state["now"])
            try:
                await asyncio.sleep(0.05)
                return await real(prompt, spec, *args, **kwargs)
            finally:
                state["now"] -= 1

        adapter.call = call
        return adapter

    out, runner = _run(struct, tmp_path, factory=factory, mock_headless=True)
    return state["peak"], out, runner


def test_without_a_choice_the_workers_run_as_the_team_was_drawn(tmp_path):
    peak, out, runner = _peak(_fan_out(), tmp_path, _split(4))
    assert out["status"] == "completed" and peak == 4
    assert "parallel" not in next(e for e in events_of(runner) if e["event"] == "spawn")


def test_the_leader_can_run_its_workers_one_at_a_time(tmp_path):
    peak, out, runner = _peak(_fan_out(), tmp_path, _split(4, parallel=1))
    assert out["status"] == "completed" and peak == 1
    assert next(e for e in events_of(runner) if e["event"] == "spawn")["parallel"] == 1
    assert sorted(e["node"] for e in out["node_executions"] if e["node"].startswith("worker#")) == [f"worker#{i}" for i in range(4)]


def test_the_leader_can_cut_to_two(tmp_path):
    peak, _, _ = _peak(_fan_out(), tmp_path, _split(4, parallel=2))
    assert peak == 2


def test_the_leader_cannot_raise_past_the_team_limit(tmp_path):
    peak, _, _ = _peak(_fan_out(policy={"max_parallel": 2}), tmp_path, _split(4, parallel=3))
    assert peak == 2


@pytest.mark.parametrize("value", [0, -1, 4, 99, "2", 1.5, True, None, [1]])
def test_a_value_that_narrows_nothing_changes_nothing(tmp_path, value):
    peak, out, runner = _peak(_fan_out(), tmp_path, _split(4, parallel=value))
    assert out["status"] == "completed" and peak == 4
    assert "parallel" not in next(e for e in events_of(runner) if e["event"] == "spawn")


def test_a_team_with_a_shared_folder_stays_one_at_a_time(tmp_path):
    """줄이는 칸이 공유 작업 폴더의 순차화(D16)를 풀지 않는다 — 같은 세마포어를 그대로 지난다."""
    workspace = tmp_path / "work"
    workspace.mkdir()
    struct = _fan_out()
    state = {"now": 0, "peak": 0}

    def factory(entry):
        adapter = MockAdapter(entry, scripted={"lead": [_split(3, parallel=2)]})
        real = adapter.call

        async def call(prompt, spec, *args, **kwargs):
            if str(spec.get("id", "")).startswith("worker#"):
                state["now"] += 1
                state["peak"] = max(state["peak"], state["now"])
                await asyncio.sleep(0.02)
                state["now"] -= 1
            return await real(prompt, spec, *args, **kwargs)

        adapter.call = call
        return adapter

    runner = make_runner(struct, tmp_path, factory=factory, mock_headless=True, workspace=workspace)
    assert asyncio.run(runner.run())["status"] == "completed"
    assert state["peak"] == 1


# ── 과제 절 · 스키마 ──────────────────────────────────────────────────────
def test_the_leader_is_told_the_load_and_its_two_fields(tmp_path, monkeypatch):
    monkeypatch.setattr(system_load, "current", lambda: dict(BUSY))
    out, _ = _run(_fan_out(), tmp_path, factory=lambda e: MockAdapter(e, scripted={"lead": [_split(1)]}), mock_headless=True)
    prompt = next(e["prompt_composed"] for e in out["node_executions"] if e["node"] == "lead")
    assert "[이 PC 부하] warning — 메모리 85%(여유 9.2GB), CPU 66%" in prompt
    assert "더 띄워도 되는 에이전트 1개" in prompt
    assert "`parallel`" in prompt and "`release`" in prompt


def test_load_is_measured_again_for_each_call_of_the_same_leader(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(system_load, "current", lambda: calls.append(1) or dict(BUSY))
    struct = team([_j("lead", LEAD), node("worker", is_template=True)],
                   [edge("lead", "worker", spawn={"from_field": "subtasks", "max_instances": 2}), edge("worker", "lead", max_iterations=1)], "lead")
    merged = json.dumps({"subtasks": [], "final_answer": "merged"})
    out, _ = _run(struct, tmp_path, factory=lambda e: MockAdapter(e, scripted={"lead": [_split(1), merged]}), mock_headless=True)
    assert out["status"] == "completed" and len(calls) == 2


def test_a_broken_measurement_does_not_stop_the_leader(tmp_path, monkeypatch):
    def boom():
        raise OSError("no reader")

    monkeypatch.setattr(system_load, "current", boom)
    out, _ = _run(_fan_out(), tmp_path, factory=lambda e: MockAdapter(e, scripted={"lead": [_split(1)]}), mock_headless=True)
    assert out["status"] == "completed"
    prompt = next(e["prompt_composed"] for e in out["node_executions"] if e["node"] == "lead")
    assert "[이 PC 부하]" not in prompt and "`parallel`" in prompt


def test_a_plain_node_gets_no_load_line_and_no_extra_fields(tmp_path, monkeypatch):
    monkeypatch.setattr(system_load, "current", lambda: pytest.fail("a node that calls no worker must not measure the computer"))
    struct = team([_j("solo", {"answer": "str"})], [], "solo")
    out, r = _run(struct, tmp_path, factory=lambda e: MockAdapter(e, scripted={"solo": [json.dumps({"answer": "ok"})]}), mock_headless=True)
    assert out["status"] == "completed"
    assert set(r.nodes["solo"]["output_schema"]) == {"answer"}


@pytest.mark.parametrize("strict", [False, True])
def test_the_vendor_schema_carries_both_fields(tmp_path, strict):
    """claude · grok `--json-schema`, codex `--output-schema` 는 스키마 밖의 키를 못 낸다 — 두 칸이 벤더 스키마에 있어야 답에 실린다."""
    runner = make_runner(_fan_out(), tmp_path)
    schema = output_parser.native_schema(runner.nodes["lead"], strict=strict)
    assert schema["properties"]["parallel"]["type"] == "integer"
    assert schema["properties"]["release"] == {"type": "array", "items": {"type": "string"}}
    assert {"parallel", "release"} <= set(schema["required"]) and schema["additionalProperties"] is False


def test_the_drawn_document_keeps_its_own_schema(tmp_path):
    struct = _fan_out()
    make_runner(struct, tmp_path)
    assert set(struct["graph"]["nodes"][0]["output_schema"]) == set(LEAD), "run 기록의 그래프는 그린 그대로다"


def test_a_field_the_designer_drew_is_not_replaced(tmp_path):
    drawn = {**LEAD, "parallel": "int — 설계자의 설명"}
    runner = make_runner(_fan_out(schema=drawn), tmp_path)
    assert runner.nodes["lead"]["output_schema"]["parallel"] == "int — 설계자의 설명"


def test_a_prose_leader_gets_no_fields(tmp_path):
    struct = team([node("lead"), node("worker", is_template=True)],
                   [edge("lead", "worker", spawn={"from_field": "subtasks", "max_instances": 2})], "worker")
    runner = make_runner(struct, tmp_path)
    assert runner.nodes["lead"].get("output_schema") is None


def test_a_supervisor_gets_release_but_no_parallel(tmp_path):
    """감독자의 담당은 회차마다 차례로 돈다 — 줄일 동시 수가 없다."""
    struct = team([_j("boss", {"next": "work|done", "final_answer": "str"}, dispatch=True), node("work")],
                   [edge("boss", "work", condition="output.next == 'work'"), edge("work", "boss", max_iterations=2)], "boss")
    runner = make_runner(struct, tmp_path)
    fields = runner.nodes["boss"]["output_schema"]
    assert "release" in fields and "parallel" not in fields


# ── 끝난 담당의 세션 닫기 ──────────────────────────────────────────────────
class FakeTerminal:
    held = False
    feedback = None

    def __init__(self):
        self.id = "t"


class FakeSession:
    """`_reap_finished_session` 이 보는 만큼의 PTY 세션."""
    capabilities = {"pty": True}

    def __init__(self):
        self.session = FakeTerminal()
        self.turn_lock = asyncio.Lock()
        self.closed = 0
        self.close_reason = None

    def close(self):
        self.closed += 1
        self.session = None


class FakeHeadless(FakeSession):
    capabilities = {"pty": False}


def _supervised(tmp_path):
    struct = team([_j("boss", {"next": "a|b|done", "final_answer": "str"}, dispatch=True), node("a"), node("b"), node("outside")],
                   [edge("boss", "a", condition="output.next == 'a'"), edge("boss", "b", condition="output.next == 'b'"),
                    edge("a", "boss", max_iterations=2), edge("b", "boss", max_iterations=2), edge("boss", "outside", condition="output.next == 'done'")],
                   "outside")
    return make_runner(struct, tmp_path)


def _with_sessions(runner, **states):
    made = {}
    for nid, state in states.items():
        session = FakeHeadless() if nid.startswith("headless") else FakeSession()
        runner._sessions[f"node:{nid}:abc"] = session
        runner.node_states.setdefault(nid, {})["state"] = state
        made[nid] = session
    return made


def _answer(runner, release):
    runner.outputs["boss"] = output_parser.ParsedOutput("structured_json", {"next": "done", "release": release}, ok=True, text="")


def test_a_supervisor_closes_the_worker_it_will_not_call_again(tmp_path):
    runner = _supervised(tmp_path)
    made = _with_sessions(runner, a="done", b="done")
    _answer(runner, ["a"])
    runner._release_sessions("boss")
    assert made["a"].closed == 1 and made["a"].close_reason == "finished"
    assert made["b"].closed == 0
    assert list(runner._sessions) == ["node:b:abc"]


def test_a_session_that_is_still_working_stays_open(tmp_path):
    runner = _supervised(tmp_path)
    made = _with_sessions(runner, a="running")
    _answer(runner, ["a"])
    runner._release_sessions("boss")
    assert made["a"].closed == 0


def test_a_session_a_person_is_holding_stays_open(tmp_path):
    runner = _supervised(tmp_path)
    made = _with_sessions(runner, a="done")
    made["a"].session.held = True
    _answer(runner, ["a"])
    runner._release_sessions("boss")
    assert made["a"].closed == 0


@pytest.mark.parametrize("names", [["outside"], ["boss"], ["nothing"], [1, None, {"id": "a"}], "a", None])
def test_nothing_outside_the_supervisors_own_workers_is_closed(tmp_path, names):
    """모델이 적은 글이라 그린 구조 밖의 노드에는 닿지 않는다."""
    runner = _supervised(tmp_path)
    made = _with_sessions(runner, a="done", outside="done", boss="done")
    _answer(runner, names)
    runner._release_sessions("boss")
    assert [m.closed for m in made.values()] == [0, 0, 0]


def test_a_leader_closes_its_workers_by_template_or_by_instance(tmp_path):
    runner = make_runner(_fan_out(), tmp_path)
    made = _with_sessions(runner, **{"worker#0": "done", "worker#1": "done", "worker#2": "done"})
    runner.outputs["lead"] = output_parser.ParsedOutput("structured_json", {"release": ["worker#1"]}, ok=True, text="")
    runner._release_sessions("lead")
    assert [made[f"worker#{i}"].closed for i in range(3)] == [0, 1, 0]
    runner.outputs["lead"] = output_parser.ParsedOutput("structured_json", {"release": ["worker"]}, ok=True, text="")
    runner._release_sessions("lead")
    assert [made[f"worker#{i}"].closed for i in range(3)] == [1, 1, 1]


def test_headless_sessions_hold_no_process_and_are_left_alone(tmp_path):
    runner = _supervised(tmp_path)
    runner._region_of["headless"] = "boss"
    made = _with_sessions(runner, headless="done")
    _answer(runner, ["headless"])
    runner._release_sessions("boss")
    assert made["headless"].closed == 0


def test_a_node_that_calls_no_worker_cannot_release(tmp_path):
    runner = _supervised(tmp_path)
    made = _with_sessions(runner, a="done")
    runner.outputs["outside"] = output_parser.ParsedOutput("structured_json", {"release": ["a"]}, ok=True, text="")
    runner._release_sessions("outside")
    assert made["a"].closed == 0


def test_a_release_during_the_grace_cancels_the_pending_close(tmp_path):
    async def go():
        runner = _supervised(tmp_path)
        made = _with_sessions(runner, a="done")
        fired = []
        runner._finished_handles["node:a:abc"] = asyncio.get_running_loop().call_later(0.01, lambda: fired.append(1))
        _answer(runner, ["a"])
        runner._release_sessions("boss")
        await asyncio.sleep(0.03)
        assert made["a"].closed == 1 and fired == []
    asyncio.run(go())


def test_the_answer_reaches_release_through_the_node_state(tmp_path):
    """러너가 답을 저장한 뒤 상태를 적는다 — 그 순서에 기대는 길을 끝까지 지난다."""
    seen = []
    real = team_runner.TeamRunner._release_sessions

    def spy(self, nid):
        out = self.outputs.get(nid)
        seen.append((nid, out.value.get("release") if out is not None and isinstance(out.value, dict) else None))
        return real(self, nid)

    struct = _fan_out()
    answer = _split(1, release=["worker"])
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(team_runner.TeamRunner, "_release_sessions", spy)
        _run(struct, tmp_path, factory=lambda e: MockAdapter(e, scripted={"lead": [answer]}), mock_headless=True)
    assert ("lead", ["worker"]) in seen
