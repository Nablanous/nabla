"""단일 모델 모드(D27) — /model·/effort·/orch 와 서버 model_id 실행 경로 검증."""
from __future__ import annotations

import asyncio
from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient

from backend import storage
from backend.executor.adapters.mock import MockAdapter
from backend.identity import NABLA_IDENTITY
from backend.schema.validator import validate_structure
from backend.single import model_label, solo_structure, supported_efforts

from _paths import REPO_ROOT


REGISTRY = REPO_ROOT / "registry"


# ── supported_efforts — registry(efforts/submodel_efforts) 우선 + 폴백은 어댑터 규칙 ──
def test_supported_efforts_fallback_mapping():
    # registry efforts 필드가 없을 때의 휴리스틱(어댑터 전달 게이트와 동일)
    assert supported_efforts({"interface": "cli", "command": "claude"}) == ["low", "medium", "high"]
    assert supported_efforts({"interface": "cli", "command": "codex"}) == ["low", "medium", "high"]
    assert supported_efforts({"interface": "cli", "command": "qwen"}) == []
    for prov in ("openai", "google", "xai"):
        assert supported_efforts(
            {"interface": "api", "provider": prov, "api": {"format": "openai_compat"}}
        ) == ["low", "medium", "high"]
    # openai_compat 이어도 effort 를 모르는 프로바이더에는 안 보낸다(어댑터 게이트와 동일).
    # deepseek 은 2026-08-03 실측 확인 후 허용 목록에 들어가 폴백 휴리스틱도 3단을 준다 —
    # 실제 7단은 registry efforts 가 덮어쓴다(휴리스틱은 선언이 없을 때의 폴백일 뿐).
    assert supported_efforts(
        {"interface": "api", "provider": "deepseek", "api": {"format": "openai_compat"}}
    ) == ["low", "medium", "high"]
    assert supported_efforts(
        {"interface": "api", "provider": "ollama", "api": {"format": "openai_compat"}}) == []
    assert supported_efforts(
        {"interface": "api", "provider": "anthropic", "api": {"format": "anthropic"}}) == []


def test_supported_efforts_registry_first():
    # 명시 efforts > 폴백 · submodel_efforts > efforts (모델·버전별 이름이 다름, D29 후속)
    entry = {"interface": "cli", "command": "claude",
             "efforts": ["low", "medium", "high", "xhigh", "max"],
             "submodel_efforts": {"claude-sonnet-4-6": ["low", "medium", "high", "max"]}}
    assert supported_efforts(entry) == ["low", "medium", "high", "xhigh", "max"]
    assert supported_efforts(entry, "claude-sonnet-4-6") == ["low", "medium", "high", "max"]
    assert supported_efforts(entry, "claude-fable-5") == ["low", "medium", "high", "xhigh", "max"]


def test_enrich_models_adds_efforts():
    ms = storage.list_models()
    by_id = {m["id"]: m for m in ms}
    # 끝의 ultracode = 동적 워크플로(registry dynamic_workflow) — 강도 목록에 함께 실린다
    assert by_id["claude-code"]["efforts"] == ["low", "medium", "high", "xhigh", "max", "ultracode"]
    assert by_id["codex"]["efforts"] == ["low", "medium", "high", "xhigh"]  # 전 submodel 공통값
    # haiku-4-5 는 강도 인자를 받지 않는다(공식 effort 문서: 목록에 없는 모델은 effort 미지원) - 선언은 빈 목록이라 ultracode 도 안 붙는다(requires_effort).
    # 라이브 목록에서는 haiku-5-5 에 밀려 숨어도 선언은 남는다
    assert by_id["claude-code"]["submodel_efforts"]["claude-haiku-4-5"] == []
    assert "claude-haiku-4-5" not in by_id["claude-code"]["submodels"] and "claude-haiku-5-5" in by_id["claude-code"]["submodels"]
    # haiku-5-5 는 다섯 단계 전부(공식 effort 문서, 2026-10-19)라 xhigh 가 있고 ultracode 가 붙는다
    assert by_id["claude-code"]["submodel_efforts"]["claude-haiku-5-5"] == ["low", "medium", "high", "xhigh", "max", "ultracode"]
    assert by_id["grok-api"]["efforts"] == ["low", "medium", "high"]  # Grok 4.5(2026-07-08) 3단
    # deepseek 7단 = 서버가 400 으로 알려준 enum 그대로(2026-08-03 실측)
    assert by_id["deepseek-api"]["efforts"] == [
        "none", "minimal", "low", "medium", "high", "xhigh", "max"]
    assert by_id["qwen-local"]["efforts"] == []


