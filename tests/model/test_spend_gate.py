"""종량 비용 문의 판정 - 분류 표 · 상한 증거 · 견적 · `decide()` · 승인 기록 · 실행 문맥 (Nebula N1 design §6.2 ~ §6.4, 모두 밀폐).

돈이 나가는 길을 가르는 순수 함수와 승인 파일의 규칙을 합성 단가(`tests/_spend_helpers.py`)로 잰다. 분류의 원칙은 하나다 - **모르는 것은 종량이다**: 종량 증거는 언제나 이기고,
구독이라 부르려면 공식 로그인 상태나 사람의 선언이 있어야 하며, 선언이 종량 증거를 이기지 못한다.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import pytest

from backend import spend_gate as gate
from backend import spend_ledger as ledger
from backend import storage
from _spend_helpers import (PAID_ID, PAID_MODEL, Clock, agent_doc, cli_entry, evidence_row, install, local_entry, make_approval, paid_entry)

pytestmark = pytest.mark.spend_gate  # 비용 문을 재는 파일 - 시험의 기본은 문이 잠들어 있다(tests/conftest.py `_hermetic_spend_gate`)

PAIR = gate.make_pair(agent_id="a1", harness="h1", model="m1", effort="high")


# ═══ 분류 표 ═══════════════════════════════════════════════════════════════
def klass(pair=PAIR, entry=None, **evidence):
    got = gate.billing_class(pair, entry if entry is not None else cli_entry(), **evidence)
    return got["class"], got["basis"]


def test_no_evidence_at_all_is_metered_because_unknown_is_metered():
    assert klass() == (gate.METERED, "unknown")
    assert klass(entry={}) == (gate.METERED, "unknown") and gate.billing_class({}, None) == {"class": gate.METERED, "basis": "unknown"}


@pytest.mark.parametrize("method,plan,expected", [
    ("claude.ai", "max", (gate.SUBSCRIPTION, "official_status")),
    ("oauth_token", "pro", (gate.SUBSCRIPTION, "official_status")),
    ("claude.ai", None, (gate.METERED, "unknown")),                       # 구독 플랜이 없으면 구독 증거가 아니다
    ("api_key", "max", (gate.METERED, "official_status")),
    ("api_key_helper", None, (gate.METERED, "official_status")),
    ("third_party", None, (gate.METERED, "official_status")),
    (None, None, (gate.METERED, "unknown")),
])
def test_claude_code_official_status_decides_the_class(method, plan, expected):
    identity = {"vendor": "claude", "logged_in": True, "auth_method": method, "plan": plan}
    assert klass(entry=cli_entry(command="claude"), identity=identity) == expected


@pytest.mark.parametrize("method,logged_in,expected", [
    ("chatgpt", True, (gate.SUBSCRIPTION, "official_status")),
    ("chatgpt", False, (gate.METERED, "unknown")),
    ("api_key", True, (gate.METERED, "official_status")),
    (None, True, (gate.METERED, "unknown")),                              # 방식 구절을 못 읽었다 - 모르는 것은 종량이다
])
def test_codex_login_method_decides_the_class(method, logged_in, expected):
    identity = {"vendor": "codex", "logged_in": logged_in, "auth_method": method}
    assert klass(entry=cli_entry(command="codex"), identity=identity) == expected


def test_a_declaration_cannot_beat_metered_evidence_but_can_open_the_unknown():
    sub, met, loc = {"billing": "subscription"}, {"billing": "metered"}, {"billing": "local"}
    assert klass(binding=sub) == (gate.SUBSCRIPTION, "declared") and klass(account=sub) == (gate.SUBSCRIPTION, "declared")
    assert klass(binding=loc) == (gate.LOCAL, "declared") and klass(binding=met) == (gate.METERED, "declared")
    assert klass(binding={"billing": "free"}) == (gate.METERED, "unknown")                        # 모르는 값은 없는 것이다
    api_key = {"vendor": "claude", "logged_in": True, "auth_method": "api_key"}
    assert klass(binding=sub, identity=api_key) == (gate.METERED, "official_status")             # 공식 상태가 API 키면 구독이라 적어도 종량이다
    assert klass(entry=paid_entry(), binding=sub) == (gate.METERED, "api_row")                     # API 행은 선언으로 구독이 되지 않는다
    assert klass(pair=gate.make_pair(model="cli-model"), entry=cli_entry(billing_notes={"cli-model": "billed per token"}), binding=sub) == (gate.METERED, "billing_note")
    assert klass(binding=sub, on_demand=True) == (gate.METERED, "on_demand")
    assert klass(binding=sub, capacity_state="metered") == (gate.METERED, "on_demand")
    # 공식 구독 증거와 사람의 종량 선언이 부딪치면 종량이 이긴다(덜 쓰는 쪽)
    official_sub = {"vendor": "claude", "logged_in": True, "auth_method": "claude.ai", "plan": "max"}
    assert klass(binding=met, identity=official_sub) == (gate.METERED, "declared")


def test_a_billing_note_on_the_chosen_submodel_makes_a_cli_metered():
    entry = cli_entry(billing_notes={"fable-x": "billed per token"})
    assert klass(pair=gate.make_pair(model="fable-x"), entry=entry) == (gate.METERED, "billing_note")
    assert klass(pair=gate.make_pair(model="other"), entry=entry,
                 identity={"vendor": "claude", "logged_in": True, "auth_method": "claude.ai", "plan": "pro"}) == (gate.SUBSCRIPTION, "official_status")
    assert klass(entry=cli_entry(billing_notes="a plain note")) == (gate.METERED, "billing_note")


def test_api_rows_are_metered_unless_loopback_with_explicit_zero_prices():
    assert klass(entry=paid_entry()) == (gate.METERED, "api_row")
    assert klass(entry=local_entry()) == (gate.LOCAL, "api_row")
    assert klass(entry=paid_entry(base_url="http://127.0.0.1:1/v1", price=(0.0, 0.5))) == (gate.METERED, "api_row")      # 입력 단가만 0 이면 로컬이 아니다
    assert klass(entry=paid_entry(base_url="http://127.0.0.1:1/v1", price=None)) == (gate.METERED, "api_row")          # 단가를 모른다
    assert klass(entry=paid_entry(base_url="https://localhost.example.test/v1", price=(0.0, 0.0))) == (gate.METERED, "api_row")
    assert klass(entry=paid_entry(base_url="http://localhost:1234/v1", price=(0, 0))) == (gate.LOCAL, "api_row")


def test_declared_of_takes_the_first_valid_value():
    assert gate.declared_of(None, {"billing": "nope"}, {"billing": "local"}, {"billing": "metered"}) == "local"
    assert gate.declared_of({}, "x", None) is None


def test_embedding_billing_follows_the_loopback_rule():
    assert gate.embedding_billing("http://127.0.0.1:11434/v1")["class"] == gate.LOCAL
    assert gate.embedding_billing("http://[::1]:11434/v1")["class"] == gate.LOCAL
    for url in ("https://api.example.test/v1", "http://lan-host:11434/v1", "", None, "http://127.0.0.1.example.test/v1"):
        assert gate.embedding_billing(url)["class"] == gate.METERED


def test_is_spending_is_true_for_metered_only():
    assert gate.is_spending({"class": gate.METERED}) and gate.is_spending(gate.METERED) and gate.is_spending({})
    assert not gate.is_spending({"class": gate.SUBSCRIPTION}) and not gate.is_spending({"class": gate.LOCAL})


# ═══ 상한 증거 ═════════════════════════════════════════════════════════════
def bounded(entry, rows=None, pair=None):
    pair = pair or gate.make_pair(agent_id="a", harness=entry["id"], model=gate.effective_model(entry))
    return gate.bounded(pair, entry, rows=[] if rows is None else rows)


def test_a_vendor_cli_or_a_job_style_api_is_never_bounded_by_the_transport():
    for entry in (cli_entry(), cli_entry(command="codex"), cli_entry(command="kimi"), cli_entry(command="external"),
                  paid_entry(fmt="openai_responses"), paid_entry(fmt="gemini_interactions")):
        entry.setdefault("api", {}).setdefault("format", entry.get("api", {}).get("format"))
        got = bounded(entry)
        assert got["bounded"] is False and got["reason"] == "transport" and got["fix"] == gate.FIX["transport"], entry["id"]


def test_a_model_that_bills_outside_the_subscription_is_told_to_change_the_model_not_the_login():
    # 이미 구독으로 로그인한 사람에게 "구독으로 로그인하세요" 는 할 수 없는 일이다
    entry = cli_entry(command="claude", billing_notes={"fable-x": "billed per token"}, submodels=["fable-x", "other"])
    node = {"id": "n", "role_prompt": "x", "model": {"id": entry["id"], "submodel": "fable-x"}}
    noted = gate.plan_items([node], [entry])[0]
    assert noted["basis"] == "billing_note" and noted["bound"] == {"bounded": False, "reason": "transport", "fix": gate.FIX["billing_note"]}
    unknown = gate.plan_items([{**node, "model": {"id": entry["id"], "submodel": "other"}}], [entry])[0]
    assert unknown["basis"] == "unknown" and unknown["bound"]["fix"] == gate.FIX["transport"]


def test_the_billing_evidence_never_asks_a_vendor_for_its_usage(monkeypatch):
    # 막 뜬 프로세스(터미널의 `nabla run`)에는 캐시가 없다 - 모든 벤더의 사용량을 새로 물으면 첫 확인이 몇 초씩 선다
    from backend import usage

    asked = []

    def snapshot(refresh=False, *, cached_only=False):
        asked.append((refresh, cached_only))
        return {"providers": {"kimi": {"on_demand": True}}, "agents": [], "accounts": []}

    monkeypatch.setattr(usage, "snapshot", snapshot)
    assert gate.evidence_for("", cli_entry(command="kimi"))["on_demand"] is False      # 이름 없는 노드에는 공급자가 없다
    monkeypatch.setattr(gate, "_roster_doc", lambda agent_id: {"id": "k", "runtime": "cli", "engine": {"model_id": "cli-test"}} if agent_id else None)
    assert gate.evidence_for("k", cli_entry(command="kimi"))["on_demand"] is True
    assert asked and set(asked) == {(False, True)}


def test_a_missing_price_row_or_a_broken_one_is_unbounded_by_price():
    assert bounded(paid_entry(price=None))["reason"] == "price"
    broken = paid_entry()
    broken["pricing"] = {"input_per_mtok": "1.0", "output_per_mtok": 4.0}
    assert bounded(broken)["reason"] == "price"
    broken["pricing"] = {"input_per_mtok": -1, "output_per_mtok": 4.0}
    assert bounded(broken)["reason"] == "price"
    broken["pricing"] = {"input_per_mtok": True, "output_per_mtok": 4.0}
    assert bounded(broken)["reason"] == "price"


def test_no_evidence_row_is_unbounded_by_the_output_cap_and_a_valid_row_opens_it():
    entry = paid_entry()
    got = bounded(entry)
    assert got["reason"] == "output_cap" and got["fix"] == gate.FIX["output_cap"] and gate.measurable(
        gate.make_pair(harness=entry["id"], model=PAID_MODEL), entry) is True
    assert bounded(entry, [evidence_row(entry)]) == {"bounded": True, "reason": "", "fix": ""}


def test_an_anthropic_api_entry_is_hooked_too():
    entry = paid_entry("claude-test-api", model="claude-test", fmt="anthropic")
    assert bounded(entry)["reason"] == "output_cap" and bounded(entry, [evidence_row(entry)])["bounded"] is True


def test_evidence_matches_harness_model_effort_and_the_cap_field_name():
    entry = paid_entry()
    pair = gate.make_pair(agent_id="a", harness=PAID_ID, model=PAID_MODEL, effort="high")
    assert gate.evidence_for_pair(pair, entry, [evidence_row(entry, effort="*")]) is not None             # `*` 는 모든 강도다
    assert gate.evidence_for_pair(pair, entry, [evidence_row(entry, effort="high")]) is not None
    assert gate.evidence_for_pair(pair, entry, [evidence_row(entry, effort="low")]) is None
    assert gate.evidence_for_pair(pair, entry, [evidence_row(entry, model="other-model")]) is None
    renamed = paid_entry(); renamed["api"]["output_cap_field"] = "max_completion_tokens"
    assert gate.evidence_for_pair(pair, renamed, [evidence_row(entry)]) is None                           # 잰 칸 이름이 다르면 증거가 아니다
    assert gate.evidence_for_pair(pair, renamed, [evidence_row(renamed)]) is not None


def test_row_valid_rejects_every_shape_that_does_not_prove_a_cap():
    entry = paid_entry()
    good = evidence_row(entry)
    assert gate.row_valid(good)

    def mutate(**changes):
        row = json.loads(json.dumps(good))
        for path, value in changes.items():
            node, keys = row, path.split(".")
            for k in keys[:-1]:
                node = node[k]
            if value is KeyError:
                node.pop(keys[-1], None)
            else:
                node[keys[-1]] = value
        return row

    for bad in (mutate(result="ok"), mutate(finish_reason="stop"), mutate(output_cap=0), mutate(**{"usage.completion_tokens": 17}),
                mutate(**{"usage.completion_tokens": 0}), mutate(**{"usage.completion_tokens": True}), mutate(usage_field=KeyError),
                mutate(**{"context_window.tokens": 0}), mutate(**{"context_window.source_url": "http://x"}),
                mutate(**{"context_window.read_on": ""}), mutate(measured_on=""), mutate(method=""), mutate(api_version=""),
                mutate(cap_field=""), mutate(**{"pair.model": ""}), mutate(**{"pair.harness": ""}), "x", None, {"pair": []}):
        assert not gate.row_valid(bad), bad


def test_the_bounds_file_is_read_defensively(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "registry_dir", lambda: tmp_path)
    assert gate.load_bounds() == []                                                                       # 없다
    (tmp_path / gate.BOUNDS_FILE).write_text("{ nope", encoding="utf-8")
    assert gate.load_bounds() == []                                                                       # 깨졌다 - 증거 없음으로 닫힌다
    entry = paid_entry()
    rows = [evidence_row(entry), {"pair": {"harness": "x"}}, "junk"]
    (tmp_path / gate.BOUNDS_FILE).write_text(json.dumps({"schema": gate.BOUNDS_SCHEMA, "rows": rows}), encoding="utf-8")
    assert gate.load_bounds() == [rows[0]]                                                                # 꼴이 어긋난 행은 버린다
    (tmp_path / gate.BOUNDS_FILE).write_text(json.dumps({"schema": "other", "rows": rows}), encoding="utf-8")
    assert gate.load_bounds() == []


def test_the_shipped_evidence_table_is_empty_so_no_metered_api_is_bounded_until_a_human_commits_a_row():
    from _paths import REPO_ROOT

    shipped = json.loads((REPO_ROOT / "registry" / gate.BOUNDS_FILE).read_text(encoding="utf-8"))
    assert shipped["schema"] == gate.BOUNDS_SCHEMA and shipped["rows"] == []


# ═══ 견적 ══════════════════════════════════════════════════════════════════
def test_the_estimate_counts_cached_tokens_as_zero_and_rounds_up_to_milli_dollars():
    entry = paid_entry()                                                                                  # 1.0 / 4.0 USD per Mtok
    got = gate.estimate(entry, gate.make_pair(harness=PAID_ID, model=PAID_MODEL), task_kind="verification", at=datetime(2026, 10, 20, 12, tzinfo=timezone.utc))
    assert got["tokens"] == {"input": 400_000, "output": 40_000, "cached": 0} and got["basis"] == "assumed_tokens"
    assert got["usd_milli"] == ledger.milli_ceil(0.4 + 0.16) and got["peak_applied"] is False
    assert gate.estimate(entry, gate.make_pair(harness=PAID_ID, model=PAID_MODEL), task_kind="unheard-of")["tokens"]["input"] == gate.DEFAULT_TOKENS[0]
    assert gate.estimate(paid_entry(price=None), gate.make_pair(harness=PAID_ID, model=PAID_MODEL)) is None       # 단가가 없으면 견적도 없다


def test_the_estimate_prefers_observed_p90_tokens_when_given():
    entry = paid_entry()
    got = gate.estimate(entry, gate.make_pair(harness=PAID_ID, model=PAID_MODEL), observed={"input": 1_000_000, "output": 500_000})
    assert got["basis"] == "observed_p90" and got["usd_milli"] == ledger.milli_ceil(1.0 + 2.0)


def test_the_estimate_multiplies_when_the_run_overlaps_a_peak_window():
    peak = {"multiplier": 2.0, "utc_windows": [["01:00", "04:00"]], "weekdays": [0, 1, 2, 3, 4]}
    entry = paid_entry(peak=peak)
    pair = gate.make_pair(harness=PAID_ID, model=PAID_MODEL)
    quiet = gate.estimate(entry, pair, task_kind="verification", at=datetime(2026, 10, 20, 12, tzinfo=timezone.utc), max_seconds=600)       # 화요일 12:00 UTC
    inside = gate.estimate(entry, pair, task_kind="verification", at=datetime(2026, 10, 20, 2, tzinfo=timezone.utc), max_seconds=600)
    reaching = gate.estimate(entry, pair, task_kind="verification", at=datetime(2026, 10, 20, 0, 55, tzinfo=timezone.utc), max_seconds=1200)  # 창 앞에서 시작해 걸친다
    assert quiet["peak_applied"] is False and inside["peak_applied"] is True and reaching["peak_applied"] is True
    assert inside["usd_milli"] == quiet["usd_milli"] * 2 and reaching["usd_milli"] == quiet["usd_milli"] * 2
    assert gate.declared_peak_multiplier(entry["pricing"]) == 2.0 and gate.declared_peak_multiplier({"peak": {"multiplier": 0.5}}) == 1.0
    assert gate.declared_peak_multiplier(None) == 1.0


def test_the_estimate_follows_the_dated_step_and_the_long_prompt_tier_like_the_cost_code():
    """견적도 비용 계산과 같은 단가 선택이다(`pricing.step_at` · `request_cost`) - 그 시각과 창 끝의 날짜 단계 가운데 비싼 쪽, 가정한 입력이 닿는 긴 프롬프트 구간."""
    pair = gate.make_pair(harness=PAID_ID, model=PAID_MODEL)
    tiered = paid_entry(price=(2.0, 6.0))
    tiered["pricing"]["tiers"] = [{"prompt_tokens_at_least": 200_000, "input_per_mtok": 4.0, "output_per_mtok": 12.0}]
    got = gate.estimate(tiered, pair, task_kind="general", at=datetime(2026, 10, 28, 12, tzinfo=timezone.utc))
    assert got["tokens"]["input"] == gate.DEFAULT_TOKENS[0] == 200_000                              # 가정한 입력이 문턱(이상)에 닿는다
    assert got["usd_milli"] == ledger.milli_ceil(0.2 * 4.0 + 0.03 * 12.0)                           # 1.16 - 기본 단가였다면 0.58
    stepped = paid_entry(price=(0.75, 3.75))
    stepped["pricing"]["steps"] = [{"from": "2027-01-01", "input_per_mtok": 1.5, "output_per_mtok": 7.5}]
    before = gate.estimate(stepped, pair, task_kind="general", at=datetime(2026, 12, 1, 12, tzinfo=timezone.utc))
    after = gate.estimate(stepped, pair, task_kind="general", at=datetime(2027, 1, 1, 0, 30, tzinfo=timezone.utc))
    crossing = gate.estimate(stepped, pair, task_kind="general", at=datetime(2026, 12, 31, 23, 55, tzinfo=timezone.utc))   # 창(600 초)이 단계를 걸친다
    assert before["usd_milli"] == ledger.milli_ceil(0.2 * 0.75 + 0.03 * 3.75)                       # 0.263
    assert after["usd_milli"] == crossing["usd_milli"] == ledger.milli_ceil(0.2 * 1.5 + 0.03 * 7.5)   # 0.525


# ═══ decide() 의 표 ════════════════════════════════════════════════════════
def item(role="start", cls=gate.METERED, bounded_=True, usd=100, agent="a1", harness="h1", model="m1", effort=""):
    out = {"pair": gate.make_pair(agent_id=agent, harness=harness, model=model, effort=effort), "role": role, "node": "n1", "task_kind": "general",
           "class": cls, "basis": "api_row", "entry_id": harness}
    if cls == gate.METERED:
        out["bound"] = {"bounded": bounded_, "reason": "" if bounded_ else "output_cap", "fix": "" if bounded_ else "fix it"}
        out["estimate"] = {"usd_milli": usd}
    return out


def approval(state="approved", scope="run", items=None, estimate=100, **extra):
    items = items if items is not None else [item()]
    doc = {"approval_id": "spa_x", "scope": scope, "state": state, "pairs": [{**i["pair"], "role": i["role"]} for i in gate.approvable_items(items)],
           "estimate": {"usd_milli": estimate}, "expires_at": (datetime.now().astimezone() + timedelta(hours=1)).isoformat(timespec="seconds"),
           "created_at": datetime.now().astimezone().isoformat(timespec="seconds")}
    doc.update(extra)
    return doc


def test_decide_allows_subscription_and_local_starts_without_any_approval():
    for cls in (gate.SUBSCRIPTION, gate.LOCAL):
        assert gate.decide(items=[item(cls=cls)], approval=None) == {"action": "allow", "approval_id": ""}
    assert gate.decide(items=[], approval=None)["action"] == "allow"


def test_decide_refuses_an_unbounded_pair_even_with_an_approval_and_asks_for_no_record():
    got = gate.decide(items=[item(bounded_=False)], approval=approval())
    assert got["action"] == gate.COST_BOUND_UNAVAILABLE and got["reason"] == "output_cap" and got["unbounded"][0]["reason"] == "output_cap"


def test_decide_needs_an_approval_and_reads_every_state():
    it = [item()]
    assert gate.decide(items=it, approval=None) == {"action": gate.NEEDS_COST_APPROVAL, "reason": "no_approval"}
    assert gate.decide(items=it, approval=approval("pending"))["reason"] == "pending"
    for state in ("denied", "withdrawn", "expired", "exhausted", "settled"):
        got = gate.decide(items=it, approval=approval(state))
        assert (got["action"], got["reason"]) == (gate.NEEDS_COST_APPROVAL, "closed"), state
    assert gate.decide(items=it, approval=approval("approved"))["action"] == "allow"


def test_decide_reads_expiry_by_scope():
    past = (datetime.now().astimezone() - timedelta(minutes=1)).isoformat(timespec="seconds")
    it = [item()]
    assert gate.decide(items=it, approval=approval("pending", expires_at=past))["reason"] == "expired"
    assert gate.decide(items=it, approval=approval("approved", scope="run", expires_at=past))["reason"] == "expired"             # 아직 쓰이지 않은 run 승인
    assert gate.decide(items=it, approval=approval("approved", scope="run", expires_at=past, run_id="run_1"))["action"] == "allow"    # 이미 쓰인 run 승인은 끊지 않는다
    assert gate.decide(items=it, approval=approval("approved", scope="chat_session", expires_at=past))["reason"] == "expired"
    assert gate.decide(items=it, approval=approval("approved", scope="task", expires_at=past))["action"] == "allow"           # Task 승인에는 기한이 없다


def test_decide_notices_a_plan_that_left_the_approved_pairs():
    approved = [item()]
    changed = [item(agent="a2")]                                                                          # 승인한 목록 밖의 짝
    got = gate.decide(items=changed, approval=approval(items=approved))
    assert (got["action"], got["reason"]) == (gate.NEEDS_COST_APPROVAL, "plan_changed")
    only_effort = [item(effort="max")]                                                                    # 강도만 다르면 같은 짝이다
    assert gate.decide(items=only_effort, approval=approval(items=approved))["action"] == "allow"
    fallback_extra = approved + [item(role="fallback", agent="a3")]                                         # 폴백은 승인 목록에 없어도 시작을 막지 않는다(쓰일 때 판정)
    assert gate.decide(items=fallback_extra, approval=approval(items=approved))["action"] == "allow"


def test_decide_flags_an_estimate_that_grew_past_the_allowed_margin():
    base = approval(estimate=1000)
    assert gate.decide(items=[item()], approval=base, estimate_milli=1200, growth_percent=20)["action"] == "allow"            # 정확히 1.2 배는 허용
    assert gate.decide(items=[item()], approval=base, estimate_milli=1201, growth_percent=20)["action"] == gate.ESTIMATE_GREW
    assert gate.decide(items=[item()], approval=base, estimate_milli=1201, growth_percent=20, check_growth=False)["action"] == "allow"
    assert gate.decide(items=[item()], approval=approval(estimate=0), estimate_milli=999999)["action"] == "allow"            # 기준이 없으면 비교하지 않는다


# ═══ 구조에서 짝 뽑기 ═══════════════════════════════════════════════════════
@pytest.fixture
def registry(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "root", lambda: tmp_path)
    monkeypatch.setattr(storage, "registry_dir", lambda: tmp_path / "registry")
    entry = paid_entry()
    install(tmp_path, entries=[entry, local_entry()], agents=[agent_doc("paid-agent"), agent_doc("paid-two", name="Paid Two")], evidence=[])
    return tmp_path, entry


def test_plan_items_collects_start_fallback_and_pool_pairs_once_each(registry):
    root, entry = registry
    models = storage.list_models()
    nodes = [
        {"id": "n1", "kind": "agent", "agent_ref": "paid-agent", "model": {"id": PAID_ID}, "effort": "high",
         "fallback_models": [{"id": "local-test-api"}, {"id": PAID_ID}]},
        {"id": "n2", "kind": "agent", "agent_ref": "paid-agent", "model": {"id": PAID_ID}, "task_kind": "coding"},          # 같은 짝 - 앞선 역할이 이긴다
        {"id": "n3", "kind": "agent", "is_template": True, "pool": ["paid-two"]},                                        # 풀 담당만 선언한 템플릿 노드
        {"id": "gate", "kind": "human"},                                                                      # 에이전트 노드가 아니다
    ]
    items = gate.plan_items(nodes, models)
    by_role = {}
    for it in items:
        by_role.setdefault(it["role"], []).append(it)
    assert [i["pair"]["agent_id"] for i in by_role["start"]] == ["paid-agent"] and by_role["start"][0]["class"] == gate.METERED
    assert by_role["start"][0]["bound"]["reason"] == "output_cap" and by_role["start"][0]["estimate"]["usd_milli"] > 0
    assert any(i["class"] == gate.LOCAL for i in by_role["fallback"])                                     # 로컬 폴백은 분류만 붙고 상한 증거는 없다
    assert all("bound" not in i for i in items if i["class"] != gate.METERED)
    assert [i["pair"]["agent_id"] for i in by_role["pool"]] == ["paid-two"]
    assert len({gate.pair_key(i["pair"]) for i in items}) == len(items)                                   # 같은 짝은 한 번
    assert gate.required_items(items) == by_role["start"] and gate.approvable_items(items) == []          # 증거가 없으니 승인으로 열릴 짝이 없다


def test_approvable_items_need_a_bound_and_the_estimate_sum_counts_start_pairs_only(registry):
    root, entry = registry
    install(root, evidence=[evidence_row(entry)])
    nodes = [{"id": "n1", "kind": "agent", "agent_ref": "paid-agent", "model": {"id": PAID_ID}, "fallback_models": [{"id": PAID_ID, "submodel": "other"}]}]
    items = gate.plan_items(nodes, storage.list_models())
    assert {i["role"] for i in gate.approvable_items(items)} >= {"start"}
    total = gate.plan_estimate(items)
    start = next(i for i in items if i["role"] == "start")
    assert total["usd_milli"] == start["estimate"]["usd_milli"] and total["basis"] == "assumed_tokens"


def test_the_plan_fingerprint_follows_the_pairs_and_ignores_node_names(registry):
    root, entry = registry
    install(root, evidence=[evidence_row(entry)])
    one = gate.plan_items([{"id": "n1", "kind": "agent", "agent_ref": "paid-agent", "model": {"id": PAID_ID}}], storage.list_models())
    renamed = gate.plan_items([{"id": "zzz", "kind": "agent", "agent_ref": "paid-agent", "model": {"id": PAID_ID}}], storage.list_models())
    other = gate.plan_items([{"id": "n1", "kind": "agent", "agent_ref": "paid-two", "model": {"id": PAID_ID}}], storage.list_models())
    assert gate.fingerprint_of(one, "run", "k") == gate.fingerprint_of(renamed, "run", "k")
    assert gate.fingerprint_of(one, "run", "k") != gate.fingerprint_of(other, "run", "k") != gate.fingerprint_of(one, "run", "k2")
    assert len(gate.fingerprint_of(one, "x")) == 32


def agent_node(nid, agent="paid-agent", **extra):
    return {"id": nid, "kind": "agent", "agent_ref": agent, "model": {"id": PAID_ID}, **extra}


def team(sid, *nodes, edges=()):
    return {"meta": {"id": sid, "name": sid, "version": 1}, "graph": {"nodes": list(nodes), "edges": list(edges)}}


def test_the_plan_digest_tells_teams_and_node_counts_apart_that_share_the_same_pair():
    """`fingerprint_of` 는 짝 목록만 읽어 팀 · 노드 수가 달라도 같은 값이다(1회차 리뷰 P0) - `run` 승인은 계획의 지문에도 묶여야 한다."""
    one = team("review-only", agent_node("n1"))
    three = team("other-team", agent_node("n1"), agent_node("n2"), agent_node("n3"))
    same_id_more_nodes = team("review-only", agent_node("n1"), agent_node("n2"))
    digest = gate.plan_digest
    assert len({digest(one), digest(three), digest(same_id_more_nodes)}) == 3
    assert digest(one) == digest(team("review-only", agent_node("n1")))                                               # 같은 계획은 늘 같은 값이다
    assert digest(team("a", agent_node("n1"))) != digest(team("b", agent_node("n1")))                                 # 팀 식별자만 달라도 다르다
    assert len(digest(one)) == 32 and digest(None) == digest({}) == digest("x")                                        # 구조가 아니면 빈 계획이다


def test_the_plan_digest_follows_what_runs_and_ignores_the_cosmetics():
    base = team("t", agent_node("n1"), agent_node("n2", agent="paid-two", effort="high"), edges=[{"from": "n1", "to": "n2", "transfer": {"mode": "relay"}}])
    digest = gate.plan_digest
    cosmetic = team("t", agent_node("n1", role_prompt="rewritten", position={"x": 9, "y": 9}, label="renamed"),
                    agent_node("n2", agent="paid-two", effort="high", role={"title": "T"}), edges=[{"from": "n1", "to": "n2", "transfer": {"mode": "relay", "cap": 5}, "label": "go"}])
    assert digest(base) == digest(cosmetic)                                                                            # 프롬프트 · 좌표 · 이름을 고쳐도 승인이 풀리지 않는다
    reordered = team("t", agent_node("n2", agent="paid-two", effort="high"), agent_node("n1"), edges=[{"from": "n1", "to": "n2", "transfer": {"mode": "relay"}}])
    assert digest(base) == digest(reordered)                                                                           # 노드 순서는 계획을 바꾸지 않는다
    for changed in (team("t", agent_node("n1"), agent_node("n2", agent="paid-two", effort="low"), edges=base["graph"]["edges"]),            # 강도
                    team("t", agent_node("n1"), agent_node("n2", agent="paid-three", effort="high"), edges=base["graph"]["edges"]),          # 담당 에이전트
                    team("t", agent_node("n1", fallback_models=[{"id": "local-test-api"}]), agent_node("n2", agent="paid-two", effort="high"), edges=base["graph"]["edges"]),
                    team("t", agent_node("n1"), agent_node("n2", agent="paid-two", effort="high"), edges=[]),                              # 간선
                    team("t", agent_node("n1"), agent_node("n2", agent="paid-two", effort="high"),
                         edges=[{"from": "n1", "to": "n2", "transfer": {"mode": "relay"}, "max_iterations": 3}])):                          # 루프 횟수
        assert digest(changed) != digest(base)


def test_the_estimate_counts_every_start_node_that_shares_a_pair_while_the_pair_list_stays_one(registry):
    """짝 목록의 중복 제거가 작업량을 가리지 않는다(1회차 리뷰 P0) - 같은 짝을 쓰는 시작 노드가 셋이면 견적도 셋이다. 승인이 허락하는 짝은 하나다."""
    root, entry = registry
    install(root, evidence=[evidence_row(entry)])
    models = storage.list_models()
    one = gate.plan_items([agent_node("n1")], models)
    three = gate.plan_items([agent_node("n1"), agent_node("n2"), agent_node("n3", task_kind="coding")], models)
    assert len(one) == len(three) == 1 and three[0]["nodes"] == 3 and "nodes" not in one[0]
    single = one[0]["estimate"]["usd_milli"]
    coding = gate.estimate(entry, three[0]["pair"], task_kind="coding")["usd_milli"]
    assert gate.plan_estimate(one)["usd_milli"] == single
    assert gate.plan_estimate(three)["usd_milli"] == 2 * single + coding > 2 * single                                  # 과제 종류가 다른 노드는 그 종류의 견적으로 더한다
    doc = gate.new_approval(scope="run", owner="k", fingerprint="fp", items=three, estimate_doc=gate.plan_estimate(three))
    assert len(doc["pairs"]) == 1 and doc["estimate"]["usd_milli"] == 2 * single + coding


# ═══ 승인 기록 ═════════════════════════════════════════════════════════════
def new(scope="run", key="k1", **kw):
    items = [item()]
    return gate.new_approval(scope=scope, owner=key, fingerprint="fp", items=items, estimate_doc={"usd_milli": 250}, **kw)


def test_a_new_approval_is_pending_with_the_pairs_estimate_and_an_expiry():
    doc = new()
    assert doc["state"] == "pending" and doc["approval_id"].startswith("spa_") and doc["estimate"] == {"usd_milli": 250, "basis": "assumed_tokens", "peak_applied": False}
    assert doc["pair"]["agent_id"] == "a1" and [p["role"] for p in doc["pairs"]] == ["start"] and doc["approved_usd_milli"] == 0
    created = datetime.fromisoformat(doc["created_at"])
    assert datetime.fromisoformat(doc["expires_at"]) - created == timedelta(hours=ledger.load_policy()["approval_ttl_hours"])
    assert new()["approval_id"] == doc["approval_id"]                                                      # 같은 일은 같은 id 다
    assert new(seq=1)["approval_id"] != doc["approval_id"] and new(key="k2")["approval_id"] != doc["approval_id"]


def test_creating_an_approval_twice_returns_the_first_file_and_never_resets_it():
    doc = new()
    stored, created = gate.create_approval(doc)
    assert created and stored == doc
    gate.set_state(doc["approval_id"], "approved", approved_usd_milli=500)
    again, created2 = gate.create_approval(new())
    assert not created2 and again["state"] == "approved" and again["approved_usd_milli"] == 500


def test_an_ended_approval_is_never_reopened():
    doc, _ = gate.create_approval(new())
    aid = doc["approval_id"]
    assert gate.set_state(aid, "approved", by="s1")["state"] == "approved"
    assert gate.set_state(aid, "denied", reason="rejected")["state"] == "denied"
    assert gate.set_state(aid, "approved")["state"] == "denied"                                           # 끝난 상태는 다시 열리지 않는다
    assert gate.set_state(aid, "pending")["state"] == "denied"
    assert gate.set_state("spa_missing", "approved") is None and gate.read_approval("not-an-id") is None


def test_list_sees_pending_and_approved_only_and_scope_filters():
    a, _ = gate.create_approval(new(key="a"))
    b, _ = gate.create_approval(new(scope="chat_session", key="b"))
    c, _ = gate.create_approval(new(key="c"))
    gate.set_state(c["approval_id"], "withdrawn")
    gate.set_state(b["approval_id"], "approved")
    assert {d["approval_id"] for d in gate.list_approvals(states=gate.OPEN_STATES)} == {a["approval_id"], b["approval_id"]}
    assert [d["approval_id"] for d in gate.list_approvals(scope="chat_session")] == [b["approval_id"]]

    def open_by_key(scope, key):                                     # 이 범위의 열린 승인 가운데 열쇠가 같은 가장 최근 것
        return next((d for d in gate.list_approvals(states=gate.OPEN_STATES, scope=scope) if d.get("key") == key), None)

    assert open_by_key("run", "a")["approval_id"] == a["approval_id"] and open_by_key("run", "c") is None
    assert open_by_key("chat_session", "b")["state"] == "approved"


def test_request_approval_is_idempotent_and_numbers_replacements():
    one = gate.request_approval(scope="run", key="k", fingerprint="fp", items=[item()], estimate_doc={"usd_milli": 100})
    again = gate.request_approval(scope="run", key="k", fingerprint="fp", items=[item()], estimate_doc={"usd_milli": 100})
    assert one["approval_id"] == again["approval_id"] and one["seq"] == 0
    gate.close_approval(one["approval_id"], state="withdrawn", reason="x")
    second = gate.request_approval(scope="run", key="k", fingerprint="fp", items=[item()], estimate_doc={"usd_milli": 100}, replaces=one["approval_id"])
    assert second["seq"] == 1 and second["replaces"] == one["approval_id"] and second["approval_id"] != one["approval_id"]


def test_expiry_and_the_since_day_follow_the_clock(monkeypatch):
    clock = Clock(2026, 10, 20, 9, 0, 0)
    monkeypatch.setattr(ledger, "clock", clock)
    doc = new()
    assert gate.since_day(doc) == "2026-10-20" and not gate.is_expired(doc)
    clock.advance(hours=24)
    assert gate.is_expired(doc) and not gate.is_expired(doc, clock.now - timedelta(hours=1))
    assert gate.since_day({}) == ""


def test_closing_an_approval_releases_its_remaining_share_first():
    doc = make_approval(approved_milli=1000, scope="chat_session")
    aid = doc["approval_id"]
    assert ledger.today_summary()["reserved_usd_milli"] == 1000
    closed = gate.close_approval(aid, state="withdrawn", reason="revoked")
    assert closed["state"] == "withdrawn" and ledger.today_summary()["reserved_usd_milli"] == 0
    assert gate.close_approval("spa_missing") is None
    never = make_approval(state="pending")
    assert gate.close_approval(never["approval_id"], state="denied")["state"] == "denied"                  # 예약을 가진 적 없는 승인도 닫힌다


def test_settling_an_approval_writes_the_final_sum_and_frees_the_rest():
    doc = make_approval(approved_milli=1000, scope="chat_session")
    aid = doc["approval_id"]
    assert ledger.request_reserve(aid, 300, "r1", "p|h|m")["ok"]
    ledger.request_settle(aid, "r1", ledger.day_of(ledger.now()), usd_milli=120)
    done = gate.settle_approval(aid)
    assert done["state"] == "settled" and done["final_usd_milli"] == 120
    assert ledger.today_summary()["reserved_usd_milli"] == 0 and ledger.today_summary()["spent_usd_milli"] == 120
    again = gate.settle_approval(aid)
    assert again["state"] == "settled" and ledger.today_summary()["spent_usd_milli"] == 120                  # 두 번 정산해도 같다
    full = make_approval(approved_milli=200, scope="chat_session", key="k2")
    ledger.request_reserve(full["approval_id"], 200, "r2", "p|h|m")
    ledger.request_settle(full["approval_id"], "r2", ledger.day_of(ledger.now()), usd_milli=200)
    assert gate.settle_approval(full["approval_id"])["state"] == "exhausted"                                  # 최대 지출을 다 썼다


# ═══ 승인 결재 (Task 밖의 범위) ═══════════════════════════════════════════════
def test_approve_simple_reserves_conversation_budgets_up_front_and_run_budgets_later():
    chat = gate.create_approval(new(scope="chat_session", key="c1"))[0]
    out = gate.approve_simple(chat["approval_id"], approved_milli=700, session="sess")
    assert out["state"] == "approved" and out["approved_usd_milli"] == 700 and out["decided_by"] and "sess" not in out["decided_by"]
    assert ledger.today_summary()["reserved_usd_milli"] == 700                                             # 대화 예산은 승인 때 통째로 건다
    run = gate.create_approval(new(scope="run", key="r1"))[0]
    gate.approve_simple(run["approval_id"], approved_milli=700)
    assert ledger.today_summary()["reserved_usd_milli"] == 700                                             # run 은 같은 시작이 다시 올 때 건다


def test_approve_simple_refuses_what_the_day_cannot_hold_and_the_wrong_flows():
    doc = gate.create_approval(new(scope="chat_session", key="c1"))[0]
    with pytest.raises(gate.SpendError) as raised:
        gate.approve_simple(doc["approval_id"], approved_milli=6000)
    assert raised.value.status == 409 and raised.value.code == gate.DAILY_CAP_REACHED and "daily" in raised.value.body()
    with pytest.raises(gate.SpendError) as raised:
        gate.approve_simple(doc["approval_id"], approved_milli=0)
    assert raised.value.status == 400 and raised.value.code == "invalid_amount"
    for scope in ("task", "diagnostic"):
        other = gate.create_approval(new(scope=scope, key=f"x-{scope}"))[0]
        with pytest.raises(gate.SpendError) as raised:
            gate.approve_simple(other["approval_id"])
        assert raised.value.code == "wrong_scope"
    gate.approve_simple(doc["approval_id"], approved_milli=500)
    with pytest.raises(gate.SpendError) as raised:
        gate.approve_simple(doc["approval_id"], approved_milli=500)
    assert raised.value.code == "not_waiting"
    with pytest.raises(gate.SpendError) as raised:
        gate.approve_simple("spa_missing")
    assert raised.value.status == 404


def test_approve_simple_closes_an_expired_pending_approval_instead_of_approving_it(monkeypatch):
    clock = Clock(2026, 10, 20, 9, 0, 0)
    monkeypatch.setattr(ledger, "clock", clock)
    doc = gate.create_approval(new(scope="run", key="r1"))[0]
    clock.advance(hours=25)
    with pytest.raises(gate.SpendError) as raised:
        gate.approve_simple(doc["approval_id"], approved_milli=100)
    assert raised.value.code == "expired" and gate.read_approval(doc["approval_id"])["state"] == "expired"


def test_a_replacing_conversation_approval_withdraws_the_one_it_replaces():
    old = make_approval(scope="chat_session", approved_milli=500, key="c")
    new_doc = gate.create_approval(new(scope="chat_session", key="c", seq=1, replaces=old["approval_id"]))[0]
    gate.approve_simple(new_doc["approval_id"], approved_milli=400)
    assert gate.read_approval(old["approval_id"])["state"] == "withdrawn"
    assert ledger.today_summary()["reserved_usd_milli"] == 400                                             # 옛 예약은 풀리고 새 예약만 남는다


def test_reject_simple_denies_a_pending_and_withdraws_an_approved_one():
    pending = gate.create_approval(new(scope="chat_session", key="p"))[0]
    assert gate.reject_simple(pending["approval_id"])["state"] == "denied"
    approved = make_approval(scope="chat_session", approved_milli=300, key="q")
    assert gate.reject_simple(approved["approval_id"])["state"] == "withdrawn" and ledger.today_summary()["reserved_usd_milli"] == 0
    with pytest.raises(gate.SpendError):
        gate.reject_simple(pending["approval_id"])
    task = gate.create_approval(new(scope="task", key="t"))[0]
    with pytest.raises(gate.SpendError) as raised:
        gate.reject_simple(task["approval_id"])
    assert raised.value.code == "wrong_scope"                                                              # Task 는 자기 흐름으로 거절한다


def test_default_max_is_the_estimate_plus_the_reapproval_margin_and_session_scopes_have_a_floor():
    run = new(scope="run")
    assert gate.default_max_milli(run) == 250 * 120 // 100
    chat = new(scope="chat_session")
    assert gate.default_max_milli(chat) == ledger.milli_ceil(ledger.load_policy()["nebula_session_budget_usd"]) * 120 // 100
    tiny = gate.new_approval(scope="run", owner="z", fingerprint="f", items=[item()], estimate_doc={"usd_milli": 0})
    assert gate.default_max_milli(tiny) == 1


# ═══ 실행 문맥 ═════════════════════════════════════════════════════════════
@pytest.fixture
def spend_world(registry):
    root, entry = registry
    install(root, evidence=[evidence_row(entry)])
    return entry


def test_run_spend_judges_each_call_by_its_effective_pair(spend_world):
    entry = spend_world
    paid = gate.make_pair(agent_id="paid-agent", harness=PAID_ID, model=PAID_MODEL)
    other = gate.make_pair(agent_id="paid-two", harness=PAID_ID, model=PAID_MODEL)
    doc = make_approval(entry=entry, agent_id="paid-agent")
    spend = gate.RunSpend(scope="run", approval=doc)
    got = spend.judge(entry, paid)
    assert got["ok"] and got["guard"] is not None and got["class"] == gate.METERED and spend.judge(entry, paid)["guard"] is got["guard"]    # 같은 짝은 같은 훅
    refused = spend.judge(entry, other)
    assert not refused["ok"] and refused["error"] == gate.NEEDS_COST_APPROVAL and refused["reason"] == "pair_not_approved"
    assert spend.refusals == [{"pair": gate.pair_key(other), "code": gate.NEEDS_COST_APPROVAL, "reason": "pair_not_approved"}]
    assert "approved cost gate" in spend.allows(entry, other)
    assert spend.allows(entry, paid) is None


def test_run_spend_without_an_approval_or_for_an_unbounded_pair_refuses_and_a_free_pair_passes(registry):
    root, entry = registry                                                                                 # 이 고정물에는 증거 행이 없다
    pair = gate.make_pair(agent_id="paid-agent", harness=PAID_ID, model=PAID_MODEL)
    spend = gate.RunSpend(scope="run")
    got = spend.judge(entry, pair)
    assert not got["ok"] and got["error"] == gate.COST_BOUND_UNAVAILABLE and got["reason"] == "output_cap"
    assert "cannot cap its cost" in spend.allows(entry, pair)
    free = local_entry()
    assert spend.judge(free, gate.make_pair(harness=free["id"], model="local-model")) == {"ok": True, "guard": None, "class": gate.LOCAL}
    install(root, evidence=[evidence_row(entry)])
    no_approval = gate.RunSpend(scope="run").judge(entry, pair)
    assert no_approval["error"] == gate.NEEDS_COST_APPROVAL and no_approval["reason"] == "no_approval"


def test_run_spend_rollback_closes_a_run_scope_approval_only():
    run = make_approval(scope="run", approved_milli=100, key="r")
    spend = gate.RunSpend(scope="run", approval=run)
    spend.rollback()
    assert gate.read_approval(run["approval_id"])["state"] == "withdrawn"
    chat = make_approval(scope="chat_session", approved_milli=100, key="c")
    gate.RunSpend(scope="chat_session", approval=chat).rollback()
    assert gate.read_approval(chat["approval_id"])["state"] == "approved"
    gate.RunSpend(scope="run").rollback()                                                                    # 승인이 없어도 조용하다


def test_run_spend_finish_settles_a_run_scope_approval_once():
    run = make_approval(scope="run", approved_milli=400, key="r")
    spend = gate.RunSpend(scope="run", approval=run)
    spend.finish()
    assert gate.read_approval(run["approval_id"])["state"] in ("settled", "exhausted") and ledger.today_summary()["reserved_usd_milli"] == 0
    spend.finish()
    chat = make_approval(scope="chat_session", approved_milli=400, key="c")
    gate.RunSpend(scope="chat_session", approval=chat).finish()
    assert gate.read_approval(chat["approval_id"])["state"] == "approved"                                    # 대화 승인은 run 이 끝나도 남는다


def test_a_run_approval_is_not_consumed_by_a_start_with_a_different_plan_digest():
    """승인의 키가 이미 계획의 지문을 품지만 소비하는 자리에서 한 번 더 잰다(1회차 리뷰 P0) - 사람이 본 계획이 아닌 시작은 승인을 가져가지 못하고 예약도 걸리지 않는다."""
    from backend.run_manager import RunRefused

    doc = make_approval(scope="run", approved_milli=100, key="r", reserve=False)
    gate.patch_approval(doc["approval_id"], plan_digest="digest-a")
    with pytest.raises(RunRefused) as raised:
        gate._start(gate.Admission("run", "r", [item()], gate.read_approval(doc["approval_id"]), 100, "digest-b"), "run-b")
    assert raised.value.code == gate.NEEDS_COST_APPROVAL and raised.value.status == 409 and raised.value.payload["reason"] == "plan_changed"
    kept = gate.read_approval(doc["approval_id"])
    assert kept["state"] == "approved" and kept["run_id"] == "" and ledger.today_summary()["reserved_usd_milli"] == 0
    spend = gate._start(gate.Admission("run", "r", [item()], kept, 100, "digest-a"), "run-a")
    assert spend.run_id == "run-a" and gate.read_approval(doc["approval_id"])["run_id"] == "run-a" and ledger.today_summary()["reserved_usd_milli"] == 100


# ═══ 폐쇄 판정 ═════════════════════════════════════════════════════════════
def test_the_gate_is_inert_only_on_a_mock_instance_and_a_spend_switch_wakes_it(monkeypatch):
    monkeypatch.delenv("NABLA_MOCK", raising=False)
    monkeypatch.delenv("NABLA_SPEND_GATE", raising=False)
    assert gate.inert() is False
    monkeypatch.setenv("NABLA_SPEND_GATE", "off")
    assert gate.inert() is False                                                                            # 스위치는 mock 이 아닌 곳을 끄지 못한다
    monkeypatch.setenv("NABLA_MOCK", "1")
    monkeypatch.delenv("NABLA_SPEND_GATE")
    assert gate.inert() is True
    for on in ("on", "1", "true", " ON "):
        monkeypatch.setenv("NABLA_SPEND_GATE", on)
        assert gate.inert() is False, on


def test_a_factory_that_declares_it_spends_nothing_is_recognised_and_silence_means_it_spends():
    def factory(entry):
        return None

    assert gate.non_spending_factory(factory) is False and gate.non_spending_factory(None) is False
    factory.spends_money = False
    assert gate.non_spending_factory(factory) is True
    factory.spends_money = 0                                                                                # 거짓처럼 보이는 값은 선언이 아니다
    assert gate.non_spending_factory(factory) is False
