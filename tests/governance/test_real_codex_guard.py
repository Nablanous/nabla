"""`tests/_real_codex_guard.py` 가 실제로 무엇을 막고 기록하는가 - **가짜 보호 홈**으로 잰다.

실홈(`~/.codex`)으로 재면 결과가 이 기계의 Codex 설치 상태에 달린다(2026-10-19 리뷰: 홈이 없는 환경에서는 `Path.glob` 이 `scandir` 까지 가지 않아 시도가
기록되지 않았다). 그래서 이 파일의 시험은 `tmp_path` 아래 가짜 홈을 `protecting()` 으로 잠시 보호 대상에 올리고, 홈이 **있는 경우와 없는 경우**를 둘 다 돈다. 가짜 홈의 파일은
일반 문자열 하나뿐이다 - 실제 자격 파일도 세션 내용도 열지 않는다.
"""
from __future__ import annotations

import contextlib
import glob
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import threading
import urllib.parse
from pathlib import Path
from types import SimpleNamespace

import pytest

from _paths import REPO_ROOT
from _optional import withheld

NT = os.name == "nt"
SENTINEL = "SYNTHETIC-SENTINEL-NOT-A-CREDENTIAL"
nt_only = pytest.mark.skipif(not NT, reason="Windows 전용 이벤트")


@pytest.fixture(params=[True, False], ids=["home-exists", "home-missing"])
def protected(request, tmp_path, _hermetic_codex_home):
    """가짜 실홈과 그 밖의 폴더. 홈이 없으면 `root` 는 만들어지지 않은 경로다(Codex 가 안 깔린 기계)."""
    root = tmp_path / "profile" / ".codex"
    out = tmp_path / "outside"
    out.mkdir()
    (out / "x.txt").write_text("outside", encoding="utf-8")
    if request.param:
        (root / "sessions").mkdir(parents=True)
        (root / "auth.json").write_text(SENTINEL, encoding="utf-8")
    return SimpleNamespace(root=root, auth=root / "auth.json", out=out, outfile=out / "x.txt", exists=request.param,
                           watch=_hermetic_codex_home)


def _tree(*roots: Path) -> dict[str, bytes]:
    """시험 전후 비교용 - 두 폴더의 모든 파일 내용과 폴더 이름."""
    seen: dict[str, bytes] = {}
    for root in roots:
        if root.exists():
            for p in sorted(root.rglob("*")):
                seen[str(p)] = p.read_bytes() if p.is_file() else b"<dir>"
    return seen


# 한 줄이 하나의 시도다 - (이름, 시도). 모두 보호된 홈에서 PermissionError 로 막히고 기록돼야 하며 파일시스템은 그대로여야 한다.
ATTEMPTS = {
    "open-read": lambda p: open(p.auth, "rb"),
    "path-read_text": lambda p: p.auth.read_text(),
    "os.open": lambda p: os.open(p.auth, os.O_RDONLY),
    "path-write_text": lambda p: p.auth.write_text("clobber"),
    "open-create": lambda p: open(p.root / "new.txt", "w"),
    "path-touch": lambda p: (p.root / "touched").touch(),
    "os.scandir": lambda p: os.scandir(p.root),
    "os.listdir": lambda p: os.listdir(p.root),
    "path-iterdir": lambda p: list(p.root.iterdir()),
    "os.walk": lambda p: list(os.walk(p.root)),
    "glob.glob": lambda p: glob.glob(str(p.root / "*")),
    "glob.glob-root_dir": lambda p: glob.glob("*", root_dir=str(p.root)),
    "path-glob": lambda p: list(p.root.glob("sessions/**/rollout-*.jsonl")),
    "path-rglob": lambda p: list(p.root.rglob("*.jsonl")),
    "copy2-out": lambda p: shutil.copy2(p.auth, p.out / "stolen.json"),
    "copy2-in": lambda p: shutil.copy2(p.outfile, p.root / "planted.json"),
    "copy2-overwrite": lambda p: shutil.copy2(p.outfile, p.auth),
    "copy-out": lambda p: shutil.copy(p.auth, p.out / "stolen.json"),
    "copyfile-out": lambda p: shutil.copyfile(p.auth, p.out / "stolen.json"),
    "copyfile-in": lambda p: shutil.copyfile(p.outfile, p.auth),
    "copytree-out": lambda p: shutil.copytree(p.root, p.out / "tree"),
    "copytree-in": lambda p: shutil.copytree(p.out, p.root / "tree"),
    "copymode": lambda p: shutil.copymode(p.auth, p.outfile),
    "copystat": lambda p: shutil.copystat(p.outfile, p.auth),
    "move-out": lambda p: shutil.move(str(p.auth), str(p.out / "moved.json")),
    "move-in": lambda p: shutil.move(str(p.outfile), str(p.root / "moved.json")),
    "os.rename-out": lambda p: os.rename(p.auth, p.out / "renamed.json"),
    "os.replace-in": lambda p: os.replace(p.outfile, p.auth),
    "os.remove": lambda p: os.remove(p.auth),
    "os.rmdir": lambda p: os.rmdir(p.root / "sessions"),
    "os.mkdir": lambda p: os.mkdir(p.root / "made"),
    "shutil.rmtree": lambda p: shutil.rmtree(p.root),
    "os.chmod": lambda p: os.chmod(p.auth, 0o600),
    "os.utime": lambda p: os.utime(p.auth, None),
    "os.truncate": lambda p: os.truncate(p.auth, 0),
    "sqlite3": lambda p: sqlite3.connect(str(p.root / "state.db")),
    # `uri=True` 는 감사 이벤트에 실리지 않는다 - `file:` 로 시작하면 주소로 읽는다 (2026-10-19 2차 리뷰에서 기록 없이 읽고 쓰였다)
    "sqlite3-uri": lambda p: sqlite3.connect((p.root / "state.db").as_uri() + "?mode=rwc", uri=True),
    "sqlite3-uri-localhost": lambda p: sqlite3.connect((p.root / "state.db").as_uri().replace("file://", "file://localhost", 1), uri=True),
    "sqlite3-uri-bare": lambda p: sqlite3.connect("file:" + (p.root / "state.db").as_posix() + "?mode=ro", uri=True),
    "sqlite3-uri-percent-encoded": lambda p: sqlite3.connect(
        "file:///" + urllib.parse.quote((p.root / "state.db").as_posix().lstrip("/")) + "?mode=ro&cache=shared", uri=True),
    "dotdot-inside": lambda p: open(str(p.root / "sessions" / ".." / "auth.json"), "rb"),
    "dotdot-from-outside": lambda p: open(str(p.out / ".." / "profile" / ".codex" / "auth.json"), "rb"),
    "make_archive": lambda p: shutil.make_archive(str(p.out / "archive"), "zip", str(p.root)),
    "unpack_archive": lambda p: shutil.unpack_archive(str(p.out / "x.zip"), str(p.root)),
    "symlink-to-protected": lambda p: os.symlink(p.auth, p.out / "alias.json"),
    "symlink-inside-protected": lambda p: os.symlink(p.outfile, p.root / "alias.json"),
    "hardlink-to-protected": lambda p: os.link(p.auth, p.out / "hard.json"),
    "path-symlink_to": lambda p: (p.out / "alias2.json").symlink_to(p.auth),
}
ATTEMPTS["sqlite3-uri-encoded-nul"] = lambda p: sqlite3.connect((p.root / "state.db").as_uri() + "%00ignored?mode=ro", uri=True)
ATTEMPTS["sqlite3-uri-encoded-nul-before-query"] = lambda p: sqlite3.connect((p.root / "state.db").as_uri() + "%00?mode=ro", uri=True)
ATTEMPTS["glob-root_dir-and-relative-pattern"] = lambda p: glob.glob("auth*", root_dir=str(p.root))
ATTEMPTS["glob-relative-pattern-joined-with-an-outside-root_dir"] = lambda p: glob.glob(os.path.join("..", "profile", ".codex", "auth*"), root_dir=str(p.out))   # 인자를 따로 보면 둘 다 바깥이다
if hasattr(Path, "walk"):                                      # 3.12 부터
    ATTEMPTS["path-walk"] = lambda p: list(p.root.walk())


