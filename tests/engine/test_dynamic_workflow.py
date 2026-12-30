"""동적 워크플로 — 모델 자체의 다중 에이전트 오케스트레이션 모드를 effort 축에서 고르기.

이름은 벤더 것을 그대로 쓴다(claude=ultracode · kimi=swarm · codex=ultra · grok=best-of-n).
여기서 지키는 계약 셋:
  1) 픽커 목록(efforts/submodel_efforts)과 실행 게이트(supported_efforts)가 같은 목록을 본다
  2) 지원하지 않는 (sub)모델로 새지 않는다 — claude-haiku(=xhigh 없음) · codex 비 sol/terra
  3) 어댑터가 그 값을 **강도 플래그로 흘리지 않고** 각자의 메커니즘으로 켠다
"""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

from backend import model_discovery, storage
from backend.executor.adapters import claude_cli, grok_cli, kimi_cli
from backend.single import (apply_dynamic_workflow, dynamic_workflow, dynamic_workflow_is_toggle,
                            dynamic_workflow_on, supported_efforts)

from tests.surface.test_effort import _fake_run_cli
from tests.model.test_model_discovery import _CODEX_CACHE

from _paths import REPO_ROOT


REGISTRY = REPO_ROOT / "registry"


# ── 선언 → 목록 주입 ────────────────────────────────────────────────
def test_registry_declares_vendor_names():
    by_id = {m["id"]: m for m in storage.list_models()}
    assert dynamic_workflow(by_id["claude-code"])["effort"] == "ultracode"
    assert dynamic_workflow(by_id["kimi"])["effort"] == "swarm"
    assert dynamic_workflow(by_id["codex"])["effort"] == "ultra"
    assert dynamic_workflow(by_id["grok-cli"])["effort"] == "workflow"
    # 선언이 없는 모델은 None — 픽커에 아무것도 더하지 않는다
    assert dynamic_workflow(by_id["deepseek-api"]) is None


def test_axis_decides_where_it_shows_up():
    """강도 축은 effort 목록에 실리고, 토글 축은 실리지 않는다(별도 on/off 로 나간다).

    토글을 강도 목록에 끼우면 "swarm 을 켜려면 강도를 포기해야" 하는 가짜 배타가 된다 —
    kimi 는 K3 high 로 생각하면서 동시에 스웜을 돌릴 수 있다.
    """
    by_id = {m["id"]: m for m in storage.list_models()}
    assert not dynamic_workflow_is_toggle(by_id["claude-code"])
    assert "ultracode" in by_id["claude-code"]["efforts"]          # 강도 축 → 목록에 실림

    assert dynamic_workflow_is_toggle(by_id["kimi"])
    assert "swarm" not in by_id["kimi"]["efforts"]                 # 토글 축 → 안 실림
    assert by_id["kimi"]["submodel_efforts"]["kimi-code/k3"] == ["low", "high", "max"]

    assert dynamic_workflow_is_toggle(by_id["grok-cli"])
    assert by_id["grok-cli"]["efforts"] == ["low", "medium", "high"]


def test_toggle_and_effort_coexist():
    """토글 모델은 강도와 동시에 켤 수 있다 — solo_structure 가 둘 다 노드에 싣는다."""
    from backend.single import solo_structure

    kimi = next(m for m in storage.list_models() if m["id"] == "kimi")
    node = solo_structure("kimi", "kimi-code/k3", "high",
                          dynamic_workflow=True)["graph"]["nodes"][0]
    assert node["effort"] == "high" and node["dynamic_workflow"] is True
    assert dynamic_workflow_on(kimi, node)


def test_requires_effort_gate():
    """claude ultracode 는 xhigh 위에서만 성립 — xhigh 없는 submodel 로 새면 안 된다."""
    entry = {"id": "claude-code", "efforts": ["low", "high", "xhigh"],
             "submodel_efforts": {"tiny": ["low", "high"], "big": ["low", "high", "xhigh"]},
             "dynamic_workflow": {"effort": "ultracode", "requires_effort": "xhigh"}}
    out = apply_dynamic_workflow(entry)
    assert out["efforts"] == ["low", "high", "xhigh", "ultracode"]
    assert out["submodel_efforts"]["tiny"] == ["low", "high"]          # xhigh 없음 → 제외
    assert out["submodel_efforts"]["big"] == ["low", "high", "xhigh", "ultracode"]
    assert entry["efforts"] == ["low", "high", "xhigh"]                 # 원본 불변


