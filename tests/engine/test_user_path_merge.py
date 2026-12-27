"""저장된 PATH 다시 읽기(S19) — 병합 순서 · 비교 키 · 펴기 · 스위치 · 쓰기와 그 거절 · 캐시 무효화. **실기계 레지스트리를 읽지 않는다.**

병합(`merge_path`)과 펴기(`expand_persisted`)는 순수 함수라 Windows 규칙(`;` · ntpath)을 어느 OS 에서나 쓴다 — ubuntu CI 가 같은 답을
낸다. 레지스트리 I/O(`hostpath._read_environment_keys`)와 리더(`read_persisted_path`)는 `tests/conftest.py` 가 봉인하므로 여기서는
가짜 리더를 `refresh_path(read=…)` 로 주거나 I/O 함수를 갈아끼운다. PATH 는 `monkeypatch.setenv` 로 먼저 심어 끝에 되돌아가게 한다.
"""
from __future__ import annotations

import logging
import os
import sys
from pathlib import Path

import pytest

from backend import availability, env, hostpath

# conftest 의 봉인이 갈아끼우기 전의 진짜 리더 — 모듈을 수집할 때(봉인 픽스처보다 먼저) 잡는다
_REAL_READ = hostpath.read_persisted_path
_REAL_FOLDERS = hostpath._WINDOWS_FOLDERS

SYS = [r"C:\WINDOWS\system32", r"C:\WINDOWS", r"C:\Program Files\Git\cmd"]
USR = [r"C:\Users\u\AppData\Local\Microsoft\WindowsApps", r"C:\Users\u\AppData\Roaming\npm"]
NOTHING = {"changed": False, "added": 0}


@pytest.fixture
def switch_on(monkeypatch):
    """셸이 주는 스위치 — 시험마다 스스로 켠다(conftest 는 지운다)."""
    monkeypatch.setenv(hostpath.PATH_REFRESH_ENV, "1")


def _entries() -> list[str]:
    return os.environ["PATH"].split(";")


# ── 병합(순수) ────────────────────────────────────────────────────────────────
def test_registry_entries_keep_registry_order_and_launcher_prefix_stays_first():
    """런처 · 프로필이 앞에 붙인 항목(venv · Git Bash)은 앞에 남고, 저장된 항목은 **저장 순서**로, 저장 밖의 나머지는 뒤에 온다.
    덧붙이기는 기동 뒤 바뀐 저장 순서를 못 따르고, 전면 재배열은 앞붙임을 뒤로 민다 — 둘 다 아니다."""
    current = ";".join([r"C:\app\venv\Scripts", r"C:\Program Files\Git\usr\bin",
                        r"C:\Program Files\Git\cmd", r"C:\WINDOWS\system32", r"C:\WINDOWS",
                        r"C:\Users\u\AppData\Local\Microsoft\WindowsApps", r"D:\from-a-profile"])
    assert hostpath.merge_path(current, SYS, USR).split(";") == [
        r"C:\app\venv\Scripts", r"C:\Program Files\Git\usr\bin", *SYS, *USR, r"D:\from-a-profile"]
    # 기동 뒤 사용자가 저장 순서를 바꿨다 — 그 순서를 따른다(앞붙임은 그대로 앞)
    reordered = [USR[1], USR[0]]
    assert hostpath.merge_path(current, SYS, reordered).split(";") == [
        r"C:\app\venv\Scripts", r"C:\Program Files\Git\usr\bin", *SYS, *reordered, r"D:\from-a-profile"]
    # 저장된 항목이 하나도 없는 PATH 는 통째로 앞붙임이다 — 저장된 것은 그 뒤에
    assert hostpath.merge_path(r"C:\only\mine", SYS, []).split(";") == [r"C:\only\mine", *SYS]


def test_dedupe_is_case_insensitive_and_ignores_trailing_backslash():
    """비교 키 — 대소문자 · 끝 역슬래시 · 양끝 공백과 따옴표 · `/` 표기를 무시하고 처음 표기를 싣는다. 드라이브 루트 `C:\\` 는
    `C:`(드라이브 상대 — 다른 뜻)와 합치지 않는다. 빈 항목은 버린다."""
    machine = [r"C:\Windows\System32", "C:\\Tools\\", "C:\\"]
    user = ["c:\\windows\\system32\\", "c:/tools", r'"C:\Program Files\nodejs"', r" C:\Program Files\nodejs ", "C:"]
    assert hostpath.merge_path(r"C:\WINDOWS\SYSTEM32;;  ;", machine, user).split(";") == [
        r"C:\Windows\System32", "C:\\Tools\\", "C:\\", r'"C:\Program Files\nodejs"', "C:"]
    assert hostpath.merge_path(" ;C:\\a;;c:\\A\\", [], []) == "C:\\a"


