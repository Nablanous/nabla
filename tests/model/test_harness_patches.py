"""한 `dsh` 프로세스의 모든 대화를 지금의 권한에 묶는 설정과 플러그인(`backend/harness_patches/`, D880).

`dsh` 는 대화를 만든 때의 권한을 그 대화의 기록에 적고 환경 변수보다 앞세운다. 명령 · 웹 · 이은 도구(MCP)를 묻지 않고 돌리고, 프로젝트 밖의 파일을 묻지 않고
읽고, 프로그램을 시작시키는 파일도 묻지 않고 고치며, 답이 끝나거나 사람이 멈춘 뒤에도 스스로 깨어 일한다(0.3.0-rc.5 실측). 플러그인은 이것들을 고치고, Nabla
에이전트의 지침과 읽기 전용을 함께 건다.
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
from backend import folder_trust, harness_acp

DSH = harness_acp.HARNESSES["dsh"]
SETTINGS = DSH.access_patch
PLUGIN = SETTINGS.with_suffix(".mjs")

RUNNER = r"""
import dns from 'node:dns'
import os from 'node:os'
import { resolve } from 'node:path'
import { pathToFileURL } from 'node:url'
const [file, given] = process.argv.slice(1).slice(-2)
const { mode, agent = 'none', sandbox = mode, shell = mode, fs = mode, usual = mode === 'danger-full-access' ? 'never' : 'ask', live = [], made = [],
  tools = [], calls = [], servers = [], edits = [], root = ['/work', '/work'], links = {}, here = '/work', kept, attached, story = [], tree = [], settings: own, names = {}, connects = [], proxy = {}, networks = [] } = JSON.parse(given)
