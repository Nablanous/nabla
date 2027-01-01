"""Workspace 의 방의 판정(`frontend/src/features/workspace/roomModel.js`, D766) — node 로 불러 잰다.

방은 세션 하나를 메시지 하나로 그린다. 여기서 재는 것은 눈으로 봐서는 놓치는 경계다:

  · `roomFlow` - 세 출처(엔진 세션 · 공유 세션 · 옛 대화)를 한 줄로 세우고 늦은 것이 아래다. 바뀌지 않은 줄은 앞서 그린 객체 그대로다(메시지는 memo 다).
  · `flowSlots` - 포인터나 포커스가 안에 있는 동안은 차례를 붙잡는다: 누르려던 메시지가 다른 메시지로 바뀌지 않고, 새 메시지는 맨 아래에 서며, 사라진 메시지는
    누를 수 없는 채 자리를 지킨다.
  · `withDays` - 날짜 줄과 `New` 줄. 처음부터 다 새것이면 나눌 것이 없고, 보는 동안 온 메시지는 새것이 아니다.
  · `previewText` - Markdown 의 표시를 걷은 석 줄. 문단 안의 줄바꿈은 잇고 항목 · 제목 · 표의 줄은 새 줄이다.
  · `seenDoc` · `isUnseen` - 처음 켠 사람에게 모든 방이 새 일로 보이지 않는다.
  · `firstRoom` - 처음 열 방: 마지막에 보던 방, 없으면 가장 최근에 일이 있던 방.
  · 사람이 한 말(D780) - 세션 사이에 시각대로 서고, 아직 못 보낸 내 말은 늘 맨 아래다. 이어서 한 말은 얼굴을 되풀이하지 않고, 지운 말은 자리를 붙잡지 않으며, 내 말은 `New` 가 아니다.
  · `linkParts` - 글 속의 웹 주소만 링크다. 문장 부호와 짝 없는 괄호는 주소에 들지 않는다.
  · 맡은 개인 에이전트의 보고(D813) - 받은 시각에 서고 그 에이전트의 이름과 얼굴을 지닌다.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess

import pytest

from _paths import REPO_ROOT

MODULE = (REPO_ROOT / "frontend" / "src" / "features" / "workspace" / "roomModel.js").as_uri()
SESSIONS = (REPO_ROOT / "frontend" / "src" / "lib" / "projectSessions.js").as_uri()
HUB = (REPO_ROOT / "frontend" / "src" / "lib" / "hubFaces.js").as_uri()


def node(tmp_path, body: str):
    """`body` 는 `room`(roomModel.js) · `lib`(projectSessions.js) · `hub`(hubFaces.js)를 쓰고 `out(값)` 으로 답한다. 날짜는 이 PC 의 시간대로 읽으므로 UTC 로 고정한다."""
    exe = shutil.which("node")
    if exe is None:
        (pytest.fail if os.environ.get("NABLA_REQUIRE_FRONTEND_TOOLS") else pytest.skip)("node is not installed")
    runner = tmp_path / "runner.mjs"
    runner.write_text(f"import * as room from {json.dumps(MODULE)}\nimport * as lib from {json.dumps(SESSIONS)}\nimport * as hub from {json.dumps(HUB)}\n"
                      f"const out = (v) => process.stdout.write(JSON.stringify(v))\n{body}\n", encoding="utf-8")
    done = subprocess.run([exe, str(runner)], capture_output=True, text=True, encoding="utf-8", timeout=60, env={**os.environ, "TZ": "UTC"})
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


ROWS = """
const shell = (id, at, over = {}) => ({ threadId: id, title: id, status: 'completed', createdAt: at, lastActivityAt: at, agentName: 'Claude', ...over })
const engine = (...rows) => lib.engineSessions(rows)
"""


def test_the_flow_joins_the_three_sources_with_the_latest_at_the_bottom(tmp_path):
    got = node(tmp_path, ROWS + """
