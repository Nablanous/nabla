"""데스크톱의 `serve` 는 채팅 엔진을 앱보다 먼저 띄운다(D782) - 바닥(비밀 키 · 승인 정책 · PATH · 씨앗 · 테넌시)이 선 뒤에, 앱의 import 와 겹쳐서.

차례와 이어받기는 진짜 서버 프로세스로 잰다. 엔진은 가짜다(`_engine_bin_fake.py` 를 엔진 층의 자리에 두고 기반 파이썬으로 띄운다).
"""
from __future__ import annotations

import hashlib
import json
import shutil
import socket
import subprocess
import sys
import time
from contextlib import ExitStack
from pathlib import Path

import httpx
import pytest

import _serve_env as se
from _paths import REPO_ROOT
from _serve_env import served  # noqa: F401 — 픽스처
from backend import chat_engine_supervisor as sup, ground, serve

NODE = Path(getattr(sys, "_base_executable", None) or sys.executable)
VERSION = "0.1.9-nabla.0123456789abcdef0123456789abcdef01234567"
# 셸처럼 `backend.serve` 를 진입 모듈로 돌리면서, 어느 스레드가 언제 무엇을 import 하는지와 기동의 자리 셋을 차례로 적는다
WATCHED = """
import json, runpy, sys, threading
seen = []

class Watch:
    def find_spec(self, name, path=None, target=None):
        seen.append([threading.current_thread().name, name])

def marked(owner, name, label):
    real = getattr(owner, name)
    def call(*args, **kwargs):
        done = real(*args, **kwargs)
        seen.append(["", label])
        return done
    setattr(owner, name, call)

from backend import chat_engine_supervisor, ground
marked(chat_engine_supervisor, "preload", "preloaded")
marked(ground, "prepare", "ground")
marked(chat_engine_supervisor.Supervisor, "_launch", "launched")
chat_engine_supervisor.node_version = lambda node, env, timeout: "26.13.1"      # node 자리의 파이썬
out = sys.argv.pop(1)
sys.meta_path.insert(0, Watch())
try:
    runpy.run_module("backend.serve", run_name="__main__", alter_sys=True)
finally:
    with open(out, "w", encoding="utf-8") as handle:
        json.dump(seen, handle)
"""


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _layer(base: Path) -> Path:
    layer = base / "layer"
    entry = layer.joinpath(*sup.BIN_PARTS)
    entry.parent.mkdir(parents=True)
    shutil.copyfile(REPO_ROOT / "tests" / "_engine_bin_fake.py", entry)
    (layer / sup.MANIFEST).write_text(json.dumps({"schema": 1, "version": VERSION, "dirty": False, "node": {"version": "26.13.1", "sha256": _sha256(NODE)},
                                                  "files": {"/".join(sup.BIN_PARTS): _sha256(entry)}}), encoding="utf-8")
    return layer


