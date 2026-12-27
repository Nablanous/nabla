"""macOS 의 저장된 PATH 다시 읽기(D832) - 로그인 셸의 답을 읽고 합치고 기억하는 규칙. **이 기계의 로그인 셸을 돌리지 않는다**(`tests/conftest.py` 가 봉인한다).

Finder 에서 켠 앱의 PATH 는 네 폴더뿐이라, 이 규칙이 틀리면 깔린 에이전트를 하나도 찾지 못한다. 병합은 순수 함수라 어느 OS 에서나 같은 답이다. 셸을 진짜로 띄우는
시험은 지어낸 셸 파일로 POSIX 에서만 돈다.
"""
from __future__ import annotations

import os
import sys
import time
from pathlib import Path

import pytest

from backend import availability, hostpath
from backend import chat_engine_supervisor as sup

_REAL_OUTPUT = hostpath._login_shell_output            # conftest 의 봉인보다 먼저 잡는다
GUI = "/usr/bin:/bin:/usr/sbin:/sbin"                  # launchd 가 창으로 켠 앱에 주는 PATH
SHELL = "/opt/homebrew/bin:/Users/u/.nvm/versions/node/v26.1.0/bin:/usr/local/bin:/usr/bin:/bin"
posix = pytest.mark.skipif(os.name == "nt", reason="runs a shell")


@pytest.fixture
def mac(monkeypatch, tmp_path):
    """맥에서 셸이 켠 백엔드 - 아는 폴더는 `tmp_path` 아래의 것으로 바꾼다."""
    monkeypatch.setenv(hostpath.PATH_REFRESH_ENV, "1")
    monkeypatch.setattr(hostpath, "IS_MAC", True)
    monkeypatch.setattr(hostpath, "_login_shell", {})
    monkeypatch.setattr(hostpath, "_PATH_REFRESHED", False)
    monkeypatch.setattr(hostpath, "_KNOWN_FOLDERS", ())
    monkeypatch.setattr(hostpath, "_startup_stamp", lambda: ("same",))
    monkeypatch.setenv("PATH", GUI)
    for name in hostpath._LOGIN_SHELL_NAMES[1:]:
        monkeypatch.delenv(name, raising=False)
    return monkeypatch


def answers(mac, *replies) -> list[int]:
    asked: list[int] = []
    queue = list(replies)
    mac.setattr(hostpath, "_login_shell_env", lambda: asked.append(1) or queue.pop(0))
    return asked


def test_the_shells_order_comes_first_and_nothing_is_lost():
    assert hostpath.merge_posix_path(SHELL, GUI, ["/opt/homebrew/bin", "/Users/u/.local/bin"]).split(":") == [
        "/opt/homebrew/bin", "/Users/u/.nvm/versions/node/v26.1.0/bin", "/usr/local/bin", "/usr/bin", "/bin", "/usr/sbin", "/sbin", "/Users/u/.local/bin"]
    assert hostpath.merge_posix_path("", GUI) == GUI


def test_relative_entries_and_the_bundled_python_never_enter_path():
    """상대 항목은 에이전트가 일하는 폴더마다 다른 프로그램을 가리킨다 - 저장소가 심은 `./claude` 를 띄우지 않는다."""
    bundled = "/Applications/Nabla.app/Contents/Resources/python/bin"
    merged = hostpath.merge_posix_path(f".:node_modules/.bin::{bundled}/:/opt/homebrew/bin/", f"bin:{GUI}:/usr/bin/", exclude=[bundled])
    assert merged.split(":") == ["/opt/homebrew/bin/", *GUI.split(":")]


def test_a_refresh_writes_the_shells_path_and_forgets_the_quick_checks(mac):
    asked = answers(mac, {"PATH": SHELL, "__MISE_DIFF": "record", "JAVA_HOME": "/opt/homebrew/opt/openjdk"})
    mac.setitem(availability._cache, "claude-code|cli", (0.0, False, "CLI not installed"))
    assert hostpath.refresh_path() == {"changed": True, "added": 3}
    assert os.environ["PATH"].split(":")[:3] == SHELL.split(":")[:3] and "/sbin" in os.environ["PATH"].split(":")
    assert (os.environ["__MISE_DIFF"], os.environ["JAVA_HOME"]) == ("record", "/opt/homebrew/opt/openjdk")
    assert "claude-code|cli" not in availability._cache and hostpath.path_refreshed() is True
    assert hostpath.refresh_path() == {"changed": False, "added": 0} and asked == [1]      # 시작 파일이 그대로면 셸을 다시 띄우지 않는다


def test_the_shell_is_asked_again_when_a_startup_file_changes_or_the_answer_is_old(mac):
    asked = answers(mac, {"PATH": SHELL}, {"PATH": SHELL + ":/Users/u/.volta/bin"}, {"PATH": SHELL})
    hostpath.refresh_path()
    mac.setattr(hostpath, "_startup_stamp", lambda: ("zshrc was edited",))
    assert hostpath.refresh_path() == {"changed": True, "added": 1} and len(asked) == 2
    hostpath._login_shell["at"] -= hostpath.LOGIN_SHELL_AGE_SEC + 1
    hostpath.refresh_path()
    assert len(asked) == 3