const flow = room.roomFlow({
  engine: engine(shell('new', '2026-12-20T09:00:00Z'), shell('old', '2026-12-18T09:00:00Z')),
  shared: [{ id: 's1', title: 'x', status: 'idle', owner: { id: 'usr_paul', name: 'Paul Kim' }, agent: { id: 'codex', name: 'Codex' }, updated_at: '2026-12-19T09:00:00Z' }],
  chats: [{ id: 'c1', title: 'Older chat', agent: 'codex', updatedAt: '2026-12-17T09:00:00Z' }],
  sharedTitle: (s) => `Shared ${s.id}`, agentName: () => 'Codex', you: 'usr_owner',
})
out(flow.map((r) => [r.source, r.id, r.title, r.person && r.person.name]))
""")
    assert got == [["legacy", "c1", "Older chat", None], ["chat", "old", "old", None], ["shared", "s1", "Shared s1", "Paul Kim"], ["chat", "new", "new", None]]


def test_an_unchanged_message_keeps_its_object_and_an_unchanged_flow_its_array(tmp_path):
    got = node(tmp_path, ROWS + """
const read = (reply) => ({ engine: engine(shell('a', '2026-12-20T09:00:00Z'), shell('b', '2026-12-20T08:00:00Z', { reply })) })
const first = room.roomFlow(read({ text: 'Hi', at: null }))
const same = room.roomFlow(read({ text: 'Hi', at: null }), first)
const next = room.roomFlow(read({ text: 'Done', at: null }), first)
out({ array: same === first, b: next[0] === first[0], a: next[1] === first[1], text: next[0].reply.text })
""")
    assert got == {"array": True, "b": False, "a": True, "text": "Done"}


def test_a_held_flow_keeps_its_places_adds_new_messages_below_and_marks_the_gone(tmp_path):
    got = node(tmp_path, ROWS + """
const flow = (...rows) => room.roomFlow({ engine: engine(...rows) })
const brief = (slots) => slots.map((s) => [s.row.id, s.gone, s.at])
const held = room.flowSlots(flow(shell('a', '2026-12-20T08:00:00Z'), shell('b', '2026-12-20T09:00:00Z')))
// a 가 다시 움직여 맨 아래로 갈 차례이고, b 는 보관됐고, c 가 새로 왔다. Task 로 바뀐 a 도 같은 메시지다
const later = flow(shell('a', '2026-12-20T10:00:00Z', { status: 'running', madeBy: 'task' }), shell('c', '2026-12-20T10:05:00Z'))
const kept = room.flowSlots(later, held)
out({ held: brief(held), kept: brief(kept), state: kept[0].row.state, free: brief(room.flowSlots(later)) })
""")
    assert got["held"] == [["a", False, "2026-12-20T08:00:00Z"], ["b", False, "2026-12-20T09:00:00Z"]]
    assert got["kept"] == [["a", False, "2026-12-20T08:00:00Z"], ["b", True, "2026-12-20T09:00:00Z"], ["c", False, "2026-12-20T10:05:00Z"]]
    assert got["state"] == "working"                                          # 자리는 그대로이고 내용은 지금 것이다
    assert got["free"] == [["a", False, "2026-12-20T10:00:00Z"], ["c", False, "2026-12-20T10:05:00Z"]]


def test_day_lines_and_the_one_new_line(tmp_path):
    got = node(tmp_path, ROWS + """
const now = Date.parse('2026-12-20T12:00:00Z')
const slots = room.flowSlots(room.roomFlow({ engine: engine(
  shell('a', '2025-12-31T09:00:00Z'), shell('b', '2026-12-03T09:00:00Z'), shell('c', '2026-12-16T09:00:00Z'), shell('d', '2026-12-19T23:59:00Z'),
  shell('e', '2026-12-20T00:01:00Z'), shell('f', '2026-12-20T11:00:00Z')) }))
