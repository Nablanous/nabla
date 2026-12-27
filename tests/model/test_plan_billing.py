"""요금제로 쓰는 AI 앱은 요금제로 본다(D863) — 벤더가 남은 양을 답한 로그인은 구독이고, 모르는 것은 사람에게 한 번 묻고, 그 답은 그 계정으로 도는 에이전트 모두의 것이다."""
from __future__ import annotations

import json

import pytest

from backend import agent_billing, agent_bindings, plan_terms, spend_gate as gate, storage, usage
from backend.accounts import store

WINDOWS = [{"id": "gemini-5h", "label": "Gemini · 5h", "percent": 20.0}]
MODELS = [
    {"id": "antigravity", "interface": "cli", "command": "agy", "cli_model": "gemini-carbon"},
    {"id": "kimi", "interface": "cli", "command": "kimi", "cli_model": "kimi-code/kimi-for-coding"},
    {"id": "opencode", "interface": "cli", "command": "opencode", "cli_model": "agent-default"},
]


def _agent(aid, model, *, made_as="base", name=None, **more):
    return {"id": aid, "name": name or aid, "runtime": "cli", "engine": {"model_id": model}, "provenance": {"source": "form", "made_as": made_as}, **more}


@pytest.fixture
def pc(tmp_path, monkeypatch):
    """임시 뿌리 — 설치된 앱 셋과 그 위에 지은 에이전트들. `read` 에 적은 벤더만 남은 양을 답하고, 물은 벤더는 `asked` 에 남는다."""
    monkeypatch.setattr(storage, "root", lambda: tmp_path)
    monkeypatch.setattr(storage, "registry_dir", lambda: tmp_path / "registry")
    (tmp_path / "registry" / "roster").mkdir(parents=True)
    (tmp_path / "registry" / "models.json").write_text(json.dumps(MODELS), encoding="utf-8")
    for doc in (_agent("agy", "antigravity", name="Antigravity"), _agent("kimi", "kimi", name="Kimi"), _agent("opencode", "opencode", name="OpenCode"),
                _agent("reviewer", "opencode", made_as="custom", name="Reviewer")):
        (tmp_path / "registry" / "roster" / f"{doc['id']}.json").write_text(json.dumps(doc), encoding="utf-8")
    world = {"read": {}, "asked": []}

    def provider(name, fn, refresh, **kw):
        world["asked"].append(name)
        usage._cache[name] = (0.0, world["read"].get(name, {"status": "no_auth"}))
        return usage._cache[name][1]

    monkeypatch.setattr(usage, "_cache", {})
    monkeypatch.setattr(usage, "_provider", provider)
    monkeypatch.setattr(usage, "disabled_providers", lambda **kw: set())
    return world


def _entry(model):
    return next(m for m in MODELS if m["id"] == model)


def _class(aid, model, submodel="", **kw):
    entry = _entry(model)
    got = gate.classify_pair(gate.make_pair(agent_id=aid, harness=model, model=submodel or gate.effective_model(entry), effort=""), entry, **kw)
    return got["class"], got["basis"]


def _ok(windows=WINDOWS):
    return {"status": "ok", "account": {"status": "ok", "windows": windows}}


def test_a_plan_whose_official_meter_answers_is_a_subscription(pc):
    pc["read"]["antigravity"] = pc["read"]["kimi"] = _ok()
    assert _class("agy", "antigravity") == (gate.SUBSCRIPTION, "official_status")
    assert _class("kimi", "kimi") == (gate.SUBSCRIPTION, "official_status")
    assert pc["asked"] == ["antigravity", "kimi"] and _class("agy", "antigravity") and pc["asked"] == ["antigravity", "kimi"]      # 한 번만 묻는다


