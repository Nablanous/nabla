"""`nabla connections add --kind personal --report` · `nabla personal list|add|setup`(hub08-personal-agents) — 서버 없이 자기 `NABLA_ROOT` 의 파일을
읽고 쓰는 CLI. 출력은 영어이고, 서브파서를 만들 때 Task · 보고 모듈을 읽지 않는다(G11). `nabla run`·`resume` 의 계약은 이 파일의 일이 아니다
(`test_cli_contract.py` 가 잠근다).
"""
from __future__ import annotations

import io
import json
import os
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

from backend import cli, reports, storage, tasks
from _paths import REPO_ROOT

T0 = datetime(2026, 10, 10, 0, 0, 0, tzinfo=timezone.utc)
DUTY = {"id": "daily-leads", "title": "Daily leads", "instructions": "Find five new leads and report them.",
        "cadence": "P1D", "expected_at": "09:00"}


@pytest.fixture
def root(tmp_path, monkeypatch):
    (tmp_path / "registry").mkdir()                                       # cli.main 이 파서를 만들기 전에 보는 자리
    monkeypatch.setattr(storage, "root", lambda: tmp_path)
    monkeypatch.setattr(storage, "registry_dir", lambda: tmp_path / "registry")
    monkeypatch.setattr(reports, "utc_now", lambda: T0)
    return tmp_path


def _duties_file(tmp_path: Path, payload, *, bom=False, name="duties.json") -> str:
    path = tmp_path / name
    text = payload if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False)
    path.write_bytes((b"\xef\xbb\xbf" if bom else b"") + text.encode("utf-8"))
    return str(path)


def test_personal_add_records_runtime_agent_and_legacy_entries_keep_working(root, monkeypatch, capsys):
    from backend import roster
    monkeypatch.setattr(roster, "get_agent", lambda agent_id: {"id": agent_id} if agent_id == "hermes" else None)
    tasks.put_connection("jason-conn", {"kind": "personal", "allow": {"agents": ["codex"]}})
    assert cli.main(["personal", "add", "jason", "--name", "Jason", "--service", "hermes",
                     "--connection", "jason-conn", "--runtime-agent", "hermes"]) == 0
    assert reports.get_agent("jason")["runtime_agent"] == "hermes"
    assert "runtime hermes" in capsys.readouterr().out
    tasks.put_connection("legacy-conn", {"kind": "personal"})
    assert cli.main(["personal", "add", "legacy", "--name", "Legacy", "--connection", "legacy-conn"]) == 0
    assert reports.get_agent("legacy").get("runtime_agent") is None


def _help(argv) -> str:
    out = io.StringIO()
    with pytest.raises(SystemExit) as stop:
        real = sys.stdout
        sys.stdout = out
        try:
            cli.main(argv)
        finally:
            sys.stdout = real
    assert stop.value.code == 0
    return out.getvalue()


# ── connections add --kind personal ──────────────────────────────────────────────────────
def test_connections_add_makes_a_personal_connection_that_reports(root, capsys):
    assert cli.main(["connections", "add", "grok-ops", "--kind", "personal", "--service", "grok-bot", "--report"]) == 0
    out = capsys.readouterr().out
    assert "added connection grok-ops" in out and "reports to Nabla" in out and "tasks start only when a person delegates" in out
    assert "auto-accept" not in out and "every task needs approval" not in out
    assert "Next: nabla personal add <agent-id>" in out and "--connection grok-ops" in out and "Start the MCP bridge" not in out
    doc = tasks.get_connection("grok-ops")
    assert doc["kind"] == "personal" and doc["service"] == "grok-bot" and doc["can"] == {"delegate": False, "report": True, "memory_read": True, "memory_write": True, "hermes_import": False, "library": False, "orchestrate": False, "team_drafts": False, "research_scan": False, "terminal": False, "browser": False, "events": False, "apps_request": False, "chat_operate": False, "messages": False, "dev_loop": False, "routines": False, "chat_engine": False, "handoffs": False, "agents": False, "threads": False}
    assert doc["allow"] == {"agents": [], "teams": [], "workspace_roots": [], "max_permission": "plan"} and doc["auto_accept"] == []
    # --report 가 없어도 personal 의 기본은 보고가 켜진 것이다
    assert cli.main(["connections", "add", "dot-home", "--kind", "personal"]) == 0
    assert tasks.get_connection("dot-home")["can"] == {"delegate": False, "report": True, "memory_read": True, "memory_write": True, "hermes_import": False, "library": False, "orchestrate": False, "team_drafts": False, "research_scan": False, "terminal": False, "browser": False, "events": False, "apps_request": False, "chat_operate": False, "messages": False, "dev_loop": False, "routines": False, "chat_engine": False, "handoffs": False, "agents": False, "threads": False}
    # 허용 목록은 사람이 그 보고에서 위임할 때의 범위다 — 있어도 된다
    work = root / "work"
    work.mkdir()
    assert cli.main(["connections", "add", "spark-home", "--kind", "personal", "--report", "--agent", "codex", "--team", "team-alpha",
                     "--workspace-root", f"work={work}", "--max-permission", "edits"]) == 0
    allow = tasks.get_connection("spark-home")["allow"]
    assert allow["agents"] == ["codex"] and allow["teams"] == ["team-alpha"] and allow["max_permission"] == "edits"
    assert allow["workspace_roots"] == [{"name": "work", "path": str(work.resolve())}]
    capsys.readouterr()
    assert cli.main(["connections", "list"]) == 0
    assert capsys.readouterr().out.count("reports to Nabla") == 3
    assert cli.main(["connections", "list", "--json"]) == 0
    assert {c["id"]: c["kind"] for c in json.loads(capsys.readouterr().out)} == {
        "dot-home": "personal", "grok-ops": "personal", "spark-home": "personal"}


