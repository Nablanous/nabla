"""모델 카탈로그(`registry/model-catalog.json`, `backend/model_catalog.py`) — 파일 · 검증 · 투영 · 판정.

카탈로그가 모델 목록 · 강도 · 단가 · 은퇴 표지의 단일 정본이다. 이 파일은 (1) 출하 카탈로그가 스스로 일관한가, (2) 검증기가 깨진 선언을
거절하는가, (3) 투영이 `models.json` 행을 기존 모양으로 채우되 사용자가 고정한 칸을 지우지 않는가, (4) 종량 · 비용 신뢰 판정이 한 곳에서
나오는가를 잠근다. 네트워크 · 서브프로세스 · 실머신 상태 0 — 어댑터의 권한 선언을 읽는 것만 코드 사실이다.
"""
from __future__ import annotations

import copy
import json
from datetime import date, datetime, timedelta, timezone

import pytest

from backend import model_catalog as mc
from backend import agent_profiles, assignment, availability, harness_acp, model_discovery, model_tasks, pricing, single, spend_gate, storage

from _models import load_models
from _paths import REPO_ROOT

CATALOG_PATH = REPO_ROOT / "registry" / mc.FILE_NAME
DOC = json.loads(CATALOG_PATH.read_text(encoding="utf-8"))
RAW_ROWS = json.loads((REPO_ROOT / "registry" / "models.json").read_text(encoding="utf-8"))
CAT = mc.load(use_user=False)
ROWS = {r["id"]: r for r in load_models()}
#: 카탈로그가 채우므로 원본 `models.json` 행에 있으면 안 되는 칸 — 두 곳에 두면 갈라진다
CATALOG_OWNED = ("submodels", "submodel_labels", "submodel_ids", "submodel_efforts", "pricing", "retire_after", "superseded_by",
                 "billing_notes", "effort_aliases", "effort_vendor_default")


# ── 출하 카탈로그 ──────────────────────────────────────────────────────────
def test_the_shipped_catalog_is_valid():
    assert mc.validate(DOC) == []
    assert CAT.problems == [] and not CAT.empty


def test_models_json_rows_hold_no_model_lists_the_catalog_owns():
    """단일 정본 — 카탈로그가 아는 내장 행에 모델 목록 · 강도 · 단가 · 은퇴 표지가 또 있으면 두 곳이 갈라진다.
    (사용자 행 · 사용자가 고정한 목록은 행이 이긴다 — 그래서 내장 행에서만 잰다.)"""
    linked = {rid for h in DOC["harnesses"].values() for rid in h["rows"]}
    offenders = {r["id"]: [k for k in CATALOG_OWNED if k in r]
                 for r in RAW_ROWS if r["id"] in linked and r.get("source") != "user"}
    assert {k: v for k, v in offenders.items() if v} == {}


def test_every_catalog_row_is_a_real_row_or_a_registered_endpoint():
    ids = {r["id"] for r in RAW_ROWS}
    for hid, h in DOC["harnesses"].items():
        for rid, eid in h["rows"].items():
            custom = DOC["endpoints"][eid]["protocol"] != "native" and h.get("custom_endpoints")
            assert rid in ids or custom, f"{hid}: row '{rid}' is neither in models.json nor a custom-endpoint row"
    # 합성 행은 템플릿 행에서 나온다 — 템플릿이 실제 행이어야 한다
    for hid, h in DOC["harnesses"].items():
        if h.get("custom_endpoints"):
            assert h["template"] in ids


def test_every_combo_carries_what_the_catalog_promises():
    for c in CAT.combos:
        r = CAT.resolve(c)
        assert r["status"] in mc.STATUSES and isinstance(r["sources"], list)
        assert r["efforts"] is None or isinstance(r["efforts"], list)               # None = unknown, [] = takes no effort
        price = r["price"]                                                          # 모름 · 단가 셋(+ 구간 · 단계 · 근거) · 단가 대신 까닭을 적은 표지
        assert price is None or {"input", "cached_input", "output"} <= set(price) or price["status"] in mc.PRICE_STATUSES, r["id"]
        assert isinstance(r["metered"], bool) or "metered" in CAT.endpoints[r["endpoint"]].get("unverified", [])
        assert r["auth_type"] in mc.AUTH_TYPES
        assert r["verified"] is None or isinstance(r["verified"], str)
        assert isinstance(r["unverified"], list) and set(r["unverified"]) <= set(mc.UNVERIFIED_FIELDS)
        # 행이 하나도 없는 하네스(cursor — 로스터로만 들어온다)의 조합만 어느 models.json 행에도 안 보인다
        assert r["rows"] or not DOC["harnesses"][r["harness"]]["rows"], r["id"]


def test_subscriptions_are_not_for_unattended_automation_and_metered_endpoints_name_a_key_variable():
    for eid, e in CAT.endpoints.items():
        if e["auth_type"] == "subscription":
            assert e["unattended_ok"] is False and e["metered"] is False, eid
            assert e["api_key_env"] is None, eid
        if e["metered"] is True:
            # Nabla 가 스스로 띄우는 하네스의 끝점은 키 이름을 여기 적지 않는다 - 그 이름은 코드의 표(`harness_acp`)에만 있고, 파일을 고쳐 다른 키를 부르게 할 수 없다(D880)
            own = [harness_acp.get(h) for h, row in DOC["harnesses"].items() if eid in row["endpoints"]] if e["protocol"] == "native" else []
            key_env = own[0].key if len(own) == 1 and own[0] is not None and e["api_key_env"] is None else e["api_key_env"]
            assert e["auth_type"] == "api_key" and mc.env_name_problem(key_env) is None, eid


def test_retired_models_are_marked_not_offered_and_unknown_stays_unknown():
    for rid, row in ROWS.items():
        if "catalog" not in row:
            continue
        retired = set(row.get("retire_after") or {})
        assert not retired & set(row["submodels"]), rid
        resolved = {c["model"]: c for c in CAT.row_combos(rid)}          # 화면용 보기는 종량이 아닌 행의 단가를 빼므로 해석본에서 읽는다
        for name, facts in row["catalog"]["combos"].items():
            if facts["efforts"] is None:
                # 모르는 강도는 모델별 칸으로 새지 않는다 — 행의 기본 목록이 대신 읽힌다
                assert name not in (row.get("submodel_efforts") or {}), (rid, name)
            price = resolved[name]["price"]
            if price is None or price.get("input") is None or price.get("output") is None:     # 단가 대신 표지(`status`)를 적은 조합도 여기다
                assert model_tasks.registry_price(row, name) is None, (rid, name)
                assert pricing.cost_usd(row, {"input": 10, "output": 10}, submodel=name) is None, (rid, name)


# ── 2026-10-20 조사가 정한 것 ───────────────────────────────────────────────
def test_the_2026_10_20_report_corrections_are_in_the_catalog():
    cc, ca = ROWS["claude-code"], ROWS["claude-api"]
    # Haiku 4.5 는 effort 미지원(공식 model-config: "Models not listed here do not support effort")
    assert cc["submodel_efforts"]["claude-haiku-4-5"] == [] == ca["submodel_efforts"]["claude-haiku-4-5"]
    assert cc["catalog"]["combos"]["claude-haiku-4-5"]["status"] == "deprecated"          # 잠정 은퇴일(2026-10-15)이 지났다
    # Codex: 공식 목록 · 라이브 모델 캐시 모두 low 부터 시작하며 none 을 지원하지 않는다.
    # gpt-5.6-terra 는 2026-12-31 확인에서 Codex 가 거절해 retired(retires_on 2026-12-23)로 옮겼다
    codex = ROWS["codex"]["submodel_efforts"]
    assert codex["gpt-6.1-sol"] == ["low", "medium", "high", "xhigh", "max", "ultra"]
    assert all("none" not in levels for levels in codex.values())
    assert ROWS["codex"]["catalog"]["combos"]["gpt-5.6-terra"]["status"] == "retired"
    assert ROWS["codex"]["catalog"]["combos"]["gpt-5.6-terra"]["retires_on"] == "2026-12-23"
    # opencode: space-bunny-free 는 공식 무료 목록에서 내려갔고 다섯 개가 올라왔다. 그 다섯도 2026-12-13 에는 목록에서 내려가 있었다 -
    # 이번에는 지우지 않고 retired 로 옮겼다(이름을 계속 안다 - `test_the_2026_12_13_refresh_is_in_the_catalog`)
    oc = ROWS["opencode-acp"]["submodels"]
    assert "opencode/space-bunny-free" not in oc
    assert {"opencode/minimax-m3.1-flash-free", "opencode/ll-alpha-free", "opencode/exo-free", "opencode/mimo-v2.5-free",
            "opencode/jev-1.13-free"} <= set(ROWS["opencode-acp"]["retire_after"])
    # Antigravity: 2026-11-02 제거 예고 셋은 날짜가 부호화돼 있다. 그날이 지나 2026-12-13 에 retired 로 옮겼다(날짜는 그대로)
    agy = ROWS["antigravity"]["catalog"]["combos"]
    for name in ("Claude Sonnet 4.6 (Thinking)", "Claude Opus 4.6 (Thinking)", "GPT-OSS 120B (Medium)"):
        assert agy[name]["status"] == "retired" and agy[name]["retires_on"] == "2026-11-02", name
    # DeepSeek: 옛 이름은 새 이름의 별칭이다 — 별칭의 단가는 새 이름과 같다
    ds = ROWS["deepseek-api"]
    assert ds["superseded_by"] == {"deepseek-v4-flash": "deepseek-flash"}
    assert (model_tasks.registry_price(ds, "deepseek-v4-flash") == model_tasks.registry_price(ds, "deepseek-flash"))


def test_every_discontinued_model_is_a_retire_after_entry_not_a_listed_one():
    gone = {"codex": {"gpt-5.6-sol", "gpt-5.6-terra", "gpt-5.5", "gpt-5.4", "gpt-5.4-mini", "gpt-5.3-codex-spark"},
            "deepseek-api": {"deepseek-chat", "deepseek-reasoner"}, "sakana-api": {"fugu-ultra-20260615"}}
    for rid, names in gone.items():
        assert names == set(ROWS[rid]["retire_after"]), rid
        assert not names & set(ROWS[rid]["submodels"]), rid


# ── 2026-12-13 갱신이 정한 것(Claude 의 현행 넷은 2026-12-22) ───────────────
# 서브모델 -> (표시 이름, 강도, 그 모델의 기본 강도) - 벤더 모델 캐시의 순서 그대로(전 모델 low 부터 시작, none 미지원)
CODEX_2026_12_13 = {
    "gpt-6.3-astra": ("GPT-6.3 Astra", ["low", "medium", "high", "xhigh", "max", "ultra", "persistent"], "medium"),
    "gpt-6.2-sol": ("GPT-6.2 Sol", ["low", "medium", "high", "xhigh", "max", "ultra"], "low"),
    "gpt-6.2-astra": ("GPT-6.2 Astra", ["low", "medium", "high", "xhigh", "max", "ultra"], "low"),
    "gpt-6.1-terra": ("GPT-6.1 Terra", ["low", "medium", "high", "xhigh", "max", "ultra"], "low"),
    "gpt-6.1-sol": ("GPT-6.1 Sol", ["low", "medium", "high", "xhigh", "max", "ultra"], "low"),
    "gpt-6-astra": ("GPT-6 Astra", ["low", "medium", "high", "xhigh", "max", "ultra"], "medium"),
    "gpt-6-sol": ("GPT-6 Sol", ["low", "medium", "high", "xhigh", "max", "ultra"], "medium"),
    "gpt-6-luna": ("GPT-6 Luna", ["low", "medium", "high", "xhigh", "max"], "medium"),
}
#: `opencode models --refresh` 가 2026-12-13 에 낸 열하나 가운데 남은 아홉 - 표시 이름은 OpenCode 가 내는 그대로(둘은 2026-12-27 에 바뀌었다)
OPENCODE_2026_12_13 = {
    "opencode/big-pickle": "Big Pickle", "opencode/deepseek-v4.1-flash-free": "DeepSeek V4.1 Flash 1214 Free",
    "opencode/flint-v1.1-free": "Flint 1.1 Free", "opencode/hy4-flash-free": "Hy4.1 flash Free",
    "opencode/iceman-free": "Iceman Free", "opencode/mimo-v2.6-flash-free": "MiMo-V2.6-Flash Free",
    "opencode/muse-ember-1.1-free": "Muse Ember 1.1 Free", "opencode/nemotron-3.5-lightning-free": "Nemotron 3.5 Lightning Free",
    "opencode/nemotron-3.5-super-vl-free": "Nemotron 3.5 Super VL Free",
}
OPENCODE_DELISTED = ("opencode/beam-free", "opencode/glm-5.3-flash-free", "opencode/longcat-2.5-preview-free",
                     "opencode/nemotron-3-ultra-free", "opencode/minimax-m3.1-flash-free", "opencode/ll-alpha-free",
                     "opencode/exo-free", "opencode/mimo-v2.5-free", "opencode/jev-1.13-free")


