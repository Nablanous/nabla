"""Antigravity 단계의 기억 다리(D799) — 호출마다 짓고 지우는 폴더의 설정 하나로 붙는다. CLI 는 띄우지 않고 어댑터가 넘기는 것만 잰다.

실제 CLI 가 그 폴더를 읽고 도구를 부르는지는 agy 1.6.3 의 실측(`docs/decisions/d799-antigravity-and-api-models-look-up-memories.md`)이 갖는다.
"""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from backend import _winexec
from backend.executor.adapters import antigravity_cli as agy
from backend.executor.adapters.cli_common import ProcResult

KEY = "memkey-fixture-0123456789abcdefghijklmnopqrstuv"
BRIDGE = {"name": "nabla-memory", "command": "C:/py/python.exe", "args": ["-I", "C:/nabla/bridge.py"], "env": {"NABLA_MEMORY_KEY": KEY}}
OWN_SERVER = agy._own_server                # conftest 가 시험마다 봉인하기 전의 진짜
ANSWER = ProcResult(0, json.dumps({"status": "SUCCESS", "response": "Answer"}), "", .1)


@pytest.fixture
def ran(monkeypatch, tmp_path):
    """`ran(노드 …)` — 호출 하나를 돌리고 명령과, 그 순간 폴더에 있던 설정을 준다."""
    monkeypatch.setattr(agy, "isolated_antigravity_home", lambda **_kw: tmp_path / "home")
    monkeypatch.setattr(agy.tempfile, "tempdir", str(tmp_path))
    seen = SimpleNamespace(args=None, config=None, input=None)

    def run(prompt="q", *, fails=None, resume=None, **node):
        async def cli(args, **kw):
            seen.args, seen.input = args, kw["input_text"]
            files = list(tmp_path.glob("nabla-agy-*/.agents/*"))
            seen.config = json.loads(files[0].read_text(encoding="utf-8")) if files else None
            if fails:
                raise fails
            return ANSWER

        monkeypatch.setattr(agy, "run_cli", cli)
        adapter = agy.AntigravityCLIAdapter({"id": "antigravity", "command": "agy"})
        (tmp_path / "work").mkdir(exist_ok=True)
        call = adapter.call(prompt, {"id": "n", "harness_mode": "inherit", **node}, tmp_path / "work", resume_token=resume, permission="plan")
        return asyncio.run(call), seen

    return run


def _dirs(args):
    return [args[i + 1] for i, arg in enumerate(args) if arg == "--add-dir"]


@pytest.mark.parametrize("mode", ["inherit", "isolated"])
def test_the_bridge_arrives_in_a_folder_of_its_own_that_is_gone_after_the_call(ran, tmp_path, mode):
    result, seen = ran(_memory_mcp=BRIDGE, harness_mode=mode)
    work, memory = _dirs(seen.args)
    assert result.ok and Path(work) == (tmp_path / "work").resolve() and Path(memory).parent == tmp_path and "--no-server" in seen.args
    [(name, server)] = seen.config["mcpServers"].items()
    assert name == "nabla-memory" and {k: server[k] for k in ("command", "args", "env")} == {k: BRIDGE[k] for k in ("command", "args", "env")}
    assert [tool for tool, how in server["tools"].items() if how == {"eager": True}] == ["memory_search", "memory_read"]
    assert not Path(memory).exists() and list((tmp_path / "work").iterdir()) == []   # 열쇠가 든 파일이 남지 않고, 작업 폴더에는 쓰지 않았다
    assert KEY not in json.dumps(seen.args)


@pytest.mark.parametrize("failure", [asyncio.CancelledError(), OSError("agy is gone")])
def test_a_call_that_ends_early_leaves_no_folder_either(ran, tmp_path, failure):
    with pytest.raises(type(failure)):
        ran(_memory_mcp=BRIDGE, fails=failure)
    assert list(tmp_path.glob("nabla-agy-*")) == []


def test_a_call_without_the_bridge_is_the_command_it_always_was(ran, tmp_path):
    _, seen = ran()
    assert seen.config is None and "--no-server" not in seen.args and _dirs(seen.args) == [str((tmp_path / "work").resolve())]