const brief = (items) => items.map((i) => (i.type === 'message' ? i.row.id : `${i.type}:${i.label}`))
const news = (since, until = '2026-12-20T10:00:00Z') => brief(room.withDays(slots, now, { since, until })).filter((x) => x.startsWith('new') || x.length === 1).join(' ')
out({
  days: brief(room.withDays(slots, now)),
  between: news('2026-12-19T00:00:00Z'), allNew: news('2025-01-01T00:00:00Z'), none: news('2026-12-20T09:00:00Z'),
  whileHere: news('2026-12-20T09:00:00Z', '2026-12-20T10:00:00Z'),
  ahead: room.dayLabel('2026-12-21T09:00:00Z', now), unknown: [room.dayLabel(null, now), room.clockLabel('soon')], clock: room.clockLabel('2026-12-20T04:05:00Z'),
})
""")
    assert got["days"] == ["day:Dec 31, 2025", "a", "day:Dec 3", "b", "day:Wednesday", "c", "day:Yesterday", "d", "day:Today", "e", "f"]
    assert got["between"] == "a b c new:New d e f"
    assert got["allNew"] == "a b c d e f"                                     # 처음부터 다 새것이면 나눌 것이 없다
    assert got["none"] == got["whileHere"] == "a b c d e f"                    # 보는 동안(10:00 뒤) 온 f 는 새것이 아니다
    assert got["ahead"] == "Today" and got["unknown"] == ["", ""] and got["clock"] == "04:05"


@pytest.mark.parametrize("markdown, want", [
    ("<b>Hello</b> <em>there</em> and 1 < 2 > 0", "Hello there and 1 < 2 > 0"),
    ("<str<i></i>ong>Hi</strong> <3", "Hi <3"),
    ("All 42 tests pass.\n\n- Moved the setup file\n- Replaced `jest.fn` with `vi.fn`", "All 42 tests pass.\n• Moved the setup file\n• Replaced jest.fn with vi.fn"),
    ("# Done\nThe **login** redirect\nnow keeps the query.\n\n1. Read the token\n   from the store\n2) Write it back",
     "Done\nThe login redirect now keeps the query.\n1. Read the token from the store\n2) Write it back"),
    ("```js\nconst a = b || c\n```\nafter", "const a = b || c\nafter"),
    ("| File | Lines |\n|---|---:|\n| a.js | 12 |\n\n---\n> quoted *text*", "File Lines\na.js 12\nquoted text"),
    ("- [x] done [link](http://x.y)\n- 2 * 3 * 4 and snake_case_name", "• done link\n• 2 * 3 * 4 and snake_case_name"),
    ("한 문단이\r\n두 줄이다.\r\n\r\n다음 문단", "한 문단이 두 줄이다.\n다음 문단"),
    ("", ""), (None, ""), (7, ""),
])
def test_the_preview_reads_like_the_answer_without_its_markup(tmp_path, markdown, want):
    assert node(tmp_path, f"out(room.previewText({json.dumps(markdown)}))") == want


def test_a_long_preview_is_cut_between_characters_never_inside_one(tmp_path):
    got = node(tmp_path, "out([room.previewText('가'.repeat(300)), room.previewText('😀'.repeat(4), 3), room.previewText('abc', 3)])")
    assert got == ["가" * 280 + "…", "😀😀😀…", "abc"]


def test_what_is_new_to_this_person(tmp_path):
    got = node(tmp_path, """
const now = '2026-12-20T12:00:00Z'
const first = room.seenDoc('', now)
const doc = room.seenDoc(JSON.stringify({ _since: '2026-12-01T00:00:00Z', p1: '2026-12-10T00:00:00Z' }), now)
out({ first, broken: [room.seenDoc('{', now), room.seenDoc('[]', now), room.seenDoc('{"p1":"x"}', now)],
  p1: room.seenAt(doc, 'p1'), p2: room.seenAt(doc, 'p2'),
  unseen: [room.isUnseen('2026-12-10T00:00:01Z', room.seenAt(doc, 'p1')), room.isUnseen('2026-12-10T00:00:00Z', room.seenAt(doc, 'p1')),
    room.isUnseen('2026-11-30T00:00:00Z', room.seenAt(doc, 'p2')), room.isUnseen(null, room.seenAt(doc, 'p1')), room.isUnseen(now, 'never')] })
""")
    assert got["first"] == {"_since": "2026-12-20T12:00:00Z"} and got["broken"] == [got["first"]] * 3
    assert got["p1"] == "2026-12-10T00:00:00Z" and got["p2"] == "2026-12-01T00:00:00Z"      # 한 번도 안 연 방은 처음 켠 때부터 센다
    assert got["unseen"] == [True, False, False, False, False]


def test_the_first_room_is_the_last_one_seen_or_the_one_with_the_latest_work(tmp_path):
    got = node(tmp_path, """
