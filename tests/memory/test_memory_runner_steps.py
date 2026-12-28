"""러너의 기억 단계(D175) — DB 없이. 기억 작업은 데몬 스레드에서 돌고 동시 개수에 상한이 있다(교차 검토 4차 P1-1)."""
from __future__ import annotations

import asyncio
import threading
import time

import pytest

from backend.executor import team_runner
from backend.memory import warmup

from _optional import needs


async def test_memory_work_runs_on_a_bounded_number_of_threads(monkeypatch):
    """멈춘 작업이 슬롯을 다 쥐면 새 스레드를 만들지 않고 MemoryBusy 로 돌려준다 — 예전엔 막힌 작업 40개에 스레드 41개가 살아 있었다."""
    monkeypatch.setattr(team_runner, "MEMORY_STEP_TIMEOUT", 0.05)
    monkeypatch.setattr(team_runner, "_MEMORY_SLOTS", threading.BoundedSemaphore(2))
    release = threading.Event()
    started: list[int] = []

    def stuck() -> None:
        started.append(1)
        release.wait(10)

    try:
        for _ in range(2):
            with pytest.raises(asyncio.TimeoutError):
                await team_runner._memory_call(stuck)
        with pytest.raises(team_runner.MemoryBusy):
            await team_runner._memory_call(stuck)
        assert len(started) == 2
    finally:
        release.set()


async def test_a_finished_worker_gives_its_slot_back(monkeypatch):
    monkeypatch.setattr(team_runner, "_MEMORY_SLOTS", threading.BoundedSemaphore(1))
    assert await team_runner._memory_call(lambda: 41 + 1) == 42
    with pytest.raises(ValueError):
        await team_runner._memory_call(lambda: int("not a number"))
    assert await team_runner._memory_call(lambda: "again") == "again"


def _free(slots) -> int:
    """지금 비어 있는 슬롯의 수 — 다 집어 보고 되돌린다."""
    count = 0
    while slots.acquire(blocking=False):
        count += 1
    if count:
        slots.release(count)
    return count


async def test_many_steps_at_once_wait_their_turn(monkeypatch):
    """일꾼 수백이 함께 시작해도 저마다 기억을 받는다 — 함께 도는 스레드의 수는 그대로다(D851)."""
    slots = threading.BoundedSemaphore(2)
    monkeypatch.setattr(team_runner, "_MEMORY_SLOTS", slots)
    lock, now, most = threading.Lock(), [0], [0]

    def step(n: int) -> int:
        with lock:
            now[0] += 1
            most[0] = max(most[0], now[0])
        time.sleep(0.01)
        with lock:
            now[0] -= 1
        return n

    assert await asyncio.gather(*(team_runner._memory_call(step, n) for n in range(12))) == list(range(12))
    assert most[0] == 2 and _free(slots) == 2


async def test_nobody_waits_behind_steps_that_are_stuck(monkeypatch):
    """앞의 작업이 모두 멈추면 줄에 선 것은 제 시간을 다 기다리지 않고 바로 기억 없이 간다."""
    slots, release = threading.BoundedSemaphore(2), threading.Event()
    monkeypatch.setattr(team_runner, "_MEMORY_SLOTS", slots)
    started, stuck = time.monotonic(), lambda: release.wait(20)
    try:
        got = await asyncio.gather(*(team_runner._memory_call_within(within, stuck) for within in (0.1, 0.1, 15.0, 15.0)), return_exceptions=True)
        assert [type(one) for one in got] == [asyncio.TimeoutError] * 2 + [team_runner.MemoryBusy] * 2 and time.monotonic() - started < 10
    finally:
        release.set()
    for _ in range(200):                                # 멈췄던 스레드가 풀리면 슬롯이 돌아온다
        if _free(slots) == 2:
            break
        await asyncio.sleep(0.01)
    assert await team_runner._memory_call(lambda: "again") == "again" and _free(slots) == 2


