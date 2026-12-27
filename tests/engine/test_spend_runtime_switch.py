"""시작 뒤에 짝을 바꾸는 길도 비용 문을 지난다 - 노드의 폴백 · 풀의 실행 중 배정 (Nebula N1 design §6.4 「실행 중의 짝 바꿈」, 모두 밀폐).

러너가 모델에 보내는 자리는 `_invoke` 안의 `session.send` 하나이고 그 바로 앞의 승인 경계(`_authorized_dispatch`)가 호출마다 **실효 짝**을 판정한다. 구독 · 로컬이면 지금 그대로, 종량 · 모름이면
이 run 의 승인한 짝 목록에 있고 상한을 구할 수 있을 때만 그 짝의 훅을 건네고 아니면 **보내지 않는다.** 시작 문이 주지 않은 문맥(Del 의 설계 턴 · CLI · 시험)에서는 아무것도 바뀌지 않는다.
어댑터는 `MockAdapter` 의 기록형 하위 클래스이고 훅(`_spend_guard`)이 있으면 그것으로 예약 · 정산을 흉내 낸다 - 모델 · 네트워크는 하나도 부르지 않는다.
"""
from __future__ import annotations

import asyncio
import json
import shutil

import pytest

from backend import spend_gate as gate
from backend import spend_ledger as ledger
from backend import storage
from backend.executor.adapters.base import AdapterResult
from backend.executor.adapters.mock import MockAdapter
from backend.executor.team_runner import TeamRunner
from _m2_helpers import node, team
from _paths import REPO_ROOT
from _spend_helpers import PAID_ID, agent_doc, evidence_row, install, local_entry, make_approval, paid_entry

pytestmark = pytest.mark.spend_gate  # 비용 문을 재는 파일 - 시험의 기본은 문이 잠들어 있다(tests/conftest.py `_hermetic_spend_gate`)

A = paid_entry(PAID_ID, model="paid-model", max_tokens=200)
B = paid_entry("paid-b-api", model="paid-b-model", max_tokens=200)
FREE = local_entry("free-api", model="free-model")
UNPROVEN = paid_entry("unproven-api", model="unproven-model", max_tokens=200)           # 증거 행이 없다


@pytest.fixture
def world(tmp_path, monkeypatch):
    registry = tmp_path / "registry"
    shutil.copytree(REPO_ROOT / "registry", registry)
    install(tmp_path, entries=[A, B, FREE, UNPROVEN], agents=[agent_doc("paid-agent"), agent_doc("paid-two", name="Paid Two", model_id="paid-b-api", model="paid-b-model")],
            evidence=[evidence_row(A), evidence_row(B)])
    monkeypatch.setattr(storage, "root", lambda: tmp_path)
    monkeypatch.setattr(storage, "registry_dir", lambda: registry)
    monkeypatch.setenv("PAID_TEST_API_KEY", "sk-test-not-a-real-key")
    models = json.loads((registry / "models.json").read_text(encoding="utf-8"))
    return tmp_path, registry, models


class Recorder(MockAdapter):
    """호출마다 (모델 id, 훅이 건네졌는가)를 적는다. 훅이 있으면 그것으로 예약 · 정산을 흉내 낸다 - 훅이 거절하면 어댑터는 그 오류로 실패한다."""

    log: list[tuple[str, bool]] = []

    async def call(self, prompt, node_spec, workspace_dir, **kw):
        mid = (node_spec.get("model") or {}).get("id")
        guard = node_spec.get("_spend_guard")
        type(self).log.append((mid, guard is not None))
        if guard is not None:
            got = guard.reserve({"model": "m", "max_tokens": 5000, "messages": [{"role": "user", "content": prompt[:20]}]})        # 5000 토큰 상한 = 최악 비용 20 밀리달러
            if not hasattr(got, "settle"):
                return AdapterResult(text="", duration=0.0, ok=False, error=got.error)
            got.settle({"prompt_tokens": 5, "completion_tokens": 3}, "stop")
        return await super().call(prompt, node_spec, workspace_dir, **kw)


def runner(world, struct, *, spend=None, **kw):
    root, registry, models = world
    Recorder.log = []
    r = TeamRunner(struct, "q", registry_dir=registry, runs_root=root / "runs", adapter_factory=lambda e: Recorder(e), models=models, timeout_grace=0.0, **kw)
    r.spend = spend
    return r


def go(r):
    return asyncio.run(r.run())


def approval_for(*entries, scope="run", budget=1000, key="k", state="approved", agent=""):
    """승인 하나 - 짝 목록은 `entries` 의 각 (`agent`, 모델 id, 기본 모델)이다(노드가 에이전트를 안 가리키면 빈 문자열). 오늘 장부에 `budget` 만큼 건다."""
    doc = make_approval(scope=scope, entry=entries[0], agent_id=agent, approved_milli=budget, key=key, state=state)
    for extra in entries[1:]:
        extra_pair = gate.make_pair(agent_id=agent, harness=extra["id"], model=gate.effective_model(extra))
        doc = gate.patch_approval(doc["approval_id"], pairs=[*doc["pairs"], {**extra_pair, "role": "fallback", "billing_basis": "api_row", "estimate_usd_milli": 10}])
    return doc


