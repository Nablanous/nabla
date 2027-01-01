"""`nabla memory graph` · `link` · `unlink`(D716) — 같은 REST 를 부르고, 글 · `--json` · 종료 코드가 계약대로인가.

가짜 클라이언트를 넣어 진짜 `nabla` 입구(`backend.cli.main`)로 부른다 — 서버 · 토큰 · 네트워크는 쓰지 않는다. 경계 · 중복 판정은 서버의 몫이라
여기서는 요청의 모양과 응답의 표시만 잰다(서버 쪽은 `tests/memory/test_db_memory_graph.py`).
"""
from __future__ import annotations

import json
import os
import subprocess
import sys

import pytest

from _paths import REPO_ROOT
from backend import cli, cli_api

A, B = "mem_" + "a" * 32, "mem_" + "b" * 32
LINK = {"id": "lnk_" + "1" * 32, "source": A, "target": B, "relation": "supports", "origin": "human", "created": True}
GRAPH = {"root": A, "depth": 1, "truncated": True,
         "nodes": [{"id": A, "hop": 0, "scope": "personal", "status": "confirmed", "body": "The deploy window opens on Friday."},
                   {"id": B, "hop": 1, "scope": "personal", "status": "inferred", "body": None}],
         "links": [LINK]}


class FakeClient:
    def __init__(self, reply=None, error=None):
        self.reply, self.error, self.calls, self.closed = reply, error, [], False

    def _go(self, *call):
        self.calls.append(call)
        if self.error is not None:
            raise self.error
        return self.reply

    def get(self, path):
        return self._go("GET", path)

    def post(self, path, body=None):
        return self._go("POST", path, body)

    def put(self, path, body):
        return self._go("PUT", path, body)

    def delete(self, path):
        return self._go("DELETE", path)

    def close(self):
        self.closed = True


@pytest.fixture
def client(monkeypatch):
    fake = FakeClient()
    monkeypatch.setattr(cli_api, "Client", lambda: fake)
    return fake


def test_graph_sends_the_filters_and_prints_nodes_links_and_the_more_line(client, capsys):
    client.reply = GRAPH
    assert cli.main(["memory", "graph", A, "--depth", "2", "--relation", "supports", "--relation", "part_of",
                     "--direction", "out", "--limit", "5", "--include-retired"]) == 0
    assert client.calls == [("GET", f"/api/memory/graph?id={A}&depth=2&direction=out&limit=5&relation=supports%2Cpart_of&include_retired=true")]
    out = capsys.readouterr().out
    assert out.splitlines()[0] == f"2 memories, 1 links within 1 step(s) of {A}"
    assert "The deploy window opens on Friday." in out and "(forgotten)" in out
    assert f"{A} -[supports]-> {B}  (human)" in out and "Raise --limit" in out and client.closed


def test_graph_json_is_the_server_reply(client, capsys):
    client.reply = GRAPH
    assert cli.main(["memory", "graph", A, "--json"]) == 0
    assert json.loads(capsys.readouterr().out) == GRAPH
    assert client.calls == [("GET", f"/api/memory/graph?id={A}&depth=1&direction=both&limit=50")]


def test_link_posts_the_pair_and_says_whether_it_was_new(client, capsys):
    client.reply = LINK
    assert cli.main(["memory", "link", A, B, "--relation", "supports"]) == 0
    assert client.calls == [("POST", "/api/memory/graph/links", {"source": A, "target": B, "relation": "supports"})]
    assert capsys.readouterr().out.strip() == f"linked {LINK['id']}: {A} -[supports]-> {B}"
    client.reply = {**LINK, "created": False}
    assert cli.main(["memory", "link", A, B]) == 0
    assert client.calls[-1][2]["relation"] == "related" and capsys.readouterr().out.startswith("already linked")


def test_auto_link_posts_only_the_source(client, capsys):
    client.reply = {"id": A, "links": []}
    assert cli.main(["memory", "link", A, "--auto"]) == 0
    assert client.calls == [("POST", "/api/memory/graph/links", {"source": A, "auto": True})]
    assert capsys.readouterr().out.strip() == "No similar memories to link."


@pytest.mark.parametrize("argv", [["memory", "link", A], ["memory", "link", A, B, "--auto"], ["memory"]])
def test_usage_errors_exit_2_without_calling_the_server(client, capsys, argv):
    assert cli.main(argv) == 2
    assert client.calls == [] and "✗" in capsys.readouterr().err


