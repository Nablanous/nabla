"""Nabla 가 죽으면 에이전트 프로세스 트리도 같이 죽는다(D117, 감사 S-13) — Windows Job Object.

재시작 절차가 백엔드 PID 를 죽이는데 Windows 는 자식을 죽이지 않는다. 그래서 돌던 벤더 CLI·MCP 서버·터미널 자식이
고아로 남아 턴을 끝까지 돌았다. 여기서는 **실제 프로세스**로 잰다 — 자식 파이썬이 `_winjob.install()` 뒤 손자를 띄우고,
테스트가 자식을 TerminateProcess 로 죽이면 손자도 사라져야 한다.
"""
from __future__ import annotations

import os
import subprocess
import sys
import time

import pytest

from backend import _winjob

from _paths import REPO_ROOT


def _alive(pid: int) -> bool:
    out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"], capture_output=True, text=True).stdout
    return str(pid) in out


@pytest.mark.skipif(sys.platform != "win32", reason="Job Object 는 Windows 전용이다")
def test_killing_the_parent_takes_the_agent_tree_down():
    code = ("import subprocess, sys, time\n"
            "from backend import _winjob\n"
            "assert _winjob.install(), 'job install failed'\n"
            "c = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(120)'])\n"
            "print(c.pid, flush=True)\n"
            "time.sleep(120)\n")
    env = {k: v for k, v in os.environ.items() if k != _winjob.DISABLE_ENV}
    parent = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              text=True, cwd=str(REPO_ROOT), env=env)
    try:
        line = parent.stdout.readline().strip()
        assert line, parent.stderr.read()
        grandchild = int(line)
        assert _alive(grandchild)
        parent.kill()                                   # TerminateProcess — 재시작 절차가 하는 그것
        parent.wait(timeout=10)
        deadline = time.monotonic() + 10
        while _alive(grandchild) and time.monotonic() < deadline:
            time.sleep(0.2)
        assert not _alive(grandchild), "부모가 죽었는데 에이전트(손자)가 살아 있다 — Job 이 트리를 못 묶었다"
    finally:
        if parent.poll() is None:
            parent.kill()


def test_the_server_and_the_cli_both_install_it(monkeypatch, capsys):
    """서버 lifespan 과 `nabla` CLI 둘 다 기동 때 Job 에 들어간다 — rocket-designer 가 CLI 를 죽여도 트리가 같이 죽는다."""
    import inspect

    from backend import cli, main

    calls = []
    monkeypatch.setattr(_winjob, "install", lambda: calls.append(1) or False)
    assert cli.main([]) == 0
    capsys.readouterr()
    assert calls == [1]
    assert "_winjob.install()" in inspect.getsource(main.create_app)


def test_install_is_a_no_op_when_disabled_or_off_windows(monkeypatch):
    monkeypatch.setenv(_winjob.DISABLE_ENV, "1")
    assert _winjob.install() is False
    if sys.platform != "win32":
        monkeypatch.delenv(_winjob.DISABLE_ENV)
        assert _winjob.install() is False
