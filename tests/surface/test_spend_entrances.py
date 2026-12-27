"""종량 시작 길마다의 입구 문 - Team Run · 대화 예산(봇 대화의 노드 하나 run) · 재개 · 분 틱(마지막 방어선) · 노드 대화 · Del 의 예외 (Nebula N1 design §6.8, 모두 밀폐).

실제 앱(`create_app()`)에 합성 단가의 종량 모델(`paid-test-api`)을 얹고, **돈이 나간다고 스스로 밝히지 않는** 어댑터 공장(`MockAdapter` 가 아니라 `httpx.MockTransport` 위의 OpenAI 호환 어댑터)을
끼운다 - 그래야 시작 문이 켜진다. 전송은 가짜이고 몇 번 갔는지를 센다(`Wire.sent`). 모든 길에서 같은 순서다: 승인 없음 -> 거절 + 전송 0 + run 0 -> 사람이 누름 -> 같은 시작이 돈다 -> 정산.
"""
from __future__ import annotations

import asyncio
import json

import pytest
from httpx import ASGITransport, AsyncClient

pytestmark = [pytest.mark.human_api, pytest.mark.spend_gate]

from backend import spend_gate as gate
from backend import spend_ledger as ledger
from backend import storage
from backend.executor.adapters.mock import MockAdapter
from backend.executor.adapters.openai_compat import OpenAICompatAdapter
from backend.main import create_app
from backend.run_manager import RunRefused
from backend.runs_api import RunRequest
from _spend_helpers import PAID_ID, PAID_MODEL, Wire, agent_doc, chat_ok, evidence_row, install, local_entry, paid_entry
from _surface_helpers import isolate_storage
from _teams import _agent, _edge, _model, _policy, _team

ENTRY = paid_entry(max_tokens=300)
LOCAL = local_entry("local-test-api", model="local-model")
TERMINAL = ("completed", "failed", "aborted_budget", "timeout", "stopped", "verification_failed")


def test_the_production_app_factory_never_exempts_paid_calls(tmp_path, monkeypatch):
    isolate_storage(tmp_path, monkeypatch, copy_registry=False, set_root=True)
    monkeypatch.delenv("NABLA_MOCK", raising=False)
    from backend.executor.adapters import build_adapter

    app = create_app()
    assert app.state.adapter_factory is build_adapter
    assert gate.non_spending_factory(app.state.adapter_factory) is False


@pytest.fixture
def world(tmp_path, monkeypatch):
    isolate_storage(tmp_path, monkeypatch, set_root=True)
    install(tmp_path, entries=[ENTRY, LOCAL], evidence=[evidence_row(ENTRY)])
    monkeypatch.setenv("NABLA_MOCK", "1")
    monkeypatch.setenv("NABLA_SPEND_GATE", "on")                          # mock 인스턴스에서도 문을 켠다
    monkeypatch.setenv("PAID_TEST_API_KEY", "sk-test-not-a-real-key")
    wire = Wire(chat_ok("done", prompt=20, completion=10))
    app = create_app()

    def factory(entry):                                                   # `spends_money` 를 밝히지 않았다 - 돈이 나가는 공장으로 다뤄진다
        if entry.get("id") == PAID_ID:
            return OpenAICompatAdapter(entry, transport=wire.transport)
        return MockAdapter(entry)

    app.state.adapter_factory = factory
    return type("World", (), {"root": tmp_path, "wire": wire, "app": app})()


@pytest.fixture
async def api(world):
    async with AsyncClient(transport=ASGITransport(app=world.app), base_url="http://test") as client:
        yield client


async def wait_run(api, run_id, timeout=15.0):
    for _ in range(int(timeout / 0.05)):
        doc = (await api.get(f"/api/runs/{run_id}")).json()
        if doc.get("status") in TERMINAL:
            return doc
        await asyncio.sleep(0.05)
    raise AssertionError(f"run {run_id} did not finish")


async def wait_state(aid, states=("settled", "exhausted"), timeout=10.0):
    for _ in range(int(timeout / 0.05)):
        if (gate.read_approval(aid) or {}).get("state") in states:
            return gate.read_approval(aid)
        await asyncio.sleep(0.05)
    raise AssertionError(f"approval {aid} stayed {(gate.read_approval(aid) or {}).get('state')}")


def runs_on_disk(world):
    runs = world.root / "runs"
    return sorted(p.name for p in runs.glob("*/run_*")) if runs.exists() else []