def test_no_answer_from_the_meter_stays_unknown_and_so_pay_per_use(pc):
    pc["read"]["antigravity"] = {"status": "ok", "account_status": "auth_expired"}       # 기록은 있는데 계정이 답하지 않았다
    pc["read"]["kimi"] = _ok(windows=[])
    for aid, model in (("agy", "antigravity"), ("kimi", "kimi"), ("opencode", "opencode")):
        assert _class(aid, model) == (gate.METERED, "unknown")
    assert "opencode" not in pc["asked"]                                                 # 남은 양을 읽을 길이 없는 벤더는 묻지 않는다


def test_a_person_s_own_quota_number_is_not_the_vendor_s_answer(pc):
    pc["read"]["kimi"] = {"status": "ok", "quota_known": True, "quota": {"weekly_tokens": 5}, "percent": 40.0, "windows": WINDOWS}
    assert _class("kimi", "kimi") == (gate.METERED, "unknown")


def test_a_short_failure_keeps_the_answer_and_a_sign_out_does_not(pc):
    usage._cache["antigravity"] = (0.0, {"status": "error", "failure_kind": "network", "last_ok": {"windows": WINDOWS}})
    assert _class("agy", "antigravity")[0] == gate.SUBSCRIPTION
    usage._cache["antigravity"] = (0.0, {"status": "no_auth"})
    assert _class("agy", "antigravity") == (gate.METERED, "unknown")


def test_kimi_s_plan_covers_only_its_own_models_and_an_agent_with_its_own_environment_is_not_the_default_sign_in(pc):
    pc["read"]["antigravity"] = pc["read"]["kimi"] = _ok()
    assert _class("kimi", "kimi", "moonshot/kimi-k3") == (gate.METERED, "unknown")
    assert agent_billing.plan(_agent("x", "antigravity", engine={"model_id": "antigravity", "env": {"SOME_HOME": "D:/x"}})) is None


def test_the_event_loop_never_asks_a_vendor_and_a_person_s_answer_makes_asking_needless(pc):
    assert _class("agy", "antigravity", cached_only=True) == (gate.METERED, "unknown") and pc["asked"] == []
    store.declare_billing("agy", "metered")
    assert _class("agy", "antigravity") == (gate.METERED, "declared") and pc["asked"] == []


def test_one_answer_covers_every_agent_that_runs_on_that_account(pc):
    assert _class("reviewer", "opencode") == (gate.METERED, "unknown") and gate.account_of("reviewer") == "opencode"
    store.declare_billing("opencode", "subscription")
    assert _class("opencode", "opencode") == _class("reviewer", "opencode") == (gate.SUBSCRIPTION, "declared")
    store.declare_billing("reviewer", "metered")                                         # 그 에이전트에게 따로 적은 답이 먼저다
    assert _class("reviewer", "opencode") == (gate.METERED, "declared")


def test_a_studio_agent_takes_the_answer_of_the_account_it_is_bound_to(pc, monkeypatch):
    monkeypatch.setattr(agent_bindings, "get", lambda aid: {"agent": aid, "base_agent": "opencode"} if aid == "reviewer" else None)
    store.declare_billing("opencode", "subscription")
    assert gate.account_of("reviewer") == "opencode" and _class("reviewer", "opencode") == (gate.SUBSCRIPTION, "declared")


# ── 물음과 거절의 말 ──────────────────────────────────────────────────────
def _items(*agents):
    nodes = [{"id": f"n{i}", "agent_ref": aid, "model": {"id": model}} for i, (aid, model) in enumerate(agents)]
    return gate.plan_items(nodes, MODELS)


def test_the_refusal_asks_once_for_each_account_by_the_name_a_person_knows(pc):
    no = gate.uncapped(_items(("reviewer", "opencode"), ("opencode", "opencode"), ("agy", "antigravity")))
    assert no["ask"] == [{"agent_id": "agy", "name": "Antigravity"}, {"agent_id": "opencode", "name": "OpenCode"}]
    assert no["message"] == ("Nabla does not know how Antigravity and OpenCode are billed, so nothing was started. "
                             "Say once in Settings › Spend whether it is a subscription or pay-per-use.")
    assert no["reason"] == "transport" and len(no["unbounded"]) == 3


