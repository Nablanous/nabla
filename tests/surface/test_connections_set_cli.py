"""`nabla connections set <id> --memory none|read|write` - 이미 있는 연결의 기억 도구만 바꾸는 CLI(D175).

서버 없이 자기 `NABLA_ROOT`(= tmp)의 파일을 읽고 쓴다(`connections add` · `revoke` · `key` 와 같다). 실제 데이터 뿌리의 연결에는 닿지 않는다 - 모든 시험이 tmp 뿌리 위다.
저장소 쪽 약속(두 칸과 `updated_at` 만 바뀐다 · 같은 값이면 안 쓴다 · 잠금 · 감사)은 `tests/model/test_connection_set_memory.py` 가 잰다. 여기서는 명령의 모양,
`add --memory` 와 같은 뜻인지, 열쇠와 다른 칸이 그대로인지, 오류 문장과 종료 코드, 도움말을 잰다.
"""
from __future__ import annotations

import json
import re

import pytest

from backend import cli, connection_keys, tasks
from _paths import REPO_ROOT

CONN = "conn-a"
NOT_FOUND = "✗ Connection not found. See `nabla connections list` for the connections in this data folder\n"
GENERIC_FAILURE = "✗ Could not update the connection - check the data folder and try again\n"


@pytest.fixture
def root(tmp_path, monkeypatch):
    """tmp 데이터 뿌리 - `NABLA_ROOT` 하나로 storage · audit 가 같은 곳을 본다. `cli.main` 은 registry 폴더가 있어야 시작한다."""
    (tmp_path / "registry").mkdir()
    monkeypatch.setenv("NABLA_ROOT", str(tmp_path))
    return tmp_path


def _run(capsys, *argv):
    code = cli.main(list(argv))
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def _add(capsys, conn_id=CONN, *args):
    code, _out, err = _run(capsys, "connections", "add", conn_id, *args)
    assert code == 0, err


def _memory(conn_id=CONN) -> tuple[bool, bool]:
    can = tasks.get_connection(conn_id)["can"]
    return can["memory_read"], can["memory_write"]


def _without_clock(doc: dict) -> dict:
    return {k: v for k, v in doc.items() if k not in ("id", "created_at", "updated_at")}


def _help(capsys, *argv) -> str:
    with pytest.raises(SystemExit) as stop:
        cli.main(list(argv))
    assert stop.value.code == 0
    return capsys.readouterr().out


# ── 명령 ──────────────────────────────────────────────────────────────────
def test_set_turns_memory_to_read_write_and_none(root, capsys):
    _add(capsys, CONN, "--agent", "codex")
    assert _memory() == (True, True)
    assert _run(capsys, "connections", "set", CONN, "--memory", "none") == (0, f"updated connection {CONN}: memory none\n", "")
    assert _memory() == (False, False)
    assert _run(capsys, "connections", "set", CONN, "--memory", "read") == (0, f"updated connection {CONN}: memory read\n", "")
    assert _memory() == (True, False)
    assert _run(capsys, "connections", "set", CONN, "--memory", "write") == (0, f"updated connection {CONN}: memory write\n", "")
    assert _memory() == (True, True)
    assert _run(capsys, "connections", "set", CONN, "--memory", "none") == (0, f"updated connection {CONN}: memory none\n", "")
    assert _memory() == (False, False)
    code, out, _err = _run(capsys, "connections", "list", "--json")
    assert code == 0 and json.loads(out)[0]["can"]["memory_read"] is False


def test_setting_the_value_it_already_has_says_so_and_exits_0(root, capsys):
    _add(capsys, CONN, "--agent", "codex", "--memory", "read")
    path = tasks.connection_path(CONN)
    before = path.read_bytes()
    assert _run(capsys, "connections", "set", CONN, "--memory", "read") == (
        0, f"connection {CONN} already has memory read; nothing changed\n", "")
    assert path.read_bytes() == before


@pytest.mark.parametrize("extra", [["--agent", "codex"], ["--kind", "personal", "--service", "grok-bot"], []],
                         ids=["delegating", "personal", "memory-only"])