# 앞붙임 안에 저장 항목이 섞인 PATH(S19 검토 B2) — {이름: (current, machine, user, 기대)}
GIT = r"C:\Program Files\Git"
HOME_BIN = r"C:\Users\u\bin"
VENV = r"C:\app\venv\Scripts"
SHIMS = r"C:\Users\u\scoop\shims"
GIT_BASH = [HOME_BIN, GIT + r"\mingw64\bin", GIT + r"\usr\local\bin", GIT + r"\usr\bin", GIT + r"\usr\bin",
            GIT + r"\mingw64\bin", GIT + r"\usr\bin", HOME_BIN]          # Git Bash 가 앞에 붙이는 것(이 기계에서 본 꼴)
PERL = [GIT + r"\usr\bin\vendor_perl", GIT + r"\usr\bin\core_perl"]      # Git Bash 가 뒤에 붙이는 것
MIXED_PREFIX = {
    "git-bash-with-a-saved-home-bin": (
        ";".join([*GIT_BASH, *SYS, *USR, HOME_BIN, *PERL]), SYS, [*USR, HOME_BIN],
        [HOME_BIN, GIT + r"\mingw64\bin", GIT + r"\usr\local\bin", GIT + r"\usr\bin", *SYS, *USR, *PERL]),
    "venv-after-a-re-prepended-saved-folder": (
        ";".join([USR[1], VENV, *SYS, *USR]), SYS, USR, [USR[1], VENV, *SYS, USR[0]]),
    "unsaved-shim-after-a-saved-folder": (
        ";".join([SYS[2], SHIMS, *SYS, *USR, r"D:\from-a-profile"]), SYS, USR,
        [SYS[2], SHIMS, *SYS[:2], *USR, r"D:\from-a-profile"]),
    "no-system-entry-so-the-user-list-sets-the-block-start": (
        ";".join([VENV, USR[1], USR[0], r"D:\tail"]), SYS, USR, [VENV, *SYS, *USR, r"D:\tail"]),
}


@pytest.mark.parametrize(("current", "machine", "user", "expected"), list(MIXED_PREFIX.values()), ids=list(MIXED_PREFIX))
def test_a_saved_folder_inside_the_launcher_prefix_keeps_the_prefix_in_front(current, machine, user, expected):
    """앞붙임의 끝은 **저장 블록의 시작**이다 — `machine` 목록 순서로(그 항목이 PATH 에 없으면 `user` 목록 순서로) 처음 나오는 저장 항목의
    자리에서, 바로 앞에 이어 붙은 저장 항목만큼 거슬러 올라간 자리. 그 앞은 섞인 저장 항목까지 제자리에 남는다. 예전처럼 "처음 나오는
    저장 항목 앞" 으로 자르면 Git Bash 가 맨 앞에 붙인 `~\\bin` 이 사용자 PATH 에도 있을 때 Git 의 `usr\\bin` 이 System32 뒤로 밀려
    `find` · `sort` 가 Windows 것이 되고, 저장 폴더를 다시 앞에 붙인 뒤의 venv 는 맨 뒤로 가 다른 파이썬이 잡혔다."""
    assert hostpath.merge_path(current, machine, user).split(";") == expected


@pytest.mark.parametrize(("current", "machine", "user"), [
    *[(c, m, u) for c, m, u, _ in MIXED_PREFIX.values()],
    (";".join([VENV, GIT + r"\usr\bin", SYS[2], *SYS[:2], USR[0], r"D:\from-a-profile"]), SYS, USR),
    (";".join([VENV, *SYS, *USR]), SYS, [USR[1], USR[0]]),
    (r"C:\only\mine", SYS, []),
], ids=[*MIXED_PREFIX, "launcher-prefix", "saved-order-changed-after-start", "nothing-saved-on-the-path"])
def test_merging_the_result_again_changes_nothing(current, machine, user):
    """멱등 — 다시 읽기는 스캔 · Setup 띠 · 셸 터미널 · git 거절 앞에서 거듭 돈다. 두 번째 병합이 첫 결과를 또 바꾸면 PATH 가 부를
    때마다 흔들리고, 매번 `changed` 라 가용성 판정 캐시도 매번 비워진다."""
    once = hostpath.merge_path(current, machine, user)
    assert hostpath.merge_path(once, machine, user) == once


