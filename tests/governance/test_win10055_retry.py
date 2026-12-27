"""`tests/_win10055_retry.py` - Windows 임시 포트 할당기의 한 바퀴 실패(WinError 10055)를 한 번 다시 부르는 층이 정확히 무엇을 하는가.

진짜 포트 고갈도 진짜 할당기 실패도 만들지 않는다. 실패를 내는 **대역**을 감싸서 잰다 - 그래서 윈도가 아닌 곳에서도 돈다(윈도가 아닌 곳의 OSError 에는 `winerror` 가 없으므로 시험이
직접 단다). 세션 전체의 흡수 횟수(`STATS`)가 이 시험들 때문에 오르지 않도록 시험마다 자기 `Stats` 를 넘긴다.
"""
from __future__ import annotations

import errno
import functools
import socket
import sys
from pathlib import Path
from types import FunctionType, SimpleNamespace

import pytest

import _win10055_retry as retry
from _paths import REPO_ROOT
from backend import _winpair


def win_error(code: int) -> OSError:
    """윈도가 내는 모양의 OSError."""
    exc = OSError(code, "fake winsock error")
    exc.winerror = code
    return exc


class Flaky:
    """부를 때마다 `errors` 를 앞에서부터 하나씩 내고, 다 쓰면 `result` 를 돌려주는 호출 대역. 받은 인자를 기록한다."""

    def __init__(self, *errors, result="ok"):
        self.errors = list(errors)
        self.result = result
        self.calls = []

    def __call__(self, *args, **kwargs):
        self.calls.append((args, kwargs))
        if self.errors:
            raise self.errors.pop(0)
        return self.result


def test_a_10055_is_retried_once_with_the_same_arguments_and_counted_as_absorbed():
    stats, flaky = retry.Stats(), Flaky(win_error(10055))
    assert retry.retry_once(flaky, stats)(1, key="v") == "ok"
    assert flaky.calls == [((1,), {"key": "v"})] * 2
    assert (stats.absorbed, stats.repeated) == (1, 0)


def test_a_second_10055_propagates_as_the_same_object_and_there_is_no_third_try():
    stats, second = retry.Stats(), win_error(10055)
    flaky = Flaky(win_error(10055), second, win_error(10055))
    with pytest.raises(OSError) as raised:
        retry.retry_once(flaky, stats)()
    assert raised.value is second and len(flaky.calls) == 2
    assert (stats.absorbed, stats.repeated) == (0, 1)


RETRY_ERRORS = {
    "a non-blocking connect that is merely in progress (the asyncio self-pipe's csock.connect)": lambda: win_error(10035),
    "a refused connection": lambda: win_error(10061),
}


@pytest.mark.parametrize("make", RETRY_ERRORS.values(), ids=RETRY_ERRORS.keys())
def test_a_different_error_on_the_retry_propagates_unchanged_and_the_10055_still_counts_as_absorbed(make):
    """재시도가 10055 를 다시 내지 않았으면 호출자는 10055 를 못 본 것이다 - 그 뒤에 나온 오류는 정상 흐름이거나 진짜 오류이고 바뀌지 않고 올라간다.
    논블로킹 connect 는 정상일 때도 BlockingIOError 를 낸다 - 이것을 세지 않으면 실패가 가장 많이 난 자리(자기 파이프의 connect)가 요약에서 빠진다."""
    stats, second = retry.Stats(), make()
    flaky = Flaky(win_error(10055), second)
    with pytest.raises(OSError) as raised:
        retry.retry_once(flaky, stats)()
    assert raised.value is second and len(flaky.calls) == 2
    assert (stats.absorbed, stats.repeated) == (1, 0)


OTHER_ERRORS = {
    "connection refused": lambda: win_error(10061),
    "address in use": lambda: win_error(10048),
    "would block, which every non-blocking connect raises": lambda: win_error(10035),
    "posix shape, no winerror at all": lambda: OSError(errno.EADDRINUSE, "in use"),
    "errno 10055 without a winerror": lambda: OSError(10055, "errno only"),
    "a timeout": lambda: TimeoutError("timed out"),
    "not an OSError": lambda: ValueError("boom"),
}


@pytest.mark.parametrize("make", OTHER_ERRORS.values(), ids=OTHER_ERRORS.keys())
def test_any_other_error_propagates_unchanged_without_a_retry(make):
    stats, error = retry.Stats(), make()
    flaky = Flaky(error)
    with pytest.raises(type(error)) as raised:
        retry.retry_once(flaky, stats)("arg")
    assert raised.value is error and len(flaky.calls) == 1
    assert (stats.absorbed, stats.repeated) == (0, 0)


def test_a_call_that_succeeds_is_called_once_and_counts_nothing():
    stats, flaky = retry.Stats(), Flaky(result=42)
    assert retry.retry_once(flaky, stats)() == 42
    assert len(flaky.calls) == 1 and (stats.absorbed, stats.repeated) == (0, 0)