def run_body(model=PAID_ID, **kw):
    return {"model_id": model, "query": "hello", **kw}


async def approve(api, aid, usd=1.0):
    reply = await api.post(f"/api/spend/approvals/{aid}/approve", json={"approved_usd": usd})
    assert reply.status_code == 200, reply.text
    return reply.json()


# ═══ Team Run · Builder 시험 실행 · Del 이 시작한 팀 ══════════════════════════════
async def test_a_paid_run_without_approval_is_refused_with_no_send_and_no_run_and_then_runs_once_after_the_press(world, api):
    first = await api.post("/api/runs", json=run_body())
    assert first.status_code == 202
    card = first.json()
    assert card["status"] == "needs_cost_approval" and card["code"] == "needs_cost_approval" and card["approval_id"].startswith("spa_")
    assert card["pairs"][0]["harness"] == PAID_ID and card["estimate"]["usd_milli"] > 0 and card["daily"]["cap_usd"] == 5.0 and card["detail"]
    assert world.wire.sent == 0 and runs_on_disk(world) == [] and world.app.state.manager.handles == {}      # 전송 0 · run 0 · 슬롯 0
    again = await api.post("/api/runs", json=run_body())                                                     # 승인을 기다리는 사이 다시 보내도 같은 카드다
    assert again.status_code == 202 and again.json()["approval_id"] == card["approval_id"] and len(gate.list_approvals()) == 1
    await approve(api, card["approval_id"], usd=1.0)
    assert ledger.today_summary()["reserved_usd_milli"] == 0                                                  # run 승인은 같은 시작이 돌아올 때 건다
    started = await api.post("/api/runs", json=run_body())
    assert started.status_code == 200, started.text
    done = await wait_run(api, started.json()["run_id"])
    assert done["status"] == "completed" and world.wire.sent == 1
    sent = world.wire.requests[0]
    assert sent["max_tokens"] == 300 and sent["model"] == PAID_MODEL                                         # 훅이 있으니 출력 상한이 실려 갔다
    settled = await wait_state(card["approval_id"])
    assert settled["run_id"] == started.json()["run_id"] and settled["state"] in ("settled", "exhausted")
    today = ledger.today_summary()
    assert today["reserved_usd_milli"] == 0 and today["spent_usd_milli"] == ledger.milli_ceil((20 * 1.0 + 10 * 4.0) / 1e6)      # 쓰지 않은 몫은 돌아왔다
    assert done["call_executions"] and done["call_executions"][0].get("cost_usd") is not None


async def test_an_approval_is_used_by_one_run_only_so_the_same_run_again_asks_again(world, api):
    card = (await api.post("/api/runs", json=run_body())).json()
    await approve(api, card["approval_id"])
    first = (await api.post("/api/runs", json=run_body())).json()
    await wait_run(api, first["run_id"])
    await wait_state(card["approval_id"])
    second = await api.post("/api/runs", json=run_body())
    assert second.status_code == 202 and second.json()["approval_id"] != card["approval_id"] and world.wire.sent == 1
    assert gate.read_approval(second.json()["approval_id"])["seq"] == 1                                       # 같은 시작의 둘째 요청은 번호가 올라간 새 승인이다


def team_body(sid, count, query="check it"):
    """같은 종량 짝을 쓰는 노드 `count` 개의 사슬 팀 - 짝 목록은 늘 하나이고 팀 식별자 · 노드 수만 다르다."""
    nodes = [_agent(f"n{i}", f"N{i}", "do it", _model(PAID_ID), memory="stateless", timeout_seconds=60) for i in range(count)]
    edges = [_edge(f"n{i}", f"n{i + 1}") for i in range(count - 1)]
    return {"structure": _team(sid, sid, nodes, edges, f"n{count - 1}", _policy(1)), "query": query}


