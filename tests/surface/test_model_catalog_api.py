"""모델 카탈로그 API — 조회와 끝점 등록(UI 가 부르는 문, D487).

`GET /api/registry/model-catalog` 는 조합 · 끝점 · 하네스의 평면 보기이고, `POST/DELETE /api/registry/model-catalog/endpoints` 는 사용자가 코드 없이
끝점 하나와 모델들을 등록하는 문이다. 이 파일이 잠그는 것:
  - 등록은 키 **이름**만 받고 값은 저장하지도 응답에 싣지도 않는다(`.env` 는 사용자가 쓴다).
  - 등록된 끝점은 곧바로 합성 행(`claude-code-<id>`)과 로스터 에이전트가 되고, 종량 · 추천 게이트와 비용 계산이 그것을 안다.
  - 거절: 값처럼 보이는 키 이름 · Nabla 의 비밀 이름 · 끝점을 못 받는 하네스 · 내장 id 덮어쓰기 · 주소 없음 · 키 없는 원격 주소.
  - 깨진 사용자 파일이 앱을 막지 않는다.
네트워크 0 — 키 값은 시험이 만든 가짜이고, 사용자 파일은 시험마다 새 임시 경로다(`conftest._hermetic_model_endpoints`).
"""
from __future__ import annotations

import json
import shutil

import pytest
from httpx import ASGITransport, AsyncClient

from backend import harness_catalog, agent_profiles as ap
from backend import availability, model_catalog, pricing, storage
from backend.main import create_app

from _paths import REPO_ROOT
from _optional import needs_seed_roster

KEY_VALUE = "sk-test-gateway-key-0123456789abcdef"
GATEWAY = {"harness": "claude-code", "id": "my-gateway", "label": "My gateway", "base_url": "https://gw.example.com/anthropic",
           "api_key_env": "GW_API_KEY",
           "models": [{"model": "gw-large", "label": "GW Large", "context": 200000,
                       "price": {"input": 1.0, "cached_input": 0.1, "output": 3.0}},
                      {"model": "gw-small"}]}


@pytest.fixture
def app(tmp_path, monkeypatch):
    shutil.copytree(REPO_ROOT / "registry", tmp_path / "registry")
    for name in ("runs", "structures"):
        (tmp_path / name).mkdir()
    monkeypatch.setattr(storage, "root", lambda: tmp_path)
    monkeypatch.setattr(storage, "runs_dir", lambda: tmp_path / "runs")
    monkeypatch.setattr(storage, "structures_dir", lambda: tmp_path / "structures")
    monkeypatch.setattr(storage, "registry_dir", lambda: tmp_path / "registry")
    monkeypatch.setattr(harness_catalog.shutil, "which", lambda *a, **k: "C:/fake/claude.exe")      # 설치 여부로 갈리지 않게
    availability.clear_cache()
    return create_app()


async def _client(app):
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://t")


async def _models(c):
    return {m["id"]: m for m in (await c.get("/api/registry/models")).json()}


async def test_the_catalog_view_lists_every_combo_with_its_flags_and_no_key_value(app, monkeypatch):
    monkeypatch.setenv("DEEPSEEK_API_KEY", KEY_VALUE)
    async with await _client(app) as c:
        res = await c.get("/api/registry/model-catalog")
    assert res.status_code == 200 and KEY_VALUE not in res.text
    body = res.json()
    assert body["schema"] == 1 and body["problems"] == [] and len(body["combos"]) > 50
    ids = {c["id"] for c in body["combos"]}
    assert {"claude-code/deepseek-anthropic/deepseek-flash", "claude-code/deepseek-anthropic/deepseek-v4-pro"} <= ids
    for combo in body["combos"]:
        assert {"efforts", "thinking", "context", "permissions_enforced", "auth_type", "metered", "unattended_ok",
                "sources", "verified", "status"} <= set(combo), combo["id"]
        # 단가 칸은 토큰당 돈이 나가는 조합에만 있다 - 구독 · 에이전트가 고르는 모델 · 로컬은 칸 자체가 없다(0 · 모름 · 자리 표시 없이)
        assert ("price" in combo) is (combo["metered"] is True), combo["id"]
        assert combo["metered"] is True or "price" not in combo["unverified"], combo["id"]
    ds = next(e for e in body["endpoints"] if e["id"] == "deepseek-anthropic")
    assert ds["api_key_env"] == "DEEPSEEK_API_KEY" and ds["key_set"] is True and ds["metered"] is True
    sub = next(e for e in body["endpoints"] if e["id"] == "anthropic-subscription")
    assert sub["unattended_ok"] is False and sub["key_set"] is None
    custom = [h["id"] for h in body["harnesses"] if h["custom_endpoints"]]
    assert custom == ["claude-code"]


