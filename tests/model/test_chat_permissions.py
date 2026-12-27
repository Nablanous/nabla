"""Chat 입력창의 권한 모드 판정(D520) — `backend/chat_permissions.py` 가 에이전트마다 "그 모드를 고를 수 있는가" 를 어댑터의 강제 수준으로 정하는지.

잠그는 것:
  ① 하네스마다 고를 수 있는 모드 — 아래 `ISOLATED` · `INHERIT` 표가 정본이다. 표는 손으로 적었다: 어댑터의 선언(`permission_levels`)을 이 시험이 다시
     읽어 기대값을 지으면 선언이 넓어져도 시험이 따라가 아무것도 잠그지 못한다. 값의 근거는 그 CLI 의 `--help`(이 기계, 2026-10-29)와 공식 문서다 —
     PR 본문의 표가 출처를 단다. 프롬프트의 부탁뿐인 모드(`prompt-only`)와 걸 것이 없는 모드(`n/a`)는 고를 수 없다.
  ② Default 는 요청에 권한을 싣지 않았을 때 러너가 노드에 주는 단 그대로다 — 상속 에이전트는 edits, 격리는 full, 에이전트의 상한이 그 위다.
  ③ 에이전트의 권한 상한(D195)보다 넓은 모드는 고를 수 없다.
  ④ 덜 걸리는 모드(`partial`)는 까닭을 말한다 — 어댑터가 partial 로 선언한 단마다 그 어댑터의 까닭 문구가 있거나(일반 문구로 떨어지지 않는다) Chat 에서 닫혀 있다
     (agy 의 plan · edits — 공식 문서로는 always-proceed 플래그가 모든 모드에서 쓰기 · 명령을 승인한다).
  ⑤ 로스터 응답(목록 · 단건이 부르는 `agent_profiles.attach_roster_eligibility`)에 실리고 저장에서는 벗겨진다(파생 칸).
  ⑥ 그 단을 못 거는 폴백 후보는 덧말로 알리고, 턴 직전의 집행(`enforce`)은 주 모델이 못 걸면 거절하고 그런 폴백 후보를 노드에서 뺀다(PR #285 리뷰).
"""
from __future__ import annotations

import json
import shutil
import sys

import pytest

from backend import chat_permissions, chat_yolo, permissions, roster, storage
from backend.executor.adapters import _CLI_ADAPTERS, _load, permission_enforcement

from _paths import REPO_ROOT
from _optional import needs_seed_roster

LEVELS = chat_permissions.CHAT_LEVELS
ON, PART, OFF = "enforced", "partial", None
WIN = sys.platform == "win32"

# 격리 모드(`harness_mode: isolated`)의 에이전트가 고를 수 있는 모드 — 값은 그 단의 강제 수준(`OFF` = 고를 수 없다). 열 순서는 `CHAT_LEVELS`.
ISOLATED = {
    # Claude Code — `--permission-mode` dontAsk · plan · acceptEdits 와 `--dangerously-skip-permissions`
    "claude-code": (ON, ON, ON, ON),
    # Codex — `--sandbox read-only` · `workspace-write`(Windows 는 셸이 막혀 danger-full-access) · `--dangerously-bypass-approvals-and-sandbox`
    "codex": (ON, ON, PART if WIN else ON, ON),
    # Kimi — `-p` 는 `--plan` · `--yolo` · `--auto` 와 같이 못 쓰고 auto 권한이다(공식 kimi 명령 문서) — 읽기 전용은 도구 목록으로 걸고 edits 는 없다
    "kimi": (ON, ON, OFF, ON),
    # Grok — `--permission-mode` plan(+ 읽기 도구 목록) · acceptEdits · bypassPermissions
    "grok-cli": (ON, ON, ON, ON),
    # Antigravity — `--mode plan|accept-edits` 이지만 늘 `--dangerously-skip-permissions` 와 같이 돈다. 공식 문서: 그 플래그는 "approves all tool calls, including
    # file writes and command execution"(always-proceed) 이고 plan 은 `/plan` 접두다 — 제한 모드 셋은 Chat 에서 닫고 Full access 만 고른다
    "antigravity": (OFF, OFF, OFF, PART),
    # ACP — 엔트리의 `acp.permission_levels` 가 실측한 수준(2026-09-28)
    "kimi-acp": (ON, ON, ON, ON),
    "grok-acp": (ON, ON, ON, ON),
    "hermes-acp": (PART, PART, PART, ON),
    "opencode-acp": (PART, PART, OFF, ON),
    # 외부 명령(`adapter: external`) — 제한 단에는 넘길 플래그가 없고, Full 만 카탈로그의 승인 우회 플래그로 건다(`external_cli.full_flags`)
    "hermes": (OFF, OFF, OFF, ON),
    "opencode": (OFF, OFF, OFF, ON),
    # API — 파일 · 명령이 없다
    "deepseek-api": (OFF, OFF, OFF, OFF),
}
# 상속 모드(D111)는 사용자의 설정이 같이 돌아 읽기 전용이 enforced 에서 partial 로 내려간다(`permissions.permission_level`). 나머지는 격리와 같다.
INHERIT = {mid: tuple(PART if (i < 2 and v == ON) else v for i, v in enumerate(row)) for mid, row in ISOLATED.items()}


#: 하네스 카탈로그에 없는 외부 명령(폼 · dsh 로 들인 CLI) — 승인 우회 플래그를 몰라 어떤 칸도 못 건다(`external_cli.full_flags`)
LOCAL_TOOL = {"id": "local-tool", "interface": "cli", "adapter": "external", "command": "local-tool", "cli": {"args": ["{prompt}"], "output": "text"}}


@pytest.fixture(scope="module")
def rows():
    return {**{str(m["id"]): m for m in storage.read_model_rows() if m.get("id")}, LOCAL_TOOL["id"]: LOCAL_TOOL}


def _agent(mid: str, mode: str, **extra) -> dict:
    return {"id": f"probe-{mid}", "name": f"Probe {mid}", "runtime": "cli", "engine": {"model_id": mid}, "harness_mode": mode, **extra}


@pytest.mark.parametrize("mode,table", [("isolated", ISOLATED), ("inherit", INHERIT)])
@pytest.mark.parametrize("mid", sorted(ISOLATED))
def test_each_harness_offers_only_the_modes_it_enforces(rows, mid, mode, table):
    assert mid in rows, f"registry/models.json 에 {mid} 행이 없다 — 표를 고친다"
    got = chat_permissions.for_agent(_agent(mid, mode), rows[mid])
    for level, want in zip(LEVELS, table[mid]):
        cell = got["modes"][level]
        assert cell["available"] is (want is not OFF), (mid, mode, level, cell)
        assert cell["enforcement"] == want, (mid, mode, level, cell)
        if want is OFF:
            assert cell["note"], (mid, mode, level)      # 고를 수 없는 칸은 늘 까닭을 단다


@pytest.mark.parametrize("mode,ceiling,want", [
    ("inherit", None, "edits"),        # 상속 노드의 기본(D111) — 화면이 아무것도 안 골랐는데 full 이 되면 안 된다
    ("isolated", None, "full"),        # 격리 노드는 run 의 값(요청에 권한이 없으면 full, D401)
    ("isolated", "edits", "edits"),    # 상한(D195)이 그 위다
    ("inherit", "plan", "plan"),
])
def test_default_is_the_level_an_agent_run_takes_without_a_permission(rows, mode, ceiling, want):
    doc = _agent("claude-code", mode, **({"harness": {"permission": ceiling}} if ceiling else {}))
    assert chat_permissions.default_level(doc) == want
    assert chat_permissions.for_agent(doc, rows["claude-code"])["default"] == want


