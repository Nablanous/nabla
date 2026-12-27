"""Studio 화면의 실패 한 줄(`frontend/src/lib/studioError.js`)에 기계 말이 남지 않고 원문은 `detail` 에 그대로 있는지 실제 Node 모듈로 확인한다."""
import json
import os
import shutil
import subprocess

import pytest

from _paths import REPO_ROOT


def lines(calls):
    """`[함수 이름, 오류, doing]` 마다 `{line, detail}` 을 낸다."""
    node = shutil.which("node")
    if not node:
        if os.environ.get("NABLA_REQUIRE_FRONTEND_TOOLS"):
            pytest.fail("Node is required")
        pytest.skip("Node is required")
    script = """
      import { readFileSync } from 'node:fs'
      const module = await import(process.argv[1])
      const calls = JSON.parse(readFileSync(0, 'utf8'))
      process.stdout.write(JSON.stringify(calls.map(([name, error, doing]) => module[name](error, { doing }))))
    """
    url = (REPO_ROOT / "frontend/src/lib/studioError.js").as_uri()
    result = subprocess.run([node, "--input-type=module", "-e", script, url], input=json.dumps(calls), text=True, encoding="utf-8",
                            capture_output=True, timeout=30)
    assert result.returncode == 0, result.stdout + result.stderr
    return json.loads(result.stdout)


@pytest.mark.parametrize("raw", [
    "the CLI exited with code 2",
    "Process finished with exit status 1",
    "Command returned a non-zero result",
    "Install failed (code: 3)",
    "The agent was stopped by SIGKILL",
    "Nothing was written to stdout",
    "Invalid eval field (criteria.0.scale)",
    "criteria.0.scale: Field required",
    "name: String should have at most 80 characters",
    "Invalid eval JSON",
    "Endpoint id 'my-gateway' collides with a built-in endpoint",
])
def test_machine_words_stay_in_the_details(raw):
    (problem,) = lines([["studioError", raw, "save the eval"]])
    assert problem["line"] == "Couldn't save the eval"
    assert problem["detail"] == raw


def test_a_reason_people_can_act_on_stays_in_the_line():
    taken, offline, server, clash, silent, again = lines([
        ["studioError", {"status": 409, "message": "An agent with that name already exists"}, "add the agent"],
        ["studioError", "Failed to fetch", "add the agent"],
        ["studioError", {"status": 500, "message": "boom"}, "add the agent"],
        ["studioError", {"status": 409, "message": "boom"}, "add the agent"],
        ["studioError", None, "add the agent"],
        ["studioError", "Could not write this file", "add the agent"],
    ])
    assert taken["line"] == "Couldn't add the agent — an agent with that name already exists"
    assert offline["line"].startswith("Couldn't add the agent — can't reach Nabla")
    assert server["line"] == clash["line"] == silent["line"] == again["line"] == "Couldn't add the agent"
    assert server["detail"] == "HTTP 500 · boom"


def test_a_failed_test_starts_like_the_one_that_works():
    crashed, signed_out = lines([["testFailure", "the CLI exited with code 2", None], ["testFailure", "Not signed in", None]])
    assert (crashed["line"], crashed["detail"]) == ("Didn't work", "the CLI exited with code 2")
    assert signed_out["line"] == "Didn't work — not signed in"
