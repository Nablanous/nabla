"""Add account 폼의 제안값 순수 판정 — `frontend/src/features/accounts/accountDraft.js` 를 node 로 불러 잰다(D187)."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess

import pytest

from _paths import REPO_ROOT

ACCOUNT_DRAFT = REPO_ROOT / "frontend" / "src" / "features" / "accounts" / "accountDraft.js"

RUNNER = r"""
import { pathToFileURL } from 'node:url'
import { readFileSync } from 'node:fs'
const [modPath, callsPath] = process.argv.slice(2)
const mod = await import(pathToFileURL(modPath).href)
const calls = JSON.parse(readFileSync(callsPath, 'utf8'))
process.stdout.write(JSON.stringify(calls.map(([fn, args]) => {
  if (fn === 'matchesIdRe') return mod.ACCOUNT_ID_RE.test(args[0])
  return mod[fn](...args) ?? null
})))
"""


def _node() -> str:
    node = shutil.which("node")
    if not node:
        stop = pytest.fail if os.environ.get("NABLA_REQUIRE_FRONTEND_TOOLS") else pytest.skip
        stop("node 가 PATH 에 없다 — 프런트 판정은 node 로 부른다")
    return node


def _run(node: str, args: list[str]) -> list:
    proc = subprocess.run([node, *args], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert proc.returncode == 0, proc.stderr[-2000:]
    return json.loads(proc.stdout)


def _js(tmp_path, *calls):
    node = _node()
    runner = tmp_path / "account-draft.mjs"
    runner.write_text(RUNNER, encoding="utf-8")
    data = tmp_path / "calls.json"
    data.write_text(json.dumps([[fn, args] for fn, args in calls], ensure_ascii=False), encoding="utf-8")
    return _run(node, [str(runner), str(ACCOUNT_DRAFT), str(data)])


def test_account_draft_suggestions(tmp_path):
    long_label = "A" * 80
    out = _js(
        tmp_path,
        ("suggestAccountId", ["claude", "Work"]),
        ("suggestAccountId", ["claude", "My Team!"]),
        ("suggestAccountId", ["claude", "회사"]),
        ("suggestAccountId", ["claude", long_label]),
        ("suggestAccountId", ["claude", "Work", ["claude-work"]]),
        ("suggestConfigDir", [r"C:\Users\u\.claude-", "Work"]),
        ("suggestConfigDir", [None, "Work"]),
        ("suggestAccountId", ["kimi", "Work"]),
        ("suggestConfigDir", [r"C:\Users\u\.kimi-code-", "Work"]),
        ("accountEnvName", ["claude"]),
        ("accountEnvName", ["codex"]),
        ("accountEnvName", ["kimi"]),
        ("accountEnvName", ["grok"]),
    )
    assert out[0] == "claude-work"
    assert out[1] == "claude-my-team"
    assert out[2] == "claude-account"
    assert len(out[3]) <= 32 and re.fullmatch(r"[a-z][a-z0-9_-]{0,31}", out[3])
    assert out[4] == "claude-work-2"
    assert out[5] == r"C:\Users\u\.claude-work"
    assert out[6] == ""
    assert out[7] == "kimi-work"
    assert out[8] == r"C:\Users\u\.kimi-code-work"
    assert out[9:13] == ["CLAUDE_CONFIG_DIR", "CODEX_HOME", "KIMI_CODE_HOME", ""]
    assert _js(tmp_path, ("matchesIdRe", [out[3]])) == [True]


ACCOUNT_FIX = REPO_ROOT / "frontend" / "src" / "features" / "accounts" / "accountFix.js"
USAGE_BAR = REPO_ROOT / "frontend" / "src" / "lib" / "usageBar.js"

# 단추 규칙은 실제 막힘 판정(`usageBar.accountProblem`)과 이어서 잰다 - 두 모듈이 같은 낱말 · 같은 길을 말하는지 본다.
FIX_RUNNER = r"""
import { pathToFileURL } from 'node:url'
import { readFileSync } from 'node:fs'
const [fixPath, barPath, casesPath] = process.argv.slice(2)
const { fixActions } = await import(pathToFileURL(fixPath).href)
const { accountProblem } = await import(pathToFileURL(barPath).href)
const cases = JSON.parse(readFileSync(casesPath, 'utf8'))
process.stdout.write(JSON.stringify(cases.map(([account, state]) => fixActions({ problem: accountProblem(account), ...state }))))
"""


def test_fix_actions_follow_the_problem_and_what_the_screen_can_do(tmp_path):
    node = _node()
    runner = tmp_path / "account-fix.mjs"
    runner.write_text(FIX_RUNNER, encoding="utf-8")
    expired = {"status": "auth_expired", "failure_kind": "stale-token"}
    can = {"loginAvailable": True, "relinkable": True}
    cases = [
        # 정상 - 로그인돼 있고 막힘이 없으면 단추가 없다
        ({"status": "ok", "windows": [{"percent": 5}]}, {"loggedIn": True, **can}),
        # 사용량을 아직 못 읽었다 - 옛 규칙 그대로: 로그인 전(false · 모름)이면 Login, 로그아웃으로 확인됐을 때만 폴더 바꾸기
        (None, {"loggedIn": False, **can}),
        (None, {"loggedIn": None, "loginAvailable": True, "relinkable": True}),
        # 로그인 만료 - 공식 상태가 로그인(true)이어도 Sign in again 과 폴더 바꾸기가 보인다
        (expired, {"loggedIn": True, **can}),
        # 자격 없음 - 로그인과 폴더 바꾸기
        ({"status": "no_auth", "failure_kind": "missing-credentials"}, {"loggedIn": True, **can}),
        # 기본 등록(폴더를 바꿀 수 없다)은 로그인만
        ({"status": "no_auth"}, {"loggedIn": None, "loginAvailable": True, "relinkable": False}),
        # 로그인 창이 없는 표시 전용 계정은 만료여도 단추가 없다
        (expired, {"loggedIn": None, "loginAvailable": False, "relinkable": False}),
        # 조회 실패는 다시 읽기 - 등록 여부와 상관없다. 로그인돼 있으면 로그인을 권하지 않는다
        ({"status": "error", "failure_kind": "network"}, {"loggedIn": True, **can}),
        ({"status": "error", "failure_kind": "rate-limited"}, {"loggedIn": True, "loginAvailable": False, "relinkable": False}),
        ({"status": "unavailable"}, {}),
        # 구독 종료(plan-inactive) - 결제 주소가 있는 회사(claude)는 Open billing + Retry, 로그인은 달지 않는다
        ({"status": "error", "failure_kind": "plan-inactive"}, {"vendor": "claude", "loggedIn": True, **can}),
        ({"status": "error", "failure_kind": "plan-inactive"}, {"vendor": "kimi", "loggedIn": True, **can}),
        # 모르는 거절(refused) - Open billing · Sign in again · Change folder · Retry
        ({"status": "error", "failure_kind": "refused"}, {"vendor": "claude", "loggedIn": True, **can}),
    ]
    data = tmp_path / "cases.json"
    data.write_text(json.dumps(cases), encoding="utf-8")
    out = _run(node, [str(runner), str(ACCOUNT_FIX), str(USAGE_BAR), str(data)])

    def shown(actions):
        return (actions["billingUrl"], actions["login"] and actions["loginLabel"] or None, actions["changeFolder"], actions["retry"])

    assert [shown(a) for a in out] == [
        (None, None, False, False),
        (None, "Sign in", True, False),
        (None, "Sign in", False, False),
        (None, "Sign in again", True, False),
        (None, "Sign in", True, False),
        (None, "Sign in", False, False),
        (None, None, False, False),
        (None, None, False, True),
        (None, None, False, True),
        (None, None, False, True),
        ("https://claude.ai/settings/billing", None, False, True),
        (None, None, False, True),
        ("https://claude.ai/settings/billing", "Sign in again", True, True),
    ]
