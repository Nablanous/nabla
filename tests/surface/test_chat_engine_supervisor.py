"""채팅 엔진의 관리 모드(D659) - 데스크톱 앱의 백엔드가 엔진 층의 엔진을 띄우고 지키고 끈다(`backend/chat_engine_supervisor.py`).

엔진은 가짜다: 임시 엔진 층의 `server/apps/server/dist/bin.mjs` 자리에 `tests/_engine_bin_fake.py` 를 복사하고, node 대신 기반 파이썬으로 띄운다(`python bin.mjs serve …`
- venv 의 런처를 거치지 않아 띄운 PID 가 곧 그 프로세스다). node 판 조회는 매니페스트의 판으로 바꿔 끼운다. 포트는 운영체제가 고른 빈 포트에서 시작하는
사다리이고, 금지 포트(라이브 T3 · 상주 · 개발판)는 어떤 시험도 묶지 않는다 - 금지 포트의 시험은 순수 함수와 기록하는 가짜 확인으로만 잰다. 실제 엔진 ·
모델 · CLI 는 하나도 뜨지 않고 열쇠 · 비밀은 시험 안에서 만든 가짜다.
"""
from __future__ import annotations

import dataclasses
import hashlib
import json
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
from contextlib import contextmanager
from pathlib import Path

import httpx
import pytest

from backend import approval_policy, atomic_io, audit, chat_engine, chat_engine_api, chat_engine_supervisor as sup, connection_keys, env as nabla_env
from backend import http_guard, serve, tasks
from backend import connection_capabilities as groups                # 연결 능력 표는 코어다(D663)
from conftest import TEST_API_TOKEN

from _chat_engine_world import engine_connection, world
from _paths import REPO_ROOT

pytestmark = pytest.mark.no_api_auth

ENGINE_VERSION = "0.1.9-nabla.0123456789abcdef0123456789abcdef01234567"
NODE_VERSION = "26.13.1"
FAKE = Path(__file__).resolve().parents[1] / "_engine_bin_fake.py"
NODE = Path(getattr(sys, "_base_executable", None) or sys.executable)
FAST = sup.Timings(first_ready=30, ready=30, ready_poll=0.05, health_every=0.2, health_misses=2, backoff_first=0.05, backoff_max=0.2,
                   healthy_reset=60, start_misses=3, node_probe=10, exit_wait=10, stop=8)


# ── 세계 ──────────────────────────────────────────────────────────────────────
def free_base() -> int:
    """사다리가 들어갈 빈 포트 하나 - 운영체제가 고른 임시 포트에서 시작한다(위로 200 칸이 65535 안이게). Windows 는 임시 포트를 차례로 내주므로 범위 끝(65335 위)에
    걸리면 잇단 bind(0) 이 모두 너무 높은 포트를 준다 - 차례가 범위 처음으로 돌아올 만큼 더 묻는다(늘 운영체제가 고른 동적 범위의 포트만 잡는다)."""
    for _ in range(600):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        if port + 200 <= 65535 and port not in sup.FORBIDDEN_PORTS:
            return port
    raise AssertionError("no free port")


def ladder_base(*avoid: int) -> int:
    """사다리 시험의 기준 포트 - 그 자리와 바로 위 칸(+LADDER_STEP)이 모두 비어 있다. Windows 는 임시 포트를 차례로 내주고(bind(0) · connect 모두) 바쁜
    기계에서는 그 차례가 1초에 수십 ~ 수백 칸 나아간다 - 막 받은 포트의 위 칸은 곧 남의 연결이 잡아 사다리가 한 칸 더 올랐다(CI 46137169168,
    `49327 == 49307 + 10`). 그래서 차례를 위 칸 너머로 보낸 뒤 두 칸을 감독의 눈(`port_free`)으로 잰다 - 지나간 칸은 차례가 범위를 한 바퀴 돌기 전에는
    운영체제가 다시 내주지 않는다. 위 칸이 제외 범위(Hyper-V 등)에 들거나 남이 쥐었으면 다른 기준을 찾는다."""
    for _ in range(100):
        base = free_base()
        above = base + sup.LADDER_STEP
        for _ in range(sup.LADDER_STEP):
            if not base < free_base() <= above:
                break
        if not {base, above} & set(avoid) and sup.port_free(base) and sup.port_free(above):
            return base
    raise AssertionError("no free pair of ladder ports")


def sha256_of(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write_manifest(layer: Path, *, version: str = ENGINE_VERSION, node_version: str = NODE_VERSION, dirty: bool = False,
                   node: Path = NODE) -> str:
    """층의 지금 파일들로 매니페스트를 쓴다(굽기가 하는 일) - 파일마다 sha256, 띄울 node 의 sha256. 그 바이트의 sha256(셸이 믿는 값)을 돌려준다."""
    files = {path.relative_to(layer).as_posix(): sha256_of(path) for path in sorted(layer.rglob("*"))
             if path.is_file() and path.name != sup.MANIFEST}
    (layer / sup.MANIFEST).write_text(json.dumps({"schema": 1, "commit": "0" * 40, "version": version, "dirty": dirty, "key": None,
                                                  "platform": "win32-x64", "node": {"version": node_version, "sha256": sha256_of(node)},
                                                  "files": files}), encoding="utf-8")
    return sha256_of(layer / sup.MANIFEST)


def make_layer(base: Path, *, version: str = ENGINE_VERSION, node_version: str = NODE_VERSION, dirty: bool = False) -> Path:
    layer = base / "layer"
    dist = layer / "server" / "apps" / "server" / "dist"
    dist.mkdir(parents=True)
    shutil.copyfile(FAKE, dist / "bin.mjs")
    write_manifest(layer, version=version, node_version=node_version, dirty=dirty)
    return layer


class World:
    def __init__(self, root: Path, layer: Path, home: Path, base: int, api_port: int):
        self.root, self.layer, self.home, self.base, self.api_port = root, layer, home, base, api_port
        self.supervisor: sup.Supervisor | None = None

    def plan(self, **plan) -> None:
        self.home.mkdir(parents=True, exist_ok=True)
        (self.home / "fake-engine.json").write_text(json.dumps(plan), encoding="utf-8")

    def starts(self) -> list[dict]:
        path = self.home / "fake-starts.jsonl"
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []

    def tickets(self) -> list[dict]:
        path = self.home / "fake-tickets.jsonl"
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []

    def exits(self) -> list[dict]:
        """stdin(수명 신호)이 닫혀 스스로 끝난 가짜 엔진들."""
        path = self.home / "fake-exits.jsonl"
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []

    def impostor(self, pid: int, instance) -> None:
        """그 pid 의 건강이 다른 instance 를 말하게 한다 - 돌던 엔진의 포트를 남이 잡은 판."""
        (self.home / "fake-impostor.json").write_text(json.dumps({"pid": pid, "instance": instance}), encoding="utf-8")

    def start(self, **timings) -> sup.Supervisor:
        cfg = sup.config()
        assert cfg is not None
        self.supervisor = sup.Supervisor(cfg, root=self.root, app_version="0.3.0", timings=sup.Timings(**{**FAST.__dict__, **timings}))
        sup._CURRENT = self.supervisor                       # 모듈의 감독 자리(`chat_engine` 의 상태 · embed 가 읽는다)
        self.supervisor.start()
        return self.supervisor

    def wait(self, state: str, timeout: float = 30.0, *, also=lambda: True) -> dict:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            view = self.supervisor.view()
            if view["state"] == state and also():
                return view
            time.sleep(0.05)
        raise AssertionError(f"the supervisor did not reach {state}: {self.supervisor.view()} starts={len(self.starts())}")

    def log(self) -> str:
        path = self.root / "logs" / sup.LOG_NAME
        return path.read_text(encoding="utf-8") if path.exists() else ""


def set_managed(monkeypatch, w: World, *, names=sup.SHELL_NAMES) -> None:
    """셸이 엔진 층과 함께 띄운 백엔드처럼 - 다섯 이름을 환경에 두고 셸이 넘긴 이름으로 적는다(serve 의 `publish_env` 가 하는 일)."""
    values = {sup.MANAGED_ENV: "1", sup.NODE_ENV: str(NODE), sup.DIR_ENV: str(w.layer), sup.HOME_ENV: str(w.home), sup.PORT_ENV: str(w.base),
              sup.DIGEST_ENV: sha256_of(w.layer / sup.MANIFEST)}
    for name, value in values.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setenv(sup.API_BASE_ENV, f"http://127.0.0.1:{w.api_port}")
    sup.note_launcher_names(names)


@pytest.fixture
def w(tmp_path, monkeypatch, sealed_home):
    root = world(tmp_path, monkeypatch)                                      # 데이터 뿌리 `<tmp>/nabla`, 홈 `<tmp>/home`(sealed_home 과 같다)
    monkeypatch.setattr(sup, "node_version", lambda node, env, timeout: NODE_VERSION)
    # Windows 는 듣는 이 없는 루프백 포트로의 연결을 곧바로 거절하지 않고 SYN 을 다시 보내 건강 확인의 상한(2초)을 다 쓴다 - 준비 전에 끝난 엔진 · 건강을 닫은
    # 엔진을 찌를 때마다다. 듣는 포트의 연결은 엔진이 바빠도 커널이 곧바로 맺으므로 연결의 상한만 줄이고 답을 기다리는 상한은 그대로 둔다
    monkeypatch.setattr(chat_engine, "HEALTH_TIMEOUT", httpx.Timeout(chat_engine.HEALTH_TIMEOUT, connect=0.25))
    sup._forget_launcher_names()
    made = World(root, make_layer(tmp_path), tmp_path / "Nabla Test" / "engine", free_base(), free_base())
    yield made
    if made.supervisor is not None:
        made.supervisor.stop(10)
    sup._CURRENT = None
    sup._forget_launcher_names()


@pytest.fixture
def managed(w, monkeypatch):
    set_managed(monkeypatch, w)
    return w


def pid_alive(pid: int) -> bool:
    from backend import procinfo

    return procinfo.started_at(pid) is not None


def end(pid: int) -> None:
    if os.name == "nt":
        subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, timeout=20)
    else:
        os.kill(pid, 9)


# ── 켜는 법 ───────────────────────────────────────────────────────────────────
def test_a_dotenv_line_cannot_turn_managed_mode_on(w, monkeypatch):
    """데이터 뿌리의 `.env` 가 다섯 이름을 올려도 관리 모드가 아니다 - 셸이 `--nabla-names` 로 넘긴 이름이어야 한다(개발 · 상주 백엔드는 그대로)."""
    lines = [f"{sup.MANAGED_ENV}=1", f"{sup.NODE_ENV}={NODE}", f"{sup.DIR_ENV}={w.layer}", f"{sup.HOME_ENV}={w.home}", f"{sup.PORT_ENV}={w.base}",
             f"{sup.DIGEST_ENV}={sha256_of(w.layer / sup.MANIFEST)}"]
    (w.root / ".env").write_text("\n".join(lines) + "\n", encoding="utf-8")
    for name in sup.SHELL_NAMES:
        monkeypatch.setenv(name, "placeholder")                   # 시험 뒤에 없던 상태로 되돌리게 적어 둔다
        monkeypatch.delenv(name)
    nabla_env._load_dotenv(w.root / ".env")                       # 백엔드 기동의 `.env` 올리기(`load_env`)와 같은 길
    assert os.environ[sup.MANAGED_ENV] == "1"                     # `.env` 는 올렸다
    assert sup.managed_requested() is False and sup.config() is None
    assert sup.start(w.root) is None and sup.view() is None
    assert chat_engine.status(probe=lambda origin: (False, None))["managed"] is None


def test_the_launcher_names_turn_it_on_through_serve(w, monkeypatch):
    """serve 의 `publish_env` 가 셸이 넘긴 이름을 감독에 적는다 - 그 이름에 `NABLA_ENGINE_MANAGED` 가 있고 값이 1 이면 켜진다."""
    for name, value in ((sup.MANAGED_ENV, "1"), (sup.NODE_ENV, str(NODE)), (sup.DIR_ENV, str(w.layer)), (sup.HOME_ENV, str(w.home)),
                        (sup.PORT_ENV, str(w.base)), (sup.DIGEST_ENV, sha256_of(w.layer / sup.MANIFEST))):
        monkeypatch.setenv(name, value)
    for name in ("NABLA_ALLOWED_ORIGINS", "NABLA_API_BASE", "NABLA_INSTANCE_ID"):
        monkeypatch.setenv(name, os.environ.get(name, ""))       # publish_env 가 바꾸는 이름 - 시험 뒤에 되돌린다
    assert sup.managed_requested() is False
    serve.publish_env(w.api_port, "instance-1", list(sup.SHELL_NAMES))
    assert sup.managed_requested() is True
    cfg = sup.config()
    assert cfg.node == NODE and cfg.layer == w.layer and cfg.home == w.home and cfg.port == w.base
    assert cfg.api_base == f"http://127.0.0.1:{w.api_port}" and cfg.digest == sha256_of(w.layer / sup.MANIFEST)


def test_a_name_that_did_not_come_from_the_shell_is_a_failure_not_a_fallback(w, monkeypatch):
    """`NABLA_ENGINE_MANAGED` 만 셸에서 오고 node 경로가 `.env` 에서 왔으면 띄우지 않는다 - 데이터 뿌리의 한 줄이 엔진의 실행 파일을 바꾸지 못한다."""
    set_managed(monkeypatch, w, names=[n for n in sup.SHELL_NAMES if n != sup.NODE_ENV])
    with pytest.raises(sup.EngineProblem) as caught:
        sup.config()
    assert caught.value.state == "failed" and sup.NODE_ENV in caught.value.message
    broken = sup.start(w.root)
    try:
        assert broken.view()["state"] == "failed" and broken.view()["code"] == "launch_settings"
        assert w.starts() == []
    finally:
        sup.stop()


