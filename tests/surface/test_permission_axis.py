"""실행 권한 축(D80) — Shift+Tab 3단과 그 아래 배선 전체.

예전엔 `plan_mode: bool` 하나라 '전부 허용'과 '계획만' 사이의 **가운데 단이 없었다**.
여기서 잠그는 것:
  ① 어댑터 4종이 세 단 각각에 대해 실제 CLI 가 받는 플래그를 낸다(2026-08-04 --help 실측값)
  ② plan 만 단일 모델 한정으로 네이티브가 걸린다(D28 결정 유지) · edits 는 항상 네이티브
  ③ run.json 이 permission 과 (구 소비처용) plan_mode 를 **둘 다** 낸다
  ④ API 는 permission 우선 · 없으면 plan 유도 · 모르는 값은 400(조용한 완화 금지)
  ⑤ CLI 순환 순서와 라벨 · /perm 검증 · 옛 state["plan"] 폴백
"""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path

import pytest

from backend import cli, storage
from backend.executor.adapters import antigravity_cli, claude_cli, codex_cli, grok_cli
from backend.executor.adapters.antigravity_cli import AntigravityCLIAdapter
from backend.executor.adapters.base import PERMISSIONS, normalize_permission
from backend.executor.adapters.claude_cli import ClaudeCLIAdapter
from backend.executor.adapters.cli_common import ProcResult
from backend.executor.adapters.codex_cli import CodexCLIAdapter
from backend.executor.adapters.grok_cli import GrokCLIAdapter
from backend.executor.team_runner import TeamRunner
from backend.single import solo_structure

from _paths import REPO_ROOT


REGISTRY = REPO_ROOT / "registry"


@pytest.fixture(autouse=True)
def _isolate(monkeypatch, tmp_path):
    monkeypatch.setenv("NABLA_CLI_HOME", str(tmp_path / "cli-home"))


def _cap(captured, *, stdout="", write_lastmsg=False):
    async def _run(args, *, cwd, env, input_text=None, timeout=300.0, **_kw):
        captured["args"] = list(args)
        if write_lastmsg and "-o" in args:
            Path(args[args.index("-o") + 1]).write_text("OK", encoding="utf-8")
        return ProcResult(0, stdout, "", 0.1, False)

    return _run


# ── ① 어댑터 × 세 단 = 네이티브 플래그 ───────────────────────────────
# 값은 전부 `<cli> --help` 실측이다(2026-08-04). 오타 하나가 서브프로세스 즉사이고,
# 더 나쁘게는 CLI 가 모르는 값을 무시하고 **기본(=전부 허용)** 으로 돌아버릴 수 있다.
CLAUDE_EXPECT = {
    "full": ["--dangerously-skip-permissions"],
    "edits": ["--permission-mode", "acceptEdits"],
    "plan": ["--permission-mode", "plan"],
}
CODEX_EXPECT = {
    "full": ["--dangerously-bypass-approvals-and-sandbox"],
    # ⚠️ win32 의 edits 는 `danger-full-access` 다 — 2026-09-03 실측(어댑터 경로): workspace-write 샌드박스가
    # powershell/cmd 프로세스 생성을 막아(`CreateProcess … blocked by policy`) 명령을 못 돌린다.
    # codex_cli._perm_args 참조. POSIX 는 표 그대로.
    "edits": (["--sandbox", "danger-full-access"] if sys.platform == "win32"
              else ["--sandbox", "workspace-write"]),
    "plan": ["--sandbox", "read-only"],
}
GROK_EXPECT = {"full": "bypassPermissions", "edits": "acceptEdits", "plan": "plan"}
AGY_EXPECT = {"full": None, "edits": "accept-edits", "plan": "plan"}


def _sub(seq: list[str], want: list[str]) -> bool:
    return any(seq[i:i + len(want)] == want for i in range(len(seq)))


@pytest.mark.parametrize("perm", PERMISSIONS)
def test_claude_permission_flags(monkeypatch, tmp_path, perm):
    cap: dict = {}
    monkeypatch.setattr(claude_cli, "run_cli", _cap(cap, stdout='{"result":"x"}'))
    asyncio.run(ClaudeCLIAdapter({"id": "claude-code", "command": "claude"}).call(
        "p", {"id": "n"}, tmp_path, permission=perm))
    assert _sub(cap["args"], CLAUDE_EXPECT[perm]), (perm, cap["args"])
    # 세 단이 서로 안 섞인다 — full 이 아닌데 우회 플래그가 남으면 샌드박스가 무의미하다
    if perm != "full":
        assert "--dangerously-skip-permissions" not in cap["args"]


