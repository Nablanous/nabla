"""DeepSeek V4.1 Flash / V4 Pro 를 Claude Code 하네스로 — 모델 카탈로그의 첫 비-네이티브 끝점 조합.

`claude-code × deepseek-anthropic` 은 Claude Code CLI 를 `ANTHROPIC_BASE_URL=https://api.deepseek.com/anthropic` 로 향하게 한다. 이 파일이 잠그는 것:
  1) 행의 사실(명령 · 끝점 · 모델 둘 · API 키 인증 · 종량)과 구독 로그인이 없다는 것(가용성은 키 변수 하나).
  2) **종량 기본 거절** — 추천 게이트(`is_eligible_for_recommendation`)와 풀 배정(`pool_drop_reason`)이 동의 없이는 이 행을 거른다.
     CLI 하네스라서 `interface` 가 cli 여도 구독으로 읽히지 않는다.
  3) **비용은 토큰 × 카탈로그 단가** — 어느 행이나(끝점 행도 구독 좌석도). 하네스가 보고한 `total_cost_usd` 는 비용이 아니다(Claude Code 는 모르는 모델을 Opus
     단가로 매긴다) - 기록의 `reported_cost_usd` 진단 칸에만 남는다. 단가가 없거나 토큰 수를 못 받았으면 모른다(None). 러너 기록(`node_executions[].cost_usd`)까지 본다.
     읽기 · 쓰기 구분(캐시 쓰기는 적중이 아니다)은 `usage` · `modelUsage` 합 · 세션 커서의 차 세 갈래 모두에서 지켜진다.
  4) 어댑터: 끝점 환경(주소 · Bearer 키 · 보조 모델 이름)은 실리고, 구독의 크레덴셜은 어디에도 복사되거나 실리지 않는다.
네트워크 · 실제 CLI 0 — `run_cli` 를 갈아 끼우고, 키 값과 크레덴셜은 시험이 만든 가짜다.
"""
from __future__ import annotations

import asyncio
import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

from backend import harness_catalog, agent_profiles as ap
from backend import assignment, model_catalog, pricing, storage
from backend.executor import team_runner
from backend.executor.adapters import claude_cli, cli_common
from backend.executor.adapters.base import AdapterResult
from backend.executor.adapters.mock import MockAdapter
from backend.executor.team_runner import TeamRunner
from backend.schema.validator import validate_structure

import _m2_helpers as H
from _models import load_models
from _paths import REPO_ROOT
from _optional import needs_seed_roster

ROW_ID = "claude-code-deepseek-anthropic"
KEY_VALUE = "sk-test-DEEPSEEK-fixture-0123456789"
OAUTH_SENTINEL = "SENTINEL-CLAUDE-AI-OAUTH-ACCESS-TOKEN"
TODAY = "2026-10-20"
STAMP = "2026-10-20T00:00:00Z"
# 2026-10-17 은 토요일이다 — DeepSeek 의 피크 창(월-금 UTC)이 아니므로 오프피크 단가 그대로다
OFF_PEAK = datetime(2026, 10, 17, 12, 0, tzinfo=timezone.utc)
PEAK = datetime(2026, 10, 19, 2, 0, tzinfo=timezone.utc)                 # 월요일 02:00 UTC — 피크(단가 2배)
TOKENS = {"input": 1_000_000, "cached": 200_000, "output": 500_000}      # 캐시 포함 입력 100만 중 20만이 캐시
# flash 오프피크: 미스 0.15 · 히트 0.003 · 출력 0.60 USD/1M → 0.8*0.15 + 0.2*0.003 + 0.5*0.6
FLASH_OFF_PEAK = round(0.8 * 0.15 + 0.2 * 0.003 + 0.5 * 0.6, 6)
PRO_OFF_PEAK = round(0.8 * 0.66 + 0.2 * 0.022 + 0.5 * 1.98, 6)

ROWS = {r["id"]: r for r in load_models()}
ENTRY = ROWS[ROW_ID]


# ── 1) 행의 사실 ──────────────────────────────────────────────────────────────
def test_the_row_runs_claude_code_against_deepseeks_anthropic_endpoint():
    assert ENTRY["interface"] == "cli" and ENTRY["command"] == "claude"
    assert claude_cli.ClaudeCLIAdapter(ENTRY).command == "claude" and ENTRY["cli_model"] == "deepseek-flash"
    ep = model_catalog.endpoint_of(ENTRY)
    assert ep == {"id": "deepseek-anthropic", "label": "DeepSeek API (Anthropic format)", "vendor": "deepseek",
                  "protocol": "anthropic", "base_url": "https://api.deepseek.com/anthropic", "api_key_env": "DEEPSEEK_API_KEY"}
    assert ENTRY["submodels"] == ["deepseek-flash", "deepseek-v4-pro"]                      # 공식 현행 id 둘 — 옛 별칭은 없다
    cat = ENTRY["catalog"]
    assert (cat["auth_type"], cat["metered"], cat["unattended_ok"]) == ("api_key", True, True)
    assert "auth_file" not in ENTRY and "dynamic_workflow" not in ENTRY                       # 구독의 것은 가져오지 않는다


def test_the_per_model_facts_are_the_vendors_and_unverified_ones_are_marked():
    facts = ENTRY["catalog"]["combos"]
    for name in ("deepseek-flash", "deepseek-v4-pro"):
        assert facts[name]["context"] == 1_000_000 and facts[name]["thinking"] is True
        assert facts[name]["efforts"] is None                       # 모른다 — Claude Code 가 모르는 모델 id 에서 강도를 보내는지 관측 전이다
        assert {"efforts", "effort_default"} <= set(facts[name]["unverified"])
    assert ENTRY["efforts"] == [] and "submodel_efforts" not in ENTRY                          # 모르는 손잡이는 내놓지 않는다
    assert facts["deepseek-flash"]["price"] == {"input": 0.15, "cached_input": 0.003, "output": 0.6}
    assert facts["deepseek-v4-pro"]["price"] == {"input": 0.66, "cached_input": 0.022, "output": 1.98}
    assert ENTRY["pricing"]["peak"]["multiplier"] == 2.0


def test_availability_is_the_key_variable_not_a_subscription_login(monkeypatch):
    from backend import availability

    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    availability.clear_cache()
    ok, why = availability.check_availability(ENTRY)
    assert not ok and "DEEPSEEK_API_KEY" in why and "Sign in" not in why
    monkeypatch.setenv("DEEPSEEK_API_KEY", KEY_VALUE)
    availability.clear_cache()
    assert availability.check_availability(ENTRY)[0] is True
    assert availability.login_state(ENTRY) is True
    assert availability.cli_provider_id(ENTRY, {"runtime": "cli"}) is None                     # 구독의 사용량 창은 이 행의 것이 아니다
    assert availability.cli_provider_id(ROWS["claude-code"], {"runtime": "cli"}) == "claude"


