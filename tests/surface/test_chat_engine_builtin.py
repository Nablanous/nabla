"""내장 런타임(D685 M2.5) - 셸이 켜지 않은 백엔드가 이 체크아웃의 엔진(스테이징 층 · 모노레포 `runtime/` 빌드)을 데스크톱과 같은 감독으로 띄운다
(`backend/chat_engine_supervisor.py` 의 `builtin_config` · `load_layer`). 서버는 늘 `/api/runtime` 아래에서 돈다 - Nabla 의 네이티브 런타임(D685 M3)이 그 하나로
닿으므로 엔진 웹을 어떻게 구웠는지는 띄우는 판정에 들지 않는다.

엔진은 가짜다 - `tests/_engine_bin_fake.py` 를 빌드 자리에 복사하고 node 대신 기반 파이썬으로 띄운다(`test_chat_engine_supervisor.py` 와 같은 꾸밈). 체크아웃 · 툴체인 ·
사용자 홈은 임시 폴더이고 node 판 조회는 가짜로 바꿔 끼운다. 진짜 node · 모델 · CLI 는 뜨지 않고, 포트는 운영체제가 고른 빈 포트다(이 PC 의 내장 엔진 포트를 비킨다).
링크 시험의 폴더 링크는 Windows 에서 junction(권한 없이 된다), 그 밖에서 심볼릭 링크다. 파일 심볼릭 링크를 지을 권한이 없는 계정에서는 그 시험만 건너뛴다.
"""
from __future__ import annotations

import dataclasses
import hashlib
import json
import os
import shutil
import socket
import sys
import threading
import time
from pathlib import Path

import pytest

from backend import chat_engine, chat_engine_supervisor as sup, tasks

from _chat_engine_world import engine_connection, world

pytestmark = pytest.mark.no_api_auth

FAKE = Path(__file__).resolve().parents[1] / "_engine_bin_fake.py"
NODE = Path(getattr(sys, "_base_executable", None) or sys.executable)
PINNED = "26.13.1"
RUNTIME_VERSION = "0.1.9"
STAGED_VERSION = "0.1.9-nabla.0123456789abcdef0123456789abcdef01234567"
FAST = sup.Timings(first_ready=30, ready=30, ready_poll=0.05, health_every=0.2, health_misses=2, backoff_first=0.05, backoff_max=0.2,
                   healthy_reset=60, start_misses=3, node_probe=10, node_search=15, exit_wait=10, stop=8)
DEV_UI = ("http://localhost:5173", "http://127.0.0.1:5173")
UI_ORIGINS = (*DEV_UI, "https://pc.example.ts.net:5173")     # 앱 공장의 브라우저 허용 목록 흉내 - tailnet 화면은 루프백이 아니다


def free_base() -> int:
    for _ in range(600):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        if port + 200 <= 65535 and port not in sup.FORBIDDEN_PORTS:
            return port
    raise AssertionError("no free port")


