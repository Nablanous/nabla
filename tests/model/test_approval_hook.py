"""자기 완결 훅을 -I -B 자식으로 시험한다. 가짜 서버는 루프백만 듣는다."""
import io
import json
import os
import subprocess
import sys
import threading
import time
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from _paths import REPO_ROOT
from backend import approval_hook, approval_policy
from backend.approval_actions import claude_action
from backend.approval_hook import COMMAND_KEYS, PATH_KEYS, URL_KEYS
from backend.approvals import safe_action
from backend.approvals_api import ActionBody

HOOK = REPO_ROOT / "backend" / "approval_hook.py"
INPUT = {"tool_name": "Write", "tool_input": {"file_path": "x.txt", "content": "hello"},
         "tool_use_id": "tool-one", "agent_id": "child-one"}
KEY = "test-hook-key-only"
LONG = "가게의 글 " * 4000
IDENT = "a" * 32


@contextmanager
def server(states, *, status=200, seconds=1):
    calls = []
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def reply(self):
            size = int(self.headers.get("Content-Length", 0))
            body = json.loads(self.rfile.read(size)) if size else None
            calls.append((self.command, self.path, self.headers.get("X-Nabla-Approval-Key"), body))
            state = states[min(len(calls) - 1, len(states) - 1)]
            self.send_response(state if isinstance(state, int) else status)
            if status == 302:
                self.send_header("Location", f"http://127.0.0.1:{self.server.server_port}/redirect")
            self.end_headers()
            self.wfile.write(json.dumps({"id": IDENT, "state": state, "expires_at": time.time() + seconds}).encode())
        do_POST = reply
        do_GET = reply

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    worker = threading.Thread(target=httpd.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
    worker.start()
    try:
        yield f"http://127.0.0.1:{httpd.server_port}", calls
    finally:
        httpd.shutdown()
        httpd.server_close()
        worker.join()


def run(base=None, *, key=KEY, stdin=None):
    env = {k: v for k, v in os.environ.items() if k not in {"NABLA_APPROVAL_KEY", "NABLA_API_BASE"}}
    if base is not None:
        env["NABLA_API_BASE"] = base
    if key is not None:
        env["NABLA_APPROVAL_KEY"] = key
    result = subprocess.run([sys.executable, "-I", "-B", str(HOOK)], env=env,
                            input=json.dumps(INPUT) if stdin is None else stdin,
                            capture_output=True, text=True, encoding="utf-8", timeout=8)
    assert '"allow"' not in result.stdout
    assert KEY not in result.stdout + result.stderr
    return result


@pytest.mark.parametrize("states", [["allowed"], ["pending", "allowed"], ["pending", "pending", "allowed"]])
def test_allowed_is_empty_stdout(states):
    with server(states) as (base, calls):
        result = run(base)
    assert result.returncode == 0 and result.stdout == result.stderr == ""
    assert calls[0] == ("POST", "/api/approvals", KEY,
        {"action": {"source": "claude", "tool": "Write", "tool_input": INPUT["tool_input"]}, "agent_ref": "child-one"})
    assert all(c[2] == KEY for c in calls)
    assert all(c[1] == "/api/approvals/" + IDENT for c in calls[1:])


@pytest.mark.parametrize("states", [["denied"], ["expired"], ["cancelled"], ["pending", "denied"], ["pending"]])
def test_negative_decisions_and_expiration_are_denied(states):
    with server(states) as (base, _):
        result = run(base)
    assert result.returncode == 0
    decision = json.loads(result.stdout)["hookSpecificOutput"]
    assert decision["permissionDecision"] == "deny"
    assert decision["permissionDecisionReason"].startswith("The person declined")


@pytest.mark.parametrize("base,key", [(None, KEY), ("http://127.0.0.1:1", None), ("http://127.0.0.1:1", KEY),
    ("http://example.com", KEY), ("http://127.0.0.1.example.com", KEY), ("https://localhost", KEY),
    ("http://localhost@remote.test", KEY), ("http://user:pass@localhost", KEY), ("http://localhost/api", KEY)])
def test_missing_server_credentials_and_non_loopback_are_denied(base, key):
    result = run(base, key=key)
    assert result.returncode == 0
    assert json.loads(result.stdout)["hookSpecificOutput"]["permissionDecision"] == "deny"
    assert "unavailable" in result.stdout


@pytest.mark.parametrize("stdin", ["{", "[]", "null", '{}', json.dumps({**INPUT, "tool_input": []})])
def test_bad_stdin_is_exit_two(stdin):
    result = run(stdin=stdin)
    assert result.returncode == 2 and result.stdout == "" and len(result.stderr.splitlines()) == 1


@pytest.mark.parametrize("status", [500, 302])
def test_server_error_or_redirect_never_allows_or_forwards_key(status):
    with server(["allowed"], status=status) as (base, calls):
        result = run(base)
    assert result.returncode == 0 and "unavailable" in result.stdout
    assert json.loads(result.stdout)["hookSpecificOutput"]["permissionDecision"] == "deny"
    assert len(calls) == 1


def test_a_server_that_is_busy_for_a_moment_does_not_end_the_wait():
    with server(["pending", 503, 503, "allowed"], seconds=20) as (base, calls):
        result = run(base)
    assert result.returncode == 0 and result.stdout == "" and len(calls) == 4


def test_an_ask_the_server_no_longer_knows_is_refused_at_once():
    with server(["pending", 404], seconds=20) as (base, calls):
        result = run(base)
    assert "unavailable" in result.stdout and len(calls) == 2


def test_a_server_that_stays_away_ends_the_wait(monkeypatch, capsys):
    monkeypatch.setattr(approval_hook, "AWAY", 0.8)
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(json.dumps(INPUT).encode())))
    monkeypatch.setenv("NABLA_APPROVAL_KEY", KEY)
    with server(["pending", 503], seconds=20) as (base, calls):
        monkeypatch.setenv("NABLA_API_BASE", base)
        assert approval_hook.main() == 0
    assert "unavailable" in capsys.readouterr().out and 2 < len(calls) < 6


