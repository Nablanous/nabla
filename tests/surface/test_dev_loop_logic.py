"""dev loop(D629)의 화면 판정 — Settings › Connection keys 의 `Dev loop` 스위치가 쓰는 순수 함수(`frontend/src/lib/terminalScope.js`)를 node 로 불러 잰다.

Chats 스위치(D587)와 같은 꼴이다: local · personal 연결만, 철회 · 연구 연결은 못 켠다, 저장은 방금 읽은 문서의 `can.dev_loop` 한 칸만 고친다, 켤 때의 물음은 무엇이 열리는지
(프로젝트 목록 · 더하기 · worktree · 준비 명령)와 무엇은 안 되는지(GitHub 저장소 만들기 · worktree 지우기)를 말한다.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess

import pytest

from _paths import REPO_ROOT

SCOPE = (REPO_ROOT / "frontend" / "src" / "lib" / "terminalScope.js").as_uri()
RUNNER = """
import { readFileSync } from 'node:fs'
const [scope, data] = process.argv.slice(2)
const lib = await import(scope)
const calls = JSON.parse(readFileSync(data, 'utf-8'))
const out = calls.map(([fn, args]) => {
  try { return lib[fn](...args) } catch (e) { return { error: e.message } }
})
process.stdout.write(JSON.stringify(out))
"""


def js(tmp_path, *calls):
    node = shutil.which("node")
    if node is None:
        if os.environ.get("NABLA_REQUIRE_FRONTEND_TOOLS"):
            pytest.fail("node is required here")
        pytest.skip("node is not installed")
    runner = tmp_path / "dev-loop.mjs"
    runner.write_text(RUNNER, encoding="utf-8")
    data = tmp_path / "calls.json"
    data.write_text(json.dumps([list(c) for c in calls], ensure_ascii=False), encoding="utf-8")
    proc = subprocess.run([node, str(runner), SCOPE, str(data)], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert proc.returncode == 0, proc.stderr[-2000:]
    return json.loads(proc.stdout)


def test_the_dev_loop_switch_is_for_local_and_personal_connections_and_changes_only_its_own_field(tmp_path):
    personal = {"id": "grok-bot", "kind": "personal", "can": {"report": True, "dev_loop": False}, "allow": {"agents": ["codex"]}}
    local = {"id": "jason", "kind": "local", "can": {"delegate": True, "chat_operate": True}}
    out = js(tmp_path, ("devLoopAvailable", [personal]), ("devLoopAvailable", [local]), ("devLoopAvailable", [{**personal, "kind": "service"}]),
             ("devLoopAvailable", [{**personal, "revoked_at": "x"}]), ("devLoopAvailable", [{**personal, "can": {"research_scan": True}}]),
             ("devLoopOn", [personal]), ("devLoopOn", [{**personal, "can": {"dev_loop": True}}]),
             ("resolveDevLoopToggle", [personal, True]), ("resolveDevLoopToggle", [{**personal, "can": {"dev_loop": True}}, True]),
             ("resolveDevLoopToggle", [{**personal, "can": {"dev_loop": True}}, False]), ("resolveDevLoopToggle", [{**personal, "kind": "service"}, True]),
             ("resolveDevLoopToggle", [{**personal, "revoked_at": "x"}, True]), ("devLoopQuestion", ["grok-bot"]))
    yes, yes_local, service, revoked, research, off, on, turned, already, turned_off, refused, gone, question = out
    assert (yes, yes_local, service, revoked, research) == (True, True, False, False, False)
    assert (off, on) == (False, True)
    assert turned == {"skip": False, "doc": {**personal, "can": {"report": True, "dev_loop": True}}}        # 그 칸만 바뀐다 - 다른 능력 · 허용 목록은 그대로
    assert already["skip"] is True
    assert turned_off == {"skip": False, "doc": {**personal, "can": {"dev_loop": False}}}
    assert refused == {"error": "This connection can no longer use the dev loop"} and gone == {"error": "This connection was revoked"}
    assert question["title"] == "Let grok-bot work on your projects?"
    for word in ("list your projects", "add a folder", "clone a repository", "worktrees", "setup commands"):
        assert word in question["hint"], word