def test_connections_say_who_lets_a_task_start(root, capsys):
    """이 PC 의 앱이 맡긴 일은 Nabla 에서 승인을 기다린다(D551). 비서로 적은 연결만 제 대화에서 묻거나 묻지 않는다(D763) - 줄은 저장된 연결의 지금 값을 말한다."""
    waits = "each task waits for your approval in Nabla; follow it in Tasks"
    for added in (["desk", "--agent", "codex"], ["bridge", "--kind", "service", "--agent", "codex"]):
        assert cli.main(["connections", "add", *added]) == 0
        out = capsys.readouterr().out
        assert f"added connection {added[0]}" in out and waits in out and "immediately" not in out
    assert cli.main(["connections", "list"]) == 0
    listed = capsys.readouterr().out
    assert listed.count(waits) == 2 and "immediately" not in listed

    for tier, said in (("supervised_strict", "asks you in its own chat before a task starts; follow it in Tasks"),
                       ("full_access", "tasks start without asking you; follow them in Tasks")):
        tasks.set_connection_access("desk", personal_assistant=True)
        tasks.set_connection_permission_tier("desk", tier)                # 화면의 `Before starting work` 와 같은 저장
        assert cli.main(["connections", "list"]) == 0
        listed = capsys.readouterr().out
        assert said in listed and listed.count(waits) == 1                # 다른 연결의 줄은 그대로다


def test_the_connection_help_does_not_promise_an_immediate_start(root, capsys):
    for argv, said in ((["connections", "--help"], "Its tasks wait for your approval in Nabla"),
                       (["connections", "add", "--help"], "It does not skip your approval")):
        with pytest.raises(SystemExit):
            cli.main(argv)
        text = " ".join(capsys.readouterr().out.split())
        assert said in text and "start immediately" not in text


def test_connections_add_refuses_report_where_it_does_not_apply(root, capsys):
    refusals = [
        (["connections", "add", "a1", "--report", "--agent", "codex"], "--report needs --kind personal"),
        (["connections", "add", "a2", "--kind", "service", "--report", "--agent", "codex"], "--report needs --kind personal"),
        (["connections", "add", "a3", "--kind", "personal", "--auto-accept-plan", "--agent", "codex"], "does not apply"),
        (["connections", "add", "a4", "--kind", "personal", "--agent", "del"], "Del"),
        (["connections", "add", "a5", "--kind", "personal", "--workspace-root", "relative"], "absolute"),
        (["connections", "add", "nul", "--kind", "personal"], "reserved"),
        (["connections", "add", "a6"], "at least one --agent or --team"),              # local 은 예전 그대로 맡길 쪽이 있어야 한다
    ]
    for argv, word in refusals:
        assert cli.main(argv) == 2, argv
        assert word in capsys.readouterr().err, argv
    assert tasks.list_connections() == []