def test_modes_broader_than_the_agents_ceiling_cannot_be_picked(rows):
    doc = _agent("claude-code", "isolated", harness={"permission": "plan"})
    got = chat_permissions.for_agent(doc, rows["claude-code"])["modes"]
    assert got["plan"]["available"] is True
    for level in ("research", "edits", "full"):         # research 도 plan 보다 넓다(`permissions._BREADTH`)
        assert got[level] == {"available": False, "enforcement": None, "note": "This agent is limited to Plan in Studio."}
    edits_cap = chat_permissions.for_agent(_agent("claude-code", "isolated", harness={"permission": "edits"}), rows["claude-code"])["modes"]
    assert [edits_cap[level]["available"] for level in LEVELS] == [True, True, True, False]


def test_an_agent_without_a_known_adapter_offers_no_mode():
    got = chat_permissions.for_agent({"id": "mystery", "runtime": "cli", "engine": {"command": "mystery-cli"}}, None)
    assert all(not got["modes"][mode]["available"] and got["modes"][mode]["note"] == "Nabla can't tell how this agent applies permissions."
               for mode in chat_permissions.CHAT_MODES)
    # 무엇을 거는지 모르는 에이전트는 자기 설정 칸도 막힌다 — Chat 에서 돌지 않는다(PR #285 5차 리뷰)
    assert got["modes"]["agent"] == {"available": False, "enforcement": None, "note": "Nabla can't enforce any mode for this agent, so it can't run in Chat."}
    unknown_row = chat_permissions.for_agent(_agent("x", "isolated"), {"id": "x", "interface": "cli", "command": "not-a-known-cli"})
    assert not any(cell["available"] for cell in unknown_row["modes"].values())


def test_partial_modes_say_what_is_not_enforced(rows):
    inherit = chat_permissions.for_agent(_agent("claude-code", "inherit"), rows["claude-code"])["modes"]
    for level in ("research", "plan", "edits"):
        assert "Your own settings for this agent" in inherit[level]["note"]
    assert inherit["full"]["note"] is None
    agy = chat_permissions.for_agent(_agent("antigravity", "isolated"), rows["antigravity"])["modes"]
    closed = "Antigravity runs here with --dangerously-skip-permissions, which approves file writes and commands in every mode."
    assert agy["research"]["note"] == agy["plan"]["note"] == agy["edits"]["note"] == closed
    assert agy["full"] == {"available": True, "enforcement": "partial", "note": "This agent may still hold back some actions itself."}
    codex = chat_permissions.for_agent(_agent("codex", "isolated"), rows["codex"])["modes"]
    assert (codex["edits"]["note"] or "").startswith("On Windows") is WIN
    assert codex["research"]["note"] is None          # 격리 codex 의 읽기 전용 · 웹 끔은 벤더가 다 건다
    hermes = chat_permissions.for_agent(_agent("hermes-acp", "isolated"), rows["hermes-acp"])["modes"]
    assert hermes["edits"]["note"] == "Nabla can refuse only the actions this agent asks about."
    kimi = chat_permissions.for_agent(_agent("kimi", "isolated"), rows["kimi"])["modes"]
    assert kimi["edits"]["note"] == "This agent has no Auto-edit mode that Nabla can switch on. It runs with its own settings."
    api = chat_permissions.for_agent(_agent("deepseek-api", "isolated"), rows["deepseek-api"])["modes"]
    assert api["full"]["note"] == "This agent can't edit files or run commands, so there is nothing to limit."


@pytest.mark.parametrize("key", sorted(set(_CLI_ADAPTERS) - {"external", "acp"}))
def test_every_partial_level_a_vendor_adapter_declares_has_its_reason(key):
    """어댑터가 어떤 단을 partial 로 선언하면 그 까닭이 `_ADAPTER_PARTIAL` 에 있거나 Chat 에서 닫혀 있어야 한다(`_CHAT_PROMPT_ONLY`) — 새 partial 이 일반 문구
    ("only partly enforced")로 떨어지면 사람은 무엇이 덜 걸리는지 모른다. 반대로 두 표의 줄이 어댑터가 그렇게 선언하지 않는 단을 말하면 낡은 줄이다(그 플랫폼에서만
    partial 인 Windows 의 codex edits 는 거기서만 잰다)."""
    entry = {"id": key, "interface": "cli", "command": key}
    cls = _CLI_ADAPTERS[key].split(":", 1)[1]
    reasons, closed = chat_permissions._ADAPTER_PARTIAL, chat_permissions._CHAT_PROMPT_ONLY
    for native in ("plan", "edits"):
        if permission_enforcement(entry, native) == "partial":
            assert (cls, native) in reasons or (cls, None) in reasons or (cls, native) in closed, (cls, native)
    for (owner, native) in reasons:
        if owner != cls:
            continue
        levels = ("plan", "edits", "full") if native is None else (native,)
        assert any(permission_enforcement(entry, lv) == "partial" for lv in levels) or (owner, native) == ("CodexCLIAdapter", "edits"), (owner, native)
    for (owner, native) in closed:
        if owner == cls:
            assert permission_enforcement(entry, native) in ("enforced", "partial"), (owner, native)   # 닫는 줄은 열려 있다고 선언된 단에만 뜻이 있다


def test_a_fallback_that_cannot_keep_the_mode_is_named_in_the_note(rows):
    """폴백 후보(`harness.fallback_models`)도 같은 단을 걸어야 한다 — 러너는 쿼터 · 실패에서 그 후보로 갈아탄다. 못 거는 후보가 있으면 덧말이 그것을 말하고
    (그 턴에서 빠진다 — `enforce`), 다 걸면 덧말이 없다. 모델 행(`rows`)을 주지 않으면 후보를 재지 않는다(옛 부름)."""
    skipped = "Fallback models that can't keep this mode as fully are skipped."
    doc = _agent("claude-code", "isolated", harness={"fallback_models": [{"id": "local-tool"}, {"id": "codex"}]})
    got = chat_permissions.for_agent(doc, rows["claude-code"], rows)["modes"]
    for level in LEVELS:                    # 카탈로그에 없는 외부 명령은 네 단 모두 못 건다(Full access 도 — 넘길 플래그가 없다)
        assert got[level]["available"] is True and got[level]["note"] == skipped, level
    tier_only = chat_permissions.for_agent(_agent("claude-code", "isolated", harness={"fallback_models": [{"tier": "fast"}]}), rows["claude-code"], rows)
    assert all(tier_only["modes"][mode]["note"] == skipped for mode in chat_permissions.CHAT_MODES)     # 티어 후보는 어느 모델이 될지 미리 못 잰다
    keeps = chat_permissions.for_agent(_agent("claude-code", "isolated", harness={"fallback_models": [{"id": "grok-cli"}]}), rows["claude-code"], rows)
    assert all(keeps["modes"][level]["note"] is None for level in LEVELS)
    assert keeps["modes"]["approve"]["note"] == skipped                         # grok-cli 는 행동마다 Nabla 에 묻는 길이 없다 — Approve everything 에서는 빠진다
    assert chat_permissions.for_agent(doc, rows["claude-code"])["modes"]["plan"]["note"] is None   # 행을 안 주면 후보를 재지 않는다


