"""모델·강도 다이얼이 서버에서 지나는 문 — 로스터 에이전트의 강도 게이트, Del 의 실행체 후보 목록, 설정의 고정값 검사.

실 registry 사본 위에서 부르고, 실행은 시작하지 않은 채 러너에 넘어가는 구조만 잡는다. 로스터 에이전트 하나는 노드 하나 run(`POST /api/runs` 의 `agent`,
D651 3단계 - 채팅 턴의 로스터 갈래가 하던 검사 그대로)으로 잰다. Nabla 실행기 위의 Del 설계 턴(실행체 고르기 · 제작 턴)은 채팅 턴과 함께 D651 3단계에
걷혔다 - Del 은 채팅 엔진에서만 돈다.
"""
from __future__ import annotations

import json
import shutil

import pytest
from httpx import ASGITransport, AsyncClient

from backend import availability, harness_catalog, model_discovery, runs_api, storage
from backend.executor.adapters import guards_plan
from backend.main import RunManager, create_app
from _paths import REPO_ROOT
from backend.optional_modules import lazy
from _optional import needs, needs_seed_roster

# Del 은 공개판에 없다(F5) - 이름만 쥐고 처음 쓸 때 읽는다. 그 이름을 쓰는 시험은 `needs` 로 Del 없는 설치에서 빠진다(D663)
platform_agents = lazy("backend.platform_agents")


PIN = {"agent_id": "deepseek-v4-flash", "model_id": "deepseek-api", "submodel": "deepseek-flash", "effort": None}


REVIEWER = {"id": "reviewer_terra", "name": "Reviewer fixture", "description": "Test agent bound to codex terra.",
            "runtime": "cli", "engine": {"model_id": "codex", "submodel": "gpt-5.6-terra"},
            "harness": {"effort": "medium", "mcp": []}, "harness_mode": "isolated", "transport": "headless",
            "capabilities": {"agentic": True, "workspace": "optional"}, "source": "user"}


@pytest.fixture
def started(tmp_path, monkeypatch):
    """registry 사본 · mock 어댑터 · 시작 가로채기 — 러너에 넘어간 (구조, 인자)를 순서대로 담는다.

    사본의 Del 고정값은 여기서 정한다(추적되는 설정 파일의 값이 바뀌어도 테스트가 흔들리지 않게).
    """
    shutil.copytree(REPO_ROOT / "registry", tmp_path / "registry")
    # codex 의 terra 에 묶인 격리 에이전트 — 옛 출하 시드(Research Reviewer Demo)가 D198 로 빠져 시험이 제 것을 둔다
    (tmp_path / "registry" / "roster" / "reviewer_terra.json").write_text(json.dumps(REVIEWER), encoding="utf-8")
    settings = tmp_path / "registry" / "settings.json"
    doc = json.loads(settings.read_text(encoding="utf-8")) if settings.is_file() else {}
    doc["platform_agents"] = {"del": dict(PIN)}
    settings.write_text(json.dumps(doc), encoding="utf-8")
    monkeypatch.setattr(storage, "root", lambda: tmp_path)
    monkeypatch.setattr(storage, "registry_dir", lambda: tmp_path / "registry")
    monkeypatch.setattr(storage, "structures_dir", lambda: tmp_path / "structures")
    monkeypatch.setattr(storage, "runs_dir", lambda: tmp_path / "runs")
    monkeypatch.setenv("NABLA_MOCK", "1")
    seen: list[dict] = []

    def start(self, struct, query, mode, **kwargs):
        seen.append({"struct": struct, "kwargs": kwargs})
        return kwargs["run_id"]

    monkeypatch.setattr(RunManager, "start", start)
    return seen


@pytest.fixture
def codex_cache(tmp_path, monkeypatch):
    """codex 가 로컬 캐시에 적는 모델별 강도 — terra 는 max 까지 받는다(목록 조회의 발견이 얹는다)."""
    def levels(*names):
        return [{"effort": name} for name in names]

    cache = {"fetched_at": "2026-09-29T00:00:00Z", "models": [
        {"slug": "gpt-5.6-terra", "priority": 1,
         "supported_reasoning_levels": levels("low", "medium", "high", "xhigh", "max", "ultra")},
        {"slug": "gpt-5.5", "priority": 2, "supported_reasoning_levels": levels("low", "medium", "high", "xhigh")}]}
    path = tmp_path / "codex-home" / "models_cache.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps(cache), encoding="utf-8")
    monkeypatch.setattr(model_discovery, "_codex_cache_paths", lambda: [path])
    model_discovery.clear_cache()


