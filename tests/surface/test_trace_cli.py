"""`nabla trace`(D588) — 서버 없이 데이터 뿌리의 run 파일을 HTTP 라우트와 같은 함수로 접는다. 벤더 · 서버를 띄우지 않는다."""
from __future__ import annotations

import json

import pytest

from backend import cli, sessions, storage, turn_trace

EVENTS = [
    {"event": "run_start", "ts": "2026-11-06T03:00:00.000Z", "run_id": "rc1"},
    {"event": "node_start", "node": "agent", "iteration": 1, "model": "codex", "transport": "headless", "ts": "2026-11-06T03:00:00.000Z"},
    {"event": "node_output", "node": "agent", "iteration": 1, "kind": "think", "text": "Plan the fix.", "ts": "2026-11-06T03:00:02.000Z"},
    {"event": "node_output", "node": "agent", "iteration": 1, "kind": "tool", "tool": "shell", "target": "pytest -q", "call_id": "1:i1",
     "ts": "2026-11-06T03:00:02.000Z"},
    {"event": "node_output", "node": "agent", "iteration": 1, "kind": "result", "call_id": "1:i1", "ok": False, "exit_code": 1,
     "text": "1 failed", "ts": "2026-11-06T03:00:09.000Z"},
    {"event": "node_output", "node": "agent", "iteration": 1, "kind": "say", "text": "One test fails.\n\n", "ts": "2026-11-06T03:00:10.000Z"},
    {"event": "node_end", "node": "agent", "iteration": 1, "status": "ok", "seconds": 10.2, "ts": "2026-11-06T03:00:10.200Z"},
    {"event": "run_end", "status": "completed", "ts": "2026-11-06T03:00:10.300Z"},
]


@pytest.fixture
def root(tmp_path, monkeypatch):
    (tmp_path / "registry").mkdir()
    (tmp_path / "registry" / "models.json").write_text(json.dumps([{"id": "codex", "command": "codex"}]), encoding="utf-8")
    monkeypatch.setattr(storage, "root", lambda: tmp_path)
    monkeypatch.setattr(storage, "registry_dir", lambda: tmp_path / "registry")
    monkeypatch.setattr(storage, "runs_dir", lambda: tmp_path / "runs")
    monkeypatch.setattr(cli, "load_env", lambda: None)
    folder = tmp_path / "runs" / "2026-11-06" / "run_rc1"
    folder.mkdir(parents=True)
    (folder / "events.ndjson").write_text("".join(json.dumps(e) + "\n" for e in EVENTS), encoding="utf-8")
    (folder / "run.json").write_text(json.dumps({"run_id": "rc1", "status": "completed"}), encoding="utf-8")
    monkeypatch.setattr(turn_trace, "run_folder", lambda run_id: folder if run_id == "rc1" else None)
    return tmp_path


def test_the_json_is_the_read_models_json(root, capsys):
    assert cli.main(["trace", "rc1", "--json"]) == 0
    printed = json.loads(capsys.readouterr().out)
    direct = json.loads(json.dumps(turn_trace.run_trace("rc1")))
    printed.pop("generated_at"), direct.pop("generated_at")
    assert printed == direct
    (turn,) = printed["turns"]
    # 준비 표지가 없으면 첫 생각이 CLI 기동을 품는다(PRD §6.2 — 둘을 가르지 못한다)
    assert [s["kind"] for s in turn["steps"]] == ["thinking", "tool", "answer"]
    assert turn["coverage"]["thinking_label"] == "Thinking summary — raw thinking is not provided by Codex"


def test_the_text_is_a_timeline(root, capsys):
    assert cli.main(["trace", "rc1"]) == 0
    out = capsys.readouterr().out.splitlines()
    assert out[0] == "Trace · run rc1 · completed · 10.3s"
    assert any("shell" in line and "pytest -q" in line and "exit 1" in line and "7.0s" in line for line in out)
    assert out[-1].startswith("  Slowest: shell 7.0s")
    assert not any(line.lstrip().startswith(("▸", "✓", "✗", "↺")) for line in out)


def test_a_session_lists_its_turns(root, capsys, monkeypatch):
    doc = {"id": "c1", "title": "Fix tests", "messages": [{"role": "user", "text": "Fix the tests", "id": "q1"},
                                                        {"role": "assistant", "text": "One test fails.", "run_id": "rc1", "reply_to": "q1"}]}
    monkeypatch.setattr(sessions, "load_doc", lambda sid: doc if sid == "c1" else None)
    assert cli.main(["trace", "--session", "c1"]) == 0
    out = capsys.readouterr().out.splitlines()
    assert out[0] == "Trace · chat c1 · Fix tests" and "run rc1" in out[1] and "slowest shell 7.0s" in out[1]
    assert cli.main(["trace", "--session", "c1", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["turns"][0]["run_id"] == "rc1"


@pytest.mark.parametrize("argv,code", [
    (["trace"], 2), (["trace", "rc1", "--session", "c1"], 2), (["trace", "--session", "c1", "--node", "a"], 2),
    (["trace", "--session", "c1", "--limit", "0"], 2), (["trace", "--session", "c1", "--before", "0"], 2),
    (["trace", "missing"], 1), (["trace", "--session", "nobody"], 1),
])
def test_exit_codes(root, capsys, argv, code):
    assert cli.main(argv) == code
    captured = capsys.readouterr()
    assert captured.out == "" and captured.err.strip()