def test_a_fallback_that_keeps_the_mode_less_fully_is_named_in_the_note(rows):
    """제한하는 단에서는 폴백 후보가 주 모델만큼 걸어야 한다 — 강제 수준이 낮거나(PR #285 3차 리뷰: Plan 을 다 거는 격리 codex 의 폴백 hermes-acp 는 묻는 것만
    거절한다) 화면이 말하지 않은 한계가 붙으면(격리 kimi-acp 의 Read-only 는 enforced 지만 웹 차단이 프롬프트의 부탁이다) 덧말이 붙고 그 턴에서 빠진다. 같은 수준 ·
    같은 한계의 후보(상속 claude 와 상속 codex 의 읽기 전용)는 남는다. Full access 에는 약해질 제한이 없다."""
    skipped = "Fallback models that can't keep this mode as fully are skipped."

    def modes(mid, mode, fallback):
        return chat_permissions.for_agent(_agent(mid, mode, harness={"fallback_models": [{"id": fallback}]}), rows[mid], rows)["modes"]

    codex = modes("codex", "isolated", "hermes-acp")
    assert codex["research"]["note"] == codex["plan"]["note"] == skipped
    assert codex["plan"]["enforcement"] == "enforced"                      # 칸의 수준은 주 모델의 것이다 — 덜 거는 후보는 빠지므로 그대로 참이다
    assert codex["full"]["note"] is None
    kimi_acp = modes("claude-code", "isolated", "kimi-acp")
    assert kimi_acp["research"]["note"] == skipped                         # 수준은 같아도 웹 차단의 한계가 새로 붙는다
    assert kimi_acp["plan"]["note"] is None and kimi_acp["full"]["note"] is None
    same = modes("claude-code", "inherit", "codex")
    assert all(skipped not in (same[level]["note"] or "") for level in ("research", "plan", "full"))
    acp = modes("claude-code", "inherit", "hermes-acp")
    assert skipped in acp["research"]["note"] and skipped in acp["plan"]["note"]
    agy = modes("claude-code", "isolated", "antigravity")
    assert agy["full"]["note"] is None                                     # agy 의 Full access 는 partial(스스로 덜 할 수 있다)이지만 약해질 제한이 없다


def _solo(model_id: str, *, harness_mode: str = "isolated", fallbacks=None, mcp=None, transport: str = "headless") -> dict:
    node = {"id": "agent", "agent_ref": "probe", "model": {"id": model_id}, "harness_mode": harness_mode, "transport": transport}
    if fallbacks is not None:
        node["fallback_models"] = fallbacks
    if mcp:
        node["mcp"] = mcp
    return {"meta": {"id": "agent_probe"}, "graph": {"nodes": [node], "edges": [], "final_output": "agent"}, "policy": {}}


def test_enforce_refuses_a_mode_the_turns_own_model_cannot_keep(rows):
    """턴 직전의 집행은 화면의 캐시가 아니라 평탄화가 끝난 노드로 다시 잰다 — 주 모델이 못 거는 단은 `Refused`(라우트의 400) 이고 노드는 그대로다."""
    models = list(rows.values())
    for model_id, level in (("hermes", "plan"), ("kimi", "edits"), ("antigravity", "research"), ("deepseek-api", "full")):
        struct = _solo(model_id)
        with pytest.raises(chat_permissions.Refused) as err:
            chat_permissions.enforce(struct, level, ceiling=None, models=models)
        assert str(err.value), (model_id, level)
    with pytest.raises(chat_permissions.Refused, match="limited to Plan"):
        chat_permissions.enforce(_solo("claude-code"), "full", ceiling="plan", models=models)
    with pytest.raises(chat_permissions.Refused, match="can't tell"):
        chat_permissions.enforce(_solo("not-in-the-catalog"), "plan", ceiling=None, models=models)
    two = _solo("claude-code")
    two["graph"]["nodes"].append({"id": "b", "model": {"id": "codex"}})
    with pytest.raises(chat_permissions.Refused, match="one agent"):
        chat_permissions.enforce(two, "plan", ceiling=None, models=models)


def test_a_mode_a_resumed_session_cannot_keep_is_marked_and_says_why(rows):
    """재개한 세션에 도구 정책을 못 거는 어댑터(kimi 상속 모드 — `--agent-file` 은 `-S` 와 같이 못 쓴다, D406)의 읽기 전용 단은 `resume: false` 와 덧말을 단다 —
    입력창은 그 칸에서 재개 열쇠를 싣지 않고 앞 대화를 프롬프트로 보낸다. 격리 kimi(호출별 홈의 도구 스위치가 재개에도 닿는다) · 다른 하네스 · Full access 는 칸이 없다."""
    kimi = chat_permissions.for_agent(_agent("kimi", "inherit"), rows["kimi"])["modes"]
    for level in ("research", "plan"):
        assert kimi[level]["available"] is True and kimi[level]["resume"] is False, level
        assert kimi[level]["note"].endswith("Each turn starts a new session, because a resumed one keeps its old tools."), level
    assert "resume" not in kimi["full"] and "resume" not in kimi["edits"]
    assert all("resume" not in cell for cell in chat_permissions.for_agent(_agent("kimi", "isolated"), rows["kimi"])["modes"].values())
    for mid in ("claude-code", "codex", "grok-cli", "kimi-acp", "antigravity"):
        modes = chat_permissions.for_agent(_agent(mid, "inherit"), rows[mid])["modes"]
        assert all("resume" not in cell for cell in modes.values()), mid


def test_enforce_refuses_a_resumed_session_that_cannot_keep_the_mode(rows):
    """요청이 재개 열쇠를 실으면(`resumed`) 러너와 같은 낮춤으로 잰다(`permissions.permission_level(resumed=True)`, D406) — 화면이 열쇠를 버리는 것만 믿지 않는다."""
    models = list(rows.values())
    with pytest.raises(chat_permissions.Refused, match="A resumed session keeps the tools it started with"):
        chat_permissions.enforce(_solo("kimi", harness_mode="inherit"), "plan", ceiling=None, models=models, resumed=True)
    with pytest.raises(chat_permissions.Refused, match="A resumed session keeps the tools it started with"):
        chat_permissions.enforce(_solo("kimi", harness_mode="inherit"), "research", ceiling=None, models=models, resumed=True)
    assert chat_permissions.enforce(_solo("kimi", harness_mode="inherit"), "plan", ceiling=None, models=models) == []
    assert chat_permissions.enforce(_solo("kimi"), "plan", ceiling=None, models=models, resumed=True) == []
    assert chat_permissions.enforce(_solo("kimi", harness_mode="inherit"), "full", ceiling=None, models=models, resumed=True) == []
    assert chat_permissions.enforce(_solo("claude-code", harness_mode="inherit"), "plan", ceiling=None, models=models, resumed=True) == []


def test_enforce_refuses_a_terminal_turn_in_every_mode(rows):
    """PTY 터미널은 사용자 자신의 TUI 설정으로 뜬다 — 어떤 단이든 Nabla 의 플래그가 닿지 않는다(`TeamRunner._permission_enforcement(pty=True)` 가 `prompt-only`)."""
    models = list(rows.values())
    for level in LEVELS:
        with pytest.raises(chat_permissions.Refused, match="A terminal session can't take Nabla's permission flags."):
            chat_permissions.enforce(_solo("claude-code", transport="pty"), level, ceiling=None, models=models)
    cell = chat_permissions.judge_node({"id": "agent", "harness_mode": "isolated", "transport": "pty"}, rows["codex"], "full")
    assert cell == {"available": False, "enforcement": None, "note": "A terminal session can't take Nabla's permission flags."}


def test_enforce_drops_the_fallbacks_that_cannot_keep_the_mode_and_keeps_the_rest(rows):
    models = list(rows.values())
    struct = _solo("claude-code", fallbacks=[{"id": "hermes"}, {"id": "grok-cli", "submodel": "x"}, {"tier": "fast"}, {"id": "antigravity"}])
    assert chat_permissions.enforce(struct, "plan", ceiling=None, models=models) == ["hermes", "tier:fast", "antigravity"]
    assert struct["graph"]["nodes"][0]["fallback_models"] == [{"id": "grok-cli", "submodel": "x"}]
    full = _solo("claude-code", fallbacks=[{"id": "codex"}, {"id": "antigravity"}])
    assert chat_permissions.enforce(full, "full", ceiling=None, models=models) == []         # 둘 다 Full access 는 건다 — 노드는 그대로다
    assert full["graph"]["nodes"][0]["fallback_models"] == [{"id": "codex"}, {"id": "antigravity"}]
    untouched = _solo("claude-code")
    assert chat_permissions.enforce(untouched, "edits", ceiling=None, models=models) == [] and "fallback_models" not in untouched["graph"]["nodes"][0]


