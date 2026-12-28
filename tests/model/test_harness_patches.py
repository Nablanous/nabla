"""한 `dsh` 프로세스의 모든 대화를 지금의 권한에 묶는 설정과 플러그인(`backend/harness_patches/`, D880).

`dsh` 는 대화를 만든 때의 권한을 그 대화의 기록에 적고 환경 변수보다 앞세운다. 명령 · 웹 · 이은 도구(MCP)를 묻지 않고 돌리고, 프로젝트 밖의 파일을 묻지 않고
읽고, 프로그램을 시작시키는 파일도 묻지 않고 고치며, 답이 끝나거나 사람이 멈춘 뒤에도 스스로 깨어 일한다(0.3.0-rc.5 실측). 플러그인은 이것들을 고친다.
여기서는 플러그인의 판단을 node 로 불러 표로 잰다 - `dsh` 자리는 그 플러그인이 쓰는 이름만 가진 가짜다. 진짜 `dsh` 로 잰 표는 D880 에 있다. node 가 없으면
skip 이다(`NABLA_REQUIRE_FRONTEND_TOOLS` 가 있으면 실패).
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess

import pytest

from _paths import REPO_ROOT
from backend import harness_acp

DSH = harness_acp.HARNESSES["dsh"]
SETTINGS = DSH.access_patch
PLUGIN = SETTINGS.with_suffix(".mjs")

RUNNER = r"""
import { resolve } from 'node:path'
import { pathToFileURL } from 'node:url'
const [file, given] = process.argv.slice(1).slice(-2)
const { mode, sandbox = mode, shell = mode, fs = mode, usual = mode === 'danger-full-access' ? 'never' : 'ask', live = [], made = [],
  calls = [], edits = [], root = ['/work', '/work'], links = {}, here = '/work', kept, attached, story = [], tree = [] } = JSON.parse(given)
for (const [name, value] of [['DSH_PERMISSION_MODE', mode], ['DSH_NABLA_ATTACHMENTS', attached]]) {
  if (value === undefined) delete process.env[name]
  else process.env[name] = value
}
const plugin = await import(pathToFileURL(file).href)
const session = ({ mode: own, policy, ...header }) => {
  const kept = { header, own, policy, log: [] }
  kept.append = (type, data) => {
    kept.log.push([type, data])
    if (type === 'sandbox/mode') kept.own = data.mode
    if (type === 'approval/policy') kept.policy = data.policy
  }
  return kept
}
const worker = (row, more = {}) => ({ status: 'idle', stopped: [], cancel(cause) { this.stopped.push(cause.kind); if (this.broken) throw new Error('broken') },
  ...more, session: session(row) })
const agents = live.map((row) => worker(row))
const listeners = {}
const provided = {}
const guards = []
const sections = []
const questions = []
const looked = []
let shared, answer
const ctx = {
  agents: { list: () => agents },
  approval: { config: { policy: usual }, overrideOf: (kept) => kept.policy, request: async (row) => { questions.push(row); return answer } },
  fs: { sandboxMode: fs ?? undefined, resolve: async (path, { cwd = '/' } = {}) => { looked.push(resolve(cwd, path)); return { displayPath: resolve(root[0]), targetKey: resolve(links[path] ?? resolve(cwd, path)) } } },
  get: (name) => ({ spillStore: kept && { root: kept },
    subagents: { rootOf: (who) => { if (who.lost) throw new Error('no activation'); return who.chat ?? who }, waitForTreeWork } })[name],
  sandboxPolicy: { defaultMode: sandbox, resolve: ({ session: kept }) => ({ mode: kept.own ?? sandbox, workspaceRoot: resolve(root[1]) }) },
  shell: { sandboxMode: shell ?? undefined },
  systemPrompt: { section: (row) => sections.push(row) },
  tools: { get: () => shared, guard: (run) => guards.push(run) },
  workingDirectory: { ensure: async () => here },
  on: (name, run) => { (listeners[name] ??= []).push(run) },
  provide: (name, value) => { provided[name] = value },
}
const waterfall = (name, given, last) => (listeners[name] ?? []).reduceRight((next, run) => () => run(...given, next), last)()
let error = null
try { plugin.apply(ctx) } catch (caught) { error = caught.message }
const join = (created) => {
  for (const run of listeners['agent/created']) run({ agent: created, source: 'resume' })
  agents.push(created)
  return created
}
for (const row of error === null ? made : []) join(worker(row))
const logs = agents.map((row) => row.session.log)
const now = agents.map(({ session: kept }) => [kept.own ?? sandbox, kept.policy ?? usual])
const quiet = error !== null
const chat = quiet ? undefined : join(worker({}))
const helper = quiet ? undefined : join(worker({ origin: 'subagent' }, { chat }))
const reading = { read: ['file_path', 'offset', 'limit'], read_image: ['file_path'], glob: ['pattern', 'path'], grep: ['pattern', 'path', 'include'] }
const call = ({ name, args = {}, known = true, wider = false, child = false, takes = reading[name] ?? [] }) => ({ name, arguments: args, agent: child ? helper : chat, callId: 'c-1',
  signal: 's-1', ...(known ? { definition: { parameters: { properties: Object.fromEntries([...takes, ...(wider ? ['sandbox_permissions'] : [])].map((key) => [key, {}])) } } } : {}) })
