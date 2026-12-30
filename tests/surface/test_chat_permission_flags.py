"""Chat 입력창의 권한 모드가 벤더 CLI 의 **진짜 플래그**까지 닿는가(D520) — 요청 → 러너가 받는 권한 → 어댑터의 argv 를 한 줄로 잰다.

입력창은 대화마다 Default · Read-only · Plan · Auto-edit · Full access 가운데 하나를 고르고 요청의 `permission` 에 싣는다(Default 는 싣지 않는다). 채팅 턴이
걷힌 뒤(D651 3단계) 같은 칸은 노드 하나 run(`POST /api/runs` 의 `agent` - 엄격한 권한은 `agent.strict_permission`)이 받는다 - 봇 대화 · 공유 세션이 그 길로 고른
칸을 싣는다. Approve everything · 모델만 고른 엄격한 턴 · Del 의 턴은 채팅 턴에만 있어 채팅 턴과 함께 걷혔다 - 재개가 잇는 옛 run 의 칸(`approval_mode` ·
`chat_permission`)은 아래 재개 시험이 잰다. 이 파일이 잠그는 것은 세 층이다.

  A. 요청 → 러너 — 고른 모드가 run 의 권한과 즉석 solo 노드의 권한이 되고, Default 는 아무것도 싣지 않아 지금 동작 그대로다(상속 에이전트는 edits).
  B. 러너 → 어댑터 — 그 노드에 러너가 넘기는 어댑터 단과 비공개 표지(`_research` · `_network`)를 러너와 같은 함수(`permissions.native` ·
     `permissions.call_flags`)로 짓고, 기록하는 어댑터로 실제 러너를 한 번 돌려 같은 값을 받는지 본다.
  C. 어댑터 → argv — 아래 `FLAGS` 표가 정본이다. 값은 그 CLI 의 `--help`(이 기계, 2026-10-29)와 공식 문서에서 왔다(출처는 표 위 주석). 실 서브프로세스는
     안 띄운다 — 각 어댑터 네임스페이스의 `run_cli` 를 갈아끼워 argv 만 뜬다. 고를 수 없는 모드(Kimi 의 Auto-edit · 외부 명령)는 넘길 플래그가 없다는
     것을 잰다 — 그래서 화면이 그 칸을 막는다(`tests/model/test_chat_permissions.py`).

벤더 플래그의 출처(이 기계에서 `--help` 를 돌려 읽었다 · 2026-10-29):
  Claude Code 2.1.312 — `--permission-mode <acceptEdits|auto|bypassPermissions|manual|dontAsk|plan>` · `--dangerously-skip-permissions`(문서: bypassPermissions 와
    같다) · `--tools` · `--settings`. https://code.claude.com/docs/en/permission-modes (plan 은 `-p` 에서도 막는다 · dontAsk 는 묻는 호출을 거절한다)
  Codex CLI 0.165.0 — `codex exec -s/--sandbox <read-only|workspace-write|danger-full-access>` · `--dangerously-bypass-approvals-and-sandbox` · `-c key=value`.
    https://developers.openai.com/codex/agent-approvals-security (지금 주소 learn.chatgpt.com/docs/agent-approvals-security)
  Kimi Code CLI 2.2.0 — `-p` · `--agent-file` · `--plan` · `--yolo` · `--auto`. 공식 kimi 명령 문서: "`--prompt` cannot be used with `--yolo`, `--auto`, or
    `--plan` — non-interactive mode uses `auto` permission by default" (https://www.kimi.com/code/docs/en/kimi-code-cli/reference/kimi-command.html)
  Grok Build 1.0.13 — `--permission-mode <default|acceptEdits|auto|dontAsk|bypassPermissions|plan>` · `--tools` · `--disallowed-tools` · `--no-subagents` ·
    `--disable-web-search`. https://docs.x.ai/build/features/permissions · xai-org/grok-build 사용자 안내서 22-permissions-and-safety(plan 은 "Accepted for compatibility")
  Antigravity CLI 1.3.4 — `--mode <accept-edits|plan>` · `--dangerously-skip-permissions`("Auto-approve all tool permission requests").
    https://antigravity.google/docs/cli/modes (`--dangerously-skip-permissions` 는 always-proceed 다)
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from httpx import ASGITransport, AsyncClient

from backend import chat_permissions, permissions, roster, runs_api, storage
from backend.executor.adapters import antigravity_cli, claude_cli, codex_cli, external_cli, grok_cli, kimi_cli
from backend.executor.adapters.antigravity_cli import AntigravityCLIAdapter
from backend.executor.adapters.base import RESEARCH_KEY, NETWORK_KEY, AdapterResult
from backend.executor.adapters.claude_cli import ClaudeCLIAdapter
from backend.executor.adapters.cli_common import ProcResult
from backend.executor.adapters.codex_cli import CodexCLIAdapter
from backend.executor.adapters.external_cli import ExternalCLIAdapter
from backend.executor.adapters.grok_cli import GrokCLIAdapter
from backend.executor.adapters.kimi_cli import KimiCLIAdapter
from backend.executor.team_runner import TeamRunner
from backend.main import RunManager

from _paths import REPO_ROOT
from _surface_helpers import make_surface_app
from _optional import needs_seed_roster

MODES = (None, "research", "plan", "edits", "full")     # None = Default — 요청에 싣지 않는다
WIN = sys.platform == "win32"
SOLO_POLICY = {"max_parallel": 1, "on_node_failure": "abort", "retry_per_node": 1, "workspace": "optional"}


# ── 고정물 ─────────────────────────────────────────────────────────────
@pytest.fixture
def world(tmp_path, monkeypatch):
    """registry 사본 · mock · 시작 가로채기 — `seen` 에 러너로 넘어간 (구조, 인자)를 담는다(`test_chat_dials.py` 와 같은 꼴). 앱은 공용 하네스(`make_surface_app`)가 짓는다.
    사본 로스터에 격리 모드 짝과, 그 단을 못 거는 폴백 후보를 든 짝을 더한다."""
    monkeypatch.setattr(storage, "root", lambda: tmp_path)
    monkeypatch.setenv("NABLA_MOCK", "1")
    app = make_surface_app(tmp_path, monkeypatch, adapter_cls=None)
    roster_dir = tmp_path / "registry" / "roster"
    for base, extra in (("claude", {"harness_mode": "isolated"}), ("codex", {"harness_mode": "isolated"}),
                        ("claude", {"harness_mode": "isolated", "suffix": "with-fallbacks",
                                    "fallback_models": [{"id": "hermes"}, {"id": "grok-cli"}, {"id": "antigravity"}]}),
                        ("codex", {"harness_mode": "isolated", "suffix": "with-acp-fallback",
                                   "fallback_models": [{"id": "hermes-acp"}, {"id": "claude-code"}]})):
        doc = json.loads((roster_dir / f"{base}.json").read_text(encoding="utf-8"))
        suffix = extra.pop("suffix", "isolated")
        fallbacks = extra.pop("fallback_models", None)
        doc.update(id=f"{base}-{suffix}", name=f"{base} {suffix}", **extra)
        if fallbacks:
            doc["harness"] = {**(doc.get("harness") or {}), "fallback_models": fallbacks}
        (roster_dir / f"{base}-{suffix}.json").write_text(json.dumps(doc), encoding="utf-8")
    seen: list[dict] = []

    def start(self, struct, query, mode, **kwargs):
        seen.append({"struct": struct, "kwargs": kwargs})
        return kwargs["run_id"]

    monkeypatch.setattr(RunManager, "start", start)
    return SimpleNamespace(app=app, seen=seen)


@pytest.fixture
def home(monkeypatch, tmp_path):
    """어댑터가 읽고 쓰는 홈 — 이 시험의 tmp(자식에게 가는 환경 변수까지). 격리 모드의 홈 사본이 이 기계의 실홈을 건드리지 않는다."""
    h = tmp_path / "home"
    (h / ".kimi-code").mkdir(parents=True)
    (h / ".kimi-code" / "config.toml").write_text('default_model = "kimi-code/k3"\n', encoding="utf-8")
    for name in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(name, str(h))
    if os.name == "nt":
        drive, rest = os.path.splitdrive(str(h))
        monkeypatch.setenv("HOMEDRIVE", drive)
        monkeypatch.setenv("HOMEPATH", rest)
    monkeypatch.setattr(Path, "home", staticmethod(lambda: h))
    monkeypatch.setenv("NABLA_CLI_HOME", str(tmp_path / "cli-home"))
    for name in ("CODEX_HOME", "KIMI_CODE_HOME", "GROK_HOME", "CLAUDE_CONFIG_DIR"):
        monkeypatch.delenv(name, raising=False)
    return h


@pytest.fixture
def ws(tmp_path):
    d = tmp_path / "ws"
    d.mkdir()
    return d


async def _agent_run(world, agent, **run):
    """노드 하나 run — `agent` 는 노드의 칸(엄격한 권한 · 전송로 · 재개 열쇠 …), `run` 은 run 의 칸(권한)이다."""
    async with AsyncClient(transport=ASGITransport(app=world.app), base_url="http://test") as client:
        return await client.post("/api/runs", json={"query": "hello", "agent": agent, **run})


# ── A. 요청 → 러너 ──────────────────────────────────────────────────────
# (모드, 하네스 모드) → 그 노드가 어댑터에 받는 단. Default 는 지금 규칙 그대로다: run 은 full, 상속 노드는 edits(D111), 격리 노드는 run 값.
NATIVE = {(None, "inherit"): "edits", (None, "isolated"): "full",
          **{(m, h): ("plan" if m == "research" else m) for m in MODES if m for h in ("inherit", "isolated")}}


@pytest.mark.parametrize("agent,harness_mode", [("claude", "inherit"), ("claude-isolated", "isolated"),
                                                ("codex", "inherit"), ("codex-isolated", "isolated")])
@pytest.mark.parametrize("mode", MODES)
@needs_seed_roster
async def test_a_chat_mode_reaches_the_runner_as_that_permission(world, agent, harness_mode, mode):
    # 고른 칸에는 엄격한 권한이 같이 간다(`chatPermission.permissionFields` 의 꼴 - 노드 하나 run 에서는 권한이 run 의 칸, 엄격함이 노드의 칸이다)
    response = await _agent_run(world, {"id": agent, **({"strict_permission": True} if mode else {})}, **({"permission": mode} if mode else {}))
    assert response.status_code == 200, response.text
    struct, kwargs = world.seen[-1]["struct"], world.seen[-1]["kwargs"]
    node = struct["graph"]["nodes"][0]
    if mode is None:
        # Default 는 아무것도 싣지 않는다 — run 권한은 요청에 권한이 없을 때의 값(full)이고 노드에는 권한 칸이 없다(지금 동작 그대로)
        assert kwargs["permission"] == "full" and "permission" not in node
    else:
        assert kwargs["permission"] == mode and node["permission"] == mode
    assert node["harness_mode"] == harness_mode and node["transport"] == "headless"
    doc = roster.get_agent(agent)
    native = permissions.native(node, kwargs["permission"], single_model=True, ceiling=roster.permission_ceiling(doc))
    assert native == NATIVE[(mode, harness_mode)]
    if mode is None:
        # 화면의 Default 한 줄("Keeps how this agent runs now: Auto-edit")이 말하는 단이 러너가 그 노드에 주는 단이다
        assert chat_permissions.default_level(doc) == permissions.granted(node, kwargs["permission"])


@needs_seed_roster
async def test_an_unknown_mode_is_refused_before_anything_starts(world):
    response = await _agent_run(world, {"id": "claude", "strict_permission": True}, permission="readonly")
    assert response.status_code == 400 and "permission must be one of" in response.json()["detail"]
    assert world.seen == []


@pytest.mark.parametrize("agent,mode", [("hermes", "plan"), ("opencode", "research"), ("kimi", "edits"), ("agy", "plan"),
                                        ("agy", "edits"), ("deepseek-v4-flash", "full")])
@needs_seed_roster
async def test_a_strict_turn_the_agent_cannot_enforce_never_starts(world, agent, mode):
    """화면의 판정(로스터 캐시)이 낡았거나 화면 밖에서 왔어도 서버가 시작 직전에 다시 잰다(PR #285 리뷰) — 못 거는 단은 400 이고 run 이 없다. 프롬프트의
    부탁으로 떨어져 도는 길이 없다."""
    response = await _agent_run(world, {"id": agent, "strict_permission": True}, permission=mode)
    assert response.status_code == 400, response.text
    assert response.json()["detail"].startswith(f"Permission '{mode}' can't run on this agent: ")
    assert world.seen == []


@needs_seed_roster
async def test_a_turn_without_strict_keeps_todays_behaviour(world):
    """엄격하지 않은 부름(Build 노드 패널의 솔로 호출 · 위임 Task)은 `strict_permission` 을 싣지 않는다 — 종전처럼 시작하고, 실제로 받은 수준은 run 기록이 적는다."""
    response = await _agent_run(world, {"id": "hermes"}, permission="plan")
    assert response.status_code == 200, response.text
    assert world.seen[-1]["kwargs"]["permission"] == "plan"


@needs_seed_roster
async def test_a_strict_turn_that_resumes_a_session_the_agent_cannot_reshape_never_starts(world):
    """재개 열쇠를 실은 엄격한 턴 — 재개한 세션에 도구 정책을 못 거는 에이전트(kimi 상속 모드)의 읽기 전용 단은 시작하지 않는다(PR #285 2차 리뷰: 넓은 턴에서 연
    세션을 이으면 그 세션의 도구가 그대로다). 입력창은 그 칸에서 열쇠를 싣지 않으므로(`resume: false`) 이 문은 화면 밖의 부름을 닫는다. 열쇠가 없거나 재개에도
    도구 정책을 거는 에이전트(claude)는 종전대로 시작하고 열쇠도 러너에 넘어간다."""
    refused = await _agent_run(world, {"id": "kimi", "strict_permission": True, "resume_token": "sess-from-a-wider-turn"}, permission="plan")
    assert refused.status_code == 400, refused.text
    assert refused.json()["detail"] == ("Permission 'plan' can't run on this agent: "
                                        "A resumed session keeps the tools it started with, and this agent can't change them.")
    assert world.seen == []
    fresh = await _agent_run(world, {"id": "kimi", "strict_permission": True}, permission="plan")
    assert fresh.status_code == 200, fresh.text
    kept = await _agent_run(world, {"id": "claude", "strict_permission": True, "resume_token": "sess-claude"}, permission="plan")
    assert kept.status_code == 200, kept.text
    assert world.seen[-1]["kwargs"]["session_tokens"] == {"agent": "sess-claude"}


@needs_seed_roster
async def test_a_strict_turn_in_a_terminal_never_starts(world):
    """PTY 터미널은 플래그를 못 싣는다 — 엄격한 턴이 `transport: "pty"` 를 실으면 어느 칸이든 시작하지 않는다(PR #285 2차 리뷰). Read-only 는 그보다 앞의 조사 모드 검사가
    이미 거절한다(D406 — 터미널 노드는 읽기 전용 설정을 못 싣는다). 엄격하지 않은 턴은 종전 그대로다."""
    for mode in chat_permissions.CHAT_LEVELS:
        response = await _agent_run(world, {"id": "claude", "strict_permission": True, "transport": "pty"}, permission=mode)
        assert response.status_code == 400, (mode, response.text)
        detail = response.json()["detail"]
        if mode == permissions.RESEARCH:
            assert "a terminal (pty) node cannot carry the read-only settings" in detail
        else:
            assert detail == f"Permission '{mode}' can't run on this agent: A terminal session can't take Nabla's permission flags."
    assert world.seen == []
    loose = await _agent_run(world, {"id": "claude", "transport": "pty"}, permission="plan")
    assert loose.status_code == 200, loose.text
    assert world.seen[-1]["struct"]["graph"]["nodes"][0]["transport"] == "pty"


@needs_seed_roster
async def test_a_strict_turn_drops_the_fallbacks_that_cannot_keep_the_mode(world):
    """러너는 쿼터 · 실패에서 폴백 후보로 갈아탄다 — 고른 단을 못 거는 후보(외부 명령 hermes · always-proceed 의 agy)는 그 턴의 노드에서 빠지고 거는 후보(grok)는 남는다.
    Default 와 strict 가 아닌 턴은 후보를 그대로 둔다."""
    response = await _agent_run(world, {"id": "claude-with-fallbacks", "strict_permission": True}, permission="plan")
    assert response.status_code == 200, response.text
    assert [ref["id"] for ref in world.seen[-1]["struct"]["graph"]["nodes"][0]["fallback_models"]] == ["grok-cli"]
    response = await _agent_run(world, {"id": "claude-with-fallbacks"})
    assert response.status_code == 200, response.text
    assert [ref["id"] for ref in world.seen[-1]["struct"]["graph"]["nodes"][0]["fallback_models"]] == ["hermes", "grok-cli", "antigravity"]


@needs_seed_roster
async def test_a_strict_turn_drops_a_fallback_that_keeps_the_mode_less_fully(world):
    """PR #285 3차 리뷰의 경우 그대로 — Plan 을 벤더가 다 거는 격리 codex 의 폴백으로 묻는 것만 거절하는 hermes-acp(partial)가 남으면 러너가 갈아탈 때 고른 제한이
    약해진다. 엄격한 턴은 그 후보를 빼고 같은 세기로 거는 claude-code 는 남긴다. Full access 는 둘 다 남는다."""
    response = await _agent_run(world, {"id": "codex-with-acp-fallback", "strict_permission": True}, permission="plan")
    assert response.status_code == 200, response.text
    assert [ref["id"] for ref in world.seen[-1]["struct"]["graph"]["nodes"][0]["fallback_models"]] == ["claude-code"]
    response = await _agent_run(world, {"id": "codex-with-acp-fallback", "strict_permission": True}, permission="full")
    assert response.status_code == 200, response.text
    assert [ref["id"] for ref in world.seen[-1]["struct"]["graph"]["nodes"][0]["fallback_models"]] == ["hermes-acp", "claude-code"]


@needs_seed_roster
async def test_own_settings_turns_run_only_where_some_mode_is_enforced(world, monkeypatch):
    """입력창의 자기 설정 칸은 `strict_permission` 만 싣는다 — 서버는 그 에이전트가 어떤 칸도 못 걸면 400 이고 run 이 없다(owner 결정: 못 거는 에이전트는
    막힌다, PR #285 5차 리뷰). 칸 하나라도 거는 에이전트는 종전처럼 자기 설정으로 돈다. `strict_permission` 이 없는 부름(입력창 밖)은 종전 그대로다."""
    ok = await _agent_run(world, {"id": "claude", "strict_permission": True})
    assert ok.status_code == 200, ok.text
    # 권한이 없는 요청의 규칙 그대로 — run 은 full(D401)이고 노드에는 권한 칸이 없어 에이전트의 기본 단으로 돈다
    assert world.seen[-1]["kwargs"]["permission"] == "full" and "approval_mode" not in world.seen[-1]["kwargs"]
    assert "permission" not in world.seen[-1]["struct"]["graph"]["nodes"][0]
    assert world.seen[-1]["kwargs"]["chat_permission"] == "agent"
    count = len(world.seen)
    monkeypatch.setattr(external_cli, "full_flags", lambda command: [])     # 카탈로그가 승인 우회 플래그를 모르는 외부 명령 — 어떤 칸도 못 건다
    refused = await _agent_run(world, {"id": "hermes", "strict_permission": True})
    assert refused.status_code == 400, refused.text
    assert refused.json()["detail"] == ("Agent's own settings can't run on this agent: "
                                        "Nabla can't enforce any mode for this agent, so it can't run in Chat.")
    assert len(world.seen) == count
    loose = await _agent_run(world, {"id": "hermes"})
    assert loose.status_code == 200, loose.text
    assert "chat_permission" not in world.seen[-1]["kwargs"]


@needs_seed_roster
async def test_the_run_records_the_mode_the_composer_picked(world):
    """고른 칸은 run 의 `chat_permission` 이 된다(재개가 같은 판정을 다시 한다) — 엄격한 단 · 자기 설정. 엄격하지 않은 단은 남기지 않는다(입력창이 아닌 부름이다).
    채팅 턴의 Approve everything(`approve`)은 그 턴과 함께 걷혔다 - 옛 run 의 그 칸은 재개 시험이 잰다."""
    for agent, run, want in (({"strict_permission": True}, {"permission": "plan"}, "plan"), ({"strict_permission": True}, {}, "agent"),
                             ({}, {"permission": "plan"}, None)):
        response = await _agent_run(world, {"id": "claude", **agent}, **run)
        assert response.status_code == 200, (agent, run, response.text)
        assert world.seen[-1]["kwargs"].get("chat_permission") == want, (agent, run)


@needs_seed_roster
async def test_a_resumed_turn_keeps_approve_everything(world, monkeypatch):
    """재개는 원래 run 의 승인 모드를 잇는다 — 안 이으면 모든 행동에 승인을 걸고 시작한 Chat 턴이 재개에서 전역 정책으로 풀린다. 그 칸이 없는 옛 run 은 종전 그대로다.
    재개할 구조는 같은 claude 의 노드 하나 run 이 짓는 것이다(기록의 칸이 승인 모드를 정한다)."""
    await _agent_run(world, {"id": "claude"})
    struct = world.seen[-1]["struct"]
    runs = {"rprev000001": {"run_id": "rprev000001", "status": "stopped", "structure": struct, "query": "hello", "mode": "chat",
                            "source": "chat", "permission": "full", "approval_mode": "all"},
            "rprev000002": {"run_id": "rprev000002", "status": "stopped", "structure": struct, "query": "hello", "mode": "chat",
                            "source": "chat", "permission": "full"}}
    monkeypatch.setattr(storage, "get_run", lambda rid: runs.get(rid))
    async with AsyncClient(transport=ASGITransport(app=world.app), base_url="http://test") as client:
        first = await client.post("/api/runs/rprev000001/resume")
        assert first.status_code == 200, first.text
        assert world.seen[-1]["kwargs"]["approval_mode"] == "all"
        second = await client.post("/api/runs/rprev000002/resume")
        assert second.status_code == 200, second.text
        assert "approval_mode" not in world.seen[-1]["kwargs"]


@needs_seed_roster
async def test_a_resume_rechecks_the_picked_mode_and_keeps_the_conversation(world, monkeypatch):
    """재개 직전의 집행(PR #285 5차 리뷰) — run 이 기록한 칸(`chat_permission`)으로 시작 때와 같은 판정을 지금의 카탈로그로 다시 한다. 못 걸면 400 이고 run 이
    없다. 지금은 못 거는 폴백 후보(여기서는 시작 뒤에 다시 붙은 hermes-acp)는 그 재개의 노드에서 빠진다. 칸과 대화 id 는 새 run 으로 이어진다 — 다음 재개도
    같은 판정을 하고, 승인 감사의 대화 칸이 비지 않는다."""
    await _agent_run(world, {"id": "codex-with-acp-fallback", "strict_permission": True}, permission="plan")
    plan_struct = json.loads(json.dumps(world.seen[-1]["struct"]))
    plan_struct["graph"]["nodes"][0]["fallback_models"] = [{"id": "hermes-acp"}, {"id": "claude-code"}]
    await _agent_run(world, {"id": "codex-isolated", "strict_permission": True}, permission="full")
    codex_struct = world.seen[-1]["struct"]
    claude_ok = await _agent_run(world, {"id": "claude"})            # 기록의 칸(`approval_mode` · `chat_permission`)이 재개의 판정을 정한다
    assert claude_ok.status_code == 200, claude_ok.text
    claude_struct = world.seen[-1]["struct"]
    chat = "20261029-120000-ab12"
    runs = {"rprev000003": {"run_id": "rprev000003", "status": "stopped", "structure": plan_struct, "query": "hello", "mode": "chat",
                            "source": "chat", "permission": "plan", "chat_permission": "plan", "chat_session_id": chat},
            "rprev000004": {"run_id": "rprev000004", "status": "stopped", "structure": codex_struct, "query": "hello", "mode": "chat",
                            "source": "chat", "permission": "full", "chat_permission": "approve", "approval_mode": "all"},
            # 단과 Approve everything 을 함께 실은 기록(7 · 8차 리뷰) — 그 조합은 이제 받지 않으므로 그런 기록은 잇지 않는다
            "rprev000005": {"run_id": "rprev000005", "status": "stopped", "structure": codex_struct, "query": "hello", "mode": "chat",
                            "source": "chat", "permission": "full", "chat_permission": "full", "approval_mode": "all"},
            # 칸은 approve 인데 저장된 실효 권한이 plan 인 기록 · 옛 `plan_mode` 기록(10차 리뷰) — Claude 는 plan 에서도 모든 도구를 묻지만 같은 조합이라 잇지 않는다
            "rprev000006": {"run_id": "rprev000006", "status": "stopped", "structure": claude_struct, "query": "hello", "mode": "chat",
                            "source": "chat", "permission": "plan", "chat_permission": "approve", "approval_mode": "all"},
            "rprev000007": {"run_id": "rprev000007", "status": "stopped", "structure": claude_struct, "query": "hello", "mode": "chat",
                            "source": "chat", "plan_mode": True, "approval_mode": "all"}}
    monkeypatch.setattr(storage, "get_run", lambda rid: runs.get(rid))
    async with AsyncClient(transport=ASGITransport(app=world.app), base_url="http://test") as client:
        kept = await client.post("/api/runs/rprev000003/resume")
        assert kept.status_code == 200, kept.text
        resumed = world.seen[-1]
        assert [ref["id"] for ref in resumed["struct"]["graph"]["nodes"][0]["fallback_models"]] == ["claude-code"]
        assert resumed["kwargs"]["chat_permission"] == "plan" and resumed["kwargs"]["chat_session_id"] == chat
        count = len(world.seen)
        refused = await client.post("/api/runs/rprev000004/resume")
        assert refused.status_code == 400, refused.text
        assert refused.json()["detail"] == ("This run can't resume with its permission mode: "
                                            "This agent can't ask before each action, so Nabla can't hold every step for approval.")
        assert len(world.seen) == count
        for rid in ("rprev000005", "rprev000006", "rprev000007"):
            combined = await client.post(f"/api/runs/{rid}/resume")
            assert combined.status_code == 400, (rid, combined.text)
            assert combined.json()["detail"] == ("This run can't resume with its permission mode: "
                                                 "Approve everything can't be combined with a permission mode.")
        assert len(world.seen) == count


@needs_seed_roster
async def test_a_resume_keeps_the_runs_memory_owner(world, monkeypatch):
    """기억 주인(D580) — 웹 재개도 기록의 `memory_owner` 를 새 run 으로 잇는다(`chat_permissions.carried`). 로컬 주인의 run 은 칸이 없고 재개도 싣지 않는다."""
    started = await _agent_run(world, {"id": "claude"})
    assert started.status_code == 200, started.text
    person = "usr_" + "b" * 32
    runs = {rid: {"run_id": rid, "status": "stopped", "structure": world.seen[-1]["struct"], "query": "hello", "mode": "chat",
                  "source": "chat", "permission": "plan", **extra}
            for rid, extra in (("rprev000008", {"memory_owner": person}), ("rprev000009", {}))}
    monkeypatch.setattr(storage, "get_run", lambda rid: runs.get(rid))
    async with AsyncClient(transport=ASGITransport(app=world.app), base_url="http://test") as client:
        theirs = await client.post("/api/runs/rprev000008/resume")
        assert theirs.status_code == 200, theirs.text
        assert world.seen[-1]["kwargs"]["memory_owner"] == person
        local = await client.post("/api/runs/rprev000009/resume")
        assert local.status_code == 200, local.text
        assert "memory_owner" not in world.seen[-1]["kwargs"]


# ── B. 러너 → 어댑터 ────────────────────────────────────────────────────
def _turn(mode, harness_mode):
    """그 모드의 Chat 턴에서 어댑터가 받는 (단, 노드 사본) — 러너의 `_node_permission` · `_call_flags` 와 같은 함수다."""
    spec = {"id": "agent", "harness_mode": harness_mode, "transport": "headless", **({"permission": mode} if mode else {})}
    run = permissions.from_request(mode)
    native = permissions.native(spec, run, single_model=True)
    return native, {**spec, **permissions.call_flags(spec, run, SOLO_POLICY)}


@pytest.mark.parametrize("mode", MODES)
def test_the_runner_hands_the_adapter_that_level_and_marks(tmp_path, mode):
    """실제 러너를 한 번 돌린다 — 기록하는 어댑터가 받은 단과 표지가 `_turn` 이 지은 것과 같다(B 의 함수가 러너의 것과 갈라지지 않게)."""
    seen = []

    class Recorder:
        supports_session = False

        def __init__(self, entry):
            self.model_entry, self.model_id = entry, entry.get("id")

        async def call(self, prompt, node_spec, ws, *, permission="full", **_kw):
            seen.append((permission, node_spec.get(RESEARCH_KEY), node_spec.get(NETWORK_KEY)))
            return AdapterResult(text="ok", duration=0.01, tokens={"input": 1, "output": 1})

    doc = {"id": "probe", "name": "Probe", "runtime": "cli", "engine": {"model_id": "claude-code"}, "harness_mode": "inherit"}
    struct = runs_api._agent_solo_structure("probe", doc, permission=mode)
    node = struct["graph"]["nodes"][0]
    node.update(model={"id": "claude-code"}, harness_mode="inherit")      # 평탄화가 로스터에서 얹는 칸(`roster.node_overlay`)
    node.pop("agent_ref")
    runner = TeamRunner(struct, "q", registry_dir=REPO_ROOT / "registry", runs_root=tmp_path / "runs",
                         adapter_factory=Recorder, models=storage.list_models(), mode="cli",
                         permission=permissions.from_request(mode))
    asyncio.run(runner.run())
    native, call = _turn(mode, "inherit")
    assert seen == [(native, call.get(RESEARCH_KEY), call.get(NETWORK_KEY))]


# ── C. 어댑터 → argv ────────────────────────────────────────────────────
def _argv(monkeypatch, mod, adapter, node, ws, permission, *, stdout="", keep=()):
    """어댑터를 한 번 부르고 argv 와, 호출 **도중**에만 있는 파일(kimi 의 에이전트 파일)의 내용을 돌려준다."""
    cap: dict = {"files": {}}

    async def _run(args, *, cwd, env, input_text=None, timeout=300.0, **_kw):
        cap["args"] = [str(a) for a in args]
        for flag in keep:
            if flag in args:
                cap["files"][flag] = Path(args[args.index(flag) + 1]).read_text(encoding="utf-8")
        if "-o" in args:                              # codex 의 마지막 메시지 파일
            Path(args[args.index("-o") + 1]).write_text("OK", encoding="utf-8")
        return ProcResult(0, stdout, "", 0.1, False)

    monkeypatch.setattr(mod, "run_cli", _run)
    asyncio.run(adapter.call("p", node, ws, permission=permission))
    return cap


def _has(args, want):
    return any(args[i:i + len(want)] == want for i in range(len(args)))


def _value(args, flag):
    return args[args.index(flag) + 1]


CLAUDE = {"id": "claude-code", "interface": "cli", "command": "claude", "cli_model": "claude-sonnet-5"}
CODEX = {"id": "codex", "interface": "cli", "command": "codex"}
KIMI = {"id": "kimi", "interface": "cli", "command": "kimi", "cli_model": "kimi-code/k3"}
GROK = {"id": "grok-cli", "interface": "cli", "command": "grok"}
AGY = {"id": "antigravity", "interface": "cli", "command": "agy"}

# 모드 → 그 CLI 의 argv 에 꼭 있어야 하는 토막들 · 없어야 하는 플래그. Default 는 그 하네스 모드의 단(`NATIVE`)과 같은 줄을 쓴다.
CLAUDE_FLAGS = {
    "research": ([["--permission-mode", "dontAsk"], ["--tools", "Read,Glob,Grep"]], ["--dangerously-skip-permissions"]),
    "plan": ([["--permission-mode", "plan"]], ["--dangerously-skip-permissions"]),
    "edits": ([["--permission-mode", "acceptEdits"]], ["--dangerously-skip-permissions"]),
    "full": ([["--dangerously-skip-permissions"]], ["--permission-mode"]),
}
CODEX_FLAGS = {
    "research": ([["--sandbox", "read-only"], ["-c", "web_search=disabled"]], ["--dangerously-bypass-approvals-and-sandbox"]),
    "plan": ([["--sandbox", "read-only"]], ["--dangerously-bypass-approvals-and-sandbox"]),
    # Windows 의 workspace-write 는 셸 프로세스 생성 자체를 막는다(`codex_cli._perm_args`, 2026-09-03 실측) — 그래서 화면은 이 칸에 그 사실을 단다
    "edits": ([["--sandbox", "danger-full-access" if WIN else "workspace-write"]], ["--dangerously-bypass-approvals-and-sandbox"]),
    "full": ([["--dangerously-bypass-approvals-and-sandbox"]], ["--sandbox"]),
}
GROK_FLAGS = {
    "research": ([["--permission-mode", "plan"], ["--tools", "read_file,grep,list_dir"],
                  ["--disallowed-tools", "Agent,use_tool,search_tool"], ["--no-subagents"], ["--disable-web-search"]], []),
    "plan": ([["--permission-mode", "plan"], ["--tools", "read_file,grep,list_dir,web_search,web_fetch"],
              ["--disallowed-tools", "Agent,use_tool,search_tool"], ["--no-subagents"]], ["--disable-web-search"]),
    "edits": ([["--permission-mode", "acceptEdits"]], ["--tools"]),
    "full": ([["--permission-mode", "bypassPermissions"]], ["--tools"]),
}
# agy 는 늘 `--dangerously-skip-permissions`(always-proceed)와 같이 돈다 — 단은 `--mode` 만 가른다. 그래서 화면은 네 칸 모두 "덜 걸린다" 고 말한다
AGY_FLAGS = {
    "research": ([["--dangerously-skip-permissions"], ["--mode", "plan"]], []),
    "plan": ([["--dangerously-skip-permissions"], ["--mode", "plan"]], []),
    "edits": ([["--dangerously-skip-permissions"], ["--mode", "accept-edits"]], []),
    "full": ([["--dangerously-skip-permissions"]], ["--mode"]),
}
VENDORS = {
    "claude": (claude_cli, ClaudeCLIAdapter, CLAUDE, CLAUDE_FLAGS, json.dumps({"result": "x", "usage": {}, "session_id": "s"})),
    "codex": (codex_cli, CodexCLIAdapter, CODEX, CODEX_FLAGS, ""),
    "grok": (grok_cli, GrokCLIAdapter, GROK, GROK_FLAGS, json.dumps({"text": "x", "usage": {}})),
    "agy": (antigravity_cli, AntigravityCLIAdapter, AGY, AGY_FLAGS, "PONG"),
}


@pytest.mark.parametrize("harness_mode", ["isolated", "inherit"])
@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("vendor", sorted(VENDORS))
def test_each_mode_reaches_the_vendor_cli_as_its_real_flags(monkeypatch, home, ws, vendor, mode, harness_mode):
    mod, cls, entry, table, stdout = VENDORS[vendor]
    native, node = _turn(mode, harness_mode)
    args = _argv(monkeypatch, mod, cls(entry), node, ws, native, stdout=stdout)["args"]
    row = mode if mode else ("edits" if harness_mode == "inherit" else "full")     # Default 는 그 하네스 모드의 단(`NATIVE`)이다
    present, absent = table[row]
    for want in present:
        assert _has(args, want), (vendor, mode, harness_mode, want, args)
    for flag in absent:
        assert flag not in args, (vendor, mode, harness_mode, flag, args)


def test_claude_plan_also_turns_off_the_shell_classifier(monkeypatch, home, ws):
    """Claude 의 plan 모드는 auto 분류기가 셸 명령을 통과시킬 수 있다(공식 문서 `useAutoModeDuringPlan`, 기본 켜짐) — Plan 칸은 그것을 끈 채로 간다."""
    native, node = _turn("plan", "inherit")
    args = _argv(monkeypatch, claude_cli, ClaudeCLIAdapter(CLAUDE), node, ws, native, stdout="{}")["args"]
    assert json.loads(Path(_value(args, "--settings")).read_text(encoding="utf-8"))["useAutoModeDuringPlan"] is False


@pytest.mark.parametrize("harness_mode", ["isolated", "inherit"])
@pytest.mark.parametrize("mode,tools", [("research", ("Read", "Grep", "Glob", "ReadMediaFile", "TodoList")),
                                        ("plan", kimi_cli._PLAN_TOOLS)])
def test_kimi_read_only_modes_bind_a_read_only_tool_list(monkeypatch, home, ws, mode, tools, harness_mode):
    """Kimi 의 `-p` 는 `--plan` 을 받지 않는다(공식 문서) — 읽기 전용은 도구를 읽기 도구만 남긴 에이전트 파일(`--agent-file`)로 건다. Read-only 는 웹 도구도 뺀다."""
    native, node = _turn(mode, harness_mode)
    cap = _argv(monkeypatch, kimi_cli, KimiCLIAdapter(KIMI), node, ws, native, keep=("--agent-file",))
    assert "--plan" not in cap["args"] and "--yolo" not in cap["args"] and "--auto" not in cap["args"]
    head = cap["files"]["--agent-file"].split("---")[1]
    listed = [ln.strip()[2:] for ln in head.split("disallowedTools")[0].splitlines() if ln.strip().startswith("- ")]
    assert tuple(listed) == tuple(tools)


@pytest.mark.parametrize("mode", [None, "edits", "full"])
def test_kimi_has_no_flag_for_auto_edit(monkeypatch, home, ws, mode):
    """Kimi 의 `-p` 는 늘 auto 권한이다 — Auto-edit · Full access · Default 는 도구를 줄이지 않는다. Auto-edit 에 걸 장치가 없어 화면은 그 칸을 막는다."""
    native, node = _turn(mode, "inherit")
    cap = _argv(monkeypatch, kimi_cli, KimiCLIAdapter(KIMI), node, ws, native)
    assert "--agent-file" not in cap["args"] and "--plan" not in cap["args"]


@pytest.mark.parametrize("command,flags", [("hermes", ["--yolo"]), ("opencode", ["--auto"]), ("cursor-agent", ["--yolo"])])
@pytest.mark.parametrize("mode", MODES)
def test_an_external_command_gets_the_catalog_bypass_flag_only_at_full(monkeypatch, home, ws, mode, command, flags):
    """외부 명령(`adapter: external` — hermes · opencode · cursor 의 명령 등록)은 선언한 argv 그대로이고, Full 단만 카탈로그의 승인 우회 플래그가 맨 뒤에 붙는다.
    그 앞에 두면 `hermes -z <글>` 처럼 값을 받는 옵션과 그 값 사이로 끼어든다. 제한 단에는 넘길 플래그가 없어 화면이 그 칸을 막는다."""
    entry = {"id": command, "interface": "cli", "adapter": "external", "command": command, "cli": {"args": ["-z", "{prompt}"], "output": "text"}}
    native, node = _turn(mode, "inherit")
    args = _argv(monkeypatch, external_cli, ExternalCLIAdapter(entry), node, ws, native, stdout="ok")["args"]
    assert args[:2] == [command, "-z"], args
    assert args[3:] == (flags if native == "full" else []), args


@pytest.mark.parametrize("harness_mode", ["inherit", "isolated"])
def test_a_chat_nobody_picked_a_mode_for_gets_no_bypass_flag(monkeypatch, home, ws, harness_mode):
    """고르지 않은 대화는 run 단이 full 이어도 노드에 권한 칸이 없다 — 사람이 고르지 않았으면 승인 우회 플래그가 실리지 않는다. 격리 모드도 같다: 이 어댑터는 HOME 을 옮기지
    않으므로 플래그가 붙으면 개인 MCP · 훅이 승인 없이 돈다(D111 이 막은 조합이다)."""
    entry = {"id": "hermes", "interface": "cli", "adapter": "external", "command": "hermes", "cli": {"args": ["-z", "{prompt}"], "output": "text"}}
    node = {"id": "n", "harness_mode": harness_mode}
    args = _argv(monkeypatch, external_cli, ExternalCLIAdapter(entry), node, ws, "full", stdout="ok")["args"]
    assert args == ["hermes", "-z", args[2]], args


@pytest.mark.parametrize("effective", ["plan", "edits"])
def test_a_node_saved_at_full_gets_no_bypass_flag_when_the_runner_lowered_it(monkeypatch, home, ws, effective):
    """Full 로 저장한 Hermes 노드를 Plan 으로 돌리거나 상한(D195)이 낮추면 러너는 낮춘 단을 넘긴다 — 노드에 남은 글자로 `--yolo` 가 붙으면 읽기 전용 실행이 승인 없이 쓴다."""
    entry = {"id": "hermes", "interface": "cli", "adapter": "external", "command": "hermes", "cli": {"args": ["-z", "{prompt}"], "output": "text"}}
    node = {"id": "n", "harness_mode": "inherit", "permission": "full"}
    args = _argv(monkeypatch, external_cli, ExternalCLIAdapter(entry), node, ws, effective, stdout="ok")["args"]
    assert args == ["hermes", "-z", args[2]], args


def test_a_cli_outside_the_catalog_gets_no_flag_at_full(monkeypatch, home, ws):
    entry = {"id": "local-tool", "interface": "cli", "adapter": "external", "command": "local-tool", "cli": {"args": ["{prompt}"], "output": "text"}}
    native, node = _turn("full", "inherit")
    assert len(_argv(monkeypatch, external_cli, ExternalCLIAdapter(entry), node, ws, native, stdout="ok")["args"]) == 2


def test_the_resume_form_keeps_the_bypass_flag(ws):
    """재개는 호출 형태를 통째로 갈아끼운다 — 그 길에서 Full 이 풀리면 앞 턴이 고친 파일을 다음 턴이 못 고친다."""
    cli = {"args": ["-z", "{prompt}"], "output": "text"}
    node = {"id": "n", "memory": "session", "_engine": {"resume": {"args": ["--resume", "latest", "-z", "{prompt}"]}}}
    args = external_cli.run_argv("hermes", cli, node, {"prompt": "go", "session": "tok"}, resume_token="tok", use_stdin=False, workspace_dir=ws, permission="full")
    assert args == ["hermes", "--resume", "latest", "-z", "go", "--yolo"]


@pytest.mark.parametrize("row,expect", [
    # ACP 는 세션 모드(`session/set_mode`)와 `session/new` 의 `_meta` 로 단을 건다 — 엔트리(registry/models.json)가 실측한 값이다(D135, 2026-09-28)
    ("opencode-acp", {"plan": ("plan", None)}),
    ("hermes-acp", {"full": ("dont_ask", None), "edits": ("default", None), "plan": ("default", None)}),
    ("grok-acp", {"full": (None, {"yoloMode": True}), "edits": (None, {"yoloMode": False, "autoMode": False}),
                  "plan": (None, {"yoloMode": False, "autoMode": False})}),
    ("kimi-acp", {"full": ("default", None), "edits": ("default", None), "plan": ("default", None)}),
])
def test_acp_agents_take_the_session_mode_their_entry_declares(row, expect):
    from backend.executor.adapters.acp_cli import AcpCLIAdapter

    entry = next(m for m in storage.read_model_rows() if m.get("id") == row)
    adapter = AcpCLIAdapter(entry)
    for level, (mode_id, meta) in expect.items():
        assert adapter._per_permission("modes", level) == mode_id, (row, level)
        assert adapter._per_permission("new_meta", level) == meta, (row, level)