@pytest.mark.parametrize("mode", ["read", "write"])
def test_set_makes_the_same_connection_as_creating_it_with_that_memory(root, capsys, extra, mode):
    """`add --memory X` 로 만든 연결과 `add --memory Y` 로 만들고 `set --memory X` 한 연결은 시각 말고 같다(기억 칸의 뜻이 한 표다)."""
    other = "write" if mode == "read" else "read"
    _add(capsys, "made-with", *extra, "--memory", mode)
    _add(capsys, "changed-to", *extra, "--memory", other)
    assert _memory("changed-to") != _memory("made-with")
    assert _run(capsys, "connections", "set", "changed-to", "--memory", mode)[0] == 0
    assert _without_clock(tasks.get_connection("changed-to")) == _without_clock(tasks.get_connection("made-with"))


@pytest.mark.parametrize("extra", [["--agent", "codex"], ["--kind", "personal", "--service", "grok-bot"]], ids=["delegating", "personal"])
def test_none_gives_the_same_connection_as_creating_it_without_memory(root, capsys, extra):
    _add(capsys, "made-without", *extra, "--memory", "none")
    _add(capsys, "changed-to-none", *extra, "--memory", "write")
    assert _run(capsys, "connections", "set", "changed-to-none", "--memory", "none")[0] == 0
    assert _without_clock(tasks.get_connection("changed-to-none")) == _without_clock(tasks.get_connection("made-without"))


def test_a_memory_only_connection_keeps_its_task_tools_off(root, capsys):
    """`set` 은 기억 칸만 바꾼다 - 기억만 쓰려고 만든 연결의 `delegate` 꺼짐을 켜지 않는다."""
    _add(capsys, "notes-bot", "--memory", "write")
    assert tasks.get_connection("notes-bot")["can"]["delegate"] is False
    for mode in ("none", "read", "write"):
        assert _run(capsys, "connections", "set", "notes-bot", "--memory", mode)[0] == 0
        assert tasks.get_connection("notes-bot")["can"]["delegate"] is False
    assert _memory("notes-bot") == (True, True)


def test_the_key_the_folders_the_agents_and_the_other_tools_stay_as_they_were(root, capsys, tmp_path):
    work = tmp_path / "work"
    work.mkdir()
    _add(capsys, CONN, "--agent", "codex", "--agent", "claude", "--team", "team-alpha", "--workspace-root", f"work={work}",
         "--max-permission", "edits", "--library", "--team-drafts", "--service", "claude")
    code, issued, _err = _run(capsys, "connections", "key", "issue", CONN)
    key = issued.strip()
    assert code == 0 and connection_keys.KEY_RE.fullmatch(key)
    key_store = connection_keys.store_path().read_bytes()
    _code, listed_before, _err = _run(capsys, "connections", "list")
    before = json.loads(_run(capsys, "connections", "list", "--json")[1])[0]

    assert _run(capsys, "connections", "set", CONN, "--memory", "write")[0] == 0

    after = json.loads(_run(capsys, "connections", "list", "--json")[1])[0]
    expected = json.loads(json.dumps(before))
    expected["can"].update(memory_read=True, memory_write=True)
    expected["updated_at"] = after["updated_at"]
    assert after == expected
    assert after["allow"] == before["allow"] and after["created_at"] == before["created_at"]
    assert connection_keys.store_path().read_bytes() == key_store            # 열쇠는 그대로 - 같은 열쇠가 여전히 이 연결을 연다
    assert connection_keys.verify(key)["id"] == CONN
    assert _run(capsys, "connections", "list")[1] == listed_before           # 사람이 읽는 목록(열쇠 줄 포함)도 그대로다


# ── 거절 ──────────────────────────────────────────────────────────────────
def test_an_unknown_or_malformed_name_exits_2_with_a_clear_line_and_creates_nothing(root, capsys):
    assert _run(capsys, "connections", "set", "nobody", "--memory", "read") == (2, "", NOT_FOUND)
    assert _run(capsys, "connections", "set", "Bad_ID", "--memory", "read") == (2, "", NOT_FOUND)
    assert _run(capsys, "connections", "set", "nul", "--memory", "read") == (2, "", NOT_FOUND)
    assert tasks.list_connections() == [] and not tasks.connection_path("nobody").exists()
    _add(capsys, CONN, "--agent", "codex")
    assert _run(capsys, "connections", "set", "conn-b", "--memory", "read") == (2, "", NOT_FOUND)    # 있는 연결은 이름이 정확히 같을 때만
    assert _memory() == (True, True)