@pytest.fixture
def connected(monkeypatch):
    """Del 의 후보가 이 기계의 PATH·로그인 파일과 무관하게 전부 연결된 것으로 — 가짜 키는 호출되지 않는다(시작을 가로챈다)."""
    monkeypatch.setattr(harness_catalog, "installed_path", lambda command: f"/bin/{command}")
    monkeypatch.setattr(availability, "login_evidence", lambda entry, **_kw: (True, "auth_file"))
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-fake-for-tests")


async def _agent_run(agent, **run):
    """노드 하나 run — `agent` 는 노드의 칸, `run` 은 run 의 칸(권한 · 네트워크 …)이다."""
    async with AsyncClient(transport=ASGITransport(app=create_app()), base_url="http://test") as client:
        return await client.post("/api/runs", json={"query": "hello", "agent": agent, **run})


def _node(seen):
    return seen[-1]["struct"]["graph"]["nodes"][0]


# ── 로스터 에이전트 — 요청이 고른 강도는 노드가 실제로 도는 모델이 받는 값이어야 한다 ──────────────
@needs_seed_roster
async def test_a_roster_agent_runs_an_effort_its_model_takes(started, codex_cache):
    response = await _agent_run({"id": "claude", "effort": "ultracode"})              # 동적 워크플로도 강도 축의 값이다
    assert response.status_code == 200, response.text
    assert _node(started)["effort"] == "ultracode"
    picked = {"id": "codex", "submodel": "gpt-5.6-terra"}
    response = await _agent_run({"id": "codex", "model": picked, "effort": "max"})
    assert response.status_code == 200, response.text
    assert _node(started)["model"] == picked and _node(started)["effort"] == "max"


@pytest.mark.parametrize("body,detail", [
    ({"id": "claude", "model": {"id": "claude-code", "submodel": "claude-haiku-4-5"}, "effort": "ultracode"},
     "Model 'claude-code' does not support effort 'ultracode' (this model takes no reasoning effort)"),
    # CLI 자기 설정을 고른(engine.model_source: "cli") codex 는 submodel 없이 벤더 설정으로 돈다 — 엔트리 목록이 근거라 max 는 없다
    ({"id": "codex-own", "effort": "max"},
     "Model 'codex' does not support effort 'max' (supported: low, medium, high, xhigh)"),
    # agy 는 강도를 모델 이름에 싣는다 — CLI 자기 설정이면 모델을 안 실으니 강도를 보낼 자리가 없다
    ({"id": "agy-own", "effort": "low"},
     "Model 'antigravity' does not support effort 'low' (this model takes no reasoning effort)"),
])
@needs_seed_roster
async def test_a_roster_agent_refuses_an_effort_its_model_lacks(started, codex_cache, tmp_path, body, detail):
    for base in ("codex", "agy"):
        _own_setting_copy(tmp_path, base)
    response = await _agent_run(body)
    assert response.status_code == 400 and response.json()["detail"] == detail
    assert started == []


def _own_setting_copy(tmp_path, base: str) -> None:
    """사본 로스터에 그 에이전트의 'CLI 자기 설정' 판(`<id>-own`)을 하나 더 둔다 — 카탈로그 기본을 싣지 않는다."""
    roster_dir = tmp_path / "registry" / "roster"
    doc = json.loads((roster_dir / f"{base}.json").read_text(encoding="utf-8"))
    doc.update(id=f"{base}-own", name=f"{base} (own setting)", engine={**doc["engine"], "model_source": "cli"})
    (roster_dir / f"{base}-own.json").write_text(json.dumps(doc), encoding="utf-8")