const rows = [{ project_id: 'a', last_activity_at: '2026-12-01T00:00:00Z' }, { project_id: 'b' }, { project_id: 'c', last_activity_at: '2026-12-05T00:00:00Z' }]
const activity = { b: { lastActivityAt: '2026-12-09T00:00:00Z' } }
out([room.firstRoom(rows, { last: 'a', activity }), room.firstRoom(rows, { last: 'gone', activity }), room.firstRoom(rows), room.firstRoom([{ project_id: 'x' }, { project_id: 'y' }]), room.firstRoom([])])
""")
    assert got == ["a", "b", "c", "x", None]


def test_a_row_ends_with_how_many_wait_before_what_runs(tmp_path):
    got = node(tmp_path, "out([room.roomEnd({ waiting: 2, working: 1 }), room.roomEnd({ waiting: 0, working: 3 }), room.roomEnd({ waiting: 0, working: 0 }), room.roomEnd(null)])")
    assert got == [{"waiting": 2, "label": "2 waiting for you"}, {"waiting": 0, "label": "3 working"}, None, None]


def test_the_same_agent_always_gets_the_same_face(tmp_path):
    got = node(tmp_path, """
const codex = { id: 'codex', name: 'Codex' }
const faceOf = room.facesOf([codex])
const row = (id, base, teamId) => ({ agent: { id, base, teamId } })
out({ same: faceOf(row('codex')) === faceOf(row('codex')), known: faceOf(row('codex')).agent.name, other: faceOf(row('acct-7', 'claudeAgent')), bare: room.facesOf()(row('x')),
      team: faceOf(row('team--shop', 'claudeAgent', 'shop')), deleted: faceOf(row('team--gone', 'claudeAgent')) })
""")
    # 저장한 팀은 리더의 로고가 아니라 팀의 얼굴이다
    assert got == {"same": True, "known": "Codex", "other": {"agentRef": "claudeAgent"}, "bare": {"agentRef": "x"}, "team": {"team": "shop"}, "deleted": {"team": "gone"}}


def test_agents_and_teams_of_another_computer_are_drawn_from_its_own_list(tmp_path):
    """같은 id 의 이 PC 의 팀이나 에이전트로 그리지 않는다(D888). 팀은 이름으로 찾고, 이름이 겹치면 어느 쪽인지 말하지 않는다."""
    got = node(tmp_path, """
const lead = { id: 'app_lead', name: 'App Lead', harness_id: 'codex', picture: { icon: 'pen', color: 'blue' } }
const photo = (image) => ({ image })
const { agents, pictures, teams } = hub.hubFaces({
  agents: [lead, { id: 'ok', name: 'Photo', picture: photo('data:image/png;base64,AAAA') }, { id: 'web', name: 'Web', picture: photo('https://tracker.example/a.png') }, { id: 'del', name: 'Del', picture: null }],
  teams: [{ name: 'Nabla App', members: [{ agent: 'app_lead' }, { name: 'Claude Code', harness_id: 'claude-code' }] }, { name: 'Twins', members: [{ agent: 'app_lead' }] }, { name: 'Twins', members: [] }, { name: 'Broken' }] })
const faceOf = room.facesOf([...agents.values()], null, teams)
const row = (id, name, over = {}) => ({ agent: { id, name, base: 'claudeAgent', ...over } })
out({ pictures: [...pictures.keys()], agent: faceOf(row('app_lead', 'App Lead')).agent.name, lead: faceOf({ ...row('team--app', 'Nabla App', { teamId: 'app' }), lead: { id: 'app_lead', name: 'App Lead' } }).agent.name,
      team: faceOf(row('team--app', 'Nabla App', { teamId: 'app' })).members.map((m) => m.name), twins: faceOf(row('team--twins', 'Twins', { teamId: 'twins' })), broken: teams.get('Broken'),
      stranger: faceOf(row('acct-7', 'Somebody')), two: [faceOf(row('team--a', 'Nabla App', { teamId: 'a' })).members.length, faceOf(row('team--a', 'Gone', { teamId: 'a' })).members.length] })