def spend_for(doc, scope="run"):
    return gate.RunSpend(scope=scope, approval=gate.read_approval(doc["approval_id"]))


def quota_main(*fallbacks, main="free-api", sub="quota-fail"):
    return team([node("a", model={"id": main, "submodel": sub}, fallback_models=list(fallbacks))], [], "a", policy={"on_node_failure": "abort", "retry_per_node": 0})


def skipped(out):
    return [f for f in out["model_fallbacks"] if f.get("reason") == "skipped"]


# ═══ 노드의 폴백 ════════════════════════════════════════════════════════════
def test_a_quota_failure_never_falls_back_to_a_paid_model_that_nobody_approved(world):
    r = runner(world, quota_main({"id": PAID_ID}), spend=gate.RunSpend(scope="run"))                # 승인 없는 run - 구독 · 로컬 주 모델뿐
    out = go(r)
    assert Recorder.log == [("free-api", False)]                                                      # 종량 폴백의 전송 0
    assert out["status"] == "failed"
    skip = skipped(out)
    assert len(skip) == 1 and skip[0]["to"] == PAID_ID and skip[0]["skip_reason"].startswith(f"Skipped {PAID_ID}: its cost is not covered")
    assert ledger.today_summary()["reserved_usd_milli"] == 0 and ledger.load_day(ledger.day_of(ledger.now())).requests == {}


def test_a_proactive_quota_switch_is_judged_the_same_way(world, monkeypatch):
    """사전 쿼터 전환(`_provider_over_threshold`)도 같은 고르는 자리를 지난다 - 종량 후보는 승인 없이는 고르지 않는다."""
    r = runner(world, team([node("a", model={"id": "free-api"}, fallback_models=[{"id": PAID_ID}])], [], "a"), spend=gate.RunSpend(scope="run"))
    monkeypatch.setattr(TeamRunner, "_provider_over_threshold", lambda self, entry, agent: entry.get("id") == "free-api")
    out = go(r)
    assert all(mid != PAID_ID for mid, _ in Recorder.log) and skipped(out)


def test_only_the_approved_fallback_is_used_and_it_is_called_through_its_own_hook(world):
    doc = approval_for(A)
    spend = spend_for(doc)
    r = runner(world, quota_main({"id": "paid-b-api"}, {"id": PAID_ID}), spend=spend)                 # B 는 승인 밖 · A 는 승인 안
    out = go(r)
    assert out["status"] == "completed"
    assert Recorder.log == [("free-api", False), (PAID_ID, True)]                                      # B 는 보내지 않았고 A 는 훅과 함께 갔다
    assert [s["to"] for s in skipped(out)] == ["paid-b-api"]
    lines = [json.loads(x) for x in ledger.day_path(ledger.day_of(ledger.now())).read_text(encoding="utf-8").splitlines()]
    assert [x["kind"] for x in lines if x["kind"].startswith("request.")] == ["request.reserve", "request.settle"]
    assert ledger.approval_spend(doc["approval_id"])["requests"] == 1


def test_an_exhausted_budget_stops_the_node_and_never_falls_back_to_anything(world):
    """예산 소진 - 어댑터가 `api: spend limit reached` 로 끝나면 폴백(구독 짝 포함)으로 넘어가 우회하지 않는다."""
    doc = approval_for(A, budget=1)                                                                    # 요청 하나도 못 받는 몫
    r = runner(world, team([node("a", model={"id": PAID_ID}, fallback_models=[{"id": "free-api"}])], [], "a"), spend=spend_for(doc))
    out = go(r)
    assert out["status"] == "failed" and Recorder.log == [(PAID_ID, True)]                              # 구독 · 로컬 폴백도 부르지 않았다
    ex = out["node_executions"][0]
    assert ex["status"] == "failed" and ex["reason"] == "spend_limit_reached" and ex["error"].startswith("api: spend limit reached")
    assert out["model_fallbacks"] == []


def test_a_fallback_candidate_that_ends_in_a_cost_refusal_stops_the_chain(world):
    doc = approval_for(A, B, budget=1)                                                                 # 둘 다 승인 목록에 있지만 몫이 없다
    r = runner(world, quota_main({"id": PAID_ID}, {"id": "paid-b-api"}), spend=spend_for(doc))
    out = go(r)
    assert Recorder.log == [("free-api", False), (PAID_ID, True)]                                      # A 가 비용 거절로 끝났다 - B 는 보내지 않는다
    assert out["status"] == "failed" and out["node_executions"][-1]["reason"] == "spend_limit_reached"