async def test_an_approval_given_for_one_team_cannot_start_another_team_that_uses_the_same_pair(world, api):
    """1회차 리뷰 P0 의 재현 - 팀 `review-only`(노드 1) 의 승인을, 같은 짝을 쓰는 다른 지시 · 노드 3 의 `other-team` 가 가져갔다(승인 파일의 `plan_id` 는 그대로 `review-only`)."""
    review = team_body("review-only", 1)
    card = (await api.post("/api/runs", json=review)).json()
    assert card["status"] == "needs_cost_approval"
    await approve(api, card["approval_id"])
    other = await api.post("/api/runs", json=team_body("other-team", 3, query="something else"))
    assert other.status_code == 202 and other.json()["approval_id"] != card["approval_id"]                       # 새 승인을 청한다 - 사람이 본 승인을 가져가지 못한다
    assert world.wire.sent == 0 and runs_on_disk(world) == []
    kept = gate.read_approval(card["approval_id"])
    assert kept["state"] == "approved" and not kept["run_id"] and kept["plan_id"] == "review-only"
    asked = gate.read_approval(other.json()["approval_id"])
    assert asked["plan_id"] == "other-team" and asked["plan_digest"] != kept["plan_digest"] and asked["estimate"]["usd_milli"] > kept["estimate"]["usd_milli"]   # 노드 셋의 작업량이 견적에 든다
    started = await api.post("/api/runs", json=review)                                                          # 원래 팀은 자기 승인을 쓴다
    assert started.status_code == 200, started.text
    await wait_run(api, started.json()["run_id"])
    assert gate.read_approval(card["approval_id"])["run_id"] == started.json()["run_id"]


async def test_a_team_edited_after_its_approval_needs_a_new_approval(world, api):
    """승인을 기다리는 사이 같은 팀(같은 식별자)에 노드를 더했다 - 도는 계획이 사람이 본 계획과 다르다."""
    card = (await api.post("/api/runs", json=team_body("review-only", 1))).json()
    await approve(api, card["approval_id"])
    edited = await api.post("/api/runs", json=team_body("review-only", 2))
    assert edited.status_code == 202 and edited.json()["approval_id"] != card["approval_id"] and world.wire.sent == 0
    assert gate.read_approval(card["approval_id"])["state"] == "approved"


async def test_a_run_whose_cap_cannot_be_proved_is_refused_and_leaves_no_approval(world, api):
    install(world.root, evidence=[])
    reply = await api.post("/api/runs", json=run_body())
    assert reply.status_code == 422
    out = reply.json()
    assert out["code"] == "cost_bound_unavailable" and out["reason"] == "output_cap" and out["fix"] and out["pair"]["harness"] == PAID_ID
    assert gate.list_approvals() == [] and world.wire.sent == 0 and runs_on_disk(world) == []


async def test_the_day_cap_refuses_a_press_that_would_pass_it_and_a_tiny_share_cannot_buy_a_request(world, api):
    card = (await api.post("/api/runs", json=run_body())).json()
    over = await api.post(f"/api/spend/approvals/{card['approval_id']}/approve", json={"approved_usd": 6.0})
    assert over.status_code == 409 and over.json()["code"] == "daily_cap_reached"
    again = await api.post("/api/runs", json=run_body())
    assert again.status_code == 202 and again.json()["approval_id"] == card["approval_id"] and world.wire.sent == 0     # 눌림이 거부됐으니 승인은 그대로 대기다
    ledger.set_policy({"daily_cap_usd": 0.001})                                                                         # 하루 상한이 1 밀리달러뿐이다
    await approve(api, card["approval_id"], usd=0.001)
    started = await api.post("/api/runs", json=run_body())
    assert started.status_code == 200
    done = await wait_run(api, started.json()["run_id"])
    node = done["node_executions"][0]
    assert done["status"] == "failed" and world.wire.sent == 0 and node["reason"] == "spend_limit_reached"                  # 요청 하나의 최악 비용이 남은 몫보다 크다 - 보내지 않았다
    assert ledger.load_day(ledger.day_of(ledger.now())).T() <= ledger.cap_milli()


async def test_local_and_unknown_free_runs_need_no_approval(world, api):
    started = await api.post("/api/runs", json=run_body(model="local-test-api"))
    assert started.status_code == 200
    assert (await wait_run(api, started.json()["run_id"]))["status"] == "completed"
    assert gate.list_approvals() == [] and world.wire.sent == 0


