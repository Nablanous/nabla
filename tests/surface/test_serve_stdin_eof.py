"""stdin 수명 신호(D146) — 셸이 쥔 파이프가 닫히면 서버가 도는 run 을 `stopped` 로 닫고 끝난다.

Windows 에서 셸이 강제로 죽으면 백엔드도 Electron 의 kill-on-close Job 으로 같이 끝나므로(S14 관측), 이 신호의 몫은 정상 종료와
POSIX 의 부모 사망이다. 두 번째 신호 시험은 프로세스 안의 uvicorn 으로 잰다 — 콘솔 제어 이벤트(CTRL_BREAK)는 콘솔이 없는 러너에서
보낼 수 없다.
"""
from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import sys
import textwrap
import threading
import time
from pathlib import Path

import httpx
import uvicorn

import _serve_env as se
from _paths import REPO_ROOT
from _serve_env import served  # noqa: F401 — 픽스처
from backend import main as main_mod, serve, storage
from backend.executor.adapters.mock import MockAdapter


def _solo(node: str = "solo") -> dict:
    return {"meta": {"id": "lifeline", "name": "lifeline", "version": 1, "status": "draft"},
            "graph": {"nodes": [{"id": node, "model": {"id": "claude-code"}, "role_prompt": "do"}],
                      "edges": [], "parallel_groups": [], "final_output": node},
            "policy": {"max_parallel": 1, "on_node_failure": "abort", "retry_per_node": 0}}


def _start_run(api: str) -> str:
    r = httpx.post(f"{api}/runs", json={"query": "q-lifeline", "structure": _solo()}, headers=se.AUTH_HEADERS, timeout=60)
    assert r.status_code == 200, r.text
    rid = r.json()["run_id"]
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        runs = httpx.get(f"{api}/runs/active", headers=se.AUTH_HEADERS, timeout=30).json()["runs"]
        if any(x["run_id"] == rid and x["active_nodes"] for x in runs):
            return rid
        time.sleep(0.05)
    raise AssertionError("the run never showed an active node")


def _run_doc(runs_dir: Path, rid: str) -> dict:
    return json.loads(next(runs_dir.glob(f"*/run_{rid}/run.json")).read_text(encoding="utf-8"))


def test_closing_stdin_stops_live_runs_then_exits(served):
    proc = se.start({**served.env, "NABLA_MOCK_DELAY": "120"}, served.logs, "inst-eof")   # 노드가 2분 동안 돈다
    served.procs.append(proc)
    port = se.wait_ready(proc, served.root, served.logs, "inst-eof")["port"]
    rid = _start_run(f"http://127.0.0.1:{port}/api")
    assert se.close_and_wait(proc) == 0
    doc = _run_doc(served.root / "runs", rid)
    assert doc["status"] == "stopped" and "recovered" not in doc       # run_recovery 가 아니라 정상 종료가 닫았다
    assert doc["node_states"]["solo"]["state"] == "stopped"
    assert not (served.root / "server.json").exists()


def test_shutdown_runs_once_even_if_signalled_twice(tmp_path, monkeypatch):
    """uvicorn 의 기본은 SIGINT 두 번째에 `force_exit` 를 켜 lifespan 종료를 건너뛰고(run 이 안 닫힌다), 받은 신호를 끝난 뒤 다시
    올린다. serve 의 Server 는 둘 다 하지 않는다."""
    shutil.copytree(REPO_ROOT / "registry", tmp_path / "registry")
    (tmp_path / "structures").mkdir()
    (tmp_path / "runs").mkdir()
    monkeypatch.setattr(storage, "registry_dir", lambda: tmp_path / "registry")
    monkeypatch.setattr(storage, "structures_dir", lambda: tmp_path / "structures")
    monkeypatch.setattr(storage, "runs_dir", lambda: tmp_path / "runs")
    calls: list[int] = []
    original = main_mod._shutdown_runs_and_terminals

    async def counting(manager, *args, **kwargs):
        calls.append(1)
        await original(manager, *args, **kwargs)

    monkeypatch.setattr(main_mod, "_shutdown_runs_and_terminals", counting)
    app = main_mod.create_app()
    app.state.adapter_factory = lambda e: MockAdapter(e, hang_nodes={"solo"})
    sock = serve.bind(0)
    port = sock.getsockname()[1]
    # log_config=None — 프로세스 안에서 uvicorn 의 dictConfig 가 돌면 pytest 의 로깅 핸들러를 닫고 uvicorn 로거를 바꿔 둔 채 남긴다
    server = serve.make_server(uvicorn.Config(app, lifespan="on", timeout_graceful_shutdown=1, log_config=None,
                                              log_level="warning"))
    t = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
    t.start()
    try:
        deadline = time.monotonic() + 60
        while not server.started and time.monotonic() < deadline:
            time.sleep(0.02)
        assert server.started
        rid = _start_run(f"http://127.0.0.1:{port}/api")
        server.handle_exit(signal.SIGINT, None)
        server.handle_exit(signal.SIGINT, None)              # 두 번째 Ctrl+C
    finally:
        server.should_exit = True                            # 위에서 실패해도 서버 스레드를 남기지 않는다
        t.join(timeout=60)
    assert not t.is_alive()
    assert calls == [1] and server.force_exit is False and server._captured_signals == []
    assert _run_doc(tmp_path / "runs", rid)["status"] == "stopped"


# 떼어 내기 전과 뒤에 손자를 하나씩 띄워 그 표준 입력의 종류를 찍는다 — 앞의 것은 대조군(파이프를 물려받는다).
_DETACH = textwrap.dedent("""
    import os, subprocess, sys
    from backend import serve
    probe = "import os, stat; print('pipe' if stat.S_ISFIFO(os.fstat(0).st_mode) else 'not-pipe')"
    def child():
        return subprocess.run([sys.executable, "-c", probe], capture_output=True, text=True).stdout.strip()
    print(child(), flush=True)
    fd = serve.detach_stdin()
    print(child(), flush=True)
    print("eof" if os.read(fd, 1) == b"" else "data", flush=True)
""")


def test_children_do_not_inherit_the_lifeline():
    env = {**os.environ, "PYTHONPATH": str(REPO_ROOT)}
    proc = subprocess.Popen([sys.executable, "-c", _DETACH], cwd=str(REPO_ROOT), env=env, stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        before = proc.stdout.readline().strip()
        after = proc.stdout.readline().strip()
        proc.stdin.close()                                    # 셸이 떠난다 — 사본이 EOF 를 읽어야 한다
        lifeline = proc.stdout.readline().strip()
        proc.wait(timeout=60)
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=30)
    assert before == "pipe", proc.stderr.read()               # 대조군 — 떼어 내기 전에는 물려받는다
    assert after == "not-pipe"                                # Windows 는 fd 0 이 아니라 표준 핸들을 넘긴다
    assert lifeline == "eof"
