"""기술 문구를 사람이 읽는 문장으로 바꾸는 한 곳(D736) - 셸의 `frontend/src/lib/plainText.js` 와 Chat 의 `runtime/packages/client-runtime/src/errors/plainText.ts`.

셸은 runtime 소스를 가져오지 못해 같은 판정이 두 벌이다. 같은 표본을 둘 다에 넣어 기대한 문장이 나오는지, 둘의 답이 같은지 잰다. TS 쪽은 형을 벗겨 읽는
node(`process.features.typescript`)에서만 돈다. 상태 글(`terminalStatus` · `reasonLabel`)도 여기서 잰다 - 종료 코드와 서버의 코드 낱말은 글이 되지 않는다.
"""
from __future__ import annotations

import functools
import json
import os
import shutil
import subprocess

import pytest

from _paths import REPO_ROOT

LIB = REPO_ROOT / "frontend" / "src" / "lib"
TWIN = REPO_ROOT / "runtime" / "packages" / "client-runtime" / "src" / "errors" / "plainText.ts"
UUID = "3f2c9a1e-12ab-4cde-8f01-1234567890ab"

SAID = {
    "exited with code 1": "It stopped before it finished.",
    "exited with code 0": "It finished.",
    "killed by signal SIGTERM": "It stopped before it finished.",
    "Claude Code process exited with code 1: error: unexpected argument --foo": "Claude Code stopped.",
    "The device command failed (exit code 1).": "The device command failed.",
    "stderr: bash: foo: command not found": "A file or program it needs is missing.",
    "Couldn't start the agent: spawn codex ENOENT": "Couldn't start the agent. A file or program it needs is missing.",
    "ENOSPC: no space left on device, write": "This disk is full.",
    "HTTP 500": "The service had a problem.",
    "Request failed with status code 401": "Sign in again.",
    "Rejected · HTTP 403": "You do not have access.",
    "Not Found": "Not found.",
    "HTTP 429": "Too many requests.",
    "connect ECONNREFUSED 127.0.0.1:3773": "Could not connect.",
    "Failed to fetch": "Could not connect.",
    "TypeError: Cannot read properties of undefined (reading \"name\")": "Something went wrong.",
    "Error: boom\n    at Runs (Runs.jsx:9:3)": "Something went wrong.",
    "Traceback (most recent call last):\n  File \"x.py\", line 1, in <module>\nValueError: bad": "Something went wrong.",
    "Failed to fetch dynamically imported module: http://127.0.0.1:5173/assets/Runs-1a2b.js": "Part of Nabla could not be loaded.",
    "Unexpected token < in JSON at position 0": "The answer could not be read.",
    "JSON parse failed — no JSON object found": "The answer could not be read.",
    "pty: the prompt never reached the agent": "The prompt never reached the agent.",
    "claude: empty response": "No answer came back.",
    "api error: The model is overloaded. Try again later. (529)": "The model is overloaded. Try again later.",
    "api 401: invalid x-api-key": "Check the API key.",
    "HTTP 409 · A team with that name already exists": "A team with that name already exists.",
    "needs_cost_approval: day_changed": "It needs a cost approval.",
    "{\"error\":{\"message\":\"Your credit balance is too low to access the API.\"}}": "Your credit balance is too low to access the API.",
    f"Thread {UUID} was not found": "Thread was not found.",
    "[object Object]": "Something went wrong.",
    "undefined": "Something went wrong.",
    "2026-03-14T16:11:12.550224Z ERROR codex_core::codex: failed to load skill notes/SKILL.md": "Failed to load skill notes/SKILL.md.",
}
KEPT = [
    "A team with that name already exists",
    "Pair with code 482913",
    "GitHub CLI is not signed in. Run `gh auth login`.",
    "Choose a folder under C:\\work\\repo",
    "The exit button is hidden",
    "Signal strength is low",
    "Claude usage limit reached. It resets at 3pm.",
    "Claude: sign in again",
    "name: Field required",
]
# 상류의 Settings 페이지 이름은 Nabla 의 자리 이름이 된다. 다른 프로그램의 설정과 Nabla 에도 있는 이름은 그대로다
PLACED = {
    "GitHub has no working credential for this host. Run `gh auth login`, or check the account and hosts in Settings → Source Control.":
        "GitHub has no working credential for this host. Run `gh auth login`, or check the account and hosts in Settings › Projects & Git.",
    "Invalid worktree location. Change it in Settings → Worktrees.": "Invalid worktree location. Change it in Settings › Projects & Git.",
    "Codex is off. Turn it on in Settings → Providers.": "Codex is off. Turn it on in Agent Hub.",
    "On den, open Settings > Sharing & access and turn Connect on.": "On den, open Settings › Computers and turn Connect on.",
    "Give Nabla Full Disk Access in System Settings → Privacy & Security, then retry.": "Give Nabla Full Disk Access in System Settings → Privacy & Security, then retry.",
    "Choose an OpenRouter model in Settings → Voice.": "Choose an OpenRouter model in Settings → Voice.",
}
LONG = "The first sentence says what happened to the person who reads it. " + "The second one adds a reason nobody asked for yet. " * 2

