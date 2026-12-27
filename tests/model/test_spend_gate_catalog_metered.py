"""카탈로그가 종량으로 확인한 행은 인터페이스가 cli 여도 비용 문 아래에서 종량이다 - 사람의 선언 · 공식 로그인 상태가 낮추지 못한다 (PR #166 리뷰 P1, 모두 밀폐).

비용 문의 분류기(`spend_gate.billing_class`)는 종량 증거로 `interface == "api"` 만 읽었다. Claude Code 를 DeepSeek 의 API 키 끝점에 향하게 한 행(`claude-code-deepseek-anthropic`)은 인터페이스가
cli 라서 그 증거를 비껴 갔고, 사람이 Settings > Spend 에서 그 에이전트를 `subscription` 이나 `local` 로 선언하면(또는 같은 하네스의 구독 로그인 상태가 읽히면) 구독 · 로컬로 분류돼 승인 · 예약 ·
하루 상한을 모두 건너뛴 채 토큰당 과금되는 호출이 나갔다. 이제 카탈로그가 종량으로 확인한 행(`model_catalog.is_metered`)은 종량 증거 가운데 가장 먼저 읽히고(`basis: catalog`) 어떤 선언도
그것을 낮추지 못한다. 벤더 CLI 라 한 호출의 지출 상한을 구할 수 없으므로(`transport`) 그 행의 시작은 `cost_bound_unavailable` 로 닫히고 승인으로도 열리지 않는다.

이 파일이 재는 것: (1) 분류기 - 어떤 선언 · 로그인 상태에도 종량이다, (2) 그 분류가 닿는 문 셋 - 시작 문 · 러너의 호출 판정(폴백 · 풀) · 노드 대화 문, (3) 카탈로그가 종량이라 하지 않은 행은 종전
규칙 그대로다(선언이 열 수 있다), (4) 화면의 근거 라벨. (1) ~ (2)는 고치기 전 코드에서 빨강이어야 한다.
"""
from __future__ import annotations

import re
from types import SimpleNamespace

import pytest

from backend import model_catalog
from backend import spend_gate as gate
from backend import spend_ledger as ledger
from backend import storage
from backend.accounts import store
from backend.run_manager import RunRefused

from _models import load_models
from _paths import REPO_ROOT
from _spend_helpers import ENDPOINT_ROW_ID, cli_entry, endpoint_agent_doc, install
from _surface_helpers import isolate_storage

pytestmark = pytest.mark.spend_gate  # 비용 문을 재는 파일 - 시험의 기본은 문이 잠들어 있다(tests/conftest.py `_hermetic_spend_gate`)

AGENT = "endpoint-agent"
ROWS = {m["id"]: m for m in load_models()}
ENDPOINT_ROW = ROWS[ENDPOINT_ROW_ID]
OFFICIAL_SUBSCRIPTION = {"vendor": "claude", "logged_in": True, "auth_method": "claude.ai", "plan": "max"}       # 합성 - 같은 하네스의 구독 로그인 상태
UNDECLARED = lambda entry: None                                                                                  # noqa: E731 - 돈이 나간다고 밝히지 않은 공장 (면제되지 않는다)


def catalog_cli_entry(**extra):
    """투영이 행에 채우는 `catalog` 칸만 합성한 종량 CLI 행 - 실 카탈로그 파일이 바뀌어도 분류기의 규칙은 같은 모양으로 잰다."""
    catalog = {"harness": "claude-code", "endpoint": "paid-endpoint", "protocol": "anthropic", "auth_type": "api_key", "metered": True,
               "unattended_ok": True, "endpoint_unverified": []}
    return cli_entry("cli-endpoint-test", catalog=catalog, **extra)


def klass(entry, pair=None, **evidence):
    pair = pair or gate.make_pair(agent_id=AGENT, harness=entry["id"], model=gate.effective_model(entry))
    got = gate.billing_class(pair, entry, **evidence)
    return got["class"], got["basis"]


# ═══ 전제 ══════════════════════════════════════════════════════════════════
def test_the_premise_holds_the_shipped_endpoint_row_is_a_cli_row_the_catalog_calls_metered():
    """아래 시험이 빈손이 되지 않게 - 이 행이 cli 이고 카탈로그가 종량이라 한다는 전제가 깨지면 여기서 먼저 빨개진다."""
    assert ENDPOINT_ROW["interface"] == "cli" and ENDPOINT_ROW["command"] == "claude"
    assert model_catalog.billing_class(ENDPOINT_ROW) == "metered" and model_catalog.is_metered(ENDPOINT_ROW)
    assert catalog_cli_entry()["interface"] == "cli" and model_catalog.is_metered(catalog_cli_entry())