def test_the_real_availability_check_for_an_endpoint_row_is_the_key_variable(monkeypatch):
    """위 시험은 `conftest` 의 봉인 사본을 지난다 - 이쪽은 봉인 밑의 **제품** `availability._check_cli` 를 직접 잰다(설치 여부만 가짜)."""
    from backend import availability

    real = availability._check_cli.real
    monkeypatch.setattr(harness_catalog.shutil, "which", lambda *a, **k: "C:/fake/claude.exe")
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    ok, why = real(ENTRY)
    assert not ok and "DEEPSEEK_API_KEY" in why and "log" not in why.lower() and "Auth" not in why
    monkeypatch.setenv("DEEPSEEK_API_KEY", KEY_VALUE)
    assert real(ENTRY) == (True, "CLI available (custom endpoint)")
    assert real(ROWS["claude-code"])[0] in (True, False)                              # 구독 행은 종전 경로(로그인 탐침)를 지난다 - 여기서는 봉인된 탐침
    monkeypatch.setattr(harness_catalog.shutil, "which", lambda *a, **k: None)
    assert real(ENTRY) == (False, "CLI not installed")


# ── 2) 종량 기본 거절 ─────────────────────────────────────────────────────────
def _profile(entry: dict, sub: str) -> tuple[dict, dict]:
    agent = {"id": f"{entry['id']}-probe", "runtime": "cli", "engine": {"model_id": entry["id"], "submodel": sub}}
    profile = {
        "status": {"enabled": True, "installed": True, "signed_in": "yes", "available": True, "reason": "Ready"},
        "base": {"runtime": "cli", "transport": "headless"},
        "capacity": ap._build_capacity_section(agent, entry, {}, computed_at=STAMP),
        "models": ap._build_models_section(agent, entry, computed_at=STAMP),
    }
    return profile, next(r for r in profile["models"] if r["submodel"] == sub)


def test_the_recommendation_gate_refuses_metered_seats_by_default():
    profile, row = _profile(ENTRY, "deepseek-flash")
    assert row["billing"] == "api" and profile["capacity"]["state"] == "metered"
    assert not row["billing_note"] and not row["superseded_by"] and not row["retire_after"]    # 막는 까닭은 종량 하나뿐이다
    assert ap.is_eligible_for_recommendation(profile, row, allow_metered=False, today=TODAY) == (False, "metered_excluded")
    # 동의가 있으면 이 행을 막는 다른 규칙은 없다 — 위 거절이 종량 때문임을 보인다
    assert ap.is_eligible_for_recommendation(profile, row, allow_metered=True, today=TODAY) == (True, None)
    # 라우터의 자동 선택(`pickable` · workflow 의 `auto_pick`)이 읽는 정액 판정도 같은 답이다 - 종량은 정액의 증거가 아니다
    assert assignment._flat_rate({"capacity": profile["capacity"], "cost": assignment._candidate_cost_metrics(profile, row, "implementation")}) is False


def test_the_same_harness_on_the_subscription_stays_a_flat_rate_seat():
    profile, row = _profile(ROWS["claude-code"], "claude-haiku-5-5")
    assert row["billing"] == "subscription" and profile["capacity"]["state"] != "metered"
    assert ap.is_eligible_for_recommendation(profile, row, allow_metered=False, today=TODAY) == (True, None)
    assert assignment._flat_rate({"capacity": profile["capacity"], "cost": assignment._candidate_cost_metrics(profile, row, "implementation")}) is True


def test_the_pool_assignment_gate_blocks_it_until_the_route_policy_allows_metered():
    node = {"id": "n", "model": {"id": ROW_ID, "submodel": "deepseek-flash"}}
    facts = assignment.pool_cell_facts(ROW_ID, entry=ENTRY, node=node)
    assert facts["metered"] is True
    blocked = assignment.pool_drop_reason(facts, policy={**assignment.DEFAULT_POLICY, "allow_metered": False})
    assert blocked["code"] == "policy_blocked" and blocked["detail"] == "metered"
    assert assignment.pool_drop_reason(facts, policy={**assignment.DEFAULT_POLICY, "allow_metered": True}) is None
    assert assignment.DEFAULT_POLICY["allow_metered"] is False                                # 기본이 거절이다
    sub = assignment.pool_cell_facts("claude-code", entry=ROWS["claude-code"], node={"id": "n", "model": {"id": "claude-code"}})
    assert sub["metered"] is False


# ── 3) 비용: 토큰 × 카탈로그 단가, 하네스 보고값은 버린다 ──────────────────────────
@pytest.fixture
def frozen_clock(monkeypatch):
    """러너의 비용 계산이 읽는 시계 — 피크 창(월-금)에 걸리지 않게 토요일에 고정한다."""
    class _Clock(datetime):
        now_value = OFF_PEAK

        @classmethod
        def now(cls, tz=None):
            return cls.now_value

    monkeypatch.setattr(team_runner, "datetime", _Clock)
    return _Clock


def test_pricing_prices_tokens_from_the_catalog_with_cache_and_peak():
    flash = pricing.cost_usd(ENTRY, TOKENS, at=OFF_PEAK, submodel="deepseek-flash")
    pro = pricing.cost_usd(ENTRY, TOKENS, at=OFF_PEAK, submodel="deepseek-v4-pro")
    assert flash == FLASH_OFF_PEAK == 0.4206 and pro == PRO_OFF_PEAK
    assert pricing.cost_usd(ENTRY, TOKENS, at=PEAK, submodel="deepseek-flash") == round(FLASH_OFF_PEAK * 2, 6)
    assert pricing.cost_usd(ENTRY, TOKENS, at=OFF_PEAK) == flash                              # 서브모델을 안 골랐으면 기본 모델(flash)


def test_the_harness_reported_cost_is_ignored_on_a_custom_endpoint(frozen_clock):
    """Claude Code 는 모르는 모델을 Opus 단가로 매긴다 — 그 값($99)이 아니라 토큰 × 카탈로그 단가다. `_call_cost` 는 보고값을 인자로 받지도 않는다."""
    got = TeamRunner._call_cost(ENTRY, TOKENS, "deepseek-flash")
    assert got == FLASH_OFF_PEAK
    assert TeamRunner._call_cost(ENTRY, TOKENS, "deepseek-v4-pro") == PRO_OFF_PEAK
    assert TeamRunner._call_cost(ENTRY, {}, "deepseek-flash") is None                        # 토큰을 모르면 비용도 모른다 — 보고값으로 짓지 않는다


def test_a_model_without_a_catalog_price_costs_unknown_not_the_reported_value(frozen_clock):
    unpriced = {**ENTRY, "pricing": {**ENTRY["pricing"], "submodels": {}}}
    assert TeamRunner._call_cost(unpriced, TOKENS, "deepseek-v4-pro") is None                 # 단가 행이 없는 서브모델
    assert TeamRunner._call_cost(unpriced, TOKENS, "not-in-the-catalog") is None
    no_pricing = {**ENTRY, "pricing": None}
    assert TeamRunner._call_cost(no_pricing, TOKENS, "deepseek-flash") is None