def test_connections_add_turns_on_app_requests_only_for_a_personal_connection(root, capsys):
    """`--apps-request`(Apps — agent-apps-gallery PRD §5.1) - personal 연결에 `request_app_connect` 를 켠다(기본 꺼짐). 다른 종류 · 연구 연결과는 함께 쓰지 못한다."""
    assert cli.main(["connections", "add", "dot", "--kind", "personal", "--service", "chatgpt", "--apps-request"]) == 0
    assert tasks.get_connection("dot")["can"]["apps_request"] is True
    assert cli.main(["connections", "add", "muse", "--kind", "personal", "--squad-drafts"]) == 0
    assert tasks.get_connection("muse")["can"]["apps_request"] is False                 # 켜지 않으면 꺼져 있다
    capsys.readouterr()
    for argv, word in ((["connections", "add", "b1", "--apps-request", "--agent", "codex"], "--apps-request needs --kind personal"),
                       (["connections", "add", "b2", "--kind", "service", "--apps-request", "--agent", "codex"], "--apps-request needs --kind personal"),
                       (["connections", "add", "research-scan-b3", "--research-scan", "--apps-request"], "--apps-request")):
        assert cli.main(argv) == 2, argv
        assert word in capsys.readouterr().err, argv
    assert sorted(doc["id"] for doc in tasks.list_connections()) == ["dot", "muse"]


# ── personal add / list / setup ──────────────────────────────────────────────────────────
def test_personal_add_list_and_setup_round_trip(root, capsys):
    assert cli.main(["personal", "list"]) == 0
    assert "No personal agents" in capsys.readouterr().out
    assert cli.main(["connections", "add", "grok-ops", "--kind", "personal", "--service", "grok-bot"]) == 0
    duties = _duties_file(root, [DUTY, {"id": "weekly", "title": "Weekly review", "instructions": "한국어 지시도 된다.",
                                        "cadence": "P7D", "share_results": False}])
    capsys.readouterr()
    assert cli.main(["personal", "add", "grokbot-ops", "--name", "Grok Bot (ops)", "--service", "grok-bot",
                     "--connection", "grok-ops", "--duties", duties]) == 0
    out = capsys.readouterr().out
    assert "added personal agent grokbot-ops" in out and "Grok Bot (ops)" in out and "2 duties" in out
    assert "nabla personal setup grokbot-ops" in out
    doc = reports.get_agent("grokbot-ops")
    assert doc["connection"] == "grok-ops" and doc["service"] == "grok-bot" and [d["id"] for d in doc["duties"]] == ["daily-leads", "weekly"]
    assert doc["created_at"] == "2026-10-10T00:00:00Z" and doc["duties"][1]["share_results"] is False
    assert cli.main(["personal", "list"]) == 0
    listed = capsys.readouterr().out
    assert "grokbot-ops  Grok Bot (ops)" in listed and "grok-bot · connection grok-ops · 2 duties" in listed
    assert cli.main(["personal", "list", "--json"]) == 0
    assert json.loads(capsys.readouterr().out) == [doc]
    assert cli.main(["personal", "setup", "grokbot-ops"]) == 0
    text = capsys.readouterr().out
    assert text == reports.setup_for("grokbot-ops", now=T0)["text"]
    assert ("This connection is local: an MCP client on this computer runs `nabla mcp --connection grok-ops`. "
            "A remote connector address comes with the relay.") in text
    assert "한국어 지시도 된다." in text and "2026-10-10:daily-leads" in text and text.endswith("\n") and not text.endswith("\n\n")
    assert str(root) not in text
    # 한 연결에 에이전트 하나 · 이미 있는 id
    assert cli.main(["personal", "add", "second", "--name", "Second", "--connection", "grok-ops"]) == 2
    assert "already belongs" in capsys.readouterr().err
    assert cli.main(["connections", "add", "spare", "--kind", "personal"]) == 0
    capsys.readouterr()
    assert cli.main(["personal", "add", "grokbot-ops", "--name", "Again", "--connection", "spare"]) == 2
    assert "already exists" in capsys.readouterr().err
    assert [a["id"] for a in reports.list_agents()] == ["grokbot-ops"]


def test_personal_add_refuses_what_it_cannot_bind(root, capsys):
    assert cli.main(["connections", "add", "desk", "--agent", "codex"]) == 0                    # local 연결
    assert cli.main(["connections", "add", "gone", "--kind", "personal"]) == 0
    assert cli.main(["connections", "revoke", "gone"]) == 0
    capsys.readouterr()
    refusals = [
        (["personal", "add", "x1", "--name", "X", "--connection", "nobody"], "No such connection"),
        (["personal", "add", "x2", "--name", "X", "--connection", "desk"], "personal-agent connection"),
        (["personal", "add", "x3", "--name", "X", "--connection", "gone"], "revoked"),
        (["personal", "add", "nul", "--name", "X", "--connection", "gone"], "reserved"),
        (["personal", "add", "Bad_ID", "--name", "X", "--connection", "gone"], "Personal agent IDs"),
        (["personal", "add", "x4", "--name", "  ", "--connection", "gone"], "name"),
        (["personal", "setup", "nobody"], "not found"),
    ]
    for argv, word in refusals:
        assert cli.main(argv) == 2, argv
        assert word in capsys.readouterr().err, argv
    assert reports.list_agents() == []


