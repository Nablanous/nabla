"""Chat 입력창의 권한 모드 화면 판정(D520) — `frontend/src/lib/chatPermission.js` 의 순수한 부분을 node 로 불러 잰다.

**입력의 에이전트는 손으로 짠 판정이 아니라 서버가 낸 진짜 판정을 든다** — 같은 프로세스에서 `backend.chat_permissions.for_agent` 를 실 registry 행으로 불러
`chat_permissions` 칸에 싣는다(로스터 응답과 같은 모양). 그 모양이 바뀌면 이 시험이 먼저 알려 준다.

1. 칸 이름 — 화면의 여섯 칸(Approve everything · 네 단 · 자기 설정)이 서버의 까닭 문구가 부르는 이름(`chat_permissions.LABELS`)과 글자까지 같다.
2. 고르지 않은 대화는 그 에이전트가 거는 가장 좁은 칸으로 선다(owner 결정 2026-10-29) — 못 거는 에이전트와 판정이 없는 에이전트는 막히고, 행동이 없으면
   자기 설정이다.
3. 자기 설정(`agent`)은 `strict_permission` 만 싣고(서버가 `enforce_own` 으로 다시 잰다), 어떤 모드도 못 거는 에이전트에서는 막힌다(PR #285 5차 리뷰).
   Approve everything 은 `approval: "all"`, 단은 `permission` + `strict_permission` 이다.
4. 고를 수 없는 칸(서버가 `available: false`)이 남아 있으면 보내기가 막히고 요청에 싣지 않는다 — 다른 칸으로 바꿔 보내지 않는다. 덜 걸리는 칸은 경고 꼴이다.
5. Del 은 고르지 않는다 — 메뉴도 알약도 없고(`permissionMenu` 가 null), 무엇을 골랐든 요청에 싣지 않는다.
6. 서버 판정이 없는 에이전트(옛 서버 · 계산 실패)는 막힌 Approve everything 으로 서고 어떤 칸도 고를 수 없다.
7. 재개 열쇠는 권한 모드가 바뀌면 버린다(`chatModel.keepsResumeToken`).

node 가 없으면 skip 이다(`NABLA_REQUIRE_FRONTEND_TOOLS` 가 있으면 실패).
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess

import pytest

from backend import chat_permissions, storage

from _paths import REPO_ROOT

LIB = REPO_ROOT / "frontend" / "src" / "lib"
CHAT_PERMISSION = LIB / "chatPermission.js"
CHAT_MODEL = LIB / "chatModel.js"

RUNNER = r"""
import { pathToFileURL } from 'node:url'
import { readFileSync } from 'node:fs'
const [permPath, modelPath, callsPath] = process.argv.slice(2)
const perm = await import(pathToFileURL(permPath).href)
const model = await import(pathToFileURL(modelPath).href)
const calls = JSON.parse(readFileSync(callsPath, 'utf8'))
process.stdout.write(JSON.stringify(calls.map(([mod, fn, args]) => {
  const m = mod === 'model' ? model : perm
  const out = typeof m[fn] === 'function' ? m[fn](...args) : m[fn]
  return out === undefined ? null : out
})))
"""


def _node() -> str:
    node = shutil.which("node")
    if not node:
        stop = pytest.fail if os.environ.get("NABLA_REQUIRE_FRONTEND_TOOLS") else pytest.skip
        stop("node 가 PATH 에 없다 — 프런트 판정은 node 로 부른다")
    return node


def _js(tmp_path, *calls):
    node = _node()
    runner = tmp_path / "chat-permission.mjs"
    runner.write_text(RUNNER, encoding="utf-8")
    data = tmp_path / "calls.json"
    data.write_text(json.dumps([list(c) if len(c) == 3 else ["perm", *c] for c in calls], ensure_ascii=False), encoding="utf-8")
    proc = subprocess.run([node, str(runner), str(CHAT_PERMISSION), str(CHAT_MODEL), str(data)],
                          capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert proc.returncode == 0, proc.stderr[-2000:]
    return json.loads(proc.stdout)


@pytest.fixture(scope="module")
def agents():
    """로스터 응답 꼴의 에이전트 — 판정은 서버의 진짜 출력이다."""
    rows = {str(m["id"]): m for m in storage.read_model_rows() if m.get("id")}
    # 하네스 카탈로그에 없는 외부 명령 — 승인 우회 플래그를 몰라 어떤 칸도 못 건다
    rows["local-tool"] = {"id": "local-tool", "interface": "cli", "adapter": "external", "command": "local-tool", "cli": {"args": ["{prompt}"], "output": "text"}}

    def agent(aid, mid, mode, name):
        doc = {"id": aid, "name": name, "runtime": "cli", "engine": {"model_id": mid}, "harness_mode": mode}
        return {**doc, "chat_permissions": chat_permissions.for_agent(doc, rows[mid])}

    return {
        "claude": agent("claude", "claude-code", "inherit", "Claude Code"),
        "claude-isolated": agent("claude-isolated", "claude-code", "isolated", "Claude isolated"),
        "kimi": agent("kimi", "kimi", "inherit", "Kimi Code"),
        "tool": agent("tool", "local-tool", "inherit", "Local tool"),
        "agy": agent("agy", "antigravity", "inherit", "Antigravity"),
        "api": agent("api", "deepseek-api", "isolated", "DeepSeek"),
        "del": {"id": "del", "name": "Del", "platform_agent": "del"},
        "bare": {"id": "old", "name": "Old server agent"},          # 판정 칸이 없다
    }


def test_the_menu_names_are_the_server_vocabulary(tmp_path):
    modes, levels, order = _js(tmp_path, ("MODES", []), ("LEVELS", []), ("NARROWEST_FIRST", []))
    assert [m["value"] for m in modes] == [*chat_permissions.CHAT_MODES, "agent"]
    assert [m["label"] for m in modes] == [*(chat_permissions.LABELS[v] for v in chat_permissions.CHAT_MODES), "Agent's own settings"]
    assert levels == list(chat_permissions.CHAT_LEVELS) and order == list(chat_permissions.CHAT_MODES)
    assert all(m["hint"] and len(m["hint"]) <= 100 for m in modes)          # 늘 보이는 글(C1)
    assert _js(tmp_path, *[("normalizePermission", [v]) for v in ("research", "full", "approve", "agent", "sudo", "", None, "Plan")]) == [
        "research", "full", "approve", "agent", None, None, None, None]    # 서버의 `sessions.sanitize_doc` 과 같은 규칙 — 모르는 값은 고르지 않은 것(null)


def test_a_new_chat_starts_at_the_narrowest_mode_the_agent_keeps(tmp_path, agents):
    """owner 결정(2026-10-29) — 고르지 않은 대화는 그 에이전트가 거는 가장 좁은 칸이다: Approve everything 을 거는 Claude 는 그것, 못 거는 Kimi 는 Read-only,
    걸 수 있는 칸이 Full access 뿐인 agy 는 그것. 아무것도 못 거는 외부 명령(Hermes)과 판정이 없는 에이전트(무엇을 거는지 모른다)는 막히고 — 고를 칸이 없으니
    Chat 에서 못 돈다고 말한다 — 행동이 없는 API 에이전트는 자기 설정이다."""
    names = ("claude", "kimi", "agy", "tool", "api", "bare", "del")
    out = _js(tmp_path, *[c for n in names for c in (("defaultMode", [agents[n]]), ("permissionFields", [agents[n], None]),
                                                     ("permissionBlock", [agents[n], None]))])
    got = {n: tuple(out[3 * i:3 * i + 3]) for i, n in enumerate(names)}
    ok = {"blocked": False, "reason": ""}
    assert got["claude"] == ("approve", {"approval": "all"}, ok)
    assert got["kimi"] == ("research", {"permission": "research", "strict_permission": True}, ok)
    assert got["agy"] == ("full", {"permission": "full", "strict_permission": True}, ok)
    assert got["tool"] == ("approve", {}, {"blocked": True, "reason": "Nabla can't enforce any permission mode for Local tool, so it can't run in Chat."})
    assert got["api"] == ("agent", {"strict_permission": True}, ok)
    assert got["bare"] == ("approve", {}, {"blocked": True, "reason": "Nabla can't enforce any permission mode for Old server agent, so it can't run in Chat."})
    assert got["del"] == (None, {}, ok)


def test_the_agents_own_settings_send_only_strictness_and_block_where_nothing_is_enforced(tmp_path, agents):
    """자기 설정은 단도 승인도 싣지 않고 `strict_permission` 만 싣는다 — 서버가 그 에이전트가 어떤 칸이라도 거는지 다시 잰다. 어떤 모드도 못 거는 에이전트
    (외부 명령 · 판정 없음)에서는 막힌다(owner 결정 · PR #285 5차 리뷰 — 이 칸이 늘 열려 있어 그런 에이전트의 막힘이 풀렸다)."""
    names = ("claude", "kimi", "tool", "agy", "api", "bare")
    out = _js(tmp_path, *[c for n in names for c in (("permissionFields", [agents[n], "agent"]), ("permissionBlock", [agents[n], "agent"]))])
    got = {name: (out[2 * i], out[2 * i + 1]) for i, name in enumerate(names)}
    for name in ("claude", "kimi", "agy", "api"):
        assert got[name] == ({"strict_permission": True}, {"blocked": False, "reason": ""}), name
    assert got["tool"] == ({}, {"blocked": True, "reason": "Nabla can't enforce any permission mode for Local tool, so it can't run in Chat."})
    assert got["bare"] == ({}, {"blocked": True, "reason": "Nabla can't enforce any permission mode for Old server agent, so it can't run in Chat."})


def test_an_agent_with_nothing_to_limit_runs_on_its_own_settings_whatever_was_picked(tmp_path, agents):
    """제한할 행동이 없는 에이전트(MCP 없는 API)는 입력창에 권한 알약이 없다(D577). 다른 상대에서 고른 칸이나 옛 대화에 남은 칸이 있어도 바꿀 알약이 없으니
    그 칸으로 막지 않고 자기 설정으로 돈다 — 넓힐 행동이 없어 소리 없는 확대가 아니다. 그 뜻은 서버의 판정 칸에서 읽는다(`nothingToLimit`): 행동이 있는 에이전트 ·
    어떤 모드도 못 거는 외부 명령 · 판정이 없는 에이전트 · Del 은 아니다. 행동이 있는 에이전트에 남은 못 거는 칸은 그대로 막힌다."""
    api = agents["api"]
    picks = ("plan", "approve", "research", "full", "agent", None)
    names = ("api", "claude", "claude-isolated", "kimi", "tool", "agy", "bare", "del")
    out = _js(tmp_path, *[c for v in picks for c in (("effectiveMode", [api, v]), ("permissionBlock", [api, v]), ("permissionFields", [api, v]))],
              *[("nothingToLimit", [agents[n]]) for n in names], ("nothingToLimit", [None]),
              ("permissionBlock", [agents["kimi"], "edits"]), ("effectiveMode", [agents["claude"], "plan"]))
    ok = {"blocked": False, "reason": ""}
    for i, value in enumerate(picks):
        assert out[3 * i:3 * i + 3] == ["agent", ok, {"strict_permission": True}], value
    flags = out[3 * len(picks):3 * len(picks) + len(names) + 1]
    assert dict(zip([*names, None], flags)) == {"api": True, "claude": False, "claude-isolated": False, "kimi": False, "tool": False, "agy": False,
                                               "bare": False, "del": False, None: False}
    assert out[-2] == {"blocked": True, "reason": "Auto-edit isn't available for Kimi Code. Pick another permission."}
    assert out[-1] == "plan"


def test_an_unavailable_mode_blocks_the_send_and_is_never_sent(tmp_path, agents):
    tool, kimi = agents["tool"], agents["kimi"]
    out = _js(tmp_path, ("permissionBlock", [tool, "research"]), ("permissionFields", [tool, "research"]),
              ("permissionBlock", [kimi, "edits"]), ("permissionFields", [kimi, "edits"]),
              ("permissionMenu", [tool, "research"]))
    assert out[0] == {"blocked": True, "reason": "Nabla can't enforce any permission mode for Local tool, so it can't run in Chat."}       # 고를 칸이 하나도 없다 — 다른 칸을 고르라는 말은 막다른 길이다
    assert out[1] == {}
    assert out[2] == {"blocked": True, "reason": "Auto-edit isn't available for Kimi Code. Pick another permission."}
    assert out[3] == {}
    menu = out[4]
    assert menu["chip"] == {"label": "Read-only", "tone": "blocked", "title": out[0]["reason"]}
    rows = {o["value"]: o for o in menu["options"]}
    for mode in (*chat_permissions.CHAT_MODES, chat_permissions.AGENT):      # 자기 설정 칸까지 막히고 까닭은 서버 문구 그대로다
        assert rows[mode]["disabled"] is True
        assert rows[mode]["note"] == tool["chat_permissions"]["modes"][mode]["note"]
    assert rows["agent"]["note"] == "Nabla can't enforce any mode for this agent, so it can't run in Chat."


def test_an_available_mode_is_sent_as_its_level(tmp_path, agents):
    claude, iso = agents["claude"], agents["claude-isolated"]
    out = _js(tmp_path, *[("permissionFields", [claude, lv]) for lv in chat_permissions.CHAT_LEVELS],
              ("permissionFields", [claude, "approve"]),
              ("permissionMenu", [claude, "research"]), ("permissionMenu", [claude, "full"]), ("permissionMenu", [iso, "plan"]),
              ("permissionMenu", [claude, None]), ("permissionMenu", [claude, "approve"]))
    # 고른 단은 `strict_permission` 과 같이 간다 — 서버가 시작 직전에 다시 잰다(`chat_permissions.enforce`, PR #285 리뷰)
    assert out[:4] == [{"permission": lv, "strict_permission": True} for lv in chat_permissions.CHAT_LEVELS]
    assert out[4] == {"approval": "all"}                                     # Approve everything 은 서버가 늘 다시 잰다
    research, full, iso_plan, default, picked = out[5:]
    # 상속 claude 의 읽기 전용은 덜 걸린다(사용자의 설정이 같이 돈다) — 경고 꼴과 그 덧말
    assert research["chip"]["tone"] == "partial" and "Your own settings for this agent" in research["chip"]["title"]
    assert full["chip"] == {"label": "Full access", "tone": "picked", "title": "Permission: Full access. Edits files and runs commands without asking."}
    assert iso_plan["chip"]["tone"] == "picked"                               # 격리 claude 의 plan 은 벤더가 다 건다
    assert default["chip"] == {"label": "Approve everything", "tone": "default",
                               "title": "Permission: Approve everything. Asks you before every action the agent takes. The narrowest mode this agent can keep."}
    assert [o["value"] for o in default["options"] if o["checked"]] == ["approve"]
    assert [o["label"] for o in default["options"]][0] == "Approve everything"
    assert picked["chip"]["tone"] == "picked"                                 # 고른 칸은 기본이라는 말을 붙이지 않는다


def test_the_own_settings_line_names_the_level_only_when_it_is_a_real_mode(tmp_path, agents):
    out = _js(tmp_path, *[("agentHint", [agents[n]]) for n in ("claude", "claude-isolated", "kimi", "tool", "bare", "agy")])
    assert out == ["Runs with the agent's own settings, like Auto-edit.", "Runs with the agent's own settings, like Full access.",
                   # 상속 Kimi 의 기본은 edits 인데 Kimi 에는 그 모드가 없다 — 이름을 대지 않는다
                   "Runs with the settings the agent already has.",
                   "Runs with the settings the agent already has.",
                   "Runs with the settings the agent already has.",
                   # agy 의 edits 는 Chat 에서 닫혔다(always-proceed) — 그 이름을 대지 않는다
                   "Runs with the settings the agent already has."]


def test_antigravity_offers_only_full_access(tmp_path, agents):
    """agy 는 늘 `--dangerously-skip-permissions` 와 같이 돈다 — 공식 문서로는 그 플래그가 모든 모드에서 쓰기 · 명령을 승인하므로 제한 모드 셋은 막히고 까닭을 단다.
    행동마다 Nabla 에 묻는 길도 없어 Approve everything 도 막힌다."""
    menu = _js(tmp_path, ("permissionMenu", [agents["agy"], None]))[0]
    rows = {o["value"]: o for o in menu["options"]}
    for level in ("research", "plan", "edits"):
        assert rows[level]["disabled"] is True and "--dangerously-skip-permissions" in rows[level]["note"], level
    assert rows["approve"]["disabled"] is True
    assert rows["full"]["disabled"] is False and rows["full"]["checked"] is True


def test_a_mode_a_resumed_session_cannot_keep_is_sent_without_the_resume_token(tmp_path, agents):
    """서버가 `resume: false` 라고 한 칸(kimi 상속 모드의 읽기 전용 단 — 재개한 세션은 처음 묶인 도구를 지킨다)에서는 재개 열쇠를 싣지 않는다(`permissionResumes`)
    — 입력창은 그 턴을 앞 대화를 붙인 새 세션으로 보낸다. 나머지 칸 · 에이전트 · 자기 설정은 종전대로 잇는다. 고르지 않은 Kimi 는 Read-only 로 서므로 잇지 않는다."""
    kimi, claude, bare = agents["kimi"], agents["claude"], agents["bare"]
    assert kimi["chat_permissions"]["modes"]["plan"]["resume"] is False      # 입력은 서버의 진짜 판정이다
    out = _js(tmp_path, *[("permissionResumes", [kimi, lv]) for lv in (None, "research", "plan", "full", "agent")],
              ("permissionResumes", [claude, None]), ("permissionResumes", [claude, "plan"]), ("permissionResumes", [bare, "plan"]))
    assert out == [False, False, False, True, True, True, True, True]


def test_a_reopened_conversation_shows_the_last_queued_mode_not_a_stale_get(tmp_path):
    """다시 열 때 세울 칸(`restoredPermission`) — GET 을 보낼 때 그 대화의 저장이 끝나지 않았거나 GET 이 도는 사이 새 저장이 줄 섰으면 GET 은 앞 값일 수 있어
    마지막으로 줄 선 값을 세운다(PR #285 2차 · 4차 리뷰: GET 이 도는 사이 Plan 을 고르고 그 PUT 이 먼저 끝나면 옛 GET 의 Full access 가 섰다). 끝난 저장만 있으면
    서버의 값이 이긴다(다른 창이 바꿨을 수 있다). 표지는 `{ seq, permission, settled }` — `before` 는 GET 을 보낼 때의 사본이다."""
    done_plan = {"seq": 1, "permission": "plan", "settled": True}
    out = _js(tmp_path,
              ("restoredPermission", ["full", None, None]),                                           # 저장이 없었다 — 서버
              ("restoredPermission", ["full", None, done_plan]),                                      # GET 이 도는 사이 줄 서 먼저 끝났다(4차 리뷰)
              ("restoredPermission", ["full", {**done_plan, "settled": False}, done_plan]),           # GET 을 보낼 때 아직 돌던 저장(2차 리뷰)
              ("restoredPermission", ["full", done_plan, done_plan]),                                 # 오래전에 끝난 저장 — 서버
              ("restoredPermission", ["plan", done_plan, {"seq": 2, "permission": None, "settled": False}]),   # GET 사이에 고르지 않음으로 되돌렸다
              ("restoredPermission", ["sudo", None, None]),                                           # 서버의 모르는 값은 고르지 않은 것
              ("restoredPermission", ["approve", None, None]))
    assert out == ["full", "plan", "plan", "full", None, None, "approve"]


def test_del_never_takes_a_mode(tmp_path, agents):
    """Del 에는 권한 메뉴도 알약도 없다 — 옛 Plan 알약의 자리(`fixed`)까지 없앴다(owner 결정 2026-11-06). 무엇을 골랐든 싣지 않고 막지도 않는다."""
    out = _js(tmp_path, ("permissionMenu", [agents["del"], "full"]), ("permissionFields", [agents["del"], "full"]),
              ("permissionBlock", [agents["del"], "full"]), ("DEL_FIXED", []), ("permissionMenu", [agents["claude"], None]))
    assert out[0] is None
    assert out[1] == {} and out[2] == {"blocked": False, "reason": ""}
    assert out[3] is None                                                              # 고정 한 줄 상수도 없다
    assert "fixed" not in out[4] and set(out[4]) == {"warning", "chip", "options"}


def test_without_a_server_judgment_no_mode_can_be_picked(tmp_path, agents):
    """판정이 없는 에이전트(옛 서버 · 계산 실패)는 무엇을 거는지 모른다 — 자기 설정까지 여섯 칸 모두 막히고 보내지 않는다."""
    bare = agents["bare"]
    menu, block, fields, own = _js(tmp_path, ("permissionMenu", [bare, None]), ("permissionBlock", [bare, "plan"]), ("permissionFields", [bare, "plan"]),
                                   ("permissionFields", [bare, "agent"]))
    assert [o["disabled"] for o in menu["options"]] == [True] * 6
    assert {o["note"] for o in menu["options"]} == {"Nabla couldn't check this mode for this agent."}
    assert menu["chip"]["label"] == "Approve everything" and menu["chip"]["tone"] == "blocked"     # 고르지 않으면 막힌 채 — 넓은 쪽으로 혼자 가지 않는다
    assert block == {"blocked": True, "reason": "Nabla can't enforce any permission mode for Old server agent, so it can't run in Chat."} and fields == {} and own == {}


def test_a_resume_token_is_kept_only_while_the_mode_stays(tmp_path):
    turn = {"agent": "claude", "workspace": "C:/repo", "pick": "", "permission": "plan"}
    same = {"agent": "claude", "workspace": "C:/repo", "pick": ""}
    out = _js(tmp_path, ("model", "keepsResumeToken", [turn, {**same, "permission": "plan"}]),
              ("model", "keepsResumeToken", [turn, {**same, "permission": "full"}]),
              ("model", "keepsResumeToken", [turn, {**same, "permission": None}]),
              ("model", "keepsResumeToken", [{**turn, "permission": None}, same]),         # 둘 다 Default(null · 칸 없음)
              ("model", "keepsResumeToken", [{**turn, "permission": None, "platform_agent": "del"}, same]))
    assert out == [True, False, False, True, False]