def test_native_rows_price_from_the_catalog_only_and_never_from_the_reported_cost(frozen_clock):
    """구독 좌석 · 네이티브 행도 끝점 행과 같다(리뷰 1회차 P1) - 단가를 알면 토큰 × 단가, 모르면 모름이다. 하네스가 보고한 값은 어느 쪽에도 들지 않는다."""
    assert ROWS["claude-code"]["pricing"] is None                                             # 구독 좌석 - 카탈로그에 호출당 단가가 없다
    assert TeamRunner._call_cost(ROWS["claude-code"], TOKENS, "claude-sonnet-5-5") is None
    assert TeamRunner._call_cost(ROWS["claude-api"], TOKENS, "claude-sonnet-5-5") == pricing.cost_usd(
        ROWS["claude-api"], TOKENS, at=OFF_PEAK, submodel="claude-sonnet-5-5") > 0
    assert TeamRunner._call_cost(ROWS["claude-api"], {}, "claude-sonnet-5-5") is None


class _Reports(MockAdapter):
    """토큰은 맞게 세고 비용은 터무니없이 보고하는 하네스 — Opus 단가로 매긴 값 흉내."""

    async def call(self, prompt, node_spec, workspace_dir, **kw):
        return AdapterResult(text="done", duration=0.1, tokens=dict(TOKENS), cost_usd=99.0)


class _Parsed(MockAdapter):
    """실제 파서(`ClaudeCLIAdapter._parse`)가 `body`(CLI 결과 객체)에서 만든 결과를 돌려주는 어댑터 - 토큰 모양을 시험이 지어내지 않는다."""

    def __init__(self, entry, body):
        super().__init__(entry)
        self.body = body

    async def call(self, prompt, node_spec, workspace_dir, **kw):
        return claude_cli.ClaudeCLIAdapter(self.model_entry)._parse(cli_common.ProcResult(0, json.dumps(self.body), "", 0.1), None)


def _team(sub: str | None, *, row_id: str = ROW_ID):
    model = {"id": row_id, **({"submodel": sub} if sub else {})}
    return H.team([H.node("a", model=model)], [], final="a")


def test_a_deepseek_run_through_claude_code_records_the_catalog_price(tmp_path, frozen_clock):
    run, _ = H.run(_team("deepseek-flash"), tmp_path, factory=lambda entry: _Reports(entry))
    assert run["status"] == "completed"
    call = run["node_executions"][0]
    assert call["model"] == ROW_ID and call["cost_usd"] == FLASH_OFF_PEAK != 99.0
    assert run["totals"]["cost_usd"] == FLASH_OFF_PEAK
    # 하네스가 보고한 값은 진단 칸에만 남는다 - 노드 기록과 호출 원장 둘 다, 합계에는 들지 않는다
    assert call["reported_cost_usd"] == run["call_executions"][0]["reported_cost_usd"] == 99.0
    pro, _ = H.run(_team("deepseek-v4-pro"), tmp_path, factory=lambda entry: _Reports(entry))
    assert pro["node_executions"][0]["cost_usd"] == PRO_OFF_PEAK


def test_a_subscription_seat_run_records_an_unknown_cost_and_keeps_the_reported_one_as_a_note(tmp_path, frozen_clock):
    """리뷰 1회차 P1-3 - 구독 좌석(claude-code, 호출당 단가 없음)도 하네스가 보고한 $99 를 비용으로 기록하지 않는다. `cost_usd` 는 모름(None)이고, 보고값은
    `reported_cost_usd` 에만 있으며 합계에 들지 않는다. 구독은 호출마다 청구되지 않으므로 종량 미상으로 세지도 않는다."""
    run, _ = H.run(_team("claude-sonnet-5-5", row_id="claude-code"), tmp_path, factory=lambda entry: _Reports(entry))
    assert run["status"] == "completed"
    node, call = run["node_executions"][0], run["call_executions"][0]
    assert node["cost_usd"] is None and call["cost_usd"] is None
    assert node["reported_cost_usd"] == call["reported_cost_usd"] == 99.0
    assert "metered" not in call
    totals = run["totals"]
    assert totals["cost_usd"] == 0 and totals["cost_unknown_calls"] == 0 and totals["cost_complete"] is True


def test_a_run_without_a_catalog_price_shows_unknown(tmp_path, frozen_clock):
    """사용자가 단가를 안 적고 등록한 모델 — 하네스가 99 달러라고 보고해도 기록은 모름이다."""
    model_catalog.register_endpoint({"harness": "claude-code", "id": "no-price", "base_url": "https://gw.example/anthropic",
                                     "api_key_env": "GW_KEY", "models": [{"model": "mystery-1"}]})
    raw = json.loads((REPO_ROOT / "registry" / "models.json").read_text(encoding="utf-8"))
    entry = next(r for r in model_catalog.project_rows(raw, model_catalog.load()) if r["id"] == "claude-code-no-price")
    assert entry["pricing"] is None and mc_billing(entry) == "metered"
    struct = H.team([H.node("a", model={"id": entry["id"], "submodel": "mystery-1"})], [], final="a")
    runner = TeamRunner(struct, "q", registry_dir=H.REGISTRY, runs_root=tmp_path / "runs", adapter_factory=lambda e: _Reports(e),
                        models=[*H.MODELS, entry], timeout_grace=0.0)
    run = asyncio.run(runner.run())
    assert run["status"] == "completed"
    call = run["node_executions"][0]
    assert call["cost_usd"] is None                                              # 99.0 이 아니다 — 모른다
    assert call["reported_cost_usd"] == 99.0                                     # 보고값은 진단 칸에만
    assert run["totals"]["cost_usd"] == 0 and run["totals"]["cost_unknown_calls"] == 1 and run["totals"]["cost_complete"] is False


def mc_billing(entry):
    return model_catalog.billing_class(entry)


# ── 4) 어댑터: 끝점 환경은 싣고, 구독 크레덴셜은 어디에도 없다 ────────────────────────────
RESULT = {
    "type": "result", "subtype": "success", "is_error": False, "result": "hello from deepseek", "num_turns": 1,
    "session_id": "00000000-0000-4000-8000-000000000001", "total_cost_usd": 12.5,
    "usage": {"input_tokens": 800_000, "cache_read_input_tokens": 200_000, "cache_creation_input_tokens": 0, "output_tokens": 500_000},
    "modelUsage": {"deepseek-flash": {"inputTokens": 800_000, "outputTokens": 500_000, "cacheReadInputTokens": 200_000,
                                      "cacheCreationInputTokens": 0, "costUSD": 12.5}},
}