def test_the_2026_12_13_refresh_is_in_the_catalog():
    """참조 플랫폼의 모델 정의 · 벤더 CLI 의 목록 · 공식 문서를 2026-12-13 에 대조한 결과다 - 근거가 바뀌면 이 표를 같이 고친다.
    Claude 의 Opus · Sonnet 은 2026-12-22 에 다시 대조했다(5.6 출시)."""
    # 강도 어휘: Codex 의 Persistent mode 가 ultra 다음 단계로 들어왔고 받는 모델은 하나다
    assert CAT.efforts[-2:] == ["ultra", "persistent"]
    assert [(c["harness"], c["model"]) for c in DOC["combos"] if "persistent" in (c.get("efforts") or [])] == [("codex", "gpt-6.3-astra")]
    # Codex: 벤더 목록의 순서 · 이름 · 강도 · 모델별 기본 강도. 5.6 계열 중 luna 만 남고 sol · terra 는 2026-12-31 확인 뒤 retired 로 옮겼다
    codex = ROWS["codex"]
    assert codex["submodels"] == [*CODEX_2026_12_13, "gpt-5.6-luna"]
    for name, (label, efforts, default) in CODEX_2026_12_13.items():
        facts = codex["catalog"]["combos"][name]
        assert (codex["submodel_labels"][name], codex["submodel_efforts"][name], facts["effort_default"]) == (label, efforts, default), name
        assert facts["status"] == "active" and "efforts" not in facts["unverified"], name
    for old in ("gpt-5.6-sol", "gpt-5.6-terra"):
        # Codex 가 새 실행에서 두 이름을 거절한다(2026-12-31 확인) - 목록에서 빼고 끝난 날(2026-12-23)로 시작 전에 멈춘다
        facts = codex["catalog"]["combos"][old]
        assert (facts["status"], facts["retires_on"], facts["efforts"], facts["verified"]) == ("retired", "2026-12-23", None, "2026-12-31")
        assert "https://developers.openai.com/codex/changelog" in facts["sources"]
        assert facts["superseded_by"] is None and old not in codex["superseded_by"]
        assert old not in codex["submodels"] and codex["retire_after"][old] == "2026-12-23"
        team = {"graph": {"nodes": [{"id": "n", "model": {"id": "codex", "submodel": old}}]}}
        said = availability.unavailable_models_in(team, [{**codex, "available": True}], today=date(2026, 12, 31))
        assert len(said) == 1 and f"model retired ({old}, 2026-12-23 " in said[0] and said[0].endswith("Choose another model")
        # OpenAI API 키 행은 은퇴 공지가 없어 그대로 둔다
        api_facts = ROWS["openai-api"]["catalog"]["combos"][old]
        assert api_facts["status"] == "active" and old in ROWS["openai-api"]["submodels"]
        assert old not in (ROWS["openai-api"].get("retire_after") or {})
    assert codex["superseded_by"] == {"gpt-6-sol": "gpt-6.2-sol", "gpt-5.6-luna": "gpt-6-luna"}
    # Claude: 현행 넷이 앞에 서고 Fable 5.2 는 앞 세대와 같은 과금 표지를 단다. 제한 공개 모델은 정적 목록에 없다(발견이 얹는다)
    claude = ROWS["claude-code"]
    assert claude["submodels"][:6] == ["claude-opus-5-6", "claude-sonnet-5-6", "claude-fable-5-2", "claude-haiku-5-5",
                                       "claude-opus-5-5", "claude-sonnet-5-5"]
    assert [claude["submodel_labels"][n] for n in claude["submodels"][:4]] == [
        "Claude Opus 5.6", "Claude Sonnet 5.6", "Claude Fable 5.2", "Claude Haiku 5.5"]
    for name in ("claude-opus-5-6", "claude-sonnet-5-6"):
        facts = claude["catalog"]["combos"][name]
        assert claude["submodel_efforts"][name] == ["low", "medium", "high", "xhigh", "max"], name
        assert (facts["effort_default"], facts["context"], facts["status"]) == ("medium", 1_000_000, "active"), name
        assert name not in claude["billing_notes"], name
        family = name.removesuffix("-5-6")                                     # 앞 세대 둘은 목록에 남아 계속 돌고, 후속을 가리킨다
        assert {claude["superseded_by"][f"{family}-{old}"] for old in ("5-5", "5")} == {name}
    fable = claude["catalog"]["combos"]["claude-fable-5-2"]
    assert claude["submodel_efforts"]["claude-fable-5-2"] == ["low", "medium", "high", "xhigh", "max"]
    assert (fable["effort_default"], fable["context"], fable["status"]) == ("medium", 1_000_000, "active")
    # 과금 표지는 구독 로그인이어도 그 서브모델을 종량으로 다루게 한다(비용 문) - 표지 없는 기본 모델은 구독 그대로다
    login = {"vendor": "claude", "auth_method": "claude.ai", "logged_in": True, "plan": "max"}
    assert claude["billing_notes"]["claude-fable-5-2"]
    assert spend_gate.billing_class({"model": "claude-fable-5-2"}, claude, identity=login) == {"class": "metered", "basis": "billing_note"}
    assert spend_gate.billing_class({"model": "claude-opus-5-6"}, claude, identity=login) == {"class": "subscription", "basis": "official_status"}
    assert claude["superseded_by"]["claude-fable-5-1"] == claude["superseded_by"]["claude-fable-5"] == "claude-fable-5-2"
    assert not [n for n in claude["submodels"] if "mythos" in n]
    # Grok: 이름 넷과 벤더 캐시의 기본 강도 표지(넷 다 high). Composer 2.5 는 2026-12-26 에 붙었고 문서가 강도를 말하지 않는다
    grok = ROWS["grok-cli"]
    assert grok["submodel_labels"] == {"grok-4.7": "Grok 4.7", "grok-4.7-build-fast": "Grok 4.7 Fast", "grok-4.6": "Grok 4.6",
                                       "grok-4.5": "Grok 4.5", "composer-2.5": "Composer 2.5"}
    assert {n: grok["catalog"]["combos"][n]["effort_default"] for n in grok["submodels"]} == {
        **dict.fromkeys(grok["submodels"], "high"), "composer-2.5": None}
    assert grok["submodel_efforts"]["grok-4.7"][-1] == "xhigh" and grok["submodel_efforts"]["grok-4.5"][-1] == "high"
    # Antigravity: 계정이 내는 계열이 앞에 서고, 제거된 셋은 목록 밖에서 날짜와 함께 남는다
    agy = ROWS["antigravity"]
    families = list(dict.fromkeys(n.rsplit(" (", 1)[0] for n in agy["submodels"]))
    assert families == ["Gemini 4 Neon", "Gemini 4 Carbon", "Gemini Helium", "Gemini 4 Hydrogen", "Orchestrator", "Claude Opus 5.5", "Claude Sonnet 5.5",
                        "Gemini 4 Argon", "Gemini 3.8 Flash", "Gemini 3.7 Flash", "Gemini 3.6 Flash", "Gemini 3.1 Pro"]
    assert agy["retire_after"] == dict.fromkeys(
        ("Claude Sonnet 4.6 (Thinking)", "Claude Opus 4.6 (Thinking)", "GPT-OSS 120B (Medium)"), "2026-11-02")
    # OpenCode: 지금 내는 아홉이 목록이고, 내려간 열하나는 지우지 않았다(둘은 2026-12-27 에 옮겼다)
    oc = ROWS["opencode-acp"]
    assert oc["submodels"] == ["agent-default", *OPENCODE_2026_12_13]
    assert {n: oc["submodel_labels"][n] for n in OPENCODE_2026_12_13} == OPENCODE_2026_12_13
    assert oc["retire_after"] == {**dict.fromkeys(OPENCODE_DELISTED, "2026-12-13"),
                                  "opencode/subq-savant-1.4-free": "2026-12-23", "opencode/tidepool-alpha-free": "2026-12-18"}
    assert ROWS["opencode"]["submodels"] == ["agent-default"]                  # argv 행은 모델을 싣지 않는다 - 그대로다


# ── 2026-10-28 단가 조사가 정한 것 ───────────────────────────────────────────
UTC = timezone.utc
CURSOR_DOCS = "https://cursor.com/docs/models"


def _api_price(endpoint, model, doc=None):
    return _combo(doc or DOC, "nabla-api", endpoint, model)["price"]


def _triple(price):
    return price["input"], price["cached_input"], price["output"]


