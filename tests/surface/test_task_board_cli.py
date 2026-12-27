"""`nabla tasks` · `nabla tasks list` · `nabla tasks show`(D590) — 같은 REST 를 부르고, 글 · `--json` · 종료 코드가 계약대로인가.

가짜 클라이언트(`get` 하나)를 넣어 부른다 — 서버 · 토큰 · 네트워크는 쓰지 않는다. 파서는 `task_board_cli.add_parsers` 하나를 `nabla tasks` 와
`python -m backend.task_board_cli` 가 함께 쓰므로, 처리기(`task_board_cli.main`)에 더해 진짜 `nabla` 입구(`backend.cli.main`)도 같은 가짜 클라이언트로 잰다.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from types import SimpleNamespace

import pytest

from _paths import REPO_ROOT
from backend import cli, cli_api, task_board_cli


def _iso(seconds_ago: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - seconds_ago))


LIST = {
    "items": [
        {"ref": "run-r1", "kind": "team", "title": "Ship the release", "status": "waiting", "waiting_on": "permission",
         "assignee": {"kind": "team", "id": "review-crew", "name": "Review crew"}, "project": {"id": "0123456789abcdef", "name": "nabla-dev"},
         "updated_at": _iso(120)},
        {"ref": "task_" + "1" * 32, "kind": "personal", "title": "Fix the login race", "status": "failed", "waiting_on": None,
         "assignee": {"kind": "agent", "id": "codex", "name": "Codex"}, "project": None, "updated_at": _iso(7200)},
    ],
    "total": 2, "truncated": False, "facets": {},
}

DETAIL = {
    "ref": "run-r1", "kind": "team", "title": "Ship the release", "status": "failed", "waiting_on": None, "failure": "3 tests failed",
    "assignee": {"kind": "team", "id": "review-crew", "name": "Review crew"}, "project": {"id": "0123456789abcdef", "name": "nabla-dev"},
    "folder": {"name": "nabla-dev"}, "requester": {"kind": "you", "name": "You"}, "updated_at": _iso(60),
    "steps": [{"node": "builder", "role": "Builder", "agent": {"id": "codex", "name": "Codex"}, "status": "done", "error": None},
              {"node": "tester", "role": "Tester", "agent": {"id": "kimi", "name": "Kimi"}, "status": "failed", "error": "3 tests failed"}],
    "code": {"per_agent": [{"node": "tester", "role": "Tester", "status": "failed", "folder": None, "fallback": "could not create worktree"}],
             "integration": {"verdict": "fail", "unresolved": [{"checker": "checker", "reason": "Tests still fail"}], "verification_failed": True,
                             "deadlocked": []}},
    "result": {"available": True, "text": "The checks did not pass\n\nSee the log", "artifacts": ["patch.diff"]},
    "history": [{"run_id": "r1", "kind": "initial", "status": "failed", "at": _iso(600)},
                {"run_id": "r2", "kind": "retry", "status": "failed", "at": _iso(60)}],
    "retry": {"available": True, "run_id": "r2", "reason": None}, "waiting": None,
}


class FakeClient:
    def __init__(self, reply=None, error=None):
        self.reply, self.error, self.calls, self.closed = reply, error, [], False

    def get(self, path):
        self.calls.append(path)
        if self.error is not None:
            raise self.error
        return self.reply

    def close(self):
        self.closed = True


def _args(**kw):
    base = {"tasks_cmd": None, "kind": "all", "team": None, "project": None, "limit": 100, "json": False, "ref": None, "show_json": False,
            "scope": None, "org": None, "phase": None, "status": None, "assignee": None, "since": None, "cursor": None}
    return SimpleNamespace(**{**base, **kw})


def test_the_list_puts_in_progress_before_done_with_each_tasks_scope(capsys):
    # 전량 실행에서 수집과 실행이 한 시간 이상 벌어져도 같은 상대 시각을 확인한다.
    waiting, failed = LIST["items"]
    client = FakeClient({**LIST, "items": [{**waiting, "updated_at": _iso(120)}, {**failed, "updated_at": _iso(7200)}]})
    assert task_board_cli.main(_args(), client) == 0
    assert client.calls == ["/api/task-board?kind=all&limit=100"]
    out = capsys.readouterr().out.splitlines()
    # 옛 응답(`phase` 가 없는 줄)도 상태 낱말로 같은 묶음에 든다(D597)
    assert out[0] == "In progress · 1" and out[2] == "Done · 1"
    assert "Waiting for you (Permission)" in out[1] and "Team · Review crew" in out[1] and "Personal · nabla-dev" in out[1]
    assert out[1].rstrip().endswith("run-r1")
    assert "Failed" in out[3] and "Codex" in out[3] and "Personal · No project" in out[3] and "2h ago" in out[3]
    assert out[-1] == "2 tasks."


def test_filters_go_to_the_server_and_json_is_the_server_reply(capsys):
    client = FakeClient(LIST)
    assert task_board_cli.main(_args(kind="team", team="review-crew", project="none", limit=5, json=True), client) == 0
    assert client.calls == ["/api/task-board?kind=team&limit=5&team=review-crew&project=none"]
    assert json.loads(capsys.readouterr().out) == LIST


def test_show_prints_steps_code_result_history_and_the_retry_command(capsys):
    client = FakeClient(DETAIL)
    assert task_board_cli.main(_args(tasks_cmd="show", ref="run-r1"), client) == 0
    assert client.calls == ["/api/task-board/run-r1"]
    out = capsys.readouterr().out
    assert out.splitlines()[0] == "Ship the release"
    assert "Status     Failed — 3 tests failed" in out
    assert "Assignee   Team · Review crew" in out and "Project    nabla-dev" in out
    assert "  failed   Tester (Kimi) — 3 tests failed" in out
    assert "worked in the shared folder: could not create worktree" in out
    assert "Integration and checks · verdict fail · 1 unresolved check · checks did not pass" in out
    assert "Files: patch.diff" in out
    assert "first run" in out and "retry" in out
    assert out.rstrip().endswith("Retry: nabla resume r2")


def test_show_names_the_engine_agent_and_its_thread_for_a_chat_engine_run_request(capsys):
    """채팅 엔진의 실행 요청(D655)의 `From` 은 엔진 연결이 아니라 요청한 엔진 에이전트와 그 스레드의 제목이다(D657) - 화면의 `Requested` 와 같은 글이고 제목이
    없으면 `an engine thread` 다. 다른 맡긴 쪽은 이름 그대로다."""
    engine = {"kind": "engine", "id": "chat-engine", "name": "Claude", "agent": "basic:claudeAgent", "agent_name": "Claude",
              "thread_title": "Fix the login redirect"}
    for requester, want in ((engine, "From       Claude in Chat, in “Fix the login redirect”"),
                            ({**engine, "thread_title": None}, "From       Claude in Chat, in an engine thread"),
                            ({"kind": "connection", "id": "grok-bot", "name": "Grok Bot"}, "From       Grok Bot")):
        assert task_board_cli.main(_args(tasks_cmd="show", ref="run-r1"), FakeClient({**DETAIL, "requester": requester})) == 0
        assert want in capsys.readouterr().out.splitlines()


def test_show_quotes_the_ref_and_prints_json(capsys):
    client = FakeClient(DETAIL)
    assert task_board_cli.main(_args(tasks_cmd="show", ref="chat-a b", show_json=True), client) == 0
    assert client.calls == ["/api/task-board/chat-a%20b"]
    assert json.loads(capsys.readouterr().out)["ref"] == "run-r1"


@pytest.mark.parametrize(("error", "code", "text"), [
    (cli_api.ServerUnavailable("Nabla server is not reachable at http://127.0.0.1:8000"), 2, "start Nabla first"),
    (cli_api.ApiError(404, "Task not found"), 1, "Task not found"),
])
def test_exit_codes(capsys, error, code, text):
    assert task_board_cli.main(_args(tasks_cmd="show", ref="run-x"), FakeClient(error=error)) == code
    assert text in capsys.readouterr().err


def test_an_empty_board_says_so(capsys):
    assert task_board_cli.main(_args(), FakeClient({"items": [], "total": 0})) == 0
    assert capsys.readouterr().out.strip() == "No tasks yet. Work you give to agents and teams shows up here."


# ── D597: 두 묶음 · 범위 칸 · `nabla tasks` 와 `python -m backend.task_board_cli` 의 거름 ──────────────────
CONTRACT = {
    "schema": "nabla.task_board/1", "total": 3, "truncated": True, "next_cursor": "eyJ2IjoxfQ",
    "items": [
        {"ref": "run-r9", "kind": "team", "title": "Review the release notes", "status": "running", "waiting_on": None, "phase": "in_progress", "outcome": None,
         "assignee": {"kind": "team", "id": "review-crew", "name": "Review crew"}, "project": {"id": "0123456789abcdef", "name": "acme-site"},
         "scope": {"kind": "workspace", "org": {"id": "org_" + "a" * 32, "name": "Acme"}, "workspace": {"id": "ws_" + "b" * 32, "name": "Acme"}},
         "updated_at": _iso(30)},
        {"ref": "task_" + "2" * 32, "kind": "personal", "title": "Old request", "status": "withdrawn", "waiting_on": None, "phase": "done", "outcome": "expired",
         "assignee": {"kind": "agent", "id": "codex", "name": "Codex"}, "project": None, "scope": {"kind": "personal"}, "updated_at": _iso(9000)},
    ],
    "facets": {},
}


def test_the_list_names_the_organization_says_expired_and_offers_the_next_page(capsys):
    assert task_board_cli.main(_args(), FakeClient(CONTRACT)) == 0
    out = capsys.readouterr().out.splitlines()
    assert out[0] == "In progress · 1" and "Acme · acme-site" in out[1] and "Running" in out[1]
    assert out[2] == "Done · 1" and "Expired" in out[3] and "Withdrawn" not in out[3]       # 만료는 성공도 철회도 아닌 그 낱말이다
    assert out[-2] == "Showing 2 of 3 tasks." and out[-1] == "More: nabla tasks list --cursor eyJ2IjoxfQ"


def test_the_next_page_command_keeps_the_filters_of_this_page(capsys):
    # 커서는 거름과 묶이지 않는다 - 다음 쪽 명령이 거름을 빼면 다른 목록의 다음 쪽이 된다
    args = task_board_cli.parser().parse_args(["list", "--kind", "team", "--phase", "done", "--assignee", "team:review-crew", "--limit", "2"])
    assert task_board_cli.main(args, FakeClient(CONTRACT)) == 0
    more = capsys.readouterr().out.splitlines()[-1]
    assert more == "More: nabla tasks list --kind team --phase done --assignee team:review-crew --limit 2 --cursor eyJ2IjoxfQ"
    assert task_board_cli.parser().parse_args(more.split()[3:]).kind == "team"          # 호환 입구도 `list` 부터 그대로 다시 먹는다
    assert task_board_cli.next_page({"project": "it's"}, "c") == "nabla tasks list --project 'it'\"'\"'s' --cursor c"


def test_the_module_cli_sends_the_contract_filters_to_the_server(capsys):
    client = FakeClient(CONTRACT)
    args = task_board_cli.parser().parse_args(["list", "--scope", "workspace", "--org", "org_" + "a" * 32, "--phase", "done",
                                               "--status", "failed,stopped", "--assignee", "team:review-crew", "--since", "2026-11-07T00:00:00Z",
                                               "--cursor", "eyJ2IjoxfQ", "--limit", "5", "--json"])
    assert task_board_cli.main(args, client) == 0
    assert client.calls == ["/api/task-board?kind=all&limit=5&scope=workspace&org=org_" + "a" * 32
                            + "&phase=done&status=failed%2Cstopped&assignee=team%3Areview-crew&since=2026-11-07T00%3A00%3A00Z&cursor=eyJ2IjoxfQ"]
    assert json.loads(capsys.readouterr().out)["schema"] == "nabla.task_board/1"


def test_flags_before_the_list_command_are_kept(capsys):
    client = FakeClient(CONTRACT)
    assert task_board_cli.main(task_board_cli.parser().parse_args(["--phase", "done", "list"]), client) == 0
    assert client.calls == ["/api/task-board?kind=all&limit=100&phase=done"]
    capsys.readouterr()
    assert task_board_cli.main(task_board_cli.parser().parse_args(["show", "run-r9", "--json"]), FakeClient(DETAIL)) == 0


# ── 공개 명령 `nabla tasks`: 같은 파서(`add_parsers`)라 D597 의 거름 · 쪽 커서를 받는다 ─────────────────────
ORG = "org_" + "a" * 32
CONTRACT_ARGS = ["--scope", "workspace", "--org", ORG, "--phase", "done", "--status", "failed,stopped", "--assignee", "team:review-crew",
                 "--since", "2026-11-07T00:00:00Z", "--cursor", "eyJ2IjoxfQ", "--limit", "5"]
CONTRACT_QUERY = ("/api/task-board?kind=all&limit=5&scope=workspace&org=" + ORG
                  + "&phase=done&status=failed%2Cstopped&assignee=team%3Areview-crew&since=2026-11-07T00%3A00%3A00Z&cursor=eyJ2IjoxfQ")


@pytest.fixture
def nabla_client(monkeypatch):
    """진짜 `nabla` 입구(`cli.main`)의 처리기가 만드는 클라이언트 자리에 가짜를 넣는다 - 자기가 만든 클라이언트를 닫는지도 본다."""
    client = FakeClient(CONTRACT)
    monkeypatch.setattr(cli_api, "Client", lambda: client)
    return client


def test_nabla_tasks_takes_the_contract_filters_and_the_cursor(nabla_client, capsys):
    # 하위 명령이 없어도, `list` 뒤에 주어도, `list` 앞뒤로 나눠 주어도 같은 질의다
    for argv in (["tasks", *CONTRACT_ARGS, "--json"], ["tasks", "list", *CONTRACT_ARGS, "--json"],
                 ["tasks", *CONTRACT_ARGS[:4], "list", *CONTRACT_ARGS[4:], "--json"]):
        assert cli.main(argv) == 0
        assert json.loads(capsys.readouterr().out)["schema"] == "nabla.task_board/1"
    assert nabla_client.calls == [CONTRACT_QUERY] * 3 and nabla_client.closed


def test_the_more_line_is_a_nabla_command_that_reads_the_next_page(nabla_client, capsys):
    assert cli.main(["tasks", "--kind", "team", "--phase", "done", "--assignee", "team:review-crew", "--limit", "2"]) == 0
    more = capsys.readouterr().out.splitlines()[-1]
    assert more == "More: nabla tasks list --kind team --phase done --assignee team:review-crew --limit 2 --cursor eyJ2IjoxfQ"
    assert cli.main(more.split()[2:]) == 0                          # 안내 줄을 그대로 치면 같은 거름의 다음 쪽이다
    first, second = nabla_client.calls
    assert first == "/api/task-board?kind=team&limit=2&phase=done&assignee=team%3Areview-crew" and second == first + "&cursor=eyJ2IjoxfQ"


def test_nabla_tasks_show_reads_one_task(monkeypatch, capsys):
    client = FakeClient(DETAIL)
    monkeypatch.setattr(cli_api, "Client", lambda: client)
    assert cli.main(["tasks", "show", "run-r1", "--json"]) == 0
    assert client.calls == ["/api/task-board/run-r1"] and json.loads(capsys.readouterr().out)["ref"] == "run-r1" and client.closed


def test_building_the_nabla_parser_reads_neither_the_http_client_nor_the_board(tmp_path):
    """`nabla` 가 서브파서를 지을 때 `task_board_cli` 는 읽어도 HTTP(`cli_api`) · 보드 서비스 모듈은 읽지 않는다(G11)."""
    (tmp_path / "registry").mkdir()
    code = ("import sys\nfrom backend import cli\ncli.load_env = lambda *args, **kwargs: None\ntry:\n    cli.main(['tasks', '--help'])\n"
            "except SystemExit as stop:\n    print('exit', stop.code)\n"
            "print(sorted(m for m in ('backend.cli_api', 'backend.task_board', 'backend.task_board_api', 'backend.task_board_cli') "
            "if m in sys.modules))")
    env = {k: v for k, v in os.environ.items() if k.upper() in {
        "PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "COMSPEC", "PATHEXT", "PYTHON_KEYRING_BACKEND"}}
    env.update(PYTHONPATH=str(REPO_ROOT), PYTHONUTF8="1", NABLA_ROOT=str(tmp_path), NABLA_NO_JOB="1")
    proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, encoding="utf-8",
                          timeout=60, env=env, cwd=REPO_ROOT)
    assert proc.returncode == 0, proc.stderr
    lines = proc.stdout.strip().splitlines()
    # 보드 CLI 가 읽혔다는 것은 파서를 실제로 지었다는 뜻이다 - 시험이 헛돌지 않는다
    assert lines[-2] == "exit 0" and lines[-1] == "['backend.task_board_cli']"
