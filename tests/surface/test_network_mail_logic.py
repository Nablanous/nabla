"""Nabla network(D592)의 화면 판정(`frontend/src/lib/networkMail.js`) — node 로 불러 잰다.

메일 표지가 목업(Grok Bot 의 SendToAgent)과 같은 꼴로 서는가: 같은 보낸 이의 이어진 메일이 한 묶음(`2 messages`)이고, 대화록 줄이나 다른 보낸 이가 끼면 새 묶음이다.
얼굴은 이름 첫 글자의 중립 원이다(다른 봇의 로고를 쓰지 않는다). 연결 설정의 Messages 스위치 · 짝은 저장 직전에 다시 읽은 문서의 그 칸만 고친다.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess

import pytest

from _paths import REPO_ROOT

LIB = (REPO_ROOT / "frontend" / "src" / "lib" / "networkMail.js").as_uri()
RUNNER = """
import { readFileSync } from 'node:fs'
const [lib, data] = process.argv.slice(2)
const m = await import(lib)
const calls = JSON.parse(readFileSync(data, 'utf-8'))
const out = calls.map(([fn, args]) => {
  try { const v = m[fn](...args); return v === undefined ? null : v } catch (e) { return { error: e.message } }
})
process.stdout.write(JSON.stringify(out))
"""


def js(tmp_path, *calls):
    node = shutil.which("node")
    if node is None:
        if os.environ.get("NABLA_REQUIRE_FRONTEND_TOOLS"):
            pytest.fail("node is required here")
        pytest.skip("node is not installed")
    runner = tmp_path / "network-mail.mjs"
    runner.write_text(RUNNER, encoding="utf-8")
    data = tmp_path / "calls.json"
    data.write_text(json.dumps([list(c) for c in calls], ensure_ascii=False), encoding="utf-8")
    proc = subprocess.run([node, str(runner), LIB, str(data)], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert proc.returncode == 0, proc.stderr[-2000:]
    return json.loads(proc.stdout)


def mail(mid, at, *, sender="pa:nablanous-pm", name="Nablanous PM", state="queued", **more):
    return {"id": mid, "from": sender, "from_name": name, "sent_at": at, "text": f"text of {mid}", "state": state, **more}


VIEW = {"open": True, "can_open": False, "operated": True, "waiting": 2,
        "mail": [mail("nm_1", "2026-11-06T12:57:00Z"), mail("nm_2", "2026-11-06T12:57:30Z"),
                 mail("nm_3", "2026-11-06T13:05:00Z", sender="pa:marlow-pm", name="Marlow PM", state="read", stripped=2),
                 {"id": "", "text": "no id"}, "junk"]}


def test_mail_groups_by_sender_and_place_and_falls_before_the_first_later_line(tmp_path):
    rows = js(tmp_path, ("mailRows", [VIEW]))[0]
    assert [r["id"] for r in rows] == ["nm_1", "nm_2", "nm_3"] and rows[2]["stripped"] == 2 and rows[0]["name"] == "Nablanous PM"
    times = ["2026-11-06T12:50:00Z", "2026-11-06T13:00:00Z", None, "2026-11-06T13:10:00Z"]
    slots, empty, untimed, split = js(
        tmp_path,
        ("placeMail", [times, rows]),
        ("placeMail", [[], []]),
        ("placeMail", [["2026-11-06T12:00:00Z"], [{"id": "x", "from": "pa:a", "name": "A", "at": "", "text": "t"}]]),
        ("placeMail", [["2026-11-06T12:57:10Z"], rows[:2]]),
    )
    # 12:57 의 둘(같은 보낸 이)은 13:00 줄 앞에 한 묶음, 13:05 의 하나(다른 보낸 이)는 13:10 줄 앞에(시각 없는 줄은 건너뛴다)
    assert [[(g["from"], [m["id"] for m in g["items"]]) for g in slot] for slot in slots] == [
        [], [("pa:nablanous-pm", ["nm_1", "nm_2"])], [], [("pa:marlow-pm", ["nm_3"])], []]
    assert empty == [[]] and untimed == [[], [{"key": "x", "from": "pa:a", "name": "A", "at": "", "items": [{"id": "x", "from": "pa:a", "name": "A", "at": "", "text": "t"}]}]]
    # 대화록 줄이 사이에 끼면 같은 보낸 이라도 새 묶음이다
    assert [[m["id"] for m in g["items"]] for g in split[0]] == [["nm_1"]] and [[m["id"] for m in g["items"]] for g in split[1]] == [["nm_2"]]


def test_the_divider_words_match_the_mock_in_english(tmp_path):
    out = js(tmp_path, ("countLabel", [1]), ("countLabel", [2]), ("stateWord", ["queued", "Claude"]), ("stateWord", ["handed", "Claude"]),
             ("stateWord", ["handed", ""]), ("stateWord", ["read", "Claude"]), ("stateWord", ["replied", "Claude"]), ("stateWord", ["bogus", "x"]),
             ("senderFace", [{"name": "Nablanous PM"}]), ("senderFace", [{"name": "  "}]), ("senderFace", [{"name": "넙치 PM"}]),
             ("peerNote", ["Claude"]), ("fromLabel", [1]), ("fromLabel", [3]))
    assert out[:8] == ["1 message", "2 messages", "Waiting for the next turn", "Given to Claude", "Given to the agent", "Read", "Answered", ""]
    assert out[-2:] == ["Message from", "3 messages from"]                                   # 받는 대화의 표지(D614 - t2063u "message from 어떤 agent")
    assert out[8] == {"initial": "N", "name": "Nablanous PM"} and out[9] == {"initial": "?", "name": "An agent"}
    assert out[10] == {"initial": "넙", "name": "넙치 PM"}                                    # 이름은 사람이 정한 글자 그대로(화면 글이 아니라 데이터다)
    assert out[11] == "Other agents sent these on Nabla network. Claude reads them as a peer's words, not yours."


def test_the_messages_switch_and_peers_change_only_their_own_field(tmp_path):
    conn = {"id": "nablanous-pm", "kind": "personal", "can": {"report": True, "messages": False}, "allow": {"agents": ["codex"]}}
    paired = {**conn, "can": {"messages": True}, "allow": {"agents": ["codex"], "message_peers": ["marlow-pm"]}}
    out = js(tmp_path,
             ("messagesAvailable", [conn]), ("messagesAvailable", [{**conn, "kind": "service"}]), ("messagesAvailable", [{**conn, "revoked_at": "x"}]),
             ("messagesAvailable", [{**conn, "can": {"research_scan": True}}]),
             ("resolveMessagesToggle", [conn, True]), ("resolveMessagesToggle", [paired, True]), ("resolveMessagesToggle", [{**conn, "kind": "service"}, True]),
             ("peersOf", [paired]), ("peersOf", [conn]),
             ("resolvePeers", [conn, {"add": ["marlow-pm"]}]), ("resolvePeers", [paired, {"add": ["marlow-pm"]}]),
             ("resolvePeers", [paired, {"remove": ["marlow-pm"]}]), ("resolvePeers", [paired, {"add": ["nablanous-pm"]}]),
             ("pairQuestion", ["nablanous-pm", "marlow-pm"]))
    assert out[0] is True and out[1] is False and out[2] is False and out[3] is False
    assert out[4] == {"skip": False, "doc": {**conn, "can": {"report": True, "messages": True}}}
    assert out[5] == {"skip": True, "doc": paired} and out[6] == {"error": "This connection can no longer use Nabla network"}
    assert out[7] == ["marlow-pm"] and out[8] == []
    assert out[9] == {"skip": False, "doc": {**conn, "allow": {"agents": ["codex"], "message_peers": ["marlow-pm"]}}}
    assert out[10]["skip"] is True                                                     # 이미 짝이다
    assert out[11] == {"skip": False, "doc": {**paired, "allow": {"agents": ["codex"]}}}   # 비면 칸을 지운다
    assert out[12]["skip"] is True                                                     # 자기 자신은 짝이 아니다
    assert out[13]["title"] == "Let nablanous-pm and marlow-pm message each other?"
    assert "starts a turn there right away, without asking you" in out[13]["hint"]           # D626 - 이 허락이 메일 차례의 승인이라 묻는 글이 말한다


def test_a_pair_written_on_either_side_shows_on_both_rows(tmp_path):
    # 서버의 `paired` 는 어느 한쪽 문서에 적히면 짝이다 - 적지 않은 쪽 줄에도 칩이 서야 그 짝을 보고 풀 수 있다
    pm = {"id": "nablanous-pm", "kind": "personal", "can": {"messages": True}, "allow": {"message_peers": ["marlow-pm", "gone-bot"]}}
    jz = {"id": "marlow-pm", "kind": "personal", "can": {"messages": True}}
    lone = {"id": "lone-bot", "kind": "personal", "can": {"messages": True}, "allow": {"message_peers": ["lone-bot"]}}
    out = js(tmp_path, ("pairedIds", [pm, [pm, jz, lone]]), ("pairedIds", [jz, [pm, jz, lone]]), ("pairedIds", [lone, [pm, jz, lone]]),
             ("pairedIds", [None, [pm]]), ("pairedIds", [jz, None]))
    assert out == [["gone-bot", "marlow-pm"], ["nablanous-pm"], [], [], []]


THREAD = {"between": [{"address": "pa:nablanous-pm", "name": "Nablanous PM"}, {"address": "pa:marlow-pm", "name": "Marlow PM"}],
          "messages": [
              {**mail("nm_1", "2026-11-06T12:57:00Z", state="replied"), "to": "chat:20261106-125600-ab12", "to_kind": "chat", "to_title": "Login redirect"},
              {**mail("nm_2", "2026-11-06T12:58:00Z", sender="pa:marlow-pm", name="Old name"), "to": "pa:nablanous-pm", "to_kind": "inbox",
               "reply_to": "nm_1", "stripped": 1},
              {**mail("nm_3", "2026-11-06T12:59:00Z", state="handed"), "to": "pa:marlow-pm", "to_kind": "inbox"},
              {"id": "nm_4", "text": "no sender"}, "junk"],
          "total": 5}


def test_the_thread_between_two_agents_reads_both_directions_with_where_and_state(tmp_path):
    # 두 에이전트 사이 대화(D628) - 이름은 `between` 의 지금 이름, 어디로는 대화 제목 · 상대의 메일함, 메일함 메일의 상태는 가져가기 낱말이다
    view, empty, title, untitled = js(tmp_path, ("threadView", [THREAD]), ("threadView", [None]), ("threadTitle", [{"between": THREAD["between"]}]),
                                      ("threadTitle", [{"between": []}]))
    assert [m["id"] for m in view["messages"]] == ["nm_1", "nm_2", "nm_3"] and view["older"] == 2 and view["total"] == 5
    first, second, third = view["messages"]
    assert (first["name"], first["where"], first["state"]) == ("Nablanous PM", "In Login redirect", "Answered")
    assert (second["name"], second["where"], second["state"], second["replyTo"], second["stripped"]) == ("Marlow PM", "To Nablanous PM's inbox", "Not picked up yet", "nm_1", 1)
    assert (third["where"], third["state"]) == ("To Marlow PM's inbox", "Picked up")
    assert empty == {"between": [], "messages": [], "total": 0, "older": 0}
    assert title == "Nablanous PM and Marlow PM" and untitled == "Conversation"


def test_only_a_connections_group_in_a_bot_chat_opens_the_thread(tmp_path):
    group = {"from": "pa:nablanous-pm", "name": "Nablanous PM"}
    out = js(tmp_path, ("threadAvailable", [group, True]), ("threadAvailable", [group, False]), ("threadAvailable", [{"from": "chat:20261106-125600-ab12"}, True]),
             ("threadAvailable", [{"from": "pa:Bad Id"}, True]), ("threadAvailable", [None, True]), ("threadOpenLabel", [group]), ("threadOpenLabel", [{}]))
    assert out == [True, False, False, False, False, "Conversation with Nablanous PM", "Conversation with An agent"]