@needs_seed_roster
async def test_an_inherit_agents_catalog_default_is_the_gate_basis(started, codex_cache):
    """상속 에이전트가 모델을 안 고르면 평탄화가 카탈로그 기본을 채우고(ux02-default-model), 게이트는 그 모델의 목록으로 잰다."""
    response = await _agent_run({"id": "codex", "effort": "max"})                  # 기본 gpt-6.3-astra 의 선언 목록이 max 를 준다(엔트리 목록에는 없다)
    assert response.status_code == 200, response.text
    assert _node(started)["model"] == {"id": "codex", "submodel": "gpt-6.3-astra"} and _node(started)["effort"] == "max"
    # persistent 는 그 모델만 받는 강도다(2026-12-13) - 기본 모델에서는 지나가고, 받지 않는 모델에서는 그 모델의 목록으로 거절한다
    response = await _agent_run({"id": "codex", "effort": "persistent"})
    assert response.status_code == 200, response.text
    assert _node(started)["effort"] == "persistent"
    other = await _agent_run({"id": "codex", "model": {"id": "codex", "submodel": "gpt-6.2-sol"}, "effort": "persistent"})
    assert other.status_code == 400 and other.json()["detail"].endswith("(supported: low, medium, high, xhigh, max, ultra)"), other.text
    # Codex 는 미지원 none 을 받지 않는다 — 기본 모델(gpt-6.3-astra)도 그대로 거절한다
    refused_default = await _agent_run({"id": "codex", "effort": "none"})
    assert refused_default.status_code == 400 and refused_default.json()["detail"].endswith("(supported: low, medium, high, xhigh, max, ultra, persistent)"), refused_default.text
    # 다른 모델(gpt-6.1-sol)도 그 모델의 목록으로 거절한다
    refused = await _agent_run({"id": "codex", "model": {"id": "codex", "submodel": "gpt-6.1-sol"}, "effort": "none"})
    assert refused.status_code == 400 and refused.json()["detail"].endswith("(supported: low, medium, high, xhigh, max, ultra)"), refused.text
    # 옛 기본(gpt-6.1-sol)을 적어 둔 노드는 그대로 돈다 - 새 기본으로 바꿔치지 않는다
    kept = await _agent_run({"id": "codex", "model": {"id": "codex", "submodel": "gpt-6.1-sol"}, "effort": "ultra"})
    assert kept.status_code == 200, kept.text
    assert _node(started)["model"] == {"id": "codex", "submodel": "gpt-6.1-sol"} and _node(started)["effort"] == "ultra"
    response = await _agent_run({"id": "agy", "effort": "low"})                    # 기본(Gemini 4 Hydrogen)의 Low 변형
    assert response.status_code == 200, response.text
    assert _node(started)["model"] == {"id": "antigravity", "submodel": "Gemini 4 Hydrogen"} and _node(started)["effort"] == "low"


@needs_seed_roster
async def test_the_gate_reads_the_node_that_runs(started):
    """판정은 평탄화 뒤의 노드다 — 요청의 하네스 모드와 로스터의 engine.submodel 이 기준을 바꾼다."""
    response = await _agent_run({"id": "agy", "harness_mode": "isolated", "effort": "low"})
    assert response.status_code == 200, response.text          # 격리 모드는 카탈로그 기본(Gemini 3.8 Flash)의 강도를 받는다
    assert _node(started)["harness_mode"] == "isolated" and _node(started)["effort"] == "low"
    # reviewer_terra 는 codex 의 terra 에 묶여 있다 — 발견 캐시가 없으면 terra 의 목록은 카탈로그가 그 조합에 적은 목록이다
    response = await _agent_run({"id": "reviewer_terra", "effort": "minimal"})
    assert response.status_code == 400 and "(supported: low, medium, high, xhigh, max, ultra)" in response.json()["detail"]


@needs_seed_roster
async def test_an_engine_submodel_is_the_basis_when_nothing_is_picked(started, codex_cache, tmp_path):
    response = await _agent_run({"id": "reviewer_terra", "effort": "max"})
    assert response.status_code == 200, response.text                 # 발견 캐시가 terra 에 max 를 준다
    assert _node(started)["model"] == {"id": "codex", "submodel": "gpt-5.6-terra"}
    # 상속 모드 에이전트가 자기 engine 에 변형을 적었으면 그 변형의 목록이다(엔트리 목록이 아니다) — 고른 변형이 그것을 이긴다.
    # haiku-4-5 는 강도 인자를 받지 않아(빈 목록) 엔트리 목록에 있는 max 도 거절된다
    doc = json.loads((tmp_path / "registry" / "roster" / "claude.json").read_text(encoding="utf-8"))
    doc.update(id="haiku-helper", name="Haiku helper", engine={**doc["engine"], "submodel": "claude-haiku-4-5"})
    (tmp_path / "registry" / "roster" / "haiku-helper.json").write_text(json.dumps(doc), encoding="utf-8")
    refused = await _agent_run({"id": "haiku-helper", "effort": "ultracode"})
    assert refused.status_code == 400 and refused.json()["detail"].endswith("(this model takes no reasoning effort)")
    refused = await _agent_run({"id": "haiku-helper", "effort": "max"})
    assert refused.status_code == 400 and refused.json()["detail"].endswith("(this model takes no reasoning effort)")
    picked = await _agent_run({"id": "haiku-helper", "effort": "ultracode",
                               "model": {"id": "claude-code", "submodel": "claude-sonnet-5"}})
    assert picked.status_code == 200, picked.text