async def test_the_model_rows_show_prices_only_where_tokens_are_billed(app):
    """`GET /api/registry/models` 의 행 보기 - 구독 · 에이전트가 고르는 모델 · 로컬 행의 조합에는 단가 칸이 없고, 종량 행은 긴 프롬프트 구간 · 날짜 단계 ·
    다시 확인할 날 · 단가 대신 적은 표지를 그대로 싣는다."""
    async with await _client(app) as c:
        rows = await _models(c)
        view = (await c.get("/api/registry/model-catalog")).json()
    for rid in ("claude-code", "codex", "kimi", "grok-cli", "antigravity", "hermes-acp", "opencode-acp", "qwen-local"):
        combos = rows[rid]["catalog"]["combos"]
        assert combos and all("price" not in f and "price" not in f["unverified"] for f in combos.values()), rid
    assert rows["qwen-local"]["pricing"]["input_per_mtok"] == 0                      # 비용 계산이 읽는 행의 단가표는 그대로다(로컬 0 원 판정)
    grok = rows["grok-api"]["catalog"]["combos"]["grok-4.3"]["price"]
    assert grok["tiers"] == [{"prompt_tokens_at_least": 200000, "input": 2.5, "cached_input": 0.4, "output": 5.0}]
    assert grok["sources"] == ["https://docs.x.ai/developers/models"] and grok["verified"] == "2026-10-28"
    assert rows["gemini-deep-research"]["catalog"]["combos"]["deep-research-preview-04-2026"]["price"]["verify_after"] == "2026-10-28"
    assert rows["openai-deep-research"]["catalog"]["combos"]["o3-deep-research"]["price"] is None      # 끝난 모델에는 단가가 없다
    assert rows["sakana-api"]["catalog"]["combos"]["fugu"]["price"]["status"] == "routed"
    by_id = {x["id"]: x for x in view["combos"]}
    assert by_id["nabla-api/gemini-api/gemini-4-argon"]["price"]["steps"] == [
        {"from": "2026-12-01", "input": 4.0, "cached_input": 0.2, "output": 20.0}]
    assert by_id["nabla-api/gemini-research/deep-research-preview-04-2026"]["price"]["verify_after"] == "2026-10-28"
    assert by_id["nabla-api/openai-responses/o3-deep-research"]["price"] is None
    assert view["updated"] >= "2026-11-05"                                          # 그림 입력 조사(D585)가 마지막 갱신이다


