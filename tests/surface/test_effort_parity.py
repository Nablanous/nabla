"""세 구현의 강도 규칙과 Del 픽커가 **실제 서버 출력**으로 같은 답을 내는가 — 서버·CLI 채팅·웹 Chat 의 교차 계약.

같은 규칙이 세 벌 있다: 서버(`backend/single.py` 의 `effort_basis`·`allowed_efforts`, 로스터 에이전트 run 의 게이트, Del 고정값의
검사), CLI 채팅(`backend/tui/model.py`), 웹 Chat(`frontend/src/lib/chatModel.js`). 무엇을 보이고
무엇을 싣는지는 화면마다 다르지만 어떤 강도가 받아들여지는지는 서버가 정한다. 손으로 쓴 행으로만 재면 픽스처가 서버와 조용히
갈라질 수 있어서, 여기서는 registry 사본 위의 서버가 실제로 내는 것 — `GET /api/registry/roster`·`/api/registry/models`·
`/api/platform-agents/del/candidates` — 을 그대로 두 클라이언트에 먹이고, 클라이언트가 만든 요청 본문을 다시 서버에 보낸다.

1. 규칙 표 — 서버 쪽 표(`tests/model/test_effort_basis.py` 의 CASES)·화면 쪽 표(`test_chat_model_logic.py` 의 BASIS_CASES)와
   engine.submodel 이 낀 자리를 파이썬·CLI·JS 가 같은 답으로 낸다.
2. 로스터 — registry 의 에이전트마다, 고를 수 있는 서브모델마다(안 고른 것 포함) CLI·웹의 강도 목록이 실행 게이트
   (`runs_api._solo_effort_problem` — 평탄화한 노드로 판정)의 목록과 같고, 두 클라이언트가 만든 본문이 같으며 서버를 통과한다. 서버 쪽은
   노드 하나 run(`POST /api/runs` 의 `agent`, D651 3단계 - 채팅 턴의 로스터 갈래와 같은 게이트)이다.
   codex 발견 캐시가 얹힌 카탈로그로 한 번 더 잰다(발견이 서브모델·라벨·강도를 더한다).
3. Del — 실제 후보 목록을 웹 화면이 읽어 로스터가 적은 서브모델로 좁히고, 설정의 고정값은 모든 후보 × 설정 화면이 보이는 강도가 서버의 검사를
   지난다. Nabla 실행기 위의 Del 설계 턴은 D651 3단계에 채팅 턴과 함께 걷혔다 - 웹 본문이 서버에서 그 턴으로 도는가를 재던 시험도 걷혔고, Del 은
   채팅 엔진에서만 돈다. 터미널 Chat 도 엔진 대화라 Del 의 후보 · 고정값을 고르지 않는다 - CLI 의 몫은 2 의 기본 에이전트 목록뿐이다.
4. DeepSeek — 픽커는 별칭을 숨기고 지금 값일 때만 보이며, 서버는 목록의 이름 일곱을 두 문(로스터 게이트 · 설정의
   고정값)에서 모두 받고 목록 밖의 ultra 는 거절한다.

JS 절반은 node 로 부른다 — node 가 없으면 그 테스트만 skip 이다(`NABLA_REQUIRE_FRONTEND_TOOLS` 가 있으면 실패).
실행은 시작하지 않는다(`RunManager.start` 를 가로채 구조만 잡는다). Del 후보는 이 기계의 PATH·로그인과 무관하게 연결된 것으로 둔다.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
from typing import Any

import pytest
from fastapi.testclient import TestClient

from backend import availability, harness_catalog, model_discovery, roster, run_prep, runs_api, single, storage
from backend.executor.adapters.isolation import harness_mode_of
from backend.main import RunManager, create_app
from backend.tui import model as M
from _paths import REPO_ROOT
from tests.model.test_effort_basis import API, CASES, CLI
from tests.surface.test_chat_model_logic import BASIS_CASES
from backend.optional_modules import lazy
from _optional import needs

# Del 은 공개판에 없다(F5) - 이름만 쥐고 처음 쓸 때 읽는다. 그 이름을 쓰는 시험은 `needs` 로 Del 없는 설치에서 빠진다(D663)
platform_agents = lazy("backend.platform_agents")

NODE = shutil.which("node")        # 픽스처가 무엇을 가로채기 전에 찾는다
CHAT_MODEL = REPO_ROOT / "frontend" / "src" / "lib" / "chatModel.js"
RUNNER = r"""
import { pathToFileURL } from 'node:url'
import { readFileSync } from 'node:fs'
const [modPath, callsPath] = process.argv.slice(2)
const mod = await import(pathToFileURL(modPath).href)
const calls = JSON.parse(readFileSync(callsPath, 'utf8'))
process.stdout.write(JSON.stringify(calls.map(([fn, args]) => mod[fn](...args) ?? null)))
"""
DEEPSEEK_NAMES = ["none", "minimal", "low", "medium", "high", "xhigh", "max"]
DEEPSEEK_ALIASES = {"minimal": "low", "medium": "high", "xhigh": "high"}
DEEPSEEK_PIN = {"agent_id": "deepseek-v4-flash", "model_id": "deepseek-api", "submodel": "deepseek-flash", "effort": None}
# codex 가 로컬 캐시에 적는 모델 — 레지스트리에 없는 변형 하나(라벨·강도 둘)까지 발견이 얹는다
CODEX_CACHE = {"fetched_at": "2026-09-29T00:00:00Z", "models": [
    {"slug": "gpt-5.6-terra", "priority": 1, "display_name": "GPT-5.6-Terra",
     "supported_reasoning_levels": [{"effort": e} for e in ("low", "medium", "high", "xhigh", "max", "ultra")]},
    {"slug": "gpt-5.5", "priority": 2, "supported_reasoning_levels": [{"effort": e} for e in ("low", "medium", "high")]},
    {"slug": "gpt-7-preview", "priority": 3, "display_name": "GPT-7 Preview",
     "supported_reasoning_levels": [{"effort": "low"}, {"effort": "high"}]}]}


def _js(tmp_path, calls: list[tuple[str, list[Any]]], name: str = "calls") -> list[Any]:
    """chatModel.js 의 함수를 차례로 부른 결과 — calls 는 (함수 이름, [인자…])."""
    if not NODE:
        stop = pytest.fail if os.environ.get("NABLA_REQUIRE_FRONTEND_TOOLS") else pytest.skip
        stop("node 가 PATH 에 없다 — 화면 쪽 판정은 node 로 부른다")
    runner = tmp_path / "parity.mjs"
    runner.write_text(RUNNER, encoding="utf-8")
    data = tmp_path / f"{name}.json"
    data.write_text(json.dumps([[fn, args] for fn, args in calls], ensure_ascii=False), encoding="utf-8")
    proc = subprocess.run([NODE, str(runner), str(CHAT_MODEL), str(data)], capture_output=True, text=True,
                          encoding="utf-8", timeout=120)
    assert proc.returncode == 0, proc.stderr[-2000:]
    return json.loads(proc.stdout)


# ── 1. 규칙 표 ─────────────────────────────────────────────────────────────────────────────────
# (이름, 엔트리, 고른 서브모델, 로스터 engine.submodel, 하네스 모드, 기준, 받는 강도). 서버·화면은 engine.submodel 을
# 부르는 쪽이 고른 것과 합쳐 넘기고, CLI 는 따로 받는다 — 합치는 순서(고른 것 > engine.submodel)까지 같은지 본다.
ENGINE_CASES = [
    ("an engine submodel is the basis when nothing is picked", CLI, None, "m-first", "inherit", "m-first", ["low"]),
    ("an engine submodel wins over the isolated running default", CLI, None, "m-first", "isolated", "m-first", ["low"]),
    ("a picked submodel wins over the engine submodel", CLI, "m-quiet", "m-first", "isolated", "m-quiet", []),
    ("an engine submodel without its own list reads the entry", API, None, "a-default", "inherit", "a-default",
     ["none", "low", "high"]),
]
TABLE = ([(c["name"], c["entry"], c["submodel"] or None, None, c["harness_mode"], c["basis"], c["allowed"]) for c in CASES]
         + [(what, entry, sub or None, None, mode, basis, levels) for what, entry, sub, mode, basis, levels in BASIS_CASES]
         + ENGINE_CASES)


def test_the_rule_table_gives_the_same_answers_in_python_and_the_cli():
    for name, entry, picked, engine, mode, basis, allowed in TABLE:
        sub = picked or engine
        assert (single.effort_basis(entry, sub, harness_mode=mode),
                single.allowed_efforts(entry, sub, harness_mode=mode)) == (basis, allowed), f"Python: {name}"
        info = M.model_info(entry)
        got = M.effort_basis(info, picked, engine_submodel=engine, harness_mode=mode)
        assert (got or None, M.allowed_efforts(info, got)) == (basis, allowed), f"CLI: {name}"


def test_the_rule_table_gives_the_same_answers_in_js(tmp_path):
    out = _js(tmp_path, [(fn, [entry, picked or engine or "", mode]) for _, entry, picked, engine, mode, _, _ in TABLE
                         for fn in ("effortBasis", "allowedEfforts")])
    for i, (name, *_, basis, allowed) in enumerate(TABLE):
        assert (out[2 * i] or None, out[2 * i + 1]) == (basis, allowed), f"JS: {name}"


# ── 실제 서버(registry 사본) ─────────────────────────────────────────────────────────────────
class Server:
    """registry 사본 위의 앱 하나 — 요청은 TestClient 로, 실행 시작은 가로채 구조만 남긴다."""

    def __init__(self, root, starts):
        self.root = root
        self.starts = starts
        self.http = TestClient(create_app())

    def get(self, path: str) -> Any:
        response = self.http.get(path)
        assert response.status_code == 200, (path, response.text)
        return response.json()

    def post(self, path: str, body: Any):
        return self.http.post(path, json=body)

    def put(self, path: str, body: Any):
        return self.http.put(path, json=body)

    def turn(self, body: dict[str, Any]) -> dict[str, Any]:
        """한 턴 — 200 이어야 하고, 답과 러너에 넘어간 solo 노드를 돌려준다. 로스터 에이전트의 본문(두 클라이언트가 짓는 `{agent_id, model?, effort?}`)은
        노드 하나 run(`POST /api/runs` 의 `agent`)으로 옮겨 싣는다."""
        before = len(self.starts)
        response = self.post(*self.route({"query": "hi", **body}))
        assert response.status_code == 200, (body, response.text)
        assert len(self.starts) == before + 1
        return {**response.json(), "node": self.starts[-1]["struct"]["graph"]["nodes"][0]}

    @staticmethod
    def route(body: dict[str, Any]) -> tuple[str, dict[str, Any]]:
        """턴 본문 → (길, 몸). 노드 하나 run 이 받지 않는 칸을 실은 로스터 본문은 여기서 빨갛다 - 옮겨 싣다가 칸을 조용히 버리지 않게."""
        rest = sorted(k for k in body if k not in ("query", "agent_id", "model", "effort"))
        assert not rest, f"a roster body carries fields an agent run does not take: {rest}"
        return "/api/runs", {"query": body["query"], "agent": {"id": body["agent_id"], **{k: body[k] for k in ("model", "effort") if k in body}}}

    def pin(self, pin: dict[str, Any] | None) -> None:
        """Del 의 고정값을 설정 라우트로 바꾼다(저장 전 검사를 지난다). None 이면 Auto."""
        body = pin or {"agent_id": None, "model_id": None, "submodel": None, "effort": None}
        response = self.put("/api/settings", {"platform_agents": {"del": body}})
        assert response.status_code == 200, response.text


@pytest.fixture
def server(tmp_path, monkeypatch):
    root = tmp_path / "root"
    shutil.copytree(REPO_ROOT / "registry", root / "registry")
    settings = root / "registry" / "settings.json"
    doc = json.loads(settings.read_text(encoding="utf-8")) if settings.is_file() else {}
    doc["platform_agents"] = {"del": dict(DEEPSEEK_PIN)}           # 추적되는 설정 파일의 값이 바뀌어도 흔들리지 않게
    settings.write_text(json.dumps(doc), encoding="utf-8")
    monkeypatch.setattr(storage, "root", lambda: root)
    monkeypatch.setattr(storage, "registry_dir", lambda: root / "registry")
    monkeypatch.setattr(storage, "structures_dir", lambda: root / "structures")
    monkeypatch.setattr(storage, "runs_dir", lambda: root / "runs")
    monkeypatch.setenv("NABLA_MOCK", "1")
    starts: list[dict[str, Any]] = []

    def start(self, struct, query, mode, **kwargs):
        starts.append({"struct": struct, "kwargs": kwargs})
        kwargs["reservation"].release()                            # 실행하지 않으니 자리를 바로 돌려준다
        return kwargs["run_id"]

    monkeypatch.setattr(RunManager, "start", start)
    # Del 후보는 이 기계의 PATH·로그인과 무관하게 연결된 것으로 — 이 모듈의 which 만 바꾼다(다른 호출은 그대로)
    monkeypatch.setattr(harness_catalog, "installed_path", lambda command: f"/bin/{command}")
    monkeypatch.setattr(availability, "login_evidence", lambda entry, **_kw: (True, "auth_file"))
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-fake-for-tests")   # 호출되지 않는다 — 시작을 가로챈다
    return Server(root, starts)


@pytest.fixture(params=["sealed", "codex-cache"])
def catalog(request, server, tmp_path, monkeypatch):
    """같은 서버의 두 카탈로그 — 발견이 막힌 것과, codex 캐시가 서브모델·라벨·강도를 얹은 것."""
    if request.param == "codex-cache":
        path = tmp_path / "codex-home" / "models_cache.json"
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps(CODEX_CACHE), encoding="utf-8")
        monkeypatch.setattr(model_discovery, "_codex_cache_paths", lambda: [path])
        model_discovery.clear_cache()
        codex = next(m for m in server.get("/api/registry/models") if m["id"] == "codex")
        assert "gpt-7-preview" in codex["submodels"]                  # 발견이 실제로 얹혔다(봉인된 쪽과 같은 것을 재지 않게)
    return server


# ── 2. 로스터 에이전트 ───────────────────────────────────────────────────────────────────────
def _roster_picks(server: Server):
    """(에이전트 줄, CLI 대상, 카탈로그 행, CLI ModelInfo, 고를 서브모델들) — 서버가 두 화면에 주는 목록 그대로."""
    agents = server.get("/api/registry/roster")
    models = server.get("/api/registry/models")
    by_id = {m["id"]: m for m in models}
    targets = {t.id: t for t in M.agents_from([], agents)}
    out = []
    for agent in agents:
        t = targets[agent["id"]]
        entry = by_id.get(t.model_key)
        info = M.model_info(entry)
        choices = M.submodel_choices(info, t.engine_submodels)
        # 안 골랐을 때 도는 것 — 로스터 · 카탈로그 기본(상속, ux02-default-model) · 격리 기본. 모르면 카탈로그가 적은 기본
        default = M.agent_submodel(info, t) or (info.running_default if info else "")
        listed = info is not None and any(s != default for s in choices)     # CLI /model 이 목록을 여는 조건
        out.append((agent, t, entry, info, choices if listed else []))
    return agents, models, out


def _gate_levels(models: list[dict[str, Any]], agent_id: str, model: dict[str, Any] | None) -> list[str]:
    """그 선택으로 서버가 실제로 돌릴 노드가 받는 강도 — 로스터 턴의 게이트가 보는 그대로(평탄화한 노드 · 목록 조회 행)."""
    struct = runs_api._agent_solo_structure(agent_id, roster.get_agent(agent_id), model=model)
    prep = run_prep.prepare_structure(struct)
    assert prep.ok, (agent_id, model, prep.detail())
    node = prep.structure["graph"]["nodes"][0]
    ref = node.get("model") or {}
    entry = next(m for m in models if m["id"] == ref.get("id"))
    levels = single.allowed_efforts(entry, ref.get("submodel"), harness_mode=harness_mode_of(node))
    for level in levels:                                   # 게이트 자체도 같은 목록이다 — 안은 통과, 밖은 거절
        assert runs_api._solo_effort_problem(prep.structure, level, models) is None, (agent_id, model, level)
    assert runs_api._solo_effort_problem(prep.structure, "not-a-level", models) == (
        f"Model '{ref['id']}' does not support effort 'not-a-level' ({single.levels_hint(levels)})")
    return levels


def _team_levels(models: list[dict[str, Any]], node: dict[str, Any]) -> list[str]:
    """Build 팀 안의 그 노드가 받는 강도 — 평탄화(overlay → `default_model.fill`)한 노드 · 목록 조회 행으로, 게이트와 같은 규칙."""
    from backend import composite

    struct = {"meta": {"id": "t", "name": "t"}, "graph": {"nodes": [dict(node)], "edges": [], "parallel_groups": [],
                                                          "final_output": node["id"]}, "policy": {}}
    flat = composite.resolve_agents(struct)["graph"]["nodes"][0]
    ref = flat.get("model") or {}
    entry = next(m for m in models if m["id"] == ref.get("id"))
    return single.allowed_efforts(entry, ref.get("submodel"), harness_mode=harness_mode_of(flat))


def _cli_body(t: M.Target, sub: str, effort: str | None) -> dict[str, Any]:
    """CLI 가 고른 모델 · 강도 → 서버 게이트에 싣는 본문(`Server.route` 가 노드 하나 run 으로 옮긴다). 터미널 Chat 은 같은 고른 것을 엔진 대화의 모델 · 강도로
    싣는다(D651 3단계, `backend/tui/model.py` 의 `thread_body`) - 여기서는 그 목록이 실행 게이트의 목록과 같은지 잰다."""
    return {"agent_id": t.id, **({"model": {"id": t.model_key, "submodel": sub}} if sub else {}), **({"effort": effort} if effort else {})}


def _own_effort(t: M.Target, info: M.ModelInfo | None, sub: str) -> str | None:
    """강도를 안 보낸 턴이 도는 강도 — 로스터 `harness.effort`(overlay), 카탈로그 기본 짝(평탄화의 `fill`), 없으면 None(벤더 기본).
    CLI 사본(`resolved_default`)으로 계산해 서버가 실제로 만든 노드와 비교한다 — 둘이 갈라지면 여기서 빨개진다."""
    return M.resolved_default(info, t, submodel=sub or None)["effort"] or None


@needs("backend.platform_agents")
def test_every_roster_pick_has_the_cli_effort_list_the_server_gate_takes(catalog):
    _, models, picks = _roster_picks(catalog)
    checked = 0
    for agent, t, entry, info, choices in picks:
        if info is None:
            continue                                        # 카탈로그 행이 없으면 CLI 도 고를 것이 없다
        for sub in ["", *choices]:
            levels = _gate_levels(models, agent["id"], {"id": t.model_key, "submodel": sub} if sub else None)
            basis = M.effort_basis(info, sub or None, engine_submodel=M.agent_submodel(info, t), harness_mode=t.harness_mode)
            assert M.allowed_efforts(info, basis) == levels, (agent["id"], sub)
            # CLI 가 그 선택으로 만드는 본문을 서버가 받는다 — 강도는 목록의 마지막 값(없으면 싣지 않는다)
            for effort in dict.fromkeys([None, levels[-1] if levels else None]):
                node = catalog.turn(_cli_body(t, sub, effort))["node"]
                assert node.get("effort") == (effort or _own_effort(t, info, sub)), (agent["id"], sub, effort)
                if sub:
                    assert node["model"] == {"id": t.model_key, "submodel": sub}
                if effort is None and levels:
                    # /effort 첫 줄이 말하는 강도가 그 턴의 강도다(로스터 강도 · 카탈로그 기본 짝 > 벤더 기본 > CLI 자기 설정)
                    own = node.get("effort")
                    assert M.own_effort_label(t, info, sub or None) == (
                        f"Agent's setting ({own})" if own else
                        f"{M.own_label(info)} ({info.vendor_default})" if info.vendor_default else M.own_label(info)),                         (agent["id"], sub)
            checked += 1
    assert checked >= 30                                    # registry 의 로스터 전량 × 서브모델(잰 날 2026-10-16, 36 — D198 가 출하 시드 셋을 걷기 전 45)


@needs("backend.platform_agents")
def test_every_roster_pick_has_the_web_effort_list_the_server_gate_takes(catalog, tmp_path):
    agents, models, picks = _roster_picks(catalog)
    calls, cases = [], []
    for agent, t, entry, info, choices in picks:
        calls += [("catalogEntry", [models, agent]), ("rosterSubmodels", [agent, entry]),
                  ("rosterChoices", [agent, entry, None])]
        cases.append(("agent", agent, t, entry, info, choices))
        if info is None:
            continue
        mode = agent.get("effective_harness_mode")
        own = M.agent_submodel(info, t) or ""                 # 안 골랐을 때 도는 서브모델(로스터 · 카탈로그 기본 · 격리 기본)
        for sub in ["", *choices]:
            levels = _gate_levels(models, agent["id"], {"id": t.model_key, "submodel": sub} if sub else None)
            effort = levels[-1] if levels else None
            pick = {**({"submodel": sub} if sub else {}), **({"effort": effort} if effort else {})}
            calls += [("allowedEfforts", [entry, sub or own, mode]), ("rosterChoices", [agent, entry, pick or None])]
            cases.append(("pick", agent, t, sub, levels, effort, info))
    out = iter(_js(tmp_path, calls))
    for case in cases:
        if case[0] == "agent":
            _, agent, t, entry, info, choices = case
            js_entry, js_subs, chips = next(out), next(out), next(out)
            assert js_entry == entry, agent["id"]                 # 행을 찾는 열쇠(engine.model_id, 없으면 에이전트 id)가 같다
            if info is None:
                assert (chips["model"]["visible"], chips["effort"]["visible"], chips["fields"]) == (False, False, {})
                continue
            # 모델 칩은 CLI 가 목록을 여는 때와 같은 때 보이고, 같은 서브모델을 같은 이름으로 보인다
            assert chips["model"]["visible"] == bool(choices), agent["id"]
            if choices:
                assert js_subs == choices, agent["id"]
                assert [o["value"] for o in chips["model"]["options"]] == ["", *choices]
                assert [o["label"] for o in chips["model"]["options"][1:]] == [info.label(s) for s in choices]
            if chips["effort"]["visible"]:                        # 고르지 않은 강도의 이름도 CLI 첫 줄과 같다
                assert chips["effort"]["options"][0]["label"] == M.own_effort_label(t, info), agent["id"]
            continue
        _, agent, t, sub, levels, effort, info = case
        js_levels, chips = next(out), next(out)
        assert js_levels == levels, (agent["id"], sub)
        aliases = (M.model_info(next(m for m in models if m["id"] == t.model_key)).aliases)
        shown = [o["value"] for o in chips["effort"]["options"][1:]] if chips["effort"]["visible"] else []
        assert chips["effort"]["visible"] == bool(levels), (agent["id"], sub)
        assert shown == M.visible_efforts(levels, aliases, effort), (agent["id"], sub)
        # 웹과 CLI 가 같은 선택으로 같은 본문을 만든다 — 그 본문을 서버가 받는다
        cli = _cli_body(t, sub, effort)
        assert chips["fields"] == {k: cli[k] for k in ("model", "effort") if k in cli}, (agent["id"], sub)
        node = catalog.turn({"agent_id": agent["id"], **chips["fields"]})["node"]
        assert node.get("effort") == (effort or _own_effort(t, info, sub))


@needs("backend.platform_agents")
def test_the_build_inspector_offers_the_efforts_the_server_gate_takes(catalog, tmp_path):
    """Build 인스펙터의 강도 목록(`nodeEfforts`)이 Ask with this role 이 지나는 게이트의 목록과 같다 — 노드가 모델을 안 적은
    자리(에이전트의 engine.submodel 이 얹힌다)와 고를 수 있는 서브모델마다. 인스펙터는 그 에이전트의 로스터 줄
    (`effective_harness_mode` · `engine`)과 카탈로그 행을 그대로 쓴다(D144 후속). 추적되는 로스터에는 engine.submodel 이 자기 강도
    목록을 가진 변형인 에이전트가 없어서(2026-09-29), 레지스트리 사본에 haiku 로 고정한 상속 claude 를 하나 더해 그 자리도 잰다."""
    roster_dir = catalog.root / "registry" / "roster"
    quick = json.loads((roster_dir / "claude.json").read_text(encoding="utf-8"))
    quick.update(id="quick-haiku", name="Quick Haiku", engine={**quick["engine"], "submodel": "claude-haiku-4-5"})
    (roster_dir / "quick-haiku.json").write_text(json.dumps(quick), encoding="utf-8")
    # 터미널 launch 가 모델을 싣지 않는 가족(codex)의 로스터 모델 — 팀 노드에서는 평탄화가 그 값을 뺀다(Design §18 의 1)
    # (terra 는 발견 캐시에서 엔트리와 다른 강도 목록을 가져 — 화면이 그 값을 남기면 목록이 갈라져 여기서 빨개진다)
    terra = json.loads((roster_dir / "codex.json").read_text(encoding="utf-8"))
    # 다른 id 의 사본은 하네스 카탈로그에서 id 로 안 찾혀 기본 전송로가 headless 다 — 터미널을 명시한다
    terra.update(id="quick-terra", name="Quick Terra", engine={**terra["engine"], "submodel": "gpt-5.6-terra"}, transport="pty")
    (roster_dir / "quick-terra.json").write_text(json.dumps(terra), encoding="utf-8")
    _, models, picks = _roster_picks(catalog)
    assert {"quick-haiku", "quick-terra"} <= {agent["id"] for agent, *_ in picks}
    calls, cases = [], []
    for agent, t, entry, info, _choices in picks:
        if entry is None:
            continue
        for sub in ["", *M.submodel_choices(info, t.engine_submodels)]:
            model = {"id": t.model_key, "submodel": sub} if sub else None
            # Ask with this role 은 headless 로 돈다(즉석 solo 노드) — 그 노드의 목록이 게이트의 목록이다
            node = {"id": "n", "agent_ref": agent["id"], "transport": "headless", **({"model": model} if model else {})}
            calls.append(("nodeEfforts", [entry, node, agent]))
            cases.append(("solo", agent["id"], model, node))
            # Build 의 기본 전송로(데스크탑 상속 에이전트는 pty) — 그 노드의 목록은 평탄화한 팀 노드의 목록이다. 실측 전 표에서는
            # 터미널 노드에 카탈로그 기본이 안 채워진다(ux02-default-model)
            team_node = {"id": "n", "agent_ref": agent["id"], **({"model": model} if model else {})}
            calls.append(("nodeEfforts", [entry, team_node, agent]))
            cases.append(("team", agent["id"], model, team_node))
    out = _js(tmp_path, calls, "inspector")
    for (where, aid, model, node), shown in zip(cases, out):
        want = _gate_levels(models, aid, model) if where == "solo" else _team_levels(models, node)
        assert shown == want, (where, aid, model)
    assert len(cases) >= 80                                  # registry 의 로스터 전량 × 서브모델 × 둘(잰 날 2026-09-29, 40 의 두 배)


# ── 3. Del — 실제 후보 목록 ───────────────────────────────────────────────────────────────────
@needs("backend.platform_agents")
def test_the_del_rows_are_narrowed_to_the_submodels_the_roster_names(server, tmp_path):
    """Del 의 목록(웹 메뉴 · 설정)은 로스터가 적은 서브모델로 좁힌다 — 카탈로그에만 남은 옛 이름(DeepSeek 의 `deepseek-v4-flash`)은 뺀다."""
    rows = server.get("/api/platform-agents/del/candidates")["candidates"]
    agents = server.get("/api/registry/roster")
    shown_rows = _js(tmp_path, [("rosterListsRow", [agents, r]) for r in rows])
    hidden = {(r["agent_id"], r["model"].get("submodel")) for r, shown in zip(rows, shown_rows) if not shown}
    assert ("deepseek-v4-flash", "deepseek-v4-flash") in hidden and ("deepseek-v4-flash", "deepseek-flash") not in hidden


def _settings_body(row: dict[str, Any], effort: str | None) -> dict[str, Any]:
    """웹 설정 화면(`SettingsModal` 의 pin)이 보내는 네 칸 — 행 열쇠 `agent|model|submodel` 를 쪼갠 것, 빈 칸은 null."""
    model = row["model"]
    agent_id, model_id, submodel = f"{row['agent_id']}|{model['id']}|{model.get('submodel') or ''}".split("|")
    return {"agent_id": agent_id or None, "model_id": model_id or None, "submodel": submodel or None, "effort": effort}


@needs("backend.platform_agents")
def test_the_settings_route_pins_no_candidate_but_del_s_fixed_model(server):
    """D673 - 아무도 Del 의 모델 · 강도를 고르지 않는다. 후보 목록의 어느 행 · 강도도(고정 모델 밖이면) 설정 길이 400 으로 거절하고 파일을 바꾸지 않는다."""
    rows = server.get("/api/platform-agents/del/candidates")["candidates"]
    saved_path = server.root / "registry" / "settings.json"
    before = saved_path.read_bytes()
    for row in rows:
        if (row["model"]["id"], row["model"].get("submodel")) == ("openrouter-api", "openai/gpt-6-luna"):
            continue                                                    # 고정 모델 자신(그 기본 강도만 받는다 - test_platform_agents 가 잰다)
        for effort in [None, *M.visible_efforts(row["efforts"], row["effort_aliases"])]:
            response = server.put("/api/settings", {"platform_agents": {"del": _settings_body(row, effort)}})
            assert response.status_code == 400 and "Del's model is fixed" in response.json()["detail"], (row["model"], effort)
    assert saved_path.read_bytes() == before


@needs("backend.platform_agents")
def test_the_settings_effort_select_hides_aliases_like_the_pickers(server, tmp_path):
    rows = server.get("/api/platform-agents/del/candidates")["candidates"]
    # 설정 화면은 고정한 행을 `{efforts, effort_aliases}` 로 만들어 강도 목록을 낸다(SettingsModal 의 rowEntry)
    out = _js(tmp_path, [("pickerEfforts", [{"efforts": r["efforts"], "effort_aliases": r["effort_aliases"]}, "", "", ""])
                         for r in rows])
    for row, offered in zip(rows, out):
        assert offered == M.visible_efforts(row["efforts"], row["effort_aliases"]), row["model"]
    # 첫 줄 `Default (x)` 의 x — 웹은 행의 default_effort(서버 값을 그대로 읽는다)
    defaults = _js(tmp_path, [("defaultEffortOf", [row]) for row in rows], "defaults")
    assert defaults == [row["default_effort"] for row in rows]


# ── 4. DeepSeek ──────────────────────────────────────────────────────────────────────────────
@needs("backend.platform_agents")
def test_deepseek_takes_every_listed_name_at_every_door_and_refuses_ultra(server):
    ds = next(m for m in server.get("/api/registry/models") if m["id"] == "deepseek-api")
    assert ds["efforts"] == DEEPSEEK_NAMES and ds["effort_aliases"] == DEEPSEEK_ALIASES
    assert ds["effort_vendor_default"] == "high"
    for name in DEEPSEEK_NAMES:
        assert server.turn({"agent_id": "deepseek-v4-flash", "effort": name})["node"]["effort"] == name
    # 벤더가 받는 여덟째 이름(ultra → max)은 목록에 없다 — 노드 하나 run 의 게이트가 거절한다. Del 의 고정값 문은 D673 부터 Del 의 고정 모델 밖을 모두 거절한다
    refused = server.post("/api/runs", {"query": "hi", "agent": {"id": "deepseek-v4-flash", "effort": "ultra"}})
    assert refused.status_code == 400
    hint = "supported: " + ", ".join(DEEPSEEK_NAMES)
    assert refused.json()["detail"] == f"Model 'deepseek-api' does not support effort 'ultra' ({hint})"


@needs("backend.platform_agents")
def test_deepseek_cli_pickers_hide_the_aliases_unless_current(server):
    agents = server.get("/api/registry/roster")
    ds = next(m for m in server.get("/api/registry/models") if m["id"] == "deepseek-api")
    t = next(t for t in M.agents_from([], agents) if t.id == "deepseek-v4-flash")
    info = M.model_info(ds)
    levels = M.allowed_efforts(info, M.effort_basis(info, None, engine_submodel=t.engine_submodel,
                                                    harness_mode=t.harness_mode))
    row = next(r for r in server.get("/api/platform-agents/del/candidates")["candidates"]
               if r["model"] == {"id": "deepseek-api", "submodel": "deepseek-flash"})
    for names, aliases in ((levels, info.aliases), (row["efforts"], row["effort_aliases"])):   # 로스터(터미널의 /effort) · Del(설정)
        assert names == DEEPSEEK_NAMES and aliases == DEEPSEEK_ALIASES
        assert M.visible_efforts(names, aliases) == ["none", "low", "high", "max"]
        for alias in DEEPSEEK_ALIASES:
            assert alias in M.visible_efforts(names, aliases, alias)
            assert M.match_effort(alias, names, aliases).hit == alias              # 친 별칭은 받는다
    assert info.vendor_default == "high"


@needs("backend.platform_agents")
def test_deepseek_web_pickers_hide_the_aliases_unless_current(server, tmp_path):
    agents = server.get("/api/registry/roster")
    ds = next(m for m in server.get("/api/registry/models") if m["id"] == "deepseek-api")
    agent = next(a for a in agents if a["id"] == "deepseek-v4-flash")
    payload = server.get("/api/platform-agents/del/candidates")
    rows, pinned = payload["candidates"], payload["pinned"]
    row = next(r for r in rows if r["model"] == {"id": "deepseek-api", "submodel": "deepseek-flash"})
    settings_entry = {"efforts": row["efforts"], "effort_aliases": row["effort_aliases"]}      # 설정 화면이 만드는 모양
    calls = [("pickerEfforts", [ds, "", "isolated", ""]), ("pickerEfforts", [settings_entry, "", "", ""])]
    for alias in DEEPSEEK_ALIASES:
        calls += [("pickerEfforts", [settings_entry, "", "", alias]),
                  ("rosterChoices", [agent, ds, {"effort": alias}]),
                  ("delChoices", [rows, pinned, None, {"row": None, "effort": alias}, agents])]
    out = _js(tmp_path, calls)
    assert out[0] == out[1] == ["none", "low", "high", "max"]
    for i, (alias, runs_as) in enumerate(DEEPSEEK_ALIASES.items()):
        settings_list, roster_chips, del_chips = out[2 + 3 * i: 5 + 3 * i]
        assert alias in settings_list
        for chips in (roster_chips, del_chips):
            option = next(o for o in chips["effort"]["options"] if o["value"] == alias)
            assert option["label"] == f"{alias} → runs as {runs_as}"
            assert chips["fields"] == {"effort": alias}                 # 지금 값인 별칭은 그대로 실린다
            assert [o["value"] for o in chips["effort"]["options"] if o["value"] and o["value"] != alias] == [
                "none", "low", "high", "max"]
        assert roster_chips["effort"]["options"][0]["label"] == "Model's own setting (high)"   # 벤더 기본(API 엔트리)
        assert del_chips["effort"]["options"][0]["label"] == "Default (low)"             # Del 의 기본


@needs("backend.platform_agents")
def test_an_agents_own_effort_beats_the_vendor_default_in_both_labels(server, tmp_path):
    """DeepSeek 에이전트가 자기 강도(harness.effort)를 적었으면 강도를 안 보낸 턴은 그것으로 돈다 — 두 화면의 첫 줄이
    벤더 기본(high)이라고 말하면 안 된다."""
    doc = json.loads((server.root / "registry" / "roster" / "deepseek-v4-flash.json").read_text(encoding="utf-8"))
    doc.update(id="deepseek-max", name="DeepSeek at max", harness={**(doc.get("harness") or {}), "effort": "max"})
    (server.root / "registry" / "roster" / "deepseek-max.json").write_text(json.dumps(doc), encoding="utf-8")
    agent = next(a for a in server.get("/api/registry/roster") if a["id"] == "deepseek-max")
    ds = next(m for m in server.get("/api/registry/models") if m["id"] == "deepseek-api")
    assert server.turn({"agent_id": "deepseek-max"})["node"]["effort"] == "max"
    assert server.turn({"agent_id": "deepseek-max", "effort": "none"})["node"]["effort"] == "none"   # 고른 것이 이긴다
    t = M.agents_from([], [agent])[0]
    assert M.own_effort_label(t, M.model_info(ds)) == "Agent's setting (max)"
    plain = M.agents_from([], [{**agent, "harness": {}}])[0]
    assert M.own_effort_label(plain, M.model_info(ds)) == "Model's own setting (high)"
    chips, plain_chips = _js(tmp_path, [("rosterChoices", [agent, ds, None]),
                                        ("rosterChoices", [{**agent, "harness": {}}, ds, None])])
    assert chips["effort"]["options"][0]["label"] == "Agent's setting (max)"
    assert plain_chips["effort"]["options"][0]["label"] == "Model's own setting (high)"
