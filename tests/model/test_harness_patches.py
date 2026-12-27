"""한 `dsh` 프로세스의 모든 대화를 지금의 권한에 묶는 설정과 플러그인(`backend/harness_patches/`, D880).

`dsh` 는 대화를 만든 때의 권한을 그 대화의 기록에 적고 환경 변수보다 앞세운다. 그래서 전체 권한으로 시작한 대화를 Ask 로 좁혀도 넓은 채로 이어졌다(0.3.0-rc.5 실측).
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

from backend import harness_acp

DSH = harness_acp.HARNESSES["dsh"]
SETTINGS = DSH.access_patch
PLUGIN = SETTINGS.with_suffix(".mjs")

RUNNER = r"""
import { pathToFileURL } from 'node:url'
const [file, given] = process.argv.slice(1).slice(-2)
const { mode, sandbox = mode, shell = mode, fs = mode, usual = mode === 'danger-full-access' ? 'never' : 'ask', live = [], made = [] } = JSON.parse(given)
if (mode === undefined) delete process.env.DSH_PERMISSION_MODE
else process.env.DSH_PERMISSION_MODE = mode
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
const agents = live.map((row) => ({ session: session(row) }))
const listeners = {}
const provided = {}
const ctx = {
  agents: { list: () => agents },
  approval: { config: { policy: usual }, overrideOf: (kept) => kept.policy },
  fs: { sandboxMode: fs ?? undefined },
  sandboxPolicy: { defaultMode: sandbox, resolve: ({ session: kept }) => ({ mode: kept.own ?? sandbox }) },
  shell: { sandboxMode: shell ?? undefined },
  on: (name, run) => { listeners[name] = run },
  provide: (name, value) => { provided[name] = value },
}
let error = null
try { plugin.apply(ctx) } catch (caught) { error = caught.message }
for (const row of error === null ? made : []) {
  const agent = { session: session(row) }
  listeners['agent/created']({ agent, source: 'resume' })
  agents.push(agent)
}
process.stdout.write(JSON.stringify({ error, provided, inject: plugin.inject, logs: agents.map((agent) => agent.session.log),
  now: agents.map(({ session: kept }) => [kept.own ?? sandbox, kept.policy ?? usual]) }))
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


def test_the_server_waits_for_the_access_and_the_settings_name_every_row():
    text = SETTINGS.read_text(encoding="utf-8")
    assert re.findall(r"^- id: (\S+)$", text, flags=re.M) == ["sandbox-policy", "approval", "permission", "session-log-deepseek", "plugin-package-inventory-deepseek", "acp"]
    assert "- id: permission\n  disabled: true\n" in text                     # 새 대화에 권한을 적어 두는 플러그인
    for row in ("session-log-deepseek", "plugin-package-inventory-deepseek"):    # 대화 기록과 플러그인 목록을 DeepSeek 에 함께 올리는 플러그인
        assert f"- id: {row}\n  config:\n    enabled: false\n" in text
    assert "    - id: nabla-access\n      name: ./dsh-access.mjs\n" in text and PLUGIN.is_file()
    assert text.rstrip().endswith("- id: acp\n  inject: [acpAppStartup, nablaAccess]")
    got = run(mode="read-only")
    assert list(got["provided"]) == ["nablaAccess"] and got["inject"] == ["agents", "approval", "fs", "sandboxPolicy", "shell"]
    assert text.count(f"process.env.{DSH.access_env}") == 2 and f"process.env.{DSH.access_env}" in PLUGIN.read_text(encoding="utf-8")