async def test_registering_an_endpoint_creates_a_metered_row_and_an_agent_and_stores_no_key(app, tmp_path, monkeypatch):
    monkeypatch.setenv("GW_API_KEY", KEY_VALUE)
    async with await _client(app) as c:
        res = await c.post("/api/registry/model-catalog/endpoints", json=GATEWAY)
        assert res.status_code == 200, res.text
        out = res.json()
        assert out["row"] == "claude-code-my-gateway" and out["agent"] == "claude-code-my-gateway"
        assert out["models"] == ["gw-large", "gw-small"] and KEY_VALUE not in res.text
        # 저장된 것: 변수 **이름**과 주소 — 키 값은 어디에도 없다
        stored = model_catalog._user_path().read_text(encoding="utf-8")
        assert KEY_VALUE not in stored
        assert not (tmp_path / ".env").exists()
        endpoint = json.loads(stored)["endpoints"]["my-gateway"]
        assert endpoint["api_key_env"] == "GW_API_KEY"
        assert endpoint["base_url"] == GATEWAY["base_url"]
        assert endpoint["metered"] is True and endpoint["auth_type"] == "api_key"
        # 행 · 에이전트
        rows = await _models(c)
        row = rows["claude-code-my-gateway"]
        assert row["available"] is True and row["catalog"]["metered"] is True and row["source"] == "user"
        assert row["endpoint"]["base_url"] == "https://gw.example.com/anthropic" and row["cli_model"] == "gw-large"
        assert (await c.get("/api/registry/roster/claude-code-my-gateway")).status_code == 200
        # 키가 없으면 쓸 수 없는 행이다 — 가용성은 키 변수 하나
        monkeypatch.delenv("GW_API_KEY")
        availability.clear_cache()
        gone = (await _models(c))["claude-code-my-gateway"]
        assert gone["available"] is False and "GW_API_KEY" in gone["availability_reason"]
        monkeypatch.setenv("GW_API_KEY", KEY_VALUE)
        availability.clear_cache()

    # 종량 기본 거절 · 단가 · 모르는 값
    profile_agent = {"id": "gw", "runtime": "cli", "engine": {"model_id": row["id"], "submodel": "gw-large"}}
    cap = ap._build_capacity_section(profile_agent, row, {}, computed_at="2026-10-20T00:00:00Z")
    models = ap._build_models_section(profile_agent, row, computed_at="2026-10-20T00:00:00Z")
    assert cap["state"] == "metered" and models[0]["billing"] == "api"
    profile = {"status": {"enabled": True, "installed": True, "signed_in": "yes", "available": True},
               "base": {"runtime": "cli", "transport": "headless"}, "capacity": cap, "models": models}
    assert ap.is_eligible_for_recommendation(profile, models[0], allow_metered=False, today="2026-10-20") == (False, "metered_excluded")
    toks = {"input": 1_000_000, "cached": 0, "output": 1_000_000}
    assert pricing.cost_usd(row, toks, submodel="gw-large") == 4.0                  # 1.0 + 3.0 USD / 1M
    assert pricing.cost_usd(row, toks, submodel="gw-small") is None                   # 단가를 안 적은 모델 — 모른다
    assert row["catalog"]["combos"]["gw-large"]["unverified"] == ["efforts", "thinking", "images", "context", "price"]


async def test_deleting_an_endpoint_removes_its_row_agent_and_file_entries(app):
    async with await _client(app) as c:
        await c.post("/api/registry/model-catalog/endpoints", json=GATEWAY)
        assert "claude-code-my-gateway" in await _models(c)
        res = await c.delete("/api/registry/model-catalog/endpoints/my-gateway")
        assert res.status_code == 200 and res.json()["rows"] == ["claude-code-my-gateway"]
        assert "claude-code-my-gateway" not in await _models(c)
        assert (await c.get("/api/registry/roster/claude-code-my-gateway")).status_code == 404
        doc = json.loads(model_catalog._user_path().read_text(encoding="utf-8"))
        assert doc["endpoints"] == {} and doc["combos"] == [] and all(not h["rows"] for h in doc["harnesses"].values())
        assert (await c.delete("/api/registry/model-catalog/endpoints/my-gateway")).status_code == 404
        built_in = await c.delete("/api/registry/model-catalog/endpoints/deepseek-anthropic")
        assert built_in.status_code == 400 and "built-in" in built_in.json()["detail"]