# ── 펴기(순수) ────────────────────────────────────────────────────────────────
def test_reg_expand_sz_expands_with_variables_added_after_start():
    """앱을 켠 뒤 생긴 `PNPM_HOME` · `VOLTA_HOME` 은 이 프로세스의 env 에 없다 — 레지스트리 키의 값으로 편다. 이름은 대소문자를
    무시하고, 각 값은 한 번만 편다(`VOLTA_HOME` 자신의 `%USERPROFILE%` 은 아래 층인 env 로). 모르는 이름은 그대로 둔다."""
    environ = {"SystemRoot": r"C:\WINDOWS", "USERPROFILE": r"C:\Users\u"}
    machine = {"Path": (r"%SystemRoot%\system32;%systemroot%;C:\x\%NOPE%", hostpath.REG_EXPAND_SZ),
               "TOOLS": (r"%SystemRoot%\tools", hostpath.REG_EXPAND_SZ)}
    user = {"PNPM_HOME": (r"C:\Users\u\AppData\Local\pnpm", hostpath.REG_SZ),
            "VOLTA_HOME": (r"%USERPROFILE%\AppData\Local\Volta", hostpath.REG_EXPAND_SZ),
            "PATH": (r"%PNPM_HOME%;%VOLTA_HOME%\bin;%Tools%", hostpath.REG_EXPAND_SZ)}
    assert hostpath.expand_persisted(machine, user, environ) == (
        [r"C:\WINDOWS\system32", r"C:\WINDOWS", r"C:\x\%NOPE%"],
        [r"C:\Users\u\AppData\Local\pnpm", r"C:\Users\u\AppData\Local\Volta\bin", r"C:\WINDOWS\tools"])
    assert "PNPM_HOME" not in environ                                    # 펴는 데만 쓴다 — 받은 env 를 고치지 않는다


def test_reg_sz_keeps_percent_names_verbatim():
    """`REG_SZ` 는 Windows 처럼 펴지 않는다 — 같은 이름이 env 에 있어도 글자 그대로다. 펴지 않아 상대 경로로 남은 항목
    (`%LOCALAPPDATA%\\pnpm`)은 새로 넣지 않는다."""
    environ = {"TOOLS": r"D:\real-tools", "LOCALAPPDATA": r"C:\Users\u\AppData\Local"}
    user = {"Path": (r"C:\Opt\%TOOLS%\bin;%LOCALAPPDATA%\pnpm", hostpath.REG_SZ)}
    assert hostpath.expand_persisted(None, user, environ) == ([], [r"C:\Opt\%TOOLS%\bin"])


def test_an_entry_left_relative_after_expanding_is_not_added():
    """펴고도 절대 경로가 아닌 항목(모르는 `%X%\\bin` · `%PATH%` · 상대 경로)은 저장된 목록에 싣지 않는다. `%PATH%` 를 이 프로세스의
    PATH 로 펴면 런처가 앞에 붙인 항목이 저장된 목록에 섞여 뒤로 밀린다. UNC 는 절대 경로다."""
    environ = {"PATH": r"C:\app\venv\Scripts;C:\WINDOWS\system32"}
    user = {"Path": (r"%NOPE%\bin;%PATH%;relative\bin;\\server\share\tools;C:\ok", hostpath.REG_EXPAND_SZ)}
    assert hostpath.expand_persisted(None, user, environ) == ([], [r"\\server\share\tools", r"C:\ok"])