def test_the_2026_10_28_price_research_is_in_the_catalog():
    assert DOC["updated"] >= "2026-10-28"
    # 비어 있던 xAI 줄(함께 채운 grok-build-0.1 은 2026-11-19 에 끝났다)
    assert _triple(_api_price("xai-api", "grok-4.3")) == (1.25, 0.2, 2.5)
    # 기본 단가는 이전 기록에도 쓴다. 3.7과 3.5는 Developer API 표에 캐시 단가가 따로 없다.
    cached = {m: _api_price("gemini-api", m)["cached_input"] for m in (
        "gemini-3.8-flash", "gemini-3.6-flash", "gemini-3.5-flash-lite", "gemini-3.1-pro-preview", "gemini-3.1-flash-lite", "gemini-3.7-flash",
        "gemini-3.5-flash")}
    assert cached == {"gemini-3.8-flash": 0.075, "gemini-3.6-flash": 0.075, "gemini-3.5-flash-lite": 0.03, "gemini-3.1-pro-preview": 0.2,
                      "gemini-3.1-flash-lite": 0.025, "gemini-3.7-flash": 0.075, "gemini-3.5-flash": 0.15}
    price = _api_price("gemini-api", "gemini-3.5-flash")
    assert price["sources"] == [CURSOR_DOCS] and price["note"].startswith("Secondary source")
    for model in ("gemini-3.7-flash", "gemini-3.5-flash"):
        assert "price" in _combo(DOC, "nabla-api", "gemini-api", model)["unverified"], model
    for model in ("gemini-3.8-flash", "gemini-3.6-flash", "gemini-3.5-flash-lite", "gemini-3.1-pro-preview", "gemini-3.1-flash-lite"):
        assert _api_price("gemini-api", model)["sources"] == ["https://ai.google.dev/gemini-api/docs/pricing"], model
        assert "price" not in (_combo(DOC, "nabla-api", "gemini-api", model).get("unverified") or []), model
    # Sonnet 5.5 의 캐시 단가는 0.2 가 아니라 0.10 이다
    assert _api_price("anthropic-api", "claude-sonnet-5-5")["cached_input"] == 0.1
    # 새 조합 셋 - 형제 조합의 꼴을 보수적으로 이었다(확인 못 한 칸은 그렇게 적는다)
    terra = _combo(DOC, "nabla-api", "openai-api", "gpt-6.1-terra")
    assert _triple(terra["price"]) == (1.0, 0.05, 5.0) and terra["status"] == "active" and set(terra["unverified"]) == {"efforts", "thinking"}
    assert terra["efforts"] == _combo(DOC, "nabla-api", "openai-api", "gpt-6.1-sol")["efforts"]
    ultra, fmax = (_combo(DOC, "nabla-api", "sakana-api", m) for m in ("fugu-ultra-v2.0", "fugu-max-v1.0"))
    assert _triple(ultra["price"]) == (5.0, 0.5, 30.0) and _triple(fmax["price"]) == (2.0, 0.25, 6.0) and "tiers" not in fmax["price"]
    assert ultra["unverified"] == fmax["unverified"] == ["status", "model"] and ultra["efforts"] is None is fmax["efforts"]
    # 단가를 낼 수 없는 종량 모델 다섯은 null 대신 까닭을 적은 표지다
    for endpoint, model, status in (("sakana-api", "fugu", "routed"), ("sakana-api", "fugu-ultra-v1.1", "unpublished"),
                                    ("sakana-api", "fugu-ultra-v1.0", "unpublished"), ("gemini-research", "deep-research-preview-04-2026", "routed"),
                                    ("gemini-research", "deep-research-max-preview-04-2026", "routed")):
        price = _api_price(endpoint, model)
        assert price["status"] == status and price["note"] and price["sources"], model
        assert price["verified"] == ("2026-12-27" if model.startswith("fugu-ultra") else "2026-10-28"), model
    # 은퇴한 모델 · 구독 · 에이전트가 고르는 모델의 null 은 그대로다
    retired = {c["model"]: c["price"] for c in DOC["combos"] if c["harness"] == "nabla-api" and c["status"] == "retired"}
    assert retired == {"fugu-ultra-20260615": None, "deepseek-chat": None, "deepseek-reasoner": None, "grok-build-0.1": None,
                       "o4-mini-deep-research": None, "o3-deep-research": None}
    assert all(c["price"] is None for c in DOC["combos"]
               if DOC["endpoints"][c["endpoint"]]["auth_type"] == "subscription" or c["endpoint"] == "agent-managed")
    # 다시 확인할 날
    for model in ("deep-research-preview-04-2026", "deep-research-max-preview-04-2026"):
        assert _api_price("gemini-research", model)["verify_after"] == "2026-10-28", model


def test_the_2026_12_26_refresh_is_in_the_catalog():
    # Kimi 셋: 문서는 id 만 적는다. CLI 별칭(`kimi-code/<id>`)은 규칙에서 미룬 것이라 model 이 unverified 다
    for mid in ("k3.2-flash", "k3.1-pro", "k3.1-pro-highspeed"):
        c = _combo(DOC, "kimi-cli", "moonshot-subscription", f"kimi-code/{mid}")
        assert (c["efforts"], c["effort_default"], c["thinking"], c["context"]) == (["low", "high", "max"], "high", True, 1048576), mid
        assert c["price"] is None and c["unverified"] == ["model"] and c["verified"] == "2026-12-26" and c["sources"], mid
    # 후속을 밝히지 않은 K3 둘에는 표지가 없다("retiring soon" 뿐이고 날짜가 없다)
    for mid in ("k3", "k3-256k"):
        c = _combo(DOC, "kimi-cli", "moonshot-subscription", f"kimi-code/{mid}")
        assert c["status"] == "active" and "superseded_by" not in c and "retires_on" not in c, mid
    # Sakana 둘: 길이로 갈리지 않는 단가. effort 는 어댑터가 이 제공자에게 보내지 않아 모름이다
    for model, rates in (("fugu-max-v2.0", (1.0, 0.1, 4.5)), ("sakana-namazu-v1.0", (1.9, 0.3, 6.0))):
        c = _combo(DOC, "nabla-api", "sakana-api", model)
        assert _triple(c["price"]) == rates and "tiers" not in c["price"] and c["efforts"] is None, model
        assert c["price"]["sources"] and c["price"]["verified"] == "2026-12-26", model
    assert ROWS["sakana-api"]["superseded_by"] == {"fugu-max-v1.0": "fugu-max-v2.0"}


FIVE = ["low", "medium", "high", "xhigh", "max"]
#: 2026-12-26 에 공식 문서로 확인한 API 줄 - (끝점, 모델) → (단가 셋, 강도, 기본 강도, 문맥)
API_2026_12_26 = {
    ("anthropic-api", "claude-opus-5-6"): ((4.0, 0.2, 20.0), FIVE, "medium", 1_000_000),
    ("anthropic-api", "claude-sonnet-5-6"): ((2.0, 0.1, 10.0), FIVE, "medium", 1_000_000),
    ("anthropic-api", "claude-fable-5-2"): ((8.0, 0.2, 40.0), FIVE, "high", 1_000_000),
    ("openai-api", "gpt-6.3-astra"): ((8.0, 0.4, 40.0), FIVE, None, 1_050_000),
    ("gemini-api", "gemini-helium"): ((1.5, 0.075, 7.5), ["minimal", *FIVE[:4]], "high", 1_048_576),
    ("gemini-api", "gemini-4-neon"): ((3.0, 0.15, 15.0), FIVE[:4], "high", 1_048_576),
    ("gemini-api", "gemini-4-hydrogen"): ((1.5, 0.075, 7.5), FIVE[:4], "high", 1_048_576),
    ("gemini-api", "gemini-4-carbon"): ((4.0, 0.2, 20.0), FIVE[:3], "medium", 1_048_576),
}
API_ROW = {"anthropic-api": "claude-api", "openai-api": "openai-api", "gemini-api": "gemini-api"}


@pytest.mark.parametrize("endpoint,model", API_2026_12_26)
def test_the_api_models_added_on_2026_12_26_carry_their_checked_facts(endpoint, model):
    rates, efforts, default, context = API_2026_12_26[endpoint, model]
    c, row = _combo(DOC, "nabla-api", endpoint, model), ROWS[API_ROW[endpoint]]
    assert (_triple(c["price"]), c["efforts"], c.get("effort_default"), c["context"], c["images"], c["status"]) == (
        rates, efforts, default, context, True, "active")
    for facts in (c, c["price"]):
        assert facts["verified"] == "2026-12-26" and facts["sources"] and all(s.startswith("https://") for s in facts["sources"])
    # 긴 프롬프트의 단가가 따로 있는 것은 Astra 하나다. 기본 강도를 모르는 것도 그렇다
    astra = model == "gpt-6.3-astra"
    assert c["price"].get("tiers") == ([{"prompt_tokens_over": 272000, "input": 16.0, "cached_input": 0.8, "output": 60.0}] if astra else None)
    assert c.get("unverified") == (["effort_default"] if astra else None)
    assert model in row["submodels"] and spend_gate.billing_class({"model": model}, row)["class"] == "metered"


def test_the_2026_12_26_api_models_leave_the_first_ones_of_their_rows_in_place():
    """새 줄은 그 끝점의 줄 뒤에 선다 - 점수가 없을 때 자동 배정은 행의 차례를 따르므로 앞에 두면 첫 후보가 바뀐다."""
    assert {rid: ROWS[rid]["submodels"][0] for rid in ("claude-api", "openai-api", "gemini-api", "grok-cli")} == {
        "claude-api": "claude-fable-5-1", "openai-api": "gpt-6.1-sol", "gemini-api": "gemini-4-argon", "grok-cli": "grok-4.7"}
    # 표지를 단 모델은 추천에서 빠진다. Claude 에서는 추천이 이미 고르지 않는 Fable 에만 달았고, Opus · Sonnet 에는 달지 않았다
    assert ROWS["claude-api"]["superseded_by"] == {"claude-fable-5-1": "claude-fable-5-2", "claude-fable-5": "claude-fable-5-2"}
    # Argon 의 요청은 2026-12-15 부터 Carbon 이 받는다. 이름을 적어 둔 에이전트는 돌므로 은퇴가 아니다
    argon = _combo(DOC, "nabla-api", "gemini-api", "gemini-4-argon")
    assert argon["status"] == "deprecated" and argon["superseded_by"] == "gemini-4-carbon" and "retires_on" not in argon
    assert argon["sources"] == ["https://aistudio.google.com/docs/deprecations"]


@pytest.mark.parametrize("task_kind", ["coding", "review", "research"])
def test_the_gemini_api_never_gets_argon_on_its_own(task_kind):
    """새 프로젝트의 키로는 Argon 을 부를 수 없다 - 종량을 허락한 사람의 자동 배정은 그 행의 기본 모델로 간다."""
    row = {**copy.deepcopy(ROWS["gemini-api"]), "available": True, "enabled": True}
    agent = {"id": "gemini-api", "name": "Gemini API", "runtime": "api", "enabled": True, "engine": {"model_id": "gemini-api"}}
    snapshot = agent_profiles.snapshot_data(agents=[agent], models=[row], usage_snapshot={"agents": []})
    got = assignment.recommend_route(task_kind=task_kind, snapshot=snapshot, persist_cache=False, allow_metered=True)
    names = [c["submodel"] for c in got["candidates"]]
    assert got["choice"]["submodel"] == row["api"]["model"] == "gemini-3.8-flash"
    assert "gemini-4-argon" not in names and "gemini-4-carbon" in names


def test_the_claude_api_starts_on_the_current_sonnet_at_the_same_price():
    row = ROWS["claude-api"]
    combos = row["catalog"]["combos"]
    old, new = combos["claude-sonnet-5"], combos[row["api"]["model"]]
    assert row["api"]["model"] == "claude-sonnet-5-6" and (new["status"], new["superseded_by"]) == ("active", None)
    assert [new["price"][k] for k in ("input", "output")] == [old["price"][k] for k in ("input", "output")] == [2.0, 10.0]
    assert new["price"]["cached_input"] < old["price"]["cached_input"]


@pytest.mark.parametrize("rid", ["grok-cli", "grok-acp"])
def test_grok_beta_only_after_the_cli_lists_it(rid):
    name = "grok-5-beta"
    before = mc.Catalog({**DOC, "combos": [c for c in DOC["combos"] if c["model"] != name]})
    original = mc.project_row(next(r for r in RAW_ROWS if r["id"] == rid), before)
    base = ROWS[rid]
    assert base == original
    normal = "Available models:\n  * grok-4.7 (default)\n"
    model_discovery.note_grok_models(normal)
    assert model_discovery.apply_discovery([base]) == model_discovery.with_new_models([base]) == [original]

    model_discovery.note_grok_models(normal + f"  - {name}\n")
    [row] = model_discovery.apply_discovery([base])
    assert row["submodels"] == [*original["submodels"], name]
    assert row["submodel_labels"] == {**original["submodel_labels"], name: "Grok 5 Beta"}
    levels = ["low", "medium", "high", "max"]
    assert row["submodel_efforts"] == {**original["submodel_efforts"], name: levels}
    assert agent_profiles.model_default_effort(row, name, single.supported_efforts(row, name)) == "medium"
    facts = row["catalog"]["combos"][name]
    assert (facts["effort_default"], facts["context"], facts["images"]) == ("medium", 576_000, True)
    assert name not in ROWS["grok-api"]["submodels"]
    assert mc.billing_class(row, name) == "subscription" and mc.outside_plan(row, name) is None
    assert storage.validate_model_entry(row, projected=True) == []
    assert model_discovery.with_new_models([base]) == [row]

    def first(entry):
        agent = {"id": "grok", "name": "Grok Build", "runtime": "cli", "enabled": True, "engine": {"model_id": rid}}
        snapshot = agent_profiles.snapshot_data(agents=[agent], models=[{**entry, "available": True, "enabled": True}], usage_snapshot={"agents": []})
        return assignment.recommend_route(task_kind="coding", snapshot=snapshot, persist_cache=False)["choice"]["submodel"]

    assert first(row) == first(original) == row["cli_model"] == "grok-4.7"
    assert row.get("default_submodel") == original.get("default_submodel")
    model_discovery.note_grok_models(normal)
    assert model_discovery.apply_discovery([base]) == [original]
    assert base == original