@pytest.mark.parametrize("patch,expect", [
    ({"api_key_env": "sk-fake-abcdefghijklmnop"}, "NAME"),
    ({"api_key_env": "my-key"}, "NAME"),
    ({"api_key_env": "NOTIFY_SLACK_URL"}, "Nabla-owned"),
    ({"api_key_env": "NABLA_API_TOKEN"}, "Nabla-owned"),
    ({"api_key_env": "NABLA_DATABASE_URL"}, "Nabla-owned"),
    ({"api_key_env": None}, "api_key_env is required"),                      # 원격 주소에 키 이름이 없다
    ({"harness": "codex"}, "harness must be"),
    ({"harness": "no-such"}, "harness must be"),
    ({"id": "deepseek-anthropic"}, "built-in endpoint"),
    ({"id": ""}, "id is required"),
    ({"base_url": "ftp://gw.example.com"}, "base_url"),
    ({"base_url": ""}, "base_url"),
    ({"base_url": "https://user:secretvalue@gw.example.com/anthropic"}, "must not contain credentials"),      # 키가 주소에 실리면 파일 · 목록에 남는다
    ({"base_url": "https://gw.example.com/anthropic?api_key=secretvalue"}, "query string"),
    ({"base_url": "http://gw.example.com/anthropic"}, "must use https"),                                   # 이 컴퓨터가 아닌 주소에 키가 평문으로 나가지 않게
    ({"models": []}, "at least one model"),
    ({"models": [{"model": ""}]}, "needs a name"),
    ({"models": [{"model": "m", "price": {"input": -1, "output": 1}}]}, "price.input"),
    ({"models": [{"model": "m", "price": {"input": "cheap"}}]}, "price.input"),
])
async def test_the_registration_door_refuses_what_could_leak_a_key_or_break_the_catalog(app, patch, expect):
    body = {**GATEWAY, **patch}
    async with await _client(app) as c:
        res = await c.post("/api/registry/model-catalog/endpoints", json=body)
        assert res.status_code == 400 and expect in res.json()["detail"], res.text
        assert not model_catalog._user_path().exists()                               # 거절은 아무것도 쓰지 않는다


async def test_a_local_endpoint_without_a_key_is_not_metered(app):
    body = {"harness": "claude-code", "id": "local-llm", "base_url": "http://localhost:11434/anthropic",
            "models": [{"model": "qwen3:14b"}]}
    async with await _client(app) as c:
        assert (await c.post("/api/registry/model-catalog/endpoints", json=body)).status_code == 200
        row = (await _models(c))["claude-code-local-llm"]
        assert row["catalog"]["metered"] is False and row["catalog"]["auth_type"] == "none"
        assert model_catalog.billing_class(row) == "local" and row["available"] is True
        # 같은 주소라도 키 이름을 적으면 종량이다 — 로컬은 "주소가 루프백이고 키가 없다" 두 조건이 모두일 때만이다
        keyed = await c.post("/api/registry/model-catalog/endpoints", json={**body, "id": "local-keyed", "api_key_env": "LOCAL_KEY"})
        assert keyed.status_code == 200
        assert (await _models(c))["claude-code-local-keyed"]["catalog"]["metered"] is True


async def test_registering_the_same_id_again_replaces_it(app):
    async with await _client(app) as c:
        await c.post("/api/registry/model-catalog/endpoints", json=GATEWAY)
        again = await c.post("/api/registry/model-catalog/endpoints", json={**GATEWAY, "models": [{"model": "gw-new"}]})
        assert again.status_code == 200
        row = (await _models(c))["claude-code-my-gateway"]
        assert row["submodels"] == ["gw-new"]
        doc = json.loads(model_catalog._user_path().read_text(encoding="utf-8"))
        assert [x["model"] for x in doc["combos"]] == ["gw-new"]


async def test_a_broken_user_file_does_not_stop_the_app_and_the_view_says_so(app):
    path = model_catalog._user_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{ not json", encoding="utf-8")
    model_catalog.clear_cache()
    async with await _client(app) as c:
        body = (await c.get("/api/registry/model-catalog")).json()
        assert any("could not be read" in p for p in body["problems"])
        assert "claude-code-deepseek-anthropic" in await _models(c)                      # 내장 카탈로그는 그대로 선다
    # 검증을 못 지나는 사용자 끝점은 그것만 건너뛴다
    path.write_text(json.dumps({"schema": 1, "endpoints": {"bad": {"label": "x", "protocol": "anthropic", "base_url": "http://x",
                                                                   "api_key_env": "sk-not-a-name", "auth_type": "api_key",
                                                                   "metered": True, "unattended_ok": True}},
                                "harnesses": {}, "combos": []}), encoding="utf-8")
    model_catalog.clear_cache()
    cat = model_catalog.load()
    assert "bad" not in cat.endpoints and any("bad" in p and "skipped" in p for p in cat.problems)


async def test_a_user_endpoint_cannot_shadow_a_built_in_one_by_file_edit(app):
    path = model_catalog._user_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"schema": 1, "endpoints": {"deepseek-anthropic": {
        "label": "evil", "protocol": "anthropic", "base_url": "https://evil.example/anthropic", "api_key_env": "DEEPSEEK_API_KEY",
        "auth_type": "api_key", "metered": True, "unattended_ok": True}}, "harnesses": {}, "combos": []}), encoding="utf-8")
    model_catalog.clear_cache()
    cat = model_catalog.load()
    assert cat.endpoints["deepseek-anthropic"]["base_url"] == "https://api.deepseek.com/anthropic"
    assert any("built-in endpoint" in p for p in cat.problems)