@pytest.mark.parametrize("leaves", ["in line", "as it is handed the slot", "out of time"])
async def test_one_that_leaves_the_line_does_not_take_a_slot_along(leaves):
    slots = threading.BoundedSemaphore(1)
    assert await warmup._take_slot(slots, 5)
    first = asyncio.ensure_future(warmup._take_slot(slots, 0.02 if leaves == "out of time" else 5))
    second = asyncio.ensure_future(warmup._take_slot(slots, 5))
    await asyncio.sleep(0)
    if leaves == "in line":
        first.cancel()
        await asyncio.sleep(0)
    elif leaves == "out of time":
        assert await first is False
    warmup._give_back(slots)
    warmup._step_back(slots)
    if leaves == "as it is handed the slot":            # 넘겨받았다는 말이 닿은 바로 뒤, 그것을 읽기 전에 취소된다
        asyncio.get_running_loop().call_soon(first.cancel)
    assert await asyncio.wait_for(second, 5) is True and not _free(slots)
    if leaves != "out of time":
        with pytest.raises(asyncio.CancelledError):
            await first
    warmup._give_back(slots)
    warmup._step_back(slots)
    assert _free(slots) == 1 and warmup._LINES[slots].moving == 0 and not warmup._LINES[slots].waiting


NESTED = "aircraft_configuration_analysis_and_design_iteration.subsystem_design_review_and_constraint_verification.engineering_calculation_and_independent_verification_workflow"


async def test_the_runner_issues_keys_for_long_nested_node_ids(tmp_path):
    """러너가 안쪽에서 발급하는 열쇠는 실제 발급 경로(`_issue_memory_key`)로 잰다 — 중첩 팀의 노드 id 는 160자를 넘을 수 있고, 발급이
    node 길이를 묶었을 때 그 노드는 기억 도구를 조용히 잃었다(교차 검토 Codex 8차 R8-P2-1). 형식 밖의 에이전트 id 는 다듬는다(Kimi P2-1)."""
    from _m2_helpers import make_runner, node, team

    from backend.memory.keys import MemoryKeys

    assert len(NESTED) > 160
    r = make_runner(team([node("n", "x")], [], "n"), tmp_path)
    r.memory_keys = keys = MemoryKeys()
    long_node = {"id": NESTED, "agent_ref": "my agent/v2"}
    key = await r._issue_memory_key(long_node, {"id": "claude-code"})
    assert key is not None
    ctx = keys.context(key)
    assert ctx["node"] == NESTED and ctx["agent_id"] == "my-agent-v2" and len(ctx["session_id"]) <= 160
    # 앞이 같은 긴 노드 둘의 세션은 구별된다(support 가 세션을 센다)
    twin = r._memory_caller({"id": NESTED + "_second"}, {"id": "claude-code"})
    assert twin.session_id != r._memory_caller({"id": NESTED}, {"id": "claude-code"}).session_id


@pytest.mark.parametrize("installed", [True, False], ids=["with the tools", "public edition"])
async def test_a_step_gets_the_memory_tools_only_where_they_can_start(monkeypatch, tmp_path, installed):
    """공개판에는 MCP 처리 코드가 없어 다리가 뜨지 못한다(`No module named 'backend.mcp'`). 그 판의 단계에는 다리도 열쇠도 없고, 그래서 찾아보라는 말도 없다."""
    from types import SimpleNamespace

    from _m2_helpers import make_runner, node, team

    from backend import optional_modules
    from backend.memory.keys import MemoryKeys

    found = optional_modules.present
    monkeypatch.setattr(optional_modules, "present", lambda name: installed if name == "backend.mcp" else found(name))
    r = make_runner(team([node("n", "x")], [], "n"), tmp_path)
    r.memory_keys, r.api_base, issued = MemoryKeys(), "http://127.0.0.1:8123", []
    monkeypatch.setattr(r.memory_keys, "issue", lambda **said: issued.append(said) or "memkey-test-0123456789")
    session = SimpleNamespace(capabilities={}, adapter=SimpleNamespace())
    spec = await r._memory_mcp_prepare({"id": "n"}, {"id": "claude-code", "interface": "cli", "command": "claude"}, session)
    assert (bool(spec), len(issued)) == ((True, 1) if installed else (False, 0))


