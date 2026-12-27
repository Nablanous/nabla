"""서버 진입점 `python -m backend.serve` 의 계약(D146) — 실제 자식 프로세스로 잰다.

데스크톱 셸은 이 진입점의 종료 코드와 stderr 표지로 판정한다: 3 은 포트를 못 묶음(셸이 대체 포트를 고른다), 4 는 같은 뿌리를 다른
서버가 쓰는 중(뿌리당 하나). 둘 다 앱을 import 하기 **전에** 끝나야 한다 — 출처 env 는 묶은 포트로 정해지고, `http_guard` 는 import 때
출처 목록을 만든다.
"""
from __future__ import annotations

import errno
import json
import socket
import subprocess
import sys
import textwrap
import time
from pathlib import Path

import httpx
import pytest

import _serve_env as se
from _paths import REPO_ROOT
from _serve_env import served  # noqa: F401 — 픽스처
from backend.version import app_version

DEAD_PID = 4_000_000          # 이 번호의 프로세스는 없다

# serve.main 을 직접 불러 돌려준 코드와 "앱이 import 됐나" 를 찍는다 — 3 과 4 는 import 전에 끝나야 한다.
_PROBE = textwrap.dedent("""
    import json, sys
    from backend import serve
    code = serve.main(sys.argv[1:])
    print(json.dumps({"code": code, "app_imported": "backend.main" in sys.modules}), flush=True)
""")


# serve.run 을 바꿔 끼워, 앱을 import 하는 그 자리에 왔을 때의 상태를 찍는다 — 포트는 이미 묶였고(같은 포트의 두 번째 바인드가
# 거절된다) 출처 env 는 그 포트로 올라갔는데 `backend.main` 은 아직 import 되지 않았다.
_ORDER = textwrap.dedent("""
    import json, os, socket, sys
    from backend import serve
    seen = {}
    def fake_run(sock, lifeline, door=None):
        port = sock.getsockname()[1]
        other = socket.socket()
        try:
            other.bind(("127.0.0.1", port))
            seen["second_bind"] = "ok"
        except OSError:
            seen["second_bind"] = "refused"
        finally:
            other.close()
        seen.update(port=port, app_imported=("backend.main" in sys.modules),
                    origins=os.environ["NABLA_ALLOWED_ORIGINS"].split(",")[:2])
        return 0
    serve.run = fake_run
    code = serve.main(sys.argv[1:])
    print(json.dumps({"code": code, **seen}), flush=True)
""")


# `__main__` 이 하는 대로 서두른 뒤, 앱을 올리는 동안과 서비스를 시작한 뒤의 쓰레기 수집 · 우선순위를 자식의 것과 함께 찍는다
_HURRY = textwrap.dedent("""
    import gc, json, subprocess, sys
    from backend import serve
    code = ("import ctypes, sys\\n"
            "k = ctypes.WinDLL('kernel32') if sys.platform == 'win32' else None\\n"
            "if k: k.GetCurrentProcess.restype = ctypes.c_void_p; k.GetPriorityClass.argtypes = [ctypes.c_void_p]\\n"
            "print(k.GetPriorityClass(k.GetCurrentProcess()) if k else 0)")
    serve.hurry()
    seen = {"loading": gc.isenabled(), "child": int(subprocess.run([sys.executable, "-c", code], capture_output=True, text=True).stdout)}
    import uvicorn
    async def app(scope, receive, send): ...
    server = serve.make_server(uvicorn.Config(app, lifespan="off", log_config=None), started=serve.settle)
    async def loop():
        seen.update(serving=gc.isenabled(), kept=gc.get_freeze_count() > 0)
    server.main_loop = loop
    server.run(sockets=[serve.bind(0)])
    exec(code.replace("print(", "seen.update(own="))
    print(json.dumps(seen), flush=True)
""")