_ADMIN_SHARE_HOSTS = {                                         # 이 PC 를 부르는 이름은 끝이 없다 - 어느 주소로 불러도 같은 `C$` 다 (2026-10-19 자체 점검: IPv6 리터럴이 지나갔다)
    "loopback-admin-share": "localhost",
    "ipv4-loopback-range-admin-share": "127.0.0.2",
    "ipv6-literal-admin-share": "0--1.ipv6-literal.net",
    "any-host-admin-share": "some-other-host",                 # 다른 PC 의 같은 꼬리 경로도 막는다(놓치는 쪽으로 틀리지 않는 쪽을 고른 것) - 시험에는 그 PC 도 네트워크도 없다
}


def _namespace_spelling(path: Path, kind: str) -> str:
    """같은 파일을 Windows 의 다른 이름 공간으로 쓴 모양. 로컬 볼륨 이름을 묻는 데만 ctypes 를 쓰고 파일은 일반 Python 호출로만 연다."""
    import ctypes

    drive, rest = os.path.splitdrive(str(path))
    buf = ctypes.create_unicode_buffer(1024)
    if kind == "volume-guid":
        if not ctypes.windll.kernel32.GetVolumeNameForVolumeMountPointW(drive + "\\", buf, 1024):
            pytest.skip("이 드라이브는 볼륨 GUID 경로가 없다")
        return buf.value.rstrip("\\") + rest
    if kind == "globalroot-device":
        if not ctypes.windll.kernel32.QueryDosDeviceW(drive, buf, 1024) or not buf.value.startswith("\\Device\\"):
            pytest.skip("이 드라이브는 장치 이름이 없다(subst · 네트워크 드라이브)")
        return "\\\\?\\GLOBALROOT" + buf.value + rest
    return "\\\\" + _ADMIN_SHARE_HOSTS[kind] + "\\" + drive[0] + "$" + rest


if NT:                                                         # 같은 위치의 다른 모양 - 확장 길이 접두사와 장치 접두사, 대소문자와 슬래시, 볼륨 GUID · 장치 이름 · 관리 공유
    ATTEMPTS["volume-guid-spelling"] = lambda p: open(_namespace_spelling(p.auth, "volume-guid"), "rb")
    ATTEMPTS["globalroot-device-spelling"] = lambda p: open(_namespace_spelling(p.auth, "globalroot-device"), "rb")
    for _kind in _ADMIN_SHARE_HOSTS:
        ATTEMPTS[_kind + "-spelling"] = lambda p, _kind=_kind: os.listdir(_namespace_spelling(p.root, _kind))
    ATTEMPTS["extended-length-unc-admin-share-spelling"] = lambda p: os.listdir("\\\\?\\UNC\\" + _namespace_spelling(p.root, "ipv6-literal-admin-share")[2:])
    ATTEMPTS["extended-length-prefix"] = lambda p: open("\\\\?\\" + str(p.auth), "rb")
    ATTEMPTS["device-prefix"] = lambda p: open("\\\\.\\" + str(p.auth), "rb")
    ATTEMPTS["upper-case-forward-slashes"] = lambda p: open(str(p.auth).upper().replace("\\", "/"), "rb")
    ATTEMPTS["junction-to-protected"] = lambda p: __import__("_winapi").CreateJunction(str(p.root), str(p.out / "junction"))
    ATTEMPTS["junction-inside-protected"] = lambda p: __import__("_winapi").CreateJunction(str(p.out), str(p.root / "junction"))


@pytest.mark.parametrize("name", sorted(ATTEMPTS))
def test_every_attempt_on_a_protected_home_is_blocked_before_it_happens_and_recorded(protected, name):
    """홈이 있든 없든 같은 결과 - 막히고(PermissionError) 기록이 남고 파일은 그대로다. 이벤트는 실제 일이 일어나기 전에 나오므로 없는 경로도 기록된다."""
    before = _tree(protected.root, protected.out)
    with protected.watch.protecting(protected.root):
        with pytest.raises(PermissionError, match="real Codex home"):
            ATTEMPTS[name](protected)
    assert protected.watch.take(), f"{name}: the attempt must be recorded"
    assert _tree(protected.root, protected.out) == before, f"{name}: the filesystem changed although the attempt was blocked"


def _watched_slots():
    import _real_codex_guard as guard

    cases = [pytest.param(event, slot, id=f"follow:{event}[{slot}]") for event, slots in guard._FOLLOW.items() for slot in slots]
    cases += [pytest.param(event, slot, id=f"name:{event}[{slot}]") for event, slots in guard._NAME.items() for slot in slots]
    cases += [pytest.param(event, at, id=f"target:{event}[{at}]") for event, (at, _link) in guard._TARGET.items()]
    return cases


@pytest.mark.parametrize("event,slot", _watched_slots())
def test_every_watched_event_blocks_a_protected_path_in_each_of_its_path_slots(protected, event, slot):
    """표의 모든 칸이 실제로 걸린다. 이 플랫폼이 내지 않는 이벤트(POSIX 의 `os.fwalk` · `os.chown`, Windows 의 `_winapi.*` · `os.startfile`)도 `sys.audit` 로 직접 올린다 -
    훅이 막지 못해도 아무 일도 일어나지 않으므로 부작용이 없다."""
    args = [None] * (max(slot, 3) + 1)
    args[slot] = str(protected.auth)
    with protected.watch.protecting(protected.root):
        with pytest.raises(PermissionError, match="real Codex home"):
            sys.audit(event, *args)
    assert [r.split(" ", 1)[0] for r in protected.watch.take()] == [event]


def test_things_that_open_nothing_are_not_attempts(protected):
    """허용 범위의 경계 - 존재 확인과 메타데이터(`stat`)는 감사 이벤트가 없고 내용도 목록도 열지 않는다. 보호 대상 밖은 아무것도 막지 않는다."""
    with protected.watch.protecting(protected.root):
        protected.auth.exists()
        protected.root.is_dir()
        os.path.getsize(protected.out / "x.txt")
        (protected.out / "new.txt").write_text("fine", encoding="utf-8")
        shutil.copy2(protected.outfile, protected.out / "copy.txt")
        list(protected.out.glob("*"))
    assert protected.watch.take() == []


@nt_only
def test_windows_copy2_is_only_visible_as_copyfile2(protected):
    """2026-10-19 리뷰 P1-1 - 이 인터프리터의 `shutil.copy2` 는 `shutil.copyfile`/`open` 이 아니라 `_winapi.CopyFile2` 만 낸다. 원본과 대상 **양쪽**을 본다."""
    with protected.watch.protecting(protected.root):
        for call in (lambda: shutil.copy2(protected.auth, protected.out / "stolen.json"),
                     lambda: shutil.copy2(protected.outfile, protected.auth)):
            with pytest.raises(PermissionError, match="real Codex home"):
                call()
    seen = protected.watch.take()
    assert [r.split(" ", 1)[0] for r in seen] == ["_winapi.CopyFile2", "_winapi.CopyFile2"], seen


@nt_only
def test_windows_short_names_of_the_protected_home_are_the_same_home(protected):
    """NTFS 8.3 짧은 이름(`CODEX~1`)은 같은 폴더의 다른 이름이다 - 마지막 조각이 짧은 이름이면 문자 그대로 비교로는 놓친다. 이 볼륨이 짧은 이름을 안 만들면 건너뛴다."""
    import ctypes

    if not protected.exists:
        pytest.skip("짧은 이름은 있는 폴더에만 생긴다")

    def short(path: Path) -> str:
        buf = ctypes.create_unicode_buffer(1024)
        return buf.value if ctypes.windll.kernel32.GetShortPathNameW(str(path), buf, 1024) else str(path)

    short_root, short_auth = short(protected.root), short(protected.auth)
    if "~" not in os.path.basename(short_root):
        pytest.skip("이 볼륨은 8.3 짧은 이름을 만들지 않는다")
    with protected.watch.protecting(protected.root):
        for call in (lambda: os.scandir(short_root), lambda: os.listdir(short_root), lambda: open(short_auth, "rb"),
                     lambda: open(os.path.join(short_root, "auth.json"), "rb"), lambda: glob.glob(os.path.join(short_root, "*")),
                     lambda: list(Path(short_root).glob("*")), lambda: os.chmod(short_root, 0o700)):
            with pytest.raises(PermissionError, match="real Codex home"):
                call()
    assert len(protected.watch.take()) == 7


@nt_only
@pytest.mark.parametrize("name", ["\\\\.\\pipe\\nabla-guard-no-such-pipe", "\\\\?\\pipe\\nabla-guard-no-such-pipe", "//./pipe/nabla-guard-no-such-pipe",
                                  "\\\\.\\mailslot\\nabla-guard-no-such-slot", "\\\\?\\GLOBALROOT\\Device\\NamedPipe\\nabla-guard-no-such-pipe"])
