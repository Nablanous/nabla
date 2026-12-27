"""실프로세스 서버 시험의 env 한 벌(S15) — `python -m backend.serve` 를 자식으로 띄우는 시험이 같이 쓴다.

conftest 의 봉인은 함수 교체라 자식 프로세스에 닿지 않는다. 그래서 env 로 못박는다 — 선례는
`tests/surface/test_run_recovery.py::test_a_killed_server_run_is_recovered_and_resumable` 의 조립이다.

- 상속한 `NABLA_*` · `GIT_*` 를 벗기고 다시 심는다(개발자의 셸이나 레포 `.env` 의 DB URL · mock 스위치가 섞이지 않게).
- 뿌리 · CLI 홈 · 홈(`USERPROFILE` · `HOME`)은 tmp — run 시작이 실홈의 Claude 토큰을 읽어 Anthropic 을 부르는 길을 막는다.
- 스크래치(Windows `PUBLIC`, POSIX `TMPDIR`)는 세션 스크래치 안 — 노드 작업 폴더가 실제 `C:\\Users\\Public\\nabla-exec` 에 쌓이지 않는다.
- PATH 는 파이썬 폴더와 시스템 폴더뿐, `APPDATA` · `LOCALAPPDATA` 는 tmp — 자식 서버의 가용성 검사가 이 기계의 벤더 CLI 를 찾아 실제로
  띄우지 않게(로그인 프로브 `agy models` 가 실제로 떴다, S15 검토).
- `NABLA_DATABASE_URL=""` · `NABLA_MOCK=1` · `NABLA_NO_JOB=1`, AA 키(`AA_API_KEY` · `ARTIFICIAL_ANALYSIS_API_KEY`) 없음.
- `NABLA_LOAD_GATE=off` — 자식 서버의 부하 문(D568)은 이 기계의 실제 부하를 잰다. 전체 묶음(`-n 8`)이 PC 를 채우면 run · 터미널 시작이 429 로
  거절돼 문과 무관한 시험이 빨갛다(2026-11-04 `test_serve_stdin_eof`). 문 자체는 `tests/surface/test_load_gate.py` 가 프로세스 안에서 잰다.

뿌리가 레포 안이거나 그 `runs/` 가 레포의 `runs/` 면 실패한다 — 실제 run 기록을 시험이 건드리면 안 된다(불변식 5).
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
import uuid
from pathlib import Path
from types import SimpleNamespace
from typing import Optional

import pytest

from _paths import REPO_ROOT

READY_SEC = 90.0
API_TOKEN = "nabla-test-api-token-0123456789abcdefghijklm"
AUTH_HEADERS = {"Authorization": "Bearer " + API_TOKEN}


def make_root(base: Path) -> Path:
    """추적 `registry/` 사본 + 빈 `structures/` · `runs/`."""
    root = base / "root"
    shutil.copytree(REPO_ROOT / "registry", root / "registry")
    (root / "structures").mkdir()
    (root / "runs").mkdir()
    return root


def real_home() -> Path:
    return Path(os.environ.get("USERPROFILE") or os.environ.get("HOME") or Path.home()).resolve()


def _inside(child: Path, parent: Path) -> bool:
    child, parent = Path(child).resolve(), Path(parent).resolve()
    return child == parent or parent in child.parents


def serve_env(base: Path, root: Path, scratch: Path, **extra: str) -> dict[str, str]:
    """`base`(tmp) 아래 홈 · CLI 홈, `scratch`(세션 스크래치 아래) 를 쓰는 자식 env."""
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("NABLA_", "GIT_"))}
    for k in [k for k in env if k.upper() in ("AA_API_KEY", "ARTIFICIAL_ANALYSIS_API_KEY")]:      # AA 키의 두 이름(`aa_bench.KEY_NAMES`)
        del env[k]
    home = base / "home"
    home.mkdir(parents=True, exist_ok=True)
    # conftest 의 함수 교체는 자식에 닿지 않는다. 시험 전용 시작 파일이 자식 TestClient 에도 헤더를 준다.
    # 실제 uvicorn 요청은 바꾸지 않으므로 실서버의 무자격 401 시험은 그대로 잰다.
    seal_dir = base / "test-api-auth-seal"
    seal_dir.mkdir(parents=True, exist_ok=True)
    (seal_dir / "sitecustomize.py").write_text("from _api_auth_seal import install\ninstall()\n", encoding="utf-8", newline="\n")
    scratch.mkdir(parents=True, exist_ok=True)
    for k in [k for k in env if k.upper() == "PATH"]:
        del env[k]
    env.update(NABLA_ROOT=str(root), NABLA_CLI_HOME=str(base / "cli-home"), NABLA_DATABASE_URL="", NABLA_MOCK="1",
               NABLA_ACTIVITY_CONTINUITY_DIR=str(base / "activity-continuity"),
               NABLA_API_TOKEN=API_TOKEN, NABLA_LOAD_GATE="off",
               NABLA_NO_JOB="1", USERPROFILE=str(home), HOME=str(home),
               PYTHONPATH=os.pathsep.join((str(seal_dir), str(REPO_ROOT / "tests"), str(REPO_ROOT))),
               PATH=os.pathsep.join(narrow_path()))
    if os.name == "nt":
        env.update(APPDATA=str(base / "appdata"), LOCALAPPDATA=str(base / "localappdata"))
    env["PUBLIC" if os.name == "nt" else "TMPDIR"] = str(scratch)
    env.update(extra)
    check(env)
    return env


#: 이 기계에 깔려 있을 수 있는 벤더 CLI — 자식의 PATH 에서 하나도 보이면 안 된다
VENDOR_CLIS = ("claude", "codex", "kimi", "grok", "agy", "hermes", "dsh", "opencode")


def narrow_path() -> list[str]:
    """파이썬 폴더와 시스템 폴더만 — 벤더 CLI 와 npm 전역 폴더는 빠진다."""
    dirs = [str(Path(sys.executable).parent)]
    if os.name == "nt":
        system = os.environ.get("SystemRoot") or r"C:\Windows"
        dirs += [str(Path(system) / "System32"), system]
    else:
        dirs += ["/usr/bin", "/bin"]
    return dirs


def check(env: dict[str, str]) -> None:
    """뿌리 · CLI 홈 · 홈은 레포 밖이고 실홈 자체가 아니다(Windows 의 pytest tmp 는 실홈의 AppData 아래라 '트리 밖' 은 못 요구한다).
    스크래치는 실홈 트리 밖이다 — 노드 cwd 가 홈 트리 안이면 claude CLI 가 조상의 `CLAUDE.md` 를 읽는다(D20)."""
    root = Path(env["NABLA_ROOT"])
    if _inside(root, REPO_ROOT) or (root / "runs").resolve() == (REPO_ROOT / "runs").resolve():
        raise AssertionError(f"serve_env: the root must be outside the repo, got {root}")
    for name in ("NABLA_CLI_HOME", "USERPROFILE", "HOME"):
        p = Path(env[name])
        if _inside(p, REPO_ROOT) or p.resolve() == real_home():
            raise AssertionError(f"serve_env: {name} must be outside the repo and not the real home, got {p}")
    scratch = Path(env["PUBLIC" if os.name == "nt" else "TMPDIR"])
    if _inside(scratch, REPO_ROOT) or _inside(scratch, real_home()):
        raise AssertionError(f"serve_env: the scratch must be outside the repo and the home tree, got {scratch}")
    visible = [c for c in VENDOR_CLIS if shutil.which(c, path=env["PATH"])]
    if visible:
        raise AssertionError(f"serve_env: vendor CLIs are reachable on the child PATH: {visible}")


def start(env: dict[str, str], log_dir: Path, instance: str, *args: str, port: int = 0,
          lifeline: bool = True) -> subprocess.Popen:
    """`python -m backend.serve` — stdout · stderr 는 파일로(파이프가 차서 서버가 멈추지 않게).

    서버는 `instance` 로 가린다 — pid 로는 못 가린다. Windows 의 venv `python.exe` 는 기반 인터프리터를 자식으로 띄우는 런처라
    `Popen.pid` 가 서버의 pid 가 아니다(동봉 파이썬은 런처가 아니라 같다)."""
    log_dir.mkdir(parents=True, exist_ok=True)
    argv = [sys.executable, "-m", "backend.serve", "--port", str(port), "--instance", instance, *args]
    if lifeline:
        argv.append("--exit-on-stdin-eof")
    out = open(log_dir / "serve.out.log", "ab")
    err = open(log_dir / "serve.err.log", "ab")
    try:
        return subprocess.Popen(argv, cwd=str(REPO_ROOT), env=env, stdin=subprocess.PIPE, stdout=out, stderr=err)
    finally:
        out.close()
        err.close()


def stderr_of(log_dir: Path) -> str:
    try:
        return (log_dir / "serve.err.log").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def marker(text: str) -> Optional[dict]:
    """`NABLA_SERVE_EXIT {json}` 표지의 마지막 것."""
    found = None
    for line in text.splitlines():
        if line.startswith("NABLA_SERVE_EXIT "):
            found = json.loads(line.split(" ", 1)[1])
    return found


def wait_ready(proc: subprocess.Popen, root: Path, log_dir: Path, instance: str) -> dict:
    """`server.json` 의 포트로 `/health` 가 그 instance 와 같은 pid 로 답할 때까지. 돌려주는 것은 `/health` 본문 + `port`."""
    import httpx

    deadline = time.monotonic() + READY_SEC
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            raise AssertionError(f"serve exited early ({proc.returncode}):\n{stderr_of(log_dir)[-3000:]}")
        try:
            state = json.loads((root / "server.json").read_text(encoding="utf-8"))
            if state.get("instance") == instance:
                r = httpx.get(f"http://127.0.0.1:{state['port']}/health", timeout=2)
                body = r.json()
                if r.status_code == 200 and body.get("instance") == instance and body.get("pid") == state.get("pid"):
                    return {**body, "port": state["port"]}
        except (OSError, ValueError, KeyError, httpx.HTTPError):
            pass
        time.sleep(0.1)
    proc.kill()
    raise AssertionError(f"serve did not answer /health within {READY_SEC:g}s:\n{stderr_of(log_dir)[-3000:]}")


def close_and_wait(proc: subprocess.Popen, timeout: float = 60.0) -> int:
    """수명 신호 — stdin 을 닫고 끝나기를 기다린다. 넘으면 죽이고 실패한다."""
    try:
        proc.stdin.close()
    except OSError:
        pass
    try:
        return proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait(timeout=30)
        raise AssertionError(f"serve did not exit within {timeout:g}s of stdin closing")


def kill(proc: subprocess.Popen) -> None:
    if proc.poll() is None:
        proc.kill()
        proc.wait(timeout=30)


@pytest.fixture
def served(tmp_path):
    """시험 하나의 뿌리 · env · 로그 자리. 시험이 띄운 자식은 `procs` 에 넣으면 끝에 반드시 거둔다."""
    from backend import hostpath

    root = make_root(tmp_path)
    scratch = Path(hostpath.scratch_root()) / f"serve-{uuid.uuid4().hex[:8]}"
    env = serve_env(tmp_path, root, scratch)
    procs: list[subprocess.Popen] = []
    yield SimpleNamespace(root=root, env=env, logs=tmp_path / "logs", procs=procs, scratch=scratch)
    for p in procs:
        kill(p)
