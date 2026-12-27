"""접속 하나가 끊겨도 서버가 계속 듣는다(D791) - 가짜 없이 진짜 소켓으로 잰다. 루프가 바쁜 사이 줄에서 기다리던 접속이 물러난 판을 만든다."""
from __future__ import annotations

import asyncio
import os
import socket
import struct
import threading
import time

import pytest

from backend import _winaccept

windows = pytest.mark.skipif(os.name != "nt", reason="the Windows event loop only")


def _reset(sock: socket.socket) -> None:
    """작별 없이 끊는다(RST) - 탭을 닫거나 프로세스가 죽은 브라우저처럼."""
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("hh", 1, 0))
    sock.close()


def _ask(port: int, timeout: float = 5.0) -> bytes:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=timeout) as sock:
            sock.sendall(b"hi\n")
            return sock.recv(16)
    except OSError:
        return b""


async def _answer(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    try:
        await reader.readline()
        writer.write(b"ok\n")
        await writer.drain()
    except OSError:
        pass
    finally:
        writer.close()


def _leave_the_queue(port: int, count: int) -> None:
    """루프가 막힌 동안 부른다 - 첫 접속이 걸려 있던 받기를 채우고, 나머지는 줄에 섰다가 끊는다."""
    def clients() -> None:
        first = socket.create_connection(("127.0.0.1", port), timeout=5)
        for one in [socket.create_connection(("127.0.0.1", port), timeout=5) for _ in range(count)]:
            _reset(one)
        first.close()

    thread = threading.Thread(target=clients)
    thread.start()
    thread.join()                                              # 이 스레드가 루프다 - 여기서 막는 것이 "PC 가 바쁜" 판이다


def _serve(scene) -> list:
    """`scene(server, port, loop)` 을 서버 하나로 돌린다. 루프가 알린 예외를 돌려준다."""
    told: list = []

    async def main() -> None:
        loop = asyncio.get_running_loop()
        loop.set_exception_handler(lambda _loop, context: told.append(context))
        server = await asyncio.start_server(_answer, "127.0.0.1", 0)
        try:
            await scene(server, server.sockets[0].getsockname()[1], loop)
        finally:
            server.close()

    with asyncio.Runner(loop_factory=asyncio.ProactorEventLoop) as runner:
        runner.run(main())
    return told


@pytest.fixture
def guarded(monkeypatch):
    from asyncio.proactor_events import BaseProactorEventLoop

    monkeypatch.setattr(BaseProactorEventLoop, "_start_serving", _winaccept._start_serving)
    monkeypatch.setattr(_winaccept, "RETRY_SECONDS", 0.05)


@windows
@pytest.mark.parametrize("gone", [1, 40])
def test_clients_that_leave_the_queue_do_not_stop_the_server(guarded, gone):
    async def scene(_server, port, _loop):
        for _ in range(2):
            _leave_the_queue(port, gone)
            await asyncio.sleep(0.05)
            assert await asyncio.to_thread(_ask, port) == b"ok\n"

    assert _serve(scene) == []                                 # 흔한 일이라 오류로 적지 않는다


@windows
def test_a_connection_that_cannot_be_handed_over_is_the_only_one_lost(guarded):
    async def scene(_server, port, loop):
        make, failed = loop._make_socket_transport, []

        def short_of_memory(*args, **kwargs):
            if failed:
                return make(*args, **kwargs)
            failed.append(True)
            raise MemoryError("no memory")

        loop._make_socket_transport = short_of_memory
        assert await asyncio.to_thread(_ask, port) == b""
        assert await asyncio.to_thread(_ask, port) == b"ok\n"

    assert [type(context["exception"]) for context in _serve(scene)] == [MemoryError]


@windows
def test_a_pc_short_of_resources_is_asked_again_after_a_rest(guarded, monkeypatch, caplog):
    accept, refused = _winaccept._accept, []

    async def short(proactor, listener):
        if len(refused) < 3:
            refused.append(time.monotonic())
            raise OSError(22, "no buffer space", None, 10055)
        return await accept(proactor, listener)

    monkeypatch.setattr(_winaccept, "_accept", short)

    async def scene(_server, port, _loop):
        assert await asyncio.to_thread(_ask, port) == b"ok\n"

    assert _serve(scene) == []
    assert len(refused) == 3 and refused[2] - refused[0] >= 0.05
    assert sum("could not accept a connection" in line for line in caplog.messages) == 1        # 되풀이해도 한 줄


@windows
def test_stopping_the_server_frees_the_port_and_leaves_no_task(guarded):
    async def scene(server, port, _loop):
        assert await asyncio.to_thread(_ask, port) == b"ok\n"
        server.close()
        await server.wait_closed()
        await asyncio.sleep(0.05)
        assert asyncio.all_tasks() == {asyncio.current_task()}
        with socket.socket() as again:
            again.bind(("127.0.0.1", port))

    assert _serve(scene) == []


@windows
def test_the_app_and_the_mcp_listener_install_it(monkeypatch):
    from asyncio.proactor_events import BaseProactorEventLoop
    from fastapi.testclient import TestClient

    from backend.main import create_app
    from backend.mcp import http_transport

    plain = _plain_loop()
    monkeypatch.setattr(BaseProactorEventLoop, "_start_serving", plain)
    expected = plain if _winaccept._python_keeps_accepting(plain) else _winaccept._start_serving
    with TestClient(create_app()):
        assert BaseProactorEventLoop._start_serving is expected
    BaseProactorEventLoop._start_serving = plain
    http_transport.new_server(lambda *_: None)
    assert BaseProactorEventLoop._start_serving is expected


def _plain_loop():
    """이 Python 이 들고 온 받는 고리 - 앞선 시험이 앱을 띄웠으면 자리가 이미 바뀌어 있어 새로 읽는다."""
    import importlib.util

    spec = importlib.util.find_spec("asyncio.proactor_events")
    fresh = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(fresh)
    return fresh.BaseProactorEventLoop._start_serving


@windows
def test_a_python_that_already_keeps_accepting_is_left_alone(monkeypatch):
    from asyncio.proactor_events import BaseProactorEventLoop

    def fixed(self):
        def loop():
            try:
                self.accept()
            except (ConnectionResetError, ConnectionAbortedError):
                self.call_soon(loop)

        self.call_soon(loop)

    monkeypatch.setattr(BaseProactorEventLoop, "_start_serving", fixed)
    assert _winaccept.install() is False
    assert BaseProactorEventLoop._start_serving is fixed


@pytest.mark.skipif(os.name == "nt", reason="other systems have no such loop")
def test_other_systems_are_left_alone():
    assert _winaccept.install() is False