# ── solo_structure — 스키마·registry 검증을 통과하는 즉석 구조 ──────
def test_solo_structure_validates():
    s = solo_structure("claude-code", "claude-fable-5", "high")
    res = validate_structure(s, registry_dir=REGISTRY)
    assert res.valid, res.errors
    node = s["graph"]["nodes"][0]
    assert node["model"] == {"id": "claude-code", "submodel": "claude-fable-5"}
    assert node["effort"] == "high"
    # 노드 id = 모델 id (화면에 "claude-code 생각 중" 으로 노출, 'solver' 제거)
    assert node["id"] == "claude-code"
    assert s["graph"]["final_output"] == "claude-code"
    assert s["meta"]["id"] == "single_claude-code"


def test_solo_structure_without_effort_or_submodel():
    s = solo_structure("codex")
    assert validate_structure(s, registry_dir=REGISTRY).valid
    node = s["graph"]["nodes"][0]
    assert node["model"] == {"id": "codex"}
    assert "effort" not in node
    assert "workspace" not in s["policy"]  # 기본 = 채팅 전용(none)


def test_solo_structure_workspace_for_agentic():
    # agentic(CLI) 모델은 /workspace 실업무 허용 — policy.workspace=optional (적대리뷰 확정)
    s = solo_structure("claude-code", allow_workspace=True)
    assert s["policy"]["workspace"] == "optional"
    assert validate_structure(s, registry_dir=REGISTRY).valid


def test_save_structure_rejects_single_prefix(tmp_path, monkeypatch):
    # 'single_' 접두 id 예약 — 휘발성 단일 모델 run 과 stats/필터 충돌 방지(적대리뷰 확정)
    monkeypatch.setattr(storage, "structures_dir", lambda: tmp_path / "structures")
    s = solo_structure("claude-code")
    with pytest.raises(ValueError, match="single_"):
        storage.save_structure(s)


def test_model_label():
    assert model_label("codex") == "codex"
    assert model_label("codex", "gpt-5.5") == "codex:gpt-5.5"


# ── 서버: POST /api/runs 에 model_id 만으로 실행 ────────────────────
def _mock_factory(entry):
    return MockAdapter(entry)


@pytest.fixture
def app(tmp_path, monkeypatch):
    import shutil

    shutil.copytree(REGISTRY, tmp_path / "registry")
    monkeypatch.setattr(storage, "runs_dir", lambda: tmp_path / "runs")
    monkeypatch.setattr(storage, "structures_dir", lambda: tmp_path / "structures")
    monkeypatch.setattr(storage, "registry_dir", lambda: tmp_path / "registry")
    (tmp_path / "structures").mkdir(parents=True, exist_ok=True)
    from backend.main import create_app

    a = create_app()
    a.state.adapter_factory = _mock_factory
    return a


async def _c(app):
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://t")


async def _wait_run(c, run_id, timeout=10.0):
    for _ in range(int(timeout / 0.1)):
        r = (await c.get(f"/api/runs/{run_id}")).json()
        if r.get("status") in ("completed", "failed", "aborted_budget", "timeout", "stopped"):
            return r
        await asyncio.sleep(0.1)
    raise AssertionError("run 이 끝나지 않음")


async def test_run_with_model_id(app):
    async with await _c(app) as c:
        r = await c.post("/api/runs", json={
            "query": "1+1?", "model_id": "claude-code",
            "submodel": "claude-fable-5", "effort": "high"})
        assert r.status_code == 200, r.text
        run = await _wait_run(c, r.json()["run_id"])
        assert run["status"] == "completed"
        node = run["structure"]["graph"]["nodes"][0]
        assert node["model"] == {"id": "claude-code", "submodel": "claude-fable-5"}
        assert node["effort"] == "high"
        assert run["structure"]["meta"]["id"] == "single_claude-code"
        # agentic CLI 모델 → workspace 허용 정책
        assert run["structure"]["policy"]["workspace"] == "optional"