def test_an_unattended_run_is_held_to_read_only_like_the_read_only_mode(rows, monkeypatch):
    """사람 없이 도는 조사 모드 run(Del 의 Routine, D538)은 입력창의 Read-only 와 같은 판정이다 — 못 거는 주 모델은 `Refused`, 못 거는 폴백은 빠진다.
    단은 러너가 그 노드에 줄 단이라 Plan 상한의 에이전트는 plan 으로 잰다(막지 않는다). 제한할 행동이 없는 API 에이전트는 돈다 — 그 폴백도 같은 규칙이다."""
    models = list(rows.values())
    for model_id in ("antigravity", "hermes", "not-in-the-catalog"):
        with pytest.raises(chat_permissions.Refused):
            chat_permissions.enforce_unattended(_solo(model_id), models=models)
    struct = _solo("claude-code", fallbacks=[{"id": "antigravity"}, {"id": "codex"}])
    assert chat_permissions.enforce_unattended(struct, models=models) == ["antigravity"]
    assert struct["graph"]["nodes"][0]["fallback_models"] == [{"id": "codex"}]
    api = _solo("deepseek-api", fallbacks=[{"id": "antigravity"}, {"id": "deepseek-api"}, {"id": "codex"}, {"tier": "fast"}])
    assert chat_permissions.enforce_unattended(api, models=models) == ["antigravity", "tier:fast"]
    assert api["graph"]["nodes"][0]["fallback_models"] == [{"id": "deepseek-api"}, {"id": "codex"}]
    monkeypatch.setattr(roster, "get_agent", lambda ident: _agent("claude-code", "isolated", harness={"permission": "plan"}))
    with pytest.raises(chat_permissions.Refused, match="limited to Plan"):
        chat_permissions.enforce(_solo("claude-code"), "research", ceiling="plan", models=models)
    assert chat_permissions.enforce_unattended(_solo("claude-code"), models=models) == []


def test_a_resume_rechecks_an_unattended_run_like_its_start(rows):
    """Routine 의 run(`chat_permission: unattended`)을 이을 때 — 웹 · CLI 재개와 복구가 부르는 `recheck` — 시작 때와 같은 판정을 다시 한다(PR #311 Codex 2차
    리뷰 P1). 못 걸면 `Refused`, 못 거는 폴백은 빠지고, 행동이 없는 에이전트는 잇는다."""
    models = list(rows.values())
    run = {"chat_permission": chat_permissions.UNATTENDED, "permission": "research"}
    with pytest.raises(chat_permissions.Refused, match="--dangerously-skip-permissions"):
        chat_permissions.recheck(run, _solo("antigravity"), models)
    kept = _solo("claude-code", fallbacks=[{"id": "antigravity"}])
    assert chat_permissions.recheck(run, kept, models) == ["antigravity"]
    assert chat_permissions.recheck(run, _solo("deepseek-api"), models) == []


def test_a_routine_run_without_the_marker_reads_as_unattended(rows):
    """표지 없이 저장된 Routine 회차(`source: automation` · 실효 권한 research)는 재개 · 복구가 `unattended` 로 읽고 잇는다 — 표지를 남기기 전의 회차가 검사를
    건너뛰지 않게(PR #311 Codex 3차 리뷰 P1). Hermes 가져오기의 회차(plan)와 Chat 의 run 은 그대로다."""
    models = list(rows.values())
    old = {"source": "automation", "permission": "research", "origin": {"automation_id": "inbox-digest"}}
    assert chat_permissions.recorded_mode(old) == chat_permissions.UNATTENDED
    assert chat_permissions.carried(old)["chat_permission"] == chat_permissions.UNATTENDED
    with pytest.raises(chat_permissions.Refused, match="--dangerously-skip-permissions"):
        chat_permissions.recheck(old, _solo("antigravity"), models)
    # 근거는 서버만 적는 `origin.automation_id` 다 — `source` 는 `POST /api/runs` 의 클라이언트가 정할 수 있고, Task 경로의 origin 은 `task_id` 다(4차 리뷰 P2)
    for run in ({"source": "automation", "permission": "plan", "origin": {"automation_id": "hermes-0123"}},
                {"source": "automation", "permission": "research"}, {"source": "chat", "permission": "research"}, {"permission": "research"},
                {"source": "automation", "permission": "research", "origin": {"task_id": "t1", "connection": "c1"}}):
        assert chat_permissions.recorded_mode(run) is None and "chat_permission" not in chat_permissions.carried(run), run
    two = _solo("antigravity")
    two["graph"]["nodes"].append({"id": "b", "model": {"id": "codex"}})
    assert chat_permissions.recheck({"source": "automation", "permission": "research"}, two, models) == []
    assert chat_permissions.recorded_mode({"source": "automation", "permission": "research", "chat_permission": "plan"}) == "plan"


def test_a_resumed_routine_run_is_found_through_its_resume_lineage():
    """표지 없이 재개된 Routine 회차는 서버가 적는 `resumed_from` 계보에서 근거(`origin.automation_id` 나 표지)를 찾는다(PR #311 Codex 5차 리뷰 P1). Chat 의 칸을
    단 앞 기록은 확인된 보통 run 이고, 앞 기록이 없거나 고리이면 확인하지 못한 계보(`unverified`, 6차 리뷰)다. research 가 아닌 run 은 계보를 보지 않는다."""
    runs = {"root": {"run_id": "root", "origin": {"automation_id": "inbox-digest"}, "permission": "research"},
            "mid": {"run_id": "mid", "resumed_from": "root", "source": "automation", "permission": "research"},
            "marked": {"run_id": "marked", "chat_permission": chat_permissions.UNATTENDED, "permission": "research"},
            "chat": {"run_id": "chat", "chat_permission": "research", "permission": "research", "origin": {"automation_id": "x"}},
            "loop-a": {"run_id": "loop-a", "resumed_from": "loop-b", "permission": "research"},
            "loop-b": {"run_id": "loop-b", "resumed_from": "loop-a", "permission": "research"}}
    read = chat_permissions.recorded_mode

    def lineage(parent, **extra):
        return read({"resumed_from": parent, "source": "automation", "permission": "research", **extra}, lookup=runs.get)

    assert lineage("mid") == lineage("root") == lineage("marked") == chat_permissions.UNATTENDED
    assert lineage("chat") is None
    assert lineage("missing") == read(runs["loop-a"], lookup=runs.get) == chat_permissions.UNVERIFIED
    assert lineage("mid", permission="full") is None