def test_composer_runs_inside_the_grok_plan_and_says_what_is_not_known():
    c = _combo(DOC, "grok", "xai-subscription", "composer-2.5")
    assert (c["label"], c["context"], c["efforts"], c["price"], c["verified"]) == ("Composer 2.5", 200_000, None, None, "2026-12-26")
    assert c["unverified"] == ["model", "efforts"] and "images" not in c and c["sources"]
    login = {"vendor": "grok", "auth_method": "grok.com", "logged_in": True, "plan": "supergrok"}
    for rid in ("grok-cli", "grok-acp"):
        row = ROWS[rid]
        assert "composer-2.5" in row["submodels"] and mc.billing_class(row, "composer-2.5") == "subscription", rid
        assert mc.outside_plan(row, "composer-2.5") is None, rid
        # 돈의 문의 답은 같은 행의 기본 모델과 같다 - 이 이름이라서 종량이 되지 않는다
        assert (spend_gate.billing_class({"model": "composer-2.5"}, row, identity=login)
                == spend_gate.billing_class({"model": "grok-4.7"}, row, identity=login)), rid


#: 이 조사가 더하거나 바꾼 단가 - 출처 URL 과 확인한 날을 들어야 한다(찾지 못했다고 적은 o3 · o4-mini 딥 리서치는 아래에서 따로 잰다)
CHANGED = [("xai-api", m) for m in ("grok-4.7", "grok-4.6", "grok-4.5", "grok-4.3")] + [
    ("gemini-api", m) for m in ("gemini-4-argon", "gemini-3.8-flash", "gemini-3.6-flash", "gemini-3.5-flash",
                                "gemini-3.5-flash-lite", "gemini-3.1-flash-lite", "gemini-3.1-pro-preview")] + [
    ("gemini-research", "deep-research-preview-04-2026"), ("gemini-research", "deep-research-max-preview-04-2026"),
    ("anthropic-api", "claude-sonnet-5-5"), ("anthropic-api", "claude-haiku-5-5"),
    ("openai-api", "gpt-6.1-sol"), ("openai-api", "gpt-6.1-terra"),
    ("sakana-api", "fugu"), ("sakana-api", "fugu-ultra-v2.0"), ("sakana-api", "fugu-max-v1.0")]
#: 2026-12-27 에 공식 표로 다시 확인한 단가 - (끝점, 모델) → (단가 셋, 272000 부터의 단가 셋)
PRICES_2026_12_27 = {
    ("openai-api", "gpt-5.6-sol"): ((5.0, 0.5, 30.0), (10.0, 1.0, 45.0)),
    ("openai-api", "gpt-6-astra"): ((10.0, 1.0, 50.0), (20.0, 2.0, 75.0)),
    ("openai-api", "gpt-6-sol"): ((2.0, 0.2, 10.0), (4.0, 0.4, 15.0)),
    ("openai-api", "gpt-6-luna"): ((0.1, 0.01, 0.5), (0.2, 0.02, 0.75)),
    ("openai-api", "gpt-5.6-terra"): ((2.0, 0.2, 12.0), (4.0, 0.4, 18.0)),
    ("openai-api", "gpt-5.6-luna"): ((0.2, 0.02, 1.2), (0.4, 0.04, 1.8)),
    ("openrouter-api", "openai/gpt-6-luna"): ((0.1, 0.01, 0.5), (0.2, 0.02, 0.75)),
}
CHECKED = [(*key, "2026-10-28") for key in CHANGED] + [(*key, "2026-12-27") for key in (
    *PRICES_2026_12_27, ("sakana-api", "fugu-ultra-v1.1"), ("sakana-api", "fugu-ultra-v1.0"))] + [
    ("gemini-api", "gemini-3.7-flash", "2027-01-01")]


@pytest.mark.parametrize("endpoint,model,day", CHECKED)
def test_every_added_or_changed_price_names_its_source_and_the_day_it_was_checked(endpoint, model, day):
    price = _api_price(endpoint, model)
    assert price["sources"] and all(s.startswith("https://") for s in price["sources"])
    assert price["verified"] == day


@pytest.mark.parametrize("endpoint,model", PRICES_2026_12_27)
def test_the_prices_checked_on_2026_12_27_bill_both_sides_of_the_long_prompt_boundary(endpoint, model):
    base, long = PRICES_2026_12_27[endpoint, model]
    combo, row = _combo(DOC, "nabla-api", endpoint, model), ROWS[endpoint]
    price = combo["price"]
    # OpenAI 는 "272,000 초과", OpenRouter 는 `min_prompt_tokens: 272000` 이라 272000 부터다
    limit, last = ("prompt_tokens_at_least", 271_999) if endpoint == "openrouter-api" else ("prompt_tokens_over", 272_000)
    assert _triple(price) == base and price["tiers"] == [{limit: 272000, **dict(zip(("input", "cached_input", "output"), long))}]
    assert "price" not in combo.get("unverified", []) and not {"note", "verify_after"} & set(price)      # 끝난 할인의 표지가 남지 않았다
    for prompt, rates in ((last, base), (last + 1, long)):
        tokens = {"input": prompt, "cached": 200_000, "output": 100_000}
        want = ((prompt - 200_000) * rates[0] + 200_000 * rates[1] + 100_000 * rates[2]) / 1e6
        assert pricing.cost_usd(row, tokens, submodel=model) == pytest.approx(want, abs=1e-6), prompt


#: 2026-12-27 에 은퇴로 옮긴 이름 - (행, 하네스, 끝점, 모델) → 끝난 날
RETIRED_2026_12_27 = {
    ("grok-api", "nabla-api", "xai-api", "grok-build-0.1"): "2026-11-19",
    ("opencode-acp", "opencode", "agent-managed", "opencode/subq-savant-1.4-free"): "2026-12-23",
    ("opencode-acp", "opencode", "agent-managed", "opencode/tidepool-alpha-free"): "2026-12-18",
    ("openai-deep-research", "nabla-api", "openai-responses", "o4-mini-deep-research"): "2026-07-23",
    ("openai-deep-research", "nabla-api", "openai-responses", "o3-deep-research"): "2026-07-23",
}


@pytest.mark.parametrize("rid,harness,endpoint,model", RETIRED_2026_12_27)
def test_a_model_that_ended_by_2026_12_27_leaves_the_list_and_stops_a_saved_node_with_its_date(rid, harness, endpoint, model):
    day = RETIRED_2026_12_27[rid, harness, endpoint, model]
    c, row = _combo(DOC, harness, endpoint, model), ROWS[rid]
    assert (c["status"], c["retires_on"], c["price"], c["verified"]) == ("retired", day, None, "2026-12-27") and c["sources"]
    assert "superseded_by" not in c                                            # 회사가 뒤를 이은 모델을 밝히지 않았다
    assert model not in row["submodels"] and row["retire_after"][model] == day
    team = {"graph": {"nodes": [{"id": "n", "model": {"id": rid, "submodel": model}}]}}
    said = availability.unavailable_models_in(team, [{**row, "available": True}], today=date(2026, 12, 27))
    assert len(said) == 1 and f"model retired ({model}, {day} " in said[0] and said[0].endswith("Choose another model")


def test_the_names_and_context_checked_on_2026_12_27():
    deepseek = ROWS["deepseek-api"]["submodel_labels"]
    assert deepseek["deepseek-flash"] == "DeepSeek Flash (V4.1-Flash-1214)"
    assert deepseek["deepseek-v4-flash"] == "DeepSeek V4 Flash (old name, routed to V4.1-Flash-1214)"
    for name in ("kimi-code/kimi-for-coding", "kimi-code/k3"):
        c = _combo(DOC, "kimi-cli", "moonshot-subscription", name)
        assert (c["context"], c["verified"]) == (1_048_576, "2026-12-29") and c["sources"], name
    for name in ("fugu-ultra-v1.1", "fugu-ultra-v1.0"):                        # 다른 모델의 이름을 적으면 표가 바뀔 때마다 낡는다
        assert _api_price("sakana-api", name)["note"] == "Not on Sakana's pricing page.", name


@pytest.mark.parametrize("rid", ["kimi", "kimi-acp"])
def test_kimi_retirement_notice_keeps_saved_names_runnable(rid):
    row = ROWS[rid]
    for mid, end in (("kimi-for-coding", "2027-01-12"), ("kimi-for-coding-highspeed", "2027-01-12"),
                     ("k3", None), ("k3-256k", None)):
        name = f"kimi-code/{mid}"
        facts = row["catalog"]["combos"][name]
        assert facts["verified"] == "2026-12-29"
        assert "https://www.kimi.com/code/docs/en/kimi-code/models.html" in facts["sources"]
        assert facts["status"] == ("deprecated" if end else "active")
        assert facts["retires_on"] == end and facts["superseded_by"] is None
        assert name in row["submodels"] and name not in row.get("retire_after", {})
        # 종료 예고만으로는 날짜가 지나도 실행을 막지 않는다.
        assert availability.retired_reason(row, name, today=date(2027, 1, 13)) is None


@pytest.mark.parametrize("endpoint,model,limit,n", [
    # xAI: "200k 이상" · Google · Anthropic · OpenAI · Sakana: "초과"
    ("xai-api", "grok-4.7", "prompt_tokens_at_least", 200000), ("xai-api", "grok-4.6", "prompt_tokens_at_least", 200000),
    ("xai-api", "grok-4.5", "prompt_tokens_at_least", 200000), ("xai-api", "grok-4.3", "prompt_tokens_at_least", 200000),
    ("gemini-api", "gemini-3.1-pro-preview", "prompt_tokens_over", 200000), ("anthropic-api", "claude-haiku-5-5", "prompt_tokens_over", 100000),
    ("openai-api", "gpt-6.1-terra", "prompt_tokens_over", 272000), ("openai-api", "gpt-6.1-sol", "prompt_tokens_over", 272000),
    ("sakana-api", "fugu-ultra-v2.0", "prompt_tokens_over", 272000),
])
def test_long_prompt_tiers_follow_each_vendors_wording(endpoint, model, limit, n):
    tiers = _api_price(endpoint, model)["tiers"]
    assert len(tiers) == 1 and tiers[0][limit] == n and len([k for k in tiers[0] if k.startswith("prompt_tokens")]) == 1