def test_a_shell_that_does_not_answer_leaves_path_whole_and_is_not_waited_for_again(mac, tmp_path):
    (tmp_path / "homebrew").mkdir()
    mac.setattr(hostpath, "_KNOWN_FOLDERS", (tmp_path.as_posix() + "/homebrew", tmp_path.as_posix() + "/not-there"))
    mac.setattr(hostpath, "merge_posix_path", lambda shell, current, known, exclude: ":".join([current, *(f"/known/{Path(k).name}" for k in known)]) if not shell else shell)
    asked = answers(mac, None, {"PATH": SHELL})
    assert hostpath.refresh_path()["changed"] is True
    assert os.environ["PATH"] == GUI + ":/known/homebrew"                       # 있는 폴더만 더한다
    assert hostpath.path_refreshed() is False                                    # 엔진이 스스로 다시 묻는다
    hostpath.refresh_path()
    assert len(asked) == 1
    hostpath._login_shell["at"] -= hostpath.LOGIN_SHELL_RETRY_SEC + 1
    hostpath.refresh_path()
    assert len(asked) == 2 and hostpath.path_refreshed() is True


def test_nothing_is_read_without_the_shell_switch(mac):
    mac.delenv(hostpath.PATH_REFRESH_ENV)
    asked = answers(mac)
    assert hostpath.refresh_path() == {"changed": False, "added": 0} and asked == []


def test_the_values_are_read_between_marks_in_whatever_the_startup_files_print(monkeypatch):
    seen: list[list[str]] = []

    def output(argv, end, timeout):
        seen.append(argv)
        mark = end.partition(":")[0]
        assert 0 < timeout <= hostpath.LOGIN_SHELL_SEC and argv[1] == "-ilc" and argv[2].count(mark) == 7
        if argv[0] == "/bin/broken":
            return f"Welcome!\n{mark}:PATH:/half/of/an/answer"                   # 닫는 표지가 없다 - 잘린 값이다
        return f"last login\n{mark}:PATH:{SHELL}\n:{mark}\x1b[0m{mark}:__MISE_DIFF::{mark}{mark}:JAVA_HOME:/jdk\n:{mark}{end}"

    monkeypatch.setattr(hostpath, "_login_shell_output", output)
    monkeypatch.setattr(hostpath, "_login_shell_candidates", lambda: ["/bin/broken", "/bin/zsh"])
    assert hostpath._login_shell_env() == {"PATH": SHELL, "JAVA_HOME": "/jdk"}
    assert [argv[0] for argv in seen] == ["/bin/broken", "/bin/zsh"]
    monkeypatch.setattr(hostpath, "_login_shell_output", lambda argv, end, timeout: "")
    assert hostpath._login_shell_env() is None


def test_the_engine_skips_its_own_shell_only_after_ours_answered(mac):
    mac.setattr(sup, "launcher_names", lambda: {hostpath.PATH_REFRESH_ENV})
    mac.setattr(hostpath, "_PATH_REFRESHED", True)
    assert sup.shell_path_prepared() is True
    mac.setattr(hostpath, "_PATH_REFRESHED", False)
    assert sup.shell_path_prepared() is False


@posix
def test_a_real_shell_answers_even_when_its_startup_leaves_something_running(tmp_path):
    shell = tmp_path / "shell"
    shell.write_text("#!/bin/sh\necho hello\nsleep 30 &\nprintf 'answer:done'\nwait\n", encoding="utf-8")
    shell.chmod(0o755)
    began = time.monotonic()
    assert _REAL_OUTPUT([str(shell)], ":done", 10.0) == "hello\nanswer:done"
    assert time.monotonic() - began < 5                                          # 표준 출력을 쥔 `sleep` 을 기다리지 않는다
    began = time.monotonic()
    assert _REAL_OUTPUT([str(shell)], ":never", 0.5) == "hello\nanswer:done"
    assert time.monotonic() - began < 5
    assert _REAL_OUTPUT([str(tmp_path / "missing")], ":done", 1.0) == ""


@posix
def test_the_candidates_are_this_persons_shell_first(monkeypatch):
    monkeypatch.setenv("SHELL", "/opt/homebrew/bin/fish")
    found = hostpath._login_shell_candidates()
    assert found[0] == "/opt/homebrew/bin/fish" and "/bin/zsh" in found
    monkeypatch.setenv("SHELL", "zsh")                                          # 상대 이름은 띄우지 않는다
    assert all(shell.startswith("/") for shell in hostpath._login_shell_candidates())


def test_the_log_folder_is_the_shells_only_when_it_is_an_absolute_path(monkeypatch, tmp_path):
    """macOS 의 셸은 `~/Library/Logs/<이름>` 을 넘긴다 - 없거나 상대 경로면 데이터 뿌리의 `logs` 그대로다(Windows)."""
    monkeypatch.delenv("NABLA_LOG_DIR", raising=False)
    assert hostpath.log_folder(tmp_path) == tmp_path / "logs"
    monkeypatch.setenv("NABLA_LOG_DIR", "Logs/Nabla")
    assert hostpath.log_folder(tmp_path) == tmp_path / "logs"
    monkeypatch.setenv("NABLA_LOG_DIR", str(tmp_path / "Library" / "Logs" / "Nabla"))
    assert hostpath.log_folder(tmp_path) == tmp_path / "Library" / "Logs" / "Nabla"