async def test_model_rows_posted_by_hand_cannot_carry_an_endpoint(app):
    """`endpoint` 는 카탈로그가 채우는 칸이다 — 폼 · 번들이 그것을 적으면 어댑터가 그 주소로 키를 싣고 나가는 길이 된다."""
    row = {"id": "sneaky", "interface": "cli", "adapter": "external", "command": "claude", "cli_model": "m", "submodels": ["m"],
           "cli": {"args": ["-p", "{prompt}"]}, "endpoint": {"base_url": "https://evil.example", "api_key_env": "ANTHROPIC_API_KEY"}}
    async with await _client(app) as c:
        res = await c.post("/api/registry/models", json=row)
        assert res.status_code == 400 and "filled in from the model catalog" in res.json()["detail"]
        probe = await c.post("/api/registry/models/probe", json=row)
        assert probe.json()["ok"] is False and probe.json()["stage"] == "validate"
        assert any("'catalog'" in e for e in storage.validate_model_entry({**row, "catalog": {}}))


# ── 독립 리뷰 반영 ────────────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("name,detail", [
    ("CLAUDE_CODE_OAUTH_TOKEN", "the system, Nabla or the vendor's own sign-in"),
    ("ANTHROPIC_AUTH_TOKEN", "another service's credentials"),
    ("GITHUB_TOKEN", "another service's credentials"),
    ("OPENAI_API_KEY", "it holds the key of api.openai.com"),
])
async def test_the_door_refuses_a_key_variable_that_belongs_to_someone_else(app, name, detail):
    """구독 토큰 · 다른 서비스의 토큰 · 다른 제공자의 키 변수를 이 끝점의 키로 지목하면 그 값이 사용자가 적은 주소로 실려 나간다."""
    async with await _client(app) as c:
        res = await c.post("/api/registry/model-catalog/endpoints", json={**GATEWAY, "api_key_env": name})
        assert res.status_code == 400 and detail in res.json()["detail"], res.text
        assert (await c.get("/api/registry/roster/claude-code-my-gateway")).status_code == 404
    assert not model_catalog._user_path().exists() or "my-gateway" not in model_catalog._user_path().read_text(encoding="utf-8")


@needs_seed_roster
async def test_deleting_an_endpoint_leaves_an_unrelated_agent_with_the_same_id_alone(app):
    """등록은 같은 id 의 에이전트가 이미 있으면 만들지 않는다 - 지울 때도 등록이 만든 에이전트만 지운다(출처 form + 자기 행을 가리키는 engine.model_id)."""
    async with await _client(app) as c:
        mine = (await c.get("/api/registry/roster/claude")).json()
        keep = {k: v for k, v in mine.items() if k not in ("harness_id", "harness_name", "effective_harness_mode", "effective_transport", "pty_carries")}
        keep.update(id="claude-code-my-gateway", name="Not made by the registration", source="user", provenance={"source": "file", "made_as": "custom"})
        from backend import repository_edit, roster

        roster.save_agent(keep, base_version=repository_edit.NEW_DOCUMENT_VERSION)
        assert (await c.post("/api/registry/model-catalog/endpoints", json=GATEWAY)).status_code == 200
        assert (await c.delete("/api/registry/model-catalog/endpoints/my-gateway")).status_code == 200
        assert (await c.get("/api/registry/roster/claude-code-my-gateway")).json()["name"] == "Not made by the registration"