def _probe(env: dict, *args: str, script: str = _PROBE) -> tuple[dict, str]:
    r = subprocess.run([sys.executable, "-c", script, *args], cwd=str(REPO_ROOT), env=env, capture_output=True,
                       text=True, encoding="utf-8", errors="replace", timeout=120)
    lines = r.stdout.strip().splitlines()
    assert lines, f"probe printed nothing (exit {r.returncode}):\n{r.stderr[-3000:]}"
    return json.loads(lines[-1]), r.stderr


def test_serve_binds_before_import_and_health_answers(served):
    order, _err = _probe(served.env, "--port", "0", script=_ORDER)
    port = order["port"]
    assert order["code"] == 0 and order["app_imported"] is False and order["second_bind"] == "refused"
    assert order["origins"] == [f"http://127.0.0.1:{port}", f"http://localhost:{port}"]
    proc = se.start(served.env, served.logs, "inst-entry", "--nabla-names", "NABLA_ROOT,NABLA_CLI_HOME")
    served.procs.append(proc)
    health = se.wait_ready(proc, served.root, served.logs, "inst-entry")
    state = json.loads((served.root / "server.json").read_text(encoding="utf-8"))
    assert health["pid"] == state["pid"] and health["instance"] == state["instance"] == "inst-entry"
    # 상태 파일은 바인드 뒤 · import 전에 쓴다 — 같은 프로세스가 같은 신원으로 답한다
    assert health["started"] == state["started"] and state["port"] == health["port"] > 0
    # serve 의 뿌리 규칙(storage 를 import 하지 않는다)과 앱의 `storage.root()` 가 같은 곳을 본다
    assert Path(health["root"]) == Path(state["root"]) == served.root
    assert health["version"] == state["version"] == app_version()
    assert Path(state["exe"]) == Path(sys.executable) and state["platform"] == sys.platform
    assert se.close_and_wait(proc) == 0
    assert not (served.root / "server.json").exists()


def test_a_request_made_while_the_app_loads_waits_for_its_answer(served):
    """묶은 포트는 앱을 import 하기 전부터 듣는다(D781) - 그 사이의 요청은 거절되지 않고, 앱이 뜨면 답을 받는다."""
    proc = se.start(served.env, served.logs, "inst-early")
    served.procs.append(proc)
    state, deadline = served.root / "server.json", time.monotonic() + se.READY_SEC      # 바인드 뒤 · import 전에 쓴다
    while not state.exists() and time.monotonic() < deadline:
        time.sleep(0.01)
    port = json.loads(state.read_text(encoding="utf-8"))["port"]
    # 듣지 않는 포트는 거절하고, Windows 는 거절된 연결을 0.5초마다 다시 두드린다 - 그 전에 이어져야 처음부터 듣고 있던 것이다
    first = httpx.get(f"http://127.0.0.1:{port}/health", timeout=httpx.Timeout(se.READY_SEC, connect=0.4))
    assert first.json()["instance"] == "inst-early"
    assert se.close_and_wait(proc) == 0


def test_the_server_collects_no_garbage_while_it_loads_and_runs_one_step_ahead(served):
    seen, _err = _probe(served.env, script=_HURRY)
    assert seen["loading"] is False and seen["serving"] is True and seen["kept"] is True
    if sys.platform == "win32":
        assert seen["own"] == 0x8000 and seen["child"] == 0x20                            # 보통보다 한 칸 앞 · 자식은 보통


