"""루프백 상대의 주인 확인(`backend/loopback_peer.py`, R1 P0) - 진짜 소켓 · 진짜 OS 연결표로 잰다."""
from __future__ import annotations

import os
import socket
import sys

import pytest

from backend import loopback_peer

SUPPORTED = sys.platform in ("win32", "darwin") or sys.platform.startswith("linux")


def pair(family: int, host: str):
    try:
        server = socket.socket(family)
        server.bind((host, 0))
    except OSError:
        pytest.skip(f"{host} is not available here")
    server.listen(4)
    client = socket.create_connection((host, server.getsockname()[1]))
    return server, client


@pytest.mark.skipif(not SUPPORTED, reason="the peer check answers only on Windows, Linux and macOS")
@pytest.mark.parametrize("family,host", [(socket.AF_INET, "127.0.0.1"), (socket.AF_INET6, "::1")])
def test_a_listener_of_this_process_is_this_users_before_and_after_accept(family, host):
    server, client = pair(family, host)
    try:
        # 받기 전 - Windows 는 연결표가 리스너를 만든 프로세스의 PID 를 대고, Linux 는 서버 쪽 줄의 uid 가 커널이 찍는 0 이라 듣는 줄(이 프로세스의 uid)로 잰다.
        # 앞 판의 Linux 는 이 0 을 실효 uid 와 견줬으므로 이 단언은 Windows 와 root 에서만 섰다(root 에서는 남의 리스너도 지나는 구멍을 가렸다)
        assert loopback_peer.owned_by_me(client) is True
        if sys.platform.startswith("linux"):
            ours, theirs, _family = loopback_peer._endpoints(client)
            served = [uid for text, family in loopback_peer._linux_tables() for local, remote, state, uid, _inode in loopback_peer._linux_rows(text, family)
                      if state == "01" and local == theirs and remote == ours]
            assert served and set(served) <= {0, os.geteuid()}         # 받기 전의 서버 쪽 줄 - 0(커널 6.6) 이거나 실효 uid(물려받는 커널)
        accepted, _ = server.accept()
        try:
            assert loopback_peer.owned_by_me(client) is True
            if sys.platform in ("win32", "darwin"):
                assert loopback_peer.peer_pid(client) == os.getpid()
        finally:
            accepted.close()
    finally:
        client.close()
        server.close()


def test_another_users_process_or_an_unknown_answer_is_refused(monkeypatch):
    server, client = pair(socket.AF_INET, "127.0.0.1")
    try:
        monkeypatch.setattr(loopback_peer, "SAME_USER", lambda pid: False)
        monkeypatch.setattr(loopback_peer, "SAME_UID", lambda uid: False)
        assert loopback_peer.owned_by_me(client) is False
        monkeypatch.undo()
        monkeypatch.setattr(loopback_peer, "PLATFORM", "freebsd15")
        assert loopback_peer.owned_by_me(client) is False         # 잴 길이 없는 OS 는 닫힌 쪽이다
        if sys.platform != "darwin":
            monkeypatch.setattr(loopback_peer, "PLATFORM", "darwin")
            assert loopback_peer.owned_by_me(client) is False     # 표를 열지 못한다(이 기계에는 macOS 의 시스템 라이브러리가 없다)
    finally:
        client.close()
        server.close()


def test_an_unconnected_socket_is_refused():
    sock = socket.socket()
    try:
        assert loopback_peer.owned_by_me(sock) is False
    finally:
        sock.close()


@pytest.mark.skipif(sys.platform != "win32", reason="Windows token check")
def test_the_system_process_is_not_this_user():
    assert loopback_peer.win_same_user(4) is False


# 리스너를 만든 프로세스(A)가 소켓을 B 에게 넘기고 끝난다. B 는 한 연결을 받아 그 연결이 닫힐 때까지 쥔다
# (가상 환경의 python.exe 는 진짜 해석기를 자식으로 띄우는 실행기라 Popen 의 PID 가 그 프로세스가 아니다 - 둘 다 자기 PID 를 스스로 댄다)
_CREATOR = """import os, socket, sys
s = socket.socket(); s.bind(("127.0.0.1", 0)); s.listen(4)
print(os.getpid(), s.getsockname()[1], s.share(int(sys.argv[1])).hex(), flush=True)
sys.stdin.readline(); s.close()"""
_HOLDER = """import os, socket, sys
print(os.getpid(), flush=True)
s = socket.fromshare(bytes.fromhex(sys.stdin.readline().strip())); print("ready", flush=True)
c, _ = s.accept(); print("accepted", flush=True); c.recv(16)"""


@pytest.mark.skipif(sys.platform != "win32", reason="Windows TCP table")
def test_windows_names_the_creator_of_the_listener_after_it_handed_the_socket_on_and_exited():
    """보안 검토 2(auth) P3-1 의 탐침 - 연결표는 리스너를 **만든** 프로세스의 PID 를 대고, 그 프로세스가 끝나도 소켓이 사는 동안 커널이 그 객체를 쥐어
    PID 가 다시 쓰이지 않는다(문서에 없는 동작, Windows 11 빌드 26300 에서 쟀다). 판정은 그래서 "만든 쪽의 사용자" 다. 이 동작이 바뀌면 여기서 먼저 깨진다."""
    import ctypes
    import subprocess
    import threading

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.restype = ctypes.c_void_p
    kernel.GetExitCodeProcess.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_ulong)]
    kernel.CloseHandle.argtypes = [ctypes.c_void_p]
    python = getattr(sys, "_base_executable", None) or sys.executable                  # 표준 라이브러리만 쓴다
    pipes = dict(stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    holder = subprocess.Popen([python, "-I", "-c", _HOLDER], **pipes)
    holder_pid = int(holder.stdout.readline())
    creator = subprocess.Popen([python, "-I", "-c", _CREATOR, str(holder_pid)], **pipes)
    watchdog = threading.Timer(60, lambda: (holder.kill(), creator.kill()))
    watchdog.start()
    client = None
    try:
        creator_pid, port, shared = creator.stdout.readline().split()
        creator_pid = int(creator_pid)
        holder.stdin.write(shared + "\n")
        holder.stdin.flush()
        assert holder.stdout.readline().strip() == "ready"
        creator.stdin.write("go\n")
        creator.stdin.flush()
        creator.wait(timeout=30)
        creator._handle.Close()                       # 이 시험의 핸들을 놓는다 - A 의 객체를 쥘 수 있는 것은 이제 커널뿐이다

        client = socket.create_connection(("127.0.0.1", int(port)), timeout=10)
        assert loopback_peer.peer_pid(client) == creator_pid != holder_pid      # 받기 전 - 만든 쪽이다
        handle = kernel.OpenProcess(0x1000, False, creator_pid)
        assert handle, "the exited creator's process object is gone while its listener lives"
        try:
            code = ctypes.c_ulong(0)
            assert kernel.GetExitCodeProcess(handle, ctypes.byref(code)) and code.value != 259   # 끝난 A 의 객체다(PID 를 다른 프로세스가 받지 않았다)
        finally:
            kernel.CloseHandle(handle)
        assert loopback_peer.owned_by_me(client) is True                         # A 의 토큰(이 사용자)으로 판정된다
        assert holder.stdout.readline().strip() == "accepted"
        assert loopback_peer.peer_pid(client) == creator_pid                     # B 가 받아 쥔 뒤에도 만든 쪽이다
    finally:
        watchdog.cancel()
        if client is not None:
            client.close()
        for proc in (holder, creator):
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
            for stream in (proc.stdin, proc.stdout):
                stream.close()