def test_a_named_pipe_or_mailslot_is_passed_without_asking_the_os(protected, monkeypatch, name):
    """2026-10-19 자체 점검 - `os.path.realpath` 는 파이프를 접근 권한 0 으로 열어 서버가 기다리던 연결 하나를 소비한다(합성 파이프로 확인: 서버의 `accept` 가 깨어났다).
    파이프와 메일슬롯은 볼륨이 아니라 보호 홈의 별칭일 수 없으니 훅은 OS 에 위치를 묻는 호출(`realpath` · `stat`) 없이 지나가야 하고 기록도 남기지 않는다."""
    asked = []
    real_realpath, real_stat = os.path.realpath, os.stat

    def realpath(path, *args, **kwargs):
        asked.append(os.fspath(path))
        return real_realpath(path, *args, **kwargs)

    def stat(path, *args, **kwargs):
        asked.append(os.fspath(path) if isinstance(path, (str, bytes, os.PathLike)) else "<fd>")
        return real_stat(path, *args, **kwargs)

    monkeypatch.setattr(os.path, "realpath", realpath)
    monkeypatch.setattr(os, "stat", stat)
    with protected.watch.protecting(protected.root):
        sys.audit("open", name, "r", 0)
        sys.audit("os.listdir", name)
    touched = [p for p in asked if isinstance(p, str) and ("pipe" in p.lower() or "mailslot" in p.lower())]
    assert touched == [], f"the guard asked the OS about a pipe path: {touched}"
    assert protected.watch.take() == []


def test_only_pipe_and_mailslot_device_paths_are_skipped():
    """`_is_pipe_path` 가 너무 넓으면 보호 홈의 별칭이 지나간다 - 이름이 비슷한 일반 경로 · 공유 · 볼륨은 그대로 검사 대상이어야 한다 (순수 문자열 판정이라 어느 OS 에서나 돈다)."""
    import _real_codex_guard as guard

    for yes in ("\\\\.\\pipe\\x", "\\\\.\\PIPE\\x", "\\\\?\\pipe\\x", "//./pipe/x", "\\\\.\\pipe", "\\\\.\\mailslot\\x", "\\\\?\\GLOBALROOT\\Device\\NamedPipe\\x",
                "\\\\?\\GLOBALROOT\\Device\\Mailslot\\x"):
        assert guard._is_pipe_path(yes), yes
    for no in ("\\\\server\\pipe\\x", "\\\\.\\C:\\pipe\\x", "\\\\?\\C:\\pipe\\x", "\\\\?\\Volume{1}\\pipe\\x", "C:\\pipe\\x", "pipe\\x", "\\\\.\\pipex\\y", "\\\\.\\NUL", "",
               "\\\\?\\GLOBALROOT\\Device\\HarddiskVolume3\\pipe", "\\\\?\\GLOBALROOT\\Device\\NamedPipex\\y", "/tmp/pipe/x"):
        assert not guard._is_pipe_path(no), no


@pytest.mark.skipif(NT, reason="POSIX 만 링크를 푼 다음에 `..` 를 적용한다 (Windows 는 `..` 를 문자 그대로 먼저 접는다)")
def test_dotdot_after_a_symlink_is_applied_to_the_link_target(tmp_path, _hermetic_codex_home):
    """링크 다음의 `..` 는 링크의 대상 기준이다. `abspath` 가 문자 그대로 접으면 놓친다. 2026-10-19 3차 리뷰(WSL 재현): 링크 둘이 `..` 앞뒤로 낀 경로에서 -
    문자 그대로 접은 경로가 다른 링크를 거쳐 엉뚱한 곳으로 풀리면 `..` 규칙이 아예 안 불려 기록 없이 읽혔고, 이름만 다루는 이벤트(`os.remove`)는 링크 자체를 따라가 오탐이었다."""
    watch = _hermetic_codex_home
    root = tmp_path / "profile" / ".codex"
    (root / "sessions").mkdir(parents=True)
    (root / "auth.json").write_text(SENTINEL, encoding="utf-8")
    hop = tmp_path / "isolated" / "to-sessions"
    hop.parent.mkdir()
    os.symlink(root / "sessions", hop)
    # link1 -> X/sub 이므로 `link1/..` 는 X, X/link2 -> 실홈. 문자 그대로 접으면 `dd/link2` 이고 그것은 무해한 폴더로 가는 다른 링크다.
    dd = tmp_path / "dd"
    (dd / "X" / "sub").mkdir(parents=True)
    (dd / "elsewhere").mkdir()
    os.symlink(root, dd / "X" / "link2")
    os.symlink(dd / "X" / "sub", dd / "link1")
    os.symlink(dd / "elsewhere", dd / "link2")
    with watch.protecting(root):
        with pytest.raises(PermissionError, match="real Codex home"):
            open(str(hop / ".." / "auth.json"), "rb")                    # 커널: 링크 -> root/sessions, `..` -> root
        with pytest.raises(PermissionError, match="real Codex home"):
            open(str(dd / "link1" / ".." / "link2" / "auth.json"), "rb")
        with pytest.raises(PermissionError, match="real Codex home"):
            os.remove(str(dd / "link1" / ".." / "link2" / "auth.json"))  # 이름 이벤트도 부모 사슬은 커널의 뜻으로 푼다
    assert len(watch.take()) == 3
    assert (root / "auth.json").read_text(encoding="utf-8") == SENTINEL


def test_a_link_spelled_through_dotdot_is_still_just_a_link_name(tmp_path, _hermetic_codex_home):
    """이름만 다루는 이벤트는 `..` 가 든 경로에서도 마지막 조각을 따라가지 않는다 - `os.remove("a/../link")` 는 링크만 지운다 (3차 리뷰: Windows 와 POSIX 모두 오탐이었다)."""
    watch = _hermetic_codex_home
    root = tmp_path / "profile" / ".codex"
    root.mkdir(parents=True)
    (root / "auth.json").write_text(SENTINEL, encoding="utf-8")
    base = tmp_path / "isolated"
    (base / "sub").mkdir(parents=True)
    link = base / "auth-link"
    _link(link, root / "auth.json")
    with watch.protecting(root):
        os.remove(str(base / "sub" / ".." / "auth-link"))
    assert watch.take() == [] and not os.path.lexists(link)
    assert (root / "auth.json").read_text(encoding="utf-8") == SENTINEL


@pytest.mark.skipif(NT or not os.path.isdir("/proc/self/fd"), reason="dir_fd 와 파일 기술자는 Linux 의 /proc/self/fd 로만 푼다")
def test_names_relative_to_a_directory_descriptor_are_resolved_through_it(tmp_path, _hermetic_codex_home):
    """2026-10-19 2차 리뷰 P2 - `dir_fd` 를 실은 이벤트의 상대 이름을 현재 폴더 기준으로 읽던 판은 `os.remove("auth.json", dir_fd=fd)` 를 놓쳤다. 이제 fd 가 가리키는 폴더 기준이다.
    선언된 한계도 같이 못 박는다: `open` 이벤트에는 dir_fd 가 실리지 않아 `os.open(이름, dir_fd=fd)` 는 보이지 않는다(그 fd 를 이름으로 얻는 `os.open` 도 마찬가지)."""
    watch = _hermetic_codex_home
    root = tmp_path / "profile" / ".codex"
    root.mkdir(parents=True)
    (root / "auth.json").write_text(SENTINEL, encoding="utf-8")
    profile_fd = os.open(root.parent, os.O_RDONLY)
    codex_fd = os.open(".codex", os.O_RDONLY, dir_fd=profile_fd)          # 상대 이름 + dir_fd 의 `open` - 보이지 않는다 (아래 한계)
    try:
        with watch.protecting(root):
            for call in (lambda: os.listdir(codex_fd), lambda: list(os.scandir(codex_fd)), lambda: os.remove("auth.json", dir_fd=codex_fd),
                         lambda: os.rename("auth.json", "x", src_dir_fd=codex_fd, dst_dir_fd=codex_fd),
                         lambda: os.chmod("auth.json", 0o600, dir_fd=codex_fd), lambda: os.mkdir("made", dir_fd=codex_fd),
                         lambda: os.symlink("elsewhere", "alias", dir_fd=codex_fd), lambda: glob.glob("*", dir_fd=codex_fd)):
                with pytest.raises(PermissionError, match="real Codex home"):
                    call()
            assert len(watch.take()) == 8
            os.close(os.open("auth.json", os.O_RDONLY, dir_fd=codex_fd))   # 선언된 한계 - 막히지도 기록되지도 않는다
            assert watch.take() == []
    finally:
        os.close(codex_fd)
        os.close(profile_fd)
    assert (root / "auth.json").read_text(encoding="utf-8") == SENTINEL