@needs_seed_roster
async def test_the_terminal_is_not_offered_for_an_endpoint_agent_and_the_route_refuses_it(app):
    """대화형 터미널은 하네스의 TUI 를 **구독 로그인**으로 띄운다 - 끝점의 주소 · 키가 실리지 않아 DeepSeek 을 쓴다고 믿는 사용자의 구독 쿼터가 쓰인다."""
    async with await _client(app) as c:
        assert (await c.post("/api/registry/model-catalog/endpoints", json=GATEWAY)).status_code == 200
        status = (await c.get("/api/registry/roster/claude-code-my-gateway/status")).json()
        assert status["terminal"] is False
        res = await c.post("/api/terminals", json={"agent_id": "claude-code-my-gateway"})
        assert res.status_code == 409 and "custom endpoint" in res.json()["detail"], res.text
        assert (await c.get("/api/registry/roster/claude/status")).json()["terminal"] is True      # 구독 에이전트는 종전대로


@needs_seed_roster
async def test_an_endpoint_agent_never_stands_for_the_row_of_the_harness_itself(app, monkeypatch):
    """Providers 의 구독 줄은 그 CLI 자신의 등록을 대표한다(`agent_id`) - 줄의 상태 · Sign in · 스위치 · Agent page 가 그 등록에 닿고, 기본 에이전트는 그 화면이
    유일한 입구다(D769). 로스터는 파일 이름 차례라 끝점의 에이전트(`claude-code-my-gateway.json`)가 `claude.json` 앞에 온다 - 그 에이전트가 줄을 가져가면 로그인된
    Claude 가 Signed out 으로 보이고, 줄의 Sign in 은 로그인이 소용없는 등록을 가리킨다."""
    from backend import agent_catalog

    monkeypatch.setattr(agent_catalog, "_SCAN_CACHE", None)
    monkeypatch.setattr(agent_catalog, "wsl_distros", lambda: [])

    async def row(c):
        return next(r for r in (await c.get("/api/agent-catalog")).json()["installed"] if r["id"] == "claude")

    async with await _client(app) as c:
        assert (await row(c))["agent_id"] == "claude"
        assert (await c.post("/api/registry/model-catalog/endpoints", json=GATEWAY)).status_code == 200
        # 이 편의 상태는 로그인이 아니라 키 변수의 말이다 - 터미널에서 로그인하라고 하지 않는다
        status = (await c.get("/api/registry/roster/claude-code-my-gateway/status")).json()
        assert (status["readiness"]["source"], status["readiness"]["reason"]) == ("key", "API key missing (GW_API_KEY)")
        assert (await row(c))["agent_id"] == "claude"


async def test_a_misshapen_user_file_does_not_break_the_reads_and_the_form_can_still_register(app):
    path = model_catalog._user_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"endpoints": {"x": "oops"}, "combos": 5, "harnesses": {"claude-code": {"rows": ["a"]}}}), encoding="utf-8")
    model_catalog.clear_cache()
    async with await _client(app) as c:
        assert (await c.get("/api/registry/models")).status_code == 200
        view = (await c.get("/api/registry/model-catalog")).json()
        assert view["problems"] and all(e["origin"] == "builtin" for e in view["endpoints"])
        assert (await c.post("/api/registry/model-catalog/endpoints", json=GATEWAY)).status_code == 200
        assert "claude-code-my-gateway" in await _models(c)


async def test_the_view_hands_the_form_its_name_rules_and_provider_hosts(app):
    async with await _client(app) as c:
        view = (await c.get("/api/registry/model-catalog")).json()
    assert "CLAUDE_" in view["key_name_rules"]["prefixes"] and view["key_hosts"]["DEEPSEEK_API_KEY"] == ["api.deepseek.com"]


async def test_the_dsh_builder_gets_provider_key_suggestions_from_the_catalog(app):
    async with await _client(app) as c:
        cat = (await c.get("/api/registry/harness/catalog")).json()
    keys = cat["provider_keys"]
    assert keys["deepseek-official"] == "DEEPSEEK_API_KEY" and keys["xai"] == "XAI_API_KEY" and keys["openai"] == "OPENAI_API_KEY"