def sha256_of(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def toolchain_node(home_dir: Path, version: str = PINNED) -> Path:
    """상주 띄우개의 툴체인 자리에 놓인 node(빈 파일 - 판 조회는 가짜다)."""
    folder = home_dir / sup.TOOLCHAIN_DIR / f"node-v{version}-win-x64"
    node = folder / sup.NODE_NAME if os.name == "nt" else folder / "bin" / "node"
    node.parent.mkdir(parents=True, exist_ok=True)
    node.write_bytes(b"")
    return node


def make_runtime(repo: Path, *, version: str = RUNTIME_VERSION, pinned: str = PINNED) -> Path:
    """모노레포 `runtime/` 의 서버 빌드 흉내 - 서버 진입점(가짜 엔진)과 그 곁의 일꾼(감독은 있는지만 본다), 두 package.json. 엔진 웹은 없다(D685 M3)."""
    runtime = repo / "runtime"
    dist = runtime / "apps" / "server" / "dist"
    dist.mkdir(parents=True)
    shutil.copyfile(FAKE, dist / "bin.mjs")
    (dist / "claude-history-worker.mjs").write_text("export {};\n", encoding="utf-8")
    (runtime / "apps" / "server" / "package.json").write_text(json.dumps({"name": "@nabla-engine/server", "version": version}), encoding="utf-8")
    (runtime / "package.json").write_text(json.dumps({"engines": {"node": pinned}}), encoding="utf-8")
    return runtime


def make_staged(repo: Path) -> Path:
    """스테이징 층 흉내 - 층의 node 자리(빈 파일)를 매니페스트에 싣고, 띄울 node 는 기반 파이썬이다(그 sha256 을 매니페스트의 node 로 적는다). 오늘의 굽기처럼
    매니페스트에 `basePath` 를 싣는다 - 감독은 그 칸을 읽지 않는다."""
    layer = repo.joinpath(*sup.STAGED_PARTS)
    dist = layer / "server" / "apps" / "server" / "dist"
    dist.mkdir(parents=True)
    shutil.copyfile(FAKE, dist / "bin.mjs")
    (layer / "node").mkdir()
    (layer / "node" / sup.NODE_NAME).write_bytes(b"")
    files = {path.relative_to(layer).as_posix(): sha256_of(path) for path in sorted(layer.rglob("*")) if path.is_file()}
    doc = {"schema": 1, "commit": "0" * 40, "version": STAGED_VERSION, "dirty": False, "key": None, "platform": "win32-x64",
           "node": {"version": PINNED, "sha256": sha256_of(NODE)}, "files": files, "basePath": "/api/runtime/"}
    (layer / sup.MANIFEST).write_text(json.dumps(doc), encoding="utf-8")
    return layer


def link_dir(link: Path, target: Path) -> None:
    """폴더 링크 - Windows 는 junction(권한 없이 된다), 그 밖은 심볼릭 링크."""
    link.parent.mkdir(parents=True, exist_ok=True)
    if os.name == "nt":
        import _winapi

        _winapi.CreateJunction(str(target), str(link))
    else:
        os.symlink(target, link, target_is_directory=True)


def link_file(link: Path, target: Path) -> None:
    try:
        os.symlink(target, link)
    except (OSError, NotImplementedError):
        pytest.skip("this account cannot make file symbolic links")


class Built:
    def __init__(self, root: Path, repo: Path, home_dir: Path):
        self.root, self.repo, self.home_dir = root, repo, home_dir
        self.api_base = f"http://127.0.0.1:{free_base()}"
        self.supervisor: sup.Supervisor | None = None

    def environ(self, **extra: str) -> dict[str, str]:
        """시험 밖의 상주 백엔드 같은 환경 - 자기 주소만 있고 셸 · 바깥 엔진 · 모의 · 시험의 표지는 없다."""
        return {sup.API_BASE_ENV: self.api_base, "PATH": "", **extra}

    def config(self, **extra: str) -> sup.Config:
        cfg = sup.builtin_config(self.root, environ=self.environ(**extra), repo=self.repo, home_dir=self.home_dir, ui_origins=UI_ORIGINS)
        assert cfg is not None
        return cfg

    def launchable(self, cfg: sup.Config) -> sup.Config:
        """가짜 엔진은 기반 파이썬으로 돈다 - 모노레포 빌드는 그 파이썬을 후보로(감독이 판을 잰다), 스테이징 층은 정해진 node 로 둔다. 기준 포트는 이 PC 에서 도는
        진짜 내장 엔진의 47224 사다리를 비킨다."""
        if cfg.source == sup.RUNTIME:
            return dataclasses.replace(cfg, nodes=(NODE,), port=free_base())
        return dataclasses.replace(cfg, node=NODE, port=free_base())

    def start(self, cfg: sup.Config, *, plan: dict | None = None, timings: sup.Timings = FAST) -> sup.Supervisor:
        if plan is not None:
            cfg.home.mkdir(parents=True, exist_ok=True)
            (cfg.home / "fake-engine.json").write_text(json.dumps(plan), encoding="utf-8")
        self.supervisor = sup.Supervisor(cfg, root=self.root, app_version="0.3.0", timings=timings)
        sup._CURRENT = self.supervisor
        self.supervisor.start()
        return self.supervisor

    def wait(self, state: str, timeout: float = 30.0) -> dict:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            view = self.supervisor.view()
            if view["state"] == state:
                return view
            time.sleep(0.05)
        raise AssertionError(f"the supervisor did not reach {state}: {self.supervisor.view()}")

    @staticmethod
    def starts(cfg: sup.Config) -> list[dict]:
        path = cfg.home / "fake-starts.jsonl"
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []


@pytest.fixture
def b(tmp_path, monkeypatch, sealed_home):
    root = world(tmp_path, monkeypatch)                     # 바깥 엔진의 이름이 놓인 세계 - `builtin_config` 에는 시험이 고른 환경을 따로 준다
    monkeypatch.setattr(sup, "node_version", lambda node, env, timeout: PINNED)
    sup._forget_launcher_names()
    made = Built(root, tmp_path / "checkout", sealed_home)
    yield made
    if made.supervisor is not None:
        made.supervisor.stop(10)
    sup._CURRENT = None


# ── 빌드 읽기 ─────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("missing", [sup.RUNTIME_WORKER_PARTS, sup.RUNTIME_BIN_PARTS, sup.RUNTIME_PACKAGE_PARTS, ("package.json",)])
def test_a_build_missing_one_of_its_files_is_not_built(b, missing):
    runtime = make_runtime(b.repo)
    runtime.joinpath(*missing).unlink()
    with pytest.raises(sup.EngineProblem) as caught:
        sup.read_runtime(runtime)
    assert caught.value.code == "engine_layer" and caught.value.message == sup._NOT_BUILT[0]
    toolchain_node(b.home_dir)
    assert sup.builtin_config(b.root, environ=b.environ(), repo=b.repo, home_dir=b.home_dir) is None


# ── 링크(심볼릭 링크 · junction) ───────────────────────────────────────────────
@pytest.mark.parametrize("where", ["runtime", "dist"])
def test_a_build_folder_that_is_a_link_is_never_read_or_run(b, tmp_path, where):
    """빌드의 어느 칸이 링크면 빌드 밖의 파일을 빌드의 이름으로 읽거나 띄우게 된다 - 발견은 띄우지 않고, 감독의 읽기는 `engine_layer` 다."""
    elsewhere = make_runtime(tmp_path / "elsewhere")
    runtime = make_runtime(b.repo)
    toolchain_node(b.home_dir)
    swap = {"runtime": runtime, "dist": runtime.joinpath(*sup.RUNTIME_BIN_PARTS).parent}[where]
    target = elsewhere / swap.relative_to(runtime) if where != "runtime" else elsewhere
    shutil.rmtree(swap)
    link_dir(swap, target)
    assert sup.builtin_config(b.root, environ=b.environ(), repo=b.repo, home_dir=b.home_dir) is None
    with pytest.raises(sup.EngineProblem) as caught:
        sup.read_runtime(runtime)
    assert caught.value.code == "engine_layer" and "link" in caught.value.message


@pytest.mark.parametrize("parts", [sup.RUNTIME_BIN_PARTS, sup.RUNTIME_WORKER_PARTS, ("package.json",)])
def test_a_build_file_that_is_a_link_is_never_read_or_run(b, tmp_path, parts):
    runtime = make_runtime(b.repo)
    toolchain_node(b.home_dir)
    outside = tmp_path / "outside-file"
    shutil.copyfile(runtime.joinpath(*parts), outside)
    runtime.joinpath(*parts).unlink()
    link_file(runtime.joinpath(*parts), outside)
    assert sup.builtin_config(b.root, environ=b.environ(), repo=b.repo, home_dir=b.home_dir) is None
    with pytest.raises(sup.EngineProblem) as caught:
        sup.read_runtime(runtime)
    assert caught.value.code == "engine_layer" and "link" in caught.value.message


@pytest.mark.parametrize("linked", ["engine", "staging"])                       # 층 폴더 자신 · 그 조상
def test_a_staged_layer_reached_through_a_link_is_never_read(b, tmp_path, linked):
    outside = make_staged(tmp_path / "elsewhere")
    staged = b.repo.joinpath(*sup.STAGED_PARTS)
    if linked == "engine":
        link_dir(staged, outside)
    else:
        link_dir(staged.parent, outside.parent)
    toolchain_node(b.home_dir)
    assert sup.builtin_config(b.root, environ=b.environ(), repo=b.repo, home_dir=b.home_dir) is None
    cfg = sup.Config(node=NODE, layer=staged, home=b.home_dir / "h", port=free_base(), api_base=b.api_base, digest="", source=sup.STAGED)
    with pytest.raises(sup.EngineProblem) as caught:
        sup.load_layer(cfg)
    assert caught.value.code == "engine_layer" and "link" in caught.value.message


def test_a_staged_node_folder_that_is_a_link_is_never_run(b, tmp_path, monkeypatch):
    """덜 구운 스테이징 층(매니페스트 없음)의 node 도 모노레포 빌드의 후보다 - 그 `node/` 가 링크면 발견이 띄우지 않고, 발견 뒤에 링크로 바뀌면 감독이 `--version`
    을 돌리기 직전에 거절한다. 어느 쪽이든 빌드 밖의 실행 파일을 돌리지 않는다."""
    monkeypatch.setattr(sup, "node_version", lambda node, env, timeout: pytest.fail(f"ran {node}"))
    runtime = make_runtime(b.repo)
    staged_node_dir = b.repo.joinpath(*sup.STAGED_PARTS, "node")
    outside = tmp_path / "outside-node"
    outside.mkdir()
    (outside / sup.NODE_NAME).write_bytes(b"")
    link_dir(staged_node_dir, outside)
    assert sup.builtin_config(b.root, environ=b.environ(), repo=b.repo, home_dir=b.home_dir) is None
    os.rmdir(staged_node_dir) if os.name == "nt" else os.unlink(staged_node_dir)  # 링크만 걷는다(가리키는 곳은 둔다)
    staged_node_dir.mkdir()
    (staged_node_dir / sup.NODE_NAME).write_bytes(b"")
    cfg = sup.builtin_config(b.root, environ=b.environ(), repo=b.repo, home_dir=b.home_dir)
    assert cfg is not None and cfg.nodes == (staged_node_dir / sup.NODE_NAME,) and cfg.repo == b.repo
    shutil.rmtree(staged_node_dir)
    link_dir(staged_node_dir, outside)                                               # 발견 뒤에 링크로 바뀌었다
    with pytest.raises(sup.EngineProblem) as caught:
        sup.Supervisor(cfg, root=b.root, app_version="0.3.0", timings=FAST)._pick_node(sup.read_runtime(runtime))
    assert caught.value.code == "engine_layer" and "link" in caught.value.message
    assert (outside / sup.NODE_NAME).exists()


def test_a_build_file_whose_resolved_place_leaves_the_build_is_not_read(b, tmp_path, monkeypatch):
    """칸마다 링크가 아니어도 운영체제가 푼 자리가 빌드 밖이면 읽지 않는다 - 링크 검사가 보지 못하는 다른 이음(겹 막이)을 흉내 낸다."""
    runtime = make_runtime(b.repo)
    worker = runtime.joinpath(*sup.RUNTIME_WORKER_PARTS)
    resolve = os.path.realpath
    monkeypatch.setattr(sup.os.path, "realpath", lambda path, **kw: str(tmp_path / "elsewhere.mjs") if Path(path) == worker else resolve(path, **kw))
    with pytest.raises(sup.EngineProblem) as caught:
        sup.read_runtime(runtime)
    assert caught.value.code == "engine_layer" and "not a plain file" in caught.value.message


@pytest.mark.parametrize("root_name", ["as-is", "through-an-alias"])
def test_a_home_whose_ancestor_links_into_the_data_root_is_refused(b, tmp_path, root_name):
    """글자로는 데이터 뿌리의 형제여도 조상이 뿌리로 가는 링크면 뿌리 안에 쓴다 - 홈도 데이터 뿌리도 푼 자리로 잰다(라이브 설치본의 맞대기와 같다). 데이터 뿌리를
    다른 이름(그 뿌리로 가는 링크)으로 불러도 같다."""
    data_root = b.root
    if root_name == "through-an-alias":
        data_root = tmp_path / "alias-root"
        link_dir(data_root, b.root)
    link_dir(tmp_path / "outside" / "via", b.root)
    home = tmp_path / "outside" / "via" / "engine-home"
    with pytest.raises(sup.EngineProblem) as caught:
        sup.check_home(home, data_root=data_root)
    assert caught.value.code == "launch_settings" and "inside Nabla's data folder" in caught.value.message
    assert not (b.root / "engine-home").exists()


# ── 켜는 조건 ─────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("extra, why", [
    ({}, None),
    ({sup.MANAGED_ENV: "1"}, "desktop"),
    ({sup.SHELL_ENV: "1"}, "desktop"),
    ({sup.DISABLE_ENV: "1"}, "off"),
    ({sup.AUTOSTART_ENV: "0"}, "off"), ({sup.AUTOSTART_ENV: "False"}, "off"), ({sup.AUTOSTART_ENV: "off"}, "off"), ({sup.AUTOSTART_ENV: " no "}, "off"),
    ({sup.AUTOSTART_ENV: "1"}, None),
    ({"NABLA_MOCK": "1"}, "quiet"), ({"PYTEST_CURRENT_TEST": "tests/x.py::t (call)"}, "quiet"),
    ({chat_engine.SERVER_ORIGIN_ENV: "http://127.0.0.1:43773"}, "external"),
    ({chat_engine.WEB_ORIGIN_ENV: "http://127.0.0.1:43773"}, "external"),
    ({"NABLA_RUNTIME_PROXY_TARGET": "http://127.0.0.1:43773"}, "external"),
])
def test_the_built_in_runtime_starts_only_where_nothing_else_owns_the_engine(extra, why):
    """데스크톱(셸이 띄운 백엔드 - 엔진은 셸의 몫) · 끔 · 모의/시험 · 바깥 엔진(그 엔진을 가로채지 않는다)이면 띄우지 않는다."""
    assert sup.builtin_blocked(extra) == why