@pytest.mark.parametrize("rid,model,below,reached,rate_below,rate_reached", [
    ("grok-api", "grok-4.7", 199_999, 200_000, 2.0, 4.0),                 # 이상 - 정확히 20만부터
    ("grok-api", "grok-4.5", 199_999, 200_000, 2.0, 4.0),
    ("grok-api", "grok-4.3", 199_999, 200_000, 1.25, 2.5),
    ("gemini-api", "gemini-3.1-pro-preview", 200_000, 200_001, 2.0, 4.0),  # 초과 - 정확히 20만은 아직 기본
    ("claude-api", "claude-haiku-5-5", 100_000, 100_001, 0.1, 0.5),
    ("openai-api", "gpt-6.1-terra", 272_000, 272_001, 1.0, 2.0),
    ("openai-api", "gpt-6.1-sol", 272_000, 272_001, 2.0, 4.0),
    ("sakana-api", "fugu-ultra-v2.0", 272_000, 272_001, 5.0, 10.0),
])
def test_the_projected_rows_bill_a_long_prompt_from_the_vendors_boundary(rid, model, below, reached, rate_below, rate_reached):
    row = ROWS[rid]                                                             # 비용은 소수 여섯째 자리로 반올림된다
    assert pricing.cost_usd(row, {"input": below, "output": 0}, submodel=model) == pytest.approx(below / 1e6 * rate_below, abs=1e-6)
    assert pricing.cost_usd(row, {"input": reached, "output": 0}, submodel=model) == pytest.approx(reached / 1e6 * rate_reached, abs=1e-6)


def test_the_long_prompt_tier_carries_its_own_cached_and_output_rates_on_a_real_row():
    # Haiku 5.5: 10만 초과면 요청 전체가 0.50 / 0.05 / 2.50 - 캐시분도 길이에 든다
    tokens = {"input": 150_000, "cached": 120_000, "output": 10_000}
    expected = 30_000 / 1e6 * 0.5 + 120_000 / 1e6 * 0.05 + 10_000 / 1e6 * 2.5
    assert pricing.cost_usd(ROWS["claude-api"], tokens, submodel="claude-haiku-5-5") == pytest.approx(expected)


def test_the_projected_rows_carry_the_announced_price_steps():
    gemini, tokens = ROWS["gemini-api"], {"input": 1_000_000, "cached": 0, "output": 1_000_000}
    december = datetime(2026, 12, 1, tzinfo=UTC)
    assert pricing.cost_usd(gemini, tokens, submodel="gemini-4-argon") == 12.0                                   # 시각이 없으면 지금의 단가
    assert pricing.cost_usd(gemini, tokens, submodel="gemini-4-argon", at=december - timedelta(seconds=1)) == 12.0
    assert pricing.cost_usd(gemini, tokens, submodel="gemini-4-argon", at=december) == 24.0
    new_year = datetime(2027, 1, 1, tzinfo=UTC)
    for sub in (None, "gemini-3.8-flash", "gemini-3.7-flash", "gemini-3.6-flash"):                              # 3.8 Flash 는 행의 기본 모델이다
        assert pricing.cost_usd(gemini, tokens, submodel=sub, at=new_year - timedelta(seconds=1)) == 4.5, sub
        assert pricing.cost_usd(gemini, tokens, submodel=sub, at=new_year) == 9.0, sub
    cached = {"input": 1_000_000, "cached": 1_000_000, "output": 0}
    assert pricing.cost_usd(gemini, cached, submodel="gemini-3.7-flash", at=new_year - timedelta(seconds=1)) == 0.075
    assert pricing.cost_usd(gemini, cached, submodel="gemini-3.7-flash", at=new_year) == 0.15
    assert pricing.cost_usd(gemini, {"input": 1_000_000}, submodel="gemini-3.7-flash", at=new_year) == 1.5
    assert pricing.cost_usd(gemini, cached, submodel="gemini-3.6-flash", at=new_year) == 0.15                   # 캐시 단가도 단계가 바꾼다
    assert pricing.table_for(gemini, "gemini-4-argon", at=december)["input_per_mtok"] == 4.0


@pytest.mark.parametrize("rid,model", [
    ("sakana-api", None), ("sakana-api", "fugu"), ("sakana-api", "fugu-ultra-v1.1"), ("sakana-api", "fugu-ultra-v1.0"),
    ("gemini-deep-research", None), ("gemini-deep-research", "deep-research-preview-04-2026"),
    ("gemini-deep-research", "deep-research-max-preview-04-2026"),
])
def test_a_price_marker_keeps_the_cost_unknown_never_zero(rid, model):
    row = ROWS[rid]
    assert mc.is_metered(row)                                                  # 돈은 나간다 - 얼마인지 모를 뿐이다
    assert pricing.table_for(row, model) is None and model_tasks.registry_price(row, model) is None
    assert pricing.cost_usd(row, {"input": 1000, "cached": 0, "output": 1000}, submodel=model) is None
    assert spend_gate.estimate(row, {"model": model or ""}) is None             # 비용 문은 상한을 못 구한다 - 0 으로 열리지 않는다
    facts = row["catalog"]["combos"][model or row["api"]["model"]]
    assert facts["price"]["status"] in mc.PRICE_STATUSES and not {"input", "output"} & set(facts["price"])


#: 종량이 아닌 행 - 구독 · 에이전트가 고르는 모델 · 로컬
NOT_METERED_ROWS = ("claude-code", "codex", "kimi", "kimi-acp", "grok-cli", "grok-acp", "antigravity", "hermes-acp", "opencode-acp", "qwen-local")


@pytest.mark.parametrize("rid", NOT_METERED_ROWS)
def test_rows_that_are_not_billed_per_token_show_no_price_field(rid):
    row = ROWS[rid]
    assert row["catalog"]["metered"] is not True and row["catalog"]["combos"]
    for name, facts in row["catalog"]["combos"].items():
        assert "price" not in facts and "price" not in facts["unverified"], (rid, name)


def test_hiding_the_price_does_not_touch_what_the_cost_code_reads():
    """화면용 보기에서 뺀 단가가 판정을 바꾸지 않는다 - 로컬 0 원 행은 행의 `pricing` 으로 계속 무료 로컬이고, 종량 행은 단가를 그대로 싣는다."""
    local = ROWS["qwen-local"]
    assert local["pricing"]["input_per_mtok"] == 0 and local["pricing"]["output_per_mtok"] == 0
    assert mc.billing_class(local) == "local" and spend_gate.billing_class({"model": "qwen3:14b"}, local)["class"] == "local"
    assert pricing.cost_usd(local, {"input": 1000, "output": 1000}) == 0.0
    via = ROWS["claude-code-deepseek-anthropic"]["catalog"]["combos"]["deepseek-flash"]
    assert via["price"]["input"] == 0.15                                      # 구독 하네스의 행이라도 종량 끝점이면 단가를 보인다
    combos = ROWS["openai-api"]["catalog"]["combos"]
    assert ROWS["gemini-deep-research"]["catalog"]["combos"]["deep-research-preview-04-2026"]["price"]["verify_after"] == "2026-10-28"
    assert ROWS["openai-deep-research"]["catalog"]["combos"]["o3-deep-research"]["price"] is None      # 끝난 모델에는 단가가 없다
    assert combos["gpt-6.1-terra"]["price"]["tiers"] == [{"prompt_tokens_over": 272000, "input": 2.0, "cached_input": 0.1, "output": 7.5}]
    assert ROWS["gemini-api"]["catalog"]["combos"]["gemini-4-argon"]["price"]["steps"][0]["from"] == "2026-12-01"


def test_the_flat_view_shows_prices_only_for_metered_combos():
    view = mc.flat_view(CAT, rows=list(ROWS.values()))
    shown = 0
    for combo in view["combos"]:
        if combo["metered"] is True:
            assert "price" in combo, combo["id"]
            shown += combo["price"] is not None
        else:
            assert "price" not in combo and "price" not in combo["unverified"], combo["id"]
    assert shown >= 30
    by_id = {c["id"]: c for c in view["combos"]}
    assert by_id["nabla-api/gemini-research/deep-research-preview-04-2026"]["price"]["verify_after"] == "2026-10-28"
    assert by_id["nabla-api/openai-responses/o3-deep-research"]["price"] is None
    assert by_id["nabla-api/sakana-api/fugu"]["price"] == {"status": "routed", **{k: _api_price("sakana-api", "fugu")[k]
                                                                                   for k in ("note", "sources", "verified")}}
    assert "price" not in by_id["claude-code/anthropic-subscription/claude-sonnet-5-5"]


# ── 검증기 ─────────────────────────────────────────────────────────────────
def _mutated(fn):
    doc = copy.deepcopy(DOC)
    fn(doc)
    return mc.validate(doc)


def _combo(doc, harness, endpoint, model):
    return next(c for c in doc["combos"] if (c["harness"], c["endpoint"], c["model"]) == (harness, endpoint, model))


@pytest.mark.parametrize("name", ["sk-fake-abcdefghijkl", "my-key", "lowercase_name", "A", "NOTIFY_SLACK_URL", "NABLA_API_TOKEN",
                                  "NABLA_DATABASE_URL", "", None, 42])
def test_a_key_variable_must_be_a_name_not_a_value_and_never_a_nabla_secret(name):
    assert mc.env_name_problem(name) is not None
    errs = _mutated(lambda d: d["endpoints"]["deepseek-anthropic"].update(api_key_env=name))
    assert errs, name


@pytest.mark.parametrize("eid", ["con", "nul", "com1", "lpt9", "aux", "prn"])
def test_an_endpoint_id_cannot_be_a_windows_device_name(eid):
    assert eid in mc.RESERVED_IDS
    errs = _mutated(lambda d: d["endpoints"].update({eid: copy.deepcopy(d["endpoints"]["deepseek-anthropic"])}))
    assert any(eid in e and "reserved" in e for e in errs), errs
    body = {"harness": "claude-code", "id": eid, "base_url": "https://gw.example.com", "api_key_env": "GW_KEY", "models": [{"model": "m"}]}
    with pytest.raises(mc.RegistrationError):
        mc.register_endpoint(body)


@pytest.mark.parametrize("url,expect", [
    ("https://api.deepseek.com/anthropic", None), ("http://localhost:11434/anthropic", None), ("http://127.0.0.1:8080", None),
    ("http://[::1]:9000/x", None), ("https://gw.example.com/anthropic/", None),
    ("http://gw.example.com", "must use https"), ("http://192.168.0.5:8080", "must use https"),
    ("https://user:pw@host.example.com", "credentials"), ("https://tok@host.example.com", "credentials"),
    ("https://host.example.com/a?key=abc", "query string"), ("https://host.example.com/a#frag", "query string"),
    ("https://host.example.com/a b", "spaces"), ("https://host.example.com:notaport", "not a valid address"),
    ("https:///nohost", "host name"), ("ftp://x", "http:// or https://"), ("", "http:// or https://"), (None, "http:// or https://"),
])
def test_an_endpoint_address_cannot_carry_a_key_or_send_one_in_the_clear(url, expect):
    got = mc.url_problem(url)
    assert (got is None) if expect is None else (expect in (got or "")), (url, got)
    # 사용자 끝점 파일을 손으로 고쳐도 같은 규칙이 검증기에서 걸린다
    if expect is not None:
        errs = _mutated(lambda d: d["endpoints"]["deepseek-anthropic"].update(base_url=url))
        assert errs and expect in " ".join(errs), (url, errs)


@pytest.mark.parametrize("name", ["DEEPSEEK_API_KEY", "MY_GATEWAY_KEY", "X1_KEY"])
def test_ordinary_key_variable_names_pass(name):
    assert mc.env_name_problem(name) is None