def test_the_system_path_expands_with_system_values_only():
    """로그온은 시스템 Path 를 시스템 문맥에서 편다 — 관리자 권한 없이 쓰는 사용자 키의 값이 같은 이름의 시스템 값을 가려 시스템 항목
    (System32 앞자리)을 다른 폴더로 돌리지 못한다(S19 검토 trust F2). 사용자 Path 는 지금처럼 사용자 값까지 얹은 사전으로 편다."""
    environ = {"SystemRoot": r"C:\WINDOWS"}
    machine = {"JAVA_HOME": (r"C:\Program Files\Java\jdk", hostpath.REG_SZ),
               "Path": (r"%JAVA_HOME%\bin;%SystemRoot%\system32", hostpath.REG_EXPAND_SZ)}
    user = {"java_home": (r"C:\Users\u\planted", hostpath.REG_SZ),
            "Path": (r"%JAVA_HOME%\bin", hostpath.REG_EXPAND_SZ)}
    assert hostpath.expand_persisted(machine, user, environ) == (
        [r"C:\Program Files\Java\jdk\bin", r"C:\WINDOWS\system32"], [r"C:\Users\u\planted\bin"])


def test_names_nabla_raised_do_not_expand_the_saved_path(monkeypatch):
    """펴기의 바탕에서 Nabla 가 올린 이름(`.env` · 키 저장 · 셸이 표시한 이름 — `env.mark_nabla`)을 뺀다(S19 검토 trust F2). 레지스트리
    환경에 없는 이름이라 로그온은 모르고, 펴면 `clean_env` 가 자식에게서 벗기는 값이 PATH 문자열에 실려 모든 자식에게 간다. 그 `%X%` 는
    글자 그대로 남는다 — 그래서 `%X%\\bin` 은 절대 경로가 아니라 더하지 않는다. 사용자가 셸에서 설정한 이름은 지금처럼 편다."""
    monkeypatch.setattr(hostpath, "IS_WINDOWS", True)                   # 리더의 Windows 갈래를 어느 OS 에서나 잰다
    monkeypatch.setattr(env, "_NABLA_NAMES", set(env._NABLA_NAMES))      # 표시가 다른 시험으로 새지 않게
    monkeypatch.setenv("PROBE_DOTENV_TOOLS", r"C:\from-dot-env")
    env.mark_nabla("PROBE_DOTENV_TOOLS")
    monkeypatch.setenv("PROBE_SHELL_TOOLS", r"C:\from-the-shell")
    raw = r"%PROBE_DOTENV_TOOLS%\bin;C:\opt\%PROBE_DOTENV_TOOLS%;%PROBE_SHELL_TOOLS%\bin"
    monkeypatch.setattr(hostpath, "_read_environment_keys", lambda: (None, {"Path": (raw, hostpath.REG_EXPAND_SZ)}))
    assert _REAL_READ() == ([], [r"C:\opt\%PROBE_DOTENV_TOOLS%", r"C:\from-the-shell\bin"])


# ── 리더 ─────────────────────────────────────────────────────────────────────
def test_a_failed_registry_read_leaves_path_unchanged(monkeypatch, switch_on):
    """두 키 다 못 읽거나(예외 · 열지 못함 · `Path` 없음) Windows 가 아니면 리더는 None 이고, PATH 는 그대로다(줄이지 않는다).
    하나만 읽혀도 그것으로 간다."""
    monkeypatch.setattr(hostpath, "IS_WINDOWS", True)                   # 리더의 Windows 갈래를 어느 OS 에서나 잰다

    def boom():
        raise OSError("registry unavailable")

    for io in (boom, lambda: (None, None), lambda: ({"Other": ("x", hostpath.REG_SZ)}, {})):
        monkeypatch.setattr(hostpath, "_read_environment_keys", io)
        assert _REAL_READ() is None
    monkeypatch.setattr(hostpath, "_read_environment_keys", lambda: (None, {"Path": (r"C:\u\bin", hostpath.REG_SZ)}))
    assert _REAL_READ() == ([], [r"C:\u\bin"])
    monkeypatch.setattr(hostpath, "IS_WINDOWS", False)
    monkeypatch.setattr(hostpath, "_read_environment_keys", lambda: pytest.fail("off Windows nothing is read"))
    assert _REAL_READ() is None

    # 읽은 것이 없으면(None · 빈 두 목록) 지금 PATH 를 다시 짜지 않는다 — 중복 · 동봉 파이썬 폴더까지 그대로
    current = ";".join([str(Path(sys.executable).parent), r"C:\WINDOWS\system32", r"c:\windows\system32\\"])
    monkeypatch.setenv("PATH", current)
    for empty in (lambda: None, lambda: ([], [])):
        assert hostpath.refresh_path(read=empty) == NOTHING
        assert os.environ["PATH"] == current


