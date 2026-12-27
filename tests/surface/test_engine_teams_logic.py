"""Agent Teams 의 채팅 엔진 칸(D656)의 화면 판정 - 순수 모듈 `frontend/src/features/agent-hub/engineTeams.js` 를 node 로 불러 잰다.

목록의 답을 읽는 꼴(`accessOf` - 꼴이 틀린 답 · 줄 · 상한 · 뿌리), 그 팀의 줄(`teamAccessOf`), 상한 칸의 이름(`limitLabel`), 먼저 묻는 고르기(`widensToEdits` -
Auto-edit 로 넓힐 때만), 상한 칸의 설명(`limitsHint` - 뿌리의 이름만, 경로는 싣지 않는다). 화면 연결은 Playwright `frontend/tests/agent-hub-engine-teams.spec.js` 가
잰다 - 여기서는 그 스펙이 지나가지 않는 가장자리(꼴이 틀린 답 · 이름 없는 줄 · 망가진 상한)를 잰다.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess

import pytest

from _paths import REPO_ROOT

MODULE = REPO_ROOT / "frontend" / "src" / "features" / "agent-hub" / "engineTeams.js"

SCENARIO = r"""
import { pathToFileURL } from 'node:url'
const s = await import(pathToFileURL(process.argv[2]).href)
const out = {}
const view = {
  connection: 'chat-engine', max_permission: 'edits',
  teams: [{ id: 'alpha', name: 'Alpha', allowed: true, saved: true }, { id: 'beta', name: '  ', allowed: 'yes' },
           { id: 'gone', name: 'gone', allowed: true, saved: false }, { name: 'no id' }, { id: '' }, null, 'text'],
  workspace_roots: [{ name: 'repo', path: 'C:\\work\\repo' }, { path: 'C:\\nameless' }, 'raw', { name: 'docs' }],
}
out.access = s.accessOf(view)
out.wrong = [s.accessOf(null), s.accessOf([]), s.accessOf({}), s.accessOf({ teams: 'x' }), s.accessOf('text')]
out.limits = [s.accessOf({ teams: [], max_permission: 'full' }).maxPermission, s.accessOf({ teams: [], max_permission: null }).maxPermission,
              s.accessOf({ teams: [], max_permission: 'plan' }).maxPermission]
out.row = [s.teamAccessOf(out.access, 'alpha'), s.teamAccessOf(out.access, 'missing'), s.teamAccessOf(null, 'alpha')]
out.labels = [s.limitLabel('plan'), s.limitLabel('edits'), s.limitLabel(null), s.limitLabel('')]
out.widens = [s.widensToEdits('plan', 'edits'), s.widensToEdits(null, 'edits'), s.widensToEdits('', 'edits'), s.widensToEdits('edits', 'plan'),
              s.widensToEdits('edits', 'edits'), s.widensToEdits(null, 'plan')]
out.hint = [s.limitsHint(out.access), s.limitsHint(s.accessOf({ teams: [] })), s.limitsHint(null)]
out.choices = s.LIMIT_CHOICES
process.stdout.write(JSON.stringify(out))
"""

HEAD = "The highest permission chat agents can ask for when they request a team run. Each run still waits for your approval in Inbox."


def _node() -> str:
    node = shutil.which("node")
    if not node:
        stop = pytest.fail if os.environ.get("NABLA_REQUIRE_FRONTEND_TOOLS") else pytest.skip
        stop("node 가 PATH 에 없다 — 프런트 판정은 node 로 부른다")
    return node


@pytest.fixture(scope="module")
def result(tmp_path_factory):
    node = _node()
    runner = tmp_path_factory.mktemp("engine-teams") / "scenario.mjs"
    runner.write_text(SCENARIO, encoding="utf-8")
    proc = subprocess.run([node, str(runner), str(MODULE)], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert proc.returncode == 0, proc.stderr[-2000:]
    return json.loads(proc.stdout)


def test_the_answer_is_read_row_by_row_and_a_wrong_shape_draws_nothing(result):
    assert result["access"] == {
        "teams": [{"id": "alpha", "name": "Alpha", "allowed": True, "saved": True},
                   {"id": "beta", "name": "  ", "allowed": False, "saved": True},          # 참이 아닌 허락은 꺼짐이다
                   {"id": "gone", "name": "gone", "allowed": True, "saved": False}],
        "maxPermission": "edits",
        "roots": [{"name": "repo", "path": "C:\\work\\repo"}, {"name": "docs", "path": ""}],
    }
    assert result["wrong"] == [None, None, None, None, None]
    assert result["limits"] == [None, None, "plan"]                                         # 연결의 어휘 밖(`full` · 없음)은 모르는 상한이다


def test_the_switch_finds_its_team_only_in_a_read_list(result):
    assert result["row"] == [{"id": "alpha", "name": "Alpha", "allowed": True, "saved": True}, None, None]


def test_the_limit_offers_plan_and_auto_edit_and_asks_only_before_auto_edit(result):
    assert result["choices"] == ["plan", "edits"]
    assert result["labels"] == ["Plan", "Auto-edit", "Not set", "Not set"]
    assert result["widens"] == [True, True, True, False, False, False]


def test_the_limit_hint_names_the_workspace_roots_without_their_paths(result):
    assert result["hint"] == [f"{HEAD} Workspace roots: repo, docs.",
                              f"{HEAD} No workspace roots, so chat agents can ask only for runs without a folder.",
                              f"{HEAD} No workspace roots, so chat agents can ask only for runs without a folder."]
    assert not any("C:" in hint for hint in result["hint"])
