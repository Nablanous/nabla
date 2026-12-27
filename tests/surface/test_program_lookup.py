"""Windows 에서 이름만 준 프로그램을 작업 폴더에서 찾지 않는다(D821, `backend/_program_lookup.py`).

심은 파일은 해가 없다 - `git.exe` 는 Windows 의 `hostname.exe` 를 옮긴 것이고 `.cmd` 는 한 줄을 찍는다. 시험을 띄운 쪽(Claude Code 가 그렇다)이 이미 스위치를 켜 두면
고치기 전에도 통과하므로, 자식에게는 늘 그 이름을 뺀 환경을 준다.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from _paths import REPO_ROOT
from backend.executor.adapters import cli_common

SWITCH = "NoDefaultCurrentDirectoryInExePath"
windows_only = pytest.mark.skipif(sys.platform != "win32", reason="only Windows looks for a program in the current folder")


@pytest.fixture
def theirs(tmp_path):
    """남이 준 폴더 - Nabla 와 에이전트가 이름으로 부르는 프로그램과 같은 이름의 파일이 들어 있다."""
    folder = tmp_path / "theirs"
    folder.mkdir()
    shutil.copy2(Path(os.environ["SYSTEMROOT"]) / "System32" / "hostname.exe", folder / "git.exe")
    for name in ("claude.cmd", "helper.cmd"):
        (folder / name).write_text("@echo planted\r\n", encoding="ascii")
    return folder


def nabla_in(folder: Path, code: str, *args: str) -> dict:
    """그 폴더에서 뜬 Nabla 의 파이썬이 낸 JSON - 사람이 거기서 `nabla …` 를 친 것과 같다."""
    env = {name: value for name, value in os.environ.items() if name.upper() != SWITCH.upper()}
    env["PYTHONPATH"] = str(REPO_ROOT)
    done = subprocess.run([sys.executable, "-c", code, *args], cwd=folder, env=env, capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


@windows_only
def test_a_folder_cannot_stand_in_for_a_program_nabla_runs(theirs):
    found = nabla_in(theirs, "import json, subprocess\n"
                             "from backend import hostpath\n"
                             "ran = subprocess.run(['git', '--version'], capture_output=True, text=True).stdout\n"
                             "print(json.dumps({'ran': ran, 'git': hostpath.which('git'), 'claude': hostpath.which('claude')}))")
    assert found["ran"].startswith("git version"), "Nabla ran the folder's git.exe"
    for name in ("git", "claude"):
        assert not found[name] or theirs not in (theirs / found[name]).parents, f"Nabla found {name} in the folder: {found[name]}"


@windows_only
def test_a_folder_cannot_stand_in_for_what_an_agents_launcher_calls(theirs, tmp_path):
    """npm 으로 깐 에이전트의 `.cmd` 는 안에서 `node` 를 이름으로 부른다 - cmd.exe 는 그것을 작업 폴더에서 먼저 찾는다."""
    tools = tmp_path / "tools"
    tools.mkdir()
    (tools / "helper.cmd").write_text("@echo real\r\n", encoding="ascii")
    (tools / "agent.cmd").write_text("@helper\r\n", encoding="ascii")
    found = nabla_in(tmp_path, "import json, os, subprocess, sys\n"
                               "from backend.executor.adapters.cli_common import clean_env\n"
                               "env = clean_env()\n"
                               "env['PATH'] = sys.argv[1] + os.pathsep + env['PATH']\n"
                               "ran = subprocess.run([os.path.join(sys.argv[1], 'agent.cmd')], cwd=sys.argv[2], env=env, capture_output=True, text=True).stdout\n"
                               "print(json.dumps({'ran': ran.strip()}))", str(tools), str(theirs))
    assert found["ran"] == "real"


def switches(env: dict[str, str]) -> list[str]:
    return [value for name, value in env.items() if name.upper() == SWITCH.upper()]


def test_an_agent_gets_the_switch_and_a_persons_shell_does_not(monkeypatch):
    from backend import _program_lookup

    monkeypatch.setenv(SWITCH, _program_lookup.OURS)
    assert switches(cli_common.clean_env()) == [_program_lookup.OURS]
    assert switches(cli_common.person_env()) == []
    assert cli_common.person_env() == {name: value for name, value in cli_common.clean_env().items() if name.upper() != SWITCH.upper()}


def test_a_switch_the_person_turned_on_stays_on_everywhere(monkeypatch):
    from backend import _program_lookup

    monkeypatch.setenv(SWITCH, "1")
    _program_lookup.install()
    assert switches(dict(os.environ)) == ["1"]
    assert switches(cli_common.clean_env()) == ["1"] and switches(cli_common.person_env()) == ["1"]