def test_the_summary_line_names_the_count_and_a_retry_that_failed_again():
    stats = retry.Stats()
    assert stats.line() is None, "아무것도 감싸지 않은 프로세스는 줄을 찍지 않는다"
    stats.installed = True
    assert stats.line() == "WinError 10055 retries absorbed: 0"
    stats.count(absorbed=True)
    stats.count(absorbed=True)
    assert stats.line() == "WinError 10055 retries absorbed: 2"
    stats.count(absorbed=False)
    assert stats.line() == "WinError 10055 retries absorbed: 2 (failed again after the retry: 1)"
    stats.count_lost()
    assert stats.line() == "WinError 10055 retries absorbed: 2 (failed again after the retry: 1); loopback connections that never arrived: 1"


# ── install: 세 자리를 윈도에서만 한 겹으로 감싼다 ───────────────────────────────────────────────

def fake_socket_module():
    """`socket` 모듈의 대역 - 함수 하나(`socketpair`)와, `bind` · `connect` 를 클래스 속성으로 가진 `socket` 클래스. 호출은 `log` 에 남는다."""
    log = []

    class FakeSocket:
        def bind(self, address):
            log.append(("bind", address))
            return "bound"

        def connect(self, address):
            log.append(("connect", address))
            return "connected"

    def socketpair():
        log.append(("socketpair",))
        return ("ssock", "csock")

    return SimpleNamespace(socketpair=socketpair, socket=FakeSocket), log


def entry_points(module):
    return module.socketpair, module.socket.bind, module.socket.connect


def original(method):
    """이 층이 감싼 것(윈도의 conftest)이면 그 원본이다. Linux 의 `bind` 에 있는 다른 층(`_free_ports`)은 벗기지 않는다 - 벗기면 봉인이 막는 포트를 받을 수 있다."""
    return method.__wrapped__ if hasattr(method, retry._MARK) else method


def test_on_windows_the_three_entry_points_are_wrapped_once_and_still_work(monkeypatch):
    monkeypatch.setattr(retry, "_windows", lambda: True)
    module, log = fake_socket_module()
    originals, stats = entry_points(module), retry.Stats()
    assert retry.install(module, stats) is True and stats.installed
    wrapped = entry_points(module)
    assert all(new is not old and new.__wrapped__ is old for new, old in zip(wrapped, originals))
    retry.install(module, stats)                                  # 두 번째 호출이 겹을 더하면 재시도가 둘로 곱해진다
    assert entry_points(module) == wrapped
    sock = module.socket()
    assert (sock.bind(("127.0.0.1", 0)), sock.connect(("127.0.0.1", 9)), module.socketpair()) == ("bound", "connected", ("ssock", "csock"))
    assert log == [("bind", ("127.0.0.1", 0)), ("connect", ("127.0.0.1", 9)), ("socketpair",)]


def break_once(function):
    """처음 한 번은 10055 를 내고 그 뒤로는 `function` 을 그대로 부르는 대역(클래스 속성으로 달면 메서드가 된다)."""
    broken = []

    def broken_first(*args):
        if not broken:
            broken.append(True)
            raise win_error(10055)
        return function(*args)

    return broken_first


def test_each_installed_entry_point_absorbs_one_failure_and_shares_the_counter(monkeypatch):
    monkeypatch.setattr(retry, "_windows", lambda: True)
    module, log = fake_socket_module()
    module.socketpair = break_once(module.socketpair)
    module.socket.bind = break_once(module.socket.bind)
    module.socket.connect = break_once(module.socket.connect)
    stats = retry.Stats()
    retry.install(module, stats)
    sock = module.socket()
    assert (sock.bind(("127.0.0.1", 0)), sock.connect(("127.0.0.1", 9)), module.socketpair()) == ("bound", "connected", ("ssock", "csock"))
    assert log == [("bind", ("127.0.0.1", 0)), ("connect", ("127.0.0.1", 9)), ("socketpair",)]     # 실패한 시도는 로그에 닿기 전에 났다
    assert (stats.absorbed, stats.repeated) == (3, 0)


def test_off_windows_nothing_is_wrapped_and_there_is_no_summary_line(monkeypatch):
    monkeypatch.setattr(retry, "_windows", lambda: False)
    module, _ = fake_socket_module()
    before, stats = entry_points(module), retry.Stats()
    assert retry.install(module, stats) is False
    assert entry_points(module) == before and not any(hasattr(f, "__wrapped__") for f in entry_points(module))
    assert not stats.installed and stats.line() is None


def test_wrapping_the_c_methods_binds_self_and_retries_on_a_real_socket():
    """C 로 된 `bind` · `connect`(메서드 디스크립터)를 감싸 클래스 속성으로 달아도 `self` 가 제대로 넘어가고, 한 번 실패한 뒤의 다시 부르기가 진짜로 묶고 잇는다."""
    stats, failures = retry.Stats(), [win_error(10055)]
    c_bind, c_connect = original(socket.socket.bind), original(socket.socket.connect)

    def flaky_bind(self, address):
        if failures:
            raise failures.pop()
        return c_bind(self, address)

    class Probe(socket.socket):                                    # 진짜 클래스는 건드리지 않고 이 서브클래스에만 건다
        bind = retry.retry_once(flaky_bind, stats)
        connect = retry.retry_once(c_connect, stats)

    with socket.socket() as server, Probe() as binder, Probe() as client:
        server.bind(("127.0.0.1", 0))
        server.listen()
        binder.bind(("127.0.0.1", 0))
        client.connect(server.getsockname())
        assert binder.getsockname()[1] != 0 and client.getpeername() == server.getsockname()
    assert (stats.absorbed, stats.repeated) == (1, 0)