# ═══ (1) 분류기 ════════════════════════════════════════════════════════════
EVIDENCE = {
    "no evidence": {},
    "the binding declares subscription": {"binding": {"billing": "subscription"}},
    "the binding declares local": {"binding": {"billing": "local"}},
    "the account declares subscription": {"account": {"billing": "subscription"}},
    "the account declares local": {"account": {"billing": "local"}},
    "an official subscription login": {"identity": OFFICIAL_SUBSCRIPTION},
    "a declaration and a login together": {"binding": {"billing": "subscription"}, "identity": OFFICIAL_SUBSCRIPTION},
}


@pytest.mark.parametrize("evidence", EVIDENCE.values(), ids=EVIDENCE.keys())
@pytest.mark.parametrize("entry", [ENDPOINT_ROW, catalog_cli_entry()], ids=["shipped-endpoint-row", "synthetic-metered-cli-row"])
def test_nothing_a_person_or_a_login_says_lowers_a_catalog_metered_cli_row(entry, evidence):
    assert klass(entry, **evidence) == (gate.METERED, "catalog")


def test_the_catalog_fact_is_read_for_the_run_model_not_only_for_the_row_default():
    """짝의 모델이 행의 기본이 아니어도(노드의 서브모델) 같은 답이다 - 끝점의 과금은 모델이 아니라 끝점에 붙는다."""
    other = next(m for m in ENDPOINT_ROW["submodels"] if m != gate.effective_model(ENDPOINT_ROW))
    pair = gate.make_pair(agent_id=AGENT, harness=ENDPOINT_ROW_ID, model=other)
    assert klass(ENDPOINT_ROW, pair=pair, binding={"billing": "subscription"}) == (gate.METERED, "catalog")


# ═══ (3) 카탈로그가 종량이라 하지 않은 행은 종전 규칙 그대로다 ═════════════════════════
def test_rows_the_catalog_does_not_call_metered_keep_the_rule_they_had():
    seat = ROWS["claude-code"]                                         # 카탈로그가 구독이라 한 좌석
    assert model_catalog.billing_class(seat) == "subscription"
    plain = gate.make_pair(agent_id=AGENT, harness=seat["id"], model=seat["default_submodel"])    # 과금 표지가 없는 서브모델 - 좌석의 기본 `cli_model` 에는 표지가 있다
    assert seat["default_submodel"] not in (seat.get("billing_notes") or {})
    assert klass(seat, pair=plain) == (gate.METERED, "unknown")        # 증거가 없으면 종전대로 모름 = 종량
    assert klass(seat, pair=plain, binding={"billing": "subscription"}) == (gate.SUBSCRIPTION, "declared")
    assert klass(seat, pair=plain, identity=OFFICIAL_SUBSCRIPTION) == (gate.SUBSCRIPTION, "official_status")
    managed = ROWS["hermes-acp"]                                       # 카탈로그가 모른다고 적은 행(에이전트가 모델을 고른다)
    assert model_catalog.billing_class(managed) is None
    assert klass(managed, binding={"billing": "subscription"}) == (gate.SUBSCRIPTION, "declared")
    assert klass(managed, account={"billing": "local"}) == (gate.LOCAL, "declared")
    unverified = catalog_cli_entry()
    unverified["catalog"] = {**unverified["catalog"], "metered": None, "endpoint_unverified": ["metered", "auth_type"]}
    assert model_catalog.billing_class(unverified) is None             # 확인하지 못한 과금은 단정하지 않는다 - 종전 규칙이 정한다
    assert klass(unverified) == (gate.METERED, "unknown") and klass(unverified, binding={"billing": "subscription"}) == (gate.SUBSCRIPTION, "declared")


def test_a_free_local_row_and_the_api_rows_keep_their_class():
    local = ROWS["qwen-local"]
    assert model_catalog.billing_class(local) == "local"
    assert klass(local) == (gate.LOCAL, "api_row")
    paid = ROWS["deepseek-api"]
    assert model_catalog.billing_class(paid) == "metered"
    assert klass(paid, binding={"billing": "subscription"}) == (gate.METERED, "api_row")      # 종전 증거가 먼저 읽힌다


# ═══ (2) 그 분류가 닿는 문 ═════════════════════════════════════════════════
@pytest.fixture
def world(tmp_path, monkeypatch):
    isolate_storage(tmp_path, monkeypatch, set_root=True)
    install(tmp_path, agents=[endpoint_agent_doc(AGENT)], evidence=[])
    models = storage.list_models()
    return SimpleNamespace(models=models, entry=next(m for m in models if m["id"] == ENDPOINT_ROW_ID))