def test_a_revoked_connection_exits_2_and_is_not_changed(root, capsys):
    _add(capsys, CONN, "--agent", "codex", "--memory", "read")
    tasks.revoke_connection(CONN)
    before = tasks.connection_path(CONN).read_bytes()
    assert _run(capsys, "connections", "set", CONN, "--memory", "write") == (
        2, "", "✗ This connection was revoked. Create a new connection with a different ID\n")
    assert tasks.connection_path(CONN).read_bytes() == before


def test_a_research_connection_exits_2_and_is_not_changed(root, capsys):
    _add(capsys, "research-scan-bot", "--research-scan")
    before = tasks.connection_path("research-scan-bot").read_bytes()
    for mode in ("none", "read", "write"):
        assert _run(capsys, "connections", "set", "research-scan-bot", "--memory", mode) == (
            2, "", "✗ A research connection stands alone and has no memory tools to change\n")
    assert tasks.connection_path("research-scan-bot").read_bytes() == before


@pytest.mark.parametrize("failure", [OSError("disk full at C:/private/place"), TimeoutError("lock held at C:/private/place")],
                         ids=["oserror", "timeout"])
def test_a_store_failure_prints_one_generic_line_without_paths(root, capsys, monkeypatch, failure):
    def broken(conn_id, mode):
        raise failure

    monkeypatch.setattr(tasks, "set_connection_memory", broken)
    assert _run(capsys, "connections", "set", CONN, "--memory", "read") == (2, "", GENERIC_FAILURE)


@pytest.mark.parametrize("argv", [
    ["connections", "set"],
    ["connections", "set", CONN],                                              # 무엇을 바꿀지가 없다
    ["connections", "set", "--memory", "read"],                                # 어느 연결인지가 없다
    ["connections", "set", CONN, "--memory"],
    ["connections", "set", CONN, "--memory", "all"],                           # 모르는 값
    ["connections", "set", CONN, "--memory", "READ"],
    ["connections", "set", CONN, "--memory", "read", "--library"],             # 이 명령은 기억만 바꾼다
], ids=lambda argv: " ".join(argv[2:]) or "bare")
def test_set_needs_an_id_and_a_known_memory_value(root, capsys, argv):
    with pytest.raises(SystemExit) as stop:
        cli.main(argv)
    assert stop.value.code == 2
    assert capsys.readouterr().out == ""
    assert tasks.list_connections() == []


# ── 도움말 · 문서 ──────────────────────────────────────────────────────────
def test_the_help_names_set_and_its_three_values(root, capsys):
    flat = lambda text: re.sub(r"\s+", " ", text)   # noqa: E731 - argparse 가 줄을 접는다
    assert "list · add · set · revoke · key" in flat(_help(capsys, "--help"))
    connections = flat(_help(capsys, "connections", "--help"))
    assert "{list,add,set,revoke,key}" in connections
    assert "change the memory tools, chats, allowed agents or folders of an existing connection; nothing else about it changes" in connections
    set_help = flat(_help(capsys, "connections", "set", "--help"))
    assert "{" + ",".join(tasks.MEMORY_MODES) + "}" in re.sub(r"\s+", "", set_help)    # 파서의 선택지가 저장소의 표와 같은 값이다
    for text in ("Change the memory tools, chats, allowed agents or folders of an existing connection.",
                 "Nothing else about it changes: its key, teams and other tools stay as they are.",
                 "none turns the memory tools off", "read turns on memory_search and memory_read",
                 "write also turns on memory_write and memory_forget",
                 "the ID of an existing connection (see `nabla connections list`)",
                 "use the same NABLA_ROOT as the running server"):
        assert text in set_help
    assert "{none,read,write}" in re.sub(r"\s+", "", _help(capsys, "connections", "add", "--help"))    # `add` 도 none/read/write 선택을 받는다


def test_the_guides_describe_the_command():
    cli_guide = (REPO_ROOT / "docs" / "guide" / "cli.md").read_text(encoding="utf-8")
    memory_guide = (REPO_ROOT / "docs" / "guide" / "memory.md").read_text(encoding="utf-8")
    for guide in (cli_guide, memory_guide):
        assert "nabla connections set" in guide and "--memory none" in guide
    assert "list · add · set · revoke · key" in cli_guide