async def test_a_mock_instance_whose_own_factory_declares_it_spends_nothing_leaves_the_gate_asleep(world, monkeypatch):
    """`NABLA_MOCK` 인스턴스의 앱 공장은 `main.py` 가 돈이 나가지 않는다고 스스로 밝힌다 - 그래서 스위치를 끄면 문이 가만히 있다. 실제 앱(`NABLA_MOCK` 없음)은 어떤 값으로도 꺼지지 않는다."""
    monkeypatch.delenv("NABLA_SPEND_GATE")
    app = create_app()
    assert app.state.adapter_factory.spends_money is False                                                       # 환경 변수가 아니라 이 선언이 면제의 근거다
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        started = await client.post("/api/runs", json=run_body())
        assert started.status_code == 200, started.text
        await wait_run(client, started.json()["run_id"])
    assert gate.list_approvals() == [] and world.wire.sent == 0
    monkeypatch.delenv("NABLA_MOCK")
    monkeypatch.setenv("NABLA_SPEND_GATE", "off")
    assert gate.inert() is False


async def test_the_mock_flag_alone_does_not_exempt_a_factory_that_does_not_declare_it(world, api, monkeypatch):
    """2회차 리뷰 P0 - 환경 변수만으로 면제하면 mock 환경에 주입된 실제 공장이 승인 · 상한 없이 돈다. 면제는 그 호출이 실제로 쓰는 공장이 스스로 밝힐 때뿐이다."""
    monkeypatch.delenv("NABLA_SPEND_GATE")
    assert gate.inert() is True                                                                                  # 환경은 mock 이다
    first = await api.post("/api/runs", json=run_body())                                                         # `world` 의 공장은 `spends_money` 를 밝히지 않았다
    assert first.status_code == 202 and first.json()["status"] == "needs_cost_approval"
    assert world.wire.sent == 0 and runs_on_disk(world) == []


async def test_an_injected_real_factory_in_a_mock_environment_is_gated_but_a_declared_one_is_not(world, api, monkeypatch):
    """`RunManager.start(adapter_factory=…)` - 분 틱(`Scheduler.fire`)이 호출별 전용 공장을 주입하는 길 그대로다."""
    monkeypatch.delenv("NABLA_SPEND_GATE")
    manager = world.app.state.manager
    models = storage.list_models()
    real_like = lambda entry: OpenAICompatAdapter(entry, transport=world.wire.transport)                          # noqa: E731
    with pytest.raises(RunRefused) as raised:
        manager.start(paid_struct(), "tick", "manual", models=models, source="automation", adapter_factory=real_like)
    assert raised.value.code == gate.NEEDS_COST_APPROVAL and world.wire.sent == 0
    assert manager.handles == {} and runs_on_disk(world) == []
    declared = lambda entry: MockAdapter(entry)                                                                   # noqa: E731
    declared.spends_money = False
    run_id = manager.start(paid_struct(), "tick", "manual", models=models, source="automation", adapter_factory=declared)
    assert (await wait_run(api, run_id))["status"] == "completed" and world.wire.sent == 0
    assert [doc for doc in gate.list_approvals() if doc["state"] == "approved"] == []


async def test_an_exempt_check_is_not_inherited_by_a_start_that_uses_a_factory_that_does_not_declare_it(world, monkeypatch):
    """확인 때는 스스로 밝힌 공장이었고 시작 때는 주입된 공장이다 - 앞의 면제를 물려받아 문을 비껴 가면 안 된다."""
    monkeypatch.delenv("NABLA_SPEND_GATE")
    models = storage.list_models()
    declared = lambda entry: MockAdapter(entry)                                                                   # noqa: E731
    declared.spends_money = False
    undeclared = lambda entry: OpenAICompatAdapter(entry, transport=world.wire.transport)                          # noqa: E731
    admitted = gate.admit(structure=paid_struct(), query="q", mode="manual", adapter_factory=declared, phase="check", models=models)
    assert admitted is gate.EXEMPT
    assert gate.admit(structure=paid_struct(), query="q", mode="manual", adapter_factory=declared, phase="start", admitted=admitted, run_id="r1", models=models) is None
    with pytest.raises(RunRefused) as raised:
        gate.admit(structure=paid_struct(), query="q", mode="manual", adapter_factory=undeclared, phase="start", admitted=admitted, run_id="r2", models=models)
    assert raised.value.code == gate.NEEDS_COST_APPROVAL and world.wire.sent == 0


async def test_a_factory_that_declares_it_spends_nothing_is_exempt(world, api):
    tagged = lambda entry: MockAdapter(entry)                                                                   # noqa: E731
    tagged.spends_money = False
    world.app.state.adapter_factory = tagged
    started = await api.post("/api/runs", json=run_body())
    assert started.status_code == 200 and (await wait_run(api, started.json()["run_id"]))["status"] == "completed"
    assert gate.list_approvals() == []