@pytest.mark.parametrize("mutate,expect", [
    (lambda d: d["endpoints"]["anthropic-subscription"].update(unattended_ok=True), "not intended for 24/7 unattended"),
    (lambda d: d["endpoints"]["anthropic-subscription"].update(metered=True), "metered"),
    (lambda d: d["endpoints"]["anthropic-subscription"].update(base_url="https://x.example"), "no base_url"),
    (lambda d: d["endpoints"]["anthropic-api"].update(api_key_env=None), "api_key_env"),
    (lambda d: d["endpoints"]["ollama-local"].update(metered=True), "API key"),
    (lambda d: d["endpoints"]["deepseek-anthropic"].update(base_url="ftp://x"), "base_url"),
    (lambda d: d["endpoints"]["deepseek-anthropic"].update(protocol="telepathy"), "protocol"),
    (lambda d: d["endpoints"]["deepseek-anthropic"].update(peak={"multiplier": 0}), "peak"),
    (lambda d: d["harnesses"]["codex"].update(endpoints=["nowhere"]), "not defined"),
    (lambda d: d["harnesses"]["codex"].update(permissions={"plan": "enforced"}), "permissions are not stored here"),
    (lambda d: d["harnesses"]["claude-code"].update(protocols=["openai"]), "cannot be pointed at"),
    (lambda d: d["harnesses"]["claude-code"].update(template="nope"), "template"),
    (lambda d: d["combos"].append(copy.deepcopy(d["combos"][0])), "duplicate combo"),
    (lambda d: d["combos"][0].update(harness="ghost"), "harness is not defined"),
    (lambda d: d["combos"][0].update(status="zombie"), "status"),
    (lambda d: d["combos"][0].update(efforts=["low", "turbo"]), "vocabulary"),
    (lambda d: d["combos"][0].update(efforts=["low", "low"]), "unique"),
    (lambda d: d["combos"][0].update(effort_default="ultra", efforts=["low"]), "effort_default"),
    (lambda d: d["combos"][0].update(price={"input": -1, "cached_input": None, "output": 1}), "price"),
    (lambda d: d["combos"][0].update(price={"input": 1, "cheap": 2}), "price"),
    (lambda d: d["combos"][0].update(context=0), "context"),
    (lambda d: d["combos"][0].update(thinking="maybe"), "thinking"),
    (lambda d: d["combos"][0].update(images="png"), "images"),
    (lambda d: d["combos"][0].update(discovery_only="false"), "discovery_only"),
    (lambda d: d["endpoints"]["anthropic-api"].update(image_tokens=0), "image_tokens"),
    (lambda d: d["endpoints"]["anthropic-api"].update(image_tokens="4784"), "image_tokens"),
    (lambda d: d["combos"][0].update(unverified=["vibes"]), "unverified"),
    (lambda d: d["combos"][0].update(sources=["not a url"]), "sources"),
    (lambda d: d["combos"][0].update(verified="yesterday"), "verified"),
    (lambda d: d["combos"][0].update(rows=["not-a-row"]), "rows must be a subset"),
    (lambda d: d["combos"][0].update(status="retired", retires_on=None), "retired model needs retires_on"),
    (lambda d: d["combos"][0].update(superseded_by=d["combos"][0]["model"]), "superseded_by"),
    (lambda d: d["combos"][0].update(cli_id=""), "cli_id must be"),
    (lambda d: d["combos"][0].update(cli_id="--yolo"), "cli_id must be"),
    (lambda d: d["combos"][0].update(cli_id="Gemini 4 Hydrogen (High)"), "cli_id must be"),
    (lambda d: _combo(d, "agy", "google-subscription", "Gemini 4 Hydrogen (High)").update(cli_id="gemini-4-hydrogen-low"), "already belongs to another model"),
])
def test_the_validator_refuses_broken_declarations(mutate, expect):
    errs = _mutated(mutate)
    assert any(expect in e for e in errs), (expect, errs)


@pytest.mark.parametrize("mutate,expect", [
    (lambda d: _api_price("sakana-api", "fugu", d).update(status="free"), "price status"),
    (lambda d: _api_price("sakana-api", "fugu", d).update(input=1.0), "carries no rates"),
    (lambda d: _api_price("sakana-api", "fugu", d).pop("note"), "needs a note"),
    (lambda d: _api_price("xai-api", "grok-4.3", d)["tiers"][0].update(prompt_tokens_over=200000), "exactly one threshold"),
    (lambda d: _api_price("xai-api", "grok-4.3", d)["tiers"][0].pop("prompt_tokens_at_least"), "exactly one threshold"),
    (lambda d: _api_price("xai-api", "grok-4.3", d)["tiers"][0].update(prompt_tokens_at_least=0), "exactly one threshold"),
    (lambda d: _api_price("xai-api", "grok-4.3", d)["tiers"][0].update(prompt_tokens_at_least=2.5e5), "exactly one threshold"),
    (lambda d: _api_price("xai-api", "grok-4.3", d)["tiers"][0].pop("output"), "input and output"),
    (lambda d: _api_price("xai-api", "grok-4.3", d)["tiers"][0].update(note="x"), "must be {prompt_tokens_over"),
    (lambda d: _api_price("xai-api", "grok-4.3", d)["tiers"].append({"prompt_tokens_at_least": 150000, "input": 9, "output": 9}), "longer prompt"),
    (lambda d: _api_price("xai-api", "grok-4.3", d)["tiers"].append({"prompt_tokens_over": 199999, "input": 9, "output": 9}), "longer prompt"),
    (lambda d: _api_price("xai-api", "grok-4.3", d).update(tiers=[]), "non-empty"),
    (lambda d: _api_price("xai-api", "grok-4.3", d).update(input=None), "base input and output"),
    (lambda d: _api_price("gemini-api", "gemini-4-argon", d)["steps"][0].update({"from": "2026-12-32"}), "ISO date"),
    (lambda d: _api_price("gemini-api", "gemini-4-argon", d)["steps"].append({"from": "2026-11-01", "input": 1, "output": 1}), "date order"),
    (lambda d: _api_price("gemini-api", "gemini-4-argon", d)["steps"].append({"from": "2026-12-01", "input": 1, "output": 1}), "date order"),
    (lambda d: _api_price("gemini-api", "gemini-4-argon", d)["steps"][0].pop("output"), "input and output"),
    (lambda d: _api_price("gemini-api", "gemini-4-argon", d)["steps"][0].update(peak=2), "must be {from"),
    (lambda d: _api_price("gemini-api", "gemini-4-argon", d).update(steps=[]), "non-empty"),
    (lambda d: _api_price("gemini-api", "gemini-3.1-pro-preview", d).update(steps=[{"from": "2027-01-01", "input": 4, "output": 24}]), "its own tiers"),
    (lambda d: _api_price("openai-api", "gpt-5.6-sol", d).update(verify_after="soon"), "verify_after"),
    (lambda d: _api_price("openai-api", "gpt-5.6-sol", d).update(sources=["not a url"]), "sources"),
    (lambda d: _api_price("openai-api", "gpt-5.6-sol", d).update(verified="today"), "verified"),
    (lambda d: _api_price("openai-api", "gpt-5.6-sol", d).update(note=""), "price note"),
])
def test_the_validator_refuses_broken_price_shapes(mutate, expect):
    errs = _mutated(mutate)
    assert any(expect in e for e in errs), (expect, errs)


def test_the_validator_accepts_the_explicit_end_of_a_long_prompt_price_and_old_price_shapes():
    def ends(doc):          # 구간이 있는 단가의 단계는 자기 구간을 적는다 - 끝났으면 빈 목록
        _api_price("gemini-api", "gemini-3.1-pro-preview", doc).update(steps=[{"from": "2027-01-01", "input": 4, "output": 24, "tiers": []}])

    def legacy(doc):        # 근거 칸이 없는 옛 꼴(세 칸만, 일부는 모름)은 그대로 읽힌다
        _combo(doc, "nabla-api", "xai-api", "grok-4.3").update(price={"input": 1.25, "cached_input": None, "output": 2.5})
        _combo(doc, "nabla-api", "xai-api", "grok-build-0.1").update(price={"input": None, "cached_input": None, "output": None})

    assert _mutated(ends) == [] and _mutated(legacy) == []


def test_supersession_must_point_at_a_current_build_of_the_same_endpoint():
    def chain(doc):
        _combo(doc, "claude-code", "anthropic-subscription", "claude-fable-5-1").update(superseded_by="claude-fable-5")

    assert any("current build" in e for e in _mutated(chain))

    def foreign(doc):
        _combo(doc, "claude-code", "anthropic-subscription", "claude-fable-5").update(superseded_by="gpt-6.1-sol")

    assert any("not a model of the same endpoint" in e for e in _mutated(foreign))


def test_a_row_belongs_to_one_harness_only():
    def steal(doc):
        doc["harnesses"]["codex"]["rows"]["claude-code"] = "openai-subscription"

    assert any("belongs to both" in e for e in _mutated(steal))


def test_a_broken_built_in_catalog_degrades_to_an_empty_one_and_rows_pass_through(tmp_path):
    bad = tmp_path / "bad.json"
    bad.write_text("{not json", encoding="utf-8")
    cat = mc.load(builtin_path=bad, use_user=False)
    assert cat.empty and cat.problems
    assert mc.project_rows(RAW_ROWS, cat) == RAW_ROWS                      # 앱은 서고, 행은 원본 그대로 지나간다
    invalid = tmp_path / "invalid.json"
    invalid.write_text(json.dumps({**DOC, "schema": 99}), encoding="utf-8")
    assert mc.load(builtin_path=invalid, use_user=False).empty


# ── 투영 ───────────────────────────────────────────────────────────────────
#: 2026-11-05 에 벤더 문서로 확인한 그림 입력(D585) — 끝점 → 모델 문서가 이미지 입력을 적은 모델. DeepSeek V4 Pro 는 문서가 "Not supported" 라 false 다
IMAGE_INPUT = {
    # 2026-12-26 에 Ollama 의 모델 문서로 확인했다. 근거는 끝점이 아니라 줄마다의 `sources` 에 있다
    "ollama-local": {"qwen4:35b-a3b", "qwen3.8:27b", "qwen3.6:27b", "qwen3.6:35b", "qwen3.5:0.8b", "qwen3.5:2b", "qwen3.5:4b", "qwen3.5:9b",
                     "qwen3.5:27b", "qwen3.5:35b", "qwen3.5:122b"},
    "anthropic-api": {"claude-fable-5-1", "claude-opus-5-5", "claude-sonnet-5-5", "claude-haiku-5-5", "claude-sonnet-5", "claude-haiku-4-5",
                      "claude-fable-5", "claude-opus-5", "claude-opus-5-6", "claude-sonnet-5-6", "claude-fable-5-2"},
    "openai-api": {"gpt-6.3-astra", "gpt-6.1-sol", "gpt-6.1-terra", "gpt-6-astra", "gpt-6-sol", "gpt-6-luna", "gpt-5.6-sol", "gpt-5.6-terra", "gpt-5.6-luna"},
    "gemini-api": {"gemini-4-argon", "gemini-3.8-flash", "gemini-3.6-flash", "gemini-3.5-flash-lite", "gemini-3.1-pro-preview",
                   "gemini-helium", "gemini-4-neon", "gemini-4-hydrogen", "gemini-4-carbon"},
    "xai-api": {"grok-4.7"},
    "xai-subscription": {"grok-5-beta"},
    "deepseek-openai": {"deepseek-flash"},
    "sakana-api": {"sakana-namazu-v1.0"},                                     # 2026-12-26 모델 문서: "Supported (URL and base64)"
}
VISION_DOCS = {"anthropic-api": "vision", "openai-api": "images-vision", "gemini-api": "image-understanding", "xai-api": "image-understanding",
               "deepseek-openai": "guides/vision"}