def endpoint_squad():
    node = {"id": "n1", "kind": "agent", "agent_ref": AGENT, "model": {"id": ENDPOINT_ROW_ID}}
    return {"meta": {"id": "endpoint-squad", "name": "endpoint-squad", "version": 1}, "graph": {"nodes": [node], "edges": []}}


def declare(billing):
    """Settings > Spend 가 바인딩이 없는 에이전트에 하는 바로 그 쓰기 - 계정 등록 파일의 `billing` 칸."""
    store.declare_billing(AGENT, billing)
    assert store.declaration(AGENT) == {"id": AGENT, "billing": billing}       # 선언이 실제로 적혔다 - 시험이 빈손이 아니다


@pytest.mark.parametrize("billing", ["subscription", "local"])
def test_the_start_gate_still_refuses_a_declared_endpoint_row_and_creates_nothing(world, billing):
    declare(billing)
    with pytest.raises(RunRefused) as refused:
        gate.admit(structure=endpoint_squad(), query="q", mode="manual", adapter_factory=UNDECLARED, phase="full", models=world.models)
    err = refused.value
    assert (err.code, err.status) == (gate.COST_BOUND_UNAVAILABLE, 422) and err.payload["reason"] == "transport"
    assert err.payload["pair"]["harness"] == ENDPOINT_ROW_ID and err.payload["pair"]["agent_id"] == AGENT
    assert gate.list_approvals() == [] and ledger.today_summary()["reserved_usd_milli"] == 0           # 승인 기록도 예약도 만들지 않고 닫혔다


def test_the_plan_marks_the_row_as_a_start_pair_that_no_approval_can_open(world):
    declare("subscription")
    items = gate.plan_items(endpoint_squad()["graph"]["nodes"], world.models)
    start = gate.required_items(items)
    assert [(i["entry_id"], i["class"], i["basis"]) for i in start] == [(ENDPOINT_ROW_ID, gate.METERED, "catalog")]
    assert start[0]["bound"]["bounded"] is False and start[0]["bound"]["reason"] == "transport"
    assert gate.approvable_items(items) == []                                                             # 승인 카드에 오를 짝이 없다
    forged = {"approval_id": "spa_forged", "scope": "run", "state": "approved", "pairs": [{**start[0]["pair"], "role": "start"}],
              "estimate": {"usd_milli": 1}, "expires_at": "2999-01-01T00:00:00+00:00", "created_at": "2026-10-21T00:00:00+00:00"}
    assert gate.decide(items=items, approval=forged)["action"] == gate.COST_BOUND_UNAVAILABLE             # 짝을 손으로 적은 승인으로도 열리지 않는다


def test_a_call_switched_in_during_a_run_is_judged_the_same_way(world):
    """폴백 · 풀의 실행 중 배정은 계획의 메모에 없는 짝으로 러너의 보내는 자리에 닿는다 - 거기서도 같은 답이어야 한다."""
    declare("subscription")
    pair = gate.make_pair(agent_id=AGENT, harness=ENDPOINT_ROW_ID, model=gate.effective_model(world.entry))
    spend = gate.RunSpend(scope="run")
    got = spend.judge(world.entry, pair)
    assert not got["ok"] and got["error"] == gate.COST_BOUND_UNAVAILABLE and got["reason"] == "transport" and got["guard"] is None
    assert "cannot cap its cost" in spend.allows(world.entry, pair)


def test_the_node_chat_door_refuses_a_declared_endpoint_row(world):
    declare("local")
    got = gate.node_chat_door(run_id="r1", node_id="n1", spec={"agent_ref": AGENT, "model": {"id": ENDPOINT_ROW_ID}}, entry=world.entry)
    assert got["action"] == "refused" and got["code"] == gate.COST_BOUND_UNAVAILABLE and got["status"] == 422
    assert got["payload"]["reason"] == "transport" and gate.list_approvals() == []


# ═══ (4) 화면의 근거 라벨 ══════════════════════════════════════════════════
def test_settings_names_the_new_basis():
    """근거가 라벨 표에 없으면 Settings > Spend 가 "Pay per use" 만 보이고 이유를 말하지 않는다."""
    source = (REPO_ROOT / "frontend" / "src" / "lib" / "spend.js").read_text(encoding="utf-8")
    table = source[source.index("const BILLING_BASIS = {"):]
    table = table[:table.index("}")]
    assert re.search(r"^\s*catalog:\s*'[^']+',?\s*$", table, re.M)