# ═══ 대화 예산 - 봇 대화의 노드 하나 run ══════════════════════════════════════════════
# 채팅 턴이 걷힌 뒤(D651 3단계) 대화마다의 예산을 쓰는 run 은 봇 대화 · 공유 세션의 차례다 - 그 차례는 노드 하나 run(`POST /api/runs` 의 `agent`)을 프로세스 안에서
# 대화 id(`session_id` - 요청 본문으로는 못 싣는다)와 `source: chat` 으로 연다. 시작 문은 팀 run 과 같은 `_launch` 의 문이다
@pytest.fixture
def chat_agents(world):
    """종량 모델 · 로컬 모델에 묶인 로스터 에이전트 - 봇 대화가 대화의 에이전트로 돌린다."""
    install(world.root, agents=[agent_doc(), agent_doc("local-agent", "local-test-api", model="local-model", name="Local Agent")])


class Turn:
    """봇 대화 차례의 시작 결과 - 거절(비용 승인 카드)이면 그 상태와 몸(`RunRefused.body`), 시작이면 200 과 run id."""

    def __init__(self, status_code: int, body: dict):
        self.status_code, self.body = status_code, body


async def bot_turn(world, session, text="hi", agent="paid-agent"):
    try:
        out = await world.app.state.manager.launchers.team_run(RunRequest(query=text, agent={"id": agent}, source="chat"), session_id=session)
    except RunRefused as exc:
        return Turn(exc.status, exc.body())
    return Turn(200, out)


async def test_a_conversation_needs_one_budget_and_the_second_instruction_uses_what_is_left_of_it(world, api, chat_agents):
    first = await bot_turn(world, "chat-one")
    assert first.status_code == 202 and first.body["status"] == "needs_cost_approval" and world.wire.sent == 0
    aid = first.body["approval_id"]
    doc = gate.read_approval(aid)
    assert doc["scope"] == "chat_session" and doc["chat_id"] == "chat-one"
    await approve(api, aid, usd=0.5)
    assert ledger.today_summary()["reserved_usd_milli"] == 500                                                 # 대화 예산은 승인 때 통째로 건다
    one = await bot_turn(world, "chat-one")
    assert one.status_code == 200, one.body
    await wait_run(api, one.body["run_id"])
    left = ledger.status(aid, since=gate.since_day(gate.read_approval(aid)))["R"]
    assert 0 < left < 500 and world.wire.sent == 1
    two = await bot_turn(world, "chat-one", "and again")                                                       # 새 승인 없이 같은 예산을 쓴다
    assert two.status_code == 200
    await wait_run(api, two.body["run_id"])
    assert world.wire.sent == 2 and len(gate.list_approvals(scope="chat_session")) == 1
    assert ledger.approval_spend(aid)["requests"] == 2 and ledger.status(aid, since=gate.since_day(gate.read_approval(aid)))["R"] < left


async def test_the_unused_share_of_one_conversation_is_not_given_to_another(world, api, chat_agents):
    one = (await bot_turn(world, "chat-one")).body
    await approve(api, one["approval_id"], usd=0.5)
    other = await bot_turn(world, "chat-two")
    assert other.status_code == 202 and other.body["approval_id"] != one["approval_id"] and world.wire.sent == 0      # 다른 대화는 자기 승인이 필요하다
    await approve(api, other.body["approval_id"], usd=0.5)
    assert ledger.today_summary()["reserved_usd_milli"] == 1000                                                  # 두 몫이 따로 걸려 있다 - 겹쳐 배정되지 않는다
    spent_before = ledger.today_summary()["spent_usd_milli"]
    await wait_run(api, (await bot_turn(world, "chat-two")).body["run_id"])
    assert ledger.status(one["approval_id"], since=gate.since_day(gate.read_approval(one["approval_id"])))["R"] == 500
    assert ledger.today_summary()["spent_usd_milli"] > spent_before


async def test_a_conversation_whose_budget_ran_out_is_refused_before_the_send(world, api, chat_agents):
    card = (await bot_turn(world, "chat-tiny")).body
    await approve(api, card["approval_id"], usd=0.001)                                                          # 요청 하나도 못 받는 몫
    started = await bot_turn(world, "chat-tiny")
    assert started.status_code == 200
    done = await wait_run(api, started.body["run_id"])
    assert done["status"] == "failed" and world.wire.sent == 0
    node = done["node_executions"][0]
    assert node["status"] == "failed" and node["reason"] == "spend_limit_reached" and node["error"].startswith("api: spend limit reached")


