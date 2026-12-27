"""argv 로 프롬프트를 넘기는 CLI 의 Windows 명령줄 한도(A-4) — 띄우기 전에 무엇이 몇 자인지 말한다.

`CreateProcess` 명령줄은 끝 NUL 포함 32,767 UTF-16 단위다. 넘으면 `FileNotFoundError: [WinError 206]
The filename or extension is too long` 이 나서 "설치 안 됨" 처럼 읽혔고, 러너는 같은 실패를 한 번 더
재시도했다(2026-09-25 실측: 32,600자 통과, 32,800자 실패). kimi·grok·external이 대상이고 agy는 한도 초과 시
stdin으로 전환한다(`test_antigravity_prompt_transport.py`). 실프로세스는 안 띄운다 — 한도 판정과 오류 전달만 잰다.
"""
from __future__ import annotations

import asyncio
import errno
from pathlib import Path

import pytest

from backend import _winexec
from backend.executor.adapters import cli_common
from backend.executor.adapters.cli_common import ProcResult


@pytest.fixture
def windows(monkeypatch):
    monkeypatch.setattr(_winexec, "WINDOWS", True)


def _no_spawn(monkeypatch):
    async def _boom(*_a, **_k):
        raise AssertionError("must not spawn a process")

    monkeypatch.setattr(cli_common.asyncio, "create_subprocess_exec", _boom)


def test_short_command_lines_have_no_problem(windows):
    assert _winexec.command_line_problem(["kimi.exe", "-p", "x" * 30_000]) is None


def test_long_argument_is_named_with_its_size(windows):
    msg = _winexec.command_line_problem(["kimi.exe", "--output-format", "stream-json", "-p", "가" * 40_000])
    assert msg is not None
    assert "40,000 characters" in msg and "Argument #4" in msg and "limit 32,766" in msg


def test_limit_counts_utf16_units_not_code_points(windows):
    """이모지는 UTF-16 로 두 단위다 — 코드 포인트로 세면 한도 직전의 프롬프트가 통과로 오판된다."""
    assert _winexec.command_line_problem(["a.exe", "🙂" * 16_000]) is None          # 32,000 단위
    assert _winexec.command_line_problem(["a.exe", "🙂" * 16_400]) is not None      # 32,800 단위


def test_cmd_exe_route_has_the_smaller_limit(windows):
    msg = _winexec.command_line_problem(["tool.cmd", "x" * 9_000])
    assert msg is not None and "through cmd.exe" in msg and "limit 8,190" in msg


def test_posix_is_not_prechecked(monkeypatch):
    monkeypatch.setattr(_winexec, "WINDOWS", False)
    assert _winexec.command_line_problem(["kimi", "x" * 200_000]) is None


def test_run_cli_refuses_before_spawning(windows, monkeypatch, tmp_path):
    _no_spawn(monkeypatch)
    res = asyncio.run(cli_common.run_cli(["kimi.exe", "-p", "x" * 40_000], cwd=tmp_path, env={}))
    assert res.returncode == 1 and not res.timed_out
    assert "Command line too long" in res.stderr


@pytest.mark.parametrize("exc", [
    OSError(errno.E2BIG, "Argument list too long"),     # POSIX 인자당 한도
])
def test_spawn_time_length_errors_become_a_failed_result(monkeypatch, tmp_path, exc):
    async def _raise(*_a, **_k):
        raise exc

    monkeypatch.setattr(cli_common.asyncio, "create_subprocess_exec", _raise)
    res = asyncio.run(cli_common.run_cli(["kimi", "-p", "x"], cwd=tmp_path, env={}))
    assert res.returncode == 1 and "too long" in res.stderr


def test_other_spawn_errors_still_raise(monkeypatch, tmp_path):
    """미설치 같은 다른 OSError 는 종전대로 올린다 — 러너가 `adapter: …` 로 정규화한다."""
    async def _raise(*_a, **_k):
        raise FileNotFoundError(errno.ENOENT, "No such file")

    monkeypatch.setattr(cli_common.asyncio, "create_subprocess_exec", _raise)
    with pytest.raises(FileNotFoundError):
        asyncio.run(cli_common.run_cli(["nope", "-p", "x"], cwd=tmp_path, env={}))


def test_argv_prompt_adapters_surface_the_reason_as_the_node_error(windows, monkeypatch, tmp_path):
    """kimi·grok·external이 run_cli의 stderr를 노드 오류로 싣는지 검증한다."""
    from backend.executor.adapters.external_cli import ExternalCLIAdapter
    from backend.executor.adapters.grok_cli import GrokCLIAdapter
    from backend.executor.adapters.kimi_cli import KimiCLIAdapter

    monkeypatch.setenv("NABLA_CLI_HOME", str(tmp_path / "cli-home"))
    monkeypatch.setattr(Path, "home", staticmethod(lambda: tmp_path / "home"))
    _no_spawn(monkeypatch)
    ws = tmp_path / "ws"
    ws.mkdir()
    prompt = "가" * 40_000
    adapters = [
        KimiCLIAdapter({"id": "kimi", "command": "kimi"}),
        GrokCLIAdapter({"id": "grok-cli", "command": "grok"}),
        ExternalCLIAdapter({"id": "hermes", "command": "hermes", "adapter": "external",
                            "cli": {"args": ["-z", "{prompt}"], "output": "text"}}),
    ]
    for ad in adapters:
        res = asyncio.run(ad.call(prompt, {"id": "n"}, ws))
        assert not res.ok, type(ad).__name__
        assert "Command line too long" in (res.error or ""), (type(ad).__name__, res.error)


def test_stdin_adapters_are_not_affected(windows, monkeypatch, tmp_path):
    """claude·codex 는 프롬프트를 stdin 으로 보낸다 — 같은 길이의 프롬프트가 한도에 안 걸린다."""
    seen = {}

    async def _fake_exec(*args, **kwargs):
        seen["argv_len"] = sum(len(a) for a in args)
        raise FileNotFoundError(errno.ENOENT, "stop here")   # 띄우기 직전까지 왔다는 증거

    monkeypatch.setattr(cli_common.asyncio, "create_subprocess_exec", _fake_exec)
    with pytest.raises(FileNotFoundError):
        asyncio.run(cli_common.run_cli(["claude.exe", "-p", "--output-format", "json"], cwd=tmp_path,
                                       env={}, input_text="가" * 40_000))
    assert seen["argv_len"] < 100