def test_a_desktop_shell_backend_without_its_engine_layer_never_falls_back(b):
    """설치본의 셸이 층을 못 찾아 관리 모드의 이름을 싣지 않아도(`engineEnv` 가 빈 판) 셸의 표지가 있으면 내장 런타임으로 물러나지 않는다 - 빌드 · node 가
    다 있어도 그렇다. 같은 환경에서 표지만 빼면 띄울 설정이 나온다(시험이 막이를 잰 것이지 빌드가 없어서가 아니다)."""
    make_runtime(b.repo)
    make_staged(b.repo)
    toolchain_node(b.home_dir)
    shell = b.environ(**{sup.SHELL_ENV: "1", "NABLA_ROOT": str(b.root), "NABLA_UI_DIST": str(b.root / "dist")})
    assert sup.MANAGED_ENV not in shell
    assert sup.builtin_config(b.root, environ=shell, repo=b.repo, home_dir=b.home_dir) is None
    del shell[sup.SHELL_ENV]
    assert sup.builtin_config(b.root, environ=shell, repo=b.repo, home_dir=b.home_dir) is not None


@pytest.mark.parametrize("api_base", [None, "", "http://192.0.2.1:8000", "https://127.0.0.1:8000", "http://127.0.0.1", "http://127.0.0.1:8000/api"])
def test_without_its_own_loopback_address_the_backend_does_not_start_it(b, api_base):
    """자기 주소는 `NABLA_API_BASE` 로만 안다(D645) - 짐작하면 엔진이 같은 PC 의 다른 백엔드를 제어면으로 부른다."""
    make_runtime(b.repo)
    toolchain_node(b.home_dir)
    environ = b.environ()
    if api_base is None:
        del environ[sup.API_BASE_ENV]
    else:
        environ[sup.API_BASE_ENV] = api_base
    assert sup.builtin_config(b.root, environ=environ, repo=b.repo, home_dir=b.home_dir) is None