# ── 층 묶기(R2 P2) ────────────────────────────────────────────────────────────
# 층 옆의 매니페스트는 스스로를 증명하지 못한다 - 셸이 넘긴 값(패키지 정체성이 고정한 매니페스트의 sha256)에 맞대고, 파일과 띄울 node 를 매니페스트에 맞댄 뒤에만
# node 를 처음 돌린다(판 조회). 어긋나면 `engine_layer` 로 멈추고 아무것도 돌리지 않는다.
def refused_before_any_node_runs(w, monkeypatch) -> dict:
    ran: list = []
    monkeypatch.setattr(sup, "node_version", lambda node, env, timeout: ran.append(str(node)) or NODE_VERSION)
    w.start()
    view = w.wait("failed")
    assert view["code"] == "engine_layer" and view["hint"] == "Reinstall Nabla."
    assert ran == [] and w.starts() == []                            # node 의 판 조회조차 돌지 않았다
    return view


def refusal_line(w) -> str:
    """엔진 기록의 층 거절 줄 - 감독이 거절의 까닭(`EngineProblem.diagnostic`)을 붙여 적는다."""
    return next(line for line in w.log().splitlines() if sup._ALTERED[0] in line)


def test_a_payload_changed_together_with_its_manifest_is_not_run(managed, monkeypatch):
    w = managed
    engine_connection()
    trusted = sha256_of(w.layer / sup.MANIFEST)
    entry = w.layer.joinpath(*sup.BIN_PARTS)
    entry.write_text(entry.read_text(encoding="utf-8") + "\n# changed after the build\n", encoding="utf-8")
    write_manifest(w.layer)                                          # 매니페스트도 새 바이트에 맞췄다 - 층 안의 대조만으로는 지난다
    view = refused_before_any_node_runs(w, monkeypatch)
    assert view["message"] == sup._ALTERED[0]
    assert f"manifest sha256 {sha256_of(w.layer / sup.MANIFEST)[:12]}" in refusal_line(w) and trusted[:12] in refusal_line(w)


def test_a_changed_or_added_layer_file_is_not_run(managed, monkeypatch):
    w = managed
    engine_connection()
    (w.layer / "server" / "apps" / "server" / "dist" / "node_modules").mkdir()
    (w.layer / "server" / "apps" / "server" / "dist" / "node_modules" / "planted.mjs").write_text("// planted\n", encoding="utf-8")
    refused_before_any_node_runs(w, monkeypatch)


def test_files_an_older_build_left_in_the_layer_are_not_run_and_the_log_names_them(managed, monkeypatch):
    """옛 판을 지우지 못한 채 새 판을 덮어 푼 설치(2026-12-11, 0.4.3 위에 풀린 0.4.10)의 꼴 - 판마다 이름이 바뀌는 번들 조각이 매니페스트 밖에 남는다.
    심은 파일과 가려낼 수 없으니 띄우지 않되, 엔진 기록에 어긋난 모양(갈래마다 수와 층 안의 이름 몇)을 남긴다. 사용자 폴더가 든 절대 경로는 적지 않는다."""
    w = managed
    engine_connection()
    dist = w.layer / "server" / "apps" / "server" / "dist"
    for index in range(7):
        (dist / f"ChatView-old{index}.mjs").write_text("// a chunk of an older build\n", encoding="utf-8")
    view = refused_before_any_node_runs(w, monkeypatch)
    assert view["message"] == sup._ALTERED[0]
    line = refusal_line(w)
    assert f"engine {ENGINE_VERSION}: 7 extra [server/apps/server/dist/ChatView-old0.mjs, " in line and " +2 more]" in line
    assert "0 missing" in line and "0 changed" in line and "node differs" not in line
    assert str(w.layer) not in line and str(w.layer.parent) not in line


def test_an_altered_node_binary_is_not_run(managed, monkeypatch, tmp_path):
    w = managed
    engine_connection()
    altered = tmp_path / "node.exe"
    altered.write_bytes(NODE.read_bytes() + b"\0")
    monkeypatch.setenv(sup.NODE_ENV, str(altered))
    refused_before_any_node_runs(w, monkeypatch)


def test_the_trusted_value_must_come_from_the_shell_and_look_like_a_digest(managed, monkeypatch):
    w = managed
    for value in ("", "not-a-digest", "A" * 64):
        monkeypatch.setenv(sup.DIGEST_ENV, value)
        with pytest.raises(sup.EngineProblem) as caught:
            sup.config()
        assert caught.value.code == "launch_settings" and sup.DIGEST_ENV in caught.value.message
    sup._forget_launcher_names()
    set_managed(monkeypatch, w, names=[name for name in sup.SHELL_NAMES if name != sup.DIGEST_ENV])
    with pytest.raises(sup.EngineProblem) as caught:
        sup.config()
    assert sup.DIGEST_ENV in caught.value.message                   # `.env` 의 한 줄이 값을 대신하지 못한다


@pytest.fixture(params=["here", "apart"])
def measured(request, monkeypatch):
    """층을 재는 두 길 - 이 프로세스(작은 층)와 따로 뜬 프로세스(진짜 층, D781). 답도 거절의 까닭도 같다."""
    if request.param == "apart":
        monkeypatch.setattr(sup, "APART_FILES", 0)
        monkeypatch.setattr(sup.layer_files, "measure", lambda *args: pytest.fail("the other process did not answer"))
    return request.param


@contextmanager
def held(path: Path):
    """아무도 읽지 못하게 쥔 파일 - Windows 는 공유 없이 연 핸들, 그 밖은 권한."""
    if os.name == "nt":
        import _winapi

        handle = _winapi.CreateFile(str(path), _winapi.GENERIC_READ, 0, _winapi.NULL, _winapi.OPEN_EXISTING, 0, _winapi.NULL)
        try:
            yield
        finally:
            _winapi.CloseHandle(handle)
        return
    if os.geteuid() == 0:
        pytest.skip("root reads every file")
    mode = path.stat().st_mode
    path.chmod(0)
    try:
        yield
    finally:
        path.chmod(mode)


def test_read_layer_checks_the_manifest_bytes_the_files_and_the_node(w, tmp_path, measured):
    digest = sha256_of(w.layer / sup.MANIFEST)
    layer = sup.read_layer(w.layer, digest=digest, node=NODE)
    assert layer.version == ENGINE_VERSION and layer.bin == w.layer.joinpath(*sup.BIN_PARTS)
    for wrong in ("0" * 64, "", "zz"):
        with pytest.raises(sup.EngineProblem):
            sup.read_layer(w.layer, digest=wrong, node=NODE)
    entry = w.layer.joinpath(*sup.BIN_PARTS)
    entry.write_bytes(entry.read_bytes() + b"#")                     # 매니페스트는 그대로, 파일만 바뀌었다
    with pytest.raises(sup.EngineProblem) as caught:
        sup.read_layer(w.layer, digest=digest, node=NODE)
    assert caught.value.code == "engine_layer"
    entry.unlink()                                                   # 빠진 진입점
    with pytest.raises(sup.EngineProblem):
        sup.read_layer(w.layer, digest=digest, node=NODE)


def test_a_refused_layer_names_what_differs_without_user_paths(w, tmp_path, measured):
    """거절의 까닭(`diagnostic` - 엔진 기록에 실린다)은 갈래마다 수와 층 안의 `/` 상대 이름이다: 바뀐 · 빠진 · 더한 파일, 다른 node, 믿는 값과 다른 매니페스트."""
    dist = w.layer / "server" / "apps" / "server" / "dist"
    (dist / "chunk-a.mjs").write_text("// a\n", encoding="utf-8")
    (dist / "chunk-b.mjs").write_text("// b\n", encoding="utf-8")
    digest = write_manifest(w.layer)
    (dist / "chunk-a.mjs").write_text("// a, edited\n", encoding="utf-8")
    (dist / "chunk-b.mjs").unlink()
    altered = tmp_path / "node.exe"
    altered.write_bytes(NODE.read_bytes() + b"\0")
    with pytest.raises(sup.EngineProblem) as caught:
        sup.read_layer(w.layer, digest=digest, node=altered)
    diagnostic = caught.value.diagnostic
    assert caught.value.message == sup._ALTERED[0]
    assert "0 extra" in diagnostic and "1 missing [server/apps/server/dist/chunk-b.mjs]" in diagnostic
    assert "1 changed [server/apps/server/dist/chunk-a.mjs]" in diagnostic and "node differs" in diagnostic
    with pytest.raises(sup.EngineProblem) as caught:
        sup.read_layer(w.layer, digest="0" * 64, node=NODE)
    assert f"manifest sha256 {digest[:12]}" in caught.value.diagnostic and "000000000000" in caught.value.diagnostic
    (w.layer / sup.MANIFEST).unlink()
    with pytest.raises(sup.EngineProblem) as caught:
        sup.read_layer(w.layer, digest=digest, node=NODE)
    assert caught.value.message == sup._DAMAGED[0] and "FileNotFoundError" in caught.value.diagnostic
    assert str(tmp_path) not in diagnostic + caught.value.diagnostic


def test_an_unreadable_file_is_named_without_user_paths(w, tmp_path, measured):
    """읽지 못한 파일(다른 프로그램이 잠근 파일, 없어진 node)은 손상으로 거절하되 기록에 그 이름을 남긴다 - 층 안이면 상대 이름, 층 밖의 node 면 `the node binary`."""
    digest = sha256_of(w.layer / sup.MANIFEST)
    gone = tmp_path / "gone" / "node.exe"
    with pytest.raises(sup.EngineProblem) as caught:
        sup.read_layer(w.layer, digest=digest, node=gone)
    assert caught.value.message == sup._DAMAGED[0]
    assert caught.value.diagnostic == f"engine {ENGINE_VERSION}: the node binary is unreadable (FileNotFoundError)"
    with held(w.layer.joinpath(*sup.BIN_PARTS)), pytest.raises(sup.EngineProblem) as locked_out:
        sup.read_layer(w.layer, digest=digest, node=NODE)
    assert locked_out.value.message == sup._DAMAGED[0]
    assert locked_out.value.diagnostic == f"engine {ENGINE_VERSION}: server/apps/server/dist/bin.mjs is unreadable (PermissionError)"
    assert str(tmp_path) not in caught.value.diagnostic + locked_out.value.diagnostic


@pytest.mark.skipif(os.name != "nt", reason="junctions are a Windows link")
def test_a_junction_in_the_layer_is_refused_without_path_is_junction(w, tmp_path, monkeypatch, measured):
    """층 안의 junction 은 손댄 층이다. `Path.is_junction` 은 3.12 부터라(프로젝트는 3.11 이상) 그것이 없는 판에서도 `engine_layer` 로 멈춰야 한다 -
    예전에는 AttributeError 가 났고 OSError 처리에 걸리지 않았다(#663 R2)."""
    import pathlib
    import _winapi

    outside = tmp_path / "outside-layer"
    outside.mkdir()
    (outside / "extra.js").write_text("synthetic", encoding="utf-8")
    _winapi.CreateJunction(str(outside), str(w.layer / "server" / "linked"))
    digest = write_manifest(w.layer)
    for owner in type(w.layer).__mro__:                              # 3.11 처럼 - 그 메서드가 없는 Path
        if "is_junction" in vars(owner):
            monkeypatch.delattr(owner, "is_junction")
    assert not hasattr(pathlib.Path(w.layer), "is_junction")
    with pytest.raises(sup.EngineProblem) as caught:
        sup.read_layer(w.layer, digest=digest, node=NODE)
    assert caught.value.code == "engine_layer" and caught.value.message == sup._ALTERED[0]
    assert caught.value.diagnostic == "link in the layer: server/linked"


@pytest.mark.parametrize("answer", ["raise SystemExit(3)", "print('no answer')", "print('{\"link\": null, \"found\": [\"a\"], \"hashes\": {\"a\": \"zz\"}}')"],
                         ids=["stops", "not JSON", "not the listed files"])
def test_the_server_checks_the_layer_itself_when_the_other_process_cannot(w, tmp_path, monkeypatch, caplog, answer):
    broken = tmp_path / "broken.py"
    broken.write_text(answer, encoding="utf-8")
    monkeypatch.setattr(sup, "APART_FILES", 0)
    monkeypatch.setattr(sup, "APART_SCRIPT", broken)
    with caplog.at_level("INFO", logger="nabla.engine"):
        layer = sup.read_layer(w.layer, digest=sha256_of(w.layer / sup.MANIFEST), node=NODE)
    assert layer.version == ENGINE_VERSION and "checked in this process" in caplog.text


def test_the_bundle_is_searched_for_direct_mode_only_when_asked(w, monkeypatch):
    searched: list[Path] = []
    monkeypatch.setattr(sup, "_dist_supports_connect", lambda dist: searched.append(dist) or True)
    layer = sup.read_layer(w.layer, digest=sha256_of(w.layer / sup.MANIFEST), node=NODE)
    assert searched == []
    assert layer.supports_connect and layer.supports_connect and searched == [layer.bin.parent]


# ── 준비 · 상태 · embed ───────────────────────────────────────────────────────
@pytest.mark.parametrize("outcome", ["ready", "stopped"])
def test_an_engine_started_early_waits_for_the_ground(managed, outcome):
    """`serve` 가 앱보다 먼저 띄운 감독은 엔진의 파일을 미리 맞대고, 바닥이 설 때까지 엔진을 띄우지 않는다. 그 사이에 멈추면 끝내 띄우지 않는다(D782)."""
    w = managed
    engine_connection()
    ground = threading.Event()
    w.supervisor = sup.Supervisor(sup.config(), root=w.root, app_version="0.3.0", timings=FAST, ground=ground)
    w.supervisor.start()
    deadline = time.monotonic() + 10
    while w.supervisor.view()["version"] is None and time.monotonic() < deadline:
        time.sleep(0.02)
    assert w.supervisor.view()["version"] == ENGINE_VERSION           # 층은 이미 맞댔다
    time.sleep(0.2)
    assert w.starts() == []
    if outcome == "ready":
        ground.set()
        assert w.wait("running")["version"] == ENGINE_VERSION
    else:
        w.supervisor.stop(10)
        assert w.starts() == []