SCRIPT = """
import { readFileSync } from 'node:fs'
const [js, ts, terminal, format] = process.argv.slice(2)
const { samples, long, reasons, terminals } = JSON.parse(readFileSync(0, 'utf8'))
const run = async (url) => {
  const { plainErrorText, plainErrorLine, isTechnicalText } = await import(url)
  return { said: samples.map((text) => plainErrorText(text)), technical: samples.map(isTechnicalText), line: plainErrorLine(long), own: plainErrorText('exit code 1', 'Could not save') }
}
const { terminalStatus } = await import(terminal)
const { statusLine } = await import(format)
console.log(JSON.stringify({
  js: await run(js), ts: process.features.typescript ? await run(ts) : null,
  terminals: terminals.map(([state, info]) => terminalStatus(state, info)[1]), reasons: reasons.map((reason) => statusLine('failed', reason)),
}))
"""
TERMINALS = [["live", None], ["disconnected", None], ["error", None], ["exited", {"exit_code": 0}], ["exited", {"exit_code": 137}], ["exited", None], ["new-state", None]]
REASONS = [None, "awaiting_permission", "timeout", "no_such_code", "errored: exited with code 1", f"errored: node {UUID} is missing"]


@functools.cache
def _answers() -> dict:
    node = shutil.which("node")
    if not node:
        (pytest.fail if os.environ.get("NABLA_REQUIRE_FRONTEND_TOOLS") else pytest.skip)("node 가 없다")
    urls = [path.as_uri() for path in (LIB / "plainText.js", TWIN, LIB / "terminalState.js", LIB / "format.js")]
    sent = json.dumps({"samples": [*SAID, *KEPT, *PLACED], "long": LONG, "reasons": REASONS, "terminals": TERMINALS})
    done = subprocess.run([node, "--input-type=module", "-e", SCRIPT, "x", *urls], input=sent, capture_output=True, encoding="utf-8", timeout=60)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout.splitlines()[-1])


def test_technical_text_becomes_a_sentence_and_plain_text_stays_as_it_is():
    answer = _answers()["js"]
    assert dict(zip([*SAID, *KEPT, *PLACED], answer["said"])) == {**SAID, **{text: text for text in KEPT}, **PLACED}
    assert answer["technical"] == [True] * len(SAID) + [False] * (len(KEPT) + len(PLACED))
    assert answer["own"] == "Could not save"                    # "멈췄다" 뿐인 글보다 무엇이 안 됐는지 아는 호출부의 말이 낫다


def test_a_long_message_shows_its_first_sentence():
    assert _answers()["js"]["line"] == "The first sentence says what happened to the person who reads it."


def test_the_chat_module_answers_the_same():
    answers = _answers()
    if answers["ts"] is None:
        pytest.skip("이 node 는 TS 를 읽지 못한다")
    assert answers["ts"] == answers["js"]


def test_terminal_and_step_states_never_say_a_code():
    answers = _answers()
    assert answers["terminals"] == ["Running", "Disconnected", "Not connected", "Finished", "Stopped", "Stopped", "Starting"]
    assert answers["reasons"] == ["Failed", "Failed · needs your approval", "Failed · timed out", "Failed", "Failed", "Failed · Node is missing."]