def test_nothing_built_starts_nothing_and_the_staged_layer_comes_first(b):
    assert sup.builtin_config(b.root, environ=b.environ(), repo=b.repo, home_dir=b.home_dir) is None
    make_runtime(b.repo)
    toolchain_node(b.home_dir)
    cfg = b.config()
    assert cfg.source == sup.RUNTIME and cfg.node is None and cfg.layer == b.repo / "runtime"
    staged = make_staged(b.repo)
    cfg = b.config()
    assert cfg.source == sup.STAGED and cfg.layer == staged and cfg.node == staged / "node" / sup.NODE_NAME and cfg.nodes == ()


def test_discovery_lists_node_candidates_without_running_any(b, monkeypatch):
    """lifespan 기동이 부르는 발견은 node 를 돌리지 않는다 - 있는 후보만 차례로 싣는다(툴체인 · 스테이징 층의 node · PATH 의 절대 경로). PATH 의 `.cmd` shim 과
    상대 경로는 싣지 않는다. 후보가 하나도 없으면 띄우지 않는다."""
    monkeypatch.setattr(sup, "node_version", lambda node, env, timeout: pytest.fail("discovery ran node"))
    make_runtime(b.repo)
    on_path = b.home_dir / "bin"
    on_path.mkdir()
    (on_path / "node.cmd").write_text("@exit /b 0\r\n", encoding="utf-8")
    relative = b.home_dir / "relative"
    (relative / "bin").mkdir(parents=True)
    (relative / "bin" / sup.NODE_NAME).write_bytes(b"")
    monkeypatch.chdir(relative)                                                     # 상대 경로 `bin` 은 이 폴더의 node 를 가리킨다 - 싣지 않는다
    environ = b.environ(PATH=os.pathsep.join(["bin", str(on_path)]))
    assert sup.builtin_config(b.root, environ=environ, repo=b.repo, home_dir=b.home_dir) is None
    path_node = on_path / sup.NODE_NAME
    path_node.write_bytes(b"")
    staged_node = b.repo.joinpath(*sup.STAGED_PARTS, "node", sup.NODE_NAME)
    staged_node.parent.mkdir(parents=True)
    staged_node.write_bytes(b"")                                                    # 덜 구운 스테이징 층 - 층으로는 쓰지 않고 node 후보로만 싣는다
    tool = toolchain_node(b.home_dir)
    cfg = sup.builtin_config(b.root, environ=environ, repo=b.repo, home_dir=b.home_dir)
    assert cfg is not None and cfg.source == sup.RUNTIME and cfg.node is None
    assert cfg.nodes == (tool, staged_node, path_node)