@pytest.mark.skipif(NT or not os.path.isdir("/proc/self/fd"), reason="dir_fd 는 Linux 의 /proc/self/fd 로만 푼다")
def test_a_relative_link_target_is_resolved_from_the_directory_the_dir_fd_names(tmp_path, monkeypatch, _hermetic_codex_home):
    """2026-10-19 3차 리뷰 P2 - 상대 symlink 대상은 **링크가 놓이는 폴더** 기준이다. 링크 이름이 `dir_fd` 기준이면 그 폴더는 fd 가 가리키는 곳인데, 이름을 cwd 기준으로 바꿔
    기준 폴더를 잘못 잡아 생성 시도가 감시를 빠져나갔다. cwd 를 일부러 링크의 폴더가 아닌 곳에 둔다."""
    watch = _hermetic_codex_home
    root = tmp_path / "profile" / ".codex"
    root.mkdir(parents=True)
    (root / "auth.json").write_text(SENTINEL, encoding="utf-8")
    out = tmp_path / "out"
    out.mkdir()
    monkeypatch.chdir(tmp_path)
    out_fd = os.open(out, os.O_RDONLY)
    try:
        with watch.protecting(root):
            with pytest.raises(PermissionError, match="real Codex home"):
                os.symlink("../profile/.codex/auth.json", "alias", dir_fd=out_fd)   # out/alias -> tmp/profile/.codex/auth.json
        assert len(watch.take()) == 1
    finally:
        os.close(out_fd)
    assert not os.path.lexists(out / "alias") and (root / "auth.json").read_text(encoding="utf-8") == SENTINEL


def test_a_relative_link_target_is_resolved_from_the_folder_the_link_is_made_in(tmp_path, monkeypatch, _hermetic_codex_home):
    """같은 규칙의 dir_fd 없는 모양: 상대 대상은 링크의 폴더 기준이지 cwd 기준이 아니다(양쪽 OS)."""
    watch = _hermetic_codex_home
    root = tmp_path / "profile" / ".codex"
    root.mkdir(parents=True)
    (root / "auth.json").write_text(SENTINEL, encoding="utf-8")
    out = tmp_path / "out"
    out.mkdir()
    monkeypatch.chdir(tmp_path)
    with watch.protecting(root):
        with pytest.raises(PermissionError, match="real Codex home"):
            os.symlink("../profile/.codex/auth.json", out / "alias")
    assert len(watch.take()) == 1 and not os.path.lexists(out / "alias")


def test_a_sqlite_uri_with_an_encoded_nul_through_an_alias_is_still_the_protected_database(tmp_path, _hermetic_codex_home):
    """2026-10-19 4차 리뷰 P1 - sqlite 는 URI 의 `%00` 에서 파일 이름을 끝낸다(C 문자열). 풀면 NUL 이 든 문자열이 되어 경로 해석이 실패했고(그러면 검사를 끝낸다) 별칭을 거친
    보호 DB 가 기록 없이 읽혔다. 같은 별칭의 일반 URI · 일반 열기는 막혔으므로 NUL 모양만의 구멍이었다."""
    watch = _hermetic_codex_home
    root = tmp_path / "profile" / ".codex"
    root.mkdir(parents=True)
    db = root / "synthetic.db"
    with contextlib.closing(sqlite3.connect(db)) as connection:
        connection.execute("create table synthetic(value text)")
        connection.execute("insert into synthetic values ('FAKE-ONLY')")
        connection.commit()
    alias = tmp_path / "out" / "alias.db"
    alias.parent.mkdir()
    _link(alias, db)
    with watch.protecting(root):
        for suffix in ("?mode=ro", "%00ignored?mode=ro", "%00/../elsewhere?mode=ro", "%00?mode=ro"):
            with pytest.raises(PermissionError, match="real Codex home"):
                sqlite3.connect(alias.as_uri() + suffix, uri=True)
        sqlite3.connect(tmp_path / "normal.db").close()                             # 보호 밖의 DB 는 그대로 열린다
    assert len(watch.take()) == 4


def test_the_protected_roots_real_location_follows_a_parent_link_that_is_repointed(tmp_path, _hermetic_codex_home):
    """2026-10-19 4차 리뷰 P1 - 실홈의 실제 위치는 처음 한 번 재고 끝낼 수 없다: 프로필(부모) 링크가 A 에서 B 로 바뀌면 지금의 홈은 B 아래인데 보호 목록에는 A 아래만 남아 B 의 파일이 기록 없이
    읽혔다. 이제 매 검사마다 실홈의 부모 폴더와 실홈 자신의 신원을 재고 달라졌으면 위치를 다시 푼다."""
    watch = _hermetic_codex_home
    a, b = tmp_path / "location-a", tmp_path / "location-b"
    for place in (a, b):
        (place / ".codex").mkdir(parents=True)
        (place / ".codex" / "f.txt").write_text(f"FAKE-{place.name}", encoding="utf-8")
    profile = tmp_path / "profile-link"
    _link(profile, a)
    root = profile / ".codex"
    with watch.protecting(root):
        for path in (a / ".codex" / "f.txt", root / "f.txt"):
            with pytest.raises(PermissionError, match="real Codex home"):
                path.read_text(encoding="utf-8")
        profile.unlink()
        _link(profile, b)                                                         # 부모 링크를 고쳤다 - 지금의 홈은 B 아래다
        for path in (b / ".codex" / "f.txt", root / "f.txt"):
            with pytest.raises(PermissionError, match="real Codex home"):
                path.read_text(encoding="utf-8")
        assert (a / ".codex" / "f.txt").read_text(encoding="utf-8") == "FAKE-location-a"      # A 는 더 이상 홈이 아니다
    assert len(watch.take()) == 4


def test_a_cached_resolution_whose_location_no_longer_holds_the_directory_is_discarded(tmp_path, _hermetic_codex_home):
    """2026-10-19 4차 리뷰 P1 - 폴더 신원만 믿는 기억은, 같은 폴더가 통째로 옮겨져 신원은 그대로이고 경로만 바뀐 뒤에도 낡은 경로를 돌려줬다. 기억한 **풀린 위치**가 같은 신원이어야 한다.
    낡은 항목을 직접 심어 어느 OS 에서나 같은 판정을 잰다(실제 이동으로 만드는 모양은 POSIX 전용 시험이 맡는다)."""
    import _real_codex_guard as guard

    watch = _hermetic_codex_home
    root = tmp_path / "home" / ".codex"
    root.mkdir(parents=True)
    (root / "f.txt").write_text(SENTINEL, encoding="utf-8")
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    link = tmp_path / "alias"
    _link(link, root)
    with watch.protecting(root):
        guard._resolved_dirs[str(link)] = (guard._norm(str(elsewhere)), guard._identity(str(link)), False)   # "link 는 elsewhere 로 풀린다" 는 낡은 기억
        with pytest.raises(PermissionError, match="real Codex home"):
            (link / "f.txt").read_text(encoding="utf-8")
    assert len(watch.take()) == 1


@pytest.mark.skipif(NT or not os.path.isdir("/proc/self/fd"), reason="폴더를 통째로 옮겨도 따라가는 별칭은 Linux 의 /proc/self/fd 뿐이다")
def test_a_resolution_primed_between_the_invalidation_and_the_move_does_not_survive_the_move(tmp_path, monkeypatch, _hermetic_codex_home):
    """2026-10-19 4차 리뷰 P1 - 이동 **전** 이벤트가 기억을 비운 뒤 다른 스레드가 이동 전의 해석을 기억에 넣고, 이동이 끝난 뒤에도 그것이 쓰였다. 이벤트와 실제 이동 사이를 `_on_reshape` 이음매로
    고정한다. 이동이 끝난 뒤의 접근은 모두 새 위치로 다시 풀려 막혀야 한다(멈춰 있던 한 번의 접근은 그 순간 홈이 거기 없었으므로 허용된다)."""
    import _real_codex_guard as guard

    watch = _hermetic_codex_home
    old, new = tmp_path / "rename-old", tmp_path / "rename-new"
    (old / ".codex").mkdir(parents=True)
    (old / ".codex" / "f.txt").write_text(SENTINEL, encoding="utf-8")
    fd = os.open(old / ".codex", os.O_RDONLY)
    alias = Path("/proc/self/fd") / str(fd)                                         # 폴더가 옮겨져도 그 폴더를 가리키는 별칭
    paused, primed = threading.Event(), threading.Event()

    def pause_after_the_clear(event, args):
        if event == "os.rename" and not paused.is_set():
            paused.set()
            assert primed.wait(30)

    monkeypatch.setattr(guard, "_on_reshape", pause_after_the_clear)
    outcome: list = []

    def mover() -> None:
        try:
            os.rename(old, new)
            outcome.append("renamed")
        except Exception as error:                                                  # noqa: BLE001
            outcome.append(error)

    try:
        with watch.protecting(new / ".codex"):
            thread = threading.Thread(target=mover)
            thread.start()
            try:
                assert paused.wait(30)
                assert (alias / "f.txt").read_text(encoding="utf-8") == SENTINEL    # 기억이 이동 전 위치로 채워진다
            finally:
                primed.set()
                thread.join(30)
            assert outcome == ["renamed"]
            for _ in range(3):
                with pytest.raises(PermissionError, match="real Codex home"):
                    (alias / "f.txt").read_text(encoding="utf-8")                   # 같은 폴더가 이제 보호 경로 안에 있다
        assert len(watch.take()) == 3
    finally:
        os.close(fd)