# ── 공식 설치 명령이 쓰는 폴더 ────────────────────────────────────────────────
def test_the_install_folders_follow_the_persons_profile(monkeypatch):
    monkeypatch.setattr(hostpath, "_WINDOWS_FOLDERS", _REAL_FOLDERS)
    monkeypatch.setattr(hostpath, "IS_WINDOWS", True)
    monkeypatch.setattr(hostpath, "IS_MAC", False)
    monkeypatch.setenv("USERPROFILE", r"C:\Users\u")
    monkeypatch.setenv("LOCALAPPDATA", "D:\\Local\\")
    assert hostpath.known_folders() == [r"C:\Users\u\.local\bin", r"D:\Local\Programs\OpenAI\Codex\bin", r"D:\Local\agy\bin"]
    monkeypatch.setenv("USERPROFILE", "somewhere")                       # 절대 경로가 아니면 일하는 폴더마다 다른 곳을 가리킨다
    monkeypatch.delenv("LOCALAPPDATA")
    assert hostpath.known_folders() == []


def test_a_program_whose_installer_leaves_path_alone_is_found(monkeypatch, switch_on, tmp_path):
    """Claude Code 의 공식 설치는 저장된 PATH 를 고치지 않는다. 그 폴더가 생기면 맨 뒤에 더한다 - 방금 깐 것을 찾고, 이미 찾던 것은 바뀌지 않는다."""
    folder = tmp_path / "local" / "bin"
    monkeypatch.setattr(hostpath, "known_folders", lambda: [str(folder)])
    monkeypatch.setenv("PATH", ";".join([*SYS, *USR]))

    def saved():
        return list(SYS), list(USR)

    assert hostpath.refresh_path(read=saved) == NOTHING                  # 아직 깔지 않았다
    folder.mkdir(parents=True)
    assert hostpath.refresh_path(read=saved) == {"changed": True, "added": 1}
    assert _entries() == [*SYS, *USR, str(folder)]
    assert hostpath.refresh_path(read=saved) == NOTHING
    # 설치가 저장된 PATH 에도 적었으면 그 자리다 - 두 번 싣지 않는다
    assert hostpath.refresh_path(read=lambda: (list(SYS), [str(folder), *USR])) == {"changed": True, "added": 0}
    assert _entries() == [*SYS, str(folder), *USR]


# ── 스위치 · 쓰기 · 무효화 ───────────────────────────────────────────────────
@pytest.mark.parametrize("value", [None, "", "0", "true", " 1"])
def test_refresh_is_off_without_the_shell_switch(monkeypatch, value):
    """스위치는 정확히 `"1"` 일 때만 켜진다 — 상주 · `nabla` CLI · 시험은 그 이름이 없어 리더를 부르지도 않는다."""
    if value is None:
        monkeypatch.delenv(hostpath.PATH_REFRESH_ENV, raising=False)
    else:
        monkeypatch.setenv(hostpath.PATH_REFRESH_ENV, value)
    monkeypatch.setenv("PATH", r"C:\WINDOWS\system32")
    calls: list[int] = []
    assert hostpath.refresh_path(read=lambda: calls.append(1) or ([r"C:\new"], [])) == NOTHING
    assert hostpath.refresh_path() == NOTHING                            # 기본 리더(봉인 — 부르면 던진다)도 부르지 않는다
    assert calls == [] and os.environ["PATH"] == r"C:\WINDOWS\system32"


def test_refresh_writes_only_the_PATH_key(monkeypatch, switch_on):
    """레지스트리의 다른 변수(`PNPM_HOME`)는 펴는 데만 쓰고 이 프로세스 env 에 올리지 않는다 — `PATH` 하나만, 다른 표기 키 없이."""
    monkeypatch.setenv("PATH", r"C:\WINDOWS\system32")
    monkeypatch.delenv("PNPM_HOME", raising=False)
    monkeypatch.setattr(hostpath, "IS_WINDOWS", True)
    monkeypatch.setattr(hostpath, "_read_environment_keys", lambda: (
        {"Path": (r"C:\WINDOWS\system32", hostpath.REG_SZ)},
        {"PNPM_HOME": (r"C:\Users\u\AppData\Local\pnpm", hostpath.REG_SZ),
         "Path": ("%PNPM_HOME%", hostpath.REG_EXPAND_SZ)}))
    before = dict(os.environ)
    assert hostpath.refresh_path(read=_REAL_READ) == {"changed": True, "added": 1}
    after = dict(os.environ)
    assert after["PATH"] == r"C:\WINDOWS\system32;C:\Users\u\AppData\Local\pnpm"
    assert set(after) == set(before)
    assert {k for k in after if after[k] != before[k]} == {"PATH"}