@pytest.fixture
def sandbox(tmp_path, monkeypatch):
    """시험의 데이터 뿌리 · CLI 홈 · 가짜 구독 로그인 폴더 — 실제 폴더는 열지 않는다."""
    root = tmp_path / "root"
    real = tmp_path / "real-claude"
    real.mkdir()
    (real / ".credentials.json").write_text(json.dumps({"claudeAiOauth": {"accessToken": OAUTH_SENTINEL}}), encoding="utf-8")
    (real / ".claude.json").write_text(json.dumps({"oauthAccount": {"emailAddress": "someone@example.com"}}), encoding="utf-8")
    monkeypatch.setattr(storage, "root", lambda: root)
    monkeypatch.setenv("NABLA_CLI_HOME", str(tmp_path / "cli-home"))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(real))                    # 구독의 실홈 흉내 — 네이티브 경로는 이것을 복사한다
    monkeypatch.setenv("DEEPSEEK_API_KEY", KEY_VALUE)
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "https://wrong.example")      # 주변 환경이 끝점을 뒤집지 못해야 한다
    captured: dict = {}

    async def fake(args, **kw):
        captured["args"], captured["env"] = list(args), dict(kw.get("env") or {})
        return cli_common.ProcResult(0, json.dumps(RESULT), "", 0.5)

    monkeypatch.setattr(claude_cli, "run_cli", fake)
    return type("Box", (), {"root": root, "real": real, "cap": captured, "cli_home": tmp_path / "cli-home", "ws": tmp_path})


def _call(sandbox, entry=ENTRY, node=None, **kw):
    node = node or {"id": "n1", "model": {"id": entry["id"], "submodel": "deepseek-flash"}}
    return asyncio.run(claude_cli.ClaudeCLIAdapter(entry).call("hi", node, sandbox.ws, timeout=5, **kw))


def _files_with(root: Path, needle: str) -> list[str]:
    hits = []
    for p in root.rglob("*") if root.exists() else []:
        if p.is_file():
            try:
                if needle in p.read_text(encoding="utf-8", errors="ignore"):
                    hits.append(str(p))
            except OSError:
                pass
    return hits


def test_the_endpoint_environment_is_set_and_the_subscription_login_is_not_copied_anywhere(sandbox):
    res = _call(sandbox)
    args, env = sandbox.cap["args"], sandbox.cap["env"]
    assert res.ok and res.text == "hello from deepseek"
    assert args[args.index("--model") + 1] == "deepseek-flash[1m]"                 # 컨텍스트 1M — DeepSeek 통합 문서의 `[1m]` 규약
    assert env["ANTHROPIC_BASE_URL"] == "https://api.deepseek.com/anthropic"        # 주변의 값이 아니라 끝점 선언
    assert env["ANTHROPIC_AUTH_TOKEN"] == KEY_VALUE and "ANTHROPIC_API_KEY" not in env and "DEEPSEEK_API_KEY" not in env
    assert env["ANTHROPIC_DEFAULT_OPUS_MODEL"] == env["ANTHROPIC_DEFAULT_SONNET_MODEL"] == "deepseek-flash[1m]"
    assert env["ANTHROPIC_DEFAULT_HAIKU_MODEL"] == env["CLAUDE_CODE_SUBAGENT_MODEL"] == "deepseek-flash"
    config = Path(env["CLAUDE_CONFIG_DIR"])
    assert config.is_relative_to(sandbox.root / "config" / "endpoints" / "deepseek-anthropic")      # 사용자 소유의 끝점 전용 폴더
    assert config != sandbox.real and Path(env["HOME"]) == sandbox.cli_home / "claude-home"
    # 구독 로그인은 이 호출 어디에도 없다: 설정 폴더에 크레덴셜 파일이 없고, 어느 환경값 · 어느 파일에도 토큰이 없다
    assert not (config / ".credentials.json").exists() and not (config / ".claude.json").exists()
    assert not any(OAUTH_SENTINEL in str(v) for v in env.values())
    assert _files_with(sandbox.root, OAUTH_SENTINEL) == [] and _files_with(sandbox.cli_home, OAUTH_SENTINEL) == []
    assert not any(p.name in (".credentials.json", ".claude.json") for p in sandbox.cli_home.rglob("*"))


STRIPPED = ("CLAUDE_CODE_OAUTH_TOKEN", "CLAUDE_CODE_OAUTH_REFRESH_TOKEN", "CLAUDE_CODE_USE_BEDROCK", "CLAUDE_CODE_USE_VERTEX", "CLAUDE_CODE_USE_FOUNDRY",
            "CLAUDE_CODE_SKIP_BEDROCK_AUTH", "ANTHROPIC_PROFILE", "ANTHROPIC_FEDERATION_RULE_ID", "ANTHROPIC_ORGANIZATION_ID", "ANTHROPIC_IDENTITY_TOKEN_FILE",
            "ANTHROPIC_CUSTOM_HEADERS", "ANTHROPIC_FOUNDRY_API_KEY", "ANTHROPIC_BETAS")


def test_no_subscription_or_other_provider_switch_survives_into_an_endpoint_call(sandbox, monkeypatch):
    """서버를 띄운 셸에 구독 토큰이나 공급자 스위치가 있어도 끝점 호출의 자식 환경에는 없다 — Claude Code 의 인증 순서에서 `CLAUDE_CODE_USE_*` 는
    `ANTHROPIC_AUTH_TOKEN` 보다 앞이라 끝점 주소를 우회하고, `CLAUDE_CODE_OAUTH_TOKEN` 은 Bearer 토큰이 없을 때 뒤를 잇는다."""
    for name in STRIPPED:
        monkeypatch.setenv(name, OAUTH_SENTINEL)
    monkeypatch.setenv("SOME_USER_SETTING", "kept")                      # 사용자가 셸에서 정한 다른 변수는 종전대로 둔다(`clean_env`)
    monkeypatch.setenv("CLAUDE_CODE_GIT_BASH_PATH", "C:/Program Files/Git/bin/bash.exe")      # 자격이 아닌 `CLAUDE_CODE_*` 는 Windows 에서 claude 가 bash 를 찾는 데 쓴다 - 벗기지 않는다
    _call(sandbox)
    env = sandbox.cap["env"]
    assert not [n for n in STRIPPED if n in env], "an endpoint call must not carry subscription, provider-switch or custom-header variables"
    assert not any(OAUTH_SENTINEL in str(v) for v in env.values()) and env["SOME_USER_SETTING"] == "kept"
    assert env["CLAUDE_CODE_GIT_BASH_PATH"].endswith("bash.exe")
    # 양성 대조 — 구독 행은 사용자가 정한 자기 변수를 종전대로 공식 바이너리에 그대로 준다(Nabla 가 읽거나 저장하지 않는다)
    _call(sandbox, entry=ROWS["claude-code"], node={"id": "n9", "model": {"id": "claude-code", "submodel": "claude-sonnet-5-5"}})
    assert sandbox.cap["env"].get("CLAUDE_CODE_OAUTH_TOKEN") == OAUTH_SENTINEL