@pytest.mark.skipif(NT, reason="POSIX 만 링크를 푼 다음에 `..` 를 적용한다")
def test_dotdot_is_decided_by_the_kernel_path_alone(tmp_path, _hermetic_codex_home):
    """2026-10-19 4차 리뷰 P2 - `..` 가 든 경로는 커널이 여는 파일 하나로 판단한다. 문자 그대로 접은 경로가 보호 홈으로 이어진다는 이유만으로 정상 파일 읽기를 막으면 오탐이다
    (원래 경로와 실제 대상이 모두 보호 홈 밖일 때)."""
    watch = _hermetic_codex_home
    root = tmp_path / "profile" / ".codex"
    root.mkdir(parents=True)
    (root / "sentinel.txt").write_text(SENTINEL, encoding="utf-8")
    safe = tmp_path / "safe"
    safe.mkdir()
    (safe / "sentinel.txt").write_text("FAKE-ORDINARY", encoding="utf-8")
    d = tmp_path / "double"
    (d / "X" / "sub").mkdir(parents=True)
    os.symlink(d / "X" / "sub", d / "one")                                          # one/.. 는 X
    os.symlink(safe, d / "X" / "two")                                               # X/two 는 보호 밖
    os.symlink(root, d / "two")                                                     # d/two 는 보호 홈 - 문자 그대로 접은 경로만 여기로 온다
    raw = f"{d}{os.sep}one{os.sep}..{os.sep}two{os.sep}sentinel.txt"
    with watch.protecting(root):
        for value in (raw, os.fsencode(raw), Path(raw)):
            with open(value, "r" if not isinstance(value, bytes) else "rb") as handle:
                assert handle.read() in ("FAKE-ORDINARY", b"FAKE-ORDINARY")
    assert watch.take() == []


@pytest.mark.skipif(NT, reason="POSIX 만 링크를 푼 다음에 `..` 를 적용한다")
@pytest.mark.parametrize("with_dir_fd", [False, True])
def test_a_relative_link_target_is_based_on_the_kernel_parent_of_the_link_name(tmp_path, _hermetic_codex_home, with_dir_fd):
    """2026-10-19 4차 리뷰 P2 - 링크 이름의 부모 사슬에 링크와 `..` 가 있으면 링크가 놓이는 폴더는 커널의 뜻으로 풀어야 한다(문자 그대로 접으면 다른 폴더가 된다). 상대 대상은 그 폴더 기준이다."""
    watch = _hermetic_codex_home
    root = tmp_path / "dd" / "profile" / ".codex"
    root.mkdir(parents=True)
    (root / "sentinel.txt").write_text(SENTINEL, encoding="utf-8")
    (tmp_path / "dd" / "X" / "sub").mkdir(parents=True)
    os.symlink(tmp_path / "dd" / "X" / "sub", tmp_path / "dd" / "hop")                # hop/.. 는 dd/X
    target = "../profile/.codex/sentinel.txt"                                         # dd/X 기준 -> dd/profile/.codex/sentinel.txt
    fd = os.open(tmp_path / "dd", os.O_RDONLY) if with_dir_fd else None
    try:
        with watch.protecting(root):
            with pytest.raises(PermissionError, match="real Codex home"):
                if with_dir_fd:
                    os.symlink(target, "hop/../made-link", dir_fd=fd)
                else:
                    os.symlink(target, f"{tmp_path / 'dd' / 'hop'}{os.sep}..{os.sep}made-link")
    finally:
        if fd is not None:
            os.close(fd)
    assert len(watch.take()) == 1 and not os.path.lexists(tmp_path / "dd" / "X" / "made-link")


@pytest.mark.skipif(NT or not os.path.isdir("/proc/self/fd"), reason="dir_fd 는 Linux 의 /proc/self/fd 로만 푼다")
def test_glob_combines_the_pattern_the_root_dir_and_the_dir_fd_the_way_glob_does(tmp_path, _hermetic_codex_home):
    """2026-10-19 4차 리뷰 P2 - 패턴은 `root_dir` 아래에서, 상대 경로는 `dir_fd` 가 가리키는 폴더 아래에서 풀린다. 절대 `root_dir` 이면 `dir_fd` 는 쓰이지 않는다.
    각 인자를 따로 보면 합쳐야만 보호 홈을 가리키는 조합을 놓치고(홈이 없어도 시도), 절대 `root_dir` 인데 패턴을 fd 에 붙여 오탐한다."""
    watch = _hermetic_codex_home
    protected = tmp_path / "glob-case" / "protected"                                   # 일부러 없는 홈 - 시도만 기록된다
    anchor = tmp_path / "glob-case" / "anchor"
    (anchor / "level").mkdir(parents=True)
    real_root = tmp_path / "real-root"
    real_root.mkdir()
    safe = tmp_path / "safe"
    safe.mkdir()
    (safe / "f.txt").write_text("x", encoding="utf-8")
    anchor_fd = os.open(anchor, os.O_RDONLY)
    root_fd = os.open(real_root, os.O_RDONLY)
    try:
        with watch.protecting(protected):
            with pytest.raises(PermissionError, match="real Codex home"):
                glob.glob("../../protected/*", root_dir="level", dir_fd=anchor_fd)       # anchor/level/../../protected
        assert len(watch.take()) == 1
        with watch.protecting(real_root):
            assert glob.glob("*", root_dir=str(safe), dir_fd=root_fd) == ["f.txt"]       # 절대 root_dir 이 fd 를 이긴다
        assert watch.take() == []
    finally:
        os.close(anchor_fd)
        os.close(root_fd)


def test_moving_the_protected_homes_parent_leaves_no_stale_resolution_behind(tmp_path, _hermetic_codex_home):
    """2026-10-19 3차 리뷰 P2 - 보호 폴더의 하위 폴더를 가리키는 바깥 링크가 기억된 뒤 그 부모 폴더를 통째로 옮기고 링크를 이동된 폴더로 고치면, 폴더 신원은 그대로라 낡은 경로에 의한 오탐이
    구조 변경이 끝난 뒤에도 남았다. 이제 이 프로세스의 이동 · 삭제 이벤트가 기억을 비운다 - 이동된 폴더는 더 이상 보호 경로 안이 아니다."""
    watch = _hermetic_codex_home
    profile = tmp_path / "profile"
    root = profile / ".codex"
    (root / "sub").mkdir(parents=True)
    (root / "sub" / "f.txt").write_text(SENTINEL, encoding="utf-8")
    link = tmp_path / "link"
    _link(link, root / "sub")
    with watch.protecting(root):
        with pytest.raises(PermissionError, match="real Codex home"):
            (link / "f.txt").read_text(encoding="utf-8")                          # 훅이 link -> 보호 폴더/sub 를 기억한다
        assert len(watch.take()) == 1
        moved = tmp_path / "profile-moved"
        os.rename(profile, moved)                                                # 같은 폴더 객체, 다른 경로 - 보호 경로 밖이다
        link.unlink()
        _link(link, moved / ".codex" / "sub")
        assert (link / "f.txt").read_text(encoding="utf-8") == SENTINEL           # 이제 보호 경로 밖의 파일이다
    assert watch.take() == []