def test_the_start_pair_without_an_approval_is_refused_at_the_boundary_and_no_hook_is_handed_over(world):
    r = runner(world, team([node("a", model={"id": PAID_ID})], [], "a"), spend=gate.RunSpend(scope="run"))
    out = go(r)
    assert Recorder.log == [] and out["status"] == "failed"                                            # 어댑터에 닿기 전에 막혔다
    ex = out["node_executions"][0]
    assert ex["status"] == "failed" and ex["reason"] == "needs_cost_approval" and ex["error"] == gate.NEEDS_COST_APPROVAL
    assert [x["code"] for x in r.spend.refusals] == [gate.NEEDS_COST_APPROVAL] and out["node_states"]["a"]["state"] == "failed"


def test_a_pair_whose_cap_cannot_be_proved_is_refused_even_when_it_is_in_the_approval(world):
    doc = approval_for(UNPROVEN)
    r = runner(world, team([node("a", model={"id": "unproven-api"})], [], "a"), spend=spend_for(doc))
    out = go(r)
    assert Recorder.log == [] and out["node_executions"][0]["reason"] == gate.COST_BOUND_UNAVAILABLE


def test_a_free_pair_is_not_judged_at_all_and_carries_no_hook(world):
    r = runner(world, team([node("a", model={"id": "free-api"})], [], "a"), spend=gate.RunSpend(scope="run"))
    out = go(r)
    assert out["status"] == "completed" and Recorder.log == [("free-api", False)]


def test_without_a_spend_context_nothing_changes_for_a_paid_fallback(world):
    """시작 문이 문맥을 주지 않는 곳(Del 의 설계 턴 · CLI · 시험)은 종전과 같다 - 폴백이 그냥 간다."""
    r = runner(world, quota_main({"id": PAID_ID}), spend=None)
    out = go(r)
    assert out["status"] == "completed" and Recorder.log == [("free-api", False), (PAID_ID, False)] and skipped(out) == []


def test_the_retry_of_the_same_pair_is_judged_again_and_a_json_retry_too(world):
    """승인 경계는 첫 시도만이 아니라 재시도마다 지난다 - 한 노드가 같은 짝을 여러 번 불러도 호출마다 판정한다."""
    doc = approval_for(A, budget=2000)
    struct = team([node("a", model={"id": PAID_ID}, output_contract="structured_json", output_schema={"verdict": "pass|fail"})], [], "a",
                  policy={"on_node_failure": "abort", "retry_per_node": 1})
    r = runner(world, struct, spend=spend_for(doc))
    out = go(r)
    assert out["status"] in ("completed", "failed") and Recorder.log and all(guard for _, guard in Recorder.log)
    assert ledger.approval_spend(doc["approval_id"])["requests"] == len(Recorder.log)                  # 호출마다 예약 한 번


# ═══ 풀의 실행 중 배정 ══════════════════════════════════════════════════════
def pool_runner(world, spend):
    template = node("worker", model={"id": PAID_ID}, is_template=True, pool=["paid-agent", "paid-two"])
    return runner(world, team([template], [], "worker"), spend=spend)


def test_the_pool_check_refuses_a_paid_member_nobody_approved_and_lets_an_approved_or_free_one_through(world):
    r = pool_runner(world, gate.RunSpend(scope="run"))
    inst = {"id": "worker#0", "agent_ref": "paid-agent", "model": {"id": PAID_ID}}
    reason = r._dispatch_refusal(inst, inst["agent_ref"])
    assert reason and "approved cost gate" in reason                                                     # 승인 없는 종량 담당 - 배정 전에 거절한다
    doc = approval_for(A, agent="paid-agent")                                                            # 풀 담당의 짝은 에이전트 id 가 든다
    covered = pool_runner(world, spend_for(doc))
    assert covered._dispatch_refusal(inst, "paid-agent") is None
    other = {"id": "worker#1", "agent_ref": "paid-two", "model": {"id": "paid-b-api"}}
    assert "approved cost gate" in (covered._dispatch_refusal(other, "paid-two") or "")                              # 승인 목록에 없는 다른 담당
    free = {"id": "worker#2", "agent_ref": "paid-agent", "model": {"id": "free-api"}}
    assert pool_runner(world, gate.RunSpend(scope="run"))._dispatch_refusal(free, "paid-agent") is None                # 로컬 담당은 그대로
    assert pool_runner(world, None)._dispatch_refusal(inst, "paid-agent") is None                                       # 문맥이 없으면 종전과 같다


def test_an_unprovable_pool_member_is_refused_with_the_cap_reason(world):
    r = pool_runner(world, gate.RunSpend(scope="run"))
    inst = {"id": "worker#3", "agent_ref": "paid-agent", "model": {"id": "unproven-api"}}
    assert "cannot cap its cost" in (r._dispatch_refusal(inst, inst["agent_ref"]) or "")