def test_native_is_not_injected(tmp_path, monkeypatch):
    """codex ultra 는 벤더가 sol/terra 에만 주는 값 — 주입하면 실행 불가 값이 샌다.

    conftest 가 발견을 막아 두므로(밀폐) 실캐시 대신 실측 형식 캐시를 심어 확인한다 —
    이 머신에 codex 가 깔렸는지에 결과가 좌우되면 안 된다.
    """
    p = tmp_path / "models_cache.json"
    p.write_text(json.dumps(_CODEX_CACHE), encoding="utf-8")
    monkeypatch.setattr(model_discovery, "_codex_cache_paths", lambda: [p])
    model_discovery.clear_cache()

    codex = next(m for m in storage.list_models() if m["id"] == "codex")
    sub = codex["submodel_efforts"]
    assert "ultra" in sub["gpt-5.6-sol"] and "ultra" in sub["gpt-5.6-terra"]
    assert "ultra" not in sub["gpt-5.5"]              # 캐시가 xhigh 로 못 박은 모델엔 없음
    assert "ultra" not in codex["efforts"]            # 전 submodel 공통값에도 없음
    # 게이트도 같은 목록을 본다 — 픽커에 뜨는 것만 200, 나머지는 400
    assert "ultra" in supported_efforts(codex, "gpt-5.6-sol")
    assert "ultra" not in supported_efforts(codex, "gpt-5.5")


def test_gate_and_picker_agree():
    """POST /api/runs 의 400 게이트가 픽커 목록과 어긋나지 않는가(같은 목록 하나)."""
    by_id = {m["id"]: m for m in storage.list_models()}
    assert "ultracode" in supported_efforts(by_id["claude-code"])
    assert "ultracode" not in supported_efforts(by_id["claude-code"], "claude-haiku-4-5")      # 숨은 구버전도 선언대로 거절한다
    assert "ultracode" in supported_efforts(by_id["claude-code"], "claude-haiku-5-5")          # 5.5 는 xhigh 가 있다(공식 effort 문서)
    assert supported_efforts(by_id["grok-cli"]) == ["low", "medium", "high"]


def test_dynamic_workflow_on_reads_the_right_axis():
    eff_axis = {"dynamic_workflow": {"effort": "ultracode"}}          # axis 미지정 = 강도 축
    tog_axis = {"dynamic_workflow": {"effort": "swarm", "axis": "toggle"}}
    assert dynamic_workflow_on(eff_axis, {"effort": "ultracode"})
    assert not dynamic_workflow_on(eff_axis, {"effort": "high"})
    assert not dynamic_workflow_on(eff_axis, {"dynamic_workflow": True})  # 축이 다르면 무시
    assert dynamic_workflow_on(tog_axis, {"dynamic_workflow": True})
    assert dynamic_workflow_on(tog_axis, {"dynamic_workflow": True, "effort": "high"})
    assert not dynamic_workflow_on(tog_axis, {"effort": "swarm"})      # 토글은 effort 로 안 켜진다
    assert not dynamic_workflow_on({}, {"dynamic_workflow": True})


# ── 어댑터 메커니즘 ─────────────────────────────────────────────────
def _claude(tmp_path, monkeypatch, captured):
    monkeypatch.setattr(claude_cli, "run_cli", _fake_run_cli(captured))
    monkeypatch.setattr(claude_cli, "isolated_claude_config", lambda **k: tmp_path / "cfg")
    monkeypatch.setattr("backend.executor.adapters.isolation.isolated_claude_home", lambda: tmp_path / "home")
    return claude_cli.ClaudeCLIAdapter(
        {"id": "claude-code", "command": "claude",
         "dynamic_workflow": {"effort": "ultracode", "requires_effort": "xhigh"}})


def test_claude_ultracode_goes_through_settings(tmp_path, monkeypatch):
    """`--effort ultracode` 는 CLI enum 밖 — settings 키로 켜고 강도는 xhigh 로 보낸다."""
    captured: list = []
    a = _claude(tmp_path, monkeypatch, captured)
    spec = {"id": "n", "model": {"id": "claude-code"}, "effort": "ultracode"}
    asyncio.run(a.call("p", spec, tmp_path))
    args = captured[0]
    assert json.loads(args[args.index("--settings") + 1]) == {"ultracode": True}
    assert args[args.index("--effort") + 1] == "xhigh"
    assert "ultracode" not in args[args.index("--effort") + 1]