def test_a_keyless_local_endpoint_still_gets_a_bearer_placeholder_so_no_subscription_credential_is_consulted(sandbox, monkeypatch):
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", OAUTH_SENTINEL)
    local = {**ENTRY, "endpoint": {**ENTRY["endpoint"], "base_url": "http://127.0.0.1:11434/anthropic", "api_key_env": None}}
    res = _call(sandbox, entry=local)
    env = sandbox.cap["env"]
    assert res.ok and env["ANTHROPIC_BASE_URL"] == "http://127.0.0.1:11434/anthropic"
    assert env["ANTHROPIC_AUTH_TOKEN"] == claude_cli._KEYLESS_TOKEN                # 인증 순서 2번 — 아래 순위(OAuth 환경 토큰 · 프로필 · 구독)는 보지 않는다
    assert "CLAUDE_CODE_OAUTH_TOKEN" not in env and not any(OAUTH_SENTINEL in str(v) for v in env.values())
    assert KEY_VALUE not in str(env)                                              # DEEPSEEK_API_KEY 는 이 끝점의 키가 아니다


def test_the_native_path_does_copy_the_login_which_is_why_the_endpoint_path_must_not(sandbox):
    """양성 대조 — 같은 시험 환경에서 구독 행은 로그인을 격리 폴더로 복사한다(`isolated_claude_config`). 끝점 행은 그 경로를 타지 않는다."""
    _call(sandbox, entry=ROWS["claude-code"], node={"id": "n2", "model": {"id": "claude-code", "submodel": "claude-sonnet-5-5"}})
    assert _files_with(sandbox.cli_home, OAUTH_SENTINEL)                   # 구독 경로의 사실(시험의 가짜 토큰이 복사된다)
    assert "ANTHROPIC_BASE_URL" not in sandbox.cap["env"] or sandbox.cap["env"]["ANTHROPIC_BASE_URL"] == "https://wrong.example"
    assert "ANTHROPIC_AUTH_TOKEN" not in sandbox.cap["env"]


def test_the_harness_reported_cost_is_dropped_by_the_adapter_and_kept_only_as_a_note(sandbox):
    res = _call(sandbox)
    assert res.cost_usd is None
    assert res.native["reported_cost_usd"] == 12.5
    assert all("cost_usd" not in row for row in (res.native.get("models") or {}).values())
    assert res.tokens["input"] == 1_000_000 and res.tokens["cached"] == 200_000 and res.tokens["output"] == 500_000
    # 구독 행의 어댑터는 보고값을 결과에 그대로 싣는다 - 러너가 그것을 비용으로 쓰지 않고 `reported_cost_usd` 진단 칸으로만 옮긴다(위 `_Reports` 시험들)
    native = _call(sandbox, entry=ROWS["claude-code"], node={"id": "n3", "model": {"id": "claude-code", "submodel": "claude-sonnet-5-5"}})
    assert native.cost_usd == 12.5


def test_an_endpoint_row_ignores_inherit_mode_and_always_runs_isolated(sandbox):
    """상속 모드(`harness_mode: inherit`)는 이 기계의 하네스 그대로(자기 로그인 · 설정)인데 끝점 호출은 구독 로그인이 없고 키를 든 채 남의 주소로 나간다 - 작업 폴더의
    `.claude/settings.json`(env 로 주소를 덮거나 apiKeyHelper 를 더할 수 있다)과 개인 메모리를 막는 격리 모드의 차단 플래그가 끝점 행에도 그대로 선다."""
    node = {"id": "n4", "harness_mode": "inherit", "model": {"id": ROW_ID, "submodel": "deepseek-v4-pro"}}
    _call(sandbox, node=node)
    env, args = sandbox.cap["env"], sandbox.cap["args"]
    base = sandbox.root / "config" / "endpoints" / "deepseek-anthropic" / ROW_ID
    assert Path(env["CLAUDE_CONFIG_DIR"]).is_relative_to(base) and Path(env["HOME"]) == sandbox.cli_home / "claude-home"
    assert env["ANTHROPIC_AUTH_TOKEN"] == KEY_VALUE and not any(OAUTH_SENTINEL in str(v) for v in env.values())
    assert args[args.index("--model") + 1] == "deepseek-v4-pro[1m]"
    assert "--setting-sources" in args and args[args.index("--setting-sources") + 1] == "user"          # 격리 모드의 차단 플래그(불변식 7)
    assert "--strict-mcp-config" in args


def test_cache_write_tokens_are_not_priced_as_cache_hits_on_an_endpoint(sandbox, monkeypatch, frozen_clock):
    """Claude Code 의 `cache_creation_input_tokens` 는 캐시 **쓰기**다(Anthropic 은 입력의 1.25 배). 끝점 행에서는 캐시 적중 단가로 세지 않는다 - 비캐시 입력으로 남는다."""
    usage = {"input_tokens": 100_000, "cache_read_input_tokens": 200_000, "cache_creation_input_tokens": 700_000, "output_tokens": 10_000}

    async def fake(args, **kw):
        sandbox.cap["args"] = list(args)
        return cli_common.ProcResult(0, json.dumps({**RESULT, "usage": usage, "modelUsage": {}}), "", 0.5)

    monkeypatch.setattr(claude_cli, "run_cli", fake)
    res = _call(sandbox)
    assert res.tokens["input"] == 1_000_000 and res.tokens["cached"] == 200_000        # 쓰기 700K 는 캐시 안이 아니다
    cost = TeamRunner._call_cost(ENTRY, res.tokens, "deepseek-flash")
    assert cost == round(0.8 * 0.15 + 0.2 * 0.003 + 0.01 * 0.6, 6) or abs(cost - (0.8 * 0.15 + 0.2 * 0.003 + 0.01 * 0.6)) < 1e-9
    native = _call(sandbox, entry=ROWS["claude-code"], node={"id": "n5", "model": {"id": "claude-code", "submodel": "claude-sonnet-5-5"}})
    assert native.tokens["cached"] == 900_000                                          # 구독 행은 종전 의미(read + creation)


# 한 호출이 주 루프의 `usage` 와 모델별 합계(`modelUsage`)를 둘 다 낸 결과 - 합이 `usage` 보다 크면 어댑터가 합을 쓴다(자식 · 보조 모델 몫까지, D130). 캐시 읽기 200K · 쓰기 700K
# 는 주 루프 몫이고 합은 그 두 배다(리뷰 1회차 P1-2 의 재현). 읽기만 적중이다 - 쓰기는 입력 단가로 센다.
WRITES_USAGE = {"input_tokens": 100_000, "cache_read_input_tokens": 200_000, "cache_creation_input_tokens": 700_000, "output_tokens": 10_000}
WRITES_ROW = {"inputTokens": 200_000, "cacheReadInputTokens": 400_000, "cacheCreationInputTokens": 1_400_000, "outputTokens": 20_000, "costUSD": 12.5}
WRITES_AGGREGATE = {**RESULT, "usage": WRITES_USAGE, "modelUsage": {"deepseek-flash": WRITES_ROW}}
# DeepSeek flash 오프피크: 비캐시 입력 1.6M(미스 0.2M + 쓰기 1.4M) · 적중 0.4M · 출력 20K
AGGREGATE_COST = 1.6 * 0.15 + 0.4 * 0.003 + 0.02 * 0.6                              # 0.2532