def test_second_serve_on_the_same_root_exits_4(served):
    first = se.start(served.env, served.logs, "inst-first")
    served.procs.append(first)
    owner = se.wait_ready(first, served.root, served.logs, "inst-first")      # 첫 서버가 자기 이름으로 답한 뒤에만
    out, err = _probe(served.env, "--port", "0")
    assert out == {"code": 4, "app_imported": False}
    mark = se.marker(err)
    assert mark["code"] == 4 and mark["reason"] == "root_in_use" and Path(mark["root"]) == served.root
    assert mark["owner"]["pid"] == owner["pid"] and mark["owner"]["instance"] == "inst-first"
    # 진 쪽은 첫째의 상태 파일을 지우지 않았고 첫째는 그대로 답한다
    state = json.loads((served.root / "server.json").read_text(encoding="utf-8"))
    assert state["pid"] == owner["pid"] and state["instance"] == "inst-first"
    assert httpx.get(f"http://127.0.0.1:{owner['port']}/health", timeout=10).json()["instance"] == "inst-first"
    assert se.close_and_wait(first) == 0                     # 둘째가 첫째의 상태 파일 · 락을 건드리지 않았다
    assert not (served.root / "server.json").exists()


def test_stale_server_json_of_a_dead_owner_is_replaced(served):
    """강제로 끝난 서버가 남긴 상태 파일 — 락은 OS 가 이미 풀었으므로 새 서버가 잡고 덮어쓴다."""
    (served.root / "server.json").write_text(json.dumps(
        {"pid": DEAD_PID, "started": 1.0, "port": 1, "instance": "ghost"}), encoding="utf-8")
    (served.root / "server.lock").write_text("", encoding="utf-8")
    proc = se.start(served.env, served.logs, "inst-new")
    served.procs.append(proc)
    health = se.wait_ready(proc, served.root, served.logs, "inst-new")
    state = json.loads((served.root / "server.json").read_text(encoding="utf-8"))
    assert state["pid"] == health["pid"] != DEAD_PID and state["instance"] == "inst-new" and state["port"] > 1
    assert se.close_and_wait(proc) == 0
    assert not (served.root / "server.json").exists()


def test_a_browser_with_many_local_apps_still_gets_its_websocket(served):
    """쿠키는 포트를 가리지 않는다 - 127.0.0.1 의 앱을 여럿 쓰면 쿠키 한 줄이 8KB 를 넘는다. HTTP 는 되는데 WebSocket 만 431 이면 Chat 이 말없이 빈다."""
    proc = se.start(served.env, served.logs, "inst-cookies")
    served.procs.append(proc)
    port = se.wait_ready(proc, served.root, served.logs, "inst-cookies")["port"]
    shake = {"Connection": "Upgrade", "Upgrade": "websocket", "Sec-WebSocket-Version": "13", "Sec-WebSocket-Key": "AAAAAAAAAAAAAAAAAAAAAA==",
             "Origin": "http://evil.invalid"}

    def answer(cookie: int) -> int:
        return httpx.get(f"http://127.0.0.1:{port}/api/runs/no-such-run/stream", headers={**shake, "Cookie": "a=" + "x" * cookie}, timeout=30).status_code

    assert answer(100) == answer(12_000) == 403               # 둘 다 앱까지 닿아 앱이 거절한다(남의 출처)
    assert se.close_and_wait(proc) == 0


def test_own_origin_is_allowed_for_writes(served):
    """묶은 포트의 두 표기는 쓰기가 되고, 셸이 끈 dev 출처(5173)는 403 이다 — 출처 env 가 import 전에 올라갔다는 증거이기도 하다."""
    proc = se.start({**served.env, "NABLA_DEV_ORIGINS": "0"}, served.logs, "inst-origin")
    served.procs.append(proc)
    port = se.wait_ready(proc, served.root, served.logs, "inst-origin")["port"]
    url = f"http://127.0.0.1:{port}/api/runs/no-such-run/stop"

    def post(origin: str | None) -> int:
        return httpx.post(url, headers={**se.AUTH_HEADERS, **({"Origin": origin} if origin else {})}, timeout=30).status_code

    assert httpx.post(url, timeout=30).status_code == 401
    assert httpx.post(url, headers={"Origin": "http://evil.invalid"}, timeout=30).status_code == 403

    assert post(f"http://127.0.0.1:{port}") == 404           # 가드를 지나 라우트까지 — 그 run 은 없다
    assert post(f"http://localhost:{port}") == 404
    assert post(None) == 404                                  # CLI · curl
    assert post("http://localhost:5173") == 403               # 다른 프로젝트의 vite 페이지
    assert post("http://127.0.0.1:5173") == 403
    assert se.close_and_wait(proc) == 0