for (const name of Object.keys(process.env)) if (/_proxy$/i.test(name)) delete process.env[name]
// 어느 PC 에나 있는 네트워크 위에 `networks` 를 더한다
const usually = [['IPv4', '127.0.0.1', '127.0.0.1/8'], ['IPv6', '::1', '::1/128'], ['IPv4', '192.168.0.7', '192.168.0.7/24'], ['IPv6', 'fe80::7', 'fe80::7/64'], ['IPv6', 'fd7a::7', 'fd7a::7/128']]
os.networkInterfaces = () => ({ net: [...usually, ...networks].map(([family, address, cidr]) => ({ family, address, cidr })) })
for (const [name, value] of [['DSH_PERMISSION_MODE', mode], ['DSH_NABLA_ATTACHMENTS', attached], ['NABLA_DSH_AGENT', agent ?? undefined], ...Object.entries(proxy)]) {
  if (value === undefined) delete process.env[name]
  else process.env[name] = value
}
// 이름의 주소는 이 표가 답한다(`names` - 물을 때마다 다음 것, 마지막 것은 남는다). 시험은 이 PC 의 이름 서버를 쓰지 않는다
dns.lookup = (host, options, done) => {
  const [first, ...later] = names[host] ?? []
  if (later.length > 0) names[host] = later
  const found = first?.map((address) => ({ address, family: address.includes(':') ? 6 : 4 }))
  if (!found) done(new Error(`getaddrinfo ENOTFOUND ${host}`))
  else if (options.all) done(null, found)
  else done(null, found[0].address, found[0].family)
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
const hidden = []
const worker = (row, more = {}) => ({ status: 'idle', stopped: [], cancel(cause) { this.stopped.push(cause.kind); if (this.broken) throw new Error('broken') },
  ...more, session: session(row), ctx: { tools: { restrict: ({ deny }) => hidden.push(deny) } } })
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
  tools: { getAll: () => tools.map((name) => ({ name })), get: () => shared, guard: (run) => guards.push(run) },
  workingDirectory: { ensure: async () => here },
  on: (name, run) => { (listeners[name] ??= []).push(run) },
  provide: (name, value) => { provided[name] = value },
}
const waterfall = (name, given, last) => (listeners[name] ?? []).reduceRight((next, run) => () => run(...given, next), last)()
let error = null
try { plugin.apply(ctx, own) } catch (caught) { error = caught.message }
const join = (created) => {
  for (const run of listeners['agent/created']) run({ agent: created, source: 'resume' })
  agents.push(created)
  return created
}
for (const row of error === null ? made : []) join(worker(row))
const logs = agents.map((row) => row.session.log)
const now = agents.map(({ session: kept }) => [kept.own ?? sandbox, kept.policy ?? usual])
const hiddenThen = [...hidden]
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
// 그 뒤의 접속 - node 는 이름의 주소를 다시 묻는다. 묻는 꼴은 둘이다
const connected = []
for (const [host, options] of quiet ? [] : connects) {
  connected.push(await new Promise((told) => {
    const done = (failed, found) => told(failed ? failed.message : found)
    if (options) dns.lookup(host, options, done)
    else dns.lookup(host, done)
  }))
}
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
const settings = servers.map(({ plugin: name = 'mcp-client', ...config }) => waterfall('internal/config', [{ runtime: { name } }], () => config))
const asked = questions.map(({ agent: who, ...row }) => ({ ...row, chat: who === chat }))
process.stdout.write(JSON.stringify({ error, provided, inject: plugin.inject, logs, ran, settings, hidden: hiddenThen, sections, now, changed, asked, told, stopped, looked, connected,
  left: process.env.NABLA_DSH_AGENT ?? null }))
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
          ".claude/settings.json", "packages/app/.vscode/tasks.json", ".config/git/config", ".mcp.json", "home/.bashrc", ".npmrc::$DATA", ".envrc",
          "docs/HEAD", "docs/head.", "fixtures/app.git/config", ".hg/hgrc", ".jj/repo/config.toml", ".zed/settings.json", ".vs/tasks.vs.json",
          ".run/build.run.xml", "web/.helix/languages.toml", ".vim/coc-settings.json", ".nvim.lua", "src/.exrc", "_vimrc",
          # `core.hooksPath` 는 어느 폴더든 가리킨다 - 후크는 이름으로 안다
          "scripts/hooks/pre-commit", "tools/Post-Checkout", "hooks/update", ".githooks/lib.sh", "lefthook.toml", ".config/lefthook-local.json", ".overcommit.yml",
          "app.code-workspace", ".mise.toml", ".config/mise/conf.d/x.toml", "git.bat", "web/NPM.CMD", "gh.exe ", "analysis/.Rprofile",
          "Documents/PowerShell/Microsoft.PowerShell_profile.ps1", ".qwen/settings.json", ".github/hooks/start.json",
          ".github/copilot/settings.local.json", "web/.github/agents/helper.md", "web/tui.jsonc", "web/.github/MCP.json.", ".cline/hooks/TaskStart", ".devin/config.json", ".kilo/plugin/start.ts", "apps/web/kilo.jsonc", ".omp/extensions/start.ts"]
ORDINARY = ["src/index.ts", "package.json", ".github/workflows/ci.yml", ".github/copilot-instructions.md", "src/tui.ts", "src/mcp.json", "github/mcp.json", ".gitignore", "docs/git/config", "docs/config", "docs/overhead.md", "src/head.ts",
            "docs/.config/app.toml", "claude/settings.json", "scripts/run/build.xml", "..notes/x.txt", "docs/pre-commit.md", "src/update.ts", "docs/last-update",
            "src/git.js", "scripts/build.bat", "docs/lefthook.md", "my.workspace", ""]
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