def _with_output(sandbox, monkeypatch, body):
    async def fake(args, **kw):
        sandbox.cap["args"] = list(args)
        return cli_common.ProcResult(0, json.dumps(body), "", 0.5)

    monkeypatch.setattr(claude_cli, "run_cli", fake)


def test_cache_writes_stay_out_of_the_hits_when_the_model_usage_total_replaces_the_main_loop(sandbox, monkeypatch, frozen_clock):
    """`modelUsage` 합이 `usage` 보다 크면 합의 `cached` 가 `usage` 의 것을 덮어쓴다 - 거기서 읽기와 쓰기를 더하면 `usage` 갈래가 지킨 구분이 무너져 쓰기 1.4M 이
    적중 단가로 계상됐다(비용 $0.0474, 맞는 값은 $0.2532)."""
    _with_output(sandbox, monkeypatch, WRITES_AGGREGATE)
    res = _call(sandbox)
    assert res.tokens["input"] == 2_000_000 and res.tokens["output"] == 20_000        # 합이 이겼다(주 루프는 1.0M · 10K)
    assert res.tokens["cached"] == 400_000                                              # 읽기만 - 쓰기 1.4M 은 입력으로 남는다
    assert TeamRunner._call_cost(ENTRY, res.tokens, "deepseek-flash") == pytest.approx(AGGREGATE_COST, abs=1e-6)
    assert round(AGGREGATE_COST, 4) == 0.2532
    # 양성 대조 - 구독 행은 종전 의미(읽기 + 쓰기)로 같은 합을 읽는다
    native = _call(sandbox, entry=ROWS["claude-code"], node={"id": "n6", "model": {"id": "claude-code", "submodel": "claude-sonnet-5-5"}})
    assert native.tokens["input"] == 2_000_000 and native.tokens["cached"] == 1_800_000


def _resume_chain(sandbox, monkeypatch, entry, bodies, *, sid):
    """세션 기억 노드를 `bodies` 순서로 부른다 - 첫 호출은 새 세션(`--session-id`), 다음은 `--resume`. 호출마다 결과를 돌려준다."""
    queue = list(bodies)
    seen: list[list[str]] = []

    async def fake(args, **kw):
        seen.append(list(args))
        return cli_common.ProcResult(0, json.dumps({**queue.pop(0), "session_id": sid}), "", 0.5)

    monkeypatch.setattr(claude_cli, "run_cli", fake)
    node = {"id": "r1", "memory": "session", "model": {"id": entry["id"], "submodel": entry["cli_model"]}}
    adapter = claude_cli.ClaudeCLIAdapter({**entry, "supports_session": True})
    out, token = [], None
    for _ in bodies:
        res = asyncio.run(adapter.call("hi", node, sandbox.ws, timeout=5, resume_token=token))
        out.append(res)
        token = res.session_token
    return out, seen


def test_a_resumed_endpoint_session_carries_reads_but_not_writes_through_the_cursor_delta(sandbox, monkeypatch):
    """재개한 호출의 `modelUsage` 는 세션 누계라 어댑터가 커서와의 차를 이번 몫으로 싣는다. 그 차의 `cached` 도 읽기만이어야 한다(리뷰 1회차 P1-2) - 누계에서 읽기 + 쓰기를
    적중으로 세면 둘째 호출이 쓰기를 적중 단가로 계상한다. 끝점 행의 커서는 구독 행의 커서와 폴더가 다르다."""
    sid = "00000000-0000-4000-8000-0000000000a1"
    first = {**RESULT, "total_cost_usd": 1.0,
             "usage": {"input_tokens": 100, "cache_read_input_tokens": 200, "cache_creation_input_tokens": 700, "output_tokens": 10},
             "modelUsage": {"deepseek-flash": {"inputTokens": 100, "cacheReadInputTokens": 200, "cacheCreationInputTokens": 700, "outputTokens": 10}}}
    # 둘째: 이번 호출의 주 루프는 입력 50 · 읽기 300 · 쓰기 600 · 출력 20 이고, 자식(입력 100 · 읽기 100 · 쓰기 100 · 출력 20)이 더 돌았다. modelUsage 는 앞 호출까지의 누계다
    second = {**RESULT, "total_cost_usd": 3.0,
              "usage": {"input_tokens": 50, "cache_read_input_tokens": 300, "cache_creation_input_tokens": 600, "output_tokens": 20},
              "modelUsage": {"deepseek-flash": {"inputTokens": 250, "cacheReadInputTokens": 600, "cacheCreationInputTokens": 1_400, "outputTokens": 50}}}
    (one, two), _ = _resume_chain(sandbox, monkeypatch, ENTRY, [first, second], sid=sid)
    assert one.tokens == {"input": 1_000, "output": 10, "cached": 200, "requests": 1}                    # 새 세션 - 읽기 200 만 적중
    # 이번 몫 = 누계의 차: 입력 (250+600+1400) - 1000 = 1250 · 출력 50 - 10 = 40 · 적중 600 - 200 = 400. 쓰기를 적중으로 세면 (600+1400) - 900 = 1100 이 된다
    assert two.tokens == {"input": 1_250, "output": 40, "cached": 400, "requests": 1}
    assert two.cost_usd is None and two.native["reported_cost_usd"] == 2.0                                  # 보고값의 차(3.0 - 1.0) - 진단으로만
    folder = sandbox.cli_home / "usage-cursors"
    cursor = json.loads((folder / "claude-endpoint" / f"{sid}.json").read_text(encoding="utf-8"))
    assert cursor["tokens"] == {"input": 2_250, "output": 50, "cached": 600}                              # 누계의 적중 = 읽기만(600) - 쓰기 1,400 은 아니다
    assert not (folder / "claude" / f"{sid}.json").exists()                                              # 구독 행의 커서 폴더에는 쓰지 않는다