async def test_a_conversation_on_a_free_model_is_unchanged(world, api, chat_agents):
    started = await bot_turn(world, "free-chat", agent="local-agent")
    assert started.status_code == 200 and gate.list_approvals() == []


# ═══ 재개 ═══════════════════════════════════════════════════════════════════════
async def test_a_resume_is_a_new_start_and_does_not_borrow_the_original_approval(world, api):
    card = (await api.post("/api/runs", json=run_body())).json()
    await approve(api, card["approval_id"])
    first = (await api.post("/api/runs", json=run_body())).json()
    done = await wait_run(api, first["run_id"])
    await wait_state(card["approval_id"])
    # 끝난 run 은 재개하지 않는다 - 중단된 것처럼 기록을 고친다(시험 뿌리 안의 사본이다)
    path = next((world.root / "runs").glob(f"*/run_{first['run_id']}/run.json"))
    doc = json.loads(path.read_text(encoding="utf-8"))
    doc["status"] = "stopped"
    path.write_text(json.dumps(doc), encoding="utf-8")
    sent_before = world.wire.sent
    resumed = await api.post(f"/api/runs/{first['run_id']}/resume")
    assert resumed.status_code == 202 and resumed.json()["status"] == "needs_cost_approval" and resumed.json()["approval_id"] != card["approval_id"]
    assert world.wire.sent == sent_before and done["status"] == "completed"
    await approve(api, resumed.json()["approval_id"])
    again = await api.post(f"/api/runs/{first['run_id']}/resume")
    assert again.status_code == 200 and again.json()["resumed_from"] == first["run_id"]
    await wait_run(api, again.json()["run_id"])


# ═══ 마지막 방어선 - `_launch` 를 거치지 않는 시작자(분 틱) ═════════════════════════
def paid_struct():
    from backend.single import solo_structure

    return solo_structure(PAID_ID)


async def test_a_start_that_skips_launch_is_stopped_by_the_door_inside_the_manager_and_leaves_nothing(world):
    manager = world.app.state.manager
    before = ledger.today_summary()
    with pytest.raises(RunRefused) as raised:
        manager.start(paid_struct(), "scheduled", "manual", models=storage.list_models())
    assert raised.value.status == 202 and raised.value.code == gate.NEEDS_COST_APPROVAL and raised.value.payload["approval_id"].startswith("spa_")
    assert world.wire.sent == 0 and runs_on_disk(world) == [] and manager.handles == {} and ledger.today_summary() == before
    pending = gate.list_approvals(states=("pending",))
    assert len(pending) == 1 and pending[0]["scope"] == "run"                                                    # 그 틱의 승인 대기가 Inbox 에 남는다


async def test_the_routine_tick_runs_nothing_without_approval_and_one_run_with_it(world, api):
    """`automations.scheduler.fire` 가 부르는 `manager.start` 의 경로 그대로다 - 승인한 뒤 같은 틱이 오면 돈다."""
    manager = world.app.state.manager
    models = storage.list_models()
    with pytest.raises(RunRefused) as raised:
        manager.start(paid_struct(), "tick", "manual", models=models, source="routine")
    await approve(api, raised.value.payload["approval_id"], usd=1.0)
    run_id = manager.start(paid_struct(), "tick", "manual", models=models, source="routine")
    await wait_run(api, run_id)
    assert world.wire.sent == 1


# ═══ 예외 없음 - Del 의 설계 턴 예외(`design.del`)는 그 턴과 함께 걷혔다(D651 3단계) ═══════════════════════════
async def test_a_run_tagged_with_dels_name_goes_through_the_door_like_any_other(world):
    """Nabla 실행기 위의 Del 설계 턴이 없어졌으므로 꼬리표(`platform_agent`)는 더 면제가 아니다 - 그 꼬리표를 단 run 도, Del 이 띄운 팀 run 도 같은 문을
    지난다(종량이면 승인 전에는 거절). 면제는 그 호출이 쓰는 공장의 자기 선언 하나다(`non_spending_factory`)."""
    untagged = lambda entry: OpenAICompatAdapter(entry)                                                          # noqa: E731
    for tag in ("del", "nabla", None):
        with pytest.raises(RunRefused):
            gate.admit(structure=paid_struct(), query="design", mode="chat", platform_agent=tag, adapter_factory=untagged, phase="check",
                       models=storage.list_models())
        with pytest.raises(RunRefused):
            gate.admit(structure=paid_struct(), query="design", mode="chat", platform_agent=tag, adapter_factory=untagged, models=storage.list_models())