@pytest.mark.parametrize("perm", PERMISSIONS)
@pytest.mark.usefixtures("sealed_home")      # 격리 모드 Codex 는 홈의 `auth.json` 을 링크/복사한다 - 원본이 이 기계의 실홈이면 안 된다
def test_codex_permission_flags(monkeypatch, tmp_path, perm):
    cap: dict = {}
    monkeypatch.setattr(codex_cli, "run_cli", _cap(cap, write_lastmsg=True))
    asyncio.run(CodexCLIAdapter({"id": "codex", "command": "codex"}).call(
        "p", {"id": "n"}, tmp_path, permission=perm))
    assert _sub(cap["args"], CODEX_EXPECT[perm]), (perm, cap["args"])
    if perm != "full":
        assert "--dangerously-bypass-approvals-and-sandbox" not in cap["args"]


@pytest.mark.parametrize("perm", PERMISSIONS)
def test_grok_permission_flags(monkeypatch, tmp_path, perm):
    cap: dict = {}
    monkeypatch.setattr(grok_cli, "run_cli", _cap(cap, stdout='{"text":"x","usage":{}}'))
    asyncio.run(GrokCLIAdapter({"id": "grok-cli", "command": "grok"}).call(
        "p", {"id": "n"}, tmp_path, permission=perm))
    a = cap["args"]
    assert a[a.index("--permission-mode") + 1] == GROK_EXPECT[perm]


@pytest.mark.parametrize("perm", PERMISSIONS)
def test_antigravity_permission_flags(monkeypatch, tmp_path, perm):
    cap: dict = {}
    monkeypatch.setattr(antigravity_cli, "run_cli", _cap(cap, stdout="PONG"))
    asyncio.run(AntigravityCLIAdapter({"id": "antigravity", "command": "agy"}).call(
        "p", {"id": "n"}, tmp_path, permission=perm))
    a = cap["args"]
    if AGY_EXPECT[perm] is None:
        assert "--mode" not in a  # full = 위의 --dangerously-skip-permissions 가 담당
    else:
        assert a[a.index("--mode") + 1] == AGY_EXPECT[perm]


def test_unknown_permission_falls_back_to_default(monkeypatch, tmp_path):
    """어댑터까지 흘러든 쓰레기 값이 `--permission-mode <쓰레기>` 로 CLI 를 죽이면 안 된다."""
    assert normalize_permission("bogus") == "full"
    assert normalize_permission(None) == "full"
    cap: dict = {}
    monkeypatch.setattr(claude_cli, "run_cli", _cap(cap, stdout='{"result":"x"}'))
    r = TeamRunner(solo_structure("claude-code"), "q", registry_dir=REGISTRY,
                    runs_root=tmp_path / "runs", adapter_factory=lambda e: None,
                    models=storage.list_models(), mode="cli", permission="bogus")
    assert r.permission == "full"


# ── ② plan 만 단일 모델 한정 · edits 는 항상 네이티브 ────────────────
def _runner(struct, tmp_path, perm, seen):
    class Rec:
        def __init__(self, entry):
            self.model_entry = entry
            self.model_id = entry.get("id")
            self.supports_session = False

        async def call(self, prompt, node_spec, ws, *, permission="full", **kw):
            from backend.executor.adapters.base import AdapterResult

            seen.append((node_spec.get("id"), permission, "[계획 모드]" in prompt,
                         "[편집 모드]" in prompt))
            return AdapterResult(text="ok", duration=0.01, tokens={"input": 1, "output": 1})

    return TeamRunner(struct, "q", registry_dir=REGISTRY, runs_root=tmp_path / "runs",
                       adapter_factory=lambda e: Rec(e), models=storage.list_models(),
                       mode="cli", permission=perm)


ORCH = {
    "meta": {"id": "t", "name": "t", "status": "testing"},
    "graph": {"nodes": [{"id": "a", "model": {"id": "claude-code"}, "role_prompt": "r"},
                        {"id": "b", "model": {"id": "claude-code"}, "role_prompt": "r"}],
              "edges": [{"from": "a", "to": "b"}], "final_output": "b"},
    "policy": {},
}