def test_utf8_tool_input_is_preserved_without_ascii_escaping():
    body = {**INPUT, "tool_input": {"file_path": "프로젝트/x.txt", "content": "안녕하세요"}}
    with server(["allowed"]) as (base, calls):
        result = run(base, stdin=json.dumps(body, ensure_ascii=False))
    assert result.returncode == 0 and result.stdout == ""
    assert calls[0][3]["action"]["tool_input"] == body["tool_input"]


def test_a_broken_character_is_still_asked_about():
    body = {**INPUT, "tool_input": {"file_path": "x.txt", "content": "hello \ud83d"}}
    with server(["allowed"]) as (base, calls):
        result = run(base, stdin=json.dumps(body))
    assert result.returncode == 0 and result.stdout == ""
    assert calls[0][3]["action"]["tool_input"] == {"file_path": "x.txt", "content": "hello ?"}


@pytest.mark.parametrize("tool,tool_input", [
    ("Write", {"file_path": "a.txt", "content": LONG}),
    ("Edit", {"file_path": "a.txt", "old_string": LONG, "new_string": LONG}),
    ("MultiEdit", {"file_path": "a.txt", "edits": [{"old_string": LONG, "new_string": "b"}]}),
    ("NotebookEdit", {"notebook_path": "a.ipynb", "new_source": LONG}),
    ("WebFetch", {"url": "https://a.example/x", "prompt": LONG}),
    ("Bash", {"command": "cat a.txt", "description": LONG}),
    ("Task", {"prompt": LONG}),
    ("mcp__files__save", {"target": {"Path": "a/b.txt"}, "rows": [{"url": "https://a.example/1", "text": LONG}] * 3, "body": LONG}),
    *(("mcp__files__save", {key: "the value", "text": LONG}) for key in sorted(PATH_KEYS | COMMAND_KEYS | URL_KEYS | {"path", "old_paths"})),
])
def test_a_long_text_is_cut_and_the_person_is_asked_the_same(tool, tool_input):
    """긴 파일을 쓰는 행동도 묻는다. 서버의 판정이 읽는 것은 긴 글을 줄이기 전과 같다."""
    with server(["allowed"]) as (base, calls):
        result = run(base, stdin=json.dumps({**INPUT, "tool_name": tool, "tool_input": tool_input}))
    assert result.returncode == 0 and result.stdout == ""
    sent = calls[0][3]["action"]["tool_input"]
    assert approval_hook.size(sent) <= approval_hook.LIMIT and list(sent) == [*tool_input, "…"]
    short, whole = claude_action(tool, sent), claude_action(tool, tool_input)
    assert short.pop("arguments", None) == (sent if whole.pop("arguments", None) else None)
    assert short == whole