def test_unlink_quotes_the_id(client, capsys):
    client.reply = {"id": "lnk_x/y", "removed": True}
    assert cli.main(["memory", "unlink", "lnk_x/y"]) == 0
    assert client.calls == [("DELETE", "/api/memory/graph/links/lnk_x%2Fy")]
    assert capsys.readouterr().out.strip() == "removed lnk_x/y"


def test_capture_shows_and_switches_the_run_episode_setting(client, capsys):
    """`nabla memory capture [on|off]`(D717) — 설정 › Memory 의 REST 를 부른다. 없으면 읽기만, on · off 는 그 칸 하나만 보낸다."""
    client.reply = {"capture": True, "temporal": True}
    assert cli.main(["memory", "capture"]) == 0
    assert client.calls == [("GET", "/api/settings/memory")]
    assert capsys.readouterr().out.strip() == "Run episodes are saved to memory automatically: on"
    client.reply = {"capture": False}
    assert cli.main(["memory", "capture", "off"]) == 0
    assert client.calls[-1] == ("PUT", "/api/settings/memory", {"capture": False})
    assert capsys.readouterr().out.strip().endswith(": off")
    client.reply = {"capture": True}
    assert cli.main(["memory", "capture", "on", "--json"]) == 0
    assert client.calls[-1] == ("PUT", "/api/settings/memory", {"capture": True}) and json.loads(capsys.readouterr().out) == {"capture": True}


def test_capture_refuses_other_states(client, capsys):
    with pytest.raises(SystemExit) as stop:
        cli.main(["memory", "capture", "maybe"])
    assert stop.value.code == 2 and client.calls == []


def test_curator_shows_and_sets_the_agent_and_the_switch(client, capsys):
    """`nabla memory curator [on|off] [--agent ID]`(D718) — 같은 설정 REST. 고르기와 켜기를 한 저장에 실을 수 있고 `--agent ""` 는 비운다."""
    client.reply = {"curator": False, "curator_agent": None}
    assert cli.main(["memory", "curator"]) == 0
    assert client.calls == [("GET", "/api/settings/memory")]
    assert capsys.readouterr().out.strip() == "Run episodes are curated by an agent: off (no agent chosen)"
    client.reply = {"curator": True, "curator_agent": "claude"}
    assert cli.main(["memory", "curator", "on", "--agent", "claude"]) == 0
    assert client.calls[-1] == ("PUT", "/api/settings/memory", {"curator_agent": "claude", "curator": True})
    assert capsys.readouterr().out.strip() == "Run episodes are curated by an agent: on (agent: claude)"
    client.reply = {"curator": False, "curator_agent": None, "temporal": True}
    assert cli.main(["memory", "curator", "--agent", "", "--json"]) == 0
    assert client.calls[-1] == ("PUT", "/api/settings/memory", {"curator_agent": None})
    assert json.loads(capsys.readouterr().out) == {"curator": False, "curator_agent": None}


def test_captures_lists_the_queue_and_retries_one(client, capsys):
    cap = "cap_" + "1" * 32
    client.reply = {"curator": "claude", "counts": {"done": 2, "failed": 1},
                    "captures": [{"id": cap, "state": "failed", "reason": "unparsable", "run_id": "r1", "written": 0, "linked": 0}]}
    assert cli.main(["memory", "captures", "--state", "failed", "--limit", "5"]) == 0
    assert client.calls == [("GET", "/api/memory/captures?limit=5&state=failed")]
    out = capsys.readouterr().out.splitlines()
    assert out[0] == "Curator: claude · 2 done, 1 failed" and out[1] == f"  {cap}  failed (unparsable)  run r1  0 written · 0 linked"
    client.reply = {"id": cap, "state": "queued"}
    assert cli.main(["memory", "captures", "--retry", cap]) == 0
    assert client.calls[-1] == ("POST", f"/api/memory/captures/{cap}/retry", {})
    assert capsys.readouterr().out.strip() == f"{cap} is queued"
    with pytest.raises(SystemExit) as stop:
        cli.main(["memory", "captures", "--state", "maybe"])
    assert stop.value.code == 2