def test_plan_is_native_only_for_single_model(tmp_path):
    """다노드 그래프에 네이티브 읽기 전용을 걸면 중간 산출물 저장까지 막혀 헛돈다(D28)."""
    seen: list = []
    asyncio.run(_runner(solo_structure("claude-code"), tmp_path, "plan", seen).run())
    assert seen[0][1] == "plan", "단일 모델은 네이티브 plan 을 걸어야 한다"

    seen2: list = []
    asyncio.run(_runner(ORCH, tmp_path, "plan", seen2).run())
    assert {s[1] for s in seen2} == {"full"}, "오케스트레이션은 네이티브 plan 을 안 건다"
    assert all(s[2] for s in seen2), "그 대신 [계획 모드] 지시가 유일한 강제여야 한다"


def test_edits_is_native_everywhere(tmp_path):
    """edits 는 쓰기를 허용하므로 plan 의 그래프 문제가 없다 — 모든 모드에서 그대로 건다."""
    seen: list = []
    asyncio.run(_runner(ORCH, tmp_path, "edits", seen).run())
    assert {s[1] for s in seen} == {"edits"}
    # 네이티브를 못 거는 어댑터(kimi·external·API)를 위해 프롬프트 꼬리도 함께 간다
    assert all(s[3] for s in seen)


def test_full_adds_no_instruction_tail(tmp_path):
    seen: list = []
    asyncio.run(_runner(solo_structure("claude-code"), tmp_path, "full", seen).run())
    assert seen[0][1] == "full" and not seen[0][2] and not seen[0][3]


# ── ③ run.json 은 두 키를 다 낸다 ────────────────────────────────────
@pytest.mark.parametrize("perm,expect_plan", [("full", False), ("edits", False), ("plan", True)])
def test_run_json_carries_permission_and_legacy_plan_mode(tmp_path, perm, expect_plan):
    """runs/ 소비처는 이미 plan_mode 를 읽는다 — 새 필드는 **추가**다(AGENTS.md 불변식 5)."""
    seen: list = []
    run = asyncio.run(_runner(solo_structure("claude-code"), tmp_path, perm, seen).run())
    assert run["permission"] == perm
    assert run["plan_mode"] is expect_plan


# ── ④ API 경계 ───────────────────────────────────────────────────────
def test_api_permission_beats_plan_and_rejects_garbage():
    import types

    from fastapi import HTTPException

    from backend.main import _req_permission

    assert _req_permission(types.SimpleNamespace(plan=False, permission=None)) == "full"
    assert _req_permission(types.SimpleNamespace(plan=True, permission=None)) == "plan"
    # permission 이 있으면 그게 이긴다 — 웹이 3단을 붙일 때 plan 불린과 안 싸우게
    assert _req_permission(types.SimpleNamespace(plan=True, permission="edits")) == "edits"
    with pytest.raises(HTTPException) as e:
        _req_permission(types.SimpleNamespace(plan=False, permission="bypass"))
    assert e.value.status_code == 400


# ── ⑤ CLI 순환·라벨·폴백 ─────────────────────────────────────────────
def test_args_permission_prefers_flag_over_plan():
    import types

    assert cli._args_permission(types.SimpleNamespace(plan=True)) == "plan"
    assert cli._args_permission(types.SimpleNamespace(plan=False)) == "full"
    assert cli._args_permission(types.SimpleNamespace(plan=True, permission="edits")) == "edits"


def test_an_explicit_chat_permission_lands_on_the_solo_node():
    """D111(S8) — 채팅 요청이 권한을 **명시**했을 때만 solo 노드에 적는다. 안 적으면 상속 에이전트는
    `_node_permission` 의 기본 `edits` 로 돈다 — 화면이 아무것도 안 골랐는데 full 이 되면 안 된다."""
    from backend.main import _agent_solo_structure

    doc = {"id": "hermes", "name": "Hermes", "runtime": "cli", "engine": {"model_id": "hermes"}}
    explicit = _agent_solo_structure("hermes", doc, permission="full")
    assert explicit["graph"]["nodes"][0]["permission"] == "full"
    implicit = _agent_solo_structure("hermes", doc)
    assert "permission" not in implicit["graph"]["nodes"][0]


def test_the_chat_solo_node_stays_headless():
    """S9 — 상속 데스크탑 에이전트의 기본이 pty 가 된 뒤에도 Chat 의 즉석 solo 노드는 headless 를 명시한다.
    Chat 은 텍스트 대화이지 pane 이 아니다(design §10)."""
    from backend.main import _agent_solo_structure

    doc = {"id": "hermes", "name": "Hermes", "runtime": "cli", "engine": {"model_id": "hermes"},
           "provenance": {"source": "harness-catalog"}}
    node = _agent_solo_structure("hermes", doc)["graph"]["nodes"][0]
    assert node["transport"] == "headless"
