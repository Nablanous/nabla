"""Apps 가 닿는 러너의 표(`backend/app_delivery.py`, D513) - 러너 id 짓기 · 판정 · 화면에 내보내는 줄, 그리고 `app_connections.reachable` 이 그 표를 쓰는가.

판정은 2026-10-28 의 실측(DeepSeek 은 2026-12-28, docs/research/apps-connect-matrix-2026-10-28.md)을 옮긴 것이다. 실제 `registry/models.json` 의 엔트리와 실제 어댑터 해석
(`adapters.adapter_target`)으로 잰다 - 표와 등록된 러너가 갈라지면 여기가 빨개진다. D195 의 프로필 행렬(MCP 칸의 판별 실측)은 더 보지 않는다.
"""
from __future__ import annotations

import json

import pytest

from _paths import REPO_ROOT
from backend import app_connections as apps, app_delivery as delivery, harness_capabilities as caps, roster
from backend.executor import adapters

MODELS = {m["id"]: m for m in json.loads((REPO_ROOT / "registry" / "models.json").read_text(encoding="utf-8")) if isinstance(m, dict)}

# 모델 엔트리 id -> (하네스 행 id, 러너 id, 닿는가)
EXPECTED = {
    "claude-code": ("claude", "claude", True),
    "codex": ("codex", "codex", True),
    "opencode-acp": ("opencode", "acp:opencode", True),
    "kimi-acp": ("kimi", "acp:kimi", True),
    "hermes-acp": ("hermes", "acp:hermes", True),
    "grok-acp": ("grok", "acp:grok", False),
    "dsh-acp": ("dsh", "acp:dsh", True),
    "kimi": ("kimi", "kimi", False),
    "grok-cli": ("grok", "grok", False),
    "hermes": ("hermes", "external:hermes", False),
    "opencode": ("opencode", "external:opencode", False),
    "antigravity": ("antigravity", "antigravity", False),
    "deepseek-api": ("", "api:openai_compat", False),
}


@pytest.mark.parametrize("model_id", sorted(EXPECTED))
def test_each_registered_runner_gets_the_measured_verdict(model_id):
    entry = MODELS[model_id]
    harness, runner, reaches = EXPECTED[model_id]
    target = adapters.adapter_target(entry)
    assert delivery.runner_id(entry, target, harness) == runner
    verdict = delivery.verdict(entry, target, harness)
    assert verdict["reachable"] is reaches and verdict["runner"] == runner
    if reaches:
        assert verdict["reason"] is None and verdict["warning"] is None           # 닿는 러너는 모두 재었다
    else:
        assert verdict["reason"] and verdict["reason"] == delivery.RUNNERS[runner]["reason"]


def test_blocked_runners_say_where_apps_do_reach():
    for runner in ("kimi", "grok", "external:hermes", "external:opencode"):
        assert "through ACP" in delivery.RUNNERS[runner]["reason"], runner
    assert delivery.RUNNERS["acp:grok"]["reason"] == "Grok Build doesn't pass app tools to its model yet"


def test_an_unknown_acp_agent_reaches_with_a_warning_and_an_unknown_runner_does_not():
    custom = {"command": "my-agent", "adapter": "acp", "acp": {"args": ["acp"]}}
    v = delivery.verdict(custom, delivery.ACP, "")
    assert v == {"reachable": True, "reason": None, "warning": delivery.UNCHECKED_ACP, "runner": "acp:my-agent"}
    assert delivery.verdict({}, None) == {"reachable": False, "reason": delivery.NO_RUNNER, "warning": None, "runner": None}
    assert delivery.verdict({}, "backend.executor.adapters.research_job:ResearchJobAdapter")["reason"] == delivery.NO_RUNNER


def test_command_names_drop_paths_and_launcher_suffixes():
    entry = {"command": r"C:\Tools\Hermes.EXE", "adapter": "acp", "acp": {}}
    assert delivery.runner_id(entry, delivery.ACP) == "acp:hermes"
    assert delivery.runner_id({"command": "/usr/local/bin/opencode"}, delivery.EXTERNAL) == "external:opencode"
    assert delivery.runner_id({"command": "x"}, delivery.ACP, "Kimi") == "acp:kimi"


def test_the_public_row_carries_the_measurement_only_for_runners_that_reach():
    row = delivery.public("claude")
    assert row["status"] == delivery.VERIFIED and row["checked"] == delivery.CHECKED_ON and row["cli"] and row["result"]
    assert row["method"].startswith("--mcp-config")
    assert (later := delivery.public("acp:dsh"))["status"] == delivery.VERIFIED and later["checked"] == "2026-12-28"       # 나중에 잰 줄은 제 날을 말한다
    blocked = delivery.public("kimi")
    assert blocked["status"] == delivery.BLOCKED and "checked" not in blocked and "cli" not in blocked
    assert delivery.public(None) is None and delivery.public("acp:my-agent") is None