def test_a_long_prompt_and_a_continued_conversation_keep_the_bridge(ran, monkeypatch):
    monkeypatch.setattr(_winexec, "WINDOWS", True)
    _, seen = ran("긴 글 " * 12000, _memory_mcp=BRIDGE, resume="conv-1", memory="session",
                  _engine={"resume": {"args": ["--conversation", "{session}", "-p", "{prompt}"]}})
    assert "-p" not in seen.args and json.loads(seen.input)["message"]["content"].startswith("긴 글") and seen.config["mcpServers"]
    assert seen.args[seen.args.index("--conversation") + 1] == "conv-1" and len(_dirs(seen.args)) == 2 and "--no-server" in seen.args


# ── 이 판이 다리를 받는가 ─────────────────────────────────────────────
@pytest.fixture
def program(monkeypatch, tmp_path):
    """`agy` 자리의 파일과, 그 파일의 `--help` 가 낼 글. 본 횟수를 센다."""
    path = tmp_path / "agy.exe"
    path.write_text("1.6.3", encoding="utf-8")
    state = SimpleNamespace(path=path, help="  --no-server   Run without the shared server", asked=0)

    def help_text(args, **_kw):
        state.asked += 1
        assert args == [str(path), "--help"]
        if isinstance(state.help, Exception):
            raise state.help
        return ProcResult(0, "", state.help, .1)                                     # 실제 CLI(1.6.3)처럼 도움말은 stderr 로 온다

    monkeypatch.setattr(agy, "run_sync", help_text)
    monkeypatch.setattr(agy, "_own_server", OWN_SERVER)
    monkeypatch.setattr(agy.hostpath, "which", lambda _name: str(path))
    agy._own_server.cache_clear()
    yield state
    agy._own_server.cache_clear()


def _takes():
    return agy.AntigravityCLIAdapter({"id": "antigravity", "command": "agy"}).takes_lookup({"id": "n"})


def test_a_version_that_can_run_on_its_own_gets_the_bridge_and_is_asked_once(program):
    assert _takes() and _takes() and program.asked == 1
    program.path.write_text("1.5.31 is older", encoding="utf-8")                     # 다른 판이 깔렸다
    program.help = "  --add-dir   Add a folder"
    assert not _takes() and not _takes() and program.asked == 2


def test_a_program_that_did_not_start_is_asked_again_next_time(program):
    program.help = OSError("busy")
    assert not _takes()
    program.help = "--no-server"
    assert _takes()


def test_without_the_program_there_is_no_bridge(program, monkeypatch, tmp_path):
    monkeypatch.setattr(agy.hostpath, "which", lambda _name: None)
    monkeypatch.chdir(tmp_path)
    program.path.unlink()
    assert not _takes() and program.asked == 0


# ── 화면에 보이는 이름 ──────────────────────────────────────────────
@pytest.mark.parametrize("name, params", [
    ("mcp_nabla-memory_memory_search", {"query": "release"}),
    ("call_mcp_tool", {"ServerName": "nabla-memory", "ToolName": "memory_search", "Arguments": {"query": "release"}}),
])
def test_the_activity_shows_the_same_tool_name_as_the_other_agents(name, params):
    shown = []
    agy._ProgressStream(shown.append).line(json.dumps({"event": "step_update", "step_update": {
        "step_index": 3, "state": "ACTIVE", "step_type": "tool", "tool_name": name, "tool_info": {"name": name, "parameters": params}}}))
    assert shown[0]["tool"] == "mcp__nabla-memory__memory_search" and shown[0]["target"] == "release" and shown[0]["detail"] == {"query": "release"}


def test_another_servers_tool_keeps_its_own_name():
    assert agy._mcp_call("mcp_files_read", {"path": "a"}) == ("mcp_files_read", {"path": "a"})
    assert agy._mcp_call("call_mcp_tool", {"ServerName": "files", "ToolName": "read", "Arguments": {"path": "a"}}) == ("mcp__files__read", {"path": "a"})
    assert agy._mcp_call("call_mcp_tool", {"Arguments": "?"}) == ("call_mcp_tool", {"Arguments": "?"})