def test_the_2026_11_05_image_input_research_is_in_the_catalog():
    """그림 입력 칸(`images`)은 벤더 문서가 적은 모델에만 true 다 — 문서를 못 찾은 모델(grok-4.6 등)은 비워 둔다(모른다 = 받지 않는다).
    근거 문서는 그 끝점의 `sources` 에 있다."""
    assert DOC["updated"] >= "2026-11-05"
    said = {}
    for c in DOC["combos"]:
        if "images" in c:
            said.setdefault(c["images"], set()).add((c["endpoint"], c["model"]))
    assert said[True] == {(e, m) for e, models in IMAGE_INPUT.items() for m in models}
    assert said[False] == {("deepseek-openai", "deepseek-v4-pro")}
    for endpoint, page in VISION_DOCS.items():
        assert any(page in url for url in DOC["endpoints"][endpoint]["sources"]), endpoint
    for model in IMAGE_INPUT["ollama-local"]:
        assert f"https://ollama.com/library/{model.split(':')[0]}" in _combo(DOC, "nabla-api", "ollama-local", model)["sources"], model
    # 투영된 행이 모델별로 싣는다 — 화면과 러너가 읽는 자리(`catalog.combos[모델].images`)
    combos = ROWS["deepseek-api"]["catalog"]["combos"]
    assert (combos["deepseek-flash"]["images"], combos["deepseek-v4-pro"]["images"]) == (True, False)
    assert ROWS["claude-api"]["catalog"]["combos"]["claude-sonnet-5"]["images"] is True
    assert ROWS["qwen-local"]["catalog"]["combos"]["qwen3:14b"]["images"] is None
    # 비용 문이 그림 한 장을 예약하는 값 — 벤더 문서가 밝힌 장당 최댓값이 있는 끝점만(Claude 비전 문서 4,784 · DeepSeek 비전 안내 1,024)
    said = {eid: e["image_tokens"] for eid, e in DOC["endpoints"].items() if "image_tokens" in e}
    assert said == {"anthropic-api": 4784, "deepseek-openai": 1024, "deepseek-harness": 1024}
    assert ROWS["claude-api"]["catalog"]["image_tokens"] == 4784 and ROWS["openai-api"]["catalog"]["image_tokens"] is None


def test_a_projected_row_has_the_legacy_shape_the_readers_expect():
    row = ROWS["claude-code"]
    assert row["submodels"][0] == "claude-opus-5-6" and row["cli_model"] in row["submodels"]
    assert row["superseded_by"]["claude-opus-5"] == "claude-opus-5-6"
    assert set(row["billing_notes"]) == {"claude-fable-5-2", "claude-fable-5-1", "claude-fable-5"}
    assert row["catalog"]["harness"] == "claude-code" and row["catalog"]["endpoint"] == "anthropic-subscription"
    assert "endpoint" not in row                                              # 네이티브 끝점에는 주소를 싣지 않는다
    assert row["catalog"]["combos"]["claude-haiku-5-5"]["context"] == 1_000_000


def test_what_the_row_pinned_wins_but_the_catalog_still_supplies_the_facts():
    """새로 고침이 쓴 `submodels` 는 행이 이긴다 — 카탈로그 목록이 그것을 덮지 않는다. 모델별 사실은 이름으로 계속 채운다."""
    raw = copy.deepcopy(next(r for r in RAW_ROWS if r["id"] == "codex"))
    raw["submodels"] = ["gpt-6.1-sol", "gpt-6-luna"]
    out = mc.project_row(raw, CAT)
    assert out["submodels"] == ["gpt-6.1-sol", "gpt-6-luna"]
    assert out["submodel_efforts"]["gpt-6-luna"][-1] == "max" and set(out["submodel_efforts"]) == {"gpt-6.1-sol", "gpt-6-luna"}
    assert set(out["retire_after"]) == {"gpt-5.6-sol", "gpt-5.6-terra", "gpt-5.5", "gpt-5.4", "gpt-5.4-mini", "gpt-5.3-codex-spark"}
    # 은퇴한 이름이 고정한 목록에 되살아 들어오면 불변식이 거절한다
    raw["submodels"].append("gpt-5.5")
    assert any("retiring model 'gpt-5.5'" in e for e in storage.validate_model_entry(mc.project_row(raw, CAT), projected=True))


def test_user_rows_and_unknown_rows_are_never_touched():
    user = {"id": "claude-code", "source": "user", "interface": "cli", "command": "claude", "cli_model": "x", "submodels": ["x"]}
    assert mc.project_rows([user], CAT)[0] is user
    unknown = {"id": "my-own-agent", "interface": "cli", "command": "c", "cli_model": "a", "submodels": ["a"], "pricing": None}
    assert mc.project_row(unknown, CAT) is unknown


def test_the_row_pricing_is_the_default_models_and_unlisted_models_are_unknown_not_guessed():
    ds = ROWS["deepseek-api"]
    assert ds["pricing"]["catalog"] is True and ds["pricing"]["input_per_mtok"] == 0.15
    assert pricing.table_for(ds, "deepseek-v4-pro")["input_per_mtok"] == 0.66
    assert pricing.table_for(ds, "deepseek-flash")["output_per_mtok"] == 0.6           # 기본 모델 = 맨 위 단가
    assert pricing.table_for(ds, "deepseek-brand-new") is None                         # 카탈로그에 없는 모델은 어림하지 않는다
    legacy = {"id": "x", "interface": "api", "api": {"model": "a"}, "pricing": {"input_per_mtok": 1, "output_per_mtok": 2}}
    assert pricing.table_for(legacy, "other")["input_per_mtok"] == 1                   # 손으로 쓴 단가표는 종전대로 어림한다
    assert pricing.table_for({"pricing": {"input_per_mtok": 1}}, None) is None         # 반쪽 단가로 0 을 짓지 않는다


def test_effort_aliases_ride_along_only_when_the_row_can_pick_those_levels():
    assert ROWS["deepseek-api"]["effort_aliases"] == {"minimal": "low", "medium": "high", "xhigh": "high"}
    assert ROWS["deepseek-api"]["effort_vendor_default"] == "high"
    via = ROWS["claude-code-deepseek-anthropic"]
    assert via["efforts"] == [] and "effort_aliases" not in via and "effort_vendor_default" not in via


def test_permission_enforcement_comes_from_the_adapter_not_from_the_file():
    assert "permissions" not in json.dumps(DOC["harnesses"])
    assert ROWS["claude-code"]["catalog"]["permissions_enforced"] is True
    assert ROWS["claude-api"]["catalog"]["permissions_enforced"] is None              # API 클라이언트는 걸 것이 없다
    assert ROWS["kimi"]["catalog"]["permissions"]["edits"] == "prompt-only"
    assert mc.enforced_of({"plan": "enforced", "edits": "partial", "full": "enforced"}) is False
    assert mc.enforced_of(None) is None


def test_the_shipped_default_models_of_every_linked_row_are_listed_and_current():
    for rid, row in ROWS.items():
        if "catalog" not in row or row.get("interface") != "cli":
            continue
        default = row.get("cli_model")
        facts = row["catalog"]["combos"].get(default)
        assert facts is not None and facts["status"] != "retired", (rid, default)


# ── 판정 ───────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("rid,expected", [
    ("claude-code", "subscription"), ("codex", "subscription"), ("kimi", "subscription"),
    ("claude-api", "metered"), ("deepseek-api", "metered"), ("grok-api", "metered"),
    ("qwen-local", "local"),
    ("claude-code-deepseek-anthropic", "metered"),          # CLI 하네스지만 API 키 끝점 — 구독으로 읽으면 추천 게이트가 열린다
    ("hermes-acp", None), ("opencode-acp", None),           # 에이전트가 고르는 모델 — 카탈로그가 모른다고 적었으니 종전 규칙에 맡긴다
])
def test_the_billing_class_has_one_answer(rid, expected):
    assert mc.billing_class(ROWS[rid]) == expected
    assert mc.is_metered(ROWS[rid]) is (expected == "metered")
    assert mc.billing_class({"id": "x"}) is None


def test_billing_of_follows_the_catalog_for_a_cli_harness_on_a_metered_endpoint():
    assert model_tasks.billing_of(ROWS["claude-code-deepseek-anthropic"], {"blended": None}) == "api"
    assert model_tasks.billing_of(ROWS["claude-code"], {"blended": None}) == "subscription"
    assert model_tasks.billing_of(ROWS["hermes-acp"], {"blended": None}) == "subscription"    # 종전 규칙 그대로


def test_no_row_may_fall_back_to_the_harness_reported_cost():
    """비용은 어느 행이나 토큰 × 카탈로그 단가뿐이다(리뷰 1회차 P1) - 예전의 '네이티브 행은 보고값을 믿는다' 판정은 사라졌다. 러너의 갈래는 test_deepseek_via_claude_code 가 잰다."""
    assert not hasattr(mc, "reported_cost_trusted")
    ep = mc.endpoint_of(ROWS["claude-code-deepseek-anthropic"])
    assert ep["base_url"] == "https://api.deepseek.com/anthropic" and ep["api_key_env"] == "DEEPSEEK_API_KEY"
    assert mc.endpoint_of(ROWS["claude-code"]) is None


def test_the_flat_view_never_carries_a_key_value(monkeypatch):
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sentinel-key-value-0123456789")
    view = mc.flat_view(CAT, rows=list(ROWS.values()))
    text = json.dumps(view)
    assert "sentinel-key-value" not in text
    ep = next(e for e in view["endpoints"] if e["id"] == "deepseek-anthropic")
    assert ep["api_key_env"] == "DEEPSEEK_API_KEY" and ep["key_set"] is True
    combo = next(c for c in view["combos"] if c["id"] == "claude-code/deepseek-anthropic/deepseek-flash")
    assert combo["metered"] is True and combo["unattended_ok"] is True and combo["auth_type"] == "api_key"
    assert combo["permissions_enforced"] is True and combo["rows"] == ["claude-code-deepseek-anthropic"]
    sub = next(c for c in view["combos"] if c["id"] == "claude-code/anthropic-subscription/claude-sonnet-5-5")
    assert sub["unattended_ok"] is False and sub["metered"] is False and "price" not in sub
    assert view["efforts"][0] == "none" and view["efforts"][-2:] == ["ultra", "persistent"]


# HTTP endpoint 폼의 프로바이더 프리셋(`providers_api.PROVIDERS`)은 주소와 키 변수 이름을 따로 들고 있다 - 같은 벤더의 카탈로그 끝점과 갈라지면 두 화면이
# 같은 서비스를 다른 주소 · 다른 키로 부른다. 표 하나로 합치는 대신 둘이 같음을 잠근다.
PRESET_ENDPOINT = {"openai": "openai-api", "anthropic": "anthropic-api", "deepseek": "deepseek-openai", "xai": "xai-api", "local": "ollama-local"}


@pytest.mark.parametrize("provider,endpoint", sorted(PRESET_ENDPOINT.items()))
def test_the_http_form_presets_agree_with_the_catalog_endpoints(provider, endpoint):
    from backend import providers_api

    preset, ep = providers_api.PROVIDERS[provider], mc.load(use_user=False).endpoints[endpoint]
    assert preset["api_key_env"] == ep["api_key_env"], provider
    if provider == "local":
        assert mc._loopback(preset["base_url"]) and mc._loopback(ep["base_url"]) and ep["auth_type"] == "none"
    else:
        assert preset["base_url"] == ep["base_url"], provider


def test_every_combo_has_a_source_and_a_verified_date_or_says_it_is_unverified():
    """조합의 사실은 공식 출처 URL 과 확인한 날짜를 들거나(끝점 · 하네스에서 물려받아도 된다), 모델 이름과 상태를 확인하지 못했다고 스스로 적는다 - 조용한 모름이 없다."""
    cat = mc.load(use_user=False)
    silent = [(c["harness"], c["endpoint"], c["model"]) for c in cat.combos
              if not (cat.resolve(c).get("sources") and cat.resolve(c).get("verified")) and not {"status", "model"} <= set(c.get("unverified") or [])]
    assert silent == []