# ═══ 노드 대화 ═══════════════════════════════════════════════════════════════════
async def test_a_node_chat_on_a_paid_model_needs_its_own_approval_and_the_next_message_uses_the_same_budget(world, api):
    card = (await api.post("/api/runs", json=run_body())).json()
    await approve(api, card["approval_id"])
    run = (await api.post("/api/runs", json=run_body())).json()
    await wait_run(api, run["run_id"])
    await wait_state(card["approval_id"])
    node = PAID_ID
    sent = world.wire.sent
    ask = await api.post(f"/api/runs/{run['run_id']}/nodes/{node}/chat", json={"message": "tell me more"})
    assert ask.status_code == 202, ask.text
    out = ask.json()
    assert out["status"] == "needs_cost_approval" and out["ok"] is False and out["error"] == "needs_cost_approval" and out["approval_id"].startswith("spa_")
    assert world.wire.sent == sent                                                                              # 메시지는 보내지 않았다
    assert gate.read_approval(out["approval_id"])["scope"] == "node_chat"
    await approve(api, out["approval_id"], usd=0.5)
    first = await api.post(f"/api/runs/{run['run_id']}/nodes/{node}/chat", json={"message": "tell me more"})
    assert first.status_code == 200 and first.json()["ok"] is True and world.wire.sent == sent + 1
    second = await api.post(f"/api/runs/{run['run_id']}/nodes/{node}/chat", json={"message": "and then?"})
    assert second.status_code == 200 and second.json()["ok"] is True and world.wire.sent == sent + 2              # 같은 대화의 다음 메시지는 남은 몫을 쓴다
    assert len(gate.list_approvals(scope="node_chat")) == 1


async def test_a_node_chat_on_a_model_with_no_proven_cap_is_refused(world, api):
    card = (await api.post("/api/runs", json=run_body())).json()
    await approve(api, card["approval_id"])
    run = (await api.post("/api/runs", json=run_body())).json()
    await wait_run(api, run["run_id"])
    install(world.root, evidence=[])
    sent = world.wire.sent
    reply = await api.post(f"/api/runs/{run['run_id']}/nodes/{PAID_ID}/chat", json={"message": "more?"})
    assert reply.status_code == 200 and reply.json()["ok"] is False and reply.json()["error"] == "cost_bound_unavailable"
    assert reply.json()["reason"] == "output_cap" and world.wire.sent == sent


async def test_a_node_chat_in_a_mock_environment_follows_the_factory_declaration_not_the_flag(world, api, monkeypatch):
    """노드 대화 문도 시작 문과 같은 근거 하나다(2회차 리뷰 P0의 같은 전제) - 이 대화가 실제로 쓰는 공장이 돈이 안 나간다고 밝혔을 때만 비킨다."""
    card = (await api.post("/api/runs", json=run_body())).json()
    await approve(api, card["approval_id"])
    run = (await api.post("/api/runs", json=run_body())).json()
    await wait_run(api, run["run_id"])
    await wait_state(card["approval_id"])
    monkeypatch.delenv("NABLA_SPEND_GATE")                                                                       # 이제 mock 환경 변수만 남았다
    assert gate.inert() is True
    sent = world.wire.sent
    ask = await api.post(f"/api/runs/{run['run_id']}/nodes/{PAID_ID}/chat", json={"message": "tell me more"})
    assert ask.status_code == 202 and ask.json()["status"] == "needs_cost_approval" and world.wire.sent == sent   # 선언이 없는 공장은 환경 변수로 면제되지 않는다
    tagged = lambda entry: MockAdapter(entry)                                                                   # noqa: E731
    tagged.spends_money = False
    world.app.state.adapter_factory = tagged
    free = await api.post(f"/api/runs/{run['run_id']}/nodes/{PAID_ID}/chat", json={"message": "tell me more"})
    assert free.status_code == 200 and free.json()["ok"] is True and world.wire.sent == sent                      # 스스로 밝힌 공장은 지난다 - 어댑터는 mock 이라 전송 0