def test_the_supervisor_picks_the_first_candidate_on_the_pinned_node_within_its_budget(b, monkeypatch):
    """판은 감독 스레드가 잰다 - 판이 맞는 첫 후보를 고르고, 후보 모두를 합쳐 `node_search` 초를 넘기지 않는다(멈춘 node 가 감독을 붙잡지 않는다)."""
    runtime = make_runtime(b.repo)
    layer = sup.read_runtime(runtime)
    old, gone, right = b.home_dir / "old" / sup.NODE_NAME, b.home_dir / "gone" / sup.NODE_NAME, b.home_dir / "right" / sup.NODE_NAME
    for node in (old, right):
        node.parent.mkdir(parents=True)
        node.write_bytes(b"")
    versions = {old: "22.1.0", right: PINNED}
    monkeypatch.setattr(sup, "node_version", lambda node, env, timeout: versions.get(Path(node)))
    cfg = sup.Config(node=None, nodes=(old, gone, right), layer=runtime, home=b.home_dir / "h", port=free_base(), api_base=b.api_base, digest="",
                     source=sup.RUNTIME)
    assert sup.Supervisor(cfg, root=b.root, app_version="0.3.0", timings=FAST)._pick_node(layer) == right

    def hangs(node, env, timeout):
        time.sleep(min(timeout, 5.0))
        raise TimeoutError("node did not answer in time")

    monkeypatch.setattr(sup, "node_version", hangs)
    slow = sup.Supervisor(cfg, root=b.root, app_version="0.3.0", timings=dataclasses.replace(FAST, node_search=0.6))
    started = time.monotonic()
    with pytest.raises(sup.EngineProblem) as caught:
        slow._pick_node(layer)
    assert time.monotonic() - started < 3.0
    # 재지 못한 것은 판이 틀린 것이 아니라 느린 것이다 - 한가해지면 저절로 다시 해 본다(D791)
    assert caught.value.code == "node_version" and caught.value.message == "Chat engine did not start in time. Try again."
    assert caught.value.retry and caught.value.slow

    monkeypatch.setattr(sup, "node_version", lambda node, env, timeout: versions.get(Path(node)))
    with pytest.raises(sup.EngineProblem) as caught:                # 모두 쟀는데 맞는 판이 없으면 무엇을 놓으면 되는지 적는다
        sup.Supervisor(dataclasses.replace(cfg, nodes=(old, gone)), root=b.root, app_version="0.3.0", timings=FAST)._pick_node(layer)
    assert caught.value.code == "node_version" and PINNED in caught.value.message and sup.AUTOSTART_ENV in caught.value.hint
    assert not caught.value.slow