def test_the_settings_of_a_repository_with_any_name_ask(tmp_path):
    """작업 폴더 없는 저장소는 이름이 무엇이든 `HEAD` 옆의 `config` 가 그 설정이다. `config` 라는 이름만으로는 묻지 않는다."""
    (tmp_path / "fixtures" / "repo").mkdir(parents=True)
    (tmp_path / "fixtures" / "repo" / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
    edits = [{"to": f"{folder}/{name}"} for folder in ("fixtures/repo", "fixtures") for name in ("config", "config.worktree", "config.toml")]
    edits.append({"to": ["link/config", "fixtures/repo/config"]})
    assert [asked for _, asked in run(mode="workspace-write", root=[str(tmp_path)] * 2, edits=edits)["changed"]] == [1, 1, 0, 0, 0, 0, 1]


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
    for theirs, own in (("FOLDERS", "GUARDED_FOLDERS"), ("FILES", "GUARDED_FILES"), ("FAMILIES", "GUARDED_FAMILIES")):
        lists = [re.findall(r'"([^"]+)"', re.search(rf"^const {name} = \[$(.*?)^\];$", text, re.M | re.S)[1]) for name, text in ((theirs, shared), (own, mine))]
        assert lists[0] == lists[1] and len(lists[0]) > 20
    for alone in (".code-workspace", ".github/mcp.json"):
        assert len(re.findall(rf'"/?{re.escape(alone)}/?"', shared)) == len(re.findall(rf'"/?{re.escape(alone)}/?"', mine)) == 1
    # 이름을 고르게 하는 규칙도 같다
    rule = [re.search(r"^function openedName\(.*?^\}$", text.replace("name: string): string", "name)"), re.M | re.S)[0] for text in (shared, mine)]
    assert rule[0] == rule[1]
    assert r"split(/[\\/]+/u)" in "".join(shared.split("\n")) and r"split(/[\\/]+/u)" in mine


def test_every_place_the_app_asks_about_is_one_of_them():
    """프로젝트가 스스로 시작하는 것을 찾는 자리(D890)는 에이전트가 묻지 않고 고칠 수 없다. `.env` 만 남는다 - 그것이 바뀌면 다시 묻는다."""
    folders = ("code", "files", "notes", "rules")
    places = sorted({f"{place}/start" if how in folders else place for place, how, _ in folder_trust._ROWS} - {".env"})
    got = run(mode="workspace-write", edits=[{"to": place} for place in places])["changed"]
    assert len(places) > 50 and [place for place, changed in zip(places, got, strict=True) if changed != ["changed", 1]] == []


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


# ── 이은 도구 ───────────────────────────────────────────────────────────────
def test_a_tool_server_gets_time_to_start_and_to_answer():
    """앱 중계의 첫 목록은 100초, 한 번의 호출은 225초까지 걸리고 Nabla 의 도구는 사람을 한 시간까지 기다린다. 사람이 더 길게 적은 값은 그대로 둔다."""
    got = run(mode="read-only", servers=[
        {"serverName": "nabla-apps", "toolCallTimeoutMs": 60_000}, {"serverName": "nabla-engine"},
        {"serverName": "mine", "startupTimeoutMs": 10, "toolCallTimeoutMs": 9_000_000}, {"plugin": "other", "toolCallTimeoutMs": 1}])["settings"]
    assert got == [{"serverName": "nabla-apps", "startupTimeoutMs": 130_000, "toolCallTimeoutMs": 250_000},
                   {"serverName": "nabla-engine", "startupTimeoutMs": 130_000, "toolCallTimeoutMs": 3_900_000},
                   {"serverName": "mine", "startupTimeoutMs": 10, "toolCallTimeoutMs": 9_000_000}, {"toolCallTimeoutMs": 1}]


# ── Nabla 의 에이전트 ───────────────────────────────────────────────────────
def agent_file(tmp_path, doc) -> str:
    path = tmp_path / "agent.json"
    path.write_text(doc if isinstance(doc, str) else json.dumps(doc), encoding="utf-8")
    return str(path)


@pytest.mark.parametrize("text", ["You review contracts. Keep {{names}} as they are.", ""])
def test_an_agents_instructions_go_into_every_request_as_they_are(tmp_path, text):
    """빈 지침도 싣는다 - 앞 턴에 전한 지침을 거두는 것이 빈 글이다."""
    got = run(mode="workspace-write", agent=agent_file(tmp_path, {"instructions": text, "readOnly": False}), made=[{}], tools=["read", "write"],
              calls=[{"name": "write", "args": HERE["write"]}, {"name": "mcp__apps__send"}])
    assert got["sections"][1] == {"name": "nabla:agent", "order": 10_300, "interpolate": False, "text": text}
    assert got["ran"] == ["allow", "ask"] and got["hidden"] == []


def test_a_chat_tells_dsh_when_the_person_is_asked_and_takes_back_what_no_longer_holds(tmp_path):
    """`dsh` 는 앞서 전한 절을 거두라는 빈 글이 올 때까지 믿는다. 그래서 에이전트가 없는 채팅과 전체 권한도 빈 절을 싣는다. 새 대화에서 빈 절은 아무것도 더하지 않는다."""
    reader = agent_file(tmp_path, {"instructions": "Read.", "readOnly": True})
    for given, asks in (({"mode": "read-only"}, True), ({"mode": "workspace-write"}, True), ({"mode": "danger-full-access"}, False), ({"mode": "read-only", "agent": reader}, False)):
        questions, agent = run(**given)["sections"]
        assert (questions["name"], questions["order"], questions["interpolate"]) == ("nabla:questions", 10_200, False)
        assert questions["text"].startswith("The person is asked before every command, ") if asks else questions["text"] == ""
        assert (agent["name"], agent["text"]) == ("nabla:agent", "Read." if "agent" in given else "")


def test_what_dsh_starts_does_not_learn_where_the_agents_file_is(tmp_path):
    for agent in ("none", agent_file(tmp_path, {"instructions": "Read.", "readOnly": False})):
        assert run(mode="read-only", agent=agent)["left"] is None


def test_an_agent_that_may_only_read_gets_no_other_tool(tmp_path):
    reader = agent_file(tmp_path, {"instructions": "Read.", "readOnly": True})
    away = {"file_path": "../other/a.txt"}
    asks, never = ["mcp__apps__send", "web_search", "web_fetch", "read_mcp_resource"], ["write", "edit", "pwsh", "run_code", "new_tool"]
    got = run(mode="read-only", agent=reader, live=[{}], made=[{"origin": "subagent"}], tools=["read", "write", "pwsh", "run_code", "mcp__apps__send", "web_search", "new_tool"],
              calls=[{"name": "read", "args": {"file_path": "a.txt"}}, {"name": "read", "args": away}, *({"name": name} for name in asks),
                     *({"name": name, "args": HERE.get(name, {})} for name in never), {"name": "write", "args": away}])
    assert got["hidden"] == [["write", "pwsh", "new_tool"]] * 2                # 하위 에이전트도 같다. run_code 는 `dsh` 가 숨기지 못하게 해 묻지 않고 막는다
    # 프로젝트 밖과 웹은 이 에이전트도 묻는다. 고치기는 어디든 묻지 않고 막는다
    assert got["ran"] == ["allow", "ask", *["ask"] * len(asks), *(f"This agent may only read, so {name} did not run." for name in (*never, "write"))]
    assert run(mode="workspace-write", agent=reader)["error"].startswith("nabla: This agent may only read")


@pytest.mark.parametrize("doc", ["{", "[]", "null", {"instructions": "x"}, {"readOnly": False}, {"instructions": 1, "readOnly": False}, {"instructions": "x", "readOnly": 1}])
def test_a_process_without_its_agents_instructions_never_offers_its_server(tmp_path, doc):
    got = run(mode="read-only", agent=agent_file(tmp_path, doc))
    assert got["error"] == "nabla: DeepSeek did not get this agent's instructions. Try again." and got["provided"] == {}


@pytest.mark.parametrize("given", [None, "", "C:/nowhere/agent.json"])
def test_a_process_that_was_not_told_its_agent_never_offers_its_server(given):
    assert run(mode="read-only", agent=given)["error"] == "nabla: DeepSeek did not get this agent's instructions. Try again."


# ── 팀의 한 걸음 ────────────────────────────────────────────────────────────
MODES = ("read-only", "workspace-write", "danger-full-access")
SHOWN = ("read", "read_image", "glob", "grep", "todo_write", "skill")
CHILDREN = ("subagent", "subagent_fork", "list_subagent_models", "list_agents", "wait_agent", "send_message", "interrupt_agent")
EDITS = ("write", "edit", "apply_patch")
#: 전체 권한에서만 도는 것 - 명령, 일감, 이은 도구, 새 판이 더한 모르는 도구
ONLY_FULL = ("pwsh", "bash", "job_list", "job_output", "job_kill", "mcp__mail__send", "mcp__nabla-apps__send", "list_mcp_resources", "read_mcp_resource", "run_code", "a_new_tool")
TEAM_TASKS = ("workflow", "team_task_create", "team_task_get", "team_task_list", "team_task_update")


def step(mode, *, web=False, subagents=True, may=(), **given):
    return run(mode=mode, agent="team", usual="never", settings={"step": {"web": web, "subagents": subagents, "tools": list(may)}}, **given)


@pytest.mark.parametrize("mode", MODES)
def test_a_step_of_a_team_uses_what_its_access_names_and_asks_nobody(mode):
    """팀에는 지켜보는 사람이 없다. 읽기만, 편집까지, 모두 - 세 권한이 도구의 이름으로 갈리고, 모르는 도구는 전체 권한에서만 돈다."""
    calls = [{"name": name, "args": HERE.get(name, {}), "child": child} for name in (*SHOWN, *CHILDREN, *EDITS, *ONLY_FULL, *TEAM_TASKS) for child in (False, True)]
    ran = dict(zip(((call["name"], call["child"]) for call in calls), step(mode, calls=calls)["ran"]))
    full = mode == "danger-full-access"
    for (name, child), said in ran.items():
        may = name in SHOWN + CHILDREN or full or (name in EDITS and mode == "workspace-write")
        assert said == ("allow" if may else f"This step may not use it, so {name} did not run."), (name, child)


@pytest.mark.parametrize("mode", MODES)
def test_the_web_and_the_subagents_of_a_step_are_the_launchers_to_give(mode):
    """유료 검색은 언제나 막는다 - DeepSeek 이 찾은 만큼 따로 받아 미리 잡아 둘 값이 없다."""
    calls = [{"name": name} for name in ("web_search", "web_fetch", *CHILDREN, *TEAM_TASKS)]
    no = "This step may not use it, so {} did not run."
    assert step(mode, web=True, subagents=False, calls=calls)["ran"] == [no.format("web_search"), "allow", *(no.format(name) for name in (*CHILDREN, *TEAM_TASKS))]
    assert step(mode, web=False, subagents=True, calls=calls)["ran"][:2] == [no.format("web_search"), no.format("web_fetch")]


NOT_WEB = "This page is on this computer or its network. This step may read pages of the web only."
PUBLIC, INSIDE = "93.184.216.34", "192.168.0.1"


def pages(*urls):
    return [{"name": "web_fetch", "args": {"url": url}} for url in urls]


@pytest.mark.parametrize("mode", ["read-only", "workspace-write"])
def test_a_step_reads_pages_of_the_web_and_none_of_this_computer_or_its_network(mode):
    """`dsh` 는 이 PC 와 그 네트워크의 페이지도 읽는다. 그곳의 서버는 이 PC 에서 온 물음을 믿을 수 있으므로, 주소로 적었든 이름으로 적었든 막는다."""
    here = [f"http://{host}/" for host in (
        "127.0.0.1:8770", "127.1", "2130706433", "0x7f000001", "0.0.0.0", "10.0.0.8", "172.16.3.4", "172.31.255.255", "192.168.0.1", "100.64.0.1", "169.254.169.254", "198.18.0.1", "224.0.0.1",
        "255.255.255.255", "[::1]", "[::]", "[::ffff:127.0.0.1]", "[::ffff:c0a8:1]", "[fe80::1]", "[fc00::1]", "[fd12:3456::1]", "[ff02::1]", "[64:ff9b::7f00:1]", "[2002:7f00:1::]", "[2001:db8::1]",
        "me@127.0.0.1", "localhost", "LOCALHOST.", "router.home", "half.example")]
    away = ["https://example.com/", "http://example.com:8080/a?b=c", f"https://{PUBLIC}/", "http://172.32.0.1/", "https://[2606:2800:220:1:248:1893:25c8:1946]/", "https://six.example/"]
    names = {"localhost": [["127.0.0.1", "::1"]], "localhost.": [["127.0.0.1"]], "router.home": [[INSIDE]], "half.example": [[PUBLIC, INSIDE]], "example.com": [[PUBLIC]],
             "six.example": [["2606:2800:220:1:248:1893:25c8:1946"]]}
    ran = step(mode, web=True, names=names, calls=pages(*here, *away))["ran"]
    assert dict(zip(here, ran)) == dict.fromkeys(here, NOT_WEB) and ran[len(here):] == ["allow"] * len(away)


def test_a_name_that_leads_home_a_moment_later_is_not_connected_to():
    """물을 때와 접속할 때 사이에 이름의 주소를 바꾸면 물음을 지나온다. 그래서 그 이름의 접속은 모두 같은 자로 다시 잰다."""
    names = {"turns.example": [[PUBLIC], [INSIDE]], "stays.example": [[PUBLIC]], "proxy.home": [[INSIDE]]}
    connects = [(host, options) for host in names for options in (None, {}, {"all": True})]
    got = step("read-only", web=True, names=names, calls=pages("https://turns.example/", "https://stays.example/"), connects=connects)
    assert got["ran"] == ["allow", "allow"] and got["connected"][:3] == [NOT_WEB] * 3
    assert got["connected"][3:] == [PUBLIC, PUBLIC, [{"address": PUBLIC, "family": 4}], INSIDE, INSIDE, [{"address": INSIDE, "family": 4}]]      # 페이지로 묻지 않은 이름은 그대로 둔다


def test_a_network_of_this_computer_with_addresses_of_the_internet_is_not_the_web():
    """집의 IPv6 는 모두 인터넷의 주소다. 공유기 뒤의 다른 기기(같은 /48)도, 주소를 바로 받은 서버의 이웃도 이 PC 에서 온 물음을 믿을 수 있다."""
    home, server = ["IPv6", "2606:2800:220:1::5", "2606:2800:220:1::5/64"], ["IPv4", "93.184.216.5", "93.184.216.5/24"]
    calls = pages("https://[2606:2800:220:7::9]/", "https://[2606:2800:221::9]/", f"https://{PUBLIC}/", "https://93.184.217.34/", "https://six.example/")
    names = {"six.example": [["2606:2800:220:1::9"]]}
    assert step("read-only", web=True, calls=calls, names=names, networks=[home])["ran"] == [NOT_WEB, "allow", "allow", "allow", NOT_WEB]
    assert step("read-only", web=True, calls=calls, names=names, networks=[server])["ran"] == ["allow", "allow", NOT_WEB, "allow", "allow"]
    # 폭을 모르는 주소는 IPv6 면 그 /48, IPv4 면 그 하나다
    alone = [["IPv6", "2606:2800:220:1::5", None], ["IPv4", PUBLIC, None]]
    assert step("read-only", web=True, calls=calls, names=names, networks=alone)["ran"] == [NOT_WEB, "allow", NOT_WEB, "allow", NOT_WEB]


@pytest.mark.parametrize("proxy", [{"HTTP_PROXY": "http://proxy.example:3128"}, {"https_proxy": "http://127.0.0.1:8888"}, {"ALL_PROXY": "socks5://10.0.0.1:1080"}])
def test_a_page_that_would_go_through_a_proxy_is_not_read(proxy):
    """이름을 프록시가 찾는다. 여기서 찾은 주소는 그 페이지의 자리가 아닐 수 있다."""
    said = "This computer reaches the web through a proxy, so Nabla can't tell where this page is. This step did not read it."
    calls = pages("https://example.com/", f"https://{PUBLIC}/", "http://127.0.0.1/")
    assert step("read-only", web=True, calls=calls, names={"example.com": [[PUBLIC]]}, proxy=proxy)["ran"] == [said] * 3
    assert step("danger-full-access", web=True, calls=calls, proxy=proxy)["ran"] == ["allow"] * 3
    assert step("read-only", web=True, calls=calls[:1], names={"example.com": [[PUBLIC]]}, proxy=dict.fromkeys(proxy, " "))["ran"] == ["allow"]


def test_a_page_that_cannot_be_judged_is_not_read():
    calls = pages("https://nowhere.example/", "no address", None)
    assert step("read-only", web=True, calls=calls)["ran"] == ["getaddrinfo ENOTFOUND nowhere.example", "allow", "allow"]        # 주소가 아닌 것은 `dsh` 가 스스로 거절한다
    assert step("danger-full-access", web=True, calls=pages("http://127.0.0.1/"))["ran"] == ["allow"]                              # 전체 권한은 명령으로도 그곳에 닿는다


def test_a_step_that_may_not_do_everything_gets_only_the_tools_of_nablas_own_servers():
    may = ["mcp__nabla-memory__memory_search", "mcp__nabla-apps__*"]
    calls = [{"name": name} for name in ("mcp__nabla-memory__memory_search", "mcp__nabla-memory__memory_write", "mcp__nabla-apps__mail_send", "mcp__nabla-apps-mine__x", "mcp__mail__send")]
    for mode in ("read-only", "workspace-write"):
        ran = step(mode, may=may, calls=calls)["ran"]
        assert ran == ["allow", *(said if said == "allow" else f"This step may not use it, so {call['name']} did not run." for call, said in zip(calls[1:], ("no", "allow", "no", "no")))]
    # 모든 대화가 보는 서버는 이 걸음에 붙인 것이 아니다
    assert step("read-only", may=may, calls=[{"name": may[0], "everyones": True}])["ran"] == [f"The server of {may[0]} is one in the person's own dsh settings with a name of Nabla's, so it did not run."]


ELSEWHERE = "This file is outside the folder of this step, and nobody can be asked about it."


@pytest.mark.parametrize("mode", ["read-only", "workspace-write"])
def test_a_step_reaches_no_file_outside_its_folder(mode):
    long = "/tmp/dsh-spill-1/session-0123456789ab/pwsh.txt"
    for path in ("../other/a.txt", "/home/me/.ssh/id_rsa", "~/x", "link/token"):
        reads, edits = touching(path)
        got = step(mode, calls=[*reads, *edits], links={"link/token": "/home/me/token"} if path.startswith("link") else {})
        assert got["ran"][:4] == [ELSEWHERE] * 4 and got["asked"] == [], path
        no = "This step may not use it, so {} did not run."
        if mode == "read-only":
            assert got["ran"][4:] == [no.format(name) for name in ("write", "edit", *["apply_patch"] * 3)], path
        elif not path.startswith("link"):                                       # 링크로 나가는 편집은 고칠 파일을 알릴 때 막는다(아래)
            assert got["ran"][4:] == [ELSEWHERE] * 5, path
    assert step(mode, kept="/tmp/dsh-spill-1", calls=[{"name": "read", "args": {"file_path": path}} for path in (long, "/tmp/dsh-spill-1/x")])["ran"] == ["allow", ELSEWHERE]


def test_a_step_cannot_ask_for_more_access():
    """`dsh` 는 사람이 거절한 것으로 답하지만, 그 전에 까닭을 말하고 막는다."""
    wide = {"sandbox_permissions": "danger-full-access"}
    ran = step("workspace-write", calls=[{"name": name, "args": {**HERE.get(name, {}), **wide}, "wider": True} for name in ("write", "read", "pwsh")])["ran"]
    assert ran == [*(f"Nobody can be asked for more access in this step, so {name} did not run." for name in ("write", "read")), "This step may not use it, so pwsh did not run."]
    assert step("danger-full-access", calls=[{"name": "pwsh", "args": wide, "wider": True}])["ran"] == ["allow"]


def test_an_edit_of_a_step_changes_neither_what_starts_programs_nor_what_is_elsewhere():
    edits = [{"to": path} for path in (*STARTS, *ORDINARY)] + [{"to": path} for path in ("../other/x.txt", ["away/x.txt", "../other/x.txt"])]
    edits += [{"to": ".git/config", "wider": True, "args": {"sandbox_permissions": "danger-full-access"}}]
    got = step("workspace-write", edits=edits)
    starts = ["This file can start programs. A step of a team at this access may not change it.", 0]
    assert got["changed"] == [starts] * len(STARTS) + [["changed", 0]] * len(ORDINARY) + [[ELSEWHERE, 0]] * 2 + [starts] and got["asked"] == []
    assert step("danger-full-access", edits=[{"to": ".git/config"}, {"to": "../other/x.txt"}])["changed"] == [["changed", 0]] * 2


@pytest.mark.parametrize("mode", MODES)
def test_a_step_shows_the_model_only_what_it_may_use_and_refuses_what_dsh_would_ask(mode):
    tools = ["read", "write", "pwsh", "web_search", "web_fetch", "subagent", "workflow", "mcp__nabla-memory__memory_read", "run_code"]
    got = step(mode, subagents=False, may=["mcp__nabla-memory__memory_read"], tools=tools, live=[{}], made=[{"mode": "danger-full-access", "policy": "ask"}, {"origin": "subagent"}])
    hidden = {"read-only": ["write", "pwsh", "web_search", "web_fetch", "subagent", "workflow"], "workspace-write": ["pwsh", "web_search", "web_fetch", "subagent", "workflow"],
              "danger-full-access": ["web_search", "web_fetch", "subagent", "workflow"]}[mode]
    assert got["hidden"] == [hidden] * 3 and got["now"][:2] == [[mode, "never"]] * 2 and [row["text"] for row in got["sections"]] == ["", ""]


def test_a_step_works_only_on_its_own_prompt_too():
    turn = [["chat", "step"], ["helper", "step"]]
    assert step("danger-full-access", story=[*turn, ["chat", "user"], *turn, ["chat", "rest"], *turn])["told"] == ["reject"] * 2 + ["works"] * 2 + ["reject"] * 2


@pytest.mark.parametrize("agent, settings", [
    ("team", None), ("team", {}), ("team", {"step": {}}), ("team", {"step": {"web": True, "subagents": True}}), ("team", {"step": {"web": "no", "subagents": True, "tools": []}}),
    ("team", {"step": {"web": True, "subagents": None, "tools": []}}), ("team", {"step": {"web": True, "subagents": True, "tools": "mcp__nabla-apps__*"}}),
    ("team", {"step": {"web": True, "subagents": True, "tools": ["pwsh"]}}), ("team", {"step": {"web": True, "subagents": True, "tools": ["mcp__mail__*"]}}),
    ("none", {"step": {"web": True, "subagents": True, "tools": []}}),
])
def test_a_step_and_a_chat_are_never_taken_for_each_other(agent, settings):
    """띄우는 쪽의 말과 설정이 함께 와야 한다. 설정이 닿지 않은 걸음이 묻는 채팅으로 뜨면 답할 사람이 없고, 채팅이 걸음으로 뜨면 묻지 않는다."""
    got = run(mode="read-only", agent=agent, settings=settings)
    assert got["error"] == "nabla: DeepSeek did not get what this step may use. Try again." and got["provided"] == {}


# ── 설정과 이름 ─────────────────────────────────────────────────────────────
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
    assert text.count(f"process.env.{DSH.access_env}") == 2 and f"process.env.{DSH.access_env}" in code and f"process.env.{DSH.agent_env}" in code