def test_a_research_run_whose_resume_lineage_cannot_be_verified_is_held_to_read_only_per_node(rows):
    """재개 계보를 끝까지 확인하지 못한 조사 모드 run — 앞 기록 없음 · 못 읽음 · 잘못된 칸 · 고리 · 깊이 상한 — 은 보통 run 으로 열지 않고 `unverified` 로
    읽는다(PR #311 Codex 6차 리뷰 P1). 끝까지 읽혔고 근거가 없으면 보통 run(None)이다. 근거가 정확히 32단 위에 있으면 Routine 이다(상한의 한 칸을 빠뜨리지
    않는다)."""
    read, unverified = chat_permissions.recorded_mode, chat_permissions.UNVERIFIED
    research = {"permission": "research"}
    known = {"plain": {"run_id": "plain", **research}, "loop-a": {"resumed_from": "loop-b", **research},
             "loop-b": {"resumed_from": "loop-a", **research}, "unchecked": {"chat_permission": unverified, **research}}

    def unreadable(_):
        raise OSError("run.json is locked")

    def child(parent):
        return {"resumed_from": parent, **research}

    assert read(child("plain"), lookup=known.get) is None
    for run, lookup in ((child("missing"), known.get), (child("plain"), unreadable), (child(7), known.get), (child(""), known.get),
                        (known["loop-a"], known.get), (child("unchecked"), known.get)):
        assert read(run, lookup=lookup) == unverified, run
    chain = {f"r{i}": {"resumed_from": f"r{i + 1}", **research} for i in range(1, 33)}
    chain["r32"] = {"origin": {"automation_id": "inbox-digest"}, **research}
    assert read(child("r1"), lookup=chain.get) == chat_permissions.UNATTENDED          # 근거가 정확히 32단 위
    chain["r32"] = {"resumed_from": "r33", **research}
    chain["r33"] = {"origin": {"automation_id": "inbox-digest"}, **research}
    assert read(child("r1"), lookup=chain.get) == unverified                            # 33단 — 상한 너머는 확인 못 한 계보다


def test_an_unverified_run_holds_each_node_to_read_only_but_not_to_one_agent(rows):
    """확인 못 한 계보의 run 은 Routine 의 한 노드 판정이 아니라 노드마다 읽기 전용을 건다 — 보통의 다노드 조사 팀은 노드가 다 걸면 잇고(4차 리뷰의 회귀를
    다시 들이지 않는다), 못 거는 노드가 있으면 그 노드 이름과 까닭으로 거절한다. 모델을 부르지 않는 노드(사람 · 결정론 함수)와 행동이 없는 API 노드는 막지
    않고, 티어로 모델을 고르는 노드는 어느 모델이 돌지 몰라 못 거는 것으로 친다(폴백 후보와 같은 규칙). 풀이 있는 워커 템플릿은 담당이 모두 걸어도
    거절한다 — 러너가 하위작업마다 담당을 갈아 입히고, 판정은 담당마다 다시 재지 않는다(7차 리뷰)."""
    models = list(rows.values())
    run = {"chat_permission": chat_permissions.UNVERIFIED, "permission": "research"}
    team = _solo("claude-code")
    team["graph"]["nodes"] += [{"id": "b", "model": {"id": "codex"}, "harness_mode": "isolated", "transport": "headless"},
                                {"id": "ask", "kind": "human"},
                                {"id": "tally", "kind": "function", "function": {"name": "vote"}},
                                {"id": "c", "model": {"id": "deepseek-api"}, "harness_mode": "isolated", "transport": "headless"}]
    assert chat_permissions.recheck(run, team, models) == []
    for extra, refusal in (({"id": "gravity", "model": {"id": "antigravity"}}, "Node 'gravity': Antigravity runs here with --dangerously-skip-permissions"),
                           ({"id": "tiered", "model": {"tier": "mid"}}, "Node 'tiered': This node picks its model by tier"),
                           ({"id": "pooled", "model": {"id": "claude-code"}, "is_template": True, "pool": ["codex"]},
                            "Node 'pooled': This node picks an agent from its pool")):
        nodes = [*team["graph"]["nodes"], {**extra, "harness_mode": "isolated", "transport": "headless"}]
        with pytest.raises(chat_permissions.Refused, match=refusal):
            chat_permissions.recheck(run, {**team, "graph": {**team["graph"], "nodes": nodes}}, models)


def test_a_routine_agent_is_refused_when_its_read_only_cannot_be_held(rows):
    """계획 · 저장의 검사(`authoring.agent_problem`)가 쓰는 로스터 판정 — 까닭은 화면의 글이고, 걸리거나 행동이 없으면 None."""
    refusal = chat_permissions.unattended_refusal
    assert refusal(_agent("antigravity", "isolated"), rows) == (
        "Antigravity runs here with --dangerously-skip-permissions, which approves file writes and commands in every mode.")
    assert refusal(_agent("hermes", "isolated"), rows) == "This agent has no Read-only mode that Nabla can switch on. It runs with its own settings."
    assert refusal({"id": "x", "engine": {"model_id": "not-in-the-catalog"}}, rows) == "Nabla can't tell how this agent applies permissions."
    for doc in (_agent("claude-code", "isolated"), _agent("claude-code", "inherit"), _agent("codex", "isolated", harness={"permission": "plan"}),
                _agent("deepseek-api", "isolated")):
        assert refusal(doc, rows) is None, doc


def test_enforce_drops_a_fallback_that_keeps_the_mode_less_fully(rows):
    """턴 직전의 집행도 같은 견줌이다(`_keeps`) — 덜 거는 후보는 노드에서 빠지고, 같거나 더 세게 거는 후보는 남는다."""
    models = list(rows.values())
    plan = _solo("codex", fallbacks=[{"id": "hermes-acp"}, {"id": "claude-code"}])
    assert chat_permissions.enforce(plan, "plan", ceiling=None, models=models) == ["hermes-acp"]
    assert [ref["id"] for ref in plan["graph"]["nodes"][0]["fallback_models"]] == ["claude-code"]
    research = _solo("claude-code", fallbacks=[{"id": "kimi-acp"}, {"id": "grok-cli"}])
    assert chat_permissions.enforce(research, "research", ceiling=None, models=models) == ["kimi-acp"]
    kept = _solo("claude-code", fallbacks=[{"id": "kimi-acp"}])
    assert chat_permissions.enforce(kept, "plan", ceiling=None, models=models) == []         # Plan 에는 웹 차단 약속이 없어 같은 한계다
    inherit = _solo("claude-code", harness_mode="inherit", fallbacks=[{"id": "codex"}, {"id": "hermes-acp"}])
    assert chat_permissions.enforce(inherit, "plan", ceiling=None, models=models) == ["hermes-acp"]
    stronger = _solo("hermes-acp", fallbacks=[{"id": "claude-code"}])                         # 주 모델이 partial 이면 enforced 후보는 남는다
    assert chat_permissions.enforce(stronger, "plan", ceiling=None, models=models) == []


# Approve everything(owner 결정 2026-10-29) — 그 노드가 도는 단에서 모든 행동이 Nabla 의 승인 대기열에 오는가(러너와 같은 `adapters.intercepts_all_tools`).
# 값은 (격리, 상속) 모두 같다. ACP 는 그 단에서 모든 행동 전에 묻는다고 잰 엔트리(`acp.asks_all_tools`)만인데 레지스트리의 넷은 아직 재지 않았다(PR #285 5차 리뷰 —
# 묻는 것만 붙잡는 ACP 에 이 칸을 열면 노드 시작을 한 번 허락한 뒤의 행동이 승인 없이 돈다)
APPROVE_TABLE = {
    "claude-code": ON,            # 승인 훅(PreToolUse)이 모든 도구 사용을 묻는다
    "kimi-acp": OFF, "grok-acp": OFF, "hermes-acp": OFF, "opencode-acp": OFF,       # `asks_all_tools` 를 재지 않았다
    "codex": OFF, "kimi": OFF, "grok-cli": OFF, "antigravity": OFF,                     # 묻는 길이 없다(exec · -p · always-proceed)
    "hermes": OFF, "opencode": OFF, "deepseek-api": OFF,                                # 외부 명령 · API
}
DEFAULT_TABLE = {
    "claude-code": "approve",
    "kimi-acp": "research", "grok-acp": "research", "hermes-acp": "research", "opencode-acp": "research",
    "codex": "research", "kimi": "research", "grok-cli": "research",
    "antigravity": "full",        # 걸 수 있는 칸이 Full access 뿐이다(제한 모드 셋은 always-proceed 로 닫혔다)
    "hermes": "agent", "opencode": "agent",           # 걸 수 있는 칸이 Full 뿐이지만 그 칸은 승인 우회 플래그를 더한다 — 사람이 고르기 전에는 자기 설정이다(`own_first`)
    "deepseek-api": "agent",      # 파일도 명령도 없다 — 승인할 행동이 없어 자기 설정으로 선다
}
#: 자기 설정 칸을 고를 수 있는가 — 다섯 칸 가운데 하나라도 걸거나 제한할 행동이 없을 때만(owner 결정 2026-10-29 · PR #285 5차 리뷰)
OWN_BLOCKED: set[str] = set()