def test_the_engine_becomes_ready_and_status_embed_and_state_files_follow(managed):
    w = managed
    engine_connection()
    w.start()
    view = w.wait("running")
    assert view["port"] == w.base and view["origin"] == f"http://127.0.0.1:{w.base}" and view["version"] == ENGINE_VERSION
    started = w.starts()
    assert len(started) == 1
    assert started[0]["argv"] == ["serve", "--base-dir", str(w.home), "--host", "127.0.0.1", "--port", str(w.base), "--exit-on-stdin-eof"]
    assert Path(started[0]["cwd"]) == w.home
    # 이 시작의 instance - 감독이 지어 엔진에 주고, 건강이 그것을 말할 때만 준비였다(S6). 화면의 상태에는 싣지 않는다
    instance = started[0]["values"][sup.INSTANCE_ENV]
    assert view["instance"] == instance and len(instance) == 36
    # 상태 파일(셸이 PID · 출처를 읽는다)과 홈의 표지
    state = json.loads((w.root / sup.STATE_FILE).read_text(encoding="utf-8"))
    assert state["pid"] == started[0]["pid"] and state["port"] == w.base and state["origin"] == view["origin"]
    assert state["version"] == ENGINE_VERSION and state["home"] == str(w.home) and isinstance(state["started"], float)
    assert json.loads((w.home / sup.MARKER).read_text(encoding="utf-8")) == {"appVersion": "0.3.0", "engineVersion": ENGINE_VERSION,
                                                                              "port": w.base}
    # 상태 - 출처는 감독의 엔진 하나, 설정의 엔진 출처(닫힌 포트)는 보지 않는다
    seen = chat_engine.status()
    assert seen["configured"] is True and seen["reachable"] is True and seen["version"] == ENGINE_VERSION and seen["problems"] == []
    assert seen["webOrigin"] == seen["serverOrigin"] == view["origin"]
    assert seen["managed"]["state"] == "running" and seen["managed"]["log"] == str(w.root / "logs" / sup.LOG_NAME)
    assert "instance" not in seen["managed"]
    # embed - 비밀은 감독의 엔진에만 간다
    assert chat_engine.embed_url() == {"url": "/api/runtime/#token=one-time-test"}
    assert w.tickets() == [{"ok": True}]
    assert "engine ready" in w.log()


def test_embed_is_not_asked_while_the_engine_is_not_alive(managed):
    """감독의 엔진이 살아 있지 않으면 embed 는 엔진을 부르지 않는다(503) - 죽은 사이 같은 포트를 남이 잡았으면 그쪽에 비밀이 간다."""
    w = managed
    engine_connection()
    sup._CURRENT = None
    assert sup.view()["state"] == "starting"                          # 셸은 켰고 감독은 아직 - 시작 중이다
    with pytest.raises(chat_engine.EngineError) as caught:
        chat_engine.embed_url()
    # 계약 5절의 낱말 그대로 - Chat 탭은 이 답을 닿지 않음과 Retry(조용한 다시 묻기)로 읽는다(`engineChat.js` 의 `unreachableError`)
    assert caught.value.status == 502 and caught.value.code == "engine_unreachable" and "not running" in caught.value.message
    starting = chat_engine.status(probe=lambda origin: pytest.fail("a starting engine is not probed"))
    assert starting["configured"] is True and starting["reachable"] is False and starting["webOrigin"] is None
    assert starting["managed"]["state"] == "starting"
    w.start(backoff_first=30, backoff_max=30)                          # 다시 띄우기를 늦춘다 - 그 사이의 embed 를 잰다
    view = w.wait("running")
    pid = w.starts()[0]["pid"]
    end(pid)                                                           # 감독이 알아채기 전에 엔진이 죽었다
    deadline = time.monotonic() + 10
    while pid_alive(pid) and time.monotonic() < deadline:
        time.sleep(0.05)
    with pytest.raises(chat_engine.EngineError) as caught:
        chat_engine.embed_url()
    assert caught.value.status == 502 and caught.value.code == "engine_unreachable"
    assert w.tickets() == []                                           # 어떤 판에서도 비밀이 나가지 않았다
    assert view["origin"]


def test_the_engine_process_counts_as_alive_before_it_is_ready_and_not_after_it_ends(managed):
    """끝내기 물음(`engine_threads.active_threads`, R2 P1)이 "엔진이 없다" 고 말해도 되는 것은 프로세스가 없을 때뿐이다 - 준비 전의 엔진은 산 것이다."""
    w = managed
    engine_connection()
    assert sup.engine_process_alive() is False                         # 감독이 없다
    w.plan(version=ENGINE_VERSION, delay=1.5)                          # 건강이 늦게 선다
    w.start()
    deadline = time.monotonic() + 10
    while not w.starts() and time.monotonic() < deadline:
        time.sleep(0.02)
    assert w.supervisor.view()["state"] == "starting" and sup.engine_process_alive() is True
    assert sup.engine_alive() is False                                 # 준비된 엔진은 아니다 - embed 는 아직 닫혀 있다
    w.wait("running")
    w.supervisor.stop(10)
    assert sup.engine_process_alive() is False


def test_status_outside_managed_mode_says_managed_null(w):
    seen = chat_engine.status(probe=lambda origin: (False, None))
    assert seen["managed"] is None and "configured" in seen


# ── 다시 띄우기 · 기다림 · 실패 ────────────────────────────────────────────────
def test_an_engine_that_exits_is_restarted_after_a_wait_even_with_code_zero(managed):
    """예상하지 못한 종료는 기다림 뒤 다시 띄운다 - 코드 0 도(엔진의 Reclaim 은 서버를 끝내고 다시 띄우기를 기대한다)."""
    w = managed
    engine_connection()
    w.plan(version=ENGINE_VERSION, exit_after=0.5, exit_code=0)
    w.start()
    w.wait("running")
    w.wait("running", also=lambda: len(w.starts()) >= 2)
    first, second = w.starts()[:2]
    assert first["pid"] != second["pid"] and second["port"] == w.base   # 같은 포트로 돌아온다(출처 · 엔진 웹의 저장소가 그대로)
    assert "engine exited code=0" in w.log()


def test_an_engine_that_stops_answering_health_is_ended_and_restarted(managed):
    w = managed
    engine_connection()
    w.plan(version=ENGINE_VERSION, stop_health_after=0.4)
    w.start()
    w.wait("running")
    w.wait("running", timeout=60, also=lambda: len(w.starts()) >= 2)
    assert not pid_alive(w.starts()[0]["pid"])                         # 대답하지 않던 엔진은 트리째 끝났다
    assert "health checks; restarting" in w.log()


def test_three_exits_before_ready_stop_with_failed_and_the_log_path(managed):
    w = managed
    engine_connection()
    w.plan(exit=1)
    w.start()
    view = w.wait("failed")
    assert view["code"] == "not_ready" and view["exit_code"] == 1
    assert "exit code" not in view["message"].lower() and view["hint"] is None and str(w.root / "logs") in view["log"]
    assert "exit code 1" in w.log()
    assert len(w.starts()) == 3
    time.sleep(0.5)
    assert len(w.starts()) == 3                                         # 멈췄다 - 사람의 다시 시도를 기다린다
    w.plan(version=ENGINE_VERSION)
    assert w.supervisor.request_restart() is True
    w.wait("running")


def test_an_engine_that_keeps_stopping_soon_after_ready_stops_with_failed(managed):
    """준비된 엔진이 오래 버티지 못하고(60초 안에) 끝나기를 잇달아 세 번 하면 끝없이 다시 띄우지 않고 `failed` 로 까닭과 로그 경로를 보인다 - 준비 전의
    세 번과 같은 규칙이다. 코드 0 의 종료(엔진의 Reclaim)는 세지 않는다. 사람의 다시 시도로 다시 돈다."""
    w = managed
    engine_connection()
    w.plan(version=ENGINE_VERSION, exit_after=0.5, exit_code=3)
    w.start()
    view = w.wait("failed", timeout=60)
    assert view["code"] == "unstable" and view["exit_code"] == 3
    assert "exit code" not in view["message"].lower() and view["hint"] is None and str(w.root / "logs") in view["log"]
    assert "exit code 3" in w.log()
    assert len(w.starts()) == 3
    time.sleep(0.5)
    assert len(w.starts()) == 3                                         # 멈췄다 - 사람의 다시 시도를 기다린다
    w.plan(version=ENGINE_VERSION)
    assert w.supervisor.request_restart() is True
    w.wait("running")


def test_a_wrong_engine_version_is_not_ready(managed):
    w = managed
    engine_connection()
    w.plan(version="0.0.0-other")
    w.start()
    view = w.wait("failed")
    assert "0.0.0-other" in view["message"] and ENGINE_VERSION in view["message"]
    assert len(w.starts()) == 3


# ── instance(S6) - 그 포트에서 답한 것이 감독이 띄운 그 엔진인가 ─────────────────
def test_every_start_gets_its_own_instance_and_the_lifeline(managed):
    """감독은 시작마다 새 instance 를 지어 엔진에 주고 수명 신호(`--exit-on-stdin-eof`)를 붙인다 - 다시 띄운 엔진의 건강은 옛 instance 로 준비가 되지 않는다."""
    w = managed
    engine_connection()
    w.plan(version=ENGINE_VERSION, exit_after=0.5, exit_code=1)
    w.start()
    view = w.wait("running", also=lambda: len(w.starts()) >= 2)
    first, second = w.starts()[:2]
    assert first["argv"][-1] == second["argv"][-1] == "--exit-on-stdin-eof"
    assert first["values"][sup.INSTANCE_ENV] != second["values"][sup.INSTANCE_ENV]
    assert view["instance"] in {row["values"][sup.INSTANCE_ENV] for row in w.starts()[1:]}


@pytest.mark.parametrize("plan", [{"instance": "impostor-0123456789"}, {"instance": None}, {"omit_instance": True}],
                         ids=["another instance", "null instance", "no instance field"])
def test_a_health_answer_from_another_instance_is_never_ready_and_never_gets_the_embed_secret(managed, plan):
    """같은 포트에서 판까지 맞게 답해도 감독이 준 instance 가 아니면 남의 프로세스다(엔진이 죽은 사이 그 포트를 잡은 다른 Windows 사용자 포함) - 준비로 보지
    않고 자기 엔진을 끝내며 실패로 센다. 세 번이면 `failed` 이고, 그동안 embed 는 엔진을 부르지 않아 비밀이 어디에도 가지 않는다."""
    w = managed
    engine_connection()
    w.plan(version=ENGINE_VERSION, **plan)
    w.start()
    view = w.wait("failed")
    assert view["code"] == "not_ready" and "instance" in view["message"] and str(w.base) in view["message"]
    assert len(w.starts()) == 3 and not any(pid_alive(row["pid"]) for row in w.starts())
    with pytest.raises(chat_engine.EngineError) as caught:
        chat_engine.embed_url()
    assert caught.value.status == 502 and caught.value.code == "engine_unreachable"
    assert w.tickets() == []
    assert chat_engine.status()["reachable"] is False


class _HealthClient:
    """`chat_engine._read_health` 가 부르는 httpx 클라이언트 자리 - 정해 둔 건강 답 하나를 돌려준다."""

    def __init__(self, doc):
        self.doc = doc

    def get(self, url, headers=None, timeout=None):
        return type("Answer", (), {"status_code": 200, "json": lambda _self: self.doc})()


def test_the_engine_instance_rule_is_not_the_provider_instance_rule():
    """감독이 짓는 instance 는 무작위 UUID 라 숫자로 시작할 수 있다(열여섯 번에 열 번) - provider instance id 의 규칙(글자로 시작, 제어면의 `instanceId`)으로
    읽으면 그 엔진은 준비가 되지 않는다. 거꾸로 엔진의 규칙이 provider 의 것을 덮으면 제어면이 숫자로 시작하는 instance id 를 받아들인다. 두 규칙은 따로다."""
    uuid_like = "0d2b5e8c-1a36-4c3e-9a7f-4f0c2a8e6b1d"
    answer = {"ok": True, "product": "Nabla", "version": ENGINE_VERSION}
    seen = chat_engine._read_health(_HealthClient({**answer, "instance": uuid_like}), "http://127.0.0.1:1")
    assert seen.instance == uuid_like and seen.version == ENGINE_VERSION
    assert not chat_engine._INSTANCE_RE.fullmatch(uuid_like)                   # provider instance id 는 여전히 글자로 시작한다
    for bad in ("two words", "a;b", "x" * 65, "", 7, None):
        assert chat_engine._read_health(_HealthClient({**answer, "instance": bad}), "http://127.0.0.1:1").instance is None, bad


def test_another_instance_on_a_running_engines_port_gets_no_embed_secret_and_a_restart(managed):
    """준비된 엔진의 포트에서 다른 instance 가 답하면(같은 사용자의 포트 가로채기 · 끝나 가는 엔진 자리) embed 는 건강부터 물어 비밀을 보내지 않고, 상태는 닿지
    않음이며, 감독은 건강 실패 세 번을 기다리지 않고 곧바로 엔진을 끝내고 다시 띄운다. 새 엔진에는 비밀이 간다."""
    w = managed
    engine_connection()
    w.start(health_misses=50)                                          # 세 번의 실패를 기다렸다면 이 시험 안에 다시 띄우지 않는다
    w.wait("running")
    first = w.starts()[0]["pid"]
    w.impostor(first, "impostor-0123456789")
    with pytest.raises(chat_engine.EngineError) as caught:
        chat_engine.embed_url()
    assert caught.value.status == 502 and caught.value.code == "engine_unreachable"
    assert w.tickets() == []
    seen = chat_engine.status()
    assert seen["reachable"] is False and seen["version"] is None
    w.wait("running", also=lambda: len(w.starts()) >= 2)
    assert not pid_alive(first) and "answered as another instance" in w.log()
    assert chat_engine.embed_url()["url"].endswith("/#token=one-time-test")
    assert w.tickets() == [{"ok": True}]


