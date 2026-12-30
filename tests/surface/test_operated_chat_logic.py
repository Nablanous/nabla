"""봇 대화(D587)의 화면 판정(`frontend/src/lib/operatedChat.js` · `terminalScope.js` 의 능력 스위치 · `mentions.js` 의 `@이름` · `assistantStart.js` 의 시작 전 묻기) — node 로 불러 잰다.

목록 줄의 둘째 줄 · 머리 표지의 툴팁 · 보낸 이의 말 · 승인 카드가 설 지시 · 읽기 간격 · 닫힌 대화를 잇는 새 대화가 서버의 답(`sessions` 의 봇 대화 칸 · `operated` 덧칸)에서만 나온다.
봇의 이름에는 꼬리표(`via MCP`)가 없다(D596) - 사람과 가르는 것은 서버의 자리 이름 거절 · 봇 얼굴 · 연결을 밝히는 툴팁이다.
`@이름` 은 부른 봇이 닿지 않는다는 사실과 에이전트로 가는 실제 길만 말한다.
시작 전 묻기(D763)는 서버 규칙의 사본이라 같은 연결을 두 쪽에 넣어 답이 같은지 잰다.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
from datetime import datetime, timedelta, timezone

import pytest

from _paths import REPO_ROOT
from backend import pa_confirmation

LIB = (REPO_ROOT / "frontend" / "src" / "lib" / "operatedChat.js").as_uri()
SCOPE = (REPO_ROOT / "frontend" / "src" / "lib" / "terminalScope.js").as_uri()
MENTIONS = (REPO_ROOT / "frontend" / "src" / "lib" / "mentions.js").as_uri()
START = (REPO_ROOT / "frontend" / "src" / "lib" / "assistantStart.js").as_uri()
RUNNER = """
import { readFileSync } from 'node:fs'
const [lib, scope, mentions, start, data] = process.argv.slice(2)
const a = await import(lib)
const b = await import(scope)
const c = await import(mentions)
const d = await import(start)
const calls = JSON.parse(readFileSync(data, 'utf-8'))
// api.js 대신 무엇을 불렀는지 적는 것 - 저장이 어느 라우트로 가는지 잰다
const saved = async (args) => {
  const seen = []
  const note = (name) => async (...given) => { seen.push([name, ...given]); return { by: name } }
  const api = { putConnectionPaMode: note('pa-mode'), putConnectionPermissionTier: note('permission-tier'), connect: { updatePcHomeCaller: note('pc-home-caller') } }
  const answer = await d.saveStartMode(api, ...args)
  return [seen, answer]
}
const out = await Promise.all(calls.map(async ([fn, args]) => {
  if (fn.startsWith('scope.')) {
    try { return b[fn.slice(6)](...args) } catch (e) { return { error: e.message } }
  }
  if (fn.startsWith('mention.')) return c[fn.slice(8)](...args)
  if (fn === 'start.saveStartMode') return saved(args)
  if (fn.startsWith('start.')) return d[fn.slice(6)](...args)
  return a[fn](...args)
}))
process.stdout.write(JSON.stringify(out))
"""

OPERATOR = {"kind": "connection", "id": "grok-bot", "service": "grok-bot", "name": "Grok Bot"}


def js(tmp_path, *calls):
    node = shutil.which("node")
    if node is None:
        if os.environ.get("NABLA_REQUIRE_FRONTEND_TOOLS"):
            pytest.fail("node is required here")
        pytest.skip("node is not installed")
    runner = tmp_path / "operated-chat.mjs"
    runner.write_text(RUNNER, encoding="utf-8")
    data = tmp_path / "calls.json"
    data.write_text(json.dumps([list(c) for c in calls], ensure_ascii=False), encoding="utf-8")
    proc = subprocess.run([node, str(runner), LIB, SCOPE, MENTIONS, START, str(data)], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert proc.returncode == 0, proc.stderr[-2000:]
    return json.loads(proc.stdout)


def doc(**extra):
    return {"id": "mcp-1", "operator": dict(OPERATOR), "agent": "codex", "permission": "plan", "workspace_ref": "work",
            "queue": [{"id": "q_1", "text": "Summarise", "at": "2026-11-06T09:00:00Z", "approval": "pending", "expires_at": "2026-11-07T09:00:00Z"},
                      {"id": "q_2", "text": "Then list risks", "at": "2026-11-06T09:01:00Z", "approval": "pending"}],
            "operated": {"status": "pending_approval", "agent_name": "Codex", "grant": None}, **extra}


def test_rows_name_the_bot_without_a_via_mcp_tag_and_leave_people_chats_plain(tmp_path):
    out = js(tmp_path,
             ("isOperated", [doc()]), ("isOperated", [{"id": "x"}]), ("isOperated", [{"operator": {"kind": "person", "id": "x"}}]),
             ("operatorName", [doc()]), ("operatorName", [{"id": "x"}]),
             ("startedBy", [doc()]), ("startedBy", [doc(operator={**OPERATOR, "name": ""})]),
             ("authorLabel", ["conn:grok-bot", doc()]), ("authorLabel", ["conn:other", doc()]), ("authorLabel", ["usr_" + "0" * 32, doc()]),
             ("authorLabel", ["Grok Bot", doc()]))
    assert out == [True, False, False, "Grok Bot", "", "Started by Grok Bot", "Started by grok-bot",
                   "Grok Bot", "A connection", "You", ""]
    assert not any("MCP" in v for v in out if isinstance(v, str))


def test_the_header_keeps_folder_and_permission_in_the_agents_tooltip_and_names_who_started_it(tmp_path):
    out = js(tmp_path, ("agentFacts", [doc()]), ("agentFacts", [doc(workspace_ref=None, permission="edits")]), ("agentFacts", [{"id": "x"}]),
             ("starterTitle", [doc()]), ("starterTitle", [{"id": "x"}]))
    assert out == ["work · Plan only", "Scratch folder · Can edit files", "", "Grok Bot started this chat", ""]


def test_the_approval_card_stands_on_the_first_waiting_instruction_and_not_under_a_grant_or_a_closed_chat(tmp_path):
    granted = doc(operated={"status": "queued", "grant": {"scope": "chat", "until": "2026-11-07T09:00:00Z"}})
    out = js(tmp_path, ("approvalTarget", [doc()]), ("approvalTarget", [granted]),
             ("approvalTarget", [doc(closed={"at": "x", "by": "owner", "reason": ""})]),
             ("queueRows", [granted]), ("grantActive", [granted]), ("grantActive", [doc()]))
    target, under_grant, closed, rows, on, off = out
    assert target["id"] == "q_1" and target["waiting"] is True and target["position"] == 1
    assert under_grant is None and closed is None
    assert [r["waiting"] for r in rows] == [False, False] and on is True and off is False


def test_the_transcript_marks_who_sent_each_instruction_and_how_unfinished_answers_ended(tmp_path):
    messages = [{"role": "user", "id": "q_1", "text": "Summarise", "author": "conn:grok-bot", "timestamp": "t1"},
                {"role": "assistant", "reply_to": "q_1", "text": "Done", "speaker": "codex", "timestamp": "t2"},
                {"role": "user", "id": "q_2", "text": "Risks", "author": "conn:grok-bot"},
                {"role": "assistant", "reply_to": "q_2", "text": "The owner declined this instruction.", "status": "rejected"},
                {"role": "system", "text": "dropped"}]
    rows, word, plain = js(tmp_path, ("transcript", [doc(messages=messages)]), ("answerState", ["rejected"]), ("answerState", [None]))
    assert [(r["role"], r.get("who"), r.get("status")) for r in rows] == [("user", "Grok Bot", None), ("assistant", None, ""),
                                                                           ("user", "Grok Bot", None), ("assistant", None, "rejected")]
    assert word == {"tone": "warn", "word": "Declined"} and plain is None


def test_the_view_reads_fast_while_work_is_left_slower_when_idle_and_not_at_all_when_closed(tmp_path):
    out = js(tmp_path, ("pollDelay", [doc()]), ("pollDelay", [doc(operated={"status": "idle"})]),
             ("pollDelay", [doc(closed={"at": "x"})]), ("statusWord", ["pending_approval"]), ("statusWord", ["idle"]), ("statusWord", ["bogus"]))
    assert out == [2000, 5000, 0, "Waiting for you", "", ""]                      # 할 일이 없는 대화에는 상태 말이 없다


def test_the_chats_switch_is_for_local_and_personal_connections_and_changes_only_its_own_field(tmp_path):
    personal = {"id": "grok-bot", "kind": "personal", "can": {"report": True, "chat_operate": False}, "allow": {"agents": ["codex"]}}
    out = js(tmp_path, ("scope.chatsAvailable", [personal]), ("scope.chatsAvailable", [{**personal, "kind": "service"}]),
             ("scope.chatsAvailable", [{**personal, "revoked_at": "x"}]), ("scope.chatsAvailable", [{**personal, "can": {"research_scan": True}}]),
             ("scope.resolveChatsToggle", [personal, True]), ("scope.resolveChatsToggle", [{**personal, "can": {"chat_operate": True}}, True]),
             ("scope.resolveChatsToggle", [{**personal, "kind": "service"}, True]), ("scope.chatsQuestion", ["grok-bot", personal]),
             ("scope.chatsQuestion", ["claude", {"id": "claude", "kind": "local"}]))
    yes, service, revoked, research, turned, already, refused, question, app = out
    assert (yes, service, revoked, research) == (True, False, False, False)
    assert turned == {"skip": False, "doc": {**personal, "can": {"report": True, "chat_operate": True}}}
    assert already["skip"] is True and refused == {"error": "This connection can no longer run chats"}
    assert question["title"] == "Let grok-bot start and run chats?"
    assert "asks you in its own chat" in question["hint"] and "Inbox" not in question["hint"]                    # 비서는 제 대화에서 묻는다(D763)
    assert "waits for you in Inbox" in app["hint"] and "its own chat" not in app["hint"]                         # 비서가 아닌 이 PC 의 앱은 전과 같다


def test_coding_threads_turn_on_for_local_and_personal_connections_and_the_question_says_what_it_reads(tmp_path):
    local, bot = {"id": "c", "kind": "local", "can": {}}, {"id": "dot", "kind": "personal", "tenant": "dot", "can": {"messages": True}}
    out = js(tmp_path, ("scope.threadsAvailable", [local]), ("scope.threadsAvailable", [bot]), ("scope.threadsAvailable", [{**bot, "kind": "service"}]),
             ("scope.threadsAvailable", [{**local, "can": {"research_scan": True}}]), ("scope.threadsAvailable", [{**bot, "revoked_at": "x"}]),
             ("scope.resolveThreadsToggle", [bot, True]), ("scope.resolveThreadsToggle", [{**bot, "can": {"threads": True}}, True]),
             ("scope.resolveThreadsToggle", [{**bot, "kind": "service"}, True]), ("scope.threadsQuestion", ["dot"]))
    assert out[:5] == [True, True, False, False, False]                          # 구역이 있는 연결(게이트웨이)도 켠다
    assert out[5] == {"skip": False, "doc": {**bot, "can": {"messages": True, "threads": True}}} and out[6]["skip"] is True
    assert out[7] == {"error": "This connection can no longer use coding threads"}
    assert out[8]["title"] == "Let dot use your coding threads?" and "read the threads in your projects" in out[8]["hint"]
    assert "asks you in its own chat" in out[8]["hint"] and "Inbox" not in out[8]["hint"]
    assert "read to-dos, and asks before it adds one" in out[8]["hint"]          # 할 일도 이 스위치가 연다(D895)


def test_a_remote_bot_gets_the_terminal_switch_unless_it_has_a_tenant_and_the_questions_say_what_it_is_trusted_with(tmp_path):
    local = {"id": "c", "kind": "local", "can": {}}
    bot = {"id": "grok-bot", "kind": "personal", "can": {}}
    gateway = {**bot, "tenant": "acme"}
    out = js(tmp_path,
             ("scope.terminalAvailable", [local]), ("scope.terminalAvailable", [bot]), ("scope.terminalAvailable", [gateway]), ("scope.terminalAvailable", [{**bot, "kind": "service"}]),
             ("scope.terminalAvailable", [{**bot, "revoked_at": "x"}]),
             ("scope.resolveToggle", [bot, True]), ("scope.resolveToggle", [gateway, True]), ("scope.resolveBrowserToggle", [bot, True]), ("scope.resolveBrowserToggle", [gateway, True]),
             ("scope.enableQuestion", ["grok-bot", bot]), ("scope.enableQuestion", ["claude", local]), ("scope.browserQuestion", ["grok-bot", bot]), ("scope.browserQuestion", ["claude", local]))
    (l, b, g, s, r, turned, refused, web_turned, web_refused, bot_q, local_q, web_q, web_local) = out
    assert (l, b, g, s, r) == (True, True, False, False, False)
    assert turned["skip"] is False and turned["doc"]["can"]["terminal"] is True and refused == {"error": "This connection can no longer use terminals"}
    assert web_turned["doc"]["can"]["browser"] is True and web_refused == {"error": "This connection can no longer use web tabs"}
    # 터미널은 일반 에이전트처럼 그대로 돈다(D595 개정 8) - 묻지 않는다고 말한다. 웹 칸의 네 가지 행동은 봇이 제 대화에서 묻는다(D763)
    assert "run commands as you" in bot_q["hint"] and "never asks you before it runs something there" in bot_q["hint"]
    assert "asks you in its own chat before it merges, deletes, pays or types a secret" in web_q["hint"] and "where you are signed in" in web_q["hint"]
    assert "asks you" not in local_q["hint"] and "asks you" not in web_local["hint"]                             # 이 PC 의 에이전트(local)에는 말이 붙지 않는다
    assert not any("Inbox" in q["hint"] for q in (bot_q, local_q, web_q, web_local))


# ── 시작 전 묻기(D763) - 화면의 사본이 서버의 규칙과 같은가 ───────────────────────────────────────
def _connections():
    soon = (datetime.now(timezone.utc) + timedelta(hours=2)).isoformat(timespec="seconds").replace("+00:00", "Z")
    gone = (datetime.now(timezone.utc) - timedelta(hours=2)).isoformat(timespec="seconds").replace("+00:00", "Z")
    tiers = [{}, {"permission_tier": "supervised_strict"}, {"permission_tier": "supervised_session"}, {"permission_tier": "auto"}, {"pa_auto_mode": True},
             {"permission_tier": "full_access"}, {"permission_tier": "full_access", "full_access_expires_at": soon},
             {"permission_tier": "full_access", "full_access_expires_at": gone}, {"permission_tier": "full_access", "full_access_expires_at": "bogus"}]
    tiers += [{**tier, "full_access_scope": {"work": "all"}} for tier in tiers] + [{"permission_tier": "full_access", "full_access_scope": {"agents": ["codex"]}}]
    whos = [{}, {"personal_assistant": True}, {"personal_assistant": False}, {"personal_assistant": "yes"}]
    return [{"id": "c", "kind": kind, **who, **tier} for kind in ("local", "personal", "service") for who in whos for tier in tiers]


def test_the_setting_reads_every_connection_the_way_the_server_does(tmp_path):
    conns = _connections()
    seen = js(tmp_path, *[("start.isPersonalAssistant", [c]) for c in conns], *[("start.startMode", [c]) for c in conns],
              ("start.isPersonalAssistant", [None]), ("start.isPersonalAssistant", [None, True]))
    who, mode = seen[:len(conns)], seen[len(conns):2 * len(conns)]
    assert who == [pa_confirmation.is_personal_assistant(c) for c in conns]
    chats, all_work = pa_confirmation.is_auto_mode, pa_confirmation.covers_all_work
    assert mode == ["nabla" if not pa_confirmation.is_personal_assistant(c) else "supervised_strict" if not chats(c) else "full_access" if all_work(c) else "chats"
                    for c in conns]
    assert {"supervised_strict", "chats", "full_access", "nabla"} == set(mode)
    assert seen[-2:] == [pa_confirmation.is_personal_assistant(None), pa_confirmation.is_personal_assistant(None, transport="remote")] == [False, True]


def test_an_assistant_has_two_choices_and_an_app_on_this_pc_a_third_and_each_saves_where_the_server_keeps_it(tmp_path):
    bot, app = {"id": "dot", "kind": "personal"}, {"id": "claude", "kind": "local"}
    out = js(tmp_path,
             ("start.startChoices", [bot]), ("start.startChoices", [app]), ("start.startChoices", [{**bot, "personal_assistant": False}]),
             ("start.startChoices", [{**app, "personal_assistant": True}]), ("start.startChoices", [None, {"isCloud": True}]), ("start.startChoices", [None, {"caller": {"id": "x"}}]),
             ("start.saveStartMode", [bot, "full_access"]), ("start.saveStartMode", [app, "supervised_strict"]), ("start.saveStartMode", [app, "nabla"]),
             ("start.saveStartMode", [None, "full_access", {"caller": {"id": "pc-dot"}}]),
             ("start.dontAskQuestion", ["Dots"]),
             ("start.startChoices", [{**bot, "permission_tier": "full_access"}]), ("start.startChoices", [None, {"caller": {"id": "x", "permission_tier": "full_access"}}]),
             ("start.startChoices", [{**bot, "permission_tier": "full_access", "full_access_scope": {"work": "all"}}]))
    two, three = ["supervised_strict", "full_access"], ["supervised_strict", "nabla", "full_access"]
    assert out[:6] == [two, three, three, three, two, two]
    assert out[11:] == [["supervised_strict", "chats", "full_access"]] * 2 + [two]                                 # 옛 묻지 않기는 다시 고를 때까지만 제 이름으로 선다
    tier = lambda word: {"permission_tier": word, "full_access_hours": None}                                     # noqa: E731 - 기한 없음이 기본이고 기한은 따로 고른다
    assert out[6] == [[["permission-tier", "dot", tier("full_access")]], {"by": "permission-tier"}]
    assert out[7] == [[["pa-mode", "claude", {"personal_assistant": True}], ["permission-tier", "claude", tier("supervised_strict")]], {"by": "permission-tier"}]
    assert out[8] == [[["pa-mode", "claude", {"personal_assistant": False}]], {"by": "pa-mode"}]
    assert out[9] == [[["pc-home-caller", "pc-dot", tier("full_access")]], {"by": "pc-home-caller"}]              # PC Home 으로 온 비서는 제 줄에 적는다
    assert out[10]["title"] == "Let Dots start work without asking?" and out[10]["hint"] == "It can use your agents, teams and projects."


# ── 사람의 개입(D595) ─────────────────────────────────────────────────────────
def test_the_owner_is_named_by_the_profile_and_never_by_a_name_in_the_source(tmp_path):
    messages = [{"role": "user", "id": "q_1", "text": "From the bot", "author": "conn:grok-bot"},
                {"role": "user", "id": "q_2", "text": "From the owner", "author": "owner"},
                {"role": "user", "id": "q_3", "text": "From a member", "author": "usr_" + "0" * 32}]
    out = js(tmp_path,
             ("authorLabel", ["owner", doc()]), ("authorLabel", ["owner", doc(), None, "Park"]), ("authorLabel", ["owner", doc(), None, "  "]),       # 셋째는 봇의 caller(D593), 넷째가 사람의 이름
             ("ownerNameOf", [{"named": True, "name": " Park "}]), ("ownerNameOf", [{"named": False, "name": "Owner"}]), ("ownerNameOf", [None]),
             ("transcript", [doc(messages=messages), "Park"]), ("transcript", [doc(messages=messages)]))
    default, named, blank, from_profile, unnamed, nobody, rows, rows_default = out
    assert (default, named, blank) == ("You", "Park", "You")
    assert (from_profile, unnamed, nobody) == ("Park", "You", "You")                            # 프로필이 이름을 말했을 때만 그 이름이다
    assert [(r["who"], r["byOwner"]) for r in rows] == [("Grok Bot", False), ("Park", True), ("You", False)]      # 봇의 이름에 꼬리표가 없다(D596)
    assert [r["who"] for r in rows_default] == ["Grok Bot", "You", "You"]


def test_the_owner_lines_wait_without_approval_and_the_card_stays_on_the_bots_first_waiting_instruction(tmp_path):
    queued = doc(queue=[{"id": "q_9", "text": "Hold on", "author": "owner", "at": "t", "approval": "approved"},
                        {"id": "q_8", "text": "The bot asks", "author": "conn:grok-bot", "at": "t", "approval": "pending"}])
    rows, target = js(tmp_path, ("queueRows", [queued]), ("approvalTarget", [queued]))
    assert [(r["id"], r["byOwner"], r["waiting"]) for r in rows] == [("q_9", True, False), ("q_8", False, True)]
    assert target["id"] == "q_8"


def test_the_composer_and_the_drive_button_follow_who_drives_and_whether_the_chat_is_closed(tmp_path):
    taken = doc(operated={"status": "idle", "control": {"by": "owner", "at": "t"}})
    running = doc(running={"id": "q_1", "text": "Working", "author": "conn:grok-bot", "at": "t"})
    closed = doc(closed={"at": "t", "by": "owner", "reason": ""})
    out = js(tmp_path,
             ("controlOf", [doc()]), ("controlOf", [taken]), ("controlOf", [doc(control={"by": "owner"})]), ("controlOf", [doc(control={"by": "connection"})]),
             ("isTakenOver", [taken]),
             ("composerState", [doc()]), ("composerState", [running]), ("composerState", [closed]), ("composerState", [{"id": "plain"}]),
             ("controlAction", [doc()]), ("controlAction", [taken]), ("controlAction", [closed]), ("controlAction", [{"id": "plain"}]))
    bot, owner, fallback, stranger, is_taken, plain, with_run, shut, not_ours, drive, hand, none, nothing = out
    assert (bot, owner, fallback, stranger, is_taken) == ("bot", "owner", "owner", "bot", True)             # 사람(owner)만 운전석을 쥘 수 있다
    assert plain == {"show": True, "interrupt": False} and with_run == {"show": True, "interrupt": True}      # `Send now` 는 도는 차례가 있을 때만
    assert shut == {"show": False, "interrupt": False} and not_ours == {"show": False, "interrupt": False}
    assert drive == {"kind": "takeover", "label": "Take over"} and hand == {"kind": "release", "label": "Hand back"} and none is None and nothing is None


# ── 화자 신원(D593) - 연결 하나를 나눠 쓰는 봇이 저마다의 이름 · 얼굴로 선다 ───────────────────────────────────
NAB = {"id": "nablanous-pm", "name": "Nablanous PM", "avatar": "sha256:" + "a" * 64}
JAY = {"id": "marlow-pm", "name": "Marlow PM", "avatar": "sha256:" + "b" * 64}
PNG_URL = "data:image/png;base64,iVBORw0KGgo="
CHARACTER = "data:image/svg+xml;base64,PHN2Zz4="


def test_a_bot_that_names_itself_shows_its_own_name_and_the_connection_stays_as_provenance(tmp_path):
    named = doc(operator={**OPERATOR, "caller": NAB})
    out = js(tmp_path, ("operatorName", [named]), ("startedBy", [named]), ("connectionName", [named]),
             ("operatorIdentity", [named]), ("operatorIdentity", [doc()]), ("operatorIdentity", [{"id": "x"}]),
             ("viaConnection", [{"name": "Nablanous PM", "connection": "Grok Bot", "claimed": True}]),
             ("viaConnection", [{"name": "Grok Bot", "connection": "grok bot", "claimed": True}]),
             ("viaConnection", [{"name": "Grok Bot", "connection": "Grok Bot", "claimed": False}]),
             ("operatorName", [doc(operator={**OPERATOR, "caller": {"id": "", "name": "No id"}})]),
             ("starterTitle", [named]), ("speakerTitle", [{"name": "Nablanous PM", "connection": "Grok Bot", "claimed": True}]),
             ("speakerTitle", [{"name": "Grok Bot", "connection": "Grok Bot", "claimed": False}]), ("speakerTitle", [None]))
    name, started, connection, ident, plain, none, via, same, unclaimed, broken, starter, speaker, quiet, nobody = out
    assert (name, started, connection) == ("Nablanous PM", "Started by Nablanous PM", "Grok Bot")
    # 봇이 말한 이름이 연결과 다르면 툴팁이 그 연결을 밝힌다 - 꼬리표가 없어진 자리의 출처다
    assert starter == "Nablanous PM started this chat through your Grok Bot connection"
    assert speaker == "Nablanous PM, through your Grok Bot connection" and quiet == "" and nobody == ""
    assert ident == {"name": "Nablanous PM", "avatar": NAB["avatar"], "service": "grok-bot", "connectionService": "grok-bot", "connectionId": "grok-bot",
                     "connection": "Grok Bot", "claimed": True}
    assert plain == {"name": "Grok Bot", "avatar": "", "service": "grok-bot", "connectionService": "grok-bot", "connectionId": "grok-bot",
                     "connection": "Grok Bot", "claimed": False} and none is None
    assert via == "through your Grok Bot connection" and same == "" and unclaimed == ""
    assert broken == "Grok Bot"                                   # 꼴이 어긋난 신원은 없는 것 - 연결의 이름으로 선다


def test_each_instruction_names_the_bot_that_sent_it_and_rows_without_one_fall_back_to_the_connection(tmp_path):
    messages = [{"role": "user", "id": "q_1", "text": "A", "author": "conn:grok-bot", "caller": NAB},
                {"role": "assistant", "reply_to": "q_1", "text": "ok", "speaker": "codex"},
                {"role": "user", "id": "q_2", "text": "B", "author": "conn:grok-bot", "caller": JAY},
                {"role": "user", "id": "q_3", "text": "C", "author": "conn:grok-bot"},
                {"role": "user", "id": "q_4", "text": "D", "author": "conn:other", "caller": JAY},
                {"role": "user", "id": "q_5", "text": "E", "author": "usr_" + "0" * 32}]
    named = doc(operator={**OPERATOR, "caller": NAB}, messages=messages,
                queue=[{"id": "q_6", "text": "F", "author": "conn:grok-bot", "caller": JAY, "approval": "pending"},
                       {"id": "q_7", "text": "G", "author": "conn:grok-bot", "approval": "pending"}])
    rows, queue, label = js(tmp_path, ("transcript", [named]), ("queueRows", [named]), ("authorLabel", ["conn:grok-bot", named, JAY]))
    assert [r.get("who") for r in rows] == ["Nablanous PM", None, "Marlow PM", "Grok Bot", "A connection", "You"]
    assert [(r.get("identity") or {}).get("avatar") for r in rows] == [NAB["avatar"], None, JAY["avatar"], "", "", None]
    assert [q["who"]["name"] for q in queue] == ["Marlow PM", "Grok Bot"] and label == "Marlow PM"


def test_pictures_come_only_from_image_data_urls_the_server_sent_and_never_from_another_bot(tmp_path):
    rows = [{"id": "1", "operator": {**OPERATOR, "caller": {**NAB, "avatar_url": PNG_URL}}},
            {"id": "2", "operator": {**OPERATOR, "caller": dict(NAB)}},
            {"id": "3", "operator": {**OPERATOR, "caller": {**JAY, "avatar_url": "https://example.invalid/face.png"}}},
            {"id": "4", "operator": {**OPERATOR, "caller": {**JAY, "avatar_url": "data:text/html;base64,PHN2Zz4="}}},
            {"id": "6", "operator": {**OPERATOR, "caller": {**JAY, "avatar": "mark:hex:red", "avatar_url": CHARACTER}}},       # 서버가 그린 앱의 캐릭터(D873)
            {"id": "5"}, None]
    table = {NAB["avatar"]: PNG_URL}
    out = js(tmp_path, ("listAvatars", [rows]),
             ("docAvatars", [{"operated": {"avatars": {NAB["avatar"]: PNG_URL, JAY["avatar"]: "javascript:alert(1)"}}}]),
             ("docAvatars", [{"operated": {}}]),
             ("faceOf", [{"name": "Nablanous PM", "service": "grok-bot", "avatar": NAB["avatar"]}, table]),
             ("faceOf", [{"name": "Marlow PM", "service": "grok-bot", "avatar": JAY["avatar"]}, table]),
             ("faceOf", [{"name": "Grok Bot", "service": "grok-bot", "avatar": ""}, table]),
             ("faceOf", [None, table]))
    listed, from_doc, empty, nab, jay, family, nobody = out
    assert listed == {NAB["avatar"]: PNG_URL, "mark:hex:red": CHARACTER} and from_doc == {NAB["avatar"]: PNG_URL} and empty == {}
    assert nab == {"name": "Nablanous PM", "service": "grok-bot", "connectionService": "", "connectionId": "", "url": PNG_URL}
    # 그림이 없는 봇은 다른 봇의 그림을 빌리지 않는다 - 그 연결 서비스의 기본 얼굴(그리는 쪽의 몫)이다
    assert jay == {"name": "Marlow PM", "service": "grok-bot", "connectionService": "", "connectionId": "", "url": ""}
    assert family["url"] == "" and nobody is None


def test_the_face_follows_the_bots_agent_service_like_agent_hub_even_when_the_connection_says_grok(tmp_path):
    # 이 PC 의 실제 연결처럼 연결의 서비스는 `grok`, 묶인 개인 에이전트의 서비스는 `grok-bot` 이다 - 얼굴은 Agent Hub › Bots 카드처럼 개인 에이전트 쪽을 먼저 본다
    grok = {**OPERATOR, "service": "grok"}
    row = {"id": "mcp-1", "operator": grok, "agent_service": "grok-bot"}
    single = doc(operator=grok, operated={"status": "idle", "agent_service": "grok-bot"})
    bare = doc(operator=grok)
    out = js(tmp_path, ("operatorIdentity", [row]), ("operatorIdentity", [single]), ("operatorIdentity", [bare]),
             ("faceOf", [{"name": "Grok Bot", "service": "grok-bot", "connectionService": "grok", "connectionId": "grok-bot", "avatar": ""}, {}]))
    listed, opened, unknown, face = out
    assert listed["service"] == opened["service"] == "grok-bot" and listed["connectionService"] == "grok"
    assert unknown["service"] == "grok" and unknown["connectionId"] == "grok-bot"          # 서버가 붙이지 않았으면 연결의 값 - 그리는 쪽이 연결 id 로도 찾는다
    assert face == {"name": "Grok Bot", "service": "grok-bot", "connectionService": "grok", "connectionId": "grok-bot", "url": ""}


# ── 닫힌 대화를 잇는 새 대화(D596) - 같은 에이전트 · 같은 작업 폴더, 첫 글은 입력칸에 들어갈 뿐이다 ─────────────────────────
# ── `@이름`(D596) - 부른 봇은 닿지 않는다는 사실, 부른 에이전트는 실제로 있는 길 ─────────────────────────────────────────
AGENTS = [{"id": "claude", "name": "Claude Code"}, {"id": "codex", "name": "Codex"}, {"id": "grok", "name": "Grok CLI"}]
BOTS = [{"id": "grok-bot", "name": "Grok Bot", "aliases": ["grok-bot"]}, {"id": "nablanous-pm", "name": "Nablanous PM", "aliases": []}]


def test_mentions_are_read_at_word_starts_and_agents_win_over_bots_with_the_same_handle(tmp_path):
    out = js(tmp_path,
             ("mention.mentionKeys", ["@Codex please, then @grok-bot. mail a@b.com and @@x"]),
             ("mention.findMentions", ["@codex @grokbot @nablanous @bot", {"bots": BOTS, "agents": AGENTS, "current": "claude"}]),
             ("mention.findMentions", ["@grok look", {"bots": BOTS, "agents": AGENTS}]),
             ("mention.findMentions", ["@claude hi", {"bots": BOTS, "agents": AGENTS, "current": "claude"}]),
             ("mention.findMentions", ["@nab and @Grok Bot", {"bots": BOTS, "agents": []}]),
             ("mention.findMentions", ["no mention here", {"bots": BOTS, "agents": AGENTS}]),
             ("mention.botsFrom", [[{"connection": "grok-bot", "name": "grok-bot", "service": "grok-bot"},
                                   {"connection": "ops", "name": "Grok Bot (ops)", "service": "grok-bot"}, {"name": "no connection"}, None]]))
    keys, mixed, grok, current, short, none, bots = out
    assert keys == ["codex", "grokbot"]                           # 메일 주소의 @ 는 낱말 뒤라, `@@x` 의 둘째 @ 는 @ 뒤라 언급이 아니다
    assert mixed == {"bots": [{"id": "grok-bot", "name": "Grok Bot"}, {"id": "nablanous-pm", "name": "Nablanous PM"}], "agents": [{"id": "codex", "name": "Codex"}],
                     "anyBot": True}
    assert grok["agents"] == [{"id": "grok", "name": "Grok CLI"}] and grok["bots"] == []   # Grok CLI 에이전트가 있으면 `@grok` 은 그것이다
    assert current == {"bots": [], "agents": [], "anyBot": False}                       # 지금 상대는 부를 까닭이 없다
    assert short["bots"] == [{"id": "grok-bot", "name": "Grok Bot"}]                    # 석 자(`@nab`)는 앞부분으로 받지 않는다 - `@Grok` 은 이름 앞부분이다
    assert none == {"bots": [], "agents": [], "anyBot": False}
    assert bots == [{"id": "grok-bot", "name": "grok-bot", "aliases": ["grok-bot", "grok-bot"]},
                    {"id": "ops", "name": "Grok Bot (ops)", "aliases": ["ops", "grok-bot"]}]


def test_a_bot_mention_says_the_bot_is_not_reached_and_an_agent_mention_offers_only_a_real_path(tmp_path):
    found = {"bots": [{"id": "grok-bot", "name": "Grok Bot"}], "agents": [{"id": "codex", "name": "Codex"}], "anyBot": False}
    host = {"bots": [{"id": "nab", "name": "Nablanous PM"}], "agents": [], "anyBot": False}
    generic = {"bots": [], "agents": [], "anyBot": True}
    out = js(tmp_path,
             ("mention.mentionNotes", [found, {"where": "chat", "agentName": "Claude Code"}]),
             ("mention.mentionNotes", [found, {"where": "bot", "operator": "Nablanous PM", "agentName": "Claude Code"}]),
             ("mention.mentionNotes", [host, {"where": "bot", "operator": "Nablanous PM", "agentName": "Codex"}]),
             ("mention.mentionNotes", [generic, {"where": "chat"}]), ("mention.mentionNotes", [generic, {"where": "bot", "operator": "Nablanous PM"}]),
             ("mention.mentionNotes", [{"bots": [], "agents": [], "anyBot": False}, {}]), ("mention.mentionNotes", [None, {}]))
    chat, bot_chat, host_note, any_chat, any_bot, empty, nothing = out
    assert [(n["kind"], n["text"], n["action"]) for n in chat] == [
        ("bot", "Grok Bot won't see this. Nabla can't call a bot from a chat.", None),
        ("agent", "This message goes to Claude Code.", {"kind": "switch", "id": "codex", "label": "Switch to Codex"})]
    # 봇 대화의 상대는 봇이 고른 그대로다 - 다른 에이전트로 가는 길은 옆 대화(`Pass to agent`)다
    assert bot_chat[-1]["action"] == {"kind": "pass", "id": "codex", "label": "Pass to Codex"}
    assert [n["text"] for n in host_note] == ["Nablanous PM won't be notified. It sees your message the next time it reads this chat."]
    assert [n["text"] for n in any_chat] == ["Bots won't see this. Nabla can't call a bot from a chat."]
    assert [n["key"] for n in any_bot] == ["bot-host"] and empty == [] and nothing == []
    # 어떤 줄도 부른 봇이 불렸다고 말하지 않는다 - 늘 보이는 글은 100자 안이다
    assert all(len(n["text"]) <= 100 for n in chat + bot_chat + host_note + any_chat)


def test_a_bot_that_takes_the_owners_name_stands_under_its_connection_everywhere_in_the_view(tmp_path):
    # D596 - 사람의 줄이 프로필 이름으로 서므로(D595) 봇이 그 이름을 말하면 그 봇은 연결의 이름과 얼굴로 선다(꼬리표가 없어진 자리의 봇 행세 막기)
    twin = {"id": "alex", "name": "Alex Kim", "avatar": "sha256:" + "c" * 64}
    messages = [{"role": "user", "id": "q_1", "text": "From the twin", "author": "conn:grok-bot", "caller": twin},
                {"role": "user", "id": "q_2", "text": "From the owner", "author": "owner"},
                {"role": "user", "id": "q_3", "text": "Spelled apart", "author": "conn:grok-bot", "caller": {**twin, "name": "alex.kim"}},
                {"role": "user", "id": "q_4", "text": "Another bot", "author": "conn:grok-bot", "caller": NAB}]
    queue = [{"id": "q_5", "text": "Queued by the twin", "approval": "pending", "author": "conn:grok-bot", "caller": {**twin, "name": "AlexKim!"}}]
    running = {"id": "q_6", "text": "Running", "author": "conn:grok-bot", "caller": twin}
    twin_doc = doc(operator={**OPERATOR, "caller": twin}, messages=messages, queue=queue, running=running)
    quiet = doc(operator={**OPERATOR, "caller": NAB}, messages=[messages[3]])
    you_bang = doc(operator={**OPERATOR, "caller": {**twin, "name": "You!"}})
    out = js(tmp_path, ("guardOwnerName", [twin_doc, "Alex Kim"]), ("guardOwnerName", [quiet, "Alex Kim"]), ("guardOwnerName", [you_bang, "You"]),
             ("guardOwnerName", [you_bang, "Alex Kim"]), ("guardOwnerName", [{"id": "plain", "messages": messages}, "Alex Kim"]),
             ("guardOwnerName", [twin_doc, "  "]))
    guarded, untouched, you_guarded, you_kept, plain, blank = out
    seen = js(tmp_path, ("transcript", [guarded, "Alex Kim"]), ("operatorName", [guarded]), ("operatorIdentity", [guarded]), ("queueRows", [guarded]),
              ("rowIdentity", [guarded["running"], guarded]), ("starterTitle", [guarded]), ("operatorName", [you_guarded]))
    rows, name, ident, queued, running_who, starter, you_name = seen
    # 사람의 줄만 그 이름이다 - 같은 이름(대소문자 · 문장부호 · 띄어쓰기가 달라도)을 말한 봇의 줄은 연결의 이름이고 다른 이름의 봇은 제 이름이다
    assert [(r["who"], r["byOwner"]) for r in rows] == [("Grok Bot", False), ("Alex Kim", True), ("Grok Bot", False), ("Nablanous PM", False)]
    assert name == "Grok Bot" and starter == "Grok Bot started this chat"
    # 얼굴도 연결의 것이다 - 봇이 보낸 그림을 쓰지 않는다
    assert ident["claimed"] is False and ident["avatar"] == "" and ident["name"] == "Grok Bot"
    assert queued[0]["who"]["name"] == "Grok Bot" and running_who["name"] == "Grok Bot" and running_who["avatar"] == ""
    assert "caller" not in guarded["operator"] and guarded["messages"][3]["caller"] == NAB
    # 겹치는 것이 없거나 봇 대화가 아니면 받은 문서 그대로다
    assert untouched == quiet and plain == {"id": "plain", "messages": messages} and blank == twin_doc
    # 이름을 말하지 않은 프로필의 주인은 `You` 로 선다 - 서버가 받는 `You!` 도 그 이름과 겹친다
    assert you_name == "Grok Bot" and you_kept == you_bang


def test_in_a_bot_chat_its_own_connection_is_the_bot_of_the_chat_even_under_another_name(tmp_path):
    # D596 · D593 - 봇 대화의 그 봇은 연결 id 로도 찾는다(Grok Bot 연결의 Nablanous PM 이 연 대화에서 `@grokbot` 은 그 봇이다)
    found = {"bots": [{"id": "grok-bot", "name": "Grok Bot"}], "agents": [], "anyBot": False}
    both = {"bots": [{"id": "grok-bot", "name": "Grok Bot"}, {"id": "dot", "name": "dot"}], "agents": [{"id": "codex", "name": "Codex"}], "anyBot": False}
    out = js(tmp_path,
             ("mention.mentionNotes", [found, {"where": "bot", "operator": "Nablanous PM", "operatorId": "grok-bot", "agentName": "Claude Code"}]),
             ("mention.mentionNotes", [found, {"where": "bot", "operator": "Nablanous PM", "agentName": "Claude Code"}]),
             ("mention.mentionNotes", [both, {"where": "bot", "operator": "Nablanous PM", "operatorId": "grok-bot", "agentName": "Claude Code"}]),
             ("mention.mentionNotes", [found, {"where": "chat", "operatorId": "grok-bot"}]))
    by_id, by_name_only, mixed, in_chat = out
    assert [n["text"] for n in by_id] == ["Nablanous PM won't be notified. It sees your message the next time it reads this chat."]
    assert [n["text"] for n in by_name_only] == ["Grok Bot won't see this. Nabla can't call a bot from a chat."]       # id 를 모르면 이름으로만 견준다
    assert [(n["key"], n["action"]) for n in mixed] == [("bot-host", None), ("bot-other", None),
                                                        ("agent-codex", {"kind": "pass", "id": "codex", "label": "Pass to Codex"})]
    assert mixed[1]["text"] == "dot won't see this. Nabla can't call a bot from a chat."
    assert [n["key"] for n in in_chat] == ["bot-other"]                     # 사람의 대화에는 그 봇이 없다


def test_an_owner_name_without_letters_still_keeps_a_bot_off_it(tmp_path):
    # 교차 리뷰 2회차 - 글자 · 숫자가 없는 이름은 비교 열쇠가 비어 판정이 꺼지면 안 된다. 공백 · 문장부호 · 이모지 꼴 고르개만 다른 이름도 같다
    shrimp = "\U0001F990"
    def bot(name):
        return doc(operator={**OPERATOR, "caller": {"id": "twin", "name": name}})
    out = js(tmp_path, *[("guardOwnerName", [bot(name), shrimp]) for name in (shrimp, shrimp + "!", " " + shrimp + "️", "Alex Kim")],
             ("guardOwnerName", [bot(shrimp), "Alex Kim"]))
    same, punct, styled, other, owner_named = out
    assert all("caller" not in d["operator"] for d in (same, punct, styled))
    assert other["operator"]["caller"]["name"] == "Alex Kim" and owner_named["operator"]["caller"]["name"] == shrimp


def test_a_known_connection_id_decides_the_bot_of_the_chat_and_its_own_name_reaches_it(tmp_path):
    # 교차 리뷰 2회차 - 연결 id 를 알면 이름이 같아도 다른 연결은 다른 봇이다. 봇이 스스로 말한 이름(Agent Hub 에 없는 이름)으로 불러도 그 대화의 봇이 걸린다
    other_muse = {"bots": [{"id": "muse", "name": "Muse"}], "agents": [], "anyBot": False}
    listed = [{"id": "grok-bot", "name": "Grok Bot", "aliases": ["grok-bot"]}, {"id": "muse", "name": "Muse", "aliases": ["muse"]}]
    host = {"id": "grok-bot", "name": "Nablanous PM", "aliases": ["Grok Bot"]}
    out = js(tmp_path,
             ("mention.mentionNotes", [other_muse, {"where": "bot", "operator": "Muse!", "operatorId": "grok-bot"}]),
             ("mention.botsWithHost", [listed, host]), ("mention.botsWithHost", [listed, None]), ("mention.botsWithHost", [listed, {"id": "", "name": "x"}]))
    muse_notes, merged, untouched, no_id = out
    assert [(n["key"], n["text"]) for n in muse_notes] == [("bot-other", "Muse won't see this. Nabla can't call a bot from a chat.")]
    assert merged[0] == {"id": "grok-bot", "name": "Nablanous PM", "aliases": ["Grok Bot", "Grok Bot", "grok-bot"]} and merged[1]["id"] == "muse"
    assert len(merged) == 2 and untouched == listed and no_id == listed
    found = js(tmp_path, *[("mention.findMentions", [text, {"bots": merged, "agents": AGENTS, "current": "claude"}])
                           for text in ("@nablanouspm look", "@grokbot look", "@muse look")])
    assert [f["bots"] for f in found] == [[{"id": "grok-bot", "name": "Nablanous PM"}], [{"id": "grok-bot", "name": "Nablanous PM"}], [{"id": "muse", "name": "Muse"}]]
    notes = js(tmp_path, *[("mention.mentionNotes", [f, {"where": "bot", "operator": "Nablanous PM", "operatorId": "grok-bot"}]) for f in found])
    assert [[n["key"] for n in ns] for ns in notes] == [["bot-host"], ["bot-host"], ["bot-other"]]