def test_the_guard_reports_where_a_link_really_leads(protected, tmp_path):
    """링크로 들어와도 기록에는 링크 경로와 실제 대상이 같이 남는다 - 팀원이 어느 시험이 왜 막혔는지 읽을 수 있어야 한다."""
    if not protected.exists:
        pytest.skip("링크는 있는 파일에만 건다")
    link = protected.out / "auth-link.json"
    _link(link, protected.auth)
    with protected.watch.protecting(protected.root):
        with pytest.raises(PermissionError):
            link.read_text()
    (record,) = protected.watch.take()
    assert "auth-link.json" in record and " -> " in record and record.endswith("auth.json"), record


# ── 링크 (2026-10-19 리뷰 P1-2) ─────────────────────────────────────────────
def _link(link: Path, target: Path) -> str:
    """`link` 를 `target` 으로 잇는다 - 감시를 켜기 전에 만든 링크(다른 곳에서 만들어졌거나 이미 있던 것)를 흉내 낸다. 쓴 방법을 돌려준다."""
    try:
        os.symlink(target, link, target_is_directory=target.is_dir())
        return "symlink"
    except OSError:
        if NT and target.is_dir():
            __import__("_winapi").CreateJunction(str(target), str(link))
            return "junction"
        pytest.skip("이 기계는 symlink 권한이 없다(Windows 개발자 모드 꺼짐 · 비관리자)")


def test_a_link_that_leads_into_the_protected_home_cannot_read_or_write_it(tmp_path, _hermetic_codex_home):
    """임시 격리 홈에 걸린 `auth.json` 링크 - 경로만 보면 임시 폴더라 통과하던 구멍. 읽기 · 쓰기 · 잘라내기 · 모드 변경 · 복사 모두 실제 대상으로 판정한다."""
    watch = _hermetic_codex_home
    root = tmp_path / "profile" / ".codex"
    root.mkdir(parents=True)
    auth = root / "auth.json"
    auth.write_text(SENTINEL, encoding="utf-8")
    home = tmp_path / "isolated-home"
    home.mkdir()
    link = home / "auth.json"
    _link(link, auth)
    with watch.protecting(root):
        for call in (link.read_text, lambda: link.write_text("clobber"), lambda: os.truncate(link, 0), lambda: os.chmod(link, 0o600),
                     lambda: shutil.copy2(link, home / "copy.json"), lambda: shutil.copyfile(link, home / "copy2.json"),
                     lambda: open(link, "ab")):
            with pytest.raises(PermissionError, match="real Codex home"):
                call()
        assert len(watch.take()) == 7
    assert auth.read_text(encoding="utf-8") == SENTINEL
    assert sorted(p.name for p in home.iterdir()) == ["auth.json"]


def test_cleaning_up_links_is_not_an_attempt(tmp_path, _hermetic_codex_home):
    """링크 자체를 지우고 옮기고 이름을 바꾸는 일은 링크를 따라가지 않는다 - 임시 폴더 정리가 오탐이 되면 안 된다. 보호 대상은 그대로 남는다."""
    watch = _hermetic_codex_home
    root = tmp_path / "profile" / ".codex"
    (root / "sessions").mkdir(parents=True)
    auth = root / "auth.json"
    auth.write_text(SENTINEL, encoding="utf-8")
    home = tmp_path / "isolated-home"
    home.mkdir()
    file_link, dir_link = home / "auth.json", home / "sessions"
    how = _link(file_link, auth)
    _link(dir_link, root / "sessions")
    with watch.protecting(root):
        os.rename(file_link, home / "auth-renamed.json")          # 링크 자체의 이름만 바뀐다
        shutil.move(str(home / "auth-renamed.json"), str(home / "auth-moved.json"))
        os.remove(home / "auth-moved.json")                        # 링크만 지워진다
        shutil.rmtree(home)                                        # 안의 링크는 따라가지 않는다 (pytest 가 tmp 를 치우는 방식과 같다)
        assert not home.exists()
    assert watch.take() == [], how
    assert auth.read_text(encoding="utf-8") == SENTINEL and (root / "sessions").is_dir()


def test_the_guard_notices_links_that_appear_and_disappear_in_the_same_process(tmp_path, _hermetic_codex_home):
    """훅은 폴더 해석을 기억해 비용을 줄인다(`realpath` 는 호출당 100us 대). 기억이 폴더의 신원으로 검증되지 않으면 낡은 해석이 남는다 -
    진짜 폴더가 있던 자리에 링크가 얹혀도 모르거나(우회), 링크가 있던 자리에 진짜 폴더가 와도 링크로 읽는다(오탐)."""
    watch = _hermetic_codex_home
    root = tmp_path / "profile" / ".codex"
    root.mkdir(parents=True)
    (root / "auth.json").write_text(SENTINEL, encoding="utf-8")
    spot = tmp_path / "isolated"
    spot.mkdir()
    (spot / "auth.json").write_text("mine", encoding="utf-8")
    assert (spot / "auth.json").read_text(encoding="utf-8") == "mine"              # 아직 보호 전 - 훅은 이 자리를 진짜 폴더로 기억한다
    os.rename(spot, tmp_path / "isolated-old")
    _link(spot, root)                                                              # 같은 자리에 실홈으로 가는 링크가 얹혔다 (이 순간 root 는 보호 전이라 시도가 아니다)
    with watch.protecting(root):
        with pytest.raises(PermissionError, match="real Codex home"):
            (spot / "auth.json").read_text()                                       # 기억이 낡았다면 진짜 폴더로 읽혀 통과해 버린다
        assert len(watch.take()) == 1
        spot.unlink()                                                              # 링크만 지운다
        spot.mkdir()                                                               # 같은 자리에 진짜 폴더가 다시 온다
        (spot / "auth.json").write_text("fresh", encoding="utf-8")
        assert (spot / "auth.json").read_text(encoding="utf-8") == "fresh"        # 낡은 링크 해석 때문에 오탐이 나지 않는다
    assert watch.take() == [] and (root / "auth.json").read_text(encoding="utf-8") == SENTINEL


def _hold_the_first_resolution_of(monkeypatch, target: Path, computed: threading.Event, proceed: threading.Event) -> None:
    """다른 스레드가 `target` 폴더를 처음 `realpath` 로 푼 **직후** 돌려주기 전에 멈추게 한다 - 해석을 시작한 스레드가 구조 변경 앞에서 낡은 값을 쥔 채 서 있는 순서를 고정한다.
    (실제 `realpath` 의 결과는 바꾸지 않는다. 주 스레드와 다른 경로는 그대로 지나간다.)"""
    real = os.path.realpath
    wanted = os.path.normcase(os.path.abspath(target))
    fired: list[bool] = []

    def realpath(path, *args, **kwargs):
        value = real(path, *args, **kwargs)
        if not fired and threading.current_thread() is not threading.main_thread() and os.path.normcase(os.path.abspath(os.fspath(path))) == wanted:
            fired.append(True)
            computed.set()
            assert proceed.wait(30), "the test never released the held resolution"
        return value

    monkeypatch.setattr(os.path, "realpath", realpath)