def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def _lines(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []


def test_the_engine_starts_on_the_ground_and_before_the_app(served, tmp_path):
    layer, home, out = _layer(tmp_path), tmp_path / "engine-home", tmp_path / "seen.json"
    env = {**served.env, sup.MANAGED_ENV: "1", sup.NODE_ENV: str(NODE), sup.DIR_ENV: str(layer), sup.HOME_ENV: str(home), sup.PORT_ENV: str(_free_port()),
           sup.DIGEST_ENV: _sha256(layer / sup.MANIFEST)}
    log = open(tmp_path / "server.log", "wb")
    server = subprocess.Popen([sys.executable, "-c", WATCHED, str(out), "--port", "0", "--instance", "first", "--exit-on-stdin-eof", "--nabla-names", ",".join(sup.SHELL_NAMES)],
                              cwd=REPO_ROOT, env=env, stdin=subprocess.PIPE, stdout=log, stderr=log)
    log.close()
    served.procs.append(server)
    health = se.wait_ready(server, served.root, served.logs, "first")
    deadline = time.monotonic() + 60
    state = {}
    while time.monotonic() < deadline and state.get("state") != "running":
        state = httpx.get(f"http://127.0.0.1:{health['port']}/api/engine/status", headers=se.AUTH_HEADERS, timeout=10).json().get("managed") or {}
        assert state.get("state") not in ("failed", "refused"), state
        time.sleep(0.05)
    assert state.get("state") == "running"
    assert se.close_and_wait(server) == 0, (tmp_path / "server.log").read_text(encoding="utf-8", errors="replace")[-3000:]

    assert len(_lines(home / "fake-starts.jsonl")) == 1               # 앱의 lifespan 은 이미 뜬 엔진을 그대로 둔다
    assert len(_lines(home / "fake-exits.jsonl")) == 1                # 서버가 끝나며 엔진도 스스로 끝냈다
    seen = [tuple(row) for row in json.loads(out.read_text(encoding="utf-8"))]
    order = [seen.index(mark) for mark in (("", "preloaded"), ("", "ground"), ("MainThread", "backend.main"))]
    assert order == sorted(order)
    assert seen.count(("", "ground")) == 1                            # lifespan 은 그 결과를 이어받는다
    assert seen.index(("", "launched")) > seen.index(("", "ground"))
    # 앱의 import 와 겹쳐 도는 동안 감독 스레드는 아무것도 import 하지 않는다 - 여기 이름이 서면 `chat_engine_supervisor.preload` 에 더한다
    late = sorted({name for thread, name in seen[order[0]:] if thread == "nabla-chat-engine"})
    assert not late, late


@pytest.fixture
def steps(monkeypatch) -> list:
    """`start_engine` 이 부르는 것을 차례로 적는다."""
    seen: list = []
    monkeypatch.setattr(sup, "managed_requested", lambda: True)
    monkeypatch.setattr(sup, "start", lambda root, *, ground: seen.append(("start", ground)))
    monkeypatch.setattr(sup, "stop", lambda *args: seen.append(("stop",)))
    monkeypatch.setattr(sup, "preload", lambda: seen.append(("preload",)))
    monkeypatch.setattr(ground, "prepare_early", lambda: seen.append(("ground", seen[0][1].is_set())))
    return seen


def test_the_engine_may_launch_only_after_the_ground(steps, tmp_path):
    with ExitStack() as stack:
        serve.start_engine(stack, tmp_path)
        assert [step[0] for step in steps] == ["start", "preload", "ground"]
        assert steps[2] == ("ground", False) and steps[0][1].is_set()
    assert steps[-1] == ("stop",)                                     # 그 뒤 앱의 import 가 실패해도 엔진이 남지 않는다


def test_a_ground_that_fails_stops_the_start_and_the_engine(steps, tmp_path, monkeypatch):
    def broken():
        raise ValueError("the saved approval policy cannot be read")

    monkeypatch.setattr(ground, "prepare_early", broken)
    with pytest.raises(ValueError), ExitStack() as stack:
        serve.start_engine(stack, tmp_path)
    assert not steps[0][1].is_set() and steps[-1] == ("stop",)


def test_a_server_without_a_managed_engine_leaves_everything_to_the_app(steps, tmp_path, monkeypatch):
    monkeypatch.setattr(sup, "managed_requested", lambda: False)
    with ExitStack() as stack:
        serve.start_engine(stack, tmp_path)
    assert steps == []


def test_the_app_takes_over_the_ground_of_its_own_root_once(tmp_path, monkeypatch):
    monkeypatch.setattr(ground, "prepare", lambda: ground.Ground(tmp_path, {"warnings": []}))
    ground.prepare_early()
    assert ground.claim(tmp_path).bootstrap == {"warnings": []}
    assert ground.claim(tmp_path) is None                             # 같은 프로세스의 다음 기동은 스스로 한다
    ground.prepare_early()
    assert ground.claim(tmp_path / "another") is None
