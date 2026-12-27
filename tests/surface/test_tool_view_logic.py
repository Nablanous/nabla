"""에이전트 상세의 도구 줄이 말하는 사실 — `frontend/src/features/marketplace/toolView.js`(D661 1 · D662 4)와 Engine 구역의 사실 줄(`features/agent-hub/engineAgent.js` 의
`engineFacts` · `eligibilityNotes`)을 node 로 불러 잰다.

`worksIn` 은 서버의 `surfaces` 로 `Works in: Runs · Chat` 한 줄과 닿지 않는 자리의 까닭을 짓는다 - Chat 은 실제 CLI 로 재기 전에는 `Chat (not yet measured)` 다(D661 6).
`deliveryView` · `chatDeliveryView` 는 앱이 Runs · Chat 에 닿는 길의 표 한 줄(`delivery` · `chat_delivery`)을 화면 글로 바꾼다 - 수단(`method`, 명령 줄의 깃발 같은
구현 낱말)은 화면에 오르지 않는다(C11).
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess

import pytest

from _paths import REPO_ROOT

TOOL_VIEW = REPO_ROOT / "frontend" / "src" / "features" / "marketplace" / "toolView.js"
ENGINE_AGENT = REPO_ROOT / "frontend" / "src" / "features" / "agent-hub" / "engineAgent.js"

RUNNER = r"""
import { pathToFileURL } from 'node:url'
import { readFileSync } from 'node:fs'
const [modPath, callsPath] = process.argv.slice(2)
const mod = await import(pathToFileURL(modPath).href)
const calls = JSON.parse(readFileSync(callsPath, 'utf8'))
process.stdout.write(JSON.stringify(calls.map(([fn, args]) => {
  const value = mod[fn]
  return (typeof value === 'function' ? value(...args) : value) ?? null
})))
"""

SERVER_METHOD = "--mcp-config <call folder>/mcp.json for each call (--strict-mcp-config in a clean run)"
CHAT_BASE = "In Chat, installed agents run without Nabla's apps"
NEEDS_SETTING = "Needs a project setting Nabla cannot store yet"


def _node() -> str:
    node = shutil.which("node")
    if not node:
        stop = pytest.fail if os.environ.get("NABLA_REQUIRE_FRONTEND_TOOLS") else pytest.skip
        stop("node 가 PATH 에 없다 — 프런트 판정은 node 로 부른다")
    return node


def _js(tmp_path, *calls, module=TOOL_VIEW):
    node = _node()
    runner = tmp_path / "tool-view.mjs"
    runner.write_text(RUNNER, encoding="utf-8")
    data = tmp_path / "calls.json"
    data.write_text(json.dumps([[fn, args] for fn, args in calls], ensure_ascii=False), encoding="utf-8")
    proc = subprocess.run([node, str(runner), str(module), str(data)], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert proc.returncode == 0, proc.stderr[-2000:]
    return json.loads(proc.stdout)


def _surfaces(runs=(True, None), chat=(True, None, False)):
    return {"runs": {"reachable": runs[0], "reason": runs[1]}, "chat": {"reachable": chat[0], "reason": chat[1], "measured": chat[2]}}


def test_surfaces_are_read_safely_and_never_claim_more_than_the_server_said(tmp_path):
    out = _js(
        tmp_path,
        ("surfacesOf", [None]),
        ("surfacesOf", [{}]),
        ("surfacesOf", [{"runs": {"reachable": "yes"}, "chat": {"reachable": True, "measured": "true"}}]),
        ("surfacesOf", [_surfaces(chat=(False, CHAT_BASE, True))]),
    )
    assert out[0] is None
    # 칸이 빠지면 닿지 않는다
    assert out[1] == {"runs": {"reachable": False, "reason": ""}, "chat": {"reachable": False, "reason": "", "measured": False}}
    # 참이라고 말해야 닿고, 쟀다고 말해야 쟀다
    assert out[2] == {"runs": {"reachable": False, "reason": ""}, "chat": {"reachable": True, "reason": "", "measured": False}}
    # 닿지 않는 Chat 은 잰 것이 아니다
    assert out[3]["chat"] == {"reachable": False, "reason": CHAT_BASE, "measured": False}


def test_works_in_names_runs_and_chat_and_says_chat_is_not_yet_measured_until_measured(tmp_path):
    out = _js(
        tmp_path,
        ("worksIn", [_surfaces()]),
        ("worksIn", [_surfaces(chat=(True, None, True))]),
        ("worksIn", [_surfaces(chat=(False, CHAT_BASE, False))]),
        ("worksIn", [_surfaces(runs=(False, "Not available for agents running in WSL yet"), chat=(False, CHAT_BASE, False))]),
        ("worksIn", [None]),
        ("worksIn", [{"runs": {"reachable": True}}]),
    )
    assert out[0] == {"places": ["Runs", "Chat (not yet measured)"], "text": "Works in: Runs · Chat (not yet measured)", "tone": "ok", "reasons": []}
    assert out[1]["text"] == "Works in: Runs · Chat"
    assert out[2] == {"places": ["Runs"], "text": "Works in: Runs", "tone": "ok", "reasons": [{"place": "Chat", "text": CHAT_BASE}]}
    assert out[3]["text"] == "Not usable yet" and out[3]["tone"] == "warn"
    assert out[3]["reasons"] == [{"place": "Runs", "text": "Not available for agents running in WSL yet"}, {"place": "Chat", "text": CHAT_BASE}]
    assert out[4] is None and out[5] is None


def test_works_in_keeps_only_the_apps_own_reasons_when_the_agent_already_says_its_own(tmp_path):
    """에이전트 단의 까닭(기본 에이전트는 Chat 에서 Nabla 의 앱 없이 돈다)은 목록 머리에 한 번 선다 - 줄마다 되풀이하지 않고 그 앱만의 까닭(Supabase 의 설정)만 남긴다.
    두 자리의 까닭이 같으면 한 줄로 모은다."""
    agent = _surfaces(chat=(False, CHAT_BASE, False))
    supabase = _surfaces(runs=(False, NEEDS_SETTING), chat=(False, CHAT_BASE, False))
    special = _surfaces(chat=(True, None, False))
    supabase_special = _surfaces(runs=(False, NEEDS_SETTING), chat=(False, NEEDS_SETTING, False))
    out = _js(
        tmp_path,
        ("worksIn", [_surfaces(chat=(False, CHAT_BASE, False)), agent]),
        ("worksIn", [supabase, agent]),
        ("worksIn", [supabase_special, special]),
        ("worksIn", [supabase_special]),
    )
    assert out[0]["reasons"] == [] and out[0]["text"] == "Works in: Runs"
    assert out[1]["reasons"] == [{"place": "Runs", "text": NEEDS_SETTING}] and out[1]["tone"] == "warn"
    assert out[2]["reasons"] == [{"place": "Runs and Chat", "text": NEEDS_SETTING}]
    assert out[3]["reasons"] == [{"place": "Runs and Chat", "text": NEEDS_SETTING}]


def test_delivery_lines_name_the_runner_its_check_and_never_the_method(tmp_path):
    verified = {"id": "claude", "name": "Claude Code", "status": "verified", "method": SERVER_METHOD, "checked": "2026-10-28", "cli": "2.1.0",
                "result": "Listed and called a tool", "source_url": None}
    attached = {"id": "kimi", "name": "Kimi Code (ACP)", "status": "attached", "method": "mcpServers in ACP session/new", "checked": "2026-10-28", "cli": None}
    blocked = {"id": "grok", "name": "Grok", "status": "blocked", "method": "None per call"}
    chat = {"id": "chat:claudeAgent", "name": "Chat (Claude Code)", "method": "nabla-apps relay", "measured": False, "checked": None, "cli": None, "result": None}
    measured = {**chat, "measured": True, "checked": "2026-11-19", "cli": "2.1.3", "result": "Called read_file after an approval card"}
    out = _js(
        tmp_path,
        ("deliveryView", [verified]),
        ("deliveryView", [attached]),
        ("deliveryView", [blocked]),
        ("deliveryView", [None]),
        ("chatDeliveryView", [chat]),
        ("chatDeliveryView", [measured]),
        ("chatDeliveryView", [{**chat, "measured": True}]),
        ("chatDeliveryView", [None]),
    )
    assert out[0] == {"place": "Runs", "name": "Claude Code", "text": "checked · CLI 2.1.0 · 2026-10-28", "tone": "ok", "title": "Listed and called a tool"}
    assert out[1] == {"place": "Runs", "name": "Kimi Code (ACP)", "text": "tools listed, not called yet · 2026-10-28", "tone": "ok"}
    assert out[2] == {"place": "Runs", "name": "Grok", "text": "not available", "tone": "warn"}
    assert out[3] is None
    # 머리는 `Chat` 칸 아래에 그리므로 서버 이름 `Chat (Claude Code)` 의 괄호 안만 쓴다
    assert out[4] == {"place": "Chat", "name": "Claude Code", "text": "not yet measured", "tone": "unknown"}
    assert out[5] == {"place": "Chat", "name": "Claude Code", "text": "checked · CLI 2.1.3 · 2026-11-19", "tone": "ok",
                      "title": "Called read_file after an approval card"}
    assert out[6]["text"] == "not yet measured"                                    # 쟀다고 하면서 날이 없으면 잰 것이 아니다
    assert out[7] is None
    rendered = json.dumps(out)
    for word in ("--mcp-config", "mcpServers", "nabla-apps", "relay", "session/new"):
        assert word not in rendered


def test_the_engine_section_shows_base_model_ceiling_and_the_lists_notes(tmp_path):
    """Engine 구역의 사실 줄 - 엔진 목록이 이미 주는 것(기반 · 모델 · 가장 넓은 권한)을 읽기 전용으로 보이고(상한은 만든 뒤 바꿀 수 없다), 목록의 덧말
    (`eligibility.notes` - 예산에 들지 못해 빠진 스킬 · 모델이 모르는 강도)을 그대로 보인다. 드라이버 id · 엔진 모드 이름은 화면 글이 아니다(C11)."""
    row = {"agentId": "code_reviewer", "baseDriver": "claudeAgent", "model": "claude-opus-4-5", "runtimeModeCeiling": "approval-required",
           "eligibility": {"eligible": True, "inChat": True, "reasons": [], "notes": ["Some skills do not fit the skill budget and are left out: release_notes", "", 7]}}
    out = _js(
        tmp_path,
        ("engineFacts", [row]),
        ("engineFacts", [{**row, "baseDriver": "codex", "model": None, "runtimeModeCeiling": "auto-accept-edits"}]),
        ("engineFacts", [{**row, "baseDriver": "other", "model": None, "runtimeModeCeiling": "full-access"}]),
        ("engineFacts", [None]),
        ("eligibilityNotes", [row]),
        ("eligibilityNotes", [{"eligibility": {"notes": "not a list"}}]),
        ("eligibilityNotes", [None]),
        # 가장 넓은 권한은 Nabla 의 상한(`permissionCeiling`)이 정한다 - approval-required 는 plan · research 둘 다라 그 칸만으로는 줄을 세우지 않는다
        ("engineFacts", [{**row, "permissionCeiling": "plan"}]),
        ("engineFacts", [{**row, "permissionCeiling": "research"}]),
        ("engineFacts", [{**row, "permissionCeiling": "full", "runtimeModeCeiling": "full-access"}]),
        ("engineFacts", [{**row, "permissionCeiling": "approve"}]),
        module=ENGINE_AGENT,
    )
    # 옛 답(상한 칸 없음)의 approval-required 는 plan · research 를 가를 수 없다 - "Approve everything" 으로 넓게 말하지 않고 줄을 뺀다
    assert out[0] == [{"key": "base", "label": "Built on", "value": "Claude Code"}, {"key": "model", "label": "Model", "value": "Claude Opus 4.5"}]
    assert out[1] == [{"key": "base", "label": "Built on", "value": "Codex"}, {"key": "model", "label": "Model", "value": "Codex's default"},
                      {"key": "ceiling", "label": "Highest permission", "value": "Auto-accept edits"}]
    assert out[2] == [{"key": "ceiling", "label": "Highest permission", "value": "Full access"}]
    assert out[3] == []
    assert out[4] == ["Some skills do not fit the skill budget and are left out: release_notes"]
    assert out[5] == [] and out[6] == []
    assert out[7][-1] == {"key": "ceiling", "label": "Highest permission", "value": "Plan"}
    assert out[8][-1] == {"key": "ceiling", "label": "Highest permission", "value": "Read-only"}
    assert out[9][-1] == {"key": "ceiling", "label": "Highest permission", "value": "Full access"}
    assert all(f["key"] != "ceiling" for f in out[10])          # Nabla 의 낱말이 아닌 값은 줄을 세우지 않는다
    rendered = json.dumps(out)
    for word in ("claudeAgent", "approval-required", "auto-accept-edits", "full-access"):
        assert word not in rendered
