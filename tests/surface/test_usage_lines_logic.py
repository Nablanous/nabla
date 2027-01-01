"""Providers 의 Usage 칸 - 서버의 `usage.snapshot()` 을 화면의 `connectModel.usageLines` 에 그대로 먹여 잰다(node).

손으로 적은 답만 먹이면 서버가 주지 않는 꼴로도 통과한다: 계정을 하나만 두는 회사(Antigravity · Grok · Cursor)의 `account_id` 는 비어 있다.
에이전트는 처음부터 들어 있는 것(`registry/roster/`)을 쓴다. node 가 없으면 skip 이다(`NABLA_REQUIRE_FRONTEND_TOOLS` 가 있으면 실패)."""
from __future__ import annotations

import json
import os
import shutil
import subprocess

import pytest

from _optional import needs_seed_roster
from _paths import REPO_ROOT

from backend import roster, usage, usage_ledger, usage_sources

pytestmark = needs_seed_roster
MODEL = REPO_ROOT / "frontend" / "src" / "features" / "agent-hub" / "connect" / "connectModel.js"
RUNNER = """
import { pathToFileURL } from 'node:url'
import { readFileSync } from 'node:fs'
const [modPath, dataPath] = process.argv.slice(2)
const { usageLines } = await import(pathToFileURL(modPath).href)
const { accounts, snapshot } = JSON.parse(readFileSync(dataPath, 'utf8'))
process.stdout.write(JSON.stringify(accounts.map((list) => usageLines(list, snapshot))))
"""
SUBSCRIPTIONS = {"claude": 11, "codex": 22, "kimi": 33, "agy": 44, "cursor": 55}


def _lines(tmp_path, accounts, snapshot):
    node = shutil.which("node")
    if not node:
        stop = pytest.fail if os.environ.get("NABLA_REQUIRE_FRONTEND_TOOLS") else pytest.skip
        stop("node 가 PATH 에 없다 - 프런트 판정은 node 로 부른다")
    runner, data = tmp_path / "usage-lines.mjs", tmp_path / "usage-lines.json"
    runner.write_text(RUNNER, encoding="utf-8")
    data.write_text(json.dumps({"accounts": accounts, "snapshot": snapshot}, ensure_ascii=False), encoding="utf-8")
    proc = subprocess.run([node, str(runner), str(MODEL), str(data)], capture_output=True, text=True,
                          encoding="utf-8", timeout=60)
    assert proc.returncode == 0, proc.stderr[-2000:]
    return json.loads(proc.stdout)


@pytest.fixture
def shipped_snapshot(tmp_path, monkeypatch, unsealed_usage_snapshot):
    """처음부터 든 에이전트와 WSL 에 로그인한 Claude 하나. 회사마다 사용률이 달라 줄이 뒤바뀌면 드러난다."""
    docs = [json.loads(p.read_text(encoding="utf-8")) for p in sorted((REPO_ROOT / "registry" / "roster").glob("*.json"))]
    assert {*SUBSCRIPTIONS, "grok"} <= {d["id"] for d in docs}
    wsl = json.loads(json.dumps(next(d for d in docs if d["id"] == "claude")))
    wsl["id"] = "claude-wsl"
    wsl["engine"]["wsl_distro"] = "Ubuntu"

    def read(percent):
        return {"status": "ok", "as_of": usage._now_iso(),
                "windows": [{"id": "weekly", "label": "Weekly", "percent": percent, "resets_at": None}]}

    monkeypatch.setattr(usage, "_cache", {})
    monkeypatch.setattr(usage, "_identity_sources", lambda: {})
    monkeypatch.setattr(usage, "_accounts_config_path", lambda: tmp_path / "usage_accounts.json")
    monkeypatch.setattr(usage, "_FORCE_MIN_INTERVAL", 0.0)
    monkeypatch.setattr(usage, "_closed_accounts", lambda: {})
    monkeypatch.setattr(usage_ledger, "aggregate", lambda agents: {"by_agent": {}, "by_model": {}, "days": []})
    monkeypatch.setattr(roster, "list_agents", lambda: [*docs, wsl])
    monkeypatch.setattr(usage, "claude_usage", lambda force=False: read(SUBSCRIPTIONS["claude"]))
    monkeypatch.setattr(usage, "codex_usage", lambda force=False: read(SUBSCRIPTIONS["codex"]))
    for name, agent in (("kimi", "kimi"), ("antigravity", "agy")):     # 이 둘의 창은 `account` 아래에 있다
        monkeypatch.setattr(usage, name + "_usage",
                            lambda force=False, agent=agent: {"status": "ok", "windows": [], "account": read(SUBSCRIPTIONS[agent])})
    monkeypatch.setattr(usage, "grok_usage", lambda force=False: {"status": "ok", "windows": [], "quota_note": "No account quota"})
    monkeypatch.setattr(usage_sources, "grok_billing", lambda: {"status": "ok"})
    monkeypatch.setattr(usage_sources, "cursor_usage", lambda force=False: read(SUBSCRIPTIONS["cursor"]))
    monkeypatch.setattr(usage_sources, "gemini_usage", lambda force=False: {"status": "no_data", "windows": []})
    return usage.snapshot()


def test_every_shipped_subscription_keeps_its_own_usage(shipped_snapshot, tmp_path):
    rows = {row["id"]: row for row in shipped_snapshot["agents"]}
    assert rows["agy"]["account_id"] is None and rows["grok"]["account_id"] is None     # 화면이 회사의 줄로 찾아야 하는 까닭
    ids = [*SUBSCRIPTIONS, "grok"]
    got = _lines(tmp_path, [[{"id": ident, "title": ident, "enabled": True, "state": "connected"}] for ident in ids], shipped_snapshot)
    assert [len(lines) for lines in got] == [1] * len(ids)
    for ident, (line,) in zip(ids, got):
        if ident == "grok":
            assert line["windows"] == [] and line["label"] == "Quota unknown" and line["tip"] == "No account quota"
        else:
            assert [w["percent"] for w in line["windows"]] == [SUBSCRIPTIONS[ident]], ident


def test_a_listed_account_without_a_reading_says_so_and_borrows_nothing(shipped_snapshot, tmp_path):
    listed = [{"id": "claude", "title": "Claude Code", "enabled": True, "listed": True, "state": "connected"},
              {"id": "claude-wsl", "title": "WSL", "enabled": True, "listed": True, "state": "connected"},
              {"id": "just-added", "title": "New", "enabled": True, "listed": True, "state": "checking"}]
    first, wsl, new = _lines(tmp_path, [listed], shipped_snapshot)[0]
    assert [w["percent"] for w in first["windows"]] == [SUBSCRIPTIONS["claude"]]
    assert (wsl["windows"], wsl["label"]) == ([], "Quota unknown")
    assert (new["windows"], new["label"]) == ([], "No usage data yet")
    # API 키로 도는 에이전트는 구독의 계정이 아니라 줄이 없다
    assert _lines(tmp_path, [[{"id": "openrouter", "title": "OpenRouter", "enabled": True}]], shipped_snapshot) == [[]]