def test_the_home_follows_the_data_root_and_stays_outside_it_and_the_live_install(b):
    """홈은 데이터 뿌리마다 하나이고 뿌리 안(백업 · 내보내기가 휩쓴다)도 라이브 설치본 안도 아니다 - worktree 가 `~/.t3/worktrees` 아래여도 그렇다."""
    worktree = b.home_dir / sup.LIVE_INSTALL / "worktrees" / "nabla" / "t3-0123abcd"
    worktree.mkdir(parents=True)
    homes = {sup.builtin_home(root, b.home_dir) for root in (b.root, worktree)}
    assert len(homes) == 2
    for root, home in ((b.root, sup.builtin_home(b.root, b.home_dir)), (worktree, sup.builtin_home(worktree, b.home_dir))):
        assert home.parent == b.home_dir / sup.BUILTIN_HOMES
        sup.check_home(home, data_root=root)                 # 거절하지 않는다
    assert sup.builtin_home(b.root, b.home_dir) == sup.builtin_home(b.root, b.home_dir)
    make_runtime(b.repo)
    toolchain_node(b.home_dir)
    cfg = b.config()
    assert cfg.home == sup.builtin_home(b.root, b.home_dir) and cfg.port == sup.BUILTIN_PORT and cfg.digest == ""


def test_the_frames_it_allows_are_this_backend_and_the_loopback_screens_it_already_trusts(b):
    port = b.api_base.rsplit(":", 1)[1]
    found = sup.builtin_frame_ancestors(b.api_base, UI_ORIGINS).split()
    assert found == [f"http://127.0.0.1:{port}", f"http://localhost:{port}", *DEV_UI]
    assert sup.frame_ancestors(b.api_base).split() == found[:2]     # 데스크톱은 화면을 백엔드가 낸다 - 그대로 둘뿐이다