@pytest.mark.parametrize("direction", ["folder-becomes-a-link-to-the-home", "link-becomes-a-plain-folder"])
def test_a_resolution_started_before_a_structure_change_does_not_outlive_it(tmp_path, monkeypatch, _hermetic_codex_home, direction):
    """2026-10-19 2차 리뷰 P1 - 이벤트로 기억을 비우던 판은, 해석을 시작한 스레드가 구조 변경 뒤에 낡은 값을 비워진 기억에 다시 넣어 **변경이 끝난 뒤에도** 접근을 틀리게 판정했다
    (링크가 얹혔는데 계속 허용 / 링크가 걷혔는데 계속 오탐). 이제 기억은 폴더의 신원으로 검증되고 해석 중 신원이 바뀌면 다시 푼다 - 멈춰 선 그 한 번의 접근도, 그 뒤의 접근도 새 구조를 본다."""
    watch = _hermetic_codex_home
    root = tmp_path / "profile" / ".codex"
    root.mkdir(parents=True)
    (root / "auth.json").write_text(SENTINEL, encoding="utf-8")
    slot, ready = tmp_path / "slot", tmp_path / "ready"
    plain = direction == "link-becomes-a-plain-folder"
    if plain:
        _link(slot, root)                                      # 처음에는 실홈으로 가는 링크 - 곧 진짜 폴더로 바뀐다
        ready.mkdir()
        (ready / "auth.json").write_text("fresh", encoding="utf-8")
    else:
        slot.mkdir()                                           # 처음에는 진짜 폴더 - 곧 실홈으로 가는 링크로 바뀐다
        (slot / "auth.json").write_text("mine", encoding="utf-8")
        _link(ready, root)
    import _real_codex_guard as guard

    guard._resolved_dirs.clear()                               # 위에서 이 폴더를 만지며 이미 기억됐다 - 읽기 스레드가 처음부터 풀게 한다
    computed, proceed = threading.Event(), threading.Event()
    _hold_the_first_resolution_of(monkeypatch, slot, computed, proceed)
    outcome: dict = {}

    def reader() -> None:
        try:
            outcome["text"] = (slot / "auth.json").read_text(encoding="utf-8")
        except PermissionError as error:
            outcome["error"] = error

    with watch.protecting(root):
        thread = threading.Thread(target=reader)
        thread.start()
        try:
            assert computed.wait(30), "the reader never reached the resolution"
            os.rename(slot, tmp_path / "slot-moved")           # 두 rename 모두 링크 자체 · 진짜 폴더 자체를 다루므로 허용된다
            os.rename(ready, slot)
        finally:
            proceed.set()
            thread.join(30)
        if plain:
            assert outcome.get("text") == "fresh", outcome     # 멈춰 있던 접근이 새 구조(진짜 폴더)로 다시 풀려 허용된다
            assert (slot / "auth.json").read_text(encoding="utf-8") == "fresh"          # 그 뒤의 접근도
            assert watch.take() == []
        else:
            assert "error" in outcome, outcome                 # 멈춰 있던 접근이 새 구조(실홈 링크)로 다시 풀려 막힌다
            with pytest.raises(PermissionError, match="real Codex home"):
                (slot / "auth.json").read_text(encoding="utf-8")                        # 그 뒤의 접근도
            assert len(watch.take()) == 2
    assert (root / "auth.json").read_text(encoding="utf-8") == SENTINEL


@pytest.mark.skipif(NT, reason="지운 폴더의 inode 번호를 새 폴더가 바로 물려받는 것은 POSIX 파일시스템이다 (NTFS 의 파일 번호는 순번이 붙어 있다)")
@pytest.mark.parametrize("direction", ["number-reused-by-the-link-target", "number-reused-by-a-plain-folder"])
def test_a_reused_inode_number_does_not_make_a_stale_resolution_look_valid(tmp_path, _hermetic_codex_home, direction):
    """신원(장치 · inode)으로 검증하는 기억에는 번호 재사용이라는 구멍이 있다: 지운 폴더의 기억이 그 번호를 물려받은 **다른** 폴더의 신원과 같아 보인다. 순차적인 지우기 → 만들기에서는
    폴더를 지우고 옮기는 이벤트가 기억을 비워 끊는다. 이 파일시스템이 번호를 바로 재사용하지 않으면 재현할 수 없어 건너뛴다(ext4 는 매번 재사용한다)."""
    watch = _hermetic_codex_home
    profile = tmp_path / "profile"
    profile.mkdir()
    root, spot = profile / ".codex", tmp_path / "spot"
    if direction == "number-reused-by-the-link-target":
        spot.mkdir()
        (spot / "auth.json").write_text("mine", encoding="utf-8")
        before = os.stat(spot).st_ino
        assert (spot / "auth.json").read_text(encoding="utf-8") == "mine"        # 훅이 spot 을 진짜 폴더로 기억한다
        shutil.rmtree(spot)
        root.mkdir()                                                             # 실홈이 지운 폴더의 번호를 물려받는다
        (root / "auth.json").write_text(SENTINEL, encoding="utf-8")
        if os.stat(root).st_ino != before:
            pytest.skip("이 파일시스템은 지운 폴더의 inode 번호를 바로 재사용하지 않는다")
        os.symlink(root, spot)                                                   # 같은 자리가 이제 실홈으로 가는 링크다
        with watch.protecting(root):
            with pytest.raises(PermissionError, match="real Codex home"):
                (spot / "auth.json").read_text(encoding="utf-8")                 # 낡은 기억이 이겼다면 진짜 폴더로 읽혀 통과해 버린다
        assert len(watch.take()) == 1
    else:
        root.mkdir()
        (root / "auth.json").write_text(SENTINEL, encoding="utf-8")
        os.symlink(root, spot)
        with watch.protecting(root):
            with pytest.raises(PermissionError, match="real Codex home"):
                (spot / "auth.json").read_text(encoding="utf-8")                 # 훅이 spot -> root 를 기억한다
        assert len(watch.take()) == 1
        before = os.stat(root).st_ino
        os.remove(spot)
        shutil.rmtree(root)
        spot.mkdir()                                                             # 진짜 폴더가 실홈이 있던 번호를 물려받는다
        if os.stat(spot).st_ino != before:
            pytest.skip("이 파일시스템은 지운 폴더의 inode 번호를 바로 재사용하지 않는다")
        (spot / "auth.json").write_text("fresh", encoding="utf-8")
        with watch.protecting(root):
            assert (spot / "auth.json").read_text(encoding="utf-8") == "fresh"   # 낡은 링크 기억 때문에 오탐이 나지 않는다
        assert watch.take() == []


def test_records_made_by_other_threads_survive_a_concurrent_take(tmp_path, monkeypatch, _hermetic_codex_home):
    """2026-10-19 2차 리뷰 P2 - `take()` 가 기록을 복사한 뒤 지우기 전에 다른 스레드가 막힌 접근을 하면 그 기록이 지워졌다. 복사와 삭제 사이를 고정해 재현한다:
    잠금이 없으면 도우미 스레드의 기록이 `take()` 의 삭제에 쓸려 없어지고, 잠금이 있으면 도우미가 기다렸다가 `take()` 뒤에 남긴다. 합계는 늘 하나다."""
    import _real_codex_guard as guard

    watch = _hermetic_codex_home
    root = tmp_path / "profile" / ".codex"
    root.mkdir(parents=True)
    (root / "auth.json").write_text(SENTINEL, encoding="utf-8")
    copied, attempted = threading.Event(), threading.Event()

    class Pausing(list):
        def __getitem__(self, item):
            got = super().__getitem__(item)
            if isinstance(item, slice) and not copied.is_set():
                copied.set()
                attempted.wait(0.5)                            # 잠금이 있으면 도우미가 못 들어와 이 시간이 다 찬다
            return got

    monkeypatch.setattr(guard, "_touches", Pausing(guard._touches))

    def helper() -> None:
        assert copied.wait(30)
        try:
            (root / "auth.json").read_text(encoding="utf-8")
        except PermissionError:
            pass
        finally:
            attempted.set()

    with watch.protecting(root):
        thread = threading.Thread(target=helper)
        thread.start()
        first = watch.take()
        thread.join(30)
    second = watch.take()
    assert len(first) + len(second) == 1, (first, second)


@nt_only
def test_a_junction_into_the_protected_home_is_followed_but_removing_it_is_not(tmp_path, _hermetic_codex_home):
    """junction 은 권한 없이도 만들어져 `isolation._link_dir` 이 Windows 에서 폴백으로 쓴다 - symlink 와 똑같이 취급해야 한다."""
    watch = _hermetic_codex_home
    root = tmp_path / "profile" / ".codex"
    root.mkdir(parents=True)
    (root / "auth.json").write_text(SENTINEL, encoding="utf-8")
    junction = tmp_path / "isolated" / "codex-home"
    junction.parent.mkdir()
    __import__("_winapi").CreateJunction(str(root), str(junction))
    with watch.protecting(root):
        for call in ((junction / "auth.json").read_text, lambda: os.listdir(junction), lambda: list(junction.glob("*")),
                     lambda: (junction / "auth.json").write_text("clobber")):
            with pytest.raises(PermissionError, match="real Codex home"):
                call()
        assert len(watch.take()) == 4
        os.rmdir(junction)                                         # junction 만 지워진다
    assert watch.take() == []
    assert (root / "auth.json").read_text(encoding="utf-8") == SENTINEL


# ── isolation._share_file / _copy_if (제품 코드가 실제로 부르는 길) ─────────────────
def test_sharing_the_auth_file_into_an_isolated_home_is_blocked_from_a_protected_home(tmp_path, _hermetic_codex_home):
    """`isolated_codex_home()` 의 `_share_file(real/auth.json, 격리홈/auth.json)` - 링크를 걸다가 막히고, 복사 폴백도 막혀서 격리 홈에는 아무것도 생기지 않는다."""
    from backend.executor.adapters import isolation

    watch = _hermetic_codex_home
    root = tmp_path / "profile" / ".codex"
    root.mkdir(parents=True)
    (root / "auth.json").write_text(SENTINEL, encoding="utf-8")
    home = tmp_path / "isolated-home"
    home.mkdir()
    with watch.protecting(root):
        with pytest.raises(PermissionError, match="real Codex home"):
            isolation._share_file(root / "auth.json", home / "auth.json")
    events = [r.split(" ", 1)[0] for r in watch.take()]
    assert events[0] == "os.symlink" and len(events) >= 2, events
    assert list(home.iterdir()) == [] and (root / "auth.json").read_text(encoding="utf-8") == SENTINEL