@needs_seed_roster
async def test_an_omitted_or_blank_effort_is_not_gated_and_the_catalog_is_read_once(started, monkeypatch):
    calls = []
    real = storage.list_models

    def counted():
        calls.append(1)
        return real()

    monkeypatch.setattr(storage, "list_models", counted)
    for agent in ({"id": "claude"}, {"id": "claude", "effort": "   "}):
        calls.clear()
        response = await _agent_run(agent)
        assert response.status_code == 200, response.text
        # 공백뿐인 강도는 고르지 않은 것이다 — 그래서 상속 claude 는 카탈로그 기본 짝(Opus 5.6 · medium)으로 돈다(ux02-default-model)
        assert _node(started)["effort"] == "medium"
        assert _node(started)["model"] == {"id": "claude-code", "submodel": "claude-opus-5-6"}
        assert len(calls) == 1                                 # 실행 시작이 읽는 한 번뿐 — 기본은 원본 카탈로그에서 읽는다
    calls.clear()
    assert (await _agent_run({"id": "claude", "effort": "high"})).status_code == 200
    assert len(calls) == 1                                     # 게이트가 읽은 목록을 실행 시작이 다시 쓴다


@needs_seed_roster
async def test_a_model_missing_from_the_catalog_read_is_not_judged(started, monkeypatch):
    monkeypatch.setattr(storage, "list_models", lambda: [])
    response = await _agent_run({"id": "claude", "effort": "any-level"})
    assert response.status_code == 200, response.text
    assert runs_api._solo_effort_problem(started[-1]["struct"], "any-level", []) is None


@needs_seed_roster
async def test_a_roster_agent_run_hands_the_callers_network_choice_to_the_node_and_the_run(started):
    """노드 하나 run 은 노드의 `network`(`agent.network`)를 노드에, run 의 `network` 를 run 에 싣는다(거짓 포함) - 원시 모델 갈래의 짝 시험은 `test_research_surfaces.py`."""
    response = await _agent_run({"id": "claude", "network": False}, network=False)
    assert response.status_code == 200, response.text
    assert _node(started)["network"] is False and started[-1]["kwargs"]["network"] is False
    node_only = await _agent_run({"id": "claude", "network": False})
    assert node_only.status_code == 200, node_only.text
    assert _node(started)["network"] is False and started[-1]["kwargs"]["network"] is None


# ── Del 의 실행체 후보 — Inbox 의 계획 카드가 근거를 읽는 목록(`GET …/candidates`) ─────────────────────────
@needs("backend.platform_agents")
async def test_the_candidates_carry_the_effort_picker_fields(started, connected):
    async with AsyncClient(transport=ASGITransport(app=create_app()), base_url="http://test") as client:
        rows = (await client.get("/api/platform-agents/del/candidates")).json()["candidates"]
    assert rows and all({"default_effort", "long_running", "effort_aliases"} <= set(row) for row in rows)
    deepseek = [row for row in rows if row["model"]["id"] == "deepseek-api"]
    assert deepseek and all(row["effort_aliases"] == {"minimal": "low", "medium": "high", "xhigh": "high"}
                            and row["default_effort"] == "low" and row["long_running"] is False for row in deepseek)
    assert all(row["effort_aliases"] == {} for row in rows if row["model"]["id"] != "deepseek-api")


@needs("backend.platform_agents")
async def test_the_candidates_say_which_executors_only_ask_for_plan(started, connected):
    """외부 argv 에이전트(자기 프로필로 돈다)는 설계 턴의 plan 을 프롬프트로만 부탁한다 — 행이 그것을 말하고(어댑터 선언
    `guards_plan` 그대로 — plan 을 어댑터가 걸고 격리 모드가 정말 격리하는가), 적응 배정은 그런 행을 고르지 않는다.
    사람이 고르는 픽커에는 남는다."""
    async with AsyncClient(transport=ASGITransport(app=create_app()), base_url="http://test") as client:
        rows = (await client.get("/api/platform-agents/del/candidates")).json()["candidates"]
    catalog = {m["id"]: m for m in json.loads((storage.registry_dir() / "models.json").read_text(encoding="utf-8"))}
    for row in rows:
        assert row["enforces_plan"] is guards_plan(catalog[row["model"]["id"]]), row["agent_id"]
    asking = {row["agent_id"] for row in rows if not row["enforces_plan"]}
    assert asking and "hermes" in asking                               # registry 의 외부 에이전트(hermes 등)
    assert not asking & {row["agent_id"] for row in platform_agents._chat_pool(rows)}