def test_under_pytest_the_lifespan_start_never_starts_a_runtime(b):
    """lifespan 의 `start()` 는 시험 안에서 아무것도 띄우지 않는다 - 진짜 체크아웃에 빌드가 있어도(`PYTEST_CURRENT_TEST`)."""
    assert sup.start(b.root) is None and sup.current() is None


# ── 띄우기 · 상태 · embed · 멈춤 ───────────────────────────────────────────────
def test_a_runtime_starts_supervised_and_serves_chat_at_the_runtime_path(b):
    """연결 · 열쇠 · embed 비밀을 사람 없이 짓고(`setup(repair=False)`), 수명 신호 · 걷은 환경 · 베이스 경로로 띄워, 상태는 관리 모드의 running 이고 embed 는
    `/api/runtime` 아래 주소다."""
    make_runtime(b.repo)
    toolchain_node(b.home_dir)
    cfg = b.launchable(b.config())
    b.start(cfg, plan={"version": RUNTIME_VERSION})
    view = b.wait("running")
    assert view["version"] == RUNTIME_VERSION and view["origin"] == f"http://127.0.0.1:{cfg.port}"
    started = b.starts(cfg)
    assert len(started) == 1
    assert started[0]["argv"] == ["serve", "--base-dir", str(cfg.home), "--host", "127.0.0.1", "--port", str(cfg.port), sup.LIFELINE_FLAG]
    env, values = set(started[0]["env"]), started[0]["values"]
    assert sup.RUNTIME_BASE_PATH_ENV in env and values["PYTHON_KEYRING_BACKEND"] == sup.SEALED_KEYRING
    assert values["NABLA_FRAME_ANCESTORS"].split()[2:] == list(DEV_UI)
    assert values["NABLA_CONTROL_PLANE_URL"] == b.api_base
    assert not {name for name in env if name.upper().startswith("NABLA_") and name.upper() not in {
        *sup.ENGINE_NAMES, sup.FRAME_ANCESTORS_ENV, sup.INSTANCE_ENV, *sup.CONNECT_ENV_NAMES, sup.RUNTIME_BASE_PATH_ENV}}
    assert sup.SHELL_ENV_PREPARED_ENV not in env
    assert tasks.get_connection(chat_engine.CONNECTION_ID) is not None                 # 첫 기동이 연결을 지었다 - 사람의 setup 은 없었다
    seen = chat_engine.status()
    assert seen["configured"] is True and seen["reachable"] is True and seen["managed"]["state"] == "running"
    assert "singleOrigin" not in seen and seen["webOrigin"] == view["origin"]
    assert chat_engine.embed_url() == {"url": "/api/runtime/#token=one-time-test"}
    assert not cfg.home.is_relative_to(b.root) and not cfg.home.is_relative_to(b.home_dir / sup.LIVE_INSTALL)
    pid = started[0]["pid"]
    b.supervisor.stop(10)
    assert b.supervisor.view()["state"] == sup.STOPPED and not (b.root / sup.STATE_FILE).exists()
    from backend import procinfo

    assert procinfo.started_at(pid) is None


@pytest.mark.parametrize("old_switch", [None, "0"])
def test_a_server_only_build_runs_under_the_runtime_path(b, monkeypatch, old_switch):
    """네이티브 런타임(D685 M3)은 엔진 웹을 열지 않는다 - 웹이 없는 서버 빌드도, 없어진 끔 스위치(`NABLA_RUNTIME_SINGLE_ORIGIN=0`)가 남은 판도 서버를
    `/api/runtime` 아래에서 띄우고 embed 는 그 아래 주소다."""
    engine_connection()
    if old_switch is not None:
        monkeypatch.setenv("NABLA_RUNTIME_SINGLE_ORIGIN", old_switch)
    make_runtime(b.repo)
    toolchain_node(b.home_dir)
    cfg = b.launchable(b.config())
    b.start(cfg, plan={"version": RUNTIME_VERSION})
    b.wait("running")
    assert sup.RUNTIME_BASE_PATH_ENV in b.starts(cfg)[0]["env"]
    assert chat_engine.embed_url() == {"url": "/api/runtime/#token=one-time-test"}