@pytest.mark.parametrize("mode", ["isolated", "inherit"])
@pytest.mark.parametrize("mid", sorted(APPROVE_TABLE))
def test_approve_everything_is_offered_only_where_every_action_reaches_nabla(rows, mid, mode):
    got = chat_permissions.for_agent(_agent(mid, mode), rows[mid])
    cell = got["modes"]["approve"]
    want = APPROVE_TABLE[mid]
    assert cell["available"] is (want is not OFF), (mid, mode, cell)
    assert cell["enforcement"] == want, (mid, mode, cell)
    if want is OFF:
        assert cell["note"] in ("This agent can't ask before each action, so Nabla can't hold every step for approval.",
                                "This agent can't edit files or run commands, so there is nothing to limit.")
    assert got["default_mode"] == DEFAULT_TABLE[mid], (mid, mode)
    own = got["modes"]["agent"]
    assert own["available"] is (mid not in OWN_BLOCKED), (mid, mode, own)
    if mid in OWN_BLOCKED:
        assert own["note"] == "Nabla can't enforce any mode for this agent, so it can't run in Chat."


def test_approve_everything_on_acp_needs_every_action_measured_at_the_level_the_node_runs():
    """ACP 의 Approve everything 은 노드가 도는 단에서 모든 행동 전에 묻는다고 잰 엔트리만이다 — 격리 노드는 full, 상속 노드는 edits 로 돈다(요청에 권한이
    없을 때의 단). 그 단의 `asks_all_tools` 가 참일 때만 연다(PR #285 5차 리뷰)."""
    entry = {"id": "some-acp", "interface": "cli", "adapter": "acp", "command": "agent", "acp": {"args": ["acp"], "asks_all_tools": {"full": True}}}
    isolated = chat_permissions.for_agent(_agent("some-acp", "isolated"), entry)
    assert isolated["modes"]["approve"] == {"available": True, "enforcement": "enforced", "note": None}
    assert isolated["default_mode"] == "approve"
    inherit = chat_permissions.for_agent(_agent("some-acp", "inherit"), entry)["modes"]["approve"]
    assert inherit["available"] is False and "can't ask before each action" in inherit["note"]
    unmeasured = {**entry, "acp": {"args": ["acp"]}}
    assert chat_permissions.for_agent(_agent("some-acp", "isolated"), unmeasured)["modes"]["approve"]["available"] is False


def test_approve_everything_ignores_the_ceiling_and_refuses_a_terminal(rows):
    """Approve everything 은 권한 단을 넓히지 않는다(노드는 요청에 권한이 없을 때의 단 — 상한 안 — 으로 돌고 모든 행동이 승인을 기다린다) — 상한이 plan 이어도
    Claude 는 그 단에서도 모든 도구 사용을 묻는다. 터미널은 훅을 못 건다."""
    capped = chat_permissions.for_agent(_agent("claude-code", "isolated", harness={"permission": "plan"}), rows["claude-code"])
    assert capped["modes"]["full"]["available"] is False                               # 상한이 실제로 걸렸다(Full access 는 막힌다)
    assert capped["modes"]["approve"]["available"] is True and capped["default_mode"] == "approve"
    cell = chat_permissions.judge_node({"id": "agent", "harness_mode": "isolated", "transport": "pty"}, rows["claude-code"], "approve")
    assert cell == {"available": False, "enforcement": None, "note": "A terminal session can't take Nabla's permission flags."}
    assert chat_permissions.default_mode({}) == "approve"                              # 판정이 비면 막힌 채의 기본이다


def test_enforce_keeps_approve_everything_honest(rows):
    """턴 직전의 집행 — 묻는 길이 없는 주 모델은 거절, 그 길이 더 약한 폴백(ACP 는 묻는 행동만)이나 없는 폴백은 뺀다."""
    models = list(rows.values())
    with pytest.raises(chat_permissions.Refused, match="can't ask before each action"):
        chat_permissions.enforce(_solo("codex"), "approve", ceiling=None, models=models)
    with pytest.raises(chat_permissions.Refused, match="terminal session"):
        chat_permissions.enforce(_solo("claude-code", transport="pty"), "approve", ceiling=None, models=models)
    struct = _solo("claude-code", fallbacks=[{"id": "codex"}, {"id": "hermes-acp"}, {"id": "claude-code", "submodel": "x"}])
    assert chat_permissions.enforce(struct, "approve", ceiling=None, models=models) == ["codex", "hermes-acp"]
    assert struct["graph"]["nodes"][0]["fallback_models"] == [{"id": "claude-code", "submodel": "x"}]
    with pytest.raises(chat_permissions.Refused, match="can't ask before each action"):    # 묻는 것만 붙잡는 ACP 는 주 모델이어도 거절이다(5차 리뷰)
        chat_permissions.enforce(_solo("hermes-acp"), "approve", ceiling=None, models=models)
    measured = {"id": "measured-acp", "interface": "cli", "adapter": "acp", "command": "agent",
                "acp": {"args": ["acp"], "asks_all_tools": {"full": True}}}
    acp = _solo("measured-acp", fallbacks=[{"id": "claude-code"}, {"id": "hermes-acp"}])
    assert chat_permissions.enforce(acp, "approve", ceiling=None, models=[*models, measured], resumed=True) == ["hermes-acp"]
    with pytest.raises(chat_permissions.Refused, match="can't ask before each action"):    # 상한이 노드의 단을 edits 로 좁히면 그 단은 재지 않았다
        chat_permissions.enforce(_solo("measured-acp"), "approve", ceiling="edits", models=[*models, measured])