""")
    assert got == {"pictures": ["app_lead", "ok", "del"], "agent": "App Lead", "lead": "App Lead", "team": ["App Lead", "Claude Code"], "twins": {"members": []}, "broken": [],
                   "stranger": {"agentRef": "claudeAgent"}, "two": [2, 0]}


def test_a_chat_a_bot_opened_stands_under_the_bots_own_name_and_face(tmp_path):
    """연결 하나를 여러 봇이 나눠 쓴다(D593) - 봇이 말한 이름과 그림이 먼저이고, 그림이 없으면 남의 그림을 빌리지 않는다. 사람이 연 옛 대화에는 봇이 없다."""
    got = node(tmp_path, """
const url = 'data:image/png;base64,AAAA'
const operator = (caller) => ({ kind: 'connection', id: 'grok-1', name: 'Grok Bot', service: 'grok', ...(caller ? { caller } : {}) })
const chats = [
  { id: 'pm', title: 'Weekly plan', agent: 'codex', updatedAt: '2026-12-20T09:00:00Z', operator: operator({ id: 'pm', name: 'Nablanous PM', avatar: 'sha-1', avatar_url: url }), agent_service: 'grok-bot' },
  { id: 'plain', title: 'Folder check', agent: 'codex', updatedAt: '2026-12-20T08:00:00Z', operator: operator(), agent_service: 'grok-bot' },
  { id: 'mine', title: 'Older chat', agent: 'codex', updatedAt: '2026-12-20T07:00:00Z' },
]
const flow = room.roomFlow({ chats, agentName: () => 'Codex' })
const faceOf = room.facesOf([], { 'sha-1': url })
out({ rows: flow.map((r) => [r.source, r.bot?.name ?? null, r.agent.name]), faces: flow.map((r) => [faceOf(r).bot?.url ?? null, faceOf(r).bot?.service ?? null, faceOf(r).agentRef]),
      same: faceOf(flow[2]) === faceOf(flow[2]), carriesPicture: JSON.stringify(flow).includes('base64') })
""")
    assert got["rows"] == [["legacy", None, "Codex"], ["bot", "Grok Bot", "Codex"], ["bot", "Nablanous PM", "Codex"]]
    assert got["faces"] == [[None, None, "codex"], ["", "grok-bot", "codex"], ["data:image/png;base64,AAAA", "grok-bot", "codex"]]
    assert got["same"] is True and got["carriesPicture"] is False             # 그림은 표에서 찾는다 - 줄은 가볍게 남는다


def test_a_report_stands_where_it_arrived_under_the_personal_agent_that_sent_it(tmp_path):
    got = node(tmp_path, ROWS + """
const reports = [
  { id: 'r1', at: '2026-12-20T09:05:00Z', by: { name: 'Grok Bot', service: 'grok-bot' }, title: 'Daily report', text: 'Tests are green again.' },
  { id: 'r2', at: '2026-12-20T09:20:00Z', by: { name: 'Jason', service: 'grok-bot' }, title: '', text: '  ' }, null, { title: 'no id' } ]
const sources = () => ({ engine: engine(shell('before', '2026-12-20T09:00:00Z'), shell('after', '2026-12-20T09:10:00Z')), reports })
const flow = room.roomFlow(sources())
const faceOf = room.facesOf([{ id: 'grok-bot', name: 'Not this one' }])
const [first, second] = ['r1', 'r2'].map((id) => flow.find((r) => r.id === id))
out({ order: flow.map((r) => r.id).join(' '), first: [first.title, first.agent.name, first.reply.text, first.state], second: [second.title, second.reply],
      faces: [faceOf(first), faceOf(second)], kept: room.roomFlow(sources(), flow) === flow })
""")
    assert got["order"] == "before r1 after r2"
    assert got["first"] == ["Daily report", "Grok Bot", "Tests are green again.", "idle"] and got["second"] == ["Report", None]
    assert got["faces"] == [{"sender": {"agent": {"service": "grok-bot"}, "name": name}} for name in ("Grok Bot", "Jason")]    # 같은 앱의 두 봇은 제 이름으로 선다
    assert got["kept"] is True


SAID = """
const PAT = { id: 'usr_pat', name: 'Pat Owner' }
const ANA = { id: 'usr_ana', name: 'Ana Lee' }
const said = (id, at, author, over = {}) => ({ id, at, author, text: `text ${id}`, ...over })
const ids = (rows) => rows.map((r) => r.id).join(' ')
"""


def test_what_people_say_stands_between_the_sessions_and_unsent_words_stay_at_the_bottom(tmp_path):
    got = node(tmp_path, ROWS + SAID + """