def test_every_row_has_a_status_a_method_and_a_reason_when_blocked():
    for rid, row in delivery.RUNNERS.items():
        assert row["status"] in (delivery.VERIFIED, delivery.ATTACHED, delivery.BLOCKED), rid
        assert row["name"] and row["method"], rid
        if row["status"] == delivery.BLOCKED:
            assert row.get("reason"), rid
        else:
            assert row.get("cli") and row.get("result") and row.get("source_url", "").startswith("https://"), rid


#: D661 6 의 실측(2026-11-18, 개발 판의 실제 엔진 - Filesystem `list_directory` 한 번, approval-required) - 날 · 그 엔진이 보인 CLI 판
MEASURED_CHAT = {"claudeAgent": ("2026-11-18", "2.1.327"), "codex": ("2026-11-18", "0.169.1"), "acpRegistry:dsh": ("2026-12-28", "0.3.0-rc.5")}


def test_the_chat_rows_name_the_relay_and_carry_the_real_cli_measurement(monkeypatch):
    """엔진 Chat 의 길(D661) - 특화 에이전트의 기반(계약 4.1 의 `baseDriver`, Nabla 가 띄우는 하네스면 `harness` 까지)마다 한 줄이다. 실제 CLI 로 잰 줄만 `measured` 가
    참이고(그 날 · CLI 판 · 결과를 싣는다), 재지 않은 줄은 거짓이라 화면이 `Chat (not yet measured)` 를 단다(D661 6). 어느 줄이든 승인 카드가 호출보다 먼저 섰다."""
    assert set(delivery.CHAT) == set(MEASURED_CHAT)
    for driver, row in delivery.CHAT.items():
        assert row["name"].startswith("Chat (") and "nabla-apps" in row["method"], driver
        checked, cli = MEASURED_CHAT[driver]
        assert (row["checked"], row["cli"]) == (checked, cli), driver
        assert "approval card came before the call" in row["result"], driver
        public = delivery.chat_public(driver)
        assert public == {"id": f"chat:{driver}", "name": row["name"], "method": row["method"], "measured": True, "checked": checked,
                          "cli": cli, "result": row["result"]}
    assert delivery.chat_public("cursor") is None and delivery.chat_public(None) is None
    # 잰 기록이 없는 줄은 실측이 아니다 - 줄을 지우면 그 기반의 Chat 이 다시 `(not yet measured)` 다
    monkeypatch.setitem(delivery.CHAT, "codex", {**delivery.CHAT["codex"], "checked": None, "cli": None, "result": None})
    assert delivery.chat_public("codex")["measured"] is False and delivery.chat_public("claudeAgent")["measured"] is True


@pytest.fixture
def agents(monkeypatch, tmp_path):
    monkeypatch.setenv("NABLA_ROOT", str(tmp_path))
    docs = {
        "claude": {"id": "claude", "name": "Claude Code", "runtime": "cli", "engine": {"model_id": "claude-code"}},
        "kimi": {"id": "kimi", "name": "Kimi", "runtime": "cli", "engine": {"model_id": "kimi"}},
        "kimi-acp": {"id": "kimi-acp", "name": "Kimi ACP", "runtime": "cli", "engine": {"model_id": "kimi-acp"}},
    }
    rows = {"claude-code": "claude", "kimi": "kimi", "kimi-acp": "kimi"}
    monkeypatch.setattr(roster, "get_agent", docs.get)
    monkeypatch.setattr(roster, "list_agents", lambda: list(docs.values()))
    monkeypatch.setattr(apps, "_model_row", lambda doc: MODELS[doc["engine"]["model_id"]])
    monkeypatch.setattr(roster, "harness_row", lambda doc, entry=None: {"id": rows[doc["engine"]["model_id"]]})
    return docs


def test_reachable_reads_the_delivery_table_and_not_the_profile_matrix(agents, monkeypatch):
    # 프로필 행렬이 무엇을 말하든(잰 적이 없으면 꺼짐) 앱의 판정은 바뀌지 않는다 - 2026-10-28 까지 모든 에이전트를 막던 자리다
    monkeypatch.setattr(caps, "judge", lambda *a, **k: {"mcp": caps.Verdict(False, caps.NOT_VERIFIED)})
    claude = apps.reachable("claude")
    assert claude["reachable"] and claude["reason"] is None
    assert claude["delivery"]["id"] == "claude" and claude["delivery"]["status"] == delivery.VERIFIED
    kimi = apps.reachable("kimi")
    assert not kimi["reachable"] and kimi["reason"] == delivery.RUNNERS["kimi"]["reason"]
    assert kimi["delivery"]["status"] == delivery.BLOCKED
    assert apps.reachable("kimi-acp")["reachable"]


def test_add_accepts_a_reachable_agent_and_refuses_a_blocked_one_with_its_reason(agents):
    out = apps.add({"app": "filesystem", "agents": ["claude"]})
    assert [c["app"] for c in out["agents"][0]["connections"]] == ["filesystem"]
    with pytest.raises(apps.AppError) as refused:
        apps.add({"app": "filesystem", "agents": ["kimi"]})
    assert refused.value.status == 409 and str(refused.value) == delivery.RUNNERS["kimi"]["reason"]


