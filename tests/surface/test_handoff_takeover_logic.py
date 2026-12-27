"""Inbox 이어받기(침묵 감지 · 구조화 인수인계 제안) 순수 프런트 도우미(`frontend/src/lib/handoffTakeover.js`) Node 단위 시험."""
from __future__ import annotations

import json
import os
import shutil
import subprocess

import pytest

from _paths import REPO_ROOT

MODULE = REPO_ROOT / "frontend" / "src" / "lib" / "handoffTakeover.js"

RUNNER = r"""
import { pathToFileURL } from 'node:url'
import { readFileSync } from 'node:fs'
const [modPath, callsPath] = process.argv.slice(2)
const mod = await import(pathToFileURL(modPath).href)
const calls = JSON.parse(readFileSync(callsPath, 'utf8'))
process.stdout.write(JSON.stringify(calls.map(([fn, args]) => mod[fn](...args))))
"""


def _node() -> str:
    node = shutil.which("node")
    if not node:
        stop = pytest.fail if os.environ.get("NABLA_REQUIRE_FRONTEND_TOOLS") else pytest.skip
        stop("node not on PATH")
    return node


def _js(tmp_path, *calls):
    node = _node()
    runner = tmp_path / "runner.mjs"
    runner.write_text(RUNNER, encoding="utf-8")
    data = tmp_path / "calls.json"
    data.write_text(json.dumps([[fn, args] for fn, args in calls], ensure_ascii=False), encoding="utf-8")
    proc = subprocess.run([node, str(runner), str(MODULE), str(data)], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert proc.returncode == 0, proc.stderr[-2000:]
    return json.loads(proc.stdout)


def test_handoff_takeover_formatters_and_counts(tmp_path):
    out = _js(
        tmp_path,
        ("handoffTypeLabel", ["share_context"]),
        ("handoffTypeLabel", ["transfer_manager"]),
        ("handoffTypeLabel", ["hand_off_execution"]),
        ("handoffTypeLabel", ["unknown"]),
        ("formatSilentDuration", [45]),
        ("formatSilentDuration", [900]),
        ("formatSilentDuration", [5400]),
        ("formatSilentDuration", [90000]),
        ("silenceMetaLine", [{"assistant": {"name": "Dots"}, "silent_seconds": 1500}]),
        ("silentFor", [{"silent_seconds": 1500}]),
        ("copyPackText", [{
            "task_pack": {
                "task": {"title": "Migrate billing (task_" + "a" * 32 + ")", "status": "running"},
                "manager": {"name": "Dots"},
                "executor": {"name": "Codex"},
                "latest_checkpoint": {
                    "step": "schema-audit",
                    "current_state": "Paused before cutover",
                    "completed": ["Checked revisions"],
                    "decisions": ["Keep WAL mode"],
                    "artifacts": [{"title": "Audit doc", "url": "https://example.com/audit"}],
                    "remaining": ["Run cutover check"],
                },
                "blockers": ["Rate limit hit"],
                "open_questions": ["Keep 15m threshold?"],
                "shared_context": [{"body": "DB uses WAL"}],
            },
        }]),
        ("takeoverCounts", [{"alerts": [{"ref": "task_1"}], "proposals": [{"status": "proposed"}, {"status": "accepted"}]}]),
    )
    assert out[0] == "Share context"
    assert out[1] == "Transfer manager"
    assert out[2] == "Hand off execution"
    assert out[3] == "Share context"
    assert out[4] == "45s"
    assert out[5] == "15m"
    assert out[6] == "1h 30m"
    assert out[7] == "1d"
    assert out[8] == "Dots · Silent 25m"
    assert out[9] == "Silent 25m"
    assert "Title: Migrate billing" in out[10]
    assert ("task_" + "a" * 32) not in out[10]
    assert "Decisions: Keep WAL mode" in out[10]
    assert "Artifacts: Audit doc (https://example.com/audit)" in out[10]
    assert "Shared context (1): DB uses WAL" in out[10]
    assert out[11] == 2


# Inbox 가 읽은 개인 에이전트 문서(`GET /api/personal-agents`)와 로스터 — 카드는 여기서 이름 · 얼굴을 고른다
LISTS = {
    "personalAgents": [
        {"id": "dots", "name": "Dots", "service": "dot", "connection": "dots-personal"},
        {"id": "hermes", "name": "Hermes", "service": "hermes", "connection": "hermes-personal"},
        {"id": "zed", "name": "zed", "service": "other", "connection": "zed-conn"},
        {"id": "nameless", "name": "nameless-conn", "service": "other", "connection": "nameless-conn"},
    ],
    "roster": [{"id": "codex", "name": "Codex"}],
}


def test_cards_resolve_human_names_never_machine_ids(tmp_path):
    out = _js(
        tmp_path,
        ("resolveWho", [{"kind": "connection", "id": "dots-personal", "name": "dots-personal"}, LISTS]),
        ("resolveWho", [{"kind": "connection", "id": "conn-alpha", "name": "conn-alpha"}, LISTS]),
        ("resolveWho", [{"kind": "connection", "id": "owner"}, LISTS]),
        ("resolveWho", [{"kind": "personal_agent", "id": "hermes", "name": "hermes"}, LISTS]),
        ("resolveWho", [{"kind": "personal_agent", "id": "zed", "name": "zed"}, LISTS]),
        ("resolveWho", [{"kind": "personal_agent", "id": "zed", "name": "zed"}, {}]),
        ("resolveWho", [{"kind": "connection", "id": "nameless-conn", "name": "nameless-conn"}, LISTS]),
        ("resolveWho", [{"kind": "agent", "id": "codex", "name": "codex"}, LISTS]),
        ("resolveWho", [{"kind": "agent", "id": "claude-code"}, {}]),
        ("resolveWho", [{"kind": "team", "id": "release-team", "name": "release-team"}, {}]),
        ("resolveWho", [None, LISTS]),
        ("silenceWho", [{"assistant": {"kind": "connection", "id": "dots-personal", "name": "dots-personal"}}, LISTS]),
        ("silenceWho", [{"executor": {"kind": "agent", "id": "codex", "name": "codex"}}, LISTS]),
        ("silenceMetaLine", [{"assistant": {"kind": "connection", "id": "dots-personal", "name": "dots-personal"}, "silent_seconds": 1500}, LISTS]),
    )
    dots, unknown, owner, hermes, zed, zed_bare, nameless, codex, claude, team, nobody, silent, silent_exe, meta = out
    assert (dots["kind"], dots["name"], dots["personal"]["service"]) == ("connection", "Dots", "dot")
    assert (unknown["name"], unknown["personal"]) == ("Assistant", None)
    assert (owner["kind"], owner["name"]) == ("owner", "You")
    assert (hermes["name"], hermes["personal"]["service"]) == ("Hermes", "hermes")
    # Agent Hub 카드와 같은 규칙 — 문서 이름은 연결 id 와 같을 때만 버린다
    assert zed["name"] == "zed"
    assert zed_bare["name"] == "Personal agent"
    assert nameless["name"] == "Personal agent"
    assert (codex["name"], codex["agent"]["id"]) == ("Codex", "codex")
    assert claude["name"] == "Claude Code"
    assert team["name"] == "Release Team"
    assert nobody is None
    assert silent["name"] == "Dots"
    assert silent_exe["name"] == "Codex"
    assert meta == "Dots · Silent 25m"
    for who in (dots, unknown, owner, hermes, codex, claude, team, silent):
        assert who["name"] not in {"dots-personal", "conn-alpha", "hermes-personal", "owner", "codex", "claude-code", "release-team"}


def test_proposal_card_parts_carry_people_words_only(tmp_path):
    raw_id = "task_" + "b" * 32
    proposal = {
        "from_connection": "dots-personal",
        "to": "hermes-personal",
        "handoff_type": "transfer_manager",
        "title": f"Release verification ({raw_id})",
        "goal": f"Verify the release candidate {raw_id}",
        "completed": ["Built the candidate"],
        "remaining": ["Run smoke tests", "Tag the build"],
        "blockers": [],
        "open_questions": ["Ship tonight?"],
        "target_manager": {"kind": "personal_agent", "id": "hermes", "name": "hermes"},
    }
    out = _js(
        tmp_path,
        ("proposalFrom", [proposal, LISTS]),
        ("proposalTo", [proposal, LISTS]),
        ("proposalTo", [{"to": "hermes-personal"}, LISTS]),
        ("proposalTo", [{"handoff_type": "share_context"}, LISTS]),
        ("proposalFrom", [{"from_connection": "owner"}, LISTS]),
        ("proposalTitle", [proposal]),
        ("proposalTitle", [{"handoff_type": "hand_off_execution"}]),
        ("proposalLabel", [proposal, LISTS]),
        ("proposalLabel", [{"from_connection": "conn-alpha", "handoff_type": "share_context"}, {}]),
        ("proposalDetails", [proposal]),
        ("proposalDetails", [{"title": "Ship it", "goal": "Ship it"}]),
        ("silenceDetails", [{"latest_checkpoint": {
            "step": "schema-audit",
            "at": "2026-12-12T09:00:00Z",
            "current_state": f"Paused before cutover {raw_id}",
            "completed": ["Checked revisions"],
            "remaining": ["Run cutover check"],
            "blockers": ["Rate limit hit"],
            "open_questions": ["Keep 15m threshold?"],
        }}]),
        ("silenceDetails", [{}]),
    )
    frm, to, to_conn, to_none, frm_owner, title, title_fallback, label, label_bare, details, details_empty, silence, silence_empty = out
    assert (frm["name"], to["name"], to_conn["name"]) == ("Dots", "Hermes", "Hermes")
    assert to_none is None
    assert frm_owner["name"] == "You"
    assert title == "Release verification"
    assert title_fallback == "Hand off execution"
    assert label == "Transfer manager from Dots to Hermes"
    assert label_bare == "Share context from Assistant"
    assert details == [
        {"label": "Goal", "text": "Verify the release candidate"},
        {"label": "Completed", "text": "Built the candidate"},
        {"label": "Remaining", "text": "Run smoke tests; Tag the build"},
        {"label": "Questions", "text": "Ship tonight?"},
    ]
    assert details_empty == []
    assert silence == [
        {"label": "Last state", "text": "Paused before cutover"},
        {"label": "Completed", "text": "Checked revisions"},
        {"label": "Remaining", "text": "Run cutover check"},
        {"label": "Blockers", "text": "Rate limit hit"},
        {"label": "Questions", "text": "Keep 15m threshold?"},
    ]
    assert silence_empty == []
    words = json.dumps([frm["name"], to["name"], title, label, details, silence], ensure_ascii=False)
    for machine in ("dots-personal", "hermes-personal", "schema-audit", raw_id, "2026-12-12T09:00:00Z", "personal_agent"):
        assert machine not in words


def test_p2_3_copy_pack_includes_full_resume_context_and_strips_standalone_task_id(tmp_path):
    raw_id = "task_" + "f" * 32
    out = _js(
        tmp_path,
        ("cleanTaskTitle", [raw_id]),
        ("cleanTaskTitle", [f"Audit {raw_id}"]),
        ("copyPackText", [{
            "task_pack": {
                "task": {
                    "title": raw_id,
                    "goal": f"Finish billing migration {raw_id}",
                    "context": "Run against staging before prod cutover",
                    "completion_criteria": ["All WAL checks green", "Zero lock timeouts"],
                    "status": "running",
                },
                "manager": {"name": "Dots"},
                "executor": {"name": "Codex"},
                "checkpoints": [
                    {
                        "checkpoint_id": "chk_" + "1" * 32,
                        "step": "discover",
                        "at": "2026-12-12T08:00:00Z",
                        "current_state": "Mapped all 4 tables",
                        "decisions": ["Use online shadow table"],
                        "artifacts": [{"title": "Schema map", "url": "https://example.com/map"}],
                    },
                    {
                        "checkpoint_id": "chk_" + "2" * 32,
                        "step": "verify",
                        "at": "2026-12-12T09:00:00Z",
                        "current_state": "Paused before cutover",
                        "decisions": ["Keep WAL mode"],
                        "artifacts": [{"title": "Cutover plan"}],
                        "remaining": ["Run final cutover"],
                    },
                ],
                "latest_checkpoint": {
                    "checkpoint_id": "chk_" + "2" * 32,
                    "step": "verify",
                    "at": "2026-12-12T09:00:00Z",
                    "current_state": "Paused before cutover",
                    "decisions": ["Keep WAL mode"],
                    "artifacts": [{"title": "Cutover plan"}],
                    "remaining": ["Run final cutover"],
                },
                "blockers": ["Waiting on approval"],
                "open_questions": ["Keep 15m threshold?"],
                "shared_context": [{"body": "Staging passed"}],
            },
        }]),
        ("copyPackText", [{
            "task_pack": {
                "task": {"title": raw_id, "goal": "", "status": "running"},
                "manager": {"name": "Dots"},
            },
        }]),
    )
    assert out[0] == "Untitled task"
    assert out[1] == "Audit"
    copied = out[2]
    assert raw_id not in copied
    assert "Title: Finish billing migration" in copied
    assert "Context: Run against staging before prod cutover" in copied
    assert "Completion criteria: All WAL checks green; Zero lock timeouts" in copied
    assert "Previous checkpoints (1):" in copied
    assert "[discover]" in copied
    assert "Use online shadow table" in copied
    assert "Schema map (https://example.com/map)" in copied
    assert "Latest checkpoint [verify]" in copied
    assert raw_id not in out[3]
    assert "Title: Untitled task" in out[3]