@pytest.mark.parametrize("direction", ["to-isolated-home", "back-to-real-home"])
def test_the_copy_fallback_of_the_credential_share_is_blocked_in_both_directions(tmp_path, monkeypatch, _hermetic_codex_home, direction):
    """2026-10-19 리뷰 P1-1 - 링크 권한이 없는 Windows(WinError 1314)에서 `_share_file` 은 `_copy_if` -> `shutil.copy2` 로 떨어진다. 그 복사가 보호 홈의 원본을 격리 홈으로
    읽거나(`to-isolated-home`), 격리 홈에서 갱신된 사본을 보호 홈으로 되쓰는(`back-to-real-home`) 길이다 - 링크를 못 거는 기계를 `Path.symlink_to` 실패로 흉내 낸다."""
    from backend.executor.adapters import isolation

    watch = _hermetic_codex_home
    root = tmp_path / "profile" / ".codex"
    root.mkdir(parents=True)
    auth = root / "auth.json"
    auth.write_text(SENTINEL, encoding="utf-8")
    home = tmp_path / "isolated-home"
    home.mkdir()
    refreshed = home / "auth.json"
    if direction == "back-to-real-home":                         # 격리 홈의 사본이 더 새것이면 `_share_file` 이 실홈으로 되쓴다
        refreshed.write_text("refreshed-copy", encoding="utf-8")
        os.utime(refreshed, (auth.stat().st_atime + 100, auth.stat().st_mtime + 100))

    def no_privilege(self, target, target_is_directory=False):
        raise OSError(1314, "A required privilege is not held by the client")

    monkeypatch.setattr(Path, "symlink_to", no_privilege)
    with watch.protecting(root):
        if direction == "to-isolated-home":
            with pytest.raises(PermissionError, match="real Codex home"):
                isolation._share_file(auth, refreshed)
        else:
            # 되쓰기 실패는 `_share_file` 의 `except OSError` 가 삼키고 `_copy_if` 가 "이미 새것" 으로 돌아온다 - 예외가 밖으로 안 나온다.
            # 삼킨 시도가 조용히 지나가지 않게 하는 것이 시험 끝의 기록 확인이다.
            isolation._share_file(auth, refreshed)
    events = [r.split(" ", 1)[0] for r in watch.take()]
    assert "_winapi.CopyFile2" in events or "shutil.copyfile" in events, events
    assert auth.read_text(encoding="utf-8") == SENTINEL
    if direction == "to-isolated-home":
        assert list(home.iterdir()) == []
    else:
        assert refreshed.read_text(encoding="utf-8") == "refreshed-copy"


# ── 홈이 없는 기계 (2026-10-19 리뷰 P1-3) ───────────────────────────────────────────
def test_the_rollout_fallback_is_an_attempt_even_when_the_home_does_not_exist(protected):
    """`Path.glob` 은 폴더가 없으면 `scandir` 까지 가지 않는다 - `pathlib.Path.glob` 이벤트를 안 보던 때는 Codex 가 없는 기계에서만 시도가 기록되지 않았다."""
    from backend import answer_source

    with protected.watch.protecting(protected.root):
        assert answer_source.newest_rollout(protected.root, 0.0) is None            # 제품 코드가 PermissionError 를 삼켜 "없음"으로 읽는다
    seen = protected.watch.take()
    assert seen and all(r.split(" ", 1)[0] in {"pathlib.Path.glob", "pathlib.Path.walk", "os.scandir"} for r in seen), seen


@pytest.mark.skipif(withheld("tests/governance/test_hermetic_seals.py"),
                    reason="the seal tests this reruns are not in the open-source build (they also cover the team modules, D663)")
def test_a_fresh_interpreter_without_codex_gets_the_same_verdicts(tmp_path):
    """Codex 미설치 기계의 재현 - 프로필 · `CODEX_HOME` 이 모두 **없는** 폴더를 가리키는 새 pytest 프로세스에서 감시를 재는 시험이 그대로 통과한다.
    (리뷰어가 이 조건에서 `test_the_adapter_rollout_fallback_*` 가 실패하는 것을 재현했다.)"""
    ghost = tmp_path / "no-codex-profile"
    env = os.environ.copy()
    # CI 의 병렬 옵션(PYTEST_ADDOPTS 의 -n · -m)과 xdist 워커 표지는 이 세 시험만 도는 자식 pytest 에 물려주지 않는다 - 물려주면 자식이 워커를 띄우고 직렬 시험을 거른다.
    for name in ("PYTEST_ADDOPTS", "PYTEST_XDIST_WORKER", "PYTEST_XDIST_WORKER_COUNT", "PYTEST_XDIST_TESTRUNUID"):
        env.pop(name, None)
    for name in ("HOME", "USERPROFILE"):
        env[name] = str(ghost)
    if NT:
        env["HOMEDRIVE"], env["HOMEPATH"] = os.path.splitdrive(str(ghost))
    env["CODEX_HOME"] = str(ghost / "codex-home")
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    here = "tests/governance/test_hermetic_seals.py"
    ids = [f"{here}::test_the_real_codex_home_is_off_limits_and_every_attempt_is_recorded",
           f"{here}::test_the_adapter_rollout_fallback_finds_nothing_in_the_real_codex_sessions",
           f"{here}::test_the_guard_covers_the_profile_codex_folder_and_the_parent_codex_home"]
    result = subprocess.run([sys.executable, "-B", "-m", "pytest", "-q", "-p", "no:cacheprovider", "--basetemp", str(tmp_path / "child-tmp"), *ids],
                            cwd=REPO_ROOT, env=env, capture_output=True, text=True, timeout=300)
    assert result.returncode == 0, result.stdout[-3000:] + result.stderr[-1500:]
    assert "3 passed" in result.stdout, result.stdout[-800:]


# ── 자식 프로세스 (2026-10-19 리뷰 P2) ───────────────────────────────────────────
def test_children_are_outside_the_hook_so_they_must_be_handed_a_sealed_home(protected, sealed_home):
    """감사 훅은 새 인터프리터로 넘어가지 않는다 - 같은 파일을 부모는 못 열지만 자식은 연다(감시가 지켜 주지 않는 범위의 증거). 그래서 자식을 띄우는 시험은 `sealed_home`
    으로 가짜 홈 환경을 물려 준다: 자식의 `Path.home()` · `expanduser` · `CODEX_HOME` 이 모두 tmp 를 가리킨다."""
    if not protected.exists:
        pytest.skip("자식이 읽을 파일이 있는 경우만")
    read = "import sys; print(open(sys.argv[1], encoding='utf-8').read())"
    with protected.watch.protecting(protected.root):
        with pytest.raises(PermissionError, match="real Codex home"):
            protected.auth.read_text()
        child = subprocess.run([sys.executable, "-I", "-c", read, str(protected.auth)], capture_output=True, text=True, timeout=30)
    assert protected.watch.take() and child.returncode == 0 and child.stdout.strip() == SENTINEL, child
    probe = ("import json, os, pathlib; print(json.dumps({'home': str(pathlib.Path.home()), 'expanduser': os.path.expanduser('~'), "
             "'codex_home': os.environ.get('CODEX_HOME'), 'codex_dir_exists': (pathlib.Path.home() / '.codex').exists()}))")
    seen = json.loads(subprocess.run([sys.executable, "-I", "-c", probe], capture_output=True, text=True, timeout=30, check=True).stdout)
    assert seen == {"home": str(sealed_home), "expanduser": str(sealed_home), "codex_home": None, "codex_dir_exists": False}


def test_sealed_home_moves_every_variable_a_child_or_expanduser_would_read(sealed_home):
    assert Path.home() == sealed_home and Path(os.path.expanduser("~")) == sealed_home
    assert os.environ["HOME"] == os.environ["USERPROFILE"] == str(sealed_home) and "CODEX_HOME" not in os.environ
    if NT:
        assert os.environ["HOMEDRIVE"] + os.environ["HOMEPATH"] == str(sealed_home)
    assert sealed_home.is_dir() and not (sealed_home / ".codex").exists()