def test_notes_shows_sets_and_clears_the_folder(client, capsys, monkeypatch, tmp_path):
    """`nabla memory notes [FOLDER|off]`(D773) — 같은 설정 REST. 폴더는 이 명령을 부른 자리에서 푼 절대 경로로 보낸다."""
    client.reply = {"notes_folder": None, "notes": None}
    assert cli.main(["memory", "notes"]) == 0
    assert client.calls == [("GET", "/api/settings/memory")] and capsys.readouterr().out.strip() == "No notes folder"
    monkeypatch.chdir(tmp_path)
    vault = str(tmp_path / "Vault")
    client.reply = {"notes_folder": vault, "notes": {"name": "Vault", "count": 3, "state": "indexing"}}
    assert cli.main(["memory", "notes", "Vault"]) == 0
    assert client.calls[-1] == ("PUT", "/api/settings/memory", {"notes_folder": vault})
    assert capsys.readouterr().out.strip() == f"Notes folder: {vault} (3 notes, still indexing)"
    client.reply = {"notes_folder": vault, "notes": {"name": "Vault", "count": 0, "state": "missing"}, "temporal": True}
    assert cli.main(["memory", "notes"]) == 0
    assert capsys.readouterr().out.strip() == f"Notes folder: {vault} (not found)"
    assert cli.main(["memory", "notes", "off", "--json"]) == 0
    assert client.calls[-1] == ("PUT", "/api/settings/memory", {"notes_folder": None})
    assert json.loads(capsys.readouterr().out) == {"notes_folder": vault, "notes": client.reply["notes"]}


@pytest.mark.parametrize("error,code,text", [
    (cli_api.ServerUnavailable("Nabla server is not reachable at http://127.0.0.1:8000"), 2, "start Nabla first"),
    (cli_api.ApiError(404, "No link with that id"), 1, "No link with that id"),
])
def test_exit_codes(client, capsys, error, code, text):
    client.error = error
    assert cli.main(["memory", "unlink", "lnk_" + "1" * 32]) == code
    assert text in capsys.readouterr().err and client.closed


def test_memory_search_and_add_support_category_and_replaces(client, capsys):
    """`nabla memory search` · `nabla memory add` 가 `--category` 와 `--replaces` 를 같은 REST 로 보낸다."""
    old = "mem_" + "a" * 32
    new = "mem_" + "b" * 32
    client.reply = {"id": new, "scope": "personal", "status": "confirmed", "category": "decision", "replaces": old}
    assert cli.main(["memory", "add", "Use pnpm.", "--category", "decision", "--replaces", old]) == 0
    assert client.calls[-1] == ("POST", "/api/memory", {"scope": "personal", "body": "Use pnpm.", "kind": "semantic",
                                                        "category": "decision", "replaces": old})
    assert f"saved {new} (personal replacing {old})" in capsys.readouterr().out

    client.reply = {"mode": "keyword", "results": [{"id": new, "status": "confirmed", "category": "decision", "body": "Use pnpm."}]}
    assert cli.main(["memory", "search", "pnpm", "--category", "decision"]) == 0
    assert client.calls[-1] == ("GET", "/api/memory/search?limit=20&q=pnpm&category=decision")
    out = capsys.readouterr().out
    assert "confirmed · decision" in out and "Use pnpm." in out


def test_building_the_nabla_parser_reads_neither_the_http_client_nor_the_memory_store(tmp_path):
    """`nabla` 가 서브파서를 지을 때 `memory.graph_cli` 는 읽어도 HTTP(`cli_api`) · 기억 저장소 · 그래프 모듈은 읽지 않는다(G11)."""
    (tmp_path / "registry").mkdir()
    watched = ("backend.cli_api", "backend.memory.store", "backend.memory.graph", "backend.memory.graph_cli", "sqlalchemy")
    code = ("import sys\nfrom backend import cli\ncli.load_env = lambda *args, **kwargs: None\ntry:\n    cli.main(['memory', '--help'])\n"
            "except SystemExit as stop:\n    print('exit', stop.code)\n"
            f"print(sorted(m for m in {watched!r} if m in sys.modules))")
    env = {k: v for k, v in os.environ.items() if k.upper() in {
        "PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "COMSPEC", "PATHEXT", "PYTHON_KEYRING_BACKEND"}}
    env.update(PYTHONPATH=str(REPO_ROOT), PYTHONUTF8="1", NABLA_ROOT=str(tmp_path), NABLA_NO_JOB="1")
    proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, encoding="utf-8",
                          timeout=60, env=env, cwd=REPO_ROOT)
    assert proc.returncode == 0, proc.stderr
    lines = proc.stdout.strip().splitlines()
    assert lines[-2] == "exit 0" and lines[-1] == "['backend.memory.graph_cli']"