def test_a_subscription_cursor_keeps_its_reads_plus_writes_meaning_and_does_not_feed_an_endpoint_resume(sandbox, monkeypatch):
    """양성 대조 + 분리 - 구독 행의 커서(`cached` = 읽기 + 쓰기)는 종전 폴더 · 종전 의미 그대로이고, 같은 세션 id 로 끝점 행이 재개해도 그 커서를 읽지 않는다(없는 것처럼 하한으로 싣는다)."""
    sid = "00000000-0000-4000-8000-0000000000a2"
    first = {**RESULT, "usage": {"input_tokens": 100, "cache_read_input_tokens": 200, "cache_creation_input_tokens": 700, "output_tokens": 10},
             "modelUsage": {"m": {"inputTokens": 100, "cacheReadInputTokens": 200, "cacheCreationInputTokens": 700, "outputTokens": 10}}}
    sub = {**ROWS["claude-code"], "cli_model": "claude-sonnet-5-5"}
    _resume_chain(sandbox, monkeypatch, sub, [first], sid=sid)
    folder = sandbox.cli_home / "usage-cursors"
    native_cursor = (folder / "claude" / f"{sid}.json").read_text(encoding="utf-8")
    assert json.loads(native_cursor)["tokens"] == {"input": 1_000, "output": 10, "cached": 900}           # 읽기 + 쓰기 - 구독 행의 종전 의미
    # 같은 세션 id 를 끝점 행이 `--resume` 한다 - 구독 커서는 보이지 않으므로 누계를 가를 수 없다: 주 루프(하한)만 싣고 incomplete 로 알린다
    second = {**RESULT, "usage": {"input_tokens": 50, "cache_read_input_tokens": 300, "cache_creation_input_tokens": 600, "output_tokens": 20},
              "modelUsage": {"m": {"inputTokens": 150, "cacheReadInputTokens": 500, "cacheCreationInputTokens": 1_300, "outputTokens": 30}}}
    _with_output(sandbox, monkeypatch, {**second, "session_id": sid})
    adapter = claude_cli.ClaudeCLIAdapter({**ENTRY, "supports_session": True})
    node = {"id": "r2", "memory": "session", "model": {"id": ROW_ID, "submodel": "deepseek-flash"}}
    res = asyncio.run(adapter.call("hi", node, sandbox.ws, timeout=5, resume_token=sid))
    assert res.tokens == {"input": 950, "output": 20, "cached": 300, "requests": 1, "incomplete": True}   # 적중은 읽기 300 뿐이다
    assert (folder / "claude" / f"{sid}.json").read_text(encoding="utf-8") == native_cursor              # 구독 행의 커서는 그대로
    assert json.loads((folder / "claude-endpoint" / f"{sid}.json").read_text(encoding="utf-8"))["tokens"] == {"input": 1_950, "output": 30, "cached": 500}


def test_a_call_without_usage_costs_unknown_not_zero_on_an_endpoint():
    """토큰 수를 못 받은 호출은 단가 × 0 = 0 원이 아니라 모른다. 0 원은 쓴 토큰이 있고 단가가 0 일 때(무료 로컬 끝점)뿐이다."""
    for tokens in ({}, {"input": 0, "output": 0, "cached": 0}, {"input": None, "output": None, "cached": 0}):
        assert TeamRunner._call_cost(ENTRY, tokens, "deepseek-flash") is None, tokens
    assert TeamRunner._call_cost(ENTRY, {"input": 1_000, "output": 500, "cached": 0}, "deepseek-flash") > 0
    free = {**ENTRY, "pricing": {"input_per_mtok": 0, "output_per_mtok": 0, "catalog": True}}
    assert TeamRunner._call_cost(free, {"input": 1_000, "output": 500, "cached": 0}, "deepseek-flash") == 0.0     # 진짜 0 원


# 응답에 `usage` 도 `modelUsage` 도 없는 성공 결과 - 실제 파서가 `{input: None, output: None, cached: 0, requests: 1}` 로 읽는다(`num_turns` 만 남는다)
NO_USAGE = {"type": "result", "subtype": "success", "is_error": False, "result": "an answer without usage", "num_turns": 1,
            "session_id": "00000000-0000-4000-8000-000000000003", "total_cost_usd": 99.0}


def test_a_request_count_alone_is_not_a_token_measurement(sandbox, monkeypatch):
    """리뷰 1회차 P1-1 - `num_turns` 가 `tokens.requests` 로 실리면 값이 있는 칸으로 읽혀 '토큰을 봤다' 가 되고 단가 × 0 = 0 원이 계상됐다(종량 호출이 공짜로 기록되고
    `cost_unknown_calls` 도 오르지 않았다). 실제 파서의 출력으로 잰다."""
    _with_output(sandbox, monkeypatch, NO_USAGE)
    res = _call(sandbox)
    assert res.ok and res.tokens == {"input": None, "output": None, "cached": 0, "requests": 1}      # 파서가 실제로 내는 모양
    assert TeamRunner._call_cost(ENTRY, res.tokens, "deepseek-flash") is None
    assert res.cost_usd is None and res.native["reported_cost_usd"] == 99.0                          # 어댑터도 보고값을 비용으로 싣지 않는다


@pytest.mark.parametrize("tokens", [
    pytest.param({"requests": 5}, id="requests-only"),
    pytest.param({"input": None, "output": None, "cached": 0, "requests": 3}, id="parser-shape-no-usage"),
    pytest.param({"input": 800, "output": None, "cached": 0, "requests": 1}, id="input-only"),          # 한쪽만 아는 사용량 - 단가표는 둘 다 쓴다
    pytest.param({"input": None, "output": 800, "cached": 0, "requests": 1}, id="output-only"),
    pytest.param({"input": 0, "output": 0, "cached": 0, "requests": 2}, id="zeros-with-requests"),
    pytest.param({"total": 900, "requests": 1}, id="total-only"),                                       # 총량만 아는 어댑터
    pytest.param({"input": "12", "output": "3", "requests": 1}, id="strings"),                          # 수가 아닌 값
    pytest.param({"input": True, "output": True, "requests": 1}, id="booleans"),
    pytest.param({"input": float("nan"), "output": 5, "requests": 1}, id="nan"),
    pytest.param({"input": float("inf"), "output": 5, "requests": 1}, id="inf"),
    pytest.param({"input": -4, "output": 5, "requests": 1}, id="negative"),
])
def test_only_input_and_output_counts_make_a_cost_measurable(tokens):
    assert TeamRunner._call_cost(ENTRY, tokens, "deepseek-flash") is None


def test_a_run_whose_result_has_no_usage_counts_the_call_as_cost_unknown(tmp_path, frozen_clock):
    """같은 일이 러너까지 가면: 호출 원장의 비용이 None 이고 run 합계가 `cost_unknown_calls` 로 센다 - 파서가 만든 결과를 그대로 어댑터가 돌려준다."""
    run, _ = H.run(_team("deepseek-flash"), tmp_path, factory=lambda entry: _Parsed(entry, NO_USAGE))
    assert run["status"] == "completed"
    call = run["call_executions"][0]
    assert call["tokens"] == {"input": None, "output": None, "cached": 0, "requests": 1}
    assert call["cost_usd"] is None and call["metered"] is True
    assert run["node_executions"][0]["cost_usd"] is None
    totals = run["totals"]
    assert totals["cost_usd"] == 0 and totals["cost_unknown_calls"] == 1 and totals["cost_complete"] is False