def test_nothing_changes_when_the_process_path_matches_the_saved_one(monkeypatch, switch_on):
    """로그온 직후처럼 프로세스 PATH 가 저장된 것과 같으면 결과도 같다 — 쓰지 않고 가용성 캐시도 그대로 둔다."""
    current = ";".join([*SYS, *USR])
    monkeypatch.setenv("PATH", current)
    monkeypatch.setitem(availability._cache, "claude-code|cli", (0.0, True, "CLI available"))
    assert hostpath.merge_path(current, SYS, USR) == current
    assert hostpath.refresh_path(read=lambda: (list(SYS), list(USR))) == NOTHING
    assert os.environ["PATH"] == current and "claude-code|cli" in availability._cache


def test_the_bundled_python_folder_never_enters_path(monkeypatch, switch_on):
    """동봉 파이썬(`sys.prefix` · 실행 파일 폴더 — 설치본에서는 `resources/python`)은 저장된 목록에 있든 런처가 앞에 붙였든 PATH 에서
    빠진다 — 벤더 CLI 자식의 PATH 로 새지 않게. `sys.base_prefix` 는 빼지 않는다(개발 venv 에서 사용자의 시스템 파이썬을 지운다)."""
    prefix, exe_dir = sys.prefix, str(Path(sys.executable).parent)
    keep = sys.base_prefix if hostpath._path_key(sys.base_prefix) not in {hostpath._path_key(prefix),
                                                                          hostpath._path_key(exe_dir)} else None
    monkeypatch.setenv("PATH", ";".join([exe_dir, r"C:\WINDOWS\system32"]))
    got = hostpath.refresh_path(read=lambda: ([r"C:\WINDOWS\system32", prefix], [r"C:\Users\u\bin", *([keep] if keep else [])]))
    keys = {hostpath._path_key(e) for e in _entries()}
    assert hostpath._path_key(prefix) not in keys and hostpath._path_key(exe_dir) not in keys
    assert _entries() == [r"C:\WINDOWS\system32", r"C:\Users\u\bin", *([keep] if keep else [])]
    assert got == {"changed": True, "added": 1 + (1 if keep else 0)}
    # 순수 함수의 `exclude` 도 같은 키로 뺀다
    assert hostpath.merge_path("C:\\Bundle\\Python\\;C:\\a", ["C:\\a"], [], exclude=["c:/bundle/python"]) == "C:\\a"


def test_a_changed_path_forgets_only_the_quick_checks(monkeypatch, switch_on):
    """PATH 가 바뀌면 가용성 판정 캐시(15초)를 비운다 — 인증 프로브 캐시(300초)의 로그인 판정과 그 세대는 둔다(Setup 띠의 로그인 수가
    0 으로 떨어지지 않고 카드들이 프로브를 다시 띄우지 않게). "못 물어봤다"(None)만 지우는 것은 아래 시험이다."""
    monkeypatch.setenv("PATH", r"C:\WINDOWS\system32")
    monkeypatch.setitem(availability._cache, "claude-code|cli", (0.0, False, "CLI not installed"))
    monkeypatch.setitem(availability._probe_cache, "antigravity", (0.0, True, ""))
    generation = availability._probe_generation
    got = hostpath.refresh_path(read=lambda: ([r"C:\WINDOWS\system32"], [r"C:\Users\u\AppData\Roaming\npm"]))
    assert got == {"changed": True, "added": 1}
    assert _entries() == [r"C:\WINDOWS\system32", r"C:\Users\u\AppData\Roaming\npm"]
    assert "claude-code|cli" not in availability._cache
    assert availability._probe_cache.get("antigravity") == (0.0, True, "")
    assert availability._probe_generation == generation