@needs("backend.mcp")
@pytest.mark.parametrize("model_id", ["claude-code", "codex", "kimi-acp", "dsh-acp"])
async def test_every_agent_that_takes_tools_for_one_call_gets_memory_and_the_tools_made_in_studio(monkeypatch, tmp_path, model_id):
    """도구를 받는 어댑터는 이름으로 적은 표다. 새 어댑터가 빠지면 그 에이전트의 단계는 조용히 기억과 도구 없이 돈다(DeepSeek, D880)."""
    from types import SimpleNamespace

    from _m2_helpers import MODELS, make_runner, node, team

    from backend.mcp import model_bridge
    from backend.memory.keys import MemoryKeys

    session, entry = SimpleNamespace(capabilities={}, adapter=SimpleNamespace()), next(m for m in MODELS if m["id"] == model_id)
    r = make_runner(team([node("n", "x")], [], "n"), tmp_path)
    r.memory_keys, r.api_base = MemoryKeys(), "http://127.0.0.1:8123"
    assert (await r._memory_mcp_prepare({"id": "n"}, entry, session))["command"]
    monkeypatch.setattr(model_bridge, "for_call", lambda agent, **said: {"name": "nabla-tools", "for": agent, **said})
    given = (await r._apply_model_tools({"id": "n", "agent_ref": "mine"}, entry, session))["_model_mcp"]
    assert (given["for"], given["attached_only"]) == ("mine", False)


@needs("backend.mcp")
async def test_a_step_is_told_the_servers_own_address_next_to_the_bridge(monkeypatch, tmp_path):
    """어느 길로 붙을지는 어댑터가 정한다(D853) — 러너는 다리의 선언에 서버의 주소를 함께 싣고, 그 길이 없는 서버면 다리만 싣는다."""
    from types import SimpleNamespace

    from _m2_helpers import make_runner, node, team

    from backend.memory.keys import TOOLS_PATH, MemoryKeys

    session, entry = SimpleNamespace(capabilities={}, adapter=SimpleNamespace()), {"id": "claude-code", "interface": "cli", "command": "claude"}
    r = make_runner(team([node("n", "x")], [], "n"), tmp_path)
    r.memory_keys, r.api_base = MemoryKeys(), "http://127.0.0.1:8123"
    spec = await r._memory_mcp_prepare({"id": "n"}, entry, session)
    assert spec["url"] == "http://127.0.0.1:8123" + TOOLS_PATH and spec["command"] and spec["args"]
    monkeypatch.setattr(r.memory_keys, "serves_tools", False, raising=False)
    plain = await r._memory_mcp_prepare({"id": "m"}, entry, session)
    assert "url" not in plain and plain["command"] == spec["command"]