# ── 설정의 고정값 — 저장 전에 네 키로 맞추고, 그 모델이 못 받는 강도는 400 ─────────────────────
async def _put_settings(body):
    async with AsyncClient(transport=ASGITransport(app=create_app()), base_url="http://test") as client:
        return await client.put("/api/settings", json=body)


def _saved(tmp_path):
    return json.loads((tmp_path / "registry" / "settings.json").read_text(encoding="utf-8"))


@needs("backend.platform_agents")
async def test_a_partial_pin_is_saved_as_four_keys(started, tmp_path):
    # D673 - Del 의 고정값은 고정 모델(매니페스트의 첫 선호) 그대로일 때만 받는다
    response = await _put_settings({"platform_agents": {"del": {"agent_id": "openrouter", "model_id": "openrouter-api", "submodel": "openai/gpt-6-luna",
                                                                "extra": 1}}})
    assert response.status_code == 200, response.text
    pin = {"agent_id": "openrouter", "model_id": "openrouter-api", "submodel": "openai/gpt-6-luna", "effort": None}
    assert response.json()["platform_agents"]["del"] == pin == _saved(tmp_path)["platform_agents"]["del"]


@needs("backend.platform_agents")
@pytest.mark.parametrize("patch,detail", [
    ({"del": {"agent_id": "codex", "model_id": "codex", "submodel": "gpt-5.6-terra", "effort": "minimal"}},
     "Del's model is fixed. Del runs on GPT-6 Luna (OpenRouter), and nobody can change its model or effort"),
    ({"del": {"agent_id": ["codex"]}}, "platform_agents.del.agent_id must be a string or null"),
    ("codex", "platform_agents must be an object"),
])
async def test_a_bad_pin_is_refused_and_nothing_is_written(started, tmp_path, patch, detail):
    before = (tmp_path / "registry" / "settings.json").read_bytes()
    response = await _put_settings({"platform_agents": patch})
    assert response.status_code == 400 and response.json()["detail"] == detail
    assert (tmp_path / "registry" / "settings.json").read_bytes() == before


@needs("backend.platform_agents")
async def test_a_pin_to_an_unconnected_model_is_accepted_and_the_legacy_slot_stays(started, tmp_path, monkeypatch):
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)         # 지금 끊긴 모델도 고정할 수 있다(D673 - Del 의 고정 모델 그대로만)
    doc = _saved(tmp_path)
    legacy = {"agent_id": "claude", "model_id": "claude-code", "submodel": None, "effort": None}
    doc["platform_agents"]["nabla"] = legacy
    (tmp_path / "registry" / "settings.json").write_text(json.dumps(doc), encoding="utf-8")
    pin = {"agent_id": "openrouter", "model_id": "openrouter-api", "submodel": "openai/gpt-6-luna", "effort": None}
    response = await _put_settings({"platform_agents": {"del": pin}})
    assert response.status_code == 200, response.text
    assert _saved(tmp_path)["platform_agents"] == {"del": pin, "nabla": legacy}


@pytest.mark.parametrize("body", [{"platform_agents": {"del": {"agent_id": "codex"}}}, {"design_assistant": {"enabled": True}}],
                         ids=["pin", "turn-on"])
async def test_without_del_a_pin_or_turning_del_on_is_refused_before_anything_is_written(started, tmp_path, monkeypatch, body):
    """Del 이 없는 설치(공개판, F5 · D663)는 Del 의 고정값과 켜기를 받을 곳이 없다 - 500 대신 그렇다고 말하는 400 이고, 설정 파일은 그대로다."""
    from backend import optional_modules

    if "design_assistant" in body and "design_assistant" in storage.app_settings():
        storage.save_app_settings({"design_assistant": {"enabled": False}})       # 꺼진 Del 을 켜는 요청이어야 한다(Del 이 있는 설치의 절)
    real = optional_modules.present
    monkeypatch.setattr(optional_modules, "present", lambda name: False if name == "backend.platform_agents" else real(name))
    path = tmp_path / "registry" / "settings.json"
    before = path.read_bytes() if path.is_file() else None
    response = await _put_settings(body)
    assert response.status_code == 400 and response.json()["detail"] == "Del is not available in this build of Nabla"
    assert (path.read_bytes() if path.is_file() else None) == before


@needs("backend.platform_agents")
async def test_settings_without_pins_skip_the_pin_check(started, monkeypatch):
    def forbidden(*_a, **_kw):
        raise AssertionError("check_pins runs only when the body carries platform_agents")

    monkeypatch.setattr(platform_agents, "check_pins", forbidden)
    response = await _put_settings({"model_fallback": {"enabled": False}})
    assert response.status_code == 200 and response.json()["model_fallback"]["enabled"] is False