const flow = room.roomFlow({ engine: engine(shell('chat', '2026-12-20T09:05:00Z')), you: 'usr_pat', said: [
  said('s1', '2026-12-20T09:00:00Z', ANA), said('s2', '2026-12-20T09:10:00Z', ANA), said('s3', '2026-12-20T09:10:00Z', PAT, { can_delete: true }),
  said('no', '2026-12-20T07:00:00Z', PAT, { mine: true, failed: "Couldn't send this message" }), said('way', '2026-12-20T07:01:00Z', PAT, { mine: true, sending: true }),
  { id: 'blank', at: '2026-12-20T09:00:00Z', author: ANA, text: '  ' }, null ] })
const row = (id) => flow.find((r) => r.id === id)
out({ order: ids(flow), names: flow.map((r) => r.person?.name ?? null), can: [row('s1').canDelete, row('s3').canDelete, row('no').canDelete], states: [row('no').failed, row('way').sending], actions: row('s1').actions })
""")
    assert got["order"] == "s1 chat s2 s3 no way"                              # 같은 초의 말은 들어온 차례이고, 못 보낸 말은 언제 썼든 입력칸 곁이다
    assert got["names"] == ["Ana Lee", None, "Ana Lee", "You", "You", "You"]
    assert got["can"] == [False, True, True] and got["states"] == ["Couldn't send this message", True] and got["actions"] == []


def test_words_said_in_a_row_share_one_face_until_time_another_person_or_a_session_comes_between(tmp_path):
    got = node(tmp_path, ROWS + SAID + """
const flow = room.roomFlow({ engine: engine(shell('chat', '2026-12-20T09:20:00Z')), you: 'usr_pat', said: [
  said('a1', '2026-12-20T09:00:00Z', ANA), said('a2', '2026-12-20T09:04:59Z', ANA), said('a3', '2026-12-20T09:10:00Z', ANA), said('p1', '2026-12-20T09:10:30Z', PAT), said('a4', '2026-12-20T09:19:00Z', ANA),
  said('a5', '2026-12-20T09:21:00Z', ANA), said('a6', '2026-12-20T09:22:00Z', ANA) ] })
const items = (news) => room.withDays(room.flowSlots(flow), Date.parse('2026-12-20T12:00:00Z'), news)
const conts = (list) => list.filter((i) => i.cont).map((i) => i.row.id).join(' ')
out({ plain: conts(items()), cut: conts(items({ since: '2026-12-20T09:21:30Z', until: '2026-12-20T10:00:00Z' })) })
""")
    assert got == {"plain": "a2 a6", "cut": "a2"}                               # `New` 줄을 넘어 이어지지 않는다


def test_my_own_words_are_never_new_and_unsent_ones_never_open_an_earlier_day(tmp_path):
    got = node(tmp_path, ROWS + SAID + """
const at = (rows, news) => room.withDays(room.flowSlots(room.roomFlow({ engine: engine(shell('chat', '2026-12-20T08:00:00Z')), you: 'usr_pat', said: rows })), Date.parse('2026-12-20T12:00:00Z'), news)
  .map((i) => (i.type === 'message' ? i.row.id : `${i.type}:${i.label}`)).join(' ')
const news = { since: '2026-12-20T09:00:00Z', until: '2026-12-20T11:00:00Z' }
out([at([said('mine', '2026-12-20T09:30:00Z', PAT), said('hers', '2026-12-20T09:40:00Z', ANA)], news), at([said('mine', '2026-12-20T09:30:00Z', PAT)], news),
  at([said('kept', '2026-12-18T09:30:00Z', PAT, { mine: true, failed: 'x' })])])
""")
    assert got == ["day:Today chat mine new:New hers", "day:Today chat mine", "day:Today chat kept"]


def test_deleted_words_leave_a_held_flow_at_once_while_a_session_keeps_its_place(tmp_path):
    got = node(tmp_path, ROWS + SAID + """