@pytest.mark.parametrize("success_seat", [0, 1], ids=["fails_late", "fails_early"])
async def test_a_parallel_node_that_cannot_read_the_project_does_not_erase_the_binding(monkeypatch, tmp_path, success_seat):
    """평행 노드 둘이 함께 잰다 — 어느 쪽이 먼저 끝나든 얻은 묶임이 남는다(D543)."""
    r = team_runner.TeamRunner.__new__(team_runner.TeamRunner)
    r.run_id, r.origin, r.chat_session_id, r.query, r.workspace, r.platform_agent = "r1", None, None, "q", tmp_path, None
    r._raw_passthrough = lambda _node: False
    r._memory_store_problem = lambda: None
    r._memory_project = team_runner._MEMORY_PROJECT_UNREAD
    entered: list[int] = []
    both = asyncio.Event()

    async def fake_call(fn, *args, **kwargs):
        if fn.__name__ != "project_for":
            return fn(*args, **kwargs)
        seat = len(entered)
        entered.append(seat)
        if seat == 1:
            both.set()
        await both.wait()
        if seat == success_seat:
            await asyncio.sleep(0 if seat == 0 else 0.01)
            return "git:example/repo"
        await asyncio.sleep(0.01 if seat == 1 else 0)
        raise asyncio.TimeoutError

    monkeypatch.setattr(team_runner, "_memory_call", fake_call)
    await asyncio.gather(*(r._memory_plan({"id": n}, {"id": "claude-code"}, "", "", "base") for n in ("a", "b")))
    assert entered == [0, 1] and r._memory_project == "git:example/repo"


@needs("backend.memory.shared")
async def test_the_runner_binds_its_nodes_to_the_project_of_its_folder(monkeypatch, tmp_path):
    """회사의 자리(D543 · D787) — 작업 폴더가 든 프로젝트가 호출자와 열쇠에 실린다. 회사에 배정된 프로젝트가 없는 설치는 등록부를 읽지도 않는다. 등록부의 실패는 "프로젝트 없음" 이 아니라
    `MemoryUnavailable` 이다(D599) — 러너는 그 노드의 기억을 건너뛴다."""
    from backend import projects
    from backend.memory import policy
    from backend.memory.keys import MemoryKeys
    from backend.memory.models import MemoryUnavailable

    seen: list = []
    monkeypatch.setattr(projects, "key_for_path", lambda path: seen.append(path) or "git:example/repo")
    assert policy.project_for(tmp_path) is None and seen == []              # 요금제가 아니라 배정된 프로젝트가 있는지를 본다
    monkeypatch.setattr(policy, "_org_places", lambda: {"git:example/repo": "ws_" + "1" * 32})
    assert policy.project_for(None) is None and seen == []
    assert policy.project_for(tmp_path) == "git:example/repo"

    def broken(_path):
        raise projects.ProjectError("damaged")

    monkeypatch.setattr(projects, "key_for_path", broken)
    with pytest.raises(MemoryUnavailable):
        policy.project_for(tmp_path)

    r = team_runner.TeamRunner.__new__(team_runner.TeamRunner)
    r.run_id, r.origin, r.chat_session_id = "r1", None, None
    r.memory_keys, r._memory_keys_requested, r._memory_epoch = MemoryKeys(), False, "e1"
    r.permission, r.workspace = None, tmp_path
    r._ceiling = lambda _node: None
    r._memory_project = team_runner._MEMORY_PROJECT_UNREAD
    assert r._memory_caller({"id": "n"}, {"id": "claude-code"}).project_key is None
    r._memory_project = "git:example/repo"
    assert r._memory_caller({"id": "n"}, {"id": "claude-code"}).project_key == "git:example/repo"
    key = await r._issue_memory_key({"id": "n"}, {"id": "claude-code"}, access="write")
    assert r.memory_keys.context(key)["project_key"] == "git:example/repo"
    r._memory_project = None
    key = await r._issue_memory_key({"id": "n"}, {"id": "claude-code"}, access="write")
    assert r.memory_keys.context(key)["project_key"] is None


# ── 블록 수백이 같은 것을 묻는다(D851) ────────────────────────────────────
def asker(many=True):
    r = team_runner.TeamRunner.__new__(team_runner.TeamRunner)
    r.many, r._read_once, r._asking = many, {}, {}
    return r