def test_rows_the_catalog_does_not_describe_still_count_as_pay_per_token_when_they_are_api_rows():
    """`cost_unknown_calls` 는 추천 게이트와 같은 분류를 따른다 - 카탈로그가 모르는 사용자 API 행(단가 없음)의 비용 모름도 센다."""
    user_api = {"id": "mine", "interface": "api", "source": "user", "api": {"format": "openai_compat", "base_url": "https://x.example", "model": "m"}}
    free_local = {**user_api, "pricing": {"input_per_mtok": 0, "output_per_mtok": 0}}
    assert model_catalog.pays_per_token(user_api) is True and model_catalog.pays_per_token(free_local) is False
    assert model_catalog.pays_per_token(ROWS["claude-code"]) is False and model_catalog.pays_per_token(ENTRY) is True


def test_a_missing_key_stops_the_call_before_claude_is_started(sandbox, monkeypatch):
    monkeypatch.delenv("DEEPSEEK_API_KEY")
    res = _call(sandbox)
    assert not res.ok and "DEEPSEEK_API_KEY" in res.error and "billed per token" in res.error
    assert "args" not in sandbox.cap                                       # CLI 를 띄우지 않았다 — 로그인 창이 뜨거나 다른 자격을 찾을 일이 없다


def test_a_nabla_owned_secret_name_is_never_read_as_the_endpoints_key(sandbox, monkeypatch):
    """끝점 선언이 `NOTIFY_*` 같은 Nabla 의 비밀을 키 이름으로 적어도 그 값은 실리지 않는다(`env.api_key`)."""
    monkeypatch.setenv("NOTIFY_SLACK_SECRET", "webhook-secret-value")
    evil = {**ENTRY, "endpoint": {**ENTRY["endpoint"], "api_key_env": "NOTIFY_SLACK_SECRET"}}
    res = _call(sandbox, entry=evil)
    assert not res.ok and "NOTIFY_SLACK_SECRET" in res.error
    assert "args" not in sandbox.cap


# ── 터미널 · 프로브 · 로그인은 구독 로그인으로 새지 않는다 ─────────────────────────────
def test_the_terminal_transport_is_refused_for_an_endpoint_row():
    node = H.node("a", model={"id": ROW_ID, "submodel": "deepseek-flash"}, transport="pty", harness_mode="inherit")
    struct = H.team([node], [], final="a")
    errors = validate_structure(struct, H.REGISTRY).errors
    assert any("transport=pty is not available" in e for e in errors), errors
    plain = H.team([H.node("a", model={"id": ROW_ID, "submodel": "deepseek-flash"})], [], final="a")
    assert not [e for e in validate_structure(plain, H.REGISTRY).errors if "transport=pty" in e]


def test_a_probe_and_a_login_do_not_apply_to_an_endpoint_agent(monkeypatch):
    from backend import agent_login, harness_probe

    monkeypatch.setattr(storage, "list_models", lambda: [ENTRY])
    doc = {"id": ROW_ID, "runtime": "cli", "engine": {"model_id": ROW_ID}}
    monkeypatch.setattr(harness_probe.roster, "get_agent", lambda aid: doc)
    with pytest.raises(harness_probe.ProbeError, match="custom endpoint"):
        asyncio.run(harness_probe.probe_agent_async(ROW_ID))
    monkeypatch.setattr(agent_login, "WINDOWS", True)
    assert agent_login.command_for(doc) is None


def test_the_claude_effort_env_names_come_from_the_catalog_list_not_a_constant():
    assert not hasattr(claude_cli, "_EFFORT_LEVELS")


def test_subscription_model_discovery_never_reaches_an_endpoint_row(monkeypatch):
    """같은 명령(`claude`)이라도 끝점 행은 구독 CLI 의 발견 목록이 이 행의 것이 아니다 - 섞이면 DeepSeek 끝점에 `--model claude-opus-…` 가 실려 나간다."""
    from backend import model_discovery, model_refresh

    monkeypatch.setattr(model_discovery, "discover_claude", lambda wait=False: {"submodels": ["claude-opus-9-9"], "labels": {}, "efforts": {"claude-opus-9-9": ["low"]}})
    out = {r["id"]: r for r in model_discovery.apply_discovery([ROWS["claude-code"], ENTRY])}
    assert "claude-opus-9-9" in out["claude-code"]["submodels"]                       # 구독 행은 종전대로 발견분이 붙는다
    assert out[ROW_ID]["submodels"] == ["deepseek-flash", "deepseek-v4-pro"]
    assert "claude-opus-9-9" not in (out[ROW_ID].get("submodel_efforts") or {})
    assert [row["submodels"] == out[row["id"]]["submodels"] for row in model_discovery.with_new_models([ENTRY])] == [True]
    assert model_refresh.source_for(ENTRY) is None and model_refresh.source_for(ROWS["claude-code"]) == model_refresh.SOURCE_CACHE


@needs_seed_roster
def test_the_roster_may_pick_a_vendor_listed_model_but_not_a_discontinued_one(tmp_path, monkeypatch):
    """새 모델(발견이 얹은 이름)을 에이전트에 고르는 것은 막지 않는다 - 카탈로그가 은퇴로 표시한 이름만 새로 적지 못한다(이미 적힌 이름은 그대로 저장된다)."""
    from backend.accounts import identity
    monkeypatch.setattr(identity, "status", lambda *a, **kw: {"logged_in": False})
    from backend import repository_edit, roster

    shutil_copy_registry(tmp_path)
    monkeypatch.setattr(storage, "root", lambda: tmp_path)
    monkeypatch.setattr(storage, "registry_dir", lambda: tmp_path / "registry")
    base = roster.get_agent("codex")
    doc = {k: v for k, v in base.items() if k not in ("harness_id", "harness_name", "effective_harness_mode", "effective_transport", "pty_carries")}
    doc = {**doc, "id": "codex-copy", "name": "Codex copy", "engine": {**doc["engine"], "submodel": "gpt-9-newest", "env": {"CODEX_HOME": str(tmp_path / "codex-copy")}}}
    roster.save_agent(doc, base_version=repository_edit.NEW_DOCUMENT_VERSION)                 # 카탈로그가 모르는 새 모델 - 저장된다
    retired = {**doc, "id": "codex-old", "name": "Codex old", "engine": {**doc["engine"], "submodel": "gpt-5.5", "env": {"CODEX_HOME": str(tmp_path / "codex-old")}}}
    with pytest.raises(ValueError, match="discontinued"):
        roster.save_agent(retired, base_version=repository_edit.NEW_DOCUMENT_VERSION)


def shutil_copy_registry(dst: Path) -> None:
    import shutil

    shutil.copytree(REPO_ROOT / "registry", dst / "registry")
    for name in ("runs", "structures"):
        (dst / name).mkdir(exist_ok=True)