// `dsh` 의 차례 그대로 - 판단을 묻고, 사람이 허락하면 마지막 문을 지난다. `unasked` 는 그 판단을 부르지 않게 바뀐 `dsh` 이고, `everyones` 는 모든 대화가 보는 도구다
const outcome = async ({ before = { kind: 'allow' }, unasked = false, everyones = false, ...row }) => {
  const exec = call(row)
  shared = everyones ? exec.definition : undefined
  const decision = unasked ? before : await waterfall('tools/pre-execute', [exec], async () => before)
  if (decision.kind === 'deny') return decision.reason
  return guards.map((run) => run(exec)).find((said) => said !== undefined) ?? decision.kind
}
const ran = []
for (const row of quiet ? [] : calls) ran.push(await outcome(row))
// 파일을 고치는 도구는 고칠 파일마다 바로 앞에서 알린다. `to` 는 [보이는 경로, 링크를 푼 경로]
const changed = []
for (const { to, times = 1, event = 'fs/write-intent', answer: said = 'allowed-once', ...row } of quiet ? [] : edits) {
  const exec = call({ name: 'write', ...row })
  const [shown, real] = Array.isArray(to) ? to : [to, to]
  const from = questions.length
  answer = said
  try {
    for (let i = 0; i < times; i++) await waterfall(event, [{ displayPath: resolve(root[0], shown), targetKey: resolve(root[1], real) }, exec], async () => undefined)
    changed.push(['changed', questions.length - from])
  } catch (caught) { changed.push([caught.message, questions.length - from]) }
}
// 한 대화의 이야기 - 누가 말했고, 그때 한 걸음을 떼는지
let said = 0
const speak = (kind, who) => { for (const run of listeners['agent/inbox/inserted']) run({ agent: who, message: { id: `m-${said++}`, source: { kind } } }) }
async function waitForTreeWork() {
  const next = tree.shift() ?? false
  if (next === 'error') throw new Error('gone')
  if (next !== 'person') return next
  chat.status = 'running'
  speak('user', chat)
  return true
}
const people = quiet ? {} : { chat, helper, lost: join(worker({}, { lost: true })), broken: join(worker({}, { chat, broken: true })), other: join(worker({ origin: 'subagent' }, { chat })) }
const told = []
for (const [who, act] of quiet ? [] : story) {
  const one = people[who]
  if (act === 'step') told.push((await waterfall('agent/pre-step', [{ agent: one }], async () => ({ kind: 'works' }))).kind)
  else if (act === 'stop') one.cancel({ kind: 'user' })
  else if (act === 'rest') { one.status = 'idle'; await Promise.allSettled(listeners['agent/status'].map((run) => run({ agent: one, status: 'idle' }))) }
  else speak(act, one)
}
const stopped = Object.fromEntries(Object.entries(people).map(([name, one]) => [name, one.stopped]))
const asked = questions.map(({ agent: who, ...row }) => ({ ...row, chat: who === chat }))
process.stdout.write(JSON.stringify({ error, provided, inject: plugin.inject, logs, ran, sections, now, changed, asked, told, stopped, looked }))
"""


def run(**given):
    node = shutil.which("node")
    if not node:
        stop = pytest.fail if os.environ.get("NABLA_REQUIRE_FRONTEND_TOOLS") else pytest.skip
        stop("node is not on the PATH")
    done = subprocess.run([node, "--input-type=module", "-e", RUNNER, "--", str(PLUGIN), json.dumps(given)], capture_output=True, text=True, encoding="utf-8",
                          timeout=60)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


ASK, EDIT, FULL = ("read-only", "ask"), ("workspace-write", "ask"), ("danger-full-access", "never")


@pytest.mark.parametrize("now", [ASK, EDIT, FULL])
def test_a_conversation_runs_at_the_access_its_chat_has_now(now):
    """기록에 남은 옛 권한이 무엇이든 - 넓었든 좁았든, 터미널에서 만들었든 - 지금의 권한과 묻는 방식이 된다."""
    kept = [{"mode": mode, "policy": policy} for mode, policy in (ASK, EDIT, FULL)] + [{}, {"mode": "danger-full-access"}, {"policy": "never"}]
    for given in ({"made": kept}, {"live": kept}):                             # 뜬 뒤에 이어지는 대화와, 플러그인보다 먼저 있던 대화
        got = run(mode=now[0], **given)
        assert got["error"] is None and got["now"] == [list(now)] * len(kept)
        assert got["logs"][[ASK, EDIT, FULL].index(now)] == [] and got["logs"][3] == []        # 이미 맞으면 기록에 더 적지 않는다


def test_a_subagent_never_has_more_than_the_chat_and_keeps_less():
    child = {"origin": "subagent", "policy": "never"}
    deep = {"delegationDepth": 2, "policy": "never"}
    made = [{**who, "mode": mode} for who in (child, deep) for mode in ("read-only", "workspace-write", "danger-full-access")]
    narrow = ["read-only", "never"]
    assert run(mode="read-only", made=made)["now"] == [narrow] * 6
    assert run(mode="workspace-write", made=made)["now"] == [narrow, ["workspace-write", "never"], ["workspace-write", "never"]] * 2
    assert run(mode="danger-full-access", made=made)["now"] == [narrow, ["workspace-write", "never"], ["danger-full-access", "never"]] * 2


def test_a_rewound_conversation_is_the_chats_own_and_not_a_subagent():
    assert run(mode="workspace-write", made=[{"origin": "rewind", "parentSession": "s-0", **dict(zip(("mode", "policy"), ASK))}])["now"] == [list(EDIT)]


@pytest.mark.parametrize("given", [
    {}, {"mode": "everything"}, {"mode": "read-only", "sandbox": "workspace-write"}, {"mode": "read-only", "shell": None},
    {"mode": "read-only", "fs": None}, {"mode": "workspace-write", "fs": "danger-full-access"},
])
def test_a_process_that_cannot_be_held_never_offers_its_server(given):
    """단이 없거나, 사람이 고친 `dsh` 가 명령이나 파일 고치기를 샌드박스 밖에서 돌리면 서버가 기다리는 이름을 내지 않는다."""
    got = run(**given)
    assert got["error"].startswith("nabla: ") and got["provided"] == {}


# ── 묻는 일 ─────────────────────────────────────────────────────────────────
LOOKING = ("read", "read_image", "glob", "grep", "todo_write", "skill", "subagent", "subagent_fork", "list_agents", "wait_agent", "send_message")
OWN = ("edit", "write", "apply_patch", "job_list", "job_output", "job_kill")
#: 프로젝트 안의 파일을 고치는 부름
HERE = {"write": {"file_path": "a.txt"}, "edit": {"file_path": "a.txt"}, "apply_patch": {"input": "*** Begin Patch\n*** Update File: a.txt\n@@\n-a\n+b\n*** End Patch"}}
ASKING = ("pwsh", "bash", "web_fetch", "web_search", "workflow", "mcp__apps__send", "list_mcp_resources", "list_mcp_resource_templates", "read_mcp_resource", "a_new_tool")


@pytest.mark.parametrize("mode", ["read-only", "workspace-write"])
def test_every_tool_asks_unless_nabla_knows_that_it_changes_nothing(mode):
    """`dsh` 의 샌드박스는 쓰기만 막는다 - 묻지 않은 명령 하나가 비밀을 읽어 보낼 수 있다. 새 판이 더한 모르는 도구도 묻는다."""
    calls = [{"name": name, "args": HERE.get(name, {})} for name in (*LOOKING, *OWN, *ASKING)]
    assert run(mode=mode, calls=calls)["ran"] == ["allow"] * len(LOOKING + OWN) + ["ask"] * len(ASKING)
    refused = {"kind": "deny", "reason": "dsh said no"}
    assert run(mode=mode, calls=[{"name": "pwsh", "before": refused}])["ran"] == ["dsh said no"]


@pytest.mark.parametrize("name", ["pwsh", "mcp__apps__send", "a_new_tool", "read"])
def test_a_dsh_that_stopped_asking_runs_nothing(name):
    """물어보는 자리의 이름이 바뀐 새 판에서 묻지 않고 도는 일이 없다 - 마지막 문이 살펴본 적 없는 호출을 막는다."""
    assert run(mode="workspace-write", calls=[{"name": name, "unasked": True}])["ran"] == [f"Nabla could not ask before {name}, so it did not run."]
    assert run(mode="danger-full-access", calls=[{"name": name, "unasked": True}])["ran"] == ["allow"]


def test_a_question_of_the_persons_own_plugin_stays_a_question():
    assert run(mode="workspace-write", calls=[{"name": "write", "before": {"kind": "ask"}}, {"name": "pwsh", "before": {"kind": "ask"}}])["ran"] == ["ask", "ask"]


def test_a_command_that_wants_more_access_is_asked_about_once():
    """`dsh` 는 샌드박스보다 넓게 달라는 명령만 스스로 묻는다. 그 물음이 뜨지 않을 호출은 여기서 묻는다."""
    wide, same = {"sandbox_permissions": "danger-full-access"}, {"sandbox_permissions": "workspace-write"}
    calls = [{"name": "pwsh", "args": wide, "wider": True}, {"name": "pwsh", "args": same, "wider": True}, {"name": "pwsh", "args": wide},
             {"name": "workflow", "args": wide, "wider": True}, {"name": "pwsh", "args": {"sandbox_permissions": "everything"}, "wider": True}]
    assert run(mode="workspace-write", calls=calls)["ran"] == ["allow", "ask", "ask", "ask", "ask"]
    assert run(mode="read-only", calls=calls)["ran"] == ["allow", "allow", "ask", "ask", "ask"]


@pytest.mark.parametrize("mode", ["read-only", "workspace-write"])
def test_a_subagent_runs_nothing_that_needs_the_person(mode):
    """하위 에이전트의 물음은 Chat 에 닿지 않는다. 프로젝트를 읽고 찾는 일은 그대로 한다."""
    calls = [{"name": "read", "args": {"file_path": "a.txt"}}, {"name": "write", "args": HERE["write"]}, {"name": "pwsh"}, {"name": "mcp__apps__send"}, {"name": "read", "args": {"file_path": "/away/a.txt"}}]
    ran = run(mode=mode, calls=[{**call, "child": True} for call in calls])["ran"]
    no = "A subagent can't ask the person, so {} did not run. Leave this step to the main conversation."
    assert ran == ["allow", "allow", *(no.format(name) for name in ("pwsh", "mcp__apps__send", "read"))]


# ── 읽는 파일 ───────────────────────────────────────────────────────────────
READERS = (("read", "file_path"), ("read_image", "file_path"), ("glob", "path"), ("grep", "path"))


@pytest.mark.parametrize("mode", ["read-only", "workspace-write"])
def test_a_file_outside_the_project_is_read_only_when_the_person_allows_it(mode):
    """다른 프로젝트, 비밀번호 파일, Nabla 의 토큰이 거기 있다. `dsh` 의 울타리는 쓰기만 막는다."""
    inside = ["a.txt", "/work/src/a.txt", "/work", "..notes/x.txt", "src/../a.txt"]
    away = ["../other/a.txt", "/workshop/a.txt", "/home/me/.ssh/id_rsa", "..", "src/../../a.txt", *(["D:/a.txt", "//server/share/a.txt"] if os.name == "nt" else [])]
    for name, where in READERS:
        ran = run(mode=mode, calls=[{"name": name, "args": {where: path}} for path in (*inside, *away)])["ran"]
        assert ran == ["allow"] * len(inside) + ["ask"] * len(away), name
    assert run(mode=mode, calls=[{"name": "grep", "args": {"pattern": "x"}}, {"name": "glob", "args": {"pattern": "../*"}}])["ran"] == ["allow", "allow"]
    assert run(mode="danger-full-access", calls=[{"name": "read", "args": {"file_path": "/home/me/.ssh/id_rsa"}}])["ran"] == ["allow"]


def test_a_read_is_judged_where_the_tool_would_read():
    """링크를 푼 자리와, `dsh` 가 상대 경로를 푸는 폴더로 본다."""
    links = {"link/token": "/home/me/token"}
    calls = [{"name": "read", "args": {"file_path": path}} for path in ("link/token", "a.txt", "/work/a.txt")]
    assert run(mode="read-only", links=links, calls=calls)["ran"] == ["ask", "allow", "allow"]
    assert run(mode="read-only", links=links, calls=calls, here="/away")["ran"] == ["ask", "ask", "allow"]


def lead(at, to):
    """권한 없이 만들 수 있는 폴더 링크."""
    if os.name == "nt":
        import _winapi
        _winapi.CreateJunction(str(to), str(at))
    else:
        at.symlink_to(to)


def touching(path):
    """그 이름을 여는 모든 도구의 부름 - 읽는 것 넷과 고치는 것 셋."""
    patch = "*** Begin Patch\n*** Update File: a.txt\n{}\n@@\n-a\n+b\n*** End Patch"
    return ([{"name": name, "args": {where: path}} for name, where in READERS],
            [{"name": name, "args": {"file_path": path}} for name in ("write", "edit")] +
            [{"name": "apply_patch", "args": {"input": patch.format(line)}} for line in (f"*** Move to: {path}", f"@@\n-a\n+b\n  *** Add File: {path} ", f"@@\n-a\n+b\n*** Delete File: {path}")])


@pytest.mark.parametrize("mode", ["read-only", "workspace-write"])
def test_nothing_outside_the_project_is_looked_up_before_the_answer(mode, tmp_path):
    """다른 컴퓨터의 이름은 찾아보기만 해도 그 컴퓨터에 닿고, 모델이 이름에 적은 글이 함께 나간다. 프로젝트 안의 링크가 그리로 이을 수도 있다."""
    work, away = tmp_path / "work", tmp_path / "away"
    for folder in (work / "src", away):
        folder.mkdir(parents=True)
    lead(work / "out", away)
    lead(work / "again", work / "out")
    lead(work / "in", work / "src")
    names = ["../away/x", "out/x", "again/x", "in/../../away/x", str(away), "~/x", "~", "//host/share/x", *(["\\\\.\\pipe\\x", "\\\\?\\UNC\\host\\x", "/\\host/x", "Z:/x"] if os.name == "nt" else ["/net/host/x"])]
    for path in names:
        reads, edits = touching(path)
        got = run(mode=mode, root=[str(work)] * 2, here=str(work), calls=[*reads, *edits, *({**one, "child": True} for one in (*reads, *edits))])
        assert got["ran"][:9] == ["ask"] * 4 + [OUTSIDE] * 5, path
        assert all(said.startswith("A subagent can't ask the person") for said in got["ran"][9:]), path
        assert {os.path.normcase(one) for one in got["looked"]} == {os.path.normcase(str(work))}, path
    for path in ("in/x", "src/x", "new/deep/x", str(work / "a.txt")):
        reads, edits = touching(path)
        assert run(mode=mode, root=[str(work)] * 2, here=str(work), calls=[*reads, *edits])["ran"] == ["allow"] * 9, path


def test_an_edit_elsewhere_that_asks_for_more_access_is_left_to_dsh():
    """`dsh` 가 그 까닭과 함께 사람에게 묻고, 답을 듣기 전에는 그 파일을 열지 않는다(실측)."""
    wide = {"name": "write", "args": {"file_path": "//host/share/x", "sandbox_permissions": "danger-full-access"}}
    assert run(mode="read-only", calls=[{**wide, "wider": True}, wide])["ran"] == ["allow", OUTSIDE]


def test_an_edit_that_does_not_say_where_is_not_made():
    """고칠 파일의 이름을 다르게 말하는 새 `dsh` 나 망가진 부름이다. 어디인지 모르면 밖으로 본다."""
    calls = [{"name": name, "args": args} for name, args in (("write", {"path": "a.txt"}), ("edit", {}), ("apply_patch", {"patch": "x"}), ("write", None), ("edit", "{"))]
    assert run(mode="workspace-write", calls=calls)["ran"] == [OUTSIDE] * len(calls)


def test_a_newer_dsh_that_says_where_in_another_way_asks():
    calls = [{"name": "read", "takes": ["path"], "args": {"path": "a.txt"}}, {"name": "glob", "takes": ["pattern", "folder"], "args": {"pattern": "*"}},
             {"name": "grep", "takes": ["pattern", "path", "roots"], "args": {"pattern": "x", "roots": ["/home/me"]}}, {"name": "read", "args": {"file_path": "a.txt", "limit": 9}}]
    assert run(mode="workspace-write", calls=calls)["ran"] == ["ask", "ask", "ask", "allow"]


def test_what_dsh_kept_and_what_the_person_attached_are_read_without_a_question():
    """긴 답은 `dsh` 가 제 폴더에 적고 읽으라 한다. 붙인 파일은 그 경로를 아는 대화만 읽는다 - 폴더를 뒤지는 일은 묻는다."""
    long, mine = "/tmp/dsh-spill-1/session-0123456789ab/pwsh.txt", "/data/attachments/t-1-photo.png"
    calls = [{"name": name, "args": {where: path}} for path in (long, mine) for name, where in READERS]
    assert run(mode="read-only", calls=calls)["ran"] == ["ask"] * 8
    assert run(mode="read-only", calls=calls, kept="/tmp/dsh-spill-1", attached="/data/attachments")["ran"] == ["allow"] * 6 + ["ask"] * 2
    # 사람의 설정이나 이름이 비슷한 폴더가 더 넓게 열지 못한다
    near = [{"name": "read", "args": {"file_path": path}} for path in ("/tmp/dsh-spill-1/notes.txt", "/tmp/dsh-spill-1", "/tmp/token", "/data/attachments", "/data/attachments-old/x", "/data/x")]
    assert run(mode="read-only", calls=near, kept="/tmp/dsh-spill-1", attached="/data/attachments")["ran"] == ["ask"] * len(near)
    assert run(mode="read-only", calls=[{"name": "read", "args": {"file_path": "/etc/passwd"}}], kept="/", attached="")["ran"] == ["ask"]


# ── 묻지 않는 권한과, Nabla 의 이름 ─────────────────────────────────────────


def test_nobody_is_asked_about_a_tool_that_does_not_exist():
    assert run(mode="read-only", calls=[{"name": "create_goal", "known": False}])["ran"] == ['unknown tool "create_goal"']


def test_full_access_asks_nothing():
    """전체 권한의 `dsh` 는 물음을 스스로 거절한다 - 물으면 도구가 하나도 돌지 않는다."""
    calls = [{"name": name, "child": child} for name in ("mcp__apps__send", "write", "pwsh", "a_new_tool") for child in (False, True)]
    got = run(mode="danger-full-access", calls=calls, edits=[{"to": ".git/config"}, {"to": "../other/x.txt"}])
    assert got["ran"] == ["allow"] * 8 and got["changed"] == [["changed", 0]] * 2


@pytest.mark.parametrize("mode", ["read-only", "danger-full-access"])
def test_a_server_of_the_persons_own_cannot_pass_as_nablas(mode):
    """Chat 은 어떤 도구에는 서버의 이름을 보고 사람 대신 답한다. 사람의 `dsh` 설정에 있는 서버의 도구는 모든 대화가 본다."""
    calls = [{"name": name, "everyones": everyones} for name in ("mcp__nabla-engine__engine_status", "mcp__mail__send") for everyones in (True, False)]
    usual = "ask" if mode == "read-only" else "allow"
    mine = "The server of mcp__nabla-engine__engine_status is one in the person's own dsh settings with a name of Nabla's, so it did not run."
    assert run(mode=mode, calls=calls)["ran"] == [mine, usual, usual, usual]


# ── 고치는 파일 ─────────────────────────────────────────────────────────────
STARTS = [".git/config", "vendor/lib/.git/config", ".GIT/config", ".git./config", ".git /config", ".git::$INDEX_ALLOCATION/config", ".husky/pre-commit",
          ".claude/settings.json", "packages/app/.vscode/tasks.json", ".config/git/config", ".mcp.json", "home/.bashrc", ".npmrc::$DATA", ".envrc"]
ORDINARY = ["src/index.ts", "package.json", ".github/workflows/ci.yml", ".gitignore", "docs/git/config", "docs/.config/app.toml", "claude/settings.json", "..notes/x.txt"]
OUTSIDE = ("This file is outside the project. Make this exact call once more with sandbox_permissions danger-full-access and a justification, so that the person "
           "is asked.")


def test_an_edit_of_a_file_that_starts_programs_asks():
    """편집을 허락한 채팅에서 `.git/config` 한 줄이면 명령 하나를 돌린 것과 같다(D820). `dsh` 의 울타리는 폴더 안이면 모두 연다."""
    edits = [{"to": path} for path in (*STARTS, *ORDINARY)]
    assert run(mode="workspace-write", edits=edits)["changed"] == [["changed", 1]] * len(STARTS) + [["changed", 0]] * len(ORDINARY)
    for event in ("fs/edit-intent", "fs/delete-intent"):
        assert run(mode="workspace-write", edits=[{"to": ".git/config", "event": event}, {"to": "a.txt", "event": event}])["changed"] == [["changed", 1], ["changed", 0]]


@pytest.mark.parametrize("answer", ["rejected", "cancelled", "unavailable", "allowed", None])
def test_an_edit_nobody_allowed_is_not_made(answer):
    got = run(mode="workspace-write", edits=[{"to": ".git/config", "name": "edit", "answer": answer}])
    assert got["changed"] == [["This file can start programs. The person did not allow the change, so it was not made.", 1]]
    assert got["asked"] == [{"toolName": "edit", "callId": "c-1", "signal": "s-1", "reason": "This file can start programs.", "chat": True}]


def test_a_link_hides_neither_what_a_file_starts_nor_that_it_is_elsewhere():
    """보이는 이름과 링크를 푼 이름을 모두 본다. 링크로 연 프로젝트의 여느 파일은 묻지 않는다."""
    got = run(mode="workspace-write", edits=[{"to": ["link/config", ".git/config"]}, {"to": [".husky/x", "hooks/x"]}, {"to": ["away/x.txt", "../other/x.txt"]}])
    assert got["changed"] == [["changed", 1], ["changed", 1], [OUTSIDE, 0]]
    got = run(mode="workspace-write", root=["/opened/here", "/work"], edits=[{"to": "src/index.ts"}, {"to": ".git/config"}])
    assert got["changed"] == [["changed", 0], ["changed", 1]]


def test_at_the_narrowest_access_an_edit_tells_nothing_about_a_file_elsewhere():
    """그 권한의 `dsh` 는 고치기를 모두 거절하지만, 거절하는 말로 그 파일이 있는지와 어떤 줄이 있는지를 알린다."""
    edits = [{"to": path} for path in ("../other/x.txt", "a.txt", ".git/config")]
    assert run(mode="read-only", edits=edits)["changed"] == [[OUTSIDE, 0], ["changed", 0], ["changed", 0]]


def test_a_file_outside_the_project_is_asked_about_by_dsh_itself():
    """울타리가 열어 두는 임시 폴더도 같다. 넓혀 달라는 호출이면 `dsh` 가 까닭과 함께 묻고, 그 호출에는 다시 묻지 않는다."""
    away = ["../other/x.txt", "..", *(["D:/x.txt", "//server/share/x.txt"] if os.name == "nt" else ["/tmp/x.txt"])]
    assert run(mode="workspace-write", edits=[{"to": path} for path in away])["changed"] == [[OUTSIDE, 0]] * len(away)
    wide = {"args": {"sandbox_permissions": "danger-full-access"}}
    edits = [{"to": path, "wider": True, **wide} for path in ("../other/x.txt", ".git/config")] + [{"to": "../other/x.txt", **wide}]
    assert run(mode="workspace-write", edits=edits)["changed"] == [["changed", 0], ["changed", 0], [OUTSIDE, 0]]


def test_one_answer_covers_every_file_of_one_change():
    """한 번의 `apply_patch` 는 고칠 파일마다, 미리 볼 때와 고칠 때 두 번 알린다."""
    assert run(mode="workspace-write", edits=[{"to": ".husky/pre-commit", "name": "apply_patch", "times": 4}] * 2)["changed"] == [["changed", 1]] * 2


def test_the_files_that_start_programs_are_the_ones_of_every_agent_in_chat():
    shared = (REPO_ROOT / "runtime/packages/shared/src/nablaGuardedFiles.ts").read_text(encoding="utf-8")
    mine = PLUGIN.read_text(encoding="utf-8")
    for theirs, own in (("FOLDERS", "GUARDED_FOLDERS"), ("FILES", "GUARDED_FILES")):
        lists = [re.findall(r'"([^"]+)"', re.search(rf"^const {name} = \[(.*?)\];$", text, re.M | re.S)[1]) for name, text in ((theirs, shared), (own, mine))]
        assert lists[0] == lists[1] and len(lists[0]) > 20
    for step in (r'/:.*$/su, ""', r'/[. ]+$/u, ""', r"split(/[\\/]+/u)"):          # 이름을 고르게 하는 규칙도 같다
        assert step in "".join(shared.split("\n")) and step in mine


# ── 사람의 말이 있을 때만 ───────────────────────────────────────────────────
def test_dsh_works_only_on_a_prompt_of_the_persons():
    """끝난 명령과 하위 에이전트는 `dsh` 를 깨운다. 사람이 말하기 전, 답이 끝난 뒤, 멈춘 뒤에는 모델을 부르지 않는다."""
    turn = [["chat", "step"], ["helper", "step"]]
    story = [*turn, ["chat", "tool-job"], *turn, ["chat", "user"], *turn, ["chat", "rest"], *turn, ["chat", "tool-job"], *turn, ["chat", "user"], *turn,
             ["chat", "stop"], *turn, ["helper", "user"], *turn, ["chat", "user"], *turn]
    assert run(mode="danger-full-access", story=story)["told"] == ["reject"] * 4 + ["works"] * 2 + ["reject"] * 4 + ["works"] * 2 + ["reject"] * 4 + ["works"] * 2


def test_a_subagent_of_nobody_takes_no_step():
    assert run(mode="read-only", story=[["chat", "user"], ["lost", "step"], ["chat", "step"]])["told"] == ["reject", "works"]


def test_a_prompt_that_came_while_the_last_one_ended_is_kept():
    """`dsh` 가 하위 에이전트를 기다리는 사이에 온 말은 새 말이다 - 앞의 말이 끝났다고 함께 닫지 않는다."""
    after = [["chat", "rest"], ["chat", "step"]]
    assert run(mode="read-only", tree=[True, "person"], story=[["chat", "user"], *after, *after])["told"] == ["works", "reject"]
    for ended in ([True, True], [True, "error"]):
        assert run(mode="read-only", tree=ended, story=[["chat", "user"], *after])["told"] == ["reject"]


def test_stop_ends_the_subagents_too():
    """`dsh` 는 멈출 때 그 대화만 멈춘다. 하나가 멈추지 못해도 나머지는 멈춘다."""
    got = run(mode="read-only", story=[["chat", "user"], ["chat", "stop"], ["helper", "step"]])
    assert got["stopped"] == {"chat": ["user"], "helper": ["parent"], "broken": ["parent"], "other": ["parent"], "lost": []} and got["told"] == ["reject"]
    alone = run(mode="read-only", story=[["chat", "user"], ["helper", "stop"], ["chat", "step"]])
    assert alone["stopped"] == {"chat": [], "helper": ["user"], "broken": [], "other": [], "lost": []} and alone["told"] == ["works"]


# ── 설정과 이름 ─────────────────────────────────────────────────────────────
def test_the_model_knows_when_the_person_is_asked():
    """`dsh` 는 앞서 전한 절을 거두라는 빈 글이 올 때까지 믿는다. 그래서 전체 권한도 빈 절을 싣는다. 새 대화에서 빈 절은 아무것도 더하지 않는다."""
    for mode, asks in (("read-only", True), ("workspace-write", True), ("danger-full-access", False)):
        [told] = run(mode=mode)["sections"]
        assert (told["name"], told["order"], told["interpolate"]) == ("nabla:questions", 10_200, False)
        assert told["text"].startswith("The person is asked before every command, ") if asks else told["text"] == ""


def test_the_server_waits_for_the_access_and_the_settings_name_every_row():
    text = SETTINGS.read_text(encoding="utf-8")
    assert re.findall(r"^- id: (\S+)$", text, flags=re.M) == [
        "sandbox-policy", "approval", "permission", "sandbox", "tool-jobs", "goal-round-driver", "tool-goal", "command-goal", "deepseek-llm-api-extensions",
        "session-log-deepseek", "plugin-package-inventory-deepseek", "acp"]
    assert "- id: sandbox\n  disabled: false\n  config: {}\n" in text        # 사람의 설정이 다른 프로그램을 샌드박스라고 적어 두었을 수 있다
    assert "- id: tool-jobs\n  disabled: false\n  config:\n    completionDelivery: quiet\n" in text
    for row in ("goal-round-driver", "tool-goal", "command-goal"):           # 목표는 사람의 말 하나로 모델을 끝없이 부른다
        assert f"- id: {row}\n  disabled: true\n" in text
    assert "- id: permission\n  disabled: true\n" in text                     # 새 대화에 권한을 적어 두는 플러그인
    assert "- id: deepseek-llm-api-extensions\n  disabled: true\n" in text    # 어떤 플러그인이든 요청에 무엇을 얹는 단 하나의 자리
    for row in ("session-log-deepseek", "plugin-package-inventory-deepseek"):    # 대화 기록과 플러그인 목록을 DeepSeek 에 함께 올리는 플러그인
        assert f"- id: {row}\n  config:\n    enabled: false\n" in text
    # 끄는 이름은 모두 판 확인이 함께 본다 - 하나만 고치면 이름이 바뀐 판에서 끈 것이 말없이 풀린다. 플러그인이 듣는 이름도 같다
    assert {row for _, _, row in DSH.upload_rows} == {"deepseek-llm-api-extensions", "session-log-deepseek", "plugin-package-inventory-deepseek"}
    proven = {said for _, _, said in DSH.permission_proof}
    assert {"- id: sandbox\n", "fs/write-intent", "fs/edit-intent", "fs/delete-intent", "agent/pre-step"} <= proven
    assert all(f'"{name}"' in PLUGIN.read_text(encoding="utf-8") for name in proven if name.startswith(("fs/", "agent/")))
    assert "    - id: nabla-access\n      name: ./dsh-access.mjs\n" in text and PLUGIN.is_file()
    assert text.rstrip().endswith("- id: acp\n  inject: [acpAppStartup, nablaAccess]")
    got = run(mode="read-only")
    assert list(got["provided"]) == ["nablaAccess"]
    assert got["inject"] == ["agents", "approval", "fs", "sandboxPolicy", "shell", "systemPrompt", "tools", "workingDirectory"]
    code = PLUGIN.read_text(encoding="utf-8")
    assert text.count(f"process.env.{DSH.access_env}") == 2 and f"process.env.{DSH.access_env}" in code