async def test_run_plan_mode_flag(app):
    # 계획 모드(웹 Shift+Tab) — RunRequest.plan → RunManager.start → TeamRunner.plan_mode → run 결과
    async with await _c(app) as c:
        r = await c.post("/api/runs", json={"query": "q", "model_id": "claude-code", "plan": True})
        assert r.status_code == 200, r.text
        run = await _wait_run(c, r.json()["run_id"])
        assert run["status"] == "completed"
        assert run["plan_mode"] is True
        # plan 미지정 = auto(권한 확인 없이 실행) = plan_mode False
        r2 = await c.post("/api/runs", json={"query": "q", "model_id": "claude-code"})
        run2 = await _wait_run(c, r2.json()["run_id"])
        assert run2["plan_mode"] is False


async def test_nabla_identity_system_prompt_not_in_user_prompt(app):
    # Nabla 정체성(2026-07-15)은 system 레벨로만 어댑터에 도달하고, prompt_composed(사용자
    # 프롬프트 = D28 verbatim 계약)에는 섞이지 않는다.
    seen = []

    class CapAdapter(MockAdapter):
        async def call(self, prompt, node_spec, workspace_dir, *, system_prompt=None, **kw):
            seen.append((prompt, system_prompt))
            return await super().call(prompt, node_spec, workspace_dir,
                                      system_prompt=system_prompt, **kw)

    app.state.adapter_factory = lambda entry: CapAdapter(entry)
    async with await _c(app) as c:
        r = await c.post("/api/runs", json={"query": "너 누구야?", "model_id": "claude-code"})
        run = await _wait_run(c, r.json()["run_id"])
        assert run["status"] == "completed"
        assert seen, "어댑터가 호출되지 않음"
        prompt, sys_p = seen[0]
        assert sys_p and "Nabla" in sys_p          # 정체성이 system_prompt 로 도달
        assert "Nabla" not in prompt               # 사용자 프롬프트엔 안 섞임(verbatim)
        assert "Nabla" not in run["node_executions"][0]["prompt_composed"]


async def test_claude_adapter_appends_system_prompt(monkeypatch, tmp_path):
    # claude 어댑터는 정체성을 --append-system-prompt 로(CLI 기본 시스템 프롬프트에 덧붙임),
    # stdin(사용자 발화)은 verbatim 유지.
    from backend.executor.adapters import claude_cli

    captured = {}

    class _FakeRes:
        stdout, stderr, returncode, duration, timed_out = '{"result": "ok"}', "", 0, 0.01, False

    async def fake_run_cli(args, **kw):
        captured["args"] = args
        captured["stdin"] = kw.get("input_text")
        return _FakeRes()

    monkeypatch.setattr(claude_cli, "run_cli", fake_run_cli)
    ad = claude_cli.ClaudeCLIAdapter({"id": "claude-code", "command": "claude"})
    await ad.call("원 질문 그대로", {"id": "solver", "model": {"id": "claude-code"}},
                  tmp_path, system_prompt=NABLA_IDENTITY)
    args = captured["args"]
    assert "--append-system-prompt" in args
    assert args[args.index("--append-system-prompt") + 1] == NABLA_IDENTITY
    assert captured["stdin"] == "원 질문 그대로"  # 사용자 발화 verbatim


async def test_run_with_model_id_strips_blank_submodel(app):
    # 공백 submodel/effort 는 미지정으로 정규화(적대리뷰 확정) — 어댑터에 '   ' 가 새지 않게
    async with await _c(app) as c:
        r = await c.post("/api/runs", json={
            "query": "q", "model_id": "claude-code", "submodel": "   ", "effort": " "})
        assert r.status_code == 200, r.text
        run = await _wait_run(c, r.json()["run_id"])
        node = run["structure"]["graph"]["nodes"][0]
        assert node["model"] == {"id": "claude-code"}
        assert "effort" not in node