const flow = (rows, words) => room.roomFlow({ engine: engine(...rows), you: 'usr_pat', said: words })
const held = room.flowSlots(flow([shell('chat', '2026-12-20T08:00:00Z')], [said('s1', '2026-12-20T09:00:00Z', ANA), said('s2', '2026-12-20T09:01:00Z', ANA)]))
out(room.flowSlots(flow([], [said('s2', '2026-12-20T09:01:00Z', ANA)]), held).map((s) => [s.row.id, s.gone]))
""")
    assert got == [["chat", True], ["s2", False]]


@pytest.mark.parametrize("text, links", [
    ("See https://a.example/x?q=1#top, then (http://b.example/y).", ["https://a.example/x?q=1#top", "http://b.example/y"]),
    ("https://en.wikipedia.org/wiki/Set_(mathematics)", ["https://en.wikipedia.org/wiki/Set_(mathematics)"]),
    ("문서는 https://a.example/가이드。 그다음", ["https://a.example/가이드"]),
    ("javascript:alert(1) file:///c:/x www.example.com https:// http://.", []),
    ('<https://a.example/x> "https://b.example"', ["https://a.example/x", "https://b.example"]),
])
def test_only_web_addresses_become_links_and_the_words_around_them_stay(tmp_path, text, links):
    parts = node(tmp_path, f"out(room.linkParts({json.dumps(text)}))")
    assert "".join(p["text"] for p in parts) == text
    assert [p["url"] for p in parts if p["url"]] == links


def test_the_speaker_and_face_follow_the_lead_without_repeating_names(tmp_path):
    got = node(tmp_path, ROWS + """
const lead = { id: 'app_lead', name: 'Nabla App Lead' }
const team = { teamId: 'app', agentName: 'Nabla App', agentId: 'team--app', driver: 'codex' }
const face = room.facesOf([lead])
const show = (title, over) => {
  const row = lib.engineSession(shell('a', null, { title, ...over }))
  return [room.speakerOf(row), face(row)]
}
out([show('  NABLA app  ', { ...team, lead }), show('Nabla App Lead', { ...team, lead }),
     show('Update the app', { ...team, lead: { id: 'claude', name: 'Claude Code' } }),
     show('Nabla App', { ...team, lead: { name: 'Broken' } }), show(' CLAUDE ', { driver: 'claude' })])
""")
    lead = [{"name": "Nabla App Lead", "team": "", "title": ""}, {"agent": {"id": "app_lead", "name": "Nabla App Lead"}}]
    assert got == [lead, lead, [{"name": "Claude Code", "team": "Nabla App", "title": "Update the app"}, {"agentRef": "claude"}],
                   [{"name": "Nabla App", "team": "", "title": ""}, {"team": "app"}],
                   [{"name": "Claude", "team": "", "title": ""}, {"agentRef": "claude"}]]


def test_a_shared_session_row_says_what_runs_what_failed_and_the_last_answer(tmp_path):
    got = node(tmp_path, """
const row = (over) => { const s = lib.sharedSession({ id: 's1', status: 'idle', owner: { id: 'u', name: 'Ana Lee' }, agent: { id: 'codex', name: 'Codex' }, ...over }); return [s.state, s.reply && s.reply.text] }
out([row({ reply: { text: ' Done. ', at: null, status: null } }), row({ reply: { text: 'No quota', status: 'failed' } }), row({ status: 'queued', reply: { text: 'Old answer' } }), row({ status: 'running' }), row({ reply: { text: 'x', status: 'stopped' } }), row({})])
""")
    assert got == [["idle", "Done."], ["failed", "No quota"], ["working", "Old answer"], ["working", None], ["idle", "x"], ["idle", None]]


def test_agent_project_notices_use_the_creation_time_and_disappear_on_undo(tmp_path):
    got = node(tmp_path, ROWS + """
const project = { id: 'below', parent_id: 'folder', created_by: { agent_name: 'App Lead' }, created_at: '2026-12-19T09:00:00Z' }
const sources = { roomId: 'folder', engine: engine(shell('new', '2026-12-20T09:00:00Z'), shell('old', '2026-12-18T09:00:00Z')) }
const flow = room.roomFlow({ ...sources, projects: [project, { ...project, id: 'other', parent_id: 'away' }, { ...project, id: 'human', created_by: {} }] })
const removed = room.flowSlots(room.roomFlow(sources), room.flowSlots(flow))
out([flow.map((r) => r.id), removed.map((slot) => slot.key)])
""")
    assert got == [["old", "below", "new"], ["chat:old", "chat:new"]]