def test_a_known_pay_per_use_member_is_named_first_because_an_answer_would_not_help(pc):
    store.declare_billing("agy", "metered")
    no = gate.uncapped(_items(("opencode", "opencode"), ("agy", "antigravity")))
    assert no["ask"] == [] and no["message"].startswith("Nabla cannot cap what Antigravity would spend. ") and "(transport)" not in no["message"]


# ── 스웜 ─────────────────────────────────────────────────────────────────
def _swarm(workers, **block):
    ids = {aid: f"w-{aid}" for aid, _ in workers}
    lead = {"id": "lead", "agent_ref": workers[0][0], "model": {"id": workers[0][1]}, "swarm": {"workers": list(ids.values()), **block}}
    return [lead, *({"id": ids[aid], "agent_ref": aid, "model": {"id": model}} for aid, model in workers)]


def _roles(nodes):
    return {it["pair"]["agent_id"]: it["role"] for it in gate.plan_items(nodes, MODELS)}


def test_an_unknown_worker_leaves_its_seat_empty_and_the_swarm_starts(pc):
    pc["read"]["antigravity"] = _ok()
    nodes = _swarm([("agy", "antigravity"), ("opencode", "opencode")])
    assert _roles(nodes) == {"agy": "start", "opencode": "pool"} and gate.uncapped(gate.plan_items(nodes, MODELS)) is None
    spend = gate.RunSpend(items=gate.plan_items(nodes, MODELS))
    seat = spend.judge(_entry("opencode"), gate.make_pair(agent_id="opencode", harness="opencode", model="agent-default", effort=""))
    assert seat["ok"] is False and seat["error"] == gate.COST_BOUND_UNAVAILABLE                      # 그 자리는 부르지 못한다 - 돈이 나가지 않는다
    assert spend.allows(_entry("opencode"), gate.make_pair(agent_id="opencode", harness="opencode", model="agent-default", effort="")) == (
        "Skipped OpenCode: Nabla does not know how it is billed. Say once in Settings › Spend whether it is a subscription or pay-per-use.")


@pytest.mark.parametrize("workers, block", [
    ([("opencode", "opencode"), ("reviewer", "opencode")], {}),                                       # 아무도 남지 않는다
    ([("opencode", "opencode"), ("agy", "antigravity")], {}),                                         # 나누는 이를 모른다
    ([("agy", "antigravity"), ("opencode", "opencode")], {"specialists": ["w-agy"]}),                 # 남는 이가 제 조각만 맡는다
    ([("agy", "antigravity"), ("opencode", "opencode")], {"exam": "evr_0123456789abcdef", "items": [{"task": "t", "worker": "w-opencode"}]}),    # 답할 일꾼이 정해졌다
])
def test_a_swarm_that_cannot_do_without_the_unknown_one_still_asks(pc, workers, block):
    pc["read"]["antigravity"] = _ok()
    assert gate.uncapped(gate.plan_items(_swarm(workers, **block), MODELS))["ask"]


# ── 요금제의 조건 ─────────────────────────────────────────────────────────
def test_kimi_s_plan_stays_out_of_unattended_work_and_its_spare_place_is_dropped(pc):
    said = "Kimi Code's plan is for interactive use only"
    assert plan_terms.interactive_only(_agent("kimi", "kimi")) == said and plan_terms.interactive_only(_agent("agy", "antigravity")) is None
    team = {"graph": {"nodes": [{"id": "a", "agent_ref": "agy", "model": {"id": "antigravity"}, "fallback_models": [{"id": "kimi"}, {"id": "opencode"}]}]}}
    assert plan_terms.hold_unattended(team) is None and team["graph"]["nodes"][0]["fallback_models"] == [{"id": "opencode"}]
    team["graph"]["nodes"].append({"id": "b", "agent_ref": "kimi", "role": {"title": "Writer"}, "model": {"id": "kimi"}})
    assert plan_terms.hold_unattended(team) == f"member 'Writer' can't join: {said}"