def test_approve_everything_is_judged_at_the_level_the_run_actually_runs(rows):
    """Approve everything 은 그 run 이 실제로 도는 단에서 잰다(PR #285 9차 리뷰) — 턴 직전은 요청의 실효 권한(옛 `plan` 칸 포함), 재개는 저장된 실효 권한
    (`permissions.of_run`). full 에서만 모든 행동 전에 묻는다고 잰 ACP 는 plan 으로 도는 run 에서 노드 시작만 묻는다 — 판정을 늘 요청에 권한이 없을 때의
    단(full)으로 하자 `plan: true` 를 실은 턴이 그 판정을 지나 plan 으로 돌았다. 폴백 후보도 같은 단에서 잰다. 저장된 실효 권한이 full 이 아닌 Approve
    everything 기록(옛 `plan` 칸 · `plan_mode`)은 단을 함께 실은 것이라 어댑터와 무관하게 재개를 거절한다(10차 리뷰 — plan 에서도 모든 도구를 묻는 Claude 도)."""
    full_only = {"id": "full-acp", "interface": "cli", "adapter": "acp", "command": "agent", "acp": {"args": ["acp"], "asks_all_tools": {"full": True}}}
    plan_only = {"id": "plan-acp", "interface": "cli", "adapter": "acp", "command": "agent", "acp": {"args": ["acp"], "asks_all_tools": {"plan": True}}}
    models = [*rows.values(), full_only, plan_only]
    assert chat_permissions.enforce(_solo("full-acp"), "approve", ceiling=None, models=models) == []                  # 권한을 안 실으면 full 로 돈다
    assert chat_permissions.enforce(_solo("full-acp"), "approve", ceiling=None, models=models, run_permission="full") == []
    with pytest.raises(chat_permissions.Refused, match="can't ask before each action"):
        chat_permissions.enforce(_solo("full-acp"), "approve", ceiling=None, models=models, run_permission="plan")
    assert chat_permissions.enforce(_solo("plan-acp"), "approve", ceiling=None, models=models, run_permission="plan") == []
    claude = lambda: _solo("claude-code", fallbacks=[{"id": "full-acp"}, {"id": "plan-acp"}])                      # noqa: E731
    assert chat_permissions.enforce(claude(), "approve", ceiling=None, models=models) == ["plan-acp"]
    assert chat_permissions.enforce(claude(), "approve", ceiling=None, models=models, run_permission="plan") == ["full-acp"]
    approve = {"chat_permission": "approve", "approval_mode": "all"}
    assert chat_permissions.recheck({**approve, "permission": "full"}, _solo("full-acp"), models) == []
    assert chat_permissions.recheck({**approve, "permission": "full"}, claude(), models) == ["plan-acp"]          # 폴백 후보도 full 에서 잰다
    for stored in ({**approve, "permission": "plan"}, {"approval_mode": "all", "permission": "plan"}, {"approval_mode": "all", "plan_mode": True},
                   {"chat_permission": "approve", "permission": "research"}):
        for struct in (_solo("full-acp"), _solo("plan-acp"), claude()):
            with pytest.raises(chat_permissions.Refused, match="can't be combined with a permission mode"):
                chat_permissions.recheck(stored, struct, models)


def test_own_settings_run_only_where_some_mode_is_enforced(rows):
    """입력창의 자기 설정 칸(`strict_permission` 만 실은 턴)도 서버가 다시 잰다 — 어떤 칸도 못 거는 에이전트(외부 명령 · 모름)는 거절하고, 칸 하나라도 거는
    에이전트와 제한할 행동이 없는 API 는 지난다(owner 결정 · PR #285 5차 리뷰)."""
    models = list(rows.values())
    for mid in ("claude-code", "kimi", "antigravity", "deepseek-api", "hermes-acp", "hermes", "opencode"):
        chat_permissions.enforce_own(_solo(mid), ceiling=None, models=models)
    for mid in ("local-tool", "not-in-the-catalog"):
        with pytest.raises(chat_permissions.Refused, match="can't run in Chat|can't tell how"):
            chat_permissions.enforce_own(_solo(mid), ceiling=None, models=models)


@pytest.mark.parametrize("ceiling", [None, "research", "plan", "edits"])
def test_an_api_agent_with_a_ceiling_still_chats_on_its_own_settings(rows, ceiling):
    """제한할 행동이 없는 API 에이전트는 상한이 있어도 자기 설정으로 선다(PR #285 7차 리뷰 — 상한이 넓은 단의 까닭을 상한 문구로 바꿔, 문구로 "행동 없음" 을
    가리던 판정이 그 에이전트를 막았다). 행동 유무는 어댑터 선언으로 가린다(`_actionless`)."""
    harness = {"permission": ceiling} if ceiling else {}
    got = chat_permissions.for_agent(_agent("deepseek-api", "isolated", harness=harness), rows["deepseek-api"])
    assert got["default_mode"] == "agent"
    assert got["modes"]["agent"]["available"] is True
    nothing = "This agent can't edit files or run commands, so there is nothing to limit."
    assert all(got["modes"][mode] == {"available": False, "enforcement": None, "note": nothing} for mode in chat_permissions.CHAT_MODES)
    chat_permissions.enforce_own(_solo("deepseek-api"), ceiling=ceiling, models=list(rows.values()))


def test_a_resume_rechecks_approve_everything_and_refuses_a_run_that_combined_it_with_a_mode(rows):
    """승인 모드는 칸과 따로 다시 잰다(PR #285 7차 리뷰). 단과 Approve everything 을 함께 실은 기록은 잇지 않는다(8차 리뷰 — 승인 판정은 노드가 요청에 권한이
    없을 때 도는 단으로 재는데, 단을 같이 실은 run 은 그 단과 실제 단이 갈릴 수 있다. 턴 라우트도 그 조합을 400 으로 받지 않는다)."""
    models = list(rows.values())
    assert chat_permissions.recheck({"chat_permission": "plan"}, _solo("kimi-acp"), models) == []
    with pytest.raises(chat_permissions.Refused, match="can't ask before each action"):
        chat_permissions.recheck({"approval_mode": "all"}, _solo("kimi-acp"), models)          # 칸 없이 승인 모드만 남은 run 도 그 판정을 한다
    for model in ("kimi-acp", "claude-code"):
        with pytest.raises(chat_permissions.Refused, match="can't be combined with a permission mode"):
            chat_permissions.recheck({"chat_permission": "plan", "approval_mode": "all"}, _solo(model), models)
    both = _solo("claude-code", fallbacks=[{"id": "codex"}, {"id": "claude-code", "submodel": "x"}])
    assert chat_permissions.recheck({"chat_permission": "approve", "approval_mode": "all"}, both, models) == ["codex"]


def test_a_resume_rechecks_the_mode_the_run_started_with(rows):
    """재개 직전의 집행(PR #285 5차 리뷰) — run.json 의 `chat_permission` 으로 시작 때와 같은 판정을 지금의 카탈로그로 다시 한다. 그 칸이 없는 run 은 재지
    않는다(옛 run · 입력창이 아닌 시작 — 불변식 5). 못 거는 폴백은 그 재개의 노드에서 뺀다."""
    models = list(rows.values())
    untouched = _solo("hermes")
    assert chat_permissions.recheck({"run_id": "old"}, untouched, models) == []
    plan = _solo("codex", fallbacks=[{"id": "hermes-acp"}, {"id": "claude-code"}])
    assert chat_permissions.recheck({"chat_permission": "plan"}, plan, models) == ["hermes-acp"]
    assert plan["graph"]["nodes"][0]["fallback_models"] == [{"id": "claude-code"}]
    with pytest.raises(chat_permissions.Refused, match="can't ask before each action"):
        chat_permissions.recheck({"chat_permission": "approve", "approval_mode": "all"}, _solo("codex"), models)
    with pytest.raises(chat_permissions.Refused, match="can't run in Chat"):
        chat_permissions.recheck({"chat_permission": "agent"}, _solo("local-tool"), models)
    with pytest.raises(chat_permissions.Refused):
        chat_permissions.recheck({"chat_permission": "sudo"}, _solo("claude-code"), models)
    assert chat_permissions.recheck({"chat_permission": "agent"}, _solo("claude-code"), models) == []


def test_the_acp_reason_covers_every_entry_that_does_not_declare_enforced():
    """ACP 는 엔트리마다 수준이 갈린다(D135) — 적지 않은 단은 partial 이고, 그 까닭은 하나다(에이전트가 묻는 것만 거절할 수 있다)."""
    entry = {"id": "some-acp", "interface": "cli", "adapter": "acp", "command": "agent", "acp": {"args": ["acp"]}}
    got = chat_permissions.for_agent(_agent("some-acp", "isolated"), entry)["modes"]
    reason = "Nabla can refuse only the actions this agent asks about."
    for level in ("plan", "edits"):
        assert got[level]["enforcement"] == "partial" and got[level]["note"] == reason
    # Read-only 의 웹 끔은 에이전트가 모든 도구를 묻는다고 잰 단(`acp.asks_all_tools`)에서만 거절로 걸린다 — 재지 않은 엔트리는 프롬프트의 부탁뿐이다(D406)
    assert got["research"]["note"] == reason + " Web access is turned off only by asking in the prompt."
    asked = {**entry, "acp": {"args": ["acp"], "asks_all_tools": {"plan": True}}}
    assert chat_permissions.for_agent(_agent("some-acp", "isolated"), asked)["modes"]["research"]["note"] == reason
    assert got["full"]["note"] == "This agent may still hold back some actions itself."
    assert _load(_CLI_ADAPTERS["acp"]).enforces_permission == "partial"