# ── 고아(종료 코드 78) ────────────────────────────────────────────────────────
def test_an_earlier_engine_of_this_app_is_ended_once_and_replaced(managed):
    """홈을 쥔 서버가 이 층의 node 로 뜬 자기 옛 엔진이면(앞 백엔드가 남긴 고아) 한 번만 끝내고 다시 띄운다."""
    w = managed
    engine_connection()
    w.home.mkdir(parents=True)
    port = free_base()
    orphan = subprocess.Popen([str(NODE), str(w.layer / "server" / "apps" / "server" / "dist" / "bin.mjs"), "serve", "--base-dir", str(w.home),
                               "--host", "127.0.0.1", "--port", str(port)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                              start_new_session=os.name != "nt")
    try:
        deadline = time.monotonic() + 20
        while not (w.home / "userdata" / "server-runtime.json").exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        w.start()
        w.wait("running")
        assert orphan.wait(timeout=10) is not None                      # 옛 엔진은 끝났다
        pids = [row["pid"] for row in w.starts()]
        assert len(pids) == 3 and pids[0] == orphan.pid                  # 고아 · 78 로 끝난 시도 · 새 엔진
        assert "ending an earlier chat engine of this app" in w.log()
    finally:
        if orphan.poll() is None:
            end(orphan.pid)


@pytest.mark.skipif(os.name != "nt", reason="the foreign holder is a Windows program")
def test_another_program_holding_the_home_is_never_ended(managed):
    """78 인데 홈의 기록이 이 층의 node 가 아닌 프로세스를 가리키면 남의 것이다 - 끝내지 않고 `refused`."""
    w = managed
    engine_connection()
    w.plan(exit=78)
    foreign = subprocess.Popen(["ping", "-n", "60", "127.0.0.1"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        (w.home / "userdata").mkdir(parents=True)
        (w.home / "userdata" / "server-runtime.json").write_text(json.dumps({"version": 1, "pid": foreign.pid, "port": 1, "origin": "x",
                                                                             "startedAt": "2099-01-01T00:00:00Z"}), encoding="utf-8")
        w.start()
        view = w.wait("refused")
        assert view["code"] == "home_in_use"
        assert foreign.poll() is None and len(w.starts()) == 1
    finally:
        foreign.kill()
        foreign.wait(timeout=10)


# ── 포트 ──────────────────────────────────────────────────────────────────────
def test_a_taken_port_moves_up_the_ladder_and_the_home_remembers_it(w, monkeypatch):
    w.base = ladder_base(w.api_port)
    set_managed(monkeypatch, w)
    engine_connection()
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as squatter:
        squatter.bind(("127.0.0.1", w.base))
        squatter.listen(1)
        w.start()
        view = w.wait("running")
    assert view["port"] == w.base + sup.LADDER_STEP
    assert json.loads((w.home / sup.MARKER).read_text(encoding="utf-8"))["port"] == w.base + sup.LADDER_STEP
    w.supervisor.stop(10)
    w.start()
    assert w.wait("running")["port"] == w.base + sup.LADDER_STEP         # 기억한 포트부터 - 출처가 그대로다


def test_the_ladder_never_holds_a_forbidden_port():
    for base in (3773, 13773, 8000, 5173, 8100, 5273, 43773, 43733):
        assert base not in sup.candidates(base, base)
    ladder = sup.candidates(47223, 43773, avoid=[47220])
    assert ladder[0] == 47223 and 43773 not in ladder and ladder[-1] == 47223 + 200 and len(ladder) == 21
    assert sup.candidates(47222, None, avoid=[47222])[0] == 47232            # 이 백엔드의 포트는 고르지 않는다
    assert sup.candidates(65500, None) == [65500, 65510, 65520, 65530]       # 65535 를 넘는 칸은 없다


def test_forbidden_ports_are_never_probed(w, monkeypatch):
    """금지 포트는 묶어 보지도 찔러 보지도 않는다 - 확인 함수가 소켓을 열기 전에 거절하고, 사다리에 들지 않는다."""
    opened = []
    with pytest.MonkeyPatch.context() as sockets:
        sockets.setattr(socket, "create_connection", lambda address, *a, **k: opened.append(address) or pytest.fail("probed"))
        sockets.setattr(socket, "socket", lambda *a, **k: opened.append(a) or pytest.fail("bound"))
        for port in sup.FORBIDDEN_PORTS:
            assert sup.port_free(port) is False
    assert opened == []
    asked = []
    monkeypatch.setattr(sup, "port_free", lambda port: asked.append(port) or False)
    cfg = sup.Config(node=NODE, layer=w.layer, home=w.home, port=3773, api_base="http://127.0.0.1:47222", digest="0" * 64)
    supervisor = sup.Supervisor(cfg, root=w.root, app_version="0.3.0", timings=FAST)
    with pytest.raises(sup.EngineProblem) as caught:
        supervisor._pick_port(43773)
    assert caught.value.code == "no_free_port"
    assert asked and not set(asked) & sup.FORBIDDEN_PORTS and 47222 not in asked


# ── 거절(엔진을 띄우지 않는다) ────────────────────────────────────────────────
def test_a_capability_a_person_turned_off_is_not_reopened(managed):
    w = managed
    engine_connection(on=False)
    before = tasks.get_connection(chat_engine.CONNECTION_ID)
    w.start()
    view = w.wait("refused")
    assert view["code"] == "engine_disabled" and view["hint"]
    assert w.starts() == [] and tasks.get_connection(chat_engine.CONNECTION_ID) == before
    assert not groups.capability_on(before["can"], "local", chat_engine.CAPABILITY)
    refused = chat_engine.status(probe=lambda origin: pytest.fail("a refused engine is not probed"))
    assert refused["configured"] is False and refused["problems"] == [view["message"]] and refused["managed"]["code"] == "engine_disabled"


def test_a_revoked_key_is_not_reissued(managed):
    w = managed
    engine_connection()
    connection_keys.revoke(chat_engine.CONNECTION_ID)
    w.start()
    assert w.wait("refused")["code"] == "engine_key_revoked"
    assert w.starts() == [] and connection_keys.status(chat_engine.CONNECTION_ID) is None


def test_a_home_a_newer_app_used_is_refused(managed):
    w = managed
    engine_connection()
    w.home.mkdir(parents=True)
    (w.home / sup.MARKER).write_text(json.dumps({"appVersion": "9.0.0", "engineVersion": "x", "port": w.base}), encoding="utf-8")
    w.start()
    view = w.wait("refused")
    assert view["code"] == "home_newer" and "9.0.0" in view["message"] and w.starts() == []


def test_a_home_inside_the_live_install_is_refused_before_the_disk_is_touched(w, monkeypatch, sealed_home):
    w.home = sealed_home / ".t3" / "engine"
    set_managed(monkeypatch, w)
    engine_connection()
    w.start()
    assert w.wait("refused")["code"] == "live_install_home"
    assert not (sealed_home / ".t3").exists()


@pytest.mark.skipif(os.name != "nt", reason="junctions are a Windows link")
@pytest.mark.parametrize("child", ["userdata", "new-home"])            # 있는 자식 · 아직 없는 자식(감독이 지을 홈)
def test_a_home_below_a_junction_into_the_live_install_is_refused(w, monkeypatch, sealed_home, tmp_path, child):
    """부모 폴더가 라이브 설치본으로 가는 junction 이면 홈이 아직 없어도 거절한다 - 홈이 있을 때만 링크를 풀면 감독이 그 아래에 홈을 지어 설치본 안에 쓴다(#663 R1)."""
    import _winapi

    live = sealed_home / ".t3"
    (live / "userdata").mkdir(parents=True)
    (tmp_path / "outside").mkdir()
    _winapi.CreateJunction(str(live), str(tmp_path / "outside" / "via"))
    w.home = tmp_path / "outside" / "via" / child
    set_managed(monkeypatch, w)
    engine_connection()
    w.start()
    assert w.wait("refused")["code"] == "live_install_home"
    assert not (live / "new-home").exists() and w.starts() == []


def _loopback(path) -> str:
    drive, rest = os.path.splitdrive(str(path))
    return f"\\\\localhost\\{drive[0]}$" + rest


@pytest.mark.skipif(os.name != "nt", reason="UNC paths are a Windows form")
@pytest.mark.parametrize("child", ["userdata", "new-home"])
def test_a_unc_home_into_the_live_install_is_refused(w, monkeypatch, sealed_home, child):
    """`\\\\localhost\\C$\\...\\.t3\\<child>` - `realpath` 도 UNC 를 그대로 두어 글자 · 푼 자리 어느 쪽으로도 설치본과 맞지 않았다(#663 재검토)."""
    live = sealed_home / ".t3"
    (live / "userdata").mkdir(parents=True)
    if not os.path.exists(_loopback(live)):
        pytest.skip("this PC does not reach its own drive through \\\\localhost\\<drive>$")
    w.home = Path(_loopback(live / child))
    set_managed(monkeypatch, w)
    engine_connection()
    w.start()
    assert w.wait("refused")["code"] == "live_install_home"
    assert not (live / "new-home").exists() and w.starts() == []


@pytest.mark.skipif(os.name != "nt", reason="junctions are a Windows link")
@pytest.mark.parametrize("kind", ["junction", "hardlink"])
def test_a_home_that_holds_a_link_is_refused(w, monkeypatch, sealed_home, tmp_path, kind):
    """홈 안의 `userdata` 가 설치본으로 가는 junction 이거나 그 안의 DB 가 설치본 DB 의 하드 링크면 엔진이 설치본 DB 에 쓴다 - 홈 자리만 풀어서는 못 잡는다(#663 재검토)."""
    import _winapi

    live = sealed_home / ".t3"
    (live / "userdata").mkdir(parents=True)
    (live / "userdata" / "state.sqlite").write_bytes(b"synthetic")
    home = tmp_path / "linked-home"
    if kind == "junction":
        home.mkdir()
        _winapi.CreateJunction(str(live / "userdata"), str(home / "userdata"))
    else:
        (home / "userdata").mkdir(parents=True)
        os.link(live / "userdata" / "state.sqlite", home / "userdata" / "state.sqlite")
    w.home = home
    set_managed(monkeypatch, w)
    engine_connection()
    w.start()
    view = w.wait("refused")
    assert view["code"] == "live_install_home" and "link" in view["message"]
    assert w.starts() == [] and (live / "userdata" / "state.sqlite").read_bytes() == b"synthetic"
    if kind == "hardlink":                                               # 그 칸을 이름으로 대고, 지워도 다른 이름의 파일은 남는다고 말한다
        assert str(home / "userdata" / "state.sqlite") in view["message"] and "the file under its other name stays" in view["hint"]


def test_a_home_whose_hard_links_all_stay_inside_it_still_starts(w, monkeypatch, tmp_path):
    """포크는 파일을 임시 이름으로 쓴 뒤 하드 링크로 내놓고 임시 이름을 지운다 - 그 사이에 엔진이 끝나면 이름이 둘인 파일이 홈 안에 남는다
    (`userdata/.environment-id-*` · `userdata/.v2-import-<pid>-*/snapshot.sqlite`). 두 이름이 모두 홈 안이면 엔진 자신의 것이라 띄운다 - 예전에는 매번
    거절해 엔진 자신의 정리가 돌지 못했다(감사 B/P3)."""
    home = tmp_path / "leftover-home"
    userdata = home / "userdata"
    (userdata / ".v2-import-4242-AbC123").mkdir(parents=True)
    (userdata / ".v2-import-4242-AbC123" / "snapshot.sqlite").write_bytes(b"synthetic")
    os.link(userdata / ".v2-import-4242-AbC123" / "snapshot.sqlite", userdata / "statev2.sqlite")
    (userdata / ".environment-id-Zz9").write_text("synthetic\n", encoding="utf-8")
    os.link(userdata / ".environment-id-Zz9", userdata / "environment-id")
    assert sup._home_link(home) is None
    w.home = home
    set_managed(monkeypatch, w)
    engine_connection()
    w.start()
    w.wait("running")
    # 셋째 이름이 홈 밖에 생기면 그 파일은 더 이상 엔진만의 것이 아니다
    os.link(userdata / "environment-id", tmp_path / "outside-name")
    found = sup._home_link(home)
    assert found is not None and found[1] == "hardlink" and found[0] in {userdata / ".environment-id-Zz9", userdata / "environment-id"}


def test_a_first_run_sets_up_the_connection_without_a_person(managed):
    """새 설치 - 연결 · 첫 열쇠 · embed 비밀을 사람 없이 짓는다(상주 띄우개의 `--no-repair` 와 같은 규칙)."""
    w = managed
    assert tasks.get_connection(chat_engine.CONNECTION_ID) is None
    w.start()
    w.wait("running")
    conn = tasks.get_connection(chat_engine.CONNECTION_ID)
    assert [name for name, on in conn["can"].items() if on] == [chat_engine.CAPABILITY]
    assert chat_engine.key_file_valid() and chat_engine.read_embed_secret() is not None
    assert "chat engine setup: connection, key, embed_secret" in w.log()


def test_a_first_run_that_ended_before_the_key_is_finished_by_the_next_one(managed):
    """관리자 권한으로 켠 0.7.4 는 연결만 쓰고 꺼졌다. 그 폴더를 이어받은 다음 시작이 첫 열쇠를 내고 엔진을 띄운다 - 거둔 열쇠로 읽지 않는다."""
    w = managed
    can = {name: name == chat_engine.CAPABILITY for name in groups.CAPABILITIES}
    tasks.put_connection(chat_engine.CONNECTION_ID, {"kind": "local", "service": "other", "can": can, "allow": {}}, create_only=True)
    assert not connection_keys.store_path().exists()
    w.start()
    w.wait("running")
    assert chat_engine.key_file_valid()
    assert "chat engine setup: key, embed_secret" in w.log()


# ── 환경 · 기록 ───────────────────────────────────────────────────────────────
#: Git 의 번호 붙은 실행 중 설정 - 부모의 `http.extraHeader` 가 인증 머리를 싣는다(R6-A A3). 소문자 이름도 Windows 에서는 같은 이름이다
GIT_RUNTIME_CONFIG = (("GIT_CONFIG_COUNT", "2"), ("GIT_CONFIG_KEY_0", "http.extraHeader"),
                      ("GIT_CONFIG_VALUE_0", "Authorization: Bearer synthetic-git-header"), ("git_config_key_1", "http.proxyAuthMethod"),
                      ("GIT_CONFIG_VALUE_1", "basic"))


def test_the_engine_environment_is_stripped_and_carries_only_its_own_names(managed, monkeypatch):
    w = managed
    engine_connection()
    for name, value in (("NODE_OPTIONS", "--inspect=9229"), ("ELECTRON_RUN_AS_NODE", "1"), ("T3CODE_HOME", "x"), ("NABLAENGINE_HOME", "x"), ("VITE_WS_URL", "x"),
                        ("VITE_HTTP_URL", "x"), ("OPENAI_API_KEY", "sk-test"), ("NABLA_VAULT", "x"), ("CLAUDECODE", "1"),
                        ("CLAUDE_CONFIG_DIR", "C:\\synthetic\\claude"), ("GITHUB_TOKEN", "synthetic-gh"), ("SYNTHETIC_DB_PASSWORD", "synthetic"),
                        ("SYNTHETIC_SIGNING_KEY", "synthetic"), ("ORCA_AGENT_LAUNCH_TOKEN", "synthetic-launch"),
                        ("PGPASSWORD", "synthetic"), ("SYNTHETIC_CACHE_URL", "redis://:synthetic@127.0.0.1:1/0"),
                        *GIT_RUNTIME_CONFIG, (sup.INSTANCE_ENV, "inherited-instance")):
        monkeypatch.setenv(name, value)
    w.start()
    w.wait("running")
    started = w.starts()[0]
    names = {name.upper() for name in started["env"]}
    for gone in ("NODE_OPTIONS", "ELECTRON_RUN_AS_NODE", "T3CODE_HOME", "NABLAENGINE_HOME", "VITE_WS_URL", "VITE_HTTP_URL", "OPENAI_API_KEY", "NABLA_VAULT",
                 "CLAUDECODE", "GITHUB_TOKEN", "SYNTHETIC_DB_PASSWORD", "SYNTHETIC_SIGNING_KEY", "ORCA_AGENT_LAUNCH_TOKEN",
                 "PGPASSWORD", "SYNTHETIC_CACHE_URL", *(name.upper() for name, _ in GIT_RUNTIME_CONFIG),
                 sup.MANAGED_ENV, sup.NODE_ENV, sup.HOME_ENV, "NABLA_ROOT", "NABLA_API_BASE"):
        assert gone not in names, gone
    assert "CLAUDE_CONFIG_DIR" in names                                      # 기본 계정의 폴더 - Agent Hub 와 같은 계정으로 돈다
    nabla = sorted(name for name in names if name.startswith("NABLA_"))
    assert nabla == sorted([*sup.ENGINE_NAMES, sup.FRAME_ANCESTORS_ENV, sup.INSTANCE_ENV, *sup.CONNECT_ENV_NAMES, sup.RUNTIME_BASE_PATH_ENV])
    values = started["values"]
    assert values[sup.INSTANCE_ENV] != "inherited-instance"                  # 물려받은 값이 아니라 감독이 이 시작에 지은 것이다
    assert values[sup.FRAME_ANCESTORS_ENV] == f"http://127.0.0.1:{w.api_port} http://localhost:{w.api_port}"
    assert values["PYTHON_KEYRING_BACKEND"] == sup.SEALED_KEYRING
    assert values["NABLA_CONTROL_PLANE_URL"] == f"http://127.0.0.1:{w.api_port}" and values["NABLA_CONNECTION_ID"] == "chat-engine"
    assert values["NABLA_CONNECTION_KEY_FILE"] == str(chat_engine.key_file()) and values["NABLA_EMBED_SECRET_FILE"] == str(chat_engine.embed_secret_file())
    # 엔진의 브라우저가 열지 않을 앱의 주소(D822) - 이 백엔드와 화면으로 믿는 출처 전부다
    assert values["NABLA_APP_ORIGINS"].split() == [f"http://127.0.0.1:{w.api_port}", *http_guard.ALLOWED_ORIGINS]
    assert started["path_head"] == os.environ["PATH"].split(os.pathsep)[0]   # PATH 는 물려받은 그대로 - 앞에 엔진의 node 를 두지 않는다


def strip_samples() -> list[str]:
    """두 구현에 돌릴 이름 - 감독의 앞 · 뒤 꼴과 이름 하나하나(대소문자 둘), `clean_env()` 가 걷는 부모 세션 · Orca 창의 이름, 걷지 않아야 하는 사람의 설정."""
    from backend.executor.adapters import cli_common

    names = [f"{prefix}SAMPLE" for prefix in sup.STRIPPED_PREFIXES] + [f"SAMPLE{suffix}" for suffix in sup.STRIPPED_SUFFIXES] + sorted(sup.STRIPPED_NAMES)
    names += sorted(cli_common._PARENT_SESSION_ENV | cli_common._PARENT_PANE_ENV | cli_common._PARENT_DIR_ENV | {"ANTHROPIC_AUTH_TOKEN", "OPENAI_API_KEY"})
    names += ["CLAUDE_CODE_MESSAGING_TOKEN", "ORCA_AGENT_LAUNCH_TOKEN", "GITHUB_TOKEN", "SYNTHETIC_DB_PASSWORD"]
    # 밑줄 없는 꼴 · 도구마다의 이름(감사 B/P3) - 꼴이 없던 때 엔진과 그 claude 에 갔다
    names += ["PGPASSWORD", "MYSQL_PWD", "GITHUB_PAT", "AZURE_DEVOPS_EXT_PAT", "npm_config__authToken", "NPM_CONFIG__AUTH", "NGROK_AUTHTOKEN",
              "DATABASE_URL", "BW_SESSION", "OP_SESSION_synthetic", "SSH_AUTH_SOCK"]
    # 재검토가 더한 꼴 - 사용자 정보에 열쇠를 싣는 DSN, 연결 문자열, gpg-agent 소켓, 레지스트리 자격, `git -c` 의 bearer 머리
    names += ["SENTRY_DSN", "AZURE_STORAGE_CONNECTION_STRING", "GPG_AGENT_INFO", "DOCKER_AUTH_CONFIG", "GIT_CONFIG_PARAMETERS"]
    names += [name.lower() for name in names]
    return names + ["PATH", "Path", "SystemRoot", "USERPROFILE", "TEMP", "HTTPS_PROXY", "CODEX_HOME", "PYTHON_KEYRING_BACKEND", "SSH_KEY_PATH",
                    "KEYBOARD_LAYOUT", "TOKENIZERS_PARALLELISM", "GIT_EDITOR", "CLASSPATH", "SESSIONNAME", "OPENSSL_CONF", "SSH_ASKPASS",
                    *sorted(sup.STRIPPED_KEPT), *[n.lower() for n in sorted(sup.STRIPPED_KEPT)]]


def strip_url_samples() -> list[tuple[str, str]]:
    """값으로 가르는 꼴 - `_URL` · `_URI` 이름의 주소가 사용자 정보(`user:pass@`)를 실었는가. 같은 값이라도 다른 이름(프록시 등)은 걷지 않는다."""
    return [("REDIS_URL", "redis://:synthetic@127.0.0.1:6379/0"), ("SYNTHETIC_DB_URL", "postgresql://synthetic:synthetic@127.0.0.1/db"),
            ("mongo_uri", "mongodb+srv://synthetic:synthetic@example.invalid"), ("GIT_REMOTE_URL", "https://synthetic-token@example.invalid/x.git"),
            ("SYNTHETIC_URL", " ftp://synthetic:synthetic@example.invalid"), ("SYNTHETIC_URL", "https://example.invalid/path@x"),
            ("SYNTHETIC_URL", "https://example.invalid/?q=a@b"), ("SYNTHETIC_URL", "http://127.0.0.1:8000"), ("SYNTHETIC_URL", ""),
            ("SYNTHETIC_URL", "mailto:someone@example.invalid"), ("HTTPS_PROXY", "http://synthetic:synthetic@127.0.0.1:1"),
            ("SYNTHETIC_URLS", "https://synthetic:synthetic@example.invalid"),
            # 감싼 따옴표(Windows 의 `set NAME="..."` 실수)는 벗기고 잰다 - 따옴표 안의 평범한 주소는 그대로 둔다(재검토)
            ("SYNTHETIC_DB_URL", '"postgres://synthetic:synthetic@127.0.0.1/db"'), ("SYNTHETIC_CACHE_URI", "' redis://:synthetic@127.0.0.1:1/0 '"),
            ("SYNTHETIC_URL", '"http://127.0.0.1:8000"'),
            # 프록시는 사용자 정보를 실었어도 둔다 - 엔진이 바깥에 닿는 길이다(D659 2 「환경」이 이 한계를 적는다)
            ("HTTP_PROXY", "http://synthetic:synthetic@127.0.0.1:1"), ("ALL_PROXY", '"socks5://synthetic:synthetic@127.0.0.1:1"')]


def test_the_strip_rule_is_the_launchers():
    """감독과 띄우개 둘(`scripts/windows/engine-guard.ps1` 의 `Test-Stripped` - 상주판 · 개발판이 dot-source 한다)은 같은 이름을 걷는다(WS14 설계 §6.6).
    같은 이름들에 두 구현을 돌려 맞댄다 - 띄우개는 `clean_env()` 없이 이 규칙 하나로 걷으므로, `clean_env()` 가 걷는 부모 세션 · Orca 창의 자격 · 표지(#663
    R1 - `CLAUDE_CODE_MESSAGING_TOKEN` · `ANTHROPIC_AUTH_TOKEN` · `ORCA_AGENT_LAUNCH_TOKEN` 이 엔진에 갔다)도 이 규칙이 다 걷어야 한다."""
    from backend.executor.adapters import cli_common

    shell = shutil.which("powershell") or shutil.which("pwsh")
    if not shell:
        if os.name == "nt":
            pytest.fail("PowerShell is missing on Windows")
        pytest.skip("PowerShell is not available")
    for name in cli_common._PARENT_SESSION_ENV | cli_common._PARENT_PANE_ENV | {"ANTHROPIC_AUTH_TOKEN", "SAMPLE_API_KEY"}:
        assert sup.stripped(name), name
    for name in ("PGPASSWORD", "MYSQL_PWD", "GITHUB_PAT", "npm_config__authToken", "DATABASE_URL", "BW_SESSION", "OP_SESSION_synthetic", "SSH_AUTH_SOCK",
                 "SENTRY_DSN", "AZURE_STORAGE_CONNECTION_STRING", "GPG_AGENT_INFO", "DOCKER_AUTH_CONFIG", "GIT_CONFIG_PARAMETERS"):
        assert sup.stripped(name), name                                    # 감사 B/P3 - 꼴이 놓치던 자격 이름
    assert sup.stripped("REDIS_URL", "redis://:synthetic@127.0.0.1:6379/0") and not sup.stripped("REDIS_URL", "redis://127.0.0.1:6379/0")
    assert not sup.stripped("PATH") and {"NODE_OPTIONS", "ELECTRON_RUN_AS_NODE"} <= sup.STRIPPED_NAMES
    assert not sup.stripped("CLAUDE_CODE_GIT_BASH_PATH")                   # Git Bash 를 찾는 사람의 설정 - 자격이 아니다
    assert not sup.stripped("CLAUDE_CONFIG_DIR")                           # 기본 계정의 폴더 - 빼면 Chat 만 `~/.claude` 의 다른 계정으로 돈다
    harness = r"""
param([string]$GuardPath, [string]$NamesPath)
. $GuardPath
$pairs = Get-Content -LiteralPath $NamesPath -Raw -Encoding UTF8 | ConvertFrom-Json
ConvertTo-Json -Compress -InputObject @($pairs | ForEach-Object { [bool](Test-Stripped ([string]$_[0]) ([string]$_[1])) })
"""
    import tempfile

    for name, value in GIT_RUNTIME_CONFIG:                                # R6-A A3 - 번호 붙은 Git 설정은 값과 상관없이 한 가족으로 걷는다
        assert sup.stripped(name, value), name
    pairs = [(name, "") for name in strip_samples()] + strip_url_samples() + list(GIT_RUNTIME_CONFIG)
    with tempfile.TemporaryDirectory() as folder:
        (Path(folder) / "harness.ps1").write_text(harness, encoding="utf-8-sig")
        (Path(folder) / "names.json").write_text(json.dumps(pairs), encoding="utf-8")
        done = subprocess.run([shell, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(Path(folder) / "harness.ps1"), "-GuardPath",
                               str(REPO_ROOT / "scripts" / "windows" / "engine-guard.ps1"), "-NamesPath", str(Path(folder) / "names.json")],
                              capture_output=True, timeout=120)
    assert done.returncode == 0, done.stderr.decode("utf-8", "replace")[-1500:]
    powershell = json.loads(done.stdout.decode("utf-8-sig").strip().splitlines()[-1])
    assert list(zip(pairs, powershell)) == [(pair, sup.stripped(*pair)) for pair in pairs]
    # 값으로 가르는 꼴의 기대값 - 두 구현이 같아도 둘 다 틀릴 수 있다
    assert [sup.stripped(*pair) for pair in strip_url_samples()] == [True, True, True, True, True, False, False, False, False, False, False, False,
                                                                    True, True, False, False, False]
    for script in ("serve-engine.ps1", "serve-engine-dev.ps1"):              # 두 띄우개가 그 한 벌을 쓴다 - 자기 규칙을 따로 들지 않는다
        text = (REPO_ROOT / "scripts" / "windows" / script).read_text(encoding="utf-8-sig")
        assert '. "$PSScriptRoot\\engine-guard.ps1"' in text and "function Test-Stripped" not in text, script


PAIRING = ["Nabla chat engine is ready.", "Connection string: http://127.0.0.1:47221", "Token: synthetic123456ghiJKL789",
           "Pairing URL: http://127.0.0.1:47221/pair#token=synthetic123456ghiJKL789",
           "App link: nabla-engine://pair?url=http%3A%2F%2F127.0.0.1%3A47221%2Fpair%23token%3Dsynthetic123456ghiJKL789", "",
           "█▀▀▀█ ▄▄ █", "  ▀▄▄▀  ",
           "later line mentions synthetic123456ghiJKL789 again", "GET /?token=zzz999yyy&x=1 and /x#token=qqq111",
           "timestamp=1 level=INFO message=listening"]


# 꾸민 줄(R6-A A4) - ANSI 색 · 시각 · 수준 · 띄우개의 맥락이 이름표 앞에 붙은 줄. 가운데의 짧은 값(`ok`)은 그 줄에서만 가리고 기억하지 않는다
DECORATED = ["\x1b[2m2026-11-20T10:00:00Z\x1b[0m \x1b[32mINFO\x1b[0m Token: synthetic0decorated0token1",
             "later \x1b[1msynthetic0decorated0token1\x1b[0m mention",
             "nabla engine setup failed: Token: synthetic0setup0token02",
             "[stderr] Pairing URL: http://127.0.0.1:1/pair#token=synthetic0decorated0token1",
             "\x1b[31m█▀▀█\x1b[0m",
             "refresh token: ok", "status ok and synthetic0setup0token02 fine", "mytoken: synthetic-not-a-label"]


# 이름표가 둘인 줄(R7-A F5) - 앞에 짧은 진단 이름표, 뒤에 짝짓기 알림. 그 앞과 뒤에 이름표 없는 같은 값이 온다
TWO_LABELS = ["early echo synthetic0second0label0tok here",
              "\x1b[33mWARN\x1b[0m refresh token: ok, then Token: synthetic0second0label0tok",
              "later synthetic0second0label0tok echo"]


def test_every_token_label_on_a_line_is_learned():
    """R7-A F5 - 앞 판은 줄의 첫 `token:` 이름표만 보았다. 앞의 짧은 값(`ok,`)은 기억하지 않고, 뒤의 짝짓기 값은 기억해 뒤의 줄에서 가린다."""
    redactor = sup.Redactor()
    assert [redactor.line(line) for line in TWO_LABELS] == [TWO_LABELS[0], "WARN refresh token: <hidden>", "later <hidden> echo"]
    assert redactor.line("status ok, fine") == "status ok, fine"                 # 짧은 값의 규칙은 이름표마다 선다


def test_decorated_announcements_are_hidden_and_remembered():
    redactor = sup.Redactor()
    assert [redactor.line(line) for line in DECORATED] == [
        "2026-11-20T10:00:00Z INFO Token: <hidden>", "later <hidden> mention", "nabla engine setup failed: Token: <hidden>",
        "[stderr] Pairing URL: <hidden>", None, "refresh token: <hidden>", "status ok and <hidden> fine", "mytoken: synthetic-not-a-label"]


def test_the_pairing_token_its_address_and_the_qr_code_are_hidden():
    redactor = sup.Redactor()
    shown = [redactor.line(line) for line in PAIRING]
    kept = [line for line in shown if line is not None]
    text = "\n".join(kept)
    assert "synthetic123456ghiJKL789" not in text and "zzz999yyy" not in text and "qqq111" not in text
    assert shown[6] is None and shown[7] is None                         # QR 줄은 버린다
    assert shown[2] == "Token: <hidden>" and shown[3] == "Pairing URL: <hidden>" and shown[4] == "App link: <hidden>"
    assert shown[8] == "later line mentions <hidden> again"
    assert shown[10] == "timestamp=1 level=INFO message=listening" and shown[5] == ""


@pytest.mark.parametrize("prepass", [False, True])
def test_the_python_and_powershell_redaction_agree(prepass):
    """같은 시험 문장을 두 구현에 돌린다 - 띄우개 둘이 dot-source 하는 `engine-guard.ps1` 의 `Hide-Credential` 을 같은 줄에 돌리고 가리개의 결과와 맞댄다.
    `prepass` 는 띄우개의 시작 묶음(`Find-Credential` 로 모든 줄을 먼저 알아본 뒤 쓴다)이다 - 그때는 이름표 줄보다 먼저 온 같은 값도 가린다(R7-A F5)."""
    shell = shutil.which("powershell") or shutil.which("pwsh")
    if not shell:
        if os.name == "nt":
            pytest.fail("PowerShell is missing on Windows")
        pytest.skip("PowerShell is not available")
    harness = r"""
param([string]$GuardPath, [string]$CasesPath, [string]$Prepass)
. $GuardPath
$lines = Get-Content -LiteralPath $CasesPath -Raw -Encoding UTF8 | ConvertFrom-Json
if ($Prepass -eq 'yes') { Find-Credential ([string[]]$lines) }
$out = @()
foreach ($line in $lines) { $shown = Hide-Credential ([string]$line); if ($null -eq $shown) { $out += ,@($false, '') } else { $out += ,@($true, [string]$shown) } }
[Console]::OutputEncoding = [Text.Encoding]::UTF8
ConvertTo-Json -Compress -Depth 4 -InputObject @($out)
"""
    import tempfile

    with tempfile.TemporaryDirectory() as folder:
        (Path(folder) / "harness.ps1").write_text(harness, encoding="utf-8-sig")
        cases = PAIRING + DECORATED + TWO_LABELS
        (Path(folder) / "cases.json").write_text(json.dumps(cases), encoding="utf-8")
        done = subprocess.run([shell, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(Path(folder) / "harness.ps1"),
                               "-GuardPath", str(REPO_ROOT / "scripts" / "windows" / "engine-guard.ps1"), "-CasesPath",
                               str(Path(folder) / "cases.json"), "-Prepass", "yes" if prepass else "no"], capture_output=True, timeout=120)
    assert done.returncode == 0, done.stderr.decode("utf-8", "replace")[-1500:]
    rows = json.loads(done.stdout.decode("utf-8-sig").strip().splitlines()[-1])
    powershell = [shown if kept else None for kept, shown in rows]
    redactor = sup.Redactor()
    if prepass:
        for line in cases:
            redactor.line(line)
    assert powershell == [redactor.line(line) for line in cases]
    tail = powershell[-len(TWO_LABELS):]                  # 두 구현이 같아도 둘 다 틀릴 수 있다 - 이름표가 둘인 줄의 기대값
    assert tail == [TWO_LABELS[0].replace("synthetic0second0label0tok", "<hidden>") if prepass else TWO_LABELS[0],
                    "WARN refresh token: <hidden>", "later <hidden> echo"]
    for script in ("serve-engine.ps1", "serve-engine-dev.ps1", "engine-log-filter.ps1"):  # 띄우개 둘과 개발판의 거르개가 그 한 벌을 쓴다
        text = (REPO_ROOT / "scripts" / "windows" / script).read_text(encoding="utf-8-sig")
        assert "engine-guard.ps1" in text and "function Hide-Credential" not in text, script


def test_the_engine_log_hides_the_pairing_block_from_both_streams(managed):
    w = managed
    engine_connection()
    w.start()
    w.wait("running", also=lambda: "expires in 5 minutes" in w.log())
    token = (w.home / "fake-token.txt").read_text(encoding="utf-8")
    log = w.log()
    assert token not in log and "Token: <hidden>" in log and "Pairing URL: <hidden>" in log and "App link: <hidden>" in log
    assert "[stderr] later: the startup pairing token <hidden> expires in 5 minutes" in log
    assert "█" not in log and "▀" not in log and "▄" not in log


def test_the_engine_log_rolls_over_at_its_cap(managed, monkeypatch):
    w = managed
    engine_connection()
    monkeypatch.setattr(sup, "LOG_CAP", 4096)
    logs = w.root / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    (logs / sup.LOG_NAME).write_text("old line\n" * 1000, encoding="utf-8")
    w.start()
    w.wait("running")
    assert (logs / sup.HISTORY_NAME).read_text(encoding="utf-8").startswith("old line")
    assert "old line" not in w.log() and "engine start" in w.log()


# ── 멈춤 ──────────────────────────────────────────────────────────────────────
@pytest.mark.skipif(os.name == "nt", reason="POSIX process group")
def test_drop_reaps_descendant_holding_pipes_after_leader_exit(tmp_path):
    import select

    cfg = sup.Config(node=None, layer=tmp_path, home=tmp_path, port=0, api_base="", digest="")
    supervisor = sup.Supervisor(cfg, root=tmp_path, app_version="test", timings=sup.Timings(exit_wait=1))
    read_fd, write_fd = os.pipe()
    # 추가 파이프의 EOF 는 로그를 닫기만 하고 자손을 남기는 경우를 잡는다.
    proc = subprocess.Popen(
        [sys.executable, "-c", f"import os,time\nif os.fork(): os._exit(0)\nos.write({write_fd}, b'x')\ntime.sleep(20)"],
        start_new_session=True, pass_fds=(write_fd,), env={}, stdin=subprocess.PIPE,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    os.close(write_fd)
    engine = supervisor._engine = sup._Engine(proc, None, 0, "test")
    try:
        assert proc.wait(timeout=5) == 0
        assert os.read(read_fd, 1) == b"x"
        for stream in (proc.stdout, proc.stderr):
            reader = threading.Thread(target=supervisor._drain, args=(stream, "", engine.stop_reading), daemon=True)
            engine.readers.append(reader)
            reader.start()
        dropping = threading.Thread(target=supervisor._drop_engine, daemon=True)
        dropping.start()
        dropping.join(2)
        assert not dropping.is_alive()
        assert select.select([read_fd], [], [], 1)[0] and os.read(read_fd, 1) == b""
        assert all(not reader.is_alive() for reader in engine.readers)
        assert proc.stdout.closed and proc.stderr.closed and proc.stdin.closed
    finally:
        os.close(read_fd)
        if any(reader.is_alive() for reader in engine.readers):
            engine.terminate()
        supervisor._log.close()


def test_stop_ends_the_engine_tree_within_its_limit_and_removes_the_state_file(managed):
    w = managed
    engine_connection()
    w.start()
    w.wait("running")
    pid = w.starts()[0]["pid"]
    began = time.monotonic()
    w.supervisor.stop()
    assert time.monotonic() - began < FAST.stop
    assert not pid_alive(pid) and not (w.root / sup.STATE_FILE).exists()
    assert w.supervisor.view()["state"] == "stopped"


def test_stop_closes_the_lifeline_and_the_engine_shuts_down_on_its_own(managed):
    """창 닫기 · 업데이트(S6) - 감독은 먼저 엔진의 stdin(수명 신호)을 닫고 엔진이 스스로 정리하고 끝나기를 기다린다. 트리째 끝내기는 그 뒤의 겹 막이다."""
    w = managed
    engine_connection()
    w.start(graceful=5.0)
    w.wait("running")
    pid = w.starts()[0]["pid"]
    began = time.monotonic()
    w.supervisor.stop()
    assert time.monotonic() - began < 5.0                               # 상한까지 기다리지 않았다 - 엔진이 먼저 끝났다
    assert w.exits() == [{"pid": pid, "how": "stdin"}] and not pid_alive(pid)
    assert w.supervisor.view()["state"] == "stopped" and not (w.root / sup.STATE_FILE).exists()


def test_an_engine_that_ignores_the_lifeline_is_ended_after_the_grace(managed):
    """수명 신호를 듣지 않는 엔진은 기다림(시험은 1초) 뒤에 트리째 끝낸다 - 멈춤은 여전히 상한(8초) 안에 돌아온다."""
    w = managed
    engine_connection()
    w.plan(version=ENGINE_VERSION, ignore_stdin=True)
    w.start(graceful=1.0)
    w.wait("running")
    pid = w.starts()[0]["pid"]
    began = time.monotonic()
    w.supervisor.stop()
    took = time.monotonic() - began
    assert 0.9 <= took < FAST.stop
    assert w.exits() == [] and not pid_alive(pid)


def test_a_closed_lifeline_ends_the_engine_and_a_running_supervisor_starts_it_again(managed):
    """감독이 멈추지 않았는데 수명 신호가 닫히면(파이프가 끊긴 판) 엔진은 스스로 끝나고, 감독은 예상하지 못한 종료로 보고 다시 띄운다."""
    w = managed
    engine_connection()
    w.start()
    w.wait("running")
    pid = w.starts()[0]["pid"]
    w.supervisor._engine.proc.stdin.close()
    w.wait("running", also=lambda: len(w.starts()) >= 2)
    assert w.exits() == [{"pid": pid, "how": "stdin"}] and not pid_alive(pid)


def test_the_lifespan_starts_and_stops_the_engine(managed):
    """백엔드의 lifespan 이 감독을 띄우고(배경 - 기동은 엔진을 기다리지 않는다) 종료가 엔진을 끝낸다."""
    from starlette.testclient import TestClient

    from backend.main import create_app

    w = managed
    engine_connection()
    with TestClient(create_app(), base_url="http://127.0.0.1:8100") as client:
        assert client.get("/health").status_code == 200
        w.supervisor = sup.current()
        assert w.supervisor is not None
        w.wait("running")
        pid = w.starts()[0]["pid"]
    assert sup.current() is None and not pid_alive(pid)
    w.supervisor = None


async def test_the_lifespan_stops_the_engine_alongside_the_run_drain(monkeypatch):
    """종료에서 엔진의 멈춤(8초 상한)과 run · 터미널 정리(10초 상한)는 겹쳐 돈다. 잇달아 돌면 uvicorn 의 정상 종료(5초) · 감사 비우기(2초)까지 더해
    셸의 정상 종료 상한(20초, `desktop/src/backend.js` 의 STOP_GRACE_MS)을 넘을 수 있고, 그때 셸이 백엔드를 끝내 run.json · 알림 · 감사가 덜 닫힌다."""
    import asyncio

    from backend import main
    from backend.main import create_app

    seen: list[str] = []

    def stop_engine(timeout=None):
        seen.append("engine stop begins")
        time.sleep(0.8)
        seen.append("engine stopped")

    async def drain(manager):
        seen.append("run drain begins")
        await asyncio.sleep(0.8)
        seen.append("runs drained")

    monkeypatch.setattr(sup, "start", lambda *a, **k: None)
    monkeypatch.setattr(sup, "stop", stop_engine)
    monkeypatch.setattr(main, "_shutdown_runs_and_terminals", drain)
    app = create_app()
    async with app.router.lifespan_context(app):
        pass
    assert sorted(seen) == sorted(["engine stop begins", "engine stopped", "run drain begins", "runs drained"])
    assert seen.index("run drain begins") < seen.index("engine stopped"), seen
    assert seen.index("engine stop begins") < seen.index("runs drained"), seen


# ── 다시 열기(`POST /api/engine/setup`) ────────────────────────────────────────
# 데스크톱 앱에는 `nabla` CLI 가 PATH 에 없다 - Chat 탭의 `Turn the chat engine back on`(`{repair: true}`)과 `failed` · 그 밖의 `refused` 칸의 Retry(`{repair: false}`)가
# 이 라우트를 부른다. 클라이언트는 진짜 앱(`create_app()`)의 미들웨어 · 허용표 · 처리기를 지나고 lifespan 은 돌리지 않는다(감독은 시험이 띄운다).
TOKEN = {"Authorization": "Bearer " + TEST_API_TOKEN}


def app_client(api_port: int, peer: str = "127.0.0.1"):
    """TCP 상대가 `peer` 이고 서버의 자리가 이 백엔드의 루프백 포트인 요청을 보내는 클라이언트."""
    from starlette.testclient import TestClient

    from backend.main import create_app

    return TestClient(create_app(), base_url=f"http://127.0.0.1:{api_port}", client=(peer, 50000))


def browser_session(client) -> dict:
    """브라우저 세션 자격 - 진짜 로그인(`AuthStore.login`)으로 만든 쿠키만 싣는다. 토큰 머리는 없다."""
    store = client.app.state.api_auth
    status, raw = store.login(TEST_API_TOKEN, "pytest human")
    assert status == 200 and raw
    return {"Cookie": f"{store.cookie_name}={raw}"}


def audit_rows(root: Path, kind: str) -> list[dict]:
    audit.flush()
    rows: list[dict] = []
    for path in sorted((root / "audit").glob("*.jsonl")):
        rows += [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    return [row for row in rows if row.get("kind") == kind]


def engine_routes_on() -> bool:
    return groups.capability_on(tasks.get_connection(chat_engine.CONNECTION_ID)["can"], "local", chat_engine.CAPABILITY)


def switched_off() -> None:
    """한 번 준비된 엔진 연결(연결 · 열쇠 파일 · embed 비밀)을 사람이 Settings › Connection keys 에서 끈 판."""
    chat_engine.setup()
    conn = tasks.get_connection(chat_engine.CONNECTION_ID)
    tasks.put_connection(chat_engine.CONNECTION_ID, {**conn, "can": {**conn["can"], chat_engine.CAPABILITY: False}})


def test_turning_the_engine_back_on_reopens_the_switched_off_connection_and_starts_it(managed):
    """`refused`(`engine_disabled`)의 단추 - `nabla engine setup` 과 같은 `setup(repair=True)` 가 사람이 끈 능력을 다시 켜고(감사 줄은 `REENABLED`, 누른 사람의 세션)
    감독에게 다시 시도를 청해 엔진이 뜬다. 라우트도 감사 줄 하나를 남긴다(무엇을 청했고 무엇이 바뀌었나)."""
    w = managed
    switched_off()
    w.start()
    assert w.wait("refused")["code"] == "engine_disabled"
    client = app_client(w.api_port)
    reply = client.post("/api/engine/setup", headers=browser_session(client), json={"repair": True})
    assert reply.status_code == 200, reply.text
    assert reply.json() == {"ok": True, "repaired": True, "changed": ["capability"], "restarted": True}
    w.wait("running")
    assert engine_routes_on() and len(w.starts()) == 1
    reenabled = [row for row in audit_rows(w.root, "connection_saved") if row["summary"] == chat_engine.REENABLED]
    assert len(reenabled) == 1 and reenabled[0]["actor"]["type"] == "session"
    asked = audit_rows(w.root, chat_engine_api.SETUP_AUDIT)
    assert len(asked) == 1 and asked[0]["actor"]["type"] == "session" and asked[0]["connection"] == chat_engine.CONNECTION_ID
    assert json.loads(asked[0]["detail"]) == {"repair": True, "changed": ["capability"], "restarted": True}


def test_turning_the_engine_back_on_issues_a_key_after_a_revoke(managed):
    """거둔 열쇠(`engine_key_revoked`)도 같은 단추가 새로 낸다 - 본문이 없으면 다시 열기가 기본이다(`nabla engine setup` 과 같다)."""
    w = managed
    chat_engine.setup()
    connection_keys.revoke(chat_engine.CONNECTION_ID)
    w.start()
    assert w.wait("refused")["code"] == "engine_key_revoked"
    client = app_client(w.api_port)
    reply = client.post("/api/engine/setup", headers=browser_session(client))
    assert reply.status_code == 200, reply.text
    assert reply.json() == {"ok": True, "repaired": True, "changed": ["key"], "restarted": True}
    w.wait("running")
    assert connection_keys.status(chat_engine.CONNECTION_ID) is not None and chat_engine.key_file_valid()


def test_retry_asks_the_supervisor_again_and_never_reopens_what_a_person_turned_off(managed):
    """`failed` 의 Retry(`{repair: false}`)는 아무것도 다시 열지 않고 감독에게 다시 시도만 청한다 - 그새 사람이 끈 능력은 꺼진 채이고 감독은 엔진을 띄우지 않고
    `refused` 로 선다(그때 Chat 탭은 다시 여는 단추를 보인다). 고쳐진 엔진은 다시 여는 단추로 뜬다."""
    w = managed
    engine_connection()
    w.plan(exit=1)
    w.start()
    assert w.wait("failed")["code"] == "not_ready" and len(w.starts()) == 3
    conn = tasks.get_connection(chat_engine.CONNECTION_ID)
    tasks.put_connection(chat_engine.CONNECTION_ID, {**conn, "can": {**conn["can"], chat_engine.CAPABILITY: False}})
    w.plan(version=ENGINE_VERSION)
    client = app_client(w.api_port)
    human = browser_session(client)
    reply = client.post("/api/engine/setup", headers=human, json={"repair": False})
    assert reply.status_code == 200, reply.text
    assert reply.json() == {"ok": True, "repaired": False, "changed": [], "restarted": True}
    assert w.wait("refused")["code"] == "engine_disabled"
    assert not engine_routes_on() and len(w.starts()) == 3                 # 넓히지 않았고 엔진도 띄우지 않았다
    assert not [row for row in audit_rows(w.root, "connection_saved") if row["summary"] == chat_engine.REENABLED]
    reopened = client.post("/api/engine/setup", headers=human, json={"repair": True})
    assert reopened.status_code == 200 and reopened.json()["restarted"] is True
    w.wait("running")
    assert engine_routes_on() and len(w.starts()) == 4


def test_retry_starts_a_failed_engine_again(managed):
    w = managed
    engine_connection()
    w.plan(exit=1)
    w.start()
    w.wait("failed")
    w.plan(version=ENGINE_VERSION)
    client = app_client(w.api_port)
    reply = client.post("/api/engine/setup", headers=browser_session(client), json={"repair": False})
    assert reply.json() == {"ok": True, "repaired": False, "changed": [], "restarted": True}
    assert chat_engine.status(probe=lambda origin: (False, None))["managed"]["state"] in ("starting", "running")
    w.wait("running")


@pytest.mark.parametrize("mode", ["none", "auto", "all"])
def test_only_a_browser_session_reopens_the_engine_in_every_approval_mode(managed, mode):
    """끄기 · 거두기는 사람의 멈춤 스위치다(D655 2) - 다시 열기는 승인 정책과 상관없이 브라우저 세션만이다. 이 PC 에서 토큰 파일을 읽을 수 있는 에이전트가 풀지 못한다.
    거절된 청은 아무것도 바꾸지 않는다. 셸은 관리 모드를 켰고 감독은 아직 없는 판이다(다시 시도할 것이 없다)."""
    w = managed
    switched_off()
    before = tasks.get_connection(chat_engine.CONNECTION_ID)
    atomic_io.write_json(approval_policy.path(), {**approval_policy.DEFAULT, "mode": mode})
    client = app_client(w.api_port)
    for body in ({"repair": True}, {"repair": False}):
        refused = client.post("/api/engine/setup", headers=TOKEN, json=body)
        assert refused.status_code == 403 and refused.json() == {"detail": chat_engine_api.SETUP_SESSION_ONLY, "needs": "session"}, refused.text
    assert tasks.get_connection(chat_engine.CONNECTION_ID) == before
    reply = client.post("/api/engine/setup", headers=browser_session(client), json={"repair": True})
    assert reply.status_code == 200 and reply.json() == {"ok": True, "repaired": True, "changed": ["capability"], "restarted": False}, reply.text
    assert engine_routes_on()


def test_the_engines_own_key_and_requests_from_elsewhere_never_reach_the_route(managed):
    """엔진의 연결 열쇠는 주인 라우트에 닿지 못하고(미들웨어), 다른 기기 · LAN 리스너 · 프록시를 거친 요청은 세션이 있어도 이 PC 의 요청이 아니다.
    연결만 있고 열쇠 파일 · embed 비밀이 없는 판이라 다시 열기가 한 번이라도 돌았다면 그 둘이 생겼다."""
    w = managed
    key = engine_connection()
    client = app_client(w.api_port)
    human = browser_session(client)
    by_key = client.post("/api/engine/setup", headers={connection_keys.HEADER: key}, json={"repair": True})
    assert by_key.status_code == 403 and by_key.json() == {"detail": connection_keys.NOT_AN_ENDPOINT}
    # LAN 리스너의 표식은 미들웨어가 닫는다(D473) - 처리기에 오지 않는다
    lan = client.post("/api/engine/setup", headers={**human, "X-Nabla-Ingress": "lan"}, json={"repair": True})
    assert lan.status_code == 403 and "error" not in lan.json(), lan.text
    # 프록시 · 터널의 흔적과 다른 기기의 TCP 상대는 처리기가 닫는다(`_on_this_computer`)
    remote = app_client(w.api_port, peer="10.0.0.5")
    attempts = [client.post("/api/engine/setup", headers={**human, **extra}, json={"repair": True})
                for extra in ({"X-Forwarded-For": "100.101.102.103"}, {"Forwarded": "for=203.0.113.9"}, {"Via": "1.1 proxy"})]
    attempts.append(remote.post("/api/engine/setup", headers=browser_session(remote), json={"repair": True}))
    for refused in attempts:
        assert refused.status_code == 403 and refused.json()["error"]["code"] == "loopback_only", refused.text
    assert not chat_engine.key_file().exists() and chat_engine.read_embed_secret() is None
    assert audit_rows(w.root, chat_engine_api.SETUP_AUDIT) == []


@pytest.mark.parametrize("body", [{"repair": "yes"}, {"repair": None}, {"repair": True, "rotate": True}, ["repair"], "repair", 1])
def test_a_body_that_is_not_a_repair_switch_is_refused_without_touching_anything(managed, body):
    w = managed
    switched_off()
    before = tasks.get_connection(chat_engine.CONNECTION_ID)
    client = app_client(w.api_port)
    refused = client.post("/api/engine/setup", headers=browser_session(client), json=body)
    assert refused.status_code == 400 and refused.json()["error"]["code"] == "invalid_request", refused.text
    assert tasks.get_connection(chat_engine.CONNECTION_ID) == before


def test_a_revoked_connection_is_not_reopened_and_the_supervisor_is_not_asked(managed):
    """철회한 연결은 같은 id 로 되살리지 않는다(`setup` 의 409) - 라우트는 그 거절을 계약 4절의 꼴로 돌려주고 감독에게 다시 시도를 청하지 않는다."""
    w = managed
    engine_connection()
    tasks.revoke_connection(chat_engine.CONNECTION_ID)
    w.start()
    assert w.wait("refused")["code"] == "conflict"
    client = app_client(w.api_port)
    refused = client.post("/api/engine/setup", headers=browser_session(client), json={"repair": True})
    assert refused.status_code == 409 and refused.json()["error"]["code"] == "conflict", refused.text
    time.sleep(0.3)
    assert w.supervisor.view()["state"] == "refused" and w.starts() == []


def test_outside_the_desktop_app_the_route_refuses_and_changes_nothing(w):
    """관리 모드가 아닌 판(개발 · 상주)은 엔진을 스스로 띄우지 않는다 - 라우트는 409 `not_managed` 로 거절하고 아무것도 바꾸지 않는다. 거기서 다시 여는 길은
    `nabla engine setup` 이다(계약 5절 - 관리 모드의 길이다)."""
    switched_off()
    before = tasks.get_connection(chat_engine.CONNECTION_ID)
    assert sup.view() is None
    client = app_client(w.api_port)
    human = browser_session(client)
    for body in ({"repair": True}, {"repair": False}, None):
        refused = client.post("/api/engine/setup", headers=human, json=body)
        assert refused.status_code == 409 and refused.json()["error"]["code"] == "not_managed", refused.text
        assert "nabla engine setup" in refused.json()["error"]["hint"]
    assert tasks.get_connection(chat_engine.CONNECTION_ID) == before and not engine_routes_on()
    assert audit_rows(w.root, chat_engine_api.SETUP_AUDIT) == []


# ── Nabla Connect D684 Capability Gate & Ready Hook (v2 P1-2, P1-3) ──────────


def test_v2_p1_2_supervisor_closes_lan_gate_on_unpatched_layer_and_fires_ready_callback(managed, monkeypatch):
    """Persisted direct_mode='private' MUST NOT pass --lan if the current Engine layer lacks D684 capability."""
    from backend.connect_store import ConnectStore

    monkeypatch.setenv("NABLA_CONNECT_KEYRING", "off")
    w = managed
    engine_connection()
    store = ConnectStore(w.root / "config" / "connect")
    try:
        store.update_settings({"direct_mode": "private"})
    finally:
        store.close()

    # Standard test layer lacks connectProtocolVersion and D684 runtime markers -> supports_connect is False
    layer = sup.read_layer(w.layer, digest=sha256_of(w.layer / sup.MANIFEST), node=NODE)
    assert layer.supports_connect is False

    seen_ready: list[int] = []
    cb = lambda: seen_ready.append(1)  # noqa: E731
    captured_launches: list[tuple[list[str], dict[str, str]]] = []
    real_popen = subprocess.Popen

    def capture_popen(argv, *args, **kwargs):
        captured_launches.append((list(argv), dict(kwargs.get("env") or {})))
        return real_popen(argv, *args, **kwargs)

    monkeypatch.setattr(subprocess, "Popen", capture_popen)
    sup.register_ready_callback(cb)
    try:
        w.start()
        w.wait("running")
        assert captured_launches
        argv, env = captured_launches[0]
        assert "--lan" not in argv
        assert "--host" in argv and "127.0.0.1" in argv
        assert env.get(sup.CONNECT_DIRECT_MODE_ENV) == "off"
        assert seen_ready  # P1-3: supervisor ready callback fired on RUNNING
    finally:
        sup.unregister_ready_callback(cb)


def test_v2_p1_2_supervisor_enables_lan_when_layer_manifest_advertises_d684(w, monkeypatch):
    """When the verified Engine layer manifest advertises connectProtocolVersion >= 1, direct_mode='private' passes --lan."""
    from backend.connect_store import ConnectStore

    monkeypatch.setenv("NABLA_CONNECT_KEYRING", "off")
    engine_connection()
    store = ConnectStore(w.root / "config" / "connect")
    try:
        store.update_settings({"direct_mode": "private"})
    finally:
        store.close()

    # Rewrite manifest with connectProtocolVersion: 1 and re-pin digest
    manifest_path = w.layer / sup.MANIFEST
    doc = json.loads(manifest_path.read_text(encoding="utf-8"))
    doc["connectProtocolVersion"] = 1
    manifest_path.write_text(json.dumps(doc), encoding="utf-8")
    set_managed(monkeypatch, w)

    layer = sup.read_layer(w.layer, digest=sha256_of(manifest_path), node=NODE)
    assert layer.supports_connect is True

    captured_launches: list[tuple[list[str], dict[str, str]]] = []
    real_popen = subprocess.Popen

    def capture_popen(argv, *args, **kwargs):
        argv_list = list(argv)
        captured_launches.append((argv_list, dict(kwargs.get("env") or {})))
        # Translate --lan to --host 127.0.0.1 strictly for the test fake binary so it parses --port cleanly.
        fake_argv: list[str] = []
        for item in argv_list:
            if item == "--lan":
                fake_argv.extend(["--host", "127.0.0.1"])
            else:
                fake_argv.append(item)
        return real_popen(fake_argv, *args, **kwargs)

    monkeypatch.setattr(subprocess, "Popen", capture_popen)
    w.start()
    w.wait("running")
    assert captured_launches
    argv, env = captured_launches[0]
    assert "--lan" in argv
    assert "--host" not in argv
    assert env.get(sup.CONNECT_DIRECT_MODE_ENV) == "private"



def test_in_layer_node_digest_is_reused(w, monkeypatch):
    node = w.layer / "node" / NODE.name
    node.parent.mkdir()
    node.write_bytes(b"bundled node bytes")
    digest = write_manifest(w.layer, node=node)
    hashed = []
    actual_sha256 = sup.layer_files.sha256

    def sha256(path):
        hashed.append(Path(path))
        return actual_sha256(path)

    monkeypatch.setattr(sup.layer_files, "sha256", sha256)
    assert sup.read_layer(w.layer, digest=digest, node=node).verified_layer_node
    assert hashed.count(node) == 1



def test_supervisor_skips_version_probe_for_verified_bundled_node(managed, monkeypatch):
    w = managed
    node = w.layer / "node" / NODE.name
    node.parent.mkdir()
    node.write_bytes(b"bundled node bytes")
    digest = write_manifest(w.layer, node=node)
    monkeypatch.setenv(sup.NODE_ENV, str(node))
    monkeypatch.setenv(sup.DIGEST_ENV, digest)
    monkeypatch.setattr(sup, "node_version", lambda *a, **kw: pytest.fail("verified Node must not be probed"))

    supervisor = sup.Supervisor(sup.config(), root=w.root, app_version="0.3.0", timings=FAST)
    engine = object()
    launched = []
    monkeypatch.setattr(supervisor, "_setup", dict)
    monkeypatch.setattr(supervisor, "_launch", lambda layer, *_: launched.append(layer) or engine)
    monkeypatch.setattr(supervisor, "_await_ready", lambda *_: "ready")
    monkeypatch.setattr(supervisor, "_ready", lambda *_: None)
    monkeypatch.setattr(supervisor, "_watch", lambda *_: (0.0, 0))
    try:
        assert supervisor._run_once() == (0.0, 0)
    finally:
        supervisor._log.close()
    assert len(launched) == 1 and launched[0].verified_layer_node


def test_read_layer_rejects_conflicting_bundled_node_digest(w):
    node = w.layer / "node" / NODE.name
    node.parent.mkdir()
    node.write_bytes(b"bundled node bytes")
    write_manifest(w.layer, node=node)
    manifest = w.layer / sup.MANIFEST
    doc = json.loads(manifest.read_text(encoding="utf-8"))
    doc["node"]["sha256"] = "0" * 64
    manifest.write_text(json.dumps(doc), encoding="utf-8")
    with pytest.raises(sup.EngineProblem) as problem:
        sup.read_layer(w.layer, digest=sha256_of(manifest), node=node)
    assert problem.value.code == "engine_layer"


def test_a_bundled_node_that_is_gone_is_named_as_missing(w):
    """층의 node 가 없어진 층(백신이 격리한 node.exe 등)은 빠진 파일이 있는 층이다 - 읽지 못한 파일로 바꾸어 그 이름을 잃지 않는다(Rust 판도 `Altered`)."""
    node = w.layer / "node" / NODE.name
    node.parent.mkdir()
    node.write_bytes(b"bundled node bytes")
    digest = write_manifest(w.layer, node=node)
    node.unlink()
    with pytest.raises(sup.EngineProblem) as caught:
        sup.read_layer(w.layer, digest=digest, node=node)
    assert caught.value.message == sup._ALTERED[0]
    assert caught.value.diagnostic == f"engine {ENGINE_VERSION}: 0 extra; 1 missing [node/{NODE.name}]; 0 changed"


# ── 기동을 앞당기는 것들 ──────────────────────────────────────────────────────
def test_ready_polls_start_short_and_never_wait_longer_than_the_set_poll():
    """준비 기다리기는 처음 몇 번을 짧게 찌르고(`READY_RAMP`) 그 뒤는 `ready_poll` 이다 - 시험이 줄인 값보다 길게 쉬지 않는다."""
    default = sup.Timings().ready_poll
    assert [sup.ready_delay(i, default) for i in range(len(sup.READY_RAMP) + 2)] == [*sup.READY_RAMP, default, default]
    assert [sup.ready_delay(i, 0.05) for i in range(4)] == [0.025, 0.05, 0.05, 0.05]


def test_the_engine_is_asked_again_as_soon_as_it_speaks(managed):
    """뜨는 엔진의 출력이 다음 찌르기를 앞당긴다 - 촘촘한 첫 찌르기(`READY_RAMP`, 모두 0.6초)가 지난 뒤에 준비돼도 `ready_poll` 을 다 기다리지 않는다."""
    w = managed
    engine_connection()
    w.plan(delay=1.5)                                                         # 듣기 전에 쉰다 - 그 뒤에 "ready" 를 찍는다
    w.start(ready_poll=60)
    w.wait("running", timeout=20)
    assert len(w.starts()) == 1


def test_the_last_words_of_a_dead_engine_do_not_skip_the_rest_before_the_next_try(managed, monkeypatch):
    """준비 전에 끝난 엔진의 마지막 줄이 늦게 읽혀도 다시 띄우기 전의 쉼은 줄지 않는다."""
    w = managed
    engine_connection()
    wait, drop, rests = sup.Supervisor._wait, sup.Supervisor._drop_engine, []

    def rest(self, seconds):
        begun = time.monotonic()
        stopped = wait(self, seconds)
        rests.append(time.monotonic() - begun)
        return stopped

    def drop_after_a_late_line(self):
        if self._engine is not None:
            self._poke.set()
        drop(self)

    monkeypatch.setattr(sup.Supervisor, "_wait", rest)
    monkeypatch.setattr(sup.Supervisor, "_drop_engine", drop_after_a_late_line)
    w.plan(exit=9)
    w.start(backoff_first=0.4, backoff_max=0.4)
    assert w.wait("failed")["exit_code"] == 9
    assert len(rests) == 2 and min(rests) >= 0.35                             # 세 번 띄우는 사이에 두 번 쉰다


def test_the_shell_env_prepared_marker_needs_windows_launcher_refresh_and_a_path(w, monkeypatch):
    """엔진이 기본 PowerShell 조회를 건너뛰는 표지는 셸이 `NABLA_PATH_REFRESH=1` 을 넘기고 실제로 PATH 갱신에 성공한 Windows 에서 PATH 가 비지 않았을 때만 싣는다."""
    from backend import hostpath

    setup = {name: "x" for name in sup.ENGINE_NAMES}
    cases = (
        (r"C:\tools;C:\Windows", "1", True, True, os.name == "nt"),
        (r"C:\tools;C:\Windows", "1", True, False, False),   # 레지스트리 갱신이 아직 성공하지 않았다
        (r"C:\tools;C:\Windows", "1", False, True, False),   # 셸이 넘긴 이름이 아니다(`.env` 등)
        (r"C:\tools;C:\Windows", None, False, True, False),  # 상주 · 개발 백엔드
        ("", "1", True, True, False),
        ("  ", "1", True, True, False),
    )
    for path, refresh, from_launcher, refreshed, expected in cases:
        sup._forget_launcher_names()
        monkeypatch.setattr(hostpath, "_PATH_REFRESHED", refreshed)
        if refresh is None:
            monkeypatch.delenv(hostpath.PATH_REFRESH_ENV, raising=False)
        else:
            monkeypatch.setenv(hostpath.PATH_REFRESH_ENV, refresh)
        if from_launcher:
            sup.note_launcher_names([hostpath.PATH_REFRESH_ENV])
        monkeypatch.setattr(sup, "base_env", lambda path=path: {"PATH": path, "SYSTEMROOT": r"C:\Windows"})
        env = sup.engine_env(setup, "http://127.0.0.1:47222", "instance", root=w.root, direct_mode="off")
        assert (env.get(sup.SHELL_ENV_PREPARED_ENV) == "1") is expected, (path, refresh, from_launcher, refreshed)


def test_the_engine_also_looks_where_a_program_will_be_installed(w, monkeypatch):
    """엔진은 켠 뒤로 PATH 를 다시 읽지 않는다 - 앱을 켠 채 깐 프로그램을 찾게 설치 폴더를 아직 없는 것까지 받는다. 셸이 스위치를 주지 않으면 그대로다."""
    from backend import hostpath

    setup = {name: "x" for name in sup.ENGINE_NAMES}
    monkeypatch.setattr(hostpath, "IS_MAC", False)
    monkeypatch.setattr(hostpath, "known_folders", lambda: [r"C:\Users\u\.local\bin"])
    monkeypatch.setattr(sup, "base_env", lambda: {"Path": r"C:\tools;C:\Windows", "SYSTEMROOT": r"C:\Windows"})
    for refresh, expected in (("1", r"C:\tools;C:\Windows;C:\Users\u\.local\bin"), ("0", r"C:\tools;C:\Windows")):
        monkeypatch.setenv(hostpath.PATH_REFRESH_ENV, refresh)
        env = sup.engine_env(setup, "http://127.0.0.1:47222", "instance", root=w.root, direct_mode="off")
        assert (env["Path"], env["SYSTEMROOT"]) == (expected, r"C:\Windows")


# ── 바쁜 PC(D791) ───────────────────────────────────────────────────────
def test_a_node_that_answers_too_late_is_not_called_missing(managed, monkeypatch, tmp_path):
    """`node --version` 이 제때 답하지 않은 것은 PC 가 바쁜 것이다 - "그 판의 Node 가 없다" 고 말하고 사람을 기다리면 Chat 이 저절로 돌아오지 않는다."""
    late, old, right = (tmp_path / f"{name}.exe" for name in ("late", "old", "right"))
    for node in (late, old, right):
        node.write_bytes(b"")

    def probe(node, *, env, timeout):
        if node == late:
            raise TimeoutError("late.exe --version did not answer in 10s")
        return NODE_VERSION if node == right else "1.0.0"

    monkeypatch.setattr(sup, "node_version", probe)
    layer = sup.Layer(version=ENGINE_VERSION, node_version=NODE_VERSION, bin=managed.layer / "bin.mjs")

    def pick(*nodes):
        cfg = dataclasses.replace(sup.config(), node=None, nodes=nodes)
        return sup.Supervisor(cfg, root=managed.root, app_version="0.3.0")._pick_node(layer)

    assert pick(late, old, right) == right
    with pytest.raises(sup.EngineProblem) as busy:
        pick(late, old)
    assert busy.value.retry and busy.value.slow and "Node" not in busy.value.message
    with pytest.raises(sup.EngineProblem) as missing:
        pick(old)
    assert not missing.value.slow and "found no Node of that version" in missing.value.message


def test_a_node_probe_that_runs_out_of_time_says_so(monkeypatch):
    def slow(*_args, **_kwargs):
        raise subprocess.TimeoutExpired("node", 0.1)

    monkeypatch.setattr(sup.subprocess, "run", slow)
    with pytest.raises(TimeoutError):
        sup.node_version(NODE, env={}, timeout=0.1)


def test_an_engine_that_ran_out_of_time_comes_back_without_a_person(managed):
    """시간이 모자라 멈춘 엔진은 PC 가 한가해지면 뜬다 - 사람이 `Try again` 을 누르기를 기다리지 않는다."""
    w = managed
    engine_connection()
    w.plan(version=ENGINE_VERSION, delay=30)
    w.start(first_ready=0.3, ready=0.3, start_misses=1, again_first=1.0, again_max=1.0)
    assert w.wait("failed")["code"] == "not_ready"
    w.plan(version=ENGINE_VERSION)
    w.supervisor.t = dataclasses.replace(w.supervisor.t, first_ready=30, ready=30)
    w.wait("running")