def test_a_staged_layer_is_checked_against_its_own_manifest(b):
    """믿는 값을 줄 셸이 없으니 매니페스트 자신의 sha256 으로 파일 · node 를 맞댄다 - 바뀐 층은 띄우지 않고, 고칠 길은 설치가 아니라 다시 굽기다."""
    engine_connection()
    staged = make_staged(b.repo)
    cfg = b.launchable(b.config())
    assert cfg.source == sup.STAGED
    b.start(cfg)
    view = b.wait("running")
    assert view["version"] == STAGED_VERSION
    b.supervisor.stop(10)
    (staged / "server" / "apps" / "server" / "dist" / "extra.mjs").write_text("// added after staging", encoding="utf-8")
    b.start(cfg)
    view = b.wait("failed")
    assert view["code"] == "engine_layer" and view["hint"] == sup.BUILTIN_HINT and view["message"] == sup._ALTERED[0]
    assert len(b.starts(cfg)) == 1                                                     # 바뀐 층의 엔진은 뜨지 않았다


def test_the_lifespan_starts_and_stops_the_built_in_runtime(b, monkeypatch):
    """백엔드의 lifespan 이 내장 런타임을 감독으로 띄우고(배경) 종료가 그 엔진을 끝낸다 - 다시 띄운 백엔드가 같은 홈으로 다시 띄운다."""
    from starlette.testclient import TestClient

    from backend import main, procinfo
    from backend.main import create_app

    make_runtime(b.repo)
    toolchain_node(b.home_dir)
    cfg = b.launchable(b.config())
    cfg.home.mkdir(parents=True, exist_ok=True)
    (cfg.home / "fake-engine.json").write_text(json.dumps({"version": RUNTIME_VERSION}), encoding="utf-8")
    asked: list[dict] = []

    def discovered(root, **given):
        asked.append({"root": root, **given})
        return cfg

    monkeypatch.setattr(sup, "builtin_config", discovered)
    pids = []
    for _ in range(2):
        with TestClient(create_app(), base_url="http://127.0.0.1:8100") as client:
            assert client.get("/health").status_code == 200
            b.supervisor = sup.current()
            assert b.supervisor is not None and b.supervisor.cfg.source == sup.RUNTIME
            b.wait("running")
            pids.append(b.starts(cfg)[-1]["pid"])
        assert sup.current() is None and procinfo.started_at(pids[-1]) is None
    b.supervisor = None
    assert len(set(pids)) == 2 and {start["argv"][2] for start in b.starts(cfg)} == {str(cfg.home)}
    # 앱 공장의 브라우저 허용 목록이 틀 출처의 재료로 간다(감독은 HTTP 가드를 읽지 않는다)
    assert [call["ui_origins"] for call in asked] == [tuple(main.ALLOWED_ORIGINS)] * 2 and {call["root"] for call in asked} == {b.root}


def test_the_lifespan_and_health_never_wait_for_a_node_probe(b, monkeypatch):
    """node 의 판 조회는 감독 스레드에서만 돈다 - 조회가 멈춰 있는 동안에도 lifespan 기동이 끝나 `/health` 가 답하고, 감독은 시작 중이다. 조회가 끝나면 엔진이 뜬다."""
    from starlette.testclient import TestClient

    from backend.main import create_app

    make_runtime(b.repo)
    toolchain_node(b.home_dir)
    cfg = b.launchable(b.config())
    cfg.home.mkdir(parents=True, exist_ok=True)
    (cfg.home / "fake-engine.json").write_text(json.dumps({"version": RUNTIME_VERSION}), encoding="utf-8")
    entered, release = threading.Event(), threading.Event()

    def held(node, env, timeout):
        entered.set()
        release.wait(30)
        return PINNED

    monkeypatch.setattr(sup, "node_version", held)
    monkeypatch.setattr(sup, "builtin_config", lambda root, **given: cfg)
    started = time.monotonic()
    try:
        with TestClient(create_app(), base_url="http://127.0.0.1:8100") as client:
            assert client.get("/health").status_code == 200
            assert time.monotonic() - started < 25                   # 조회를 기다렸다면 30초를 쥐었다
            assert entered.wait(10) and not release.is_set()
            b.supervisor = sup.current()
            assert b.supervisor.view()["state"] == "starting"
            release.set()
            b.wait("running")
    finally:
        release.set()
    b.supervisor = None