def test_the_stdlib_self_pipe_builder_survives_a_10055_in_its_bind_and_in_its_connect():
    """asyncio 이벤트 루프가 자기 파이프로 쓰는 `socketpair` 의 실제 코드를, CI 에서 실패한 두 자리(`lsock.bind` · 논블로킹 `csock.connect`)가 처음 한 번 10055 를 내게 해서 돌린다.
    논블로킹 connect 의 다시 부르기는 정상일 때도 BlockingIOError 를 내고 stdlib 가 그것을 삼킨다 - 그 흐름까지 진짜 소켓으로 잰다. 함수 사본의 전역에서 `socket` 만 서브클래스로 바꾸므로
    진짜 모듈은 건드리지 않는다."""
    real = getattr(socket, "_fallback_socketpair", None)
    if real is None:
        pytest.skip("this Python has no socket._fallback_socketpair")
    stats = retry.Stats()
    c_bind, c_connect = original(socket.socket.bind), original(socket.socket.connect)

    def failing_first(delegate):
        failures = [win_error(10055)]

        def method(self, *args):
            if failures:
                raise failures.pop()
            return delegate(self, *args)

        return method

    class Probe(socket.socket):
        bind = retry.retry_once(failing_first(c_bind), stats)
        connect = retry.retry_once(failing_first(c_connect), stats)

    build = FunctionType(real.__code__, {**vars(socket), "socket": Probe}, real.__name__, real.__defaults__, real.__closure__)
    ssock, csock = build()
    with ssock, csock:
        ssock.sendall(b"x")
        assert csock.recv(1) == b"x" and ssock.getpeername() == csock.getsockname()
    assert (stats.absorbed, stats.repeated) == (2, 0)


# ── conftest 가 실제로 걸었는가 ─────────────────────────────────────────────────────────────

def test_the_real_socket_module_is_wrapped_on_windows_and_left_alone_elsewhere():
    """`tests/conftest.py` 가 임포트 때 건 것을 잰다 - 그 호출이 빠지면 윈도 CI 에서 이 시험이 빨개진다. 윈도가 아닌 곳에서는 이 층의 자국이 없어야 한다."""
    windows = sys.platform == "win32"
    assert [hasattr(f, retry._MARK) for f in entry_points(socket)] == [windows] * 3
    assert retry.STATS.installed is windows


@pytest.mark.skipif(sys.platform != "win32", reason="only Windows builds the pair from a loopback connection")
def test_event_loops_on_windows_get_the_pair_that_does_not_wait_forever():
    patient = socket.socketpair.__wrapped__
    assert patient.__code__.co_filename == _winpair.__file__ and patient.__wrapped__ is socket._fallback_socketpair


@pytest.mark.parametrize("already", [False, True], ids=["plain", "wrapped by the product"])
def test_the_products_pair_reports_its_lost_connections_to_the_summary_line(monkeypatch, already):
    """제품이 먼저 걸었든 아니든 이 층의 것으로 바뀐다 - 그대로 두면 다시 만든 횟수가 요약 줄에 오지 않는다."""
    monkeypatch.setattr(retry, "_windows", lambda: True)
    seen = []
    monkeypatch.setattr(_winpair, "arriving_pair", lambda plain, *, lost: seen.append((plain, lost)) or (lambda: "counted"))
    module, _ = fake_socket_module()
    plain = module._fallback_socketpair = module.socketpair
    if already:
        module.socketpair = functools.wraps(plain)(lambda: "the product's")
    stats = retry.Stats()
    retry.install(module, stats)
    assert module.socketpair() == "counted" and seen == [(plain, stats.count_lost)]


def conftest_summary_hook(config):
    """`tests/conftest.py` 의 `pytest_terminal_summary` - 같은 이름의 훅이 다른 플러그인에도 있으므로 파일로 가른다."""
    target = (REPO_ROOT / "tests" / "conftest.py").resolve()
    for plugin in config.pluginmanager.get_plugins():
        path = getattr(plugin, "__file__", None)
        if path and Path(path).resolve() == target:
            return plugin.pytest_terminal_summary
    raise AssertionError("tests/conftest.py is not a registered plugin")


def test_the_conftest_prints_the_summary_line_only_when_the_layer_is_installed(request, monkeypatch):
    stats = retry.Stats()
    monkeypatch.setattr(retry, "STATS", stats)                      # 세션 전체의 진짜 횟수는 건드리지 않는다
    written = []
    reporter = SimpleNamespace(write_sep=lambda sep, title: written.append((sep, title)))
    hook = conftest_summary_hook(request.config)
    hook(reporter)
    assert written == []
    stats.installed = True
    for _ in range(7):
        stats.count(absorbed=True)
    hook(reporter)
    assert written == [("-", "WinError 10055 retries absorbed: 7")]