async def test_run_with_model_id_rejections(app):
    async with await _c(app) as c:
        # 없는 모델 → 404
        assert (await c.post("/api/runs", json={"query": "q", "model_id": "nope"})).status_code == 404
        # effort 미지원 모델 → 400 (qwen-local=ollama, 어댑터가 파라미터를 안 보내는 쪽)
        r = await c.post("/api/runs", json={"query": "q", "model_id": "qwen-local", "effort": "high"})
        assert r.status_code == 400
        assert "effort" in r.json()["detail"]
        # 지원 모델이라도 그 모델이 모르는 값은 400 — deepseek 은 7단이지만 ultracode 는 claude 것
        r = await c.post("/api/runs", json={"query": "q", "model_id": "deepseek-api", "effort": "ultracode"})
        assert r.status_code == 400
        # structure/structure_id/model_id 셋 다 없으면 → 400
        assert (await c.post("/api/runs", json={"query": "q"})).status_code == 400


async def test_run_with_a_retired_model_in_two_axes_names_the_retirement(app):
    """은퇴한 Antigravity 모델을 화면이 저장하는 두 축(base + 강도)으로 실으면 강도 문구가 아니라 은퇴 사유 · 날짜로 거절한다(2026-12-13 감사 P2) —
    그 base 의 강도 목록이 비어 있어 강도 문이 먼저 닫히던 자리다. 살아 있는 모델의 못 받는 강도와 은퇴 표에 그대로 있는 이름은 종전 문구 그대로다."""
    async with await _c(app) as c:
        r = await c.post("/api/runs", json={"query": "q", "model_id": "antigravity", "submodel": "GPT-OSS 120B", "effort": "medium"})
        assert r.status_code == 400
        said = r.json()["detail"]
        assert said.startswith("Model 'antigravity' is unavailable — blocked before run: model retired (GPT-OSS 120B (Medium), 2026-11-02 — ")
        assert "does not support effort" not in said
        # 그 base 에 없던 강도도 같은 모델의 은퇴로 답한다(변종이 하나도 남지 않았다)
        r = await c.post("/api/runs", json={"query": "q", "model_id": "antigravity", "submodel": "GPT-OSS 120B", "effort": "high"})
        assert r.status_code == 400 and "model retired (GPT-OSS 120B (Medium), 2026-11-02 — " in r.json()["detail"]
        for submodel, effort in (("Claude Opus 5.5", "xhigh"), ("Claude Opus 4.6 (Thinking)", "medium")):
            r = await c.post("/api/runs", json={"query": "q", "model_id": "antigravity", "submodel": submodel, "effort": effort})
            assert r.status_code == 400 and r.json()["detail"] == f"Model 'antigravity' does not support effort '{effort}'", submodel
        # 살아 있는 변종은 그대로 돈다
        r = await c.post("/api/runs", json={"query": "q", "model_id": "antigravity", "submodel": "Claude Opus 5.5", "effort": "medium"})
        assert r.status_code == 200
        assert (await _wait_run(c, r.json()["run_id"]))["status"] == "completed"


async def test_run_with_model_id_no_effort_ok(app):
    async with await _c(app) as c:
        r = await c.post("/api/runs", json={"query": "q", "model_id": "deepseek-api"})
        assert r.status_code == 200
        run = await _wait_run(c, r.json()["run_id"])
        assert run["status"] == "completed"
        assert "effort" not in run["structure"]["graph"]["nodes"][0]
        # 비 agentic(API) 모델은 workspace 미허용 유지 — validator 경고 스팸 방지
        assert "workspace" not in run["structure"]["policy"]


# ── CLI 슬래시 — /model·/effort·/orch 상태 전이 ─────────────────────
def _chat_state(**over):
    st = {"structure": "solo", "model": None, "effort": None, "auto": False,
          "mock": True, "workspace": None, "project": "default", "history": [],
          "session": {"turns": 0, "calls": 0, "tokens": 0, "cost": 0.0}, "last_run": None}
    st.update(over)
    return st