def test_the_agent_view_carries_the_delivery_row(agents):
    view = apps.agent_view("claude")
    assert view["delivery"]["method"] == delivery.RUNNERS["claude"]["method"]
    assert apps.agent_view("kimi")["delivery"]["id"] == "kimi"


def test_an_agent_that_runs_in_a_terminal_by_default_is_warned_before_apps_are_added(agents, monkeypatch):
    """PTY 호출에는 앱 다리가 얹히지 않는다(러너가 거른다) - 막지 않고 고르기 창 · Installed 의 경고 한 줄로 미리 말한다."""
    monkeypatch.setattr(roster, "default_transport", lambda doc: "pty" if doc["id"] == "claude" else "headless")
    assert apps.TERMINAL_DEFAULT in apps.agent_view("claude")["warnings"]
    assert apps.TERMINAL_DEFAULT not in apps.agent_view("kimi-acp")["warnings"]
    # 닿지 않는 에이전트에는 덧붙이지 않는다(이유 한 줄이 이미 있다)
    monkeypatch.setattr(roster, "default_transport", lambda doc: "pty")
    assert apps.TERMINAL_DEFAULT not in apps.agent_view("kimi")["warnings"]
    # 판정이 실패해도 화면은 그대로 선다
    monkeypatch.setattr(roster, "default_transport", lambda doc: (_ for _ in ()).throw(RuntimeError("catalog")))
    assert apps.TERMINAL_DEFAULT not in apps.agent_view("claude")["warnings"]


# ── PR #269 리뷰(c2db2a53) P2 의 회귀 시험 - 판정 전체(`reachable`)를 지난다 ─────────────────────────────────────────

def test_an_agent_with_no_headless_path_is_blocked_and_one_that_can_run_headless_is_only_warned(agents, monkeypatch):
    """`surface: pty` 에 측정된 headless argv 가 없는 에이전트(D110)는 검증기가 headless 노드를 막고 러너는 PTY 에 다리를 얹지 않는다 - 막는다.
    headless 로도 도는 터미널 기본 에이전트는 막지 않고 경고만 붙인다."""
    only_pty = {"id": "claude", "name": "Codex in a terminal", "runtime": "cli", "surface": "pty", "transport": "pty",
                "engine": {"model_id": "codex"}}
    agents["claude"] = only_pty
    monkeypatch.setattr(roster, "harness_row", lambda doc, entry=None: {"id": "codex"})
    verdict = apps.reachable("claude")
    assert not verdict["reachable"] and verdict["reason"] == apps.TERMINAL_ONLY
    with pytest.raises(apps.AppError) as refused:
        apps.add({"app": "filesystem", "agents": ["claude"]})
    assert refused.value.status == 409 and str(refused.value) == apps.TERMINAL_ONLY
    assert apps.TERMINAL_DEFAULT not in apps.agent_view("claude")["warnings"]       # 막힌 줄에는 경고를 덧붙이지 않는다

    # 같은 에이전트에 측정된 headless argv 가 있으면 닿고, 기본이 터미널이라는 경고만 선다
    agents["claude"] = {**only_pty, "engine": {"model_id": "codex", "headless": {"args": ["exec", "{prompt}"]}}}
    monkeypatch.setattr(roster, "default_transport", lambda doc: "pty")
    assert apps.reachable("claude")["reachable"]
    assert apps.TERMINAL_DEFAULT in apps.agent_view("claude")["warnings"]


@pytest.mark.parametrize("command,adapter,row,reason", [
    (r"C:\Tools\grok.exe", "acp", {}, "Grok Build doesn't pass app tools to its model yet"),
    ("/opt/grok/bin/grok", "acp", {}, "Grok Build doesn't pass app tools to its model yet"),
    (r"C:\Tools\Hermes.EXE", "external", {}, "Apps reach Hermes through ACP. This agent runs it in print mode"),
    (r"D:\agy\bin\agy.exe", None, {}, "Antigravity's terms don't allow apps to drive it on a consumer plan"),
])
def test_a_command_given_as_a_path_does_not_slip_past_a_blocked_runner(agents, monkeypatch, command, adapter, row, reason):
    """카탈로그에 조인되지 않은 사람의 등록은 하네스 자리에 명령 원문이 온다 - 절대 경로 · 실행 확장자가 붙어도 같은 러너로 판정한다."""
    entry = {"command": command, "interface": "cli", **({"adapter": adapter} if adapter else {})}
    if adapter == "acp":
        entry["acp"] = {"args": ["agent", "stdio"]}
    monkeypatch.setattr(apps, "_model_row", lambda doc: entry)
    monkeypatch.setattr(roster, "harness_row", lambda doc, entry=None: row)
    verdict = apps.reachable("claude")
    assert not verdict["reachable"] and verdict["reason"] == reason