@pytest.mark.parametrize("holder_listens", [True, False], ids=["accepting", "bound-only"])
def test_a_port_that_cannot_be_bound_exits_3(served, holder_listens):
    """연결을 받는 점유자는 바인드 전의 확인이(Windows 는 남이 `0.0.0.0:P` 를 쥐어도 `127.0.0.1:P` 바인드를 허락하므로 그 확인이
    와일드카드 점유자도 잡는다 — 시험은 방화벽 창을 띄우지 않게 루프백으로 잰다), 묶기만 한 점유자는 바인드 자체가 거절한다."""
    holder = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    holder.bind(("127.0.0.1", 0))
    if holder_listens:
        holder.listen(1)
    port = holder.getsockname()[1]
    try:
        out, err = _probe(served.env, "--port", str(port))
    finally:
        holder.close()
    assert out == {"code": 3, "app_imported": False}
    mark = se.marker(err)
    assert mark["code"] == 3 and mark["reason"] == "port_unavailable" and mark["port"] == port
    assert mark["errno"] in (errno.EADDRINUSE, 10048)       # WSAEADDRINUSE
    assert not (served.root / "server.json").exists()         # 상태 파일은 바인드 뒤에만 쓴다


def test_a_root_written_by_a_newer_version_exits_5(served):
    """새 판이 쓴 뿌리(D147) — 병합하지 않고 앱을 import 하기 전에 종료 코드 5. 셸은 업데이트하라는 창을 보인다."""
    marker = {"app_version": "999.0.0", "seed_version": "999.0.0", "manifest": {"files": {}}}
    (served.root / "nabla-root.json").write_text(json.dumps(marker), encoding="utf-8")
    out, err = _probe(served.env, "--port", "0")
    assert out == {"code": 5, "app_imported": False}
    mark = se.marker(err)
    assert mark["reason"] == "root_newer" and mark["root_version"] == "999.0.0" and mark["app_version"] == app_version()
    assert json.loads((served.root / "nabla-root.json").read_text(encoding="utf-8")) == marker   # 손대지 않았다


def test_the_listener_check_reads_the_tcp_table_on_windows_and_probes_elsewhere(monkeypatch):
    """누가 받는지는 Windows 의 연결표로 잰다 - 듣는 소켓은 보이고 묶기만 한 소켓 · 빈 포트는 보이지 않으며, 찔러 보지 않는다(빈 포트에 찌르면 SYN 다시
    보내기로 상한을 다 쓴다). 표를 못 읽는 판(POSIX)은 짧게 찔러 본다."""
    from backend import serve

    listening = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listening.bind(("127.0.0.1", 0))
    listening.listen(1)
    bound = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    bound.bind(("127.0.0.1", 0))
    try:
        on, off = listening.getsockname()[1], bound.getsockname()[1]
        if sys.platform == "win32":
            with pytest.MonkeyPatch.context() as probes:
                probes.setattr(socket, "create_connection", lambda *a, **k: pytest.fail("probed"))
                assert serve.loopback_listener(on) is True and serve._someone_accepts(on) is True
                assert serve.loopback_listener(off) is False and serve._someone_accepts(off) is False
        else:
            assert serve.loopback_listener(on) is None
        monkeypatch.setattr(serve, "loopback_listener", lambda port: None)  # 표를 못 읽은 판 - 찔러 보기로 같은 답
        assert serve._someone_accepts(on) is True and serve._someone_accepts(off) is False
        assert serve._someone_accepts(0) is False
    finally:
        listening.close()
        bound.close()
