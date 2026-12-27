"""에이전트 상세의 순수 판정 — `frontend/src/lib/agentDetail.js`(D522)와 `frontend/src/lib/agentIdentity.js`(D589)를 node 로 불러 잰다.

`signInState` 는 Status 구역의 `Signed in` 줄(값과 그 줄의 단추)이고, `removePlan` 은 지우기를 받는 문과 확인 창의 문장이다.
`identityLine` · `identityActions` 는 `Nostr identity` 구역의 상태 줄과 단추이고, `restoreBody` 는 되살리기 창이 보내는 본문(nsec 는 보내기 전에 막는다)이다.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess

import pytest

from _paths import REPO_ROOT

AGENT_DETAIL = REPO_ROOT / "frontend" / "src" / "lib" / "agentDetail.js"
AGENT_IDENTITY = REPO_ROOT / "frontend" / "src" / "lib" / "agentIdentity.js"

# removePlan 은 문장을 짓는 함수(`note`)를 돌려준다 - 그 자리에서 이름 하나로 불러 글로 바꾼다
RUNNER = r"""
import { pathToFileURL } from 'node:url'
import { readFileSync } from 'node:fs'
const [modPath, callsPath] = process.argv.slice(2)
const mod = await import(pathToFileURL(modPath).href)
const calls = JSON.parse(readFileSync(callsPath, 'utf8'))
process.stdout.write(JSON.stringify(calls.map(([fn, args]) => {
  const out = mod[fn](...args)
  return out && typeof out.note === 'function' ? { ...out, note: out.note('Claude Code') } : out
})))
"""


def _node() -> str:
    node = shutil.which("node")
    if not node:
        stop = pytest.fail if os.environ.get("NABLA_REQUIRE_FRONTEND_TOOLS") else pytest.skip
        stop("node 가 PATH 에 없다 — 프런트 판정은 node 로 부른다")
    return node


def _js(tmp_path, *calls, module=AGENT_DETAIL):
    node = _node()
    runner = tmp_path / "agent-detail.mjs"
    runner.write_text(RUNNER, encoding="utf-8")
    data = tmp_path / "calls.json"
    data.write_text(json.dumps([[fn, args] for fn, args in calls], ensure_ascii=False), encoding="utf-8")
    proc = subprocess.run([node, str(runner), str(module), str(data)], capture_output=True, text=True,
                          encoding="utf-8", timeout=60)
    assert proc.returncode == 0, proc.stderr[-2000:]
    return json.loads(proc.stdout)


BOTH = {"official": True, "terminal": True}


def test_sign_in_prefers_the_official_window_and_falls_back_to_the_terminal(tmp_path):
    out = _js(
        tmp_path,
        ("signInState", [None, BOTH]),
        ("signInState", [{"logged_in": True, "login_available": True}, BOTH]),
        ("signInState", [{"logged_in": False, "login_available": True}, BOTH]),
        ("signInState", [{"logged_in": None, "login_available": True}, BOTH]),
        ("signInState", [{"logged_in": False, "login_available": False}, BOTH]),
        ("signInState", [{"logged_in": None, "login_available": False}, BOTH]),
        ("signInState", [{"logged_in": False, "login_available": True}, {"official": False, "terminal": True}]),
        ("signInState", [{"logged_in": False, "login_available": False}, {"official": True, "terminal": False}]),
    )
    assert out == [
        {"text": None, "action": None},                      # 상태를 아직 못 받았다 - 줄이 없다
        {"text": "Yes", "action": None},                     # 로그인됐다 - 단추가 없다
        {"text": "No", "action": "official"},                # 공식 명령이 있다 - 카드와 같은 Login 창
        {"text": "Unknown", "action": "official"},           # 모른다 - 공식 창은 확인되지 않은 동안 선다(카드와 같은 조건)
        {"text": "No", "action": "terminal"},                # 공식 명령이 없다 - 그 에이전트의 터미널
        {"text": None, "action": None},                      # API 에이전트 - 로그인이 없다, 줄도 터미널도 없다
        {"text": "No", "action": "terminal"},                # 공식 창을 열 수 없는 자리 - 터미널로 내려간다
        {"text": "No", "action": None},                      # 둘 다 열 수 없다 - 단추가 없다
    ]


def test_remove_picks_the_door_that_accepts_the_agent_and_says_what_happens(tmp_path):
    cli = {"id": "claude", "source": "user", "runtime": "cli", "provenance": {"source": "harness-catalog"}}
    out = _js(
        tmp_path,
        ("removePlan", [cli]),
        ("removePlan", [{**cli, "provenance": {"source": "form"}}]),
        ("removePlan", [{"id": "deepseek-flash", "source": "user", "runtime": "openai_compat", "provenance": {"source": "form"}}]),
        ("removePlan", [{"id": "my-dsh", "source": "user", "runtime": "dsh"}]),
        ("removePlan", [{"id": "writer", "source": "user", "runtime": "cli", "schema": 2, "revision": 3}]),
        ("removePlan", [{**cli, "provenance": {"source": "form"}, "agent_class": "base", "specialized": True}]),
        ("removePlan", [{"id": "shipped", "source": "builtin", "runtime": "cli"}]),
        ("removePlan", [None]),
    )
    found, typed, api, dsh, spec, studio, builtin, missing = out
    assert found["allowed"] and found["route"] == "roster"
    assert found["note"] == ("Claude Code is removed from Agent Hub. Past runs and chats stay. "
                             "If the CLI is still installed, Nabla adds it again the next time it opens.")
    assert typed["route"] == "roster" and "adds it again" not in typed["note"]     # 이 PC 에서 찾아 들인 CLI 만 자동 등록이 다시 들인다
    assert api["route"] == "roster" and "adds it again" not in api["note"]
    assert dsh["route"] == "harness" and dsh["note"].startswith("Claude Code, its harness file and its model entry are removed.")
    assert spec["route"] == "spec" and spec["note"].startswith("Claude Code and its instructions are removed.")
    assert studio["route"] == "studio" and studio["note"].startswith("Claude Code, its settings and its model entry are removed.")     # Studio 의 하네스 폼(D769)
    for blocked in (builtin, missing):
        assert blocked == {"allowed": False, "route": None, "reason": "Built-in agent — it cannot be removed", "note": ""}


# ── Nostr identity 구역(D589) ─────────────────────────────────────────────

STATES = ["ready", "none", "unavailable", "key_missing", "mismatch", "moved", "deleted", "unreadable"]


def test_every_identity_state_has_its_own_line_and_its_own_buttons(tmp_path):
    views = [{"state": s} for s in STATES] + [{"state": "orphaned", "agent_exists": True}, {"state": "orphaned", "agent_exists": False}]
    lines = _js(tmp_path, *[("identityLine", [v]) for v in views], ("identityLine", [None]), module=AGENT_IDENTITY)
    actions = _js(tmp_path, *[("identityActions", [v]) for v in views], ("identityActions", [None]), module=AGENT_IDENTITY)
    assert len({line["text"] for line in lines}) == len(lines)                      # 상태마다 다른 말이다
    assert all(line["tone"] in ("ok", "warn", "mut") and 0 < len(line["text"]) <= 100 for line in lines)
    assert dict(zip(STATES, actions)) == {
        "ready": ["backup", "rotate", "delete"], "none": ["create"], "unavailable": ["create"], "key_missing": ["restore", "rotate", "delete"],
        "mismatch": ["restore", "rotate", "delete"], "moved": ["relink", "restore", "delete"], "deleted": ["restore", "create"], "unreadable": [],
    }
    assert actions[-3:] == [["adopt", "fresh"], ["backup", "delete"], []]          # 다시 들인 에이전트 · 지워진 에이전트 · 아직 못 읽음
    assert lines[0]["tone"] == "ok" and "secure storage" in lines[0]["text"]
    # 서버의 고정 문장과 같은 글 — 키링 없음(app_secrets.UNAVAILABLE_MESSAGE) · 열쇠 없음(nostr_identity.KEY_MISSING + 마침표)
    assert lines[STATES.index("unavailable")]["text"] == "Secure storage is not available on this computer"
    assert lines[STATES.index("key_missing")]["text"] == "This computer doesn't have this agent's key."


def test_the_restore_body_never_carries_a_raw_secret_key(tmp_path):
    subject = {"kind": "roster", "id": "scout"}
    raw = "nsec1" + "q" * 58                                                         # 꼴만 맞춘 글 — 열쇠가 아니다
    out = _js(tmp_path,
              ("restoreBody", [raw, "a long enough passphrase", subject]),
              ("restoreBody", ["  NSEC1" + "q" * 58, "a long enough passphrase", subject]),
              ("restoreBody", ["", "x", subject]),
              ("restoreBody", ["ncryptsec1qqqq", "", subject]),
              ("restoreBody", ["ncryptsec1qqqq", "pass", None]),
              ("restoreBody", ["ncryptsec1qqqq", "pass", subject]),
              ("restoreBody", ['{"format": "nabla.agent-identities/1", "identities": []}', "pass", None]),
              ("restoreBody", ["{broken", "pass", None]),
              ("restoreBody", ['{"format": "nabla.agent-identities/1", "identities": [{"subject": {"kind": "roster", "id": "a"}, "ncryptsec": " nsec1' + "q" * 58 + '"}]}', "pass", None]),
              module=AGENT_IDENTITY)
    assert out[0] == out[1] == {"error": "This is a secret key. Nabla never asks for one."}
    assert [o.get("error") for o in out[2:5]] == ["Paste a backup first", "Enter the backup passphrase", "Restore this backup from the agent it belongs to"]
    assert out[5] == {"body": {"backup": "ncryptsec1qqqq", "passphrase": "pass", "kind": "roster", "subject_id": "scout"}}
    assert out[6] == {"body": {"backup": {"format": "nabla.agent-identities/1", "identities": []}, "passphrase": "pass"}}
    assert out[7] == {"error": "That isn't a Nabla identity backup"}
    assert out[8] == {"error": "This is a secret key. Nabla never asks for one."}          # 모두 백업 파일 안의 날 nsec 도 보내기 전에 막는다


def test_passphrase_short_name_summary_and_file_name(tmp_path):
    out = _js(tmp_path,
              ("passphraseProblem", ["short", "short"]),
              ("passphraseProblem", ["            ", "            "]),
              ("passphraseProblem", ["a long enough passphrase", "a long enough passphrasE"]),
              ("passphraseProblem", ["a long enough passphrase", "a long enough passphrase"]),
              ("shortNpub", ["npub1" + "a" * 58]),
              ("shortNpub", ["npub1short"]),
              ("restoreSummary", [[{"id": "a", "result": "restored"}, {"id": "b", "result": "imported"}, {"id": "c", "result": "failed", "reason": "Nope"}]]),
              ("restoreSummary", [[{"id": "a", "result": "imported"}]]),
              ("missingCount", [[{"state": "none"}, {"state": "deleted", "agent_exists": True}, {"state": "deleted", "agent_exists": False},
                                 {"state": "ready"}, {"state": "orphaned"}]]),
              module=AGENT_IDENTITY)
    assert out[0] == out[1] == "Use a passphrase of at least 12 characters"
    assert out[2] == "The passphrases don't match" and out[3] == ""
    assert out[4] == "npub1aaaaaaa…aaaaaa" and out[5] == "npub1short"
    assert out[6] == {"text": "Restored 2 · 1 failed", "failures": ["c: Nope"]} and out[7] == {"text": "Restored 1", "failures": []}
    assert out[8] == 2                                                               # 없음 · 남은 에이전트의 지운 신원 — 지워진 에이전트 것은 세지 않는다


def test_the_system_prompt_hint_names_only_where_the_prompt_is_used(tmp_path):
    """D662 4 - soul 은 Nabla 가 돌리는 팀 노드에 실리고, 엔진 Chat 에는 특화 에이전트의 오버레이로만 실린다. 기본 에이전트의 안내가 Chat 에 실린다고 말하던
    옛 글(`Added to this agent's prompt in chats and agent teams.`)은 틀렸다 - 엔진의 기본 instance 에는 Nabla 의 오버레이가 없다."""
    out = _js(tmp_path, ("promptHint", [False]), ("promptHint", [True]), ("promptHint", []))
    assert out[0] == "Added to this agent's prompt in agent teams. Chat runs this agent without it."
    assert out[1] is None                      # 어디에나 실리는 글에는 안내가 없다(D724)
    assert out[2] == out[0]