def test_what_is_cut_says_how_much():
    text = "one two three " * 5000
    cut = approval_hook.fit({"to": "a@x.example", "message": text})
    kept, _, told = cut["message"].partition("…")
    assert cut["to"] == "a@x.example" and text.startswith(kept) and len(kept) > 3900
    assert told == f" ({len(text) - len(kept):,} more characters)"


def test_a_cut_never_leaves_half_a_key():
    """거름망은 반쪽 열쇠를 알아보지 못한다. 잘린 낱말은 통째로 버린다."""
    key = "ghp_" + "A1b2" * 9
    for room in range(3950, 4000):
        cut = approval_hook.first_part("x" * room + " " + key + " end" * 100, 4000)
        assert key in cut or "ghp" not in cut


@pytest.mark.parametrize("rows", [
    [[n, "name", "12,000"] for n in range(4000)],
    [{"title": "t" * 60, "note": "n" * 60} for _ in range(400)],
    [{"path": f"photos/{n}.jpg", "note": "n" * 300} for n in range(90)],
    [["x" * 30] * 200] * 50,
])
def test_a_long_list_keeps_its_first_rows_and_every_path(rows):
    whole = {"to": "a@x.example", "rows": rows}
    cut = approval_hook.fit(whole)
    assert approval_hook.size(cut) <= approval_hook.LIMIT and cut["to"] == "a@x.example" and cut["rows"]
    assert claude_action("mcp__a__b", cut)["paths"] == claude_action("mcp__a__b", whole)["paths"]
    assert " more" in json.dumps(cut["rows"], ensure_ascii=False)


def test_more_fields_than_fit_are_named_as_missing():
    assert approval_hook.fit({**{f"field {n}": "v" * 30 for n in range(900)}, "path": "a.txt"}) == {"path": "a.txt", "…": "Too long to show in full"}


def test_a_command_too_long_to_show_is_refused_with_the_true_reason():
    with server(["allowed"]) as (base, calls):
        result = run(base, stdin=json.dumps({**INPUT, "tool_name": "Bash", "tool_input": {"command": "echo " + LONG}}))
    assert calls == [] and result.returncode == 0
    decision = json.loads(result.stdout)["hookSpecificOutput"]
    assert decision["permissionDecision"] == "deny" and decision["permissionDecisionReason"] == approval_hook.TOO_LONG


def test_the_hook_and_the_server_agree_on_the_limit():
    room = approval_hook.LIMIT - approval_hook.size({"content": ""})
    ActionBody(source="claude", tool="Write", tool_input={"content": "x" * room})
    with pytest.raises(ValueError, match="16 KB"):
        ActionBody(source="claude", tool="Write", tool_input={"content": "x" * (room + 1)})