def test_claude_inherit_ultracode_carries_the_effort_in_the_same_settings(tmp_path, monkeypatch):
    """상속 모드는 사용자 settings.json 의 강도가 자식 안에서 되살아나므로 xhigh 를 settings env 로도 싣는다 — 그 변수가
    xhigh 가 아니면 워크플로가 꺼진 채로 남는다(공식 문서, 조사 01). 스위치와 같은 한 JSON 이다."""
    captured: list = []
    a = _claude(tmp_path, monkeypatch, captured)
    spec = {"id": "n", "model": {"id": "claude-code"}, "effort": "ultracode", "harness_mode": "inherit"}
    asyncio.run(a.call("p", spec, tmp_path))
    args = captured[0]
    assert args.count("--settings") == 1
    settings = json.loads(Path(args[args.index("--settings") + 1]).read_text(encoding="utf-8"))
    assert settings["ultracode"] is True and settings["env"] == {"CLAUDE_CODE_EFFORT_LEVEL": "xhigh"}


def test_claude_normal_effort_untouched(tmp_path, monkeypatch):
    captured: list = []
    a = _claude(tmp_path, monkeypatch, captured)
    asyncio.run(a.call("p", {"id": "n", "model": {"id": "claude-code"}, "effort": "high"}, tmp_path))
    assert "--settings" not in captured[0]
    assert captured[0][captured[0].index("--effort") + 1] == "high"


def test_grok_workflow_is_independent_of_effort(tmp_path, monkeypatch):
    """grok 대응물은 `workflow` 도구 — 켜는 플래그가 없어 --rules 로 상시 지시한다.
    강도와 독립이라 `--rules` 와 `--reasoning-effort` 를 **함께** 보낸다."""
    captured: list = []
    monkeypatch.setattr(grok_cli, "run_cli", _fake_run_cli(captured))
    monkeypatch.setattr(grok_cli, "isolated_grok_home", lambda **k: tmp_path / "home")
    a = grok_cli.GrokCLIAdapter({"id": "grok-cli", "command": "grok",
                                 "dynamic_workflow": {"effort": "workflow", "axis": "toggle"}})
    asyncio.run(a.call("p", {"id": "n", "model": {"id": "grok-cli"},
                             "dynamic_workflow": True, "effort": "high"}, tmp_path))
    args = captured[0]
    rules = args[args.index("--rules") + 1]
    assert "`workflow` tool" in rules and "create-workflow" in rules
    assert "`Execute` tool" in rules          # 2.x 의 자리(D862) - 두 판이 같은 지시를 받는다
    assert args[args.index("--reasoning-effort") + 1] == "high"   # 강도도 그대로 간다
    assert "--best-of-n" not in args          # 0.2.118 에 없는 플래그를 되살리지 않는다
    captured.clear()
    asyncio.run(a.call("p", {"id": "n", "model": {"id": "grok-cli"}, "effort": "high"}, tmp_path))
    assert "--rules" not in captured[0]
    assert captured[0][captured[0].index("--reasoning-effort") + 1] == "high"


def test_kimi_swarm_is_independent_of_effort(tmp_path, monkeypatch):
    """swarm 은 thinking 강도 축이 아니라 별도 모드 — 강도를 대체하지 않고 공존한다."""
    captured: list = []
    envs: list = []

    async def fake(args, *, cwd, env, input_text=None, timeout=300.0, **_kw):
        captured.append(list(args))
        envs.append(dict(env))
        from backend.executor.adapters.cli_common import ProcResult
        return ProcResult(returncode=0, stdout='{"type":"assistant","text":"ok"}', stderr="",
                          duration=0.01, timed_out=False)

    monkeypatch.setattr(kimi_cli, "run_cli", fake)
    monkeypatch.setattr(kimi_cli, "isolated_kimi_code_home", lambda **k: tmp_path / "home")
    (tmp_path / "home").mkdir(parents=True, exist_ok=True)
    a = kimi_cli.KimiCLIAdapter({"id": "kimi", "command": "kimi",
                                 "dynamic_workflow": {"effort": "swarm", "axis": "toggle"}})
    # 스웜 + 강도 동시에 — K3 high 로 생각하면서 스웜을 돌리는 조합이 성립해야 한다
    asyncio.run(a.call("p", {"id": "n", "model": {"id": "kimi"},
                             "dynamic_workflow": True, "effort": "high"}, tmp_path))
    assert envs[0]["KIMI_MODEL_THINKING_EFFORT"] == "high"
    sent = captured[0][captured[0].index("-p") + 1]
    assert sent.startswith("## Swarm Mode")
    assert "AgentSwarm" in sent and sent.endswith("p")   # 리마인더 뒤에 원 프롬프트가 온다

    captured.clear(); envs.clear()
    asyncio.run(a.call("p", {"id": "n", "model": {"id": "kimi"}, "effort": "high"}, tmp_path))
    assert envs[0]["KIMI_MODEL_THINKING_EFFORT"] == "high"
    assert "## Swarm Mode" not in captured[0][captured[0].index("-p") + 1]