def test_the_screen_labels_are_the_vocabulary_of_the_reasons():
    """까닭 문구가 단을 부르는 이름(`LABELS`)은 화면의 칸 이름과 같다 — 화면 쪽 잠금은 `tests/surface/test_chat_permission_logic.py` 다."""
    assert chat_permissions.LABELS == {"approve": "Approve everything", "research": "Read-only", "plan": "Plan", "edits": "Auto-edit",
                                       "full": "Full access"}
    assert chat_permissions.CHAT_MODES == ("approve", *chat_permissions.CHAT_LEVELS)
    assert set(chat_permissions.CHAT_LEVELS) == set(permissions.LEVELS)


@needs_seed_roster
def test_the_roster_rows_carry_the_judgment_and_saving_strips_it(monkeypatch, tmp_path):
    """두 로스터 라우트(목록 · 단건)는 본문을 바꾸지 않고 `attach_roster_eligibility` 를 부른다(하드 스톱 대장이 그 라우트 함수의 지문을 잡는다) — 칸을 얹는 자리가
    거기라서 그 함수로 잰다. 받은 행을 그대로 저장해도 파생 칸은 파일에 굳지 않는다."""
    from backend import agent_profiles

    shutil.copytree(REPO_ROOT / "registry", tmp_path / "registry")
    monkeypatch.setattr(storage, "registry_dir", lambda: tmp_path / "registry")
    monkeypatch.setattr(roster, "roster_dir", lambda: tmp_path / "registry" / "roster")
    items = agent_profiles.attach_roster_eligibility([roster.with_harness(d) for d in roster.list_agents()])
    by_id = {row["id"]: row for row in items}
    assert by_id and all("chat_permissions" in row for row in items)
    claude = by_id["claude"]["chat_permissions"]
    assert claude["default"] == chat_permissions.default_level(roster.get_agent("claude"))
    assert set(claude["modes"]) == {*chat_permissions.CHAT_MODES, chat_permissions.AGENT}     # 다섯 칸과 자기 설정 칸
    assert chat_permissions.UNATTENDED not in claude["modes"]                    # Routine 의 run 표지는 메뉴의 칸이 아니다
    assert claude["default_mode"] in chat_permissions.CHAT_MODES
    assert "eligibility" in by_id["claude"]                                     # 자격 칸도 그대로 선다
    saved = roster.save_agent(by_id["claude"], base_version=by_id["claude"]["base_version"])
    assert "chat_permissions" not in saved
    on_disk = json.loads((tmp_path / "registry" / "roster" / "claude.json").read_text(encoding="utf-8"))
    assert "chat_permissions" not in on_disk


@needs_seed_roster
def test_a_failed_policy_read_still_carries_the_judgment(monkeypatch, tmp_path):
    """자격 칸의 정책을 못 읽어도 권한 모드 판정은 선다 — 칸마다 실패가 따로다."""
    from backend import agent_profiles, assignment

    def broken():
        raise OSError("policy unreadable")

    monkeypatch.setattr(assignment, "load_policy", broken)
    items = agent_profiles.attach_roster_eligibility([roster.with_harness(roster.get_agent("claude"))])
    assert "chat_permissions" in items[0] and "eligibility" not in items[0]


def test_a_failed_judgment_leaves_the_roster_row_without_the_field(monkeypatch):
    def boom(doc, entry, rows=None):
        raise RuntimeError("judgment failed")

    monkeypatch.setattr(chat_permissions, "for_agent", boom)
    items = [{"id": "claude", "engine": {"model_id": "claude-code"}}]
    assert chat_permissions.attach(items) == items          # 칸 없이 간다 — 화면은 그 에이전트의 모드 고르기를 막는다


@pytest.mark.parametrize("mid,narrowest", [("claude-code", "approve"), ("codex", "research"), ("hermes", "agent"), ("opencode", "agent"), ("antigravity", "full")])
def test_an_agent_with_the_switch_on_starts_chats_at_full_access(rows, mid, narrowest, tmp_path, monkeypatch):
    """사람이 켠 스위치(`chat_yolo`)만 새 대화를 Full 로 세운다 — 끄면 그 에이전트가 거는 가장 좁은 칸이다. 카탈로그의 `yolo` 플래그만으로는 넓어지지 않는다."""
    monkeypatch.setattr(chat_yolo, "_path", lambda root: tmp_path / "chat-yolo.json")
    doc = _agent(mid, "isolated")
    assert chat_permissions.for_agent(doc, rows[mid])["default_mode"] == narrowest
    chat_yolo.set_enabled(doc["id"], True)
    got = chat_permissions.for_agent(doc, rows[mid])
    assert got["default_mode"] == "full" and got["yolo"] is True
    chat_yolo.set_enabled(doc["id"], False)
    assert chat_permissions.for_agent(doc, rows[mid])["default_mode"] == narrowest


def test_the_switch_does_not_pass_the_ceiling_or_open_a_closed_mode(rows, tmp_path, monkeypatch):
    """스위치는 Full 을 걸 수 있을 때만 먹는다 — 상한(D195)이 낮거나 걸 장치가 없으면 위 규칙 그대로다."""
    monkeypatch.setattr(chat_yolo, "_path", lambda root: tmp_path / "chat-yolo.json")
    capped = _agent("claude-code", "isolated", harness={"permission": "edits"})
    chat_yolo.set_enabled(capped["id"], True)
    assert chat_permissions.for_agent(capped, rows["claude-code"])["default_mode"] == "approve"
    tool = _agent("local-tool", "isolated")
    chat_yolo.set_enabled(tool["id"], True)
    assert chat_permissions.for_agent(tool, rows["local-tool"])["default_mode"] == "approve"     # 막힌 채의 기본 — 스위치가 막힘을 풀지 않는다


def test_a_new_chat_never_adds_a_bypass_flag_on_its_own(rows):
    """Full 이 카탈로그의 승인 우회 플래그를 더해야 열리는 에이전트(외부 명령)는 걸 수 있는 칸이 Full 하나여도 자기 설정으로 선다. 자기 설정의 턴은 단을 싣지 않아 그 플래그가 없다."""
    for mid in ("hermes", "opencode"):
        got = chat_permissions.for_agent(_agent(mid, "inherit"), rows[mid])
        assert got["modes"]["full"]["available"] is True and got["default_mode"] == "agent" and got["default"] == "edits"


def test_antigravity_warns_that_plan_is_not_enforced_on_every_surface(rows):
    """Chat 은 agy 의 제한 칸을 막고, 서버는 그 에이전트 전체의 경고 한 줄을 낸다 — 입력창의 메뉴 · 에이전트 화면이 같은 글을 그린다. 다른 에이전트에는 경고가 없다."""
    got = chat_permissions.for_agent(_agent("antigravity", "inherit"), rows["antigravity"])
    assert "Plan mode isn't enforced on Antigravity" in got["warning"]
    assert got["modes"]["plan"]["available"] is False and "--dangerously-skip-permissions" in got["modes"]["plan"]["note"]
    assert chat_permissions.for_agent(_agent("claude-code", "inherit"), rows["claude-code"])["warning"] is None