@pytest.mark.parametrize("payload,word", [
    ("not json", "not valid JSON"), ('{"duties": 5}', "list of duties"), ('{"other": []}', "list of duties"), ('"text"', "list of duties"),
    ([{"id": "Bad ID", "title": "t", "instructions": "i"}], "Duty IDs"),
    ([{"id": "x", "title": "t", "instructions": "i", "cadence": "P0D"}], "cadence"),
    ([{"id": "x", "title": "t", "instructions": "i", "expected_at": "09:00"}], "expected_at"),
    ([{"id": "x", "title": "t"}], "instructions"),
])
def test_personal_add_refuses_bad_duties_files_without_echoing_them(root, capsys, payload, word):
    assert cli.main(["connections", "add", "grok-ops", "--kind", "personal"]) == 0
    capsys.readouterr()
    path = _duties_file(root, payload if isinstance(payload, str) else payload)
    assert cli.main(["personal", "add", "bot", "--name", "Bot", "--connection", "grok-ops", "--duties", path]) == 2
    err = capsys.readouterr().err
    assert word in err and "classified" not in err and reports.get_agent("bot") is None


def test_personal_add_reads_a_duties_file_with_a_bom_or_a_wrapper_and_refuses_a_missing_one(root, capsys):
    assert cli.main(["connections", "add", "grok-ops", "--kind", "personal"]) == 0
    assert cli.main(["connections", "add", "dot-home", "--kind", "personal"]) == 0
    capsys.readouterr()
    bom = _duties_file(root, [DUTY], bom=True, name="bom.json")                                  # PowerShell 5.1 이 쓰는 BOM 붙은 UTF-8
    assert cli.main(["personal", "add", "a", "--name", "A", "--connection", "grok-ops", "--duties", bom]) == 0
    wrapped = _duties_file(root, {"duties": [DUTY]}, name="wrapped.json")
    assert cli.main(["personal", "add", "b", "--name", "B", "--connection", "dot-home", "--duties", wrapped]) == 0
    assert [len(reports.get_agent(a)["duties"]) for a in ("a", "b")] == [1, 1]
    assert cli.main(["connections", "add", "spare", "--kind", "personal"]) == 0
    capsys.readouterr()
    assert cli.main(["personal", "add", "c", "--name", "C", "--connection", "spare", "--duties", str(root / "missing.json")]) == 2
    assert "could not be read" in capsys.readouterr().err and reports.get_agent("c") is None


# ── 파서 ────────────────────────────────────────────────────────────────────────────────
def test_the_cli_service_choices_are_the_stored_ones(root):
    add_help = re.sub(r"\s+", "", _help(["personal", "add", "--help"]))
    assert "{" + ",".join(reports.SERVICES) + "}" in add_help
    assert "--report" in _help(["connections", "add", "--help"])
    assert {"list", "add", "setup"} <= set(re.findall(r"\b(list|add|setup)\b", _help(["personal", "--help"])))
    for flag in ("--name", "--service", "--connection", "--duties"):
        assert flag in _help(["personal", "add", "--help"])


def test_building_the_parser_does_not_import_the_report_modules(tmp_path):
    code = ("import sys\nfrom backend import cli\ntry:\n    cli.main(['personal', '--help'])\nexcept SystemExit as stop:\n"
            "    print('exit', stop.code)\n"
            "print(sorted(m for m in ('backend.reports', 'backend.inbox_api', 'backend.tasks', 'backend.task_delegation', "
            "'backend.mcp.task_server') if m in sys.modules))")
    env = {k: v for k, v in os.environ.items() if k.upper() in {"PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "COMSPEC", "PATHEXT"}}
    env.update(PYTHONPATH=str(REPO_ROOT), PYTHONUTF8="1", NABLA_ROOT=str(tmp_path), NABLA_NO_JOB="1")
    proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, encoding="utf-8", timeout=60, env=env, cwd=REPO_ROOT)
    assert proc.returncode == 0, proc.stderr
    lines = proc.stdout.strip().splitlines()
    assert lines[0].startswith("usage: nabla personal ")
    assert lines[-2] == "exit 0" and lines[-1] == "[]"