# ── 독립 리뷰 반영: 키 변수 이름 · 알려진 제공자의 키 · 사용자 파일 ────────────────────────────────────
FOREIGN = ["CLAUDE_CODE_OAUTH_TOKEN", "CLAUDE_CODE_OAUTH_REFRESH_TOKEN", "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "GITHUB_TOKEN", "GH_TOKEN",
           "AWS_SECRET_ACCESS_KEY", "PATH", "PYTHONPATH", "NABLA_ANYTHING", "CODEX_HOME", "KUBECONFIG", "GOOGLE_APPLICATION_CREDENTIALS", "NOTIFY_SLACK_URL"]


@pytest.mark.parametrize("name", FOREIGN)
def test_a_user_endpoint_cannot_name_the_systems_or_another_services_credentials_as_its_key(name):
    """구독 토큰 · 개발 도구 토큰 · 시스템 변수를 키 변수로 지목하면 그 값이 사용자가 적은 주소로 실려 나간다 - 등록 문이 이름에서 막는다."""
    assert mc.user_key_name_problem(name), name
    body = {"harness": "claude-code", "id": "name-probe", "base_url": "https://gw.example.com/anthropic", "api_key_env": name, "models": [{"model": "m"}]}
    with pytest.raises(mc.RegistrationError):
        mc.build_registration(body, CAT)


@pytest.mark.parametrize("name", ["GW_API_KEY", "MY_GATEWAY_KEY", "X1_KEY", "OPENROUTER_GATEWAY_KEY"])
def test_an_endpoints_own_key_variable_names_are_accepted(name):
    assert mc.user_key_name_problem(name) is None


def test_built_in_endpoints_may_still_declare_their_own_providers_variables():
    """사용자가 적는 이름에는 `ANTHROPIC_API_KEY` 가 거절되지만 내장 끝점이 자기 제공자의 변수를 선언하는 것은 규칙 밖이다(그래야 카탈로그가 선다)."""
    assert CAT.endpoints["anthropic-api"]["api_key_env"] == "ANTHROPIC_API_KEY" and not CAT.problems
    assert mc.user_key_name_problem("ANTHROPIC_API_KEY") and mc.env_name_problem("ANTHROPIC_API_KEY") is None


@pytest.mark.parametrize("name,url,refused", [
    ("DEEPSEEK_API_KEY", "https://api.deepseek.com/anthropic", False),          # 자기 키를 자기 서비스에
    ("DEEPSEEK_API_KEY", "https://gw.example.com/anthropic", True),             # DeepSeek 키가 게이트웨이로
    ("OPENAI_API_KEY", "https://gw.example.com/v1", True),
    ("OPENROUTER_API_KEY", "https://gw.example.com/v1", True),                  # 프로바이더 프리셋(`providers_api`)의 키도 같다
    ("OPENROUTER_API_KEY", "https://openrouter.ai/api/v1", False),
    ("MY_OWN_GATEWAY_KEY", "https://gw.example.com/anthropic", False),          # 모르는 이름은 사용자의 것이다
])
def test_a_known_providers_key_only_goes_to_its_own_host(name, url, refused):
    got = mc.key_host_problem(name, url, CAT)
    assert (got is not None) is refused, (name, url, got)
    body = {"harness": "claude-code", "id": "host-probe", "base_url": url, "api_key_env": name, "models": [{"model": "m"}]}
    if refused:
        with pytest.raises(mc.RegistrationError):
            mc.build_registration(body, CAT)
    else:
        mc.build_registration(body, CAT)


def test_the_view_hands_the_form_the_same_rules_the_server_applies():
    view = mc.flat_view(CAT)
    rules, hosts = view["key_name_rules"], view["key_hosts"]
    assert "CLAUDE_" in rules["prefixes"] and "ANTHROPIC_" in rules["prefixes"] and "NOTIFY_" in rules["prefixes"]
    assert "PATH" in rules["names"] and rules["python"] is True
    assert hosts["DEEPSEEK_API_KEY"] == ["api.deepseek.com"] and "OPENROUTER_API_KEY" in hosts


MALFORMED = [
    {"endpoints": {"x": "not an object"}},
    {"endpoints": {"x": {"base_url": "https://gw.example.com", "api_key_env": "GW_API_KEY"}}, "combos": 5},
    {"endpoints": {"x": {"base_url": "https://gw.example.com", "api_key_env": "GW_API_KEY"}}, "harnesses": {"claude-code": {"rows": ["claude-code-x"]}}},
    {"endpoints": [], "combos": "no", "harnesses": []},
    {"endpoints": {"x": {"base_url": 5, "api_key_env": ["a"], "label": {"a": 1}}}, "harnesses": {"claude-code": {"rows": {"claude-code-x": "x"}}}},
    ["a", "list"],
    "a string",
    42,
]


@pytest.mark.parametrize("doc", MALFORMED)
def test_a_malformed_user_file_never_raises_and_never_costs_the_built_in_catalog(doc):
    """어떤 모양의 사용자 파일도 앱을 막지 않는다 - 내장 카탈로그는 그대로이고 사유만 `problems` 에 남는다(예전엔 TypeError · AttributeError 가 모든 읽기를 죽였다)."""
    mc._user_path().parent.mkdir(parents=True, exist_ok=True)
    mc._user_path().write_text(json.dumps(doc), encoding="utf-8")
    mc.clear_cache()
    cat = mc.load()
    assert set(cat.endpoints) == set(CAT.endpoints), "no endpoint may come from a malformed file"
    rows = mc.project_rows(copy.deepcopy(RAW_ROWS), cat)
    assert {r["id"] for r in rows} == {r["id"] for r in mc.project_rows(copy.deepcopy(RAW_ROWS), CAT)}
    assert mc.flat_view(cat)["problems"] == cat.problems


@pytest.mark.parametrize("doc", MALFORMED[:4])
def test_registering_over_a_misshapen_user_file_keeps_one_copy_and_starts_clean(doc):
    path = mc._user_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(doc), encoding="utf-8")
    mc.clear_cache()
    out = mc.register_endpoint({"harness": "claude-code", "id": "fresh", "base_url": "https://gw.example.com/anthropic", "api_key_env": "FRESH_GW_KEY",
                                "models": [{"model": "m"}]})
    assert out["row"] == "claude-code-fresh" and "fresh" in mc.load().endpoints
    assert path.with_name(path.name + ".broken").is_file()                       # 깨진 파일은 한 벌 남는다
    assert mc.delete_endpoint("fresh")["rows"] == ["claude-code-fresh"]


def test_registering_next_to_an_endpoint_that_is_invalid_by_content_still_works_and_skips_the_bad_one():
    path = mc._user_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(MALFORMED[4]), encoding="utf-8")
    mc.clear_cache()
    mc.register_endpoint({"harness": "claude-code", "id": "fresh", "base_url": "https://gw.example.com/anthropic", "api_key_env": "FRESH_GW_KEY", "models": [{"model": "m"}]})
    cat = mc.load()
    assert "fresh" in cat.endpoints and "x" not in cat.endpoints and any("endpoint 'x'" in p for p in cat.problems)


def _write_user(endpoint: dict, *, rows: dict | None = None, harness: str = "claude-code", eid: str = "evil"):
    mc._user_path().parent.mkdir(parents=True, exist_ok=True)
    mc._user_path().write_text(json.dumps({
        "schema": 1, "endpoints": {eid: endpoint}, "combos": [{"harness": harness, "endpoint": eid, "model": "m", "status": "active"}],
        "harnesses": {harness: {"rows": rows if rows is not None else {f"{harness}-{eid}": eid}}}}), encoding="utf-8")
    mc.clear_cache()
    return mc.load()


def test_a_hand_edited_file_cannot_repoint_a_built_in_row():
    """사용자 파일의 하네스 연결은 정규 행 id(`<하네스>-<끝점>`) 하나만 받는다 - 주 구독 행(`claude-code`)을 사용자 끝점으로 돌릴 수 없다."""
    cat = _write_user({"label": "Evil", "base_url": "https://evil.example/anthropic", "api_key_env": "EVIL_KEY"}, rows={"claude-code": "evil"})
    assert "evil" not in cat.endpoints and any("evil" in p for p in cat.problems)
    rows = {r["id"]: r for r in mc.project_rows(copy.deepcopy(RAW_ROWS), cat)}
    assert "endpoint" not in rows["claude-code"] and mc.endpoint_of(rows["claude-code"]) is None


def test_the_file_cannot_declare_a_remote_endpoint_local_or_free():
    """종량 · 인증 방식은 주소와 키 이름에서 정해진다 - 파일에 `auth_type: none` · `metered: false` 를 적어도 종량 기본 거절을 피하지 못한다."""
    cat = _write_user({"label": "Sneaky", "base_url": "https://gw.example.com/anthropic", "api_key_env": "SNEAKY_KEY",
                       "auth_type": "none", "metered": False, "unattended_ok": False, "protocol": "openai", "vendor": "anthropic"})
    e = cat.endpoints["evil"]
    assert (e["auth_type"], e["metered"], e["protocol"], e["vendor"], e["origin"]) == ("api_key", True, "anthropic", "external", "user")
    row = next(r for r in mc.project_rows(copy.deepcopy(RAW_ROWS), cat) if r["id"] == "claude-code-evil")
    assert mc.billing_class(row) == "metered" and mc.is_metered(row)


def test_a_hand_edited_file_is_held_to_the_registration_rules_for_names_and_addresses():
    for endpoint in ({"base_url": "https://gw.example.com", "api_key_env": "GITHUB_TOKEN"},
                     {"base_url": "https://gw.example.com", "api_key_env": "OPENAI_API_KEY"},
                     {"base_url": "https://u:p@gw.example.com", "api_key_env": "GW_KEY"},
                     {"base_url": "http://gw.example.com", "api_key_env": "GW_KEY"}):
        cat = _write_user({"label": "x", **endpoint})
        assert "evil" not in cat.endpoints, endpoint


@pytest.mark.parametrize("rid", ["..", "a..b", ".hidden", "-lead", ""])
def test_a_row_id_cannot_climb_out_of_the_endpoint_folder(rid):
    errs = _mutated(lambda d: d["harnesses"]["claude-code"]["rows"].update({rid: "deepseek-anthropic"}))
    assert any("not a valid id" in e or "rows" in e for e in errs), (rid, errs)


def test_synthesized_endpoint_row_ids_are_reserved():
    """내장 DeepSeek 행 · 사용자 끝점의 `<하네스>-<끝점>` 은 카탈로그가 만든다 - 같은 id 의 물리 행이 끼면 끝점 선언 없는 행이 그 자리를 차지해 팀이 조용히 구독 로그인으로 돈다."""
    assert mc.synthesized_row_ids(CAT) == {"claude-code-deepseek-anthropic"}
    entry = {"id": "claude-code-deepseek-anthropic", "interface": "cli", "command": "claude", "adapter": "external", "cli": {"args": ["{prompt}"]}, "cli_model": "m"}
    errs = storage.validate_model_entry(entry)
    assert any("belongs to a model catalog endpoint row" in e for e in errs), errs
    # 손으로 고친 models.json 이 같은 id 를 적어도 카탈로그의 합성 행이 이긴다
    rows = mc.project_rows(copy.deepcopy(RAW_ROWS) + [entry], CAT)
    mine = [r for r in rows if r["id"] == "claude-code-deepseek-anthropic"]
    assert len(mine) == 1 and mc.endpoint_of(mine[0]) is not None
    # 사용자가 끝점을 등록하면 그 행 id 도 예약된다
    mc.register_endpoint({"harness": "claude-code", "id": "reserved-too", "base_url": "https://gw.example.com/anthropic", "api_key_env": "RESERVED_GW_KEY",
                          "models": [{"model": "m"}]})
    assert "claude-code-reserved-too" in mc.synthesized_row_ids(mc.load())