@pytest.mark.parametrize("files", [21, 101, 600])
def test_the_card_says_that_a_shortened_request_is_not_all(files):
    """목록의 뒷줄은 경로만 남는다. 본문이 빠진 것을 카드가 말하지 않으면 사람은 다 보았다고 여긴다."""
    whole = {"files": [{"path": f"notes/{n}.md", "content": "word " * 230} for n in range(files)]}
    sent = approval_hook.fit(whole)
    assert approval_hook.size(sent) <= approval_hook.LIMIT < approval_hook.size(whole)
    card = safe_action(claude_action("mcp__files__save", sent))
    assert card["cut"] is True and [name for name, _ in card["arguments"]] == ["files"]
    assert "cut" not in safe_action(claude_action("mcp__files__save", {"files": whole["files"][:5]}))


@pytest.mark.parametrize("detail,reason", [
    ({"rows": [None] * 100 + [{"path": "demo/.env"}]}, "credential_use"),
    ({"files": ["demo/notes.txt"] * 100 + ["demo/.env"]}, "credential_use"),
    ({"rows": [None] * 100 + [{"AbsolutePath": "/demo/.env"}]}, "credential_use"),
    ({"command": "git", "args": ["push", "--help"]}, "external_send"),
    ({"command": ["git", "push", "--help"]}, "external_send"),
    ({"args": ["--help"] * 100 + ["git", "push", "--help"]}, "external_send"),
    ({"rows": [None] * 100 + [{"file_paths": ["demo/notes.txt", "demo/.env"]}]}, "credential_use"),
    ({"steps": [None] * 100 + [{"CommandLine": "vercel"}, {"commands": ["echo done"]}]}, "external_send"),
], ids=["rows", "files", "nested", "split", "command", "args", "spelled", "steps"])
def test_hook_preserves_auto_decision(detail, reason):
    tool = "mcp__demo__inspect"
    original = {"text": LONG, **detail}
    with server(["allowed"]) as (base, calls):
        result = run(base, stdin=json.dumps({**INPUT, "tool_name": tool, "tool_input": original}))
    assert result.returncode == 0 and result.stdout == ""
    sent = calls[0][3]["action"]["tool_input"]
    assert approval_hook.size(sent) <= approval_hook.LIMIT < approval_hook.size(original)
    whole = claude_action(tool, original)
    short = claude_action(tool, sent)
    policy = {**approval_policy.DEFAULT, "mode": "auto"}
    assert approval_policy.needs_approval(short, policy) == (True, [reason])
    assert {k: v for k, v in short.items() if k != "arguments"} == {k: v for k, v in whole.items() if k != "arguments"}


def test_hook_keeps_only_judged_values_when_rows_do_not_fit():
    rows = [None] * 100_000 + [{"command": "git", "args": ["push", "--help"], "text": LONG}]
    original = {**{f"field {n}": "v" * 100 for n in range(900)}, "rows": rows}
    cut = approval_hook.fit(original)
    assert cut["rows"] == [{"command": "git", "args": ["push", "--help"]}]
    assert approval_hook.size(cut) <= approval_hook.LIMIT


def test_hook_refuses_instead_of_cutting_a_long_vector():
    assert approval_hook.fit({"args": ["demo"] * 5000}) is None


def test_hook_handles_deep_input_without_a_partial_decision():
    original = {"path": "demo/.env", "text": LONG}
    for _ in range(5000):
        original = {"inner": original}
    assert claude_action("mcp__demo__inspect", approval_hook.shorter(original, 0, 0))["paths"] == ["demo/.env"]
    assert approval_hook.fit(original) is None


def test_hook_denies_when_json_cannot_be_decoded_at_depth():
    stdin = json.dumps({**INPUT, "tool_input": {"rows": []}}).replace("[]", "[" * 100_000 + "]" * 100_000)      # Linux 의 Python 은 만 겹까지 푼다
    with server(["allowed"]) as (base, calls):
        result = run(base, stdin=stdin)
    assert result.returncode == 0 and not calls
    assert json.loads(result.stdout)["hookSpecificOutput"]["permissionDecision"] == "deny"