async def test_blocks_that_ask_the_same_thing_share_one_answer():
    asked = []

    async def ask():
        asked.append(1)
        await asyncio.sleep(0.01)
        return len(asked)
    r = asker()
    assert await asyncio.gather(*(r._lately("k", ask, 5.0) for _ in range(50))) == [1] * 50 and len(asked) == 1
    assert await r._lately("k", ask, 5.0) == 1 and await r._lately("other", ask, 5.0) == 2
    assert await r._lately("k", ask, -1.0) == 3 and not r._asking                # 오래된 답은 다시 묻는다
    few = asker(many=False)
    assert await asyncio.gather(*(few._lately("k", ask, 5.0) for _ in range(3))) == [6, 6, 6] and not few._read_once      # 블록이 적은 run 은 전과 같다


async def test_an_answer_that_failed_is_asked_again():
    turns = [ValueError("broken"), "not now", "good"]

    async def ask():
        await asyncio.sleep(0)
        got = turns.pop(0)
        if isinstance(got, Exception):
            raise got
        return got
    r = asker()
    first = await asyncio.gather(*(r._lately("k", ask, 5.0) for _ in range(3)), return_exceptions=True)
    assert [type(got) for got in first] == [ValueError] * 3 and len(turns) == 2
    assert [await r._lately("k", ask, 5.0, unless=lambda got: got == "not now") for _ in range(3)] == ["not now", "good", "good"] and not turns


async def test_one_that_leaves_does_not_take_the_answer_along():
    gate, asked = asyncio.Event(), []

    async def ask():
        asked.append(1)
        await gate.wait()
        return "answer"
    r = asker()
    first, second = (asyncio.create_task(r._lately("k", ask, 5.0)) for _ in range(2))
    await asyncio.sleep(0)
    first.cancel()
    await asyncio.sleep(0)
    gate.set()
    assert await second == "answer" and first.cancelled() and await r._lately("k", ask, 5.0) == "answer" and len(asked) == 1


async def test_workers_of_one_agent_look_their_memory_up_once(monkeypatch, tmp_path):
    """같은 에이전트의 일꾼 수백은 같은 요청으로 같은 기억을 찾는다 — 한 번 찾아 함께 쓴다. 다른 에이전트의 것은 섞지 않고, 찾지 못한 답은 남기지 않는다."""
    from types import SimpleNamespace

    from _m2_helpers import make_runner, node, team

    from backend.memory import injection

    r = make_runner(team([node("n", "x")], [], "n"), tmp_path)
    r.many, asked, out = True, [], []

    def note(caller, query, *, tools, bound, ahead=None, on_skip=None):
        asked.append((caller.agent_id, tools))
        if out:
            on_skip(out.pop())
            return None, []
        return f" [{caller.agent_id} knows {query}]", []

    async def bridge(node, entry, session):
        return {"server": "s", "key": "k", "access": node.get("access", "read")}
    monkeypatch.setattr(injection, "session_note", note)
    monkeypatch.setattr(r, "_memory_mcp_prepare", bridge)
    monkeypatch.setattr(r, "_memory_session_start", lambda *a: True)
    skipped = []
    monkeypatch.setattr(r, "_memory_skipped", lambda node, why: skipped.append((node["id"], why)))

    async def apply(nid, agent):
        who = {"id": nid, "agent_ref": agent}
        plan = SimpleNamespace(caller=r._memory_caller(who, {"id": "claude-code"}), query="q", with_section=lambda prompt, section: prompt + section)
        prompt, _, pending = await r._apply_memory(plan, None, who, {"id": "claude-code"}, "do it", True)
        return prompt, pending is not None
    got = await asyncio.gather(*(apply(f"w#{n}", ("ada", "bob")[n % 2]) for n in range(40)))
    assert got == [(f"do it [{('ada', 'bob')[n % 2]} knows q]", True) for n in range(40)] and sorted(who for who, _ in asked) == ["ada", "bob"]
    out.append("the database is away")
    assert await apply("w#40", "eve") == ("do it", False) and skipped == [("w#40", "the database is away")]
    assert await apply("w#41", "eve") == ("do it [eve knows q]", True) and len(skipped) == 1