def test_a_changed_path_drops_the_probe_results_that_could_not_ask(monkeypatch, switch_on):
    """"못 물어봤다"(None — 실행 파일이 PATH 에 없을 때 잰 것)는 PATH 가 바뀌면 지운다(같은 명령의 공유 키도). 그 사이 CLI 를 깔았는데
    None 이 300초를 더 살면 `_auth_probe` 가 그것을 "살아 있음" 으로 읽는다(S19 검토 B3). 로그인 판정(True · False)과 세대는 그대로다.
    PATH 와 무관한 무효화(키 저장 — 인자 없는 `forget_checks()`)는 None 도 남긴다."""
    monkeypatch.setenv("PATH", r"C:\WINDOWS\system32")
    unasked = (0.0, None, "")
    shared = availability._shared_key(["grok", "models"], "not authenticated")
    kept = {"antigravity": (0.0, True, ""), "kimi-code": (0.0, False, "Auth expired")}
    for key, hit in {**kept, "grok-cli": unasked, shared: unasked}.items():
        monkeypatch.setitem(availability._probe_cache, key, hit)
    generation = availability._probe_generation
    availability.forget_checks()                                          # 키 저장의 길 — PATH 는 그대로다
    assert availability._probe_cache.get("grok-cli") == unasked and availability._probe_cache.get(shared) == unasked
    got = hostpath.refresh_path(read=lambda: ([r"C:\WINDOWS\system32"], [r"C:\Users\u\AppData\Roaming\npm"]))
    assert got == {"changed": True, "added": 1}
    assert "grok-cli" not in availability._probe_cache and shared not in availability._probe_cache
    assert {k: availability._probe_cache.get(k) for k in kept} == kept
    assert availability._probe_generation == generation


@pytest.mark.parametrize("refused", [
    pytest.param("longer-than-32767", marks=pytest.mark.skipif(os.name != "nt", reason="only Windows caps an env value")),
    "embedded-nul",
])
def test_a_merged_path_the_os_refuses_leaves_path_unchanged(monkeypatch, switch_on, caplog, refused):
    """합친 PATH 를 OS 가 거절하면 경고 한 줄을 남기고 무변경이다 — Windows 는 32767 자가 넘는 env 값을 받지 않고(`ValueError`), NUL 이 든
    값은 어느 OS 도 받지 않는다. 예전엔 lifespan 만 그 예외를 잡아 스캔 · Setup 띠 · 셸 터미널이 매번 500 이었다(S19 검토 trust F3).
    경고에는 값을 싣지 않는다(사용자 이름이 들어 있다)."""
    monkeypatch.setenv("PATH", r"C:\WINDOWS\system32")
    monkeypatch.setitem(availability._cache, "claude-code|cli", (0.0, False, "CLI not installed"))
    if refused == "embedded-nul":
        user = ["C:\\tools\\bad\x00dir"]
    else:
        user = ["C:\\tools\\" + "x" * 200 + "\\" + str(i) for i in range(200)]       # 4만 자 남짓
    with caplog.at_level(logging.WARNING, logger="nabla.hostpath"):
        assert hostpath.refresh_path(read=lambda: ([r"C:\WINDOWS\system32"], user)) == NOTHING
    assert hostpath.path_refreshed() is False
    assert os.environ["PATH"] == r"C:\WINDOWS\system32"
    assert "claude-code|cli" in availability._cache                      # 바뀐 것이 없으니 판정 캐시도 그대로
    said = [r.getMessage() for r in caplog.records if r.name == "nabla.hostpath" and r.levelno == logging.WARNING]
    assert len(said) == 1 and "PATH re-read skipped" in said[0]
    assert "tools" not in said[0]


def test_path_refreshed_records_actual_refresh_success(monkeypatch, switch_on):
    """`hostpath.path_refreshed()` 는 저장된 PATH 를 읽어 반영(또는 일치 확인)한 때만 참이다."""
    monkeypatch.setattr(hostpath, "_PATH_REFRESHED", False)
    monkeypatch.setenv("PATH", r"C:\WINDOWS\system32")
    assert hostpath.refresh_path(read=lambda: None) == NOTHING
    assert hostpath.path_refreshed() is False
    assert hostpath.refresh_path(read=lambda: ([r"C:\WINDOWS\system32"], [])) == NOTHING
    assert hostpath.path_refreshed() is True
    assert hostpath.refresh_path(read=lambda: ([r"C:\WINDOWS\system32"], [r"C:\tools"])) == {"changed": True, "added": 1}
    assert hostpath.path_refreshed() is True
    assert hostpath.refresh_path(read=lambda: ([], [])) == NOTHING
    assert hostpath.path_refreshed() is False
