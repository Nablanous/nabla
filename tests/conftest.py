"""전 테스트 공용 픽스처 — 모델 카탈로그가 이 머신 상태를 타지 않게 하는 밀폐층.

backend/model_discovery 는 실홈(~/.codex/models_cache.json · ~/.grok/models_cache.json)과 Anthropic 네트워크
(/v1/models)를 읽는다. 그대로 두면 storage.list_models() 를 부르는 모든 기존 테스트가
이 머신의 실제 codex·grok 설치 상태·로그인·네트워크에 따라 다른 결과를 내므로(밀폐성 붕괴),
autouse 로 발견 소스를 기본 차단한다 — 발견이 필요한 테스트만 monkeypatch 로 다시 연다.

같은 이유로 backend/availability 의 **CLI 설치·로그인 감지**도 실 registry 엔트리에
한해 봉인한다(_hermetic_cli_availability). 발견만 막고 감지를 열어 두면 카탈로그의
available 이 여전히 머신마다 달라져 밀폐가 반만 성립한다.

세 번째 축이 **사용량 원장**이다(_hermetic_usage_snapshot). 러너의 사전 쿼터 체크가
usage.snapshot() 을 읽으므로, 봉인하지 않으면 오늘 이 기계에 크레딧이 얼마나 남았느냐가
모델 선택을 바꾼다. 이 셋이 "머신 상태"의 전부다 — 설치·로그인·잔량.
"""
from __future__ import annotations

import errno
import functools
import importlib
import itertools
import json
import os
import re
import shutil
import sys
import tempfile
import threading
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest

import backend

_REPO_ROOT = Path(__file__).resolve().parents[1]
_BACKEND_FILE = Path(backend.__file__).resolve()
if _BACKEND_FILE.parents[1] != _REPO_ROOT:
    raise pytest.UsageError(
        f"pytest loaded backend from {_BACKEND_FILE}, but this suite belongs to {_REPO_ROOT}. "
        "Run python -m pytest from this checkout with PYTHONPATH=. or use a virtual environment "
        "with this checkout installed (python -m pip install -e .)."
    )

# 하위 폴더의 테스트도 `from _paths import REPO_ROOT` 가 되게 tests/ 를 sys.path 에 넣는다.
# pytest 는 테스트 파일 **자기 폴더**만 sys.path 에 넣으므로, 이게 없으면 하위 폴더로 옮긴
# 테스트에서 import 가 깨진다. conftest 는 그 폴더의 테스트 모듈보다 먼저 임포트되므로
# 여기가 그 일을 할 유일한 자리다.
sys.path.insert(0, str(Path(__file__).resolve().parent))

# ── 수집 전 봉인 — 테스트 모듈이 임포트되기 **전**에 걸어야 하는 둘(감사 T-5) ─────────────────────
# (1) git 변수. 추가 worktree 에서 push 하면 git 이 pre-push 훅에 GIT_DIR 을 export 하고 훅이 부른 pytest 가 물려받는다.
#     그대로 두면 임시 레포를 `git init`·`git commit` 하는 테스트가 **이 저장소**의 git 디렉터리를 건드린다.
for _git_var in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_PREFIX", "GIT_COMMON_DIR",
                 "GIT_OBJECT_DIRECTORY", "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_NAMESPACE"):
    os.environ.pop(_git_var, None)
# (2) 개발 기계의 `.env`. `backend.main` 은 **임포트 시점에** `create_app()` → `load_env()` 로 `.env` 를 `os.environ` 에
#     올린다 — 테스트 모듈 수집 중이라 어떤 픽스처보다 먼저다. 1회 가드를 미리 올려 두면 로컬(키 있음)과 CI(키 없음)가
#     같은 환경을 본다. 키가 필요한 테스트는 monkeypatch.setenv 로 스스로 심는다.
from backend import env as _env  # noqa: E402

_env._loaded = True

# (3) 이 기계의 실제 Codex 홈. 시험이 거기를 열면 지금 이 PC 에서 도는 Codex 세션의 rollout(= 실제 계정의 쿼터)이 어댑터의 폴백으로 읽혀 뒤의 시험으로
#     샌다(2026-10-18 main CI). 부모 셸의 `CODEX_HOME` 이 아직 살아 있는 이 자리에서 실홈을 재고, 감사 훅으로 열려는 시도를 막는다(`_hermetic_codex_home`).
import _real_codex_guard as _codex_guard  # noqa: E402

_codex_guard.install()

# (4) Windows 임시 포트 할당기의 "한 바퀴에 한 번" 실패(WinError 10055). 이벤트 루프의 자기 파이프(`socket.socketpair`)와 `bind` · `connect` 가 그 한 번을 맞으면 시험이
#     무작위로 빨개진다(진단 PR #167). 수집 중에도 루프가 만들어지므로 임포트 시점에 건다. 완화이지 수리가 아니다 - 설명과 한계는 `_win10055_retry.py`.
import _win10055_retry as _retry_10055  # noqa: E402

_retry_10055.install()

# (5) 읽기 전용 봉인된 `REPO_ROOT / "registry"` 의 인메모리 복사 고속 경로.
#     수백 개 시험이 픽스처마다 `shutil.copytree(REPO_ROOT / "registry", ...)` 를 수천 번 부르며 매번
#     os.scandir + 파일 32개 읽기 + copystat 을 되풀이한다. 원본은 시험 중 절대 바뀌지 않으므로(밀폐 봉인)
#     워커마다 바이트를 한 번 읽어 두고 표준 `copytree(REPO_ROOT/"registry", dst)` 만 빠르게 쓴다.
_ORIG_COPYTREE = shutil.copytree
_REPO_REGISTRY_DIR = _REPO_ROOT / "registry"
_REPO_REGISTRY_NORM = os.path.normcase(os.path.abspath(_REPO_REGISTRY_DIR))


@functools.lru_cache(maxsize=1)
def _cached_repo_registry() -> tuple[tuple[Path, ...], tuple[tuple[Path, bytes], ...]]:
    files = tuple((p.relative_to(_REPO_REGISTRY_DIR), p.read_bytes()) for p in sorted(_REPO_REGISTRY_DIR.rglob("*")) if p.is_file())
    dirs = tuple(sorted({p.relative_to(_REPO_REGISTRY_DIR) for p in _REPO_REGISTRY_DIR.rglob("*") if p.is_dir()} | {rel.parent for rel, _ in files} - {Path(".")}))
    return dirs, files


def _fast_copytree(
    src,
    dst,
    symlinks=False,
    ignore=None,
    copy_function=shutil.copy2,
    ignore_dangling_symlinks=False,
    dirs_exist_ok=False,
):
    if (
        not symlinks
        and ignore is None
        and copy_function is shutil.copy2
        and not ignore_dangling_symlinks
        and os.path.normcase(os.path.abspath(src)) == _REPO_REGISTRY_NORM
        and _REPO_REGISTRY_DIR.is_dir()
    ):
        dest = Path(dst)
        if dest.exists() and not dirs_exist_ok:
            raise FileExistsError(errno.EEXIST, os.strerror(errno.EEXIST), str(dest))
        dirs, files = _cached_repo_registry()
        dest.mkdir(parents=True, exist_ok=dirs_exist_ok)
        for rel_dir in dirs:
            (dest / rel_dir).mkdir(parents=True, exist_ok=True)
        for rel_file, data in files:
            (dest / rel_file).write_bytes(data)
        return dst
    return _ORIG_COPYTREE(
        src,
        dst,
        symlinks=symlinks,
        ignore=ignore,
        copy_function=copy_function,
        ignore_dangling_symlinks=ignore_dangling_symlinks,
        dirs_exist_ok=dirs_exist_ok,
    )


shutil.copytree = _fast_copytree


def pytest_terminal_summary(terminalreporter):
    """윈도에서 위 완화가 몇 번 흡수했는지 CI 로그에 남긴다 - 0 이어도 찍는다(완화가 걸려 있다는 증거). 윈도가 아니면 찍지 않는다."""
    line = _retry_10055.STATS.line()
    if line:
        terminalreporter.write_sep("-", line)


_WORKER_10055_KEY = "win10055_retries"      # xdist `workeroutput` 의 칸 이름 - 워커가 쓰고 컨트롤러가 읽는다


def pytest_sessionfinish(session, exitstatus):
    """xdist 워커 -> 컨트롤러. `-n` 에서는 시험이 워커 프로세스 안에서 돌아 위 요약의 횟수가 컨트롤러에서는 늘 0 이다 - 워커가 끝날 때 자기 횟수를 보낸다.
    워커가 아닌 프로세스(`-n` 없음 · 컨트롤러)에는 `workeroutput` 이 없어 아무것도 하지 않는다."""
    output = getattr(session.config, "workeroutput", None)
    if output is not None:
        output[_WORKER_10055_KEY] = _retry_10055.STATS.snapshot()


@pytest.hookimpl(optionalhook=True)      # 이 훅은 xdist 가 선언한다 - xdist 가 없는 환경에서도 conftest 는 읽혀야 한다
def pytest_testnodedown(node, error):
    """xdist 컨트롤러: 끝난 워커가 보낸 횟수를 합친다. 죽은 워커는 보낸 것이 없으니 그냥 지나간다."""
    sent = getattr(node, "workeroutput", None)
    if sent:
        _retry_10055.STATS.merge(sent.get(_WORKER_10055_KEY))


# 앱은 수집 중에도 생성된다. 실제 config/api-token 에 닿기 전에 env 로 봉인한다.
TEST_API_TOKEN = "nabla-test-api-token-0123456789abcdefghijklm"
os.environ["NABLA_API_TOKEN"] = TEST_API_TOKEN
_INITIAL_TENANCY_ROOT = Path(os.environ.get("NABLA_ROOT", _REPO_ROOT)).resolve()


@functools.lru_cache(maxsize=1)
def _sealed_repo_roots() -> frozenset[Path]:
    """체크아웃과 수집 시점의 데이터 뿌리를 실제 경로로 묶는다."""
    from backend import storage

    return frozenset({_REPO_ROOT, _INITIAL_TENANCY_ROOT, Path(storage.__file__).resolve().parents[1]})


@functools.lru_cache(maxsize=1)
def _sealed_runs_dirs() -> frozenset[Path]:
    return frozenset((root / "runs").resolve() for root in _sealed_repo_roots())


@pytest.fixture(scope="session")
def _hermetic_session_root(tmp_path_factory) -> Path:
    """`tmp_path` 를 직접 요청하지 않은 시험이 공유하는 세션 임시 뿌리 — 시험마다 고유한 하위 경로를 쓰되 실제 기록이 일어날 때만 폴더를 만든다."""
    return tmp_path_factory.mktemp("hermetic")


def _test_root(request, session_root: Path) -> Path:
    """시험이 `tmp_path` 를 요청했으면 그 폴더를, 아니면 이 시험 전용의 지연 경로(디스크에 아직 만들지 않음)를 돌려준다."""
    if "tmp_path" in request.fixturenames:
        return request.getfixturevalue("tmp_path")
    root = getattr(request.node, "_nabla_hermetic_root", None)
    if root is None:
        # 카운터는 pytest config 객체에 둔다 — `conftest` 와 `tests.conftest` 두 이름으로 적재돼도 절대 같은 번호를 나눠 주지 않는다
        seq = getattr(request.config, "_nabla_hermetic_seq", None)
        if seq is None:
            seq = itertools.count(1)
            request.config._nabla_hermetic_seq = seq
        root = session_root / f"t{next(seq)}"
        request.node._nabla_hermetic_root = root
    return root


@pytest.fixture(autouse=True)
def _hermetic_activity_continuity(monkeypatch, _hermetic_session_root):
    """PC 보존 하한은 실제 사용자 상태가 아니라 각 시험의 독립 복원 범위 밖에 둔다."""
    from backend import audit

    flush, flush_subscribers = audit.flush, audit.flush_subscribers
    monkeypatch.setenv("NABLA_ACTIVITY_CONTINUITY_DIR", str(_hermetic_session_root / "activity-continuity" / uuid.uuid4().hex))
    before = set(threading.enumerate())
    yield
    for thread in [t for t in threading.enumerate() if t not in before and t.name == "nabla-activity-recovery"]:
        thread.join(30.0)
        if thread.is_alive():
            pytest.fail("activity recovery outlived the hermetic continuity state", pytrace=False)
    if not flush(timeout=10.0) or not flush_subscribers(timeout=10.0):
        pytest.fail("audit subscribers outlived the hermetic continuity state", pytrace=False)


@pytest.fixture(autouse=True)
def _hermetic_tenancy(monkeypatch, request, _hermetic_session_root):
    """실 config에는 식별자를 쓰지 않는다. 자체 데이터 뿌리를 둔 시험은 그 뿌리를 쓴다. 테넌시가 없는 설치를 흉내 내는 실행(`tests/_core_alone.py`)에는 봉인할 것이 없다."""
    from backend import storage

    try:
        tenancy = importlib.import_module("backend.tenancy")   # 이름 import - 공개판에는 테넌시가 없다(C2-22)
    except ModuleNotFoundError as exc:
        if exc.name != "backend.tenancy":
            raise
        yield
        return
    sealed = _sealed_repo_roots()

    def isolated_root():
        chosen = storage.root()
        return _test_root(request, _hermetic_session_root) / "tenancy-root" if chosen.resolve() in sealed else chosen

    monkeypatch.setattr(tenancy, "root", isolated_root)
    monkeypatch.setattr(tenancy, "ACTIVITY_RECOVERY_DELAY", 0.0)       # 앱을 띄우는 시험마다 복구의 시작을 기다리지 않는다
    tenancy._states.clear()
    tenancy._cache.clear()
    tenancy._protected.clear()
    tenancy._unavailable_until.clear()
    yield
    tenancy._states.clear()
    tenancy._cache.clear()
    tenancy._protected.clear()
    tenancy._unavailable_until.clear()


@pytest.fixture(autouse=True)
def _close_team_worlds():
    """사람 여럿 모드 시험(`tests/_team_world.py`)이 연 이벤트 루프 포털을 시험이 끝날 때 닫는다. 그 모듈을 쓰지 않은 시험에서는 아무 일도 하지 않는다(모듈을 끌어오지 않는다)."""
    yield
    module = sys.modules.get("_team_world")
    if module is not None:
        module.close_worlds()


@pytest.fixture(autouse=True)
def _forget_run_lists():
    """통과한 시험의 `tmp_path` 는 곧 지워지고 다음 시험이 같은 이름을 다시 쓴다. Linux 는 폴더의 번호(inode)까지 다시 쓰므로, 상태 표가 30초 동안
    기억하는 실행 목록(`session_state._indexes`)이 앞 시험의 것으로 남는다."""
    state = sys.modules.get("backend.session_state")
    if state is not None:
        state._indexes.clear()
    yield


@pytest.fixture(autouse=True)
def _pro_plan(monkeypatch, request):
    """시험은 Nabla Pro 로 돈다(D548) - 시험 열쇠로 서명한 라이선스를 `_tenancy_license.grant_pro` 가 검증기를 지나게 한 뒤 모든 뿌리에 심는다. 멤버 · 초대 · 조직을 쓰는 기존 시험은
    그래서 그대로다. Free 의 동작을 재는 시험은 `free_plan` 마커로 빠지고(실제 파일 · 빈 열쇠 목록), 팀 모듈이 없는 실행(`tests._core_alone`)에는 심을 것이 없다."""
    try:
        import _tenancy_license as pro
    except ModuleNotFoundError as exc:
        # `_tenancy_license` 도우미 자신도 없을 수 있다 - 공개판은 PRO 시험 도우미를 싣지 않는다(C2-22)
        if exc.name not in {"_tenancy_license", "backend.tenancy_license", "backend.people", "backend.people_api", "backend.presence",
                            "backend.tenancy", "backend.tenancy_api"}:
            raise
        yield
        return
    pro.reset()
    if request.node.get_closest_marker("free_plan") is None:
        pro.grant_pro(monkeypatch)
    yield
    pro.reset()


@pytest.fixture(autouse=True)
def _del_access(monkeypatch, request):
    """시험은 Del 접근이 허용된 지정 주인 설치로 돈다(D707) - 기존 Del 시험은 그대로 두고, 계정 제한을 재는 시험만 `del_restricted` 마커로 빠진다."""
    try:
        pa = importlib.import_module("backend.platform_agents")
    except ModuleNotFoundError as exc:
        if exc.name not in {"backend.platform_agents"}:
            raise
        yield
        return
    if request.node.get_closest_marker("del_restricted") is None:
        monkeypatch.setattr(pa, "account_allowed", lambda root=None: True)
    yield
_TEST_DB_ENV = "NABLA_TEST_DATABASE_URL"
_TEST_DB_CONNECT_TIMEOUT_SECONDS = 30   # 실 시험 DB 로 붙는 인덱스 엔진의 연결 시한(초) - `_hermetic_database` 가 쓴다


def worker_database_url(url: str, worker: str) -> str:
    """xdist 워커마다 자기 데이터베이스를 쓰게 URL 의 DB 이름에 워커 표지를 끼운다 - `nabla_test` + `gw3` -> `nabla_gw3_test`.

    `-m db` 를 `NABLA_TEST_DATABASE_URL` 과 함께 `-n` 으로 돌리면 모든 워커가 같은 DB 의 표를 시험마다 비운다(`clear_postgres_index`). 이름은 그 안전 규칙대로 계속 `_test` 로
    끝난다. PostgreSQL 이 아니거나 이름이 `_test` 로 끝나지 않으면 그대로 돌려준다 - 그런 URL 은 DB 시험이 스스로 건너뛴다."""
    from sqlalchemy.engine import make_url
    from sqlalchemy.exc import ArgumentError

    try:
        parsed = make_url(url)
    except ArgumentError:
        return url
    name = parsed.database or ""
    if not worker or parsed.get_backend_name() != "postgresql" or not name.endswith("_test"):
        return url
    return parsed.set(database=f"{name[:-len('_test')]}_{worker}_test").render_as_string(hide_password=False)


_WORKER_DB_CREATE_LOCK = 7953746677940249698  # 'nabla_db' — xdist 워커 여럿이 동시에 CREATE DATABASE 할 때 template1 잠금 경합(ObjectInUse)을 직렬화한다


def _ensure_database(url: str) -> None:
    """워커의 데이터베이스가 서버에 없으면 만든다(같은 서버의 관리 DB `postgres` 에 붙어서). 있으면 그대로 쓴다 - 표는 시험마다 비워진다."""
    import psycopg
    from psycopg import sql
    from psycopg.conninfo import make_conninfo
    from sqlalchemy.engine import make_url

    parsed = make_url(url)
    options = parsed.translate_connect_args(username="user", database="dbname")        # host · port · user · password
    options.setdefault("host", "127.0.0.1")
    options.setdefault("port", 5432)
    # URL 의 접속 옵션(sslmode · sslrootcert · connect_timeout · options …)은 관리 DB 로 붙는 이 연결에도 그대로 간다 - 빠지면 그 옵션이 필요한 설치에서만 연결이 실패한다.
    options.update({key: value if isinstance(value, str) else value[-1] for key, value in parsed.query.items()})
    options["dbname"] = "postgres"
    with psycopg.connect(make_conninfo(**options), autocommit=True) as conn:
        conn.execute("select pg_advisory_lock(%s)", (_WORKER_DB_CREATE_LOCK,))
        try:
            if conn.execute("select 1 from pg_database where datname = %s", (parsed.database,)).fetchone() is None:
                conn.execute(sql.SQL("create database {}").format(sql.Identifier(parsed.database)))
        finally:
            if not getattr(conn, "closed", False):
                conn.execute("select pg_advisory_unlock(%s)", (_WORKER_DB_CREATE_LOCK,))


def _yield_local_cpu():
    if os.name != "nt" or "GITHUB_ACTIONS" in os.environ:
        return

    import psutil

    try:
        process = psutil.Process()
        if process.nice() not in (psutil.IDLE_PRIORITY_CLASS, psutil.BELOW_NORMAL_PRIORITY_CLASS):
            process.nice(psutil.BELOW_NORMAL_PRIORITY_CLASS)
    except (psutil.Error, OSError):
        pass  # 우선순위를 바꿀 수 없어도 시험은 계속한다.


def pytest_configure(config):
    _yield_local_cpu()
    config.addinivalue_line("markers", "approval_tools: real run approval policy and local queue are under test")
    config.addinivalue_line("markers", "no_api_auth: default Bearer injection is off; test unauthenticated requests")
    config.addinivalue_line("markers", "human_api: existing approval behavior uses a real browser session")
    config.addinivalue_line("markers", "spend_gate: the metered-API cost gate is under test (it is asleep in every other test)")
    config.addinivalue_line("markers", "start_approval: the owner start approval of MCP-delegated tasks is under test (it is off in every other test)")
    config.addinivalue_line("markers", "free_plan: the install runs as Free (no test license is planted; every other test runs as Nabla Pro)")
    config.addinivalue_line("markers", "del_restricted: real Del owner-account gate is active (not bypassed by autouse fixture)")
    # xdist 워커에서만(컨트롤러 · `-n` 없음에는 workerinput 이 없다): 실 Postgres 시험 DB 를 워커마다 따로 쓴다.
    worker = getattr(config, "workerinput", {}).get("workerid")
    url = os.environ.get(_TEST_DB_ENV)
    if worker and url:
        per_worker = worker_database_url(url, worker)
        if per_worker != url:
            try:
                _ensure_database(per_worker)
            except Exception as exc:
                raise pytest.UsageError(f"cannot prepare the per-worker test database for {worker}: {type(exc).__name__}: {exc}") from exc
            os.environ[_TEST_DB_ENV] = per_worker


@pytest.fixture(autouse=True)
def _hermetic_api_auth(monkeypatch, request):
    """일반 시험은 Bearer 를 받는다. 인증 시험은 마커로 HTTP·WS 둘 다 끈다."""
    import httpx
    from starlette.testclient import TestClient

    monkeypatch.setenv("NABLA_API_TOKEN", TEST_API_TOKEN)
    # 이 기계에서 opt-in tailnet 신뢰를 켜 두어도 시험 결과가 갈리지 않는다(D180).
    monkeypatch.delenv("NABLA_TRUST_TAILSCALE", raising=False)
    monkeypatch.delenv("NABLA_TRUST_TAILSCALE_USERS", raising=False)
    # 같은 이유로 사무실 LAN 리스너 설정(LP1)도 셸 환경에 있어 시험을 가르지 않게 한다. LAN 시험은 자기 값을 스스로 심는다.
    # Nabla 계정 로그인(LP2, D482)의 스위치 · 설정 · 공개 출처 · 허용 목록(D505)도 같다 - 이 기계의 `.env` 에 켜져 있어도 시험은 한 사람 모드로 시작하고, 계정 로그인 시험이 자기 값을 심는다.
    for name in ("NABLA_LAN_LISTENER", "NABLA_LAN_MODE", "NABLA_LAN_BIND", "NABLA_LAN_HOSTNAMES", "NABLA_LAN_ORIGINS", "NABLA_LAN_CERT", "NABLA_LAN_KEY",
                 "NABLA_ACCOUNT_LOGIN", "NABLA_SUPABASE_URL", "NABLA_SUPABASE_PUBLISHABLE_KEY", "NABLA_SUPABASE_SERVICE_ROLE_KEY", "NABLA_OWNER_EMAIL", "NABLA_PUBLIC_ORIGIN", "NABLA_ALLOWED_EMAILS"):
        monkeypatch.delenv(name, raising=False)
    # 서버의 자기 주소(`backend/self_address.py`)도 셸에서 물려받지 않는다 - 상주 서버를 가리킬 수 있다. 자기 서버를 띄우는 시험이 그 포트를 스스로 심는다
    monkeypatch.delenv("NABLA_API_BASE", raising=False)
    if request.node.get_closest_marker("no_api_auth"):
        return
    init = TestClient.__init__

    def authenticated_init(self, *args, **kwargs):
        headers = httpx.Headers(kwargs.get("headers") or {})
        headers.setdefault("Authorization", "Bearer " + TEST_API_TOKEN)
        kwargs["headers"] = headers
        init(self, *args, **kwargs)
        if request.node.get_closest_marker("human_api"):
            self.headers.update(_human_headers(self.app.state.api_auth))

    monkeypatch.setattr(TestClient, "__init__", authenticated_init)
    call = httpx.AsyncClient.request

    async def authenticated_request(self, *args, **kwargs):
        if isinstance(self._transport, httpx.ASGITransport):
            headers = httpx.Headers(kwargs.get("headers") or {})
            if request.node.get_closest_marker("human_api") and not kwargs.get("headers") and "authorization" not in self.headers:
                self.headers.update(_human_headers(self._transport.app.state.api_auth))
            if "authorization" not in self.headers:
                headers.setdefault("Authorization", "Bearer " + TEST_API_TOKEN)
            kwargs["headers"] = headers
        return await call(self, *args, **kwargs)

    monkeypatch.setattr(httpx.AsyncClient, "request", authenticated_request)


def _human_headers(store):
    """실제 브라우저 로그인. 토큰 요청은 이 도우미로 사람으로 둔갑시키지 않는다."""
    _, raw = store.login(TEST_API_TOKEN, "pytest human")
    return {"Authorization": "", "Cookie": f"{store.cookie_name}={raw}"}


@pytest.fixture(autouse=True)
def _hermetic_guardrails(monkeypatch, request, _hermetic_session_root):
    """주인의 하드 스톱 가드레일 파일(D610, `config/guardrails.json`)은 실 config 를 읽지 않는다 - 판정이 이 기계의 설정에 따라 갈리지 않게.
    자체 데이터 뿌리를 둔 시험은 그 뿌리의 파일을 쓴다."""
    from backend import guardrails, storage

    sealed = _sealed_repo_roots()
    original = guardrails.path

    def isolated_path():
        chosen = storage.root().resolve()
        return _test_root(request, _hermetic_session_root) / "guardrails-root" / guardrails.FILE_NAME if chosen in sealed else original()

    monkeypatch.setattr(guardrails, "path", isolated_path)
    yield


@pytest.fixture(autouse=True)
def _hermetic_approval_storage(monkeypatch, request, _hermetic_session_root):
    """승인 정책·세션·감사 기록은 실 config 를 읽거나 쓰지 않는다. 자체 임시 뿌리는 그대로 둔다.
    감사 원장의 두 입구(`audit.record` · schema 2 추적 행의 `audit.emit` - 터미널 · 러너 · Task 가 `data_root=storage.root()` 로 부른다)를 같이 돌린다."""
    from backend import api_auth, approval_policy, audit

    audit.flush()
    sealed = _sealed_repo_roots()
    original = api_auth.AuthStore.__init__

    def isolated_init(self, data_root=None):
        chosen = data_root if data_root is not None else api_auth.root()
        if Path(chosen).resolve() in sealed:
            chosen = _test_root(request, _hermetic_session_root) / "approval-auth"
        original(self, chosen)

    monkeypatch.setattr(api_auth.AuthStore, "__init__", isolated_init)
    main = sys.modules.get("backend.main")
    if main is not None:
        fresh_auth = api_auth.AuthStore()
        # Starlette State stores dynamic attributes in `_state` rather than `__dict__`.
        # Patching `_state` directly ensures teardown restores the original `api_auth`
        # reliably across pytest 8 and 9 without leaving `app.state.api_auth` missing.
        state_map = getattr(main.app.state, "_state", None)
        if isinstance(state_map, dict):
            monkeypatch.setitem(state_map, "api_auth", fresh_auth)
        else:
            monkeypatch.setattr(main.app.state, "api_auth", fresh_auth, raising=False)
        # 모듈 수준 앱의 미들웨어도 같은 저장소를 쓴다.
        for middleware in main.app.user_middleware:
            if middleware.cls is api_auth.ApiAuth:
                monkeypatch.setitem(middleware.kwargs, "store", fresh_auth)
        monkeypatch.setattr(main.app, "middleware_stack", None)

    def isolated(write):
        def isolated_write(*args, **kwargs):
            chosen = Path(kwargs.get("data_root") or api_auth.root())
            if chosen.resolve() in sealed:
                kwargs["data_root"] = _test_root(request, _hermetic_session_root) / "audit-root"
            return write(*args, **kwargs)

        return isolated_write

    monkeypatch.setattr(audit, "record", isolated(audit.record))
    monkeypatch.setattr(audit, "emit", isolated(audit.emit))
    original_path = approval_policy.path

    def isolated_policy_path():
        # 정책은 storage.root가 아니라 api_auth.root를 따른다. 한쪽만 패치한 시험도 실 config에 닿지 않는다.
        chosen = api_auth.root()
        return _test_root(request, _hermetic_session_root) / "approval.json" if chosen.resolve() in sealed else original_path()

    monkeypatch.setattr(approval_policy, "path", isolated_policy_path)
    # 동결된 CLI 계약은 정책 none 에서 기존 자동 승인 계약을 검사한다.
    if Path(str(request.node.fspath)).name == "test_cli_contract.py":
        monkeypatch.setattr(approval_policy, "load", lambda: {**approval_policy.DEFAULT, "mode": "none"})
    yield
    # 임시 폴더·monkeypatch를 되돌리기 전에 배경 작성기가 그 시험의 기록을 마친다.
    audit.flush()


@pytest.fixture(autouse=True)
def _hermetic_connection_keys(monkeypatch, request, _hermetic_session_root):
    """연결 열쇠 저장소(`config/connection-keys.json`, D201)는 실 config 를 읽거나 쓰지 않는다. 데이터 뿌리가 이 레포(또는 수집 전에 정해진 뿌리)면
    시험 폴더로 돌리고, 시험이 `NABLA_ROOT` 를 자기 tmp 로 돌렸으면 그 뿌리의 파일을 그대로 쓴다. 뿌리는 부를 때마다 읽는다 — 픽스처를 세운 뒤에
    `NABLA_ROOT` 를 바꾸는 시험도 같은 판정을 받는다."""
    from backend import connection_keys

    sealed = _sealed_repo_roots()
    original = connection_keys.store_path

    def isolated_path():
        path = original()
        if path.parent.parent.resolve() in sealed:
            return _test_root(request, _hermetic_session_root) / "connection-keys-root" / "config" / "connection-keys.json"
        return path

    monkeypatch.setattr(connection_keys, "store_path", isolated_path)


@pytest.fixture(autouse=True)
def _hermetic_connect_store(monkeypatch, request, _hermetic_session_root):
    """Nabla Connect 의 로컬 저장소(`config/connect/` 의 `connect.sqlite` · 열쇠 파일, `connect_store.default_connect_dir`)는 이 레포의 체크아웃에 만들지 않는다.
    뿌리를 안 돌린 lifespan 시험(`create_app()` + `TestClient`)이 그대로 두면 기동이 체크아웃에 저장소를 연다. 데이터 뿌리가 이 레포(또는 수집 전에 정해진 뿌리)면
    시험 폴더로 돌리고, 자기 뿌리를 둔 시험은 그 뿌리의 저장소를 그대로 쓴다(`_hermetic_connection_keys` 와 같은 판정)."""
    from backend import connect_store

    sealed = _sealed_repo_roots()
    original = connect_store.default_connect_dir

    def isolated_dir(data_root=None):
        path = original(data_root)
        if path.parent.parent.resolve() in sealed:
            return _test_root(request, _hermetic_session_root) / "connect-root" / "config" / "connect"
        return path

    monkeypatch.setattr(connect_store, "default_connect_dir", isolated_dir)


@pytest.fixture(autouse=True)
def _hermetic_repository_lock(monkeypatch, request, _hermetic_session_root):
    """Repository 편집 락(`config/repository_bundles/edits.lock`, `repository_edit`)은 이 레포의 체크아웃에 만들지 않는다. 데이터 뿌리를 안 돌린 시험(수백 건 - 로스터 · 팀 · 번들 저장)이
    그대로 두면 모두가 **체크아웃 안의 같은 파일 하나**를 잠근다 - xdist 워커 여럿이 그 파일을 두고 줄을 서고, 첫 사용 때 같은 폴더를 동시에 만든다. 뿌리가 이 레포(또는 수집 전에 정해진 뿌리)면
    시험 폴더의 락으로 돌리고, 시험이 `NABLA_ROOT` 를 자기 tmp 로 돌렸으면 그 뿌리의 락을 그대로 쓴다(락 경로의 검증 자체를 재는 시험이 그렇다)."""
    from backend import repository_edit, storage

    sealed = _sealed_repo_roots()
    original = repository_edit._lock_path

    def isolated_lock_path():
        if storage.root().resolve() not in sealed:
            return original()
        folder = _test_root(request, _hermetic_session_root) / "repository-lock-root" / "config" / "repository_bundles"
        folder.mkdir(parents=True, exist_ok=True)
        return folder / "edits.lock"

    monkeypatch.setattr(repository_edit, "_lock_path", isolated_lock_path)


@pytest.fixture(autouse=True)
def _hermetic_agent_state(monkeypatch, request, _hermetic_session_root):
    from backend import roster, storage

    sealed = _sealed_repo_roots()

    def isolated_state_root():
        root = storage.root()
        if root.resolve() in sealed:
            return _test_root(request, _hermetic_session_root) / "agent-state-root"
        return root

    monkeypatch.setattr(roster, "state_root", isolated_state_root)


@pytest.fixture(autouse=True)
def _hermetic_worktrees(monkeypatch, request, _hermetic_session_root):
    """worktree 원장(`config/worktrees.json` · `worktree-leases.json` · `worktrees.lock`, WP09)은 이 레포의 체크아웃에 만들지 않는다. 기동의
    `worktrees.recover()` 는 원장이 없어도 잠금과 빈 원장을 쓰므로, 데이터 뿌리를 안 돌린 lifespan 시험(`test_ws_origin` 등)이 그대로 두면 체크아웃의
    원장을 다시 쓴다 - 메인 체크아웃이면 상주 서버의 실제 원장이고, 죽은 소유자의 임대를 회수할 수도 있다. 뿌리가 이 레포(또는 수집 전에 정해진 뿌리)면
    시험 폴더의 원장으로 돌리고, 시험이 `NABLA_ROOT` 를 자기 tmp 로 돌렸으면 그 뿌리의 원장을 그대로 쓴다. 돌린 `config` 폴더를 돌려준다."""
    from backend import storage, worktrees

    sealed = _sealed_repo_roots()
    original = worktrees._config
    folder = _test_root(request, _hermetic_session_root) / "worktrees-root" / "config"

    def isolated_config(name):
        if storage.root().resolve() not in sealed:
            return original(name)
        folder.mkdir(parents=True, exist_ok=True)
        return folder / name

    monkeypatch.setattr(worktrees, "_config", isolated_config)
    return folder


# ── Del 의 봉인(`tests/del_harness/seal.py`) ────────────────────────────────────────────────
# Del 의 월간 한도 장부를 시험 폴더로 돌리는 autouse 픽스처 `_hermetic_del_quota` 는 Del 의 시험 자리에 있다. 이름을 이 모듈에 들여와야 pytest 가
# 모든 시험에 건다. Del 이 빠진 판(공개판)에는 그 폴더도 Del 모듈도 없어, 이 import 가 그 이름을 단 `ModuleNotFoundError` 로 끝나고 봉인 없이 지나간다.
# Del 모듈 이름은 이음매의 `DEL_MODULES` 가 정본이다. 그 밖의 오류는 올린다(감추지 않는다).
from backend import design_assistant as _design_assistant  # noqa: E402

try:
    from tests.del_harness.seal import _hermetic_del_quota  # noqa: E402,F401
except ModuleNotFoundError as exc:
    if exc.name not in _design_assistant.DEL_MODULES | {"tests.del_harness", "tests.del_harness.seal"}:
        raise


# ── 앱 비밀의 OS 키링(`backend.app_secrets`) ─────────────────────────────────────────
class _HermeticKeyring:
    """시험용 OS 키링 — 메모리에만 둔다(`fake_keyring` 이 시험마다 새 것을 준다).

    Windows Credential Manager 와 keyring 의 `WinVaultKeyring` 을 흉내 낸다 — 대상 이름은 대소문자를 가리지 않고, 비밀은 UTF-16 으로
    2,560 바이트(`CRED_MAX_CREDENTIAL_BLOB_SIZE`)까지이며, 같은 대상에 다시 쓰면 앞 값을 `<user>@<대상>` 으로 옮겨 남기고, 지우기는 두
    대상을 다 지운다. `broken` 을 켜면 모든 호출이 키링 오류를 낸다. `calls` 에는 (동작, 대상)만 남기고 값은 적지 않는다."""

    hermetic = True
    BLOB_LIMIT = 2560

    def __init__(self):
        self.entries = {}   # 소문자 대상 → (대상, 사용자, 값)
        self.calls = []
        self.broken = False

    def _check(self, op, target):
        self.calls.append((op, target))
        if self.broken:
            from keyring.errors import KeyringError
            raise KeyringError("the hermetic keyring is broken on purpose")

    def _read(self, target):
        return self.entries.get(target.lower())

    def _write(self, target, username, password):
        if len(password.encode("utf-16-le")) > self.BLOB_LIMIT:
            from keyring.errors import PasswordSetError
            raise PasswordSetError("the credential blob is larger than 2560 bytes")
        self.entries[target.lower()] = (target, username, password)

    def get_password(self, service, username):
        self._check("get", service)
        found = self._read(service)
        if not found or (username and found[1] != username):
            found = self._read(f"{username}@{service}")
        return found[2] if found else None

    def set_password(self, service, username, password):
        self._check("set", service)
        if not isinstance(password, str):
            raise TypeError("the password must be a str")
        existing = self._read(service)
        if existing:
            self._write(f"{existing[1]}@{service}", existing[1], existing[2])
        self._write(service, username, password)

    def delete_password(self, service, username):
        self._check("delete", service)
        deleted = False
        for target in (service, f"{username}@{service}"):
            found = self._read(target)
            if found and found[1] == username:
                del self.entries[target.lower()]
                deleted = True
        if not deleted:
            from keyring.errors import PasswordDeleteError
            raise PasswordDeleteError(service)

    def targets(self, contains="nabla"):
        """지금 있는 대상 이름들(정렬) — 값은 돌려주지 않는다."""
        return sorted(t for t, _user, _value in self.entries.values() if contains in t.lower())


def _real_keyring_blocked(*_args, **_kwargs):
    raise AssertionError("hermetic tests: the real OS keyring is never touched (backend.app_secrets uses the hermetic keyring)")


_real_keyring_blocked._nabla_hermetic = True


class _BlockedKeyring:
    """keyring 라이브러리의 전역 백엔드 자리 — 무엇을 부르든 AssertionError. KeyringBackend 를 잇지 않는다(이으면 라이브러리의 백엔드
    목록에 등록된다)."""

    _nabla_hermetic = True
    priority = -1
    get_password = set_password = delete_password = get_credential = staticmethod(_real_keyring_blocked)


# 실제 저장소에 닿는 백엔드 — 읽기 · 쓰기 · 지우기를 막는다(모듈이 없는 플랫폼에서는 건너뛴다).
_REAL_KEYRING_BACKENDS = (
    ("keyring.backends.Windows", ("WinVaultKeyring",)),
    ("keyring.backends.macOS", ("Keyring",)),
    ("keyring.backends.SecretService", ("Keyring",)),
    ("keyring.backends.libsecret", ("Keyring",)),
    ("keyring.backends.kwallet", ("DBusKeyring", "DBusKeyringKWallet4")),
)
_REAL_KEYRING_METHODS = ("get_password", "set_password", "delete_password", "get_credential")
_SEALED_KEYRING_ENV = "keyring.backends.fail.Keyring"


@functools.lru_cache(maxsize=1)
def _real_keyring_classes() -> tuple[type, ...]:
    found: list[type] = []
    for module_name, class_names in _REAL_KEYRING_BACKENDS:
        try:
            module = importlib.import_module(module_name)
        except Exception:
            continue
        for class_name in class_names:
            cls = getattr(module, class_name, None)
            if cls is not None:
                found.append(cls)
    return tuple(found)


@pytest.fixture(autouse=True)
def _hermetic_keyring(monkeypatch, request, _hermetic_session_root):
    """앱 비밀(`backend.app_secrets`)은 실제 OS 키링(Credential Manager · Keychain · Secret Service)을 만지지 않는다 — 네 겹.

    (1) `app_secrets._load_backend` 를 시험마다 새 `_HermeticKeyring` 으로 바꾼다(`fake_keyring` 이 그 객체를 준다).
    (2) keyring 라이브러리의 전역 백엔드를 `_BlockedKeyring` 으로, 실제 백엔드 클래스의 읽기 · 쓰기 · 지우기를 AssertionError 로 바꾼다 —
        (1) 을 비켜 가는 길(직접 `keyring.*` · 백엔드를 손으로 만든 코드)도 실제 저장소에 닿기 전에 빨개진다.
    (3) 자식 프로세스는 `PYTHON_KEYRING_BACKEND=keyring.backends.fail.Keyring` 을 물려받는다 — 허용 목록 밖이라 app_secrets 가 거절한다.
    (4) 잠금 파일(`app_secrets.locks_dir`)은 데이터 뿌리가 이 레포(또는 수집 전에 정해진 뿌리)면 시험 폴더로 돌린다 — 체크아웃에 만들지
        않고 xdist 워커끼리 한 파일을 두고 줄 서지 않게(`_hermetic_repository_lock` 과 같은 까닭). 자기 뿌리를 둔 시험은 그 뿌리의 것을 쓴다.
    """
    import keyring.core

    from backend import app_secrets

    fake = _HermeticKeyring()

    def sealed_backend():
        return fake

    sealed_backend._nabla_hermetic = True
    monkeypatch.setattr(app_secrets, "_load_backend", sealed_backend)
    monkeypatch.setattr(keyring.core, "_keyring_backend", _BlockedKeyring())
    for cls in _real_keyring_classes():
        for method in _REAL_KEYRING_METHODS:
            monkeypatch.setattr(cls, method, _real_keyring_blocked)
    monkeypatch.setenv("PYTHON_KEYRING_BACKEND", _SEALED_KEYRING_ENV)

    sealed = _sealed_repo_roots()
    original_locks_dir = app_secrets.locks_dir

    def isolated_locks_dir(root):
        if Path(root).resolve() in sealed:
            return _test_root(request, _hermetic_session_root) / "app-secrets-root" / "config" / "apps" / "locks"
        return original_locks_dir(root)

    monkeypatch.setattr(app_secrets, "locks_dir", isolated_locks_dir)
    yield fake


@pytest.fixture
def fake_keyring(_hermetic_keyring):
    """이 시험의 가짜 OS 키링 — `app_secrets` 가 지금 쓰는 바로 그 객체다(`targets()` · `entries` · `calls` · `broken`)."""
    return _hermetic_keyring


@pytest.fixture(autouse=True)
def _hermetic_run_approvals(monkeypatch, request):
    """기존 가짜 실행은 사람·실서버를 기다리지 않는다. 승인 시험만 실 정책을 명시해 연다."""
    from backend.executor.team_runner import TeamRunner

    if not request.node.get_closest_marker("approval_tools"):
        monkeypatch.setattr(TeamRunner, "_approval_policy", staticmethod(lambda: {"mode": "none"}))

from backend import aa_bench as _aa_bench  # noqa: E402
from backend import model_discovery  # noqa: E402
from backend import usage as _usage  # noqa: E402

_REAL_MODELS_JSON = _REPO_ROOT / "registry" / "models.json"

# 봉인 전의 진짜 snapshot — 합성 자체를 검사하는 테스트가 `unsealed_usage_snapshot` 으로 꺼낸다.
# 모듈 임포트 시점에 잡아 둬야 한다(픽스처 안에서 읽으면 이미 봉인된 것을 잡는다).
_REAL_USAGE_SNAPSHOT = _usage.snapshot
# 봉인 전의 진짜 동기 갱신 — 갱신 자체를 검사하는 테스트가 `unsealed_aa_refresh` 로 꺼낸다(같은 이유로 임포트 시점에 잡는다).
_REAL_AA_REFRESH = _aa_bench.refresh_if_stale_sync

# 인덱스 DB 테스트의 이름 규칙 — CI 의 Postgres 잡이 `-m db` 로 모은다(2차 감사 V2-S-8). 예전 잡은 파일 목록을 손으로 적어
# `test_db_sync_resilience.py`·`test_alembic_config.py` 를 빠뜨렸다. 이름이 규칙을 따르면 새 파일도 저절로 들어간다.
_DB_TEST_PREFIXES = ("test_db_", "test_alembic_")

# 깔린 도구 - frontend · desktop 의 node_modules(Babel · Vite · unified · parse5 · Playwright)나 구운 frontend/dist - 가 있어야 도는 시험 파일 목록이다.
# CI 는 그 도구를 `Run tests` 뒤에 깐다. 그래서 `Run tests` 는 이 목록(`frontend_tools` 마커)을 빼고 나머지를 `NABLA_REQUIRE_FRONTEND_TOOLS=1` 로 돌리고 -
# node 만 쓰는 시험은 거기서 node 를 못 찾으면 skip 이 아니라 실패다 - 도구를 깐 뒤의 'Frontend governance (node)' 단계가 이 목록을 마커로만 모아 한 번 돌린다(파일 목록 없음).
# node 만 쓰는 파일은 여기 넣지 않는다. 깔린 도구를 찾는 파일이 여기 없으면 `Run tests` 에서 "node_modules 가 없다" 로 실패해 드러난다 - 그때 여기 더한다.
_FRONTEND_TOOLS_TESTS = (
    "tests/governance/test_public_bundle_hygiene.py",
    "tests/governance/test_dev_server_fs.py",
    "tests/governance/test_frontend_runtime_toolchain_parity.py",
    "tests/governance/test_frontend_identifiers.py",
    "tests/governance/test_no_bridge_frames.py",
    "tests/governance/test_app_code_split.py",
    "tests/governance/test_pandoc_dollar_math.py",
    "tests/governance/test_desktop_unit.py",
    "tests/model/test_model_registry_crud.py",
    "tests/surface/test_rail_tooltip_logic.py",
    "tests/surface/test_rail_parts_markup.py",
    "tests/surface/test_session_face_logic.py",
    "tests/governance/test_lan_listener_config.py",
    "tests/surface/test_lan_listener_e2e.py",
    "tests/surface/test_lan_mcp_unreachable.py",
    "tests/surface/test_lan_terminals_e2e.py",
    "tests/governance/test_ui_copy_rules.py",
    "tests/governance/test_technical_copy.py",
    "tests/surface/test_error_boundary_card.py",
    "tests/surface/test_task_facts_markup.py",
    "tests/governance/test_inspector_tips.py",
    "tests/surface/test_mcp_oauth.py",
    "tests/surface/test_design_plan_card_markup.py",
    "tests/surface/test_team_workspace_logic.py",
    "tests/surface/test_team_org_chat_logic.py",
)
_FRONTEND_TOOLS_SET = frozenset(_FRONTEND_TOOLS_TESTS)

# xdist(`-n`)로 워커 여럿에 나눠 돌릴 수 없는 시험 파일 - `serial` 마커가 붙고, CI 는 이것을 뺀 나머지를 병렬로 돌린 뒤 이것만 프로세스 하나로 돌린다(`-m serial`).
# 키는 레포 기준 경로, 값은 직렬이어야 하는 까닭이다(거버넌스가 이유 없는 항목과 없는 파일을 거절한다). 하나 늘 때마다 병렬의 이득이 준다 - 늘리기 전에
# 그 시험을 병렬에서 안전하게 고칠 수 있는지 먼저 본다. 기본은 병렬이다: 새 시험은 아무 표지 없이 워커 어디서나 돌 수 있어야 한다.
_SERIAL_TESTS: dict[str, str] = {
    "tests/governance/test_db_supabase_rls.py":
        "시험 서버(NABLA_TEST_DATABASE_URL)에 서버 전체의 역할(anon · authenticated · service_role · authenticator)을 '없으면 만든다' 로 만들고 권한을 준다 - "
        "워커 둘이 같은 서버에서 동시에 돌면 확인과 생성 사이에서 부딪힌다(DB 이름을 워커마다 나눠도 역할은 서버 하나의 것이다). URL 이 없는 CI 본 잡에서는 건너뛴다",
}
_SERIAL_SET = frozenset(_SERIAL_TESTS)

# 비기능 감사 시험(문구 래칫 · 문서/결정번호/도메인 동기화 · UI 스타일 린트) - `audit` 마커가 붙고,
# 기본 로컬 실행과 CI 에서는 건너뛴다. 필요할 때 `pytest -m audit` 또는 개별 파일 경로로 직접 실행한다.
_AUDIT_TESTS: dict[str, str] = {
    "tests/governance/test_ui_copy_rules.py": "UI 문구 래칫 및 기준선(ui_copy_baseline.json) 검사",
    "tests/governance/test_technical_copy.py": "화면 기술 문구 린트 래칫 검사",
    "tests/governance/test_empty_state_rule.py": "빈 화면 설명 문단 금지 문구 래칫 검사",
    "tests/governance/test_inspector_tips.py": "인스펙터 툴팁 키 표 대조 검사",
    "tests/governance/test_settings_places.py": "화면·가이드 Settings 절 이름 문구 검사",
    "tests/governance/test_contrast_tokens.py": "CSS 색상 대비 토큰 계산 검사",
    "tests/governance/test_design_standard.py": "디자인 표준 문서와 공용 부품 대조 검사",
    "tests/governance/test_ui_foundation.py": "UI 부품 크기 및 클래스 규칙 소스 스캔",
    "tests/governance/test_chat_look_parity.py": "Chat 엔진과 Nabla CSS 색·그림자 대조 검사",
    "tests/governance/test_engine_pill_hooks.py": "엔진 웹 No-pill CSS 훅 선택자 대조 검사",
    "tests/governance/test_domains.py": "docs/domains frontmatter code/status 동기화 검사",
    "tests/governance/test_docs_hygiene.py": "문서 줄번호 앵커 및 README 상태표 동기화 검사",
    "tests/governance/test_decision_refs.py": "코드 주석 D번호와 docs/decisions 대조 검사",
    "tests/governance/test_decisions_index.py": "결정 번호 색인 스크립트 정렬 검사",
    "tests/governance/test_changelog_fragments.py": "changelog.d 조각 파일 형식 검사",
    "tests/governance/test_account_relink_docs.py": "계정 폴더 변경 가이드 문장 중복 검사",
    "tests/governance/test_connect_deploy_docs.py": "Connect D684 결정 문서 검사",
    "tests/governance/test_grok_bot_guide.py": "grok-bot 사용자 가이드 문서 대조 검사",
    "tests/governance/test_remote_chat_docs.py": "원격 Chat D667 결정 문서 검사",
    "tests/governance/test_remote_mcp_guide.py": "remote-mcp 사용자 가이드 문서 대조 검사",
    "tests/governance/test_team_rename_docs.py": "팀 개명 문서 및 호환 표현 대조 검사",
    "tests/governance/test_brand_assets.py": "로고 이미지 자산 원본 대조 검사",
    "tests/governance/test_agent_logos.py": "에이전트 로고 매니페스트 출처·파일 지도 검사",
    "tests/governance/test_agents_surface.py": "Agent Hub 폼 배치 구조 소스 스캔",
    "tests/governance/test_skill_screens.py": "스킬 화면 구조 소스 스캔",
    "tests/governance/test_tab_roles.py": "탭 역할 배치 소스 스캔",
}
_AUDIT_SET = frozenset(_AUDIT_TESTS)

# 파일 수준 마커 - 시험 파일의 경로만으로 정해지고 그 파일의 모든 시험이 받는다. 규칙은 여기 한 곳이다: 아래 두 훅이 같은 표를 읽어
# 마커를 다는 일(`pytest_collection_modifyitems`)과 수집을 좁히는 일(`pytest_ignore_collect`)이 서로 어긋날 수 없다.
# 값은 (파일 이름, 레포 기준 경로)를 받아 그 파일이 마커를 받는지 답한다. 순서가 마커를 다는 순서다.
_FILE_MARKER_RULES = {
    "audit": lambda name, rel: rel in _AUDIT_SET,
    "db": lambda name, rel: name.startswith(_DB_TEST_PREFIXES),
    "frontend_tools": lambda name, rel: rel in _FRONTEND_TOOLS_SET,
    "serial": lambda name, rel: rel in _SERIAL_SET,
}
# 시험이 파일 규칙 밖에서(데코레이터 · pytestmark · 매개변수 마커 · 다른 플러그인) 달고 온 파일 수준 마커의 기록 - 거버넌스가 읽는다.
_FILE_MARKER_AUDIT = pytest.StashKey[dict]()
_MARK_TERM = re.compile(r"(not\s+)?([A-Za-z_]\w*)")


@functools.cache
def _file_markers(path: str) -> tuple[str, ...]:
    """워커가 수집할 때 파일마다 한 번만 경로를 풀고 두 훅과 매개변수별 시험이 같은 판정을 쓴다."""
    file = Path(path)
    try:
        rel = file.resolve().relative_to(_REPO_ROOT).as_posix()
    except ValueError:
        rel = ""
    return tuple(name for name, rule in _FILE_MARKER_RULES.items() if rule(file.name, rel))


@functools.lru_cache(maxsize=None)
def _required_file_markers(markexpr: str) -> frozenset[str]:
    """`-m` 식이 '반드시 달려 있어야 한다' 고 요구하는 파일 수준 마커.

    `a and not b and c` 꼴(괄호 · `or` 없음)에서 `not` 이 안 붙은 항만 센다 - 그런 항은 식 전체가 참이려면 반드시 참이어야 한다.
    그 밖의 식은 아무것도 요구하지 않는 것으로 읽는다(전체를 수집한다). 그래서 같은 식을 괄호로 싸면 좁히지 않은 예전 수집이 그대로 나온다.
    """
    required: set[str] = set()
    for term in re.split(r"\s+and\s+", markexpr.strip()):
        match = _MARK_TERM.fullmatch(term)
        if match is None or match.group(2) in ("and", "or", "not"):
            return frozenset()
        if not match.group(1) and match.group(2) in _FILE_MARKER_RULES:
            required.add(match.group(2))
    return frozenset(required)


@functools.lru_cache(maxsize=None)
def _excluded_file_markers(markexpr: str) -> frozenset[str]:
    """`-m` 식이 '달려 있으면 절대 선택되지 않는다' 고 제외하는 파일 수준 마커.

    `a and not b and not c` 꼴(괄호 · `or` 없음)에서 `not` 이 붙은 파일 수준 마커 항을 센다.
    빈 식(`""`)은 기본 실행이므로 비기능 `audit` 마커 파일을 건너뛴다(직접 파일 경로를 지정한 호출은 pytest 가 이 훅을 부르지 않아 그대로 돈다).
    """
    raw = markexpr.strip()
    if not raw:
        return frozenset({"audit"})
    excluded: set[str] = set()
    for term in re.split(r"\s+and\s+", raw):
        match = _MARK_TERM.fullmatch(term)
        if match is None or match.group(2) in ("and", "or", "not"):
            return frozenset()
        if match.group(1) and match.group(2) in _FILE_MARKER_RULES:
            excluded.add(match.group(2))
    return frozenset(excluded)


def pytest_ignore_collect(collection_path, config):
    """`-m` 식이 요구하거나 제외하는 파일 수준 마커에 따라 불필요한 시험 파일은 아예 읽지 않는다.

    CI 의 `-m frontend_tools`(파일 스물 남짓) · `-m "db and not serial"`(서른 남짓) · `-m audit` 은 물론,
    본 스위트(`not serial and not frontend_tools and not audit`)와 기본 실행(`""`)에서도 제외된 파일은 수집 전에 건너뛴다.
    폴더와 시험 파일이 아닌 것은 건드리지 않고, 명령줄에 직접 적은 파일은 pytest 가 이 훅을 묻지 않는다.
    """
    if collection_path.suffix != ".py" or not collection_path.name.startswith("test_"):
        return None
    markexpr = getattr(config.option, "markexpr", "") or ""
    required = _required_file_markers(markexpr)
    excluded = _excluded_file_markers(markexpr)
    if not required and not excluded:
        return None
    marks = set(_file_markers(str(collection_path)))
    if required and not required.issubset(marks):
        return True
    if excluded and (excluded & marks):
        return True
    return None


def pytest_collection_modifyitems(config, items):
    audit = config.stash.setdefault(_FILE_MARKER_AUDIT, {"items": 0, "stray": []})
    audit["items"] += len(items)
    for item in items:
        declared = _file_markers(str(item.fspath))
        # 표가 주지 않은 파일 수준 마커를 이미 달고 있으면 적어 둔다 - 그런 시험은 전체 수집에서는 골라지고 좁힌 수집에서는 조용히 빠진다.
        stray = {mark.name for mark in item.iter_markers() if mark.name in _FILE_MARKER_RULES and mark.name not in declared}
        if stray:
            audit["stray"].extend((item.nodeid, name) for name in sorted(stray))
        for name in declared:
            item.add_marker(getattr(pytest.mark, name))


def pytest_collection_finish(session):
    _file_markers.cache_clear()


def _sealed_usage_snapshot(refresh: bool = False, **_kwargs) -> dict:   # 실 시그니처의 `cached_only=` 도 받는다(D115 의 build_context 가 쓴다)
    """빈 원장 — 프로바이더가 하나도 없으니 어떤 임계도 넘지 않는다. 모양은 진짜와 같게 둔다."""
    return {"as_of": "2026-01-01T00:00:00", "providers": {},
            "local": {"by_model": {}, "days": []}, "accounts": []}


def _cli_key(entry: dict) -> tuple:
    """CLI 엔트리 식별키 — (id, command, auth_file, cli_model 의 강도 제거 base).

    command 하나로 재면 같은 커맨드를 쓰는 **합성 엔트리**(가용성 단위 테스트가 만드는
    tmp auth_file 짜리 claude/kimi/grok/agy)까지 같이 걸린다. 그 테스트들은 감지 로직
    자체를 검사하므로 봉인 대상이 아니다 — 네 필드를 다 맞춰 실 registry 항목만 고른다.

    cli_model 은 base 로 깎아서 비교한다: enrich_models 가 check_availability 앞에서
    split_submodel_efforts 를 돌려 표시명에 박힌 강도를 떼기 때문에(agy 의
    'Gemini 3.6 Flash (High)' → 'Gemini 3.6 Flash'), 원문 그대로 비교하면 게이트웨이
    엔트리만 조용히 봉인에서 빠진다.
    """
    from backend.single import split_effort_suffix

    cm = entry.get("cli_model")
    base = split_effort_suffix(cm)[0] if isinstance(cm, str) else cm
    return (entry.get("id"), entry.get("command"), entry.get("auth_file"), base)


@functools.lru_cache(maxsize=1)
def _sealed_cli_entries() -> frozenset[tuple]:
    """실 registry 의 CLI 엔트리 식별키 집합."""
    from _models import load_models

    try:
        entries = load_models()          # 카탈로그를 입힌 행 — 내장 끝점의 합성 행(Claude Code → DeepSeek)도 든다
    except (OSError, ValueError):
        return frozenset()
    if not isinstance(entries, list):
        return frozenset()
    return frozenset(
        _cli_key(m) for m in entries
        if isinstance(m, dict) and m.get("interface", "cli") == "cli"
    )


@functools.lru_cache(maxsize=1)
def _sealed_local_probe_urls() -> frozenset[str]:
    """실 registry 의 키 없는 로컬 API 엔트리(`qwen-local` 등)의 `api.base_url` 집합.

    `availability._probe_port` 는 TCP 연결(0.2초 시한)을 여므로, 봉인하지 않으면 `storage.list_models()` 를
    부르는 모든 시험이 이 기계의 Ollama 실행 여부에 좌우되고 닫힌 포트마다 매번 타임아웃을 기다린다.
    """
    from _models import load_models

    try:
        entries = load_models()
    except (OSError, ValueError):
        return frozenset()
    if not isinstance(entries, list):
        return frozenset()
    urls: set[str] = set()
    for m in entries:
        if not isinstance(m, dict) or m.get("interface") != "api":
            continue
        api = m.get("api")
        if isinstance(api, dict) and not api.get("api_key_env") and isinstance(api.get("base_url"), str):
            trimmed = api["base_url"].strip()
            if trimmed:
                urls.add(trimmed)
    return frozenset(urls)


@pytest.fixture(autouse=True)
def _hermetic_cli_availability(monkeypatch):
    """실 registry CLI 엔트리의 **설치·로그인 상태** 밀폐(D31 발견 밀폐와 같은 이유).

    backend/availability._check_cli 는 AgentStatus 의 설치·인증 증거로 판정한다.
    그대로 두면 storage.list_models() 를 부르는 테스트가 **그 순간 PATH 에서 어떤 CLI 가
    보이는지**에 따라 다른 결과를 낸다 — 실제로 claude 미설치 상태에서 오케스트레이터
    블록·nabla 라우터·동적 라우팅 테스트 51개가 통째로 무너졌다(설계 게이트가
    `unavailable_models_in` 에서 전 노드를 반려하고, 라우터는 llm_fallback 으로 강등).
    카탈로그 감지 규칙을 검사하는 테스트는 합성 엔트리를 쓰거나 `shutil.which` 를 직접
    monkeypatch 하므로 여기서 봉인해도 그대로 돈다.

    ⚠️ 변수는 '설치 여부'가 아니라 **PATH 가시성**이다(2026-08-10 실측). 이 머신에서 진짜
    없는 건 claude·kimi 둘뿐이고 agy·hermes 는 `~/.local/bin` 에 깔려 있다. 그래서 비로그인
    셸은 가용 3(codex·grok-cli·deepseek-api), 로그인 셸은 5를 본다. 상시 서비스는 영향이
    없다 — systemd 유닛이 `Environment=PATH=/home/someone/.local/bin:…` 을 명시하므로 백엔드는
    항상 5를 본다. 즉 이 편차는 **테스트 러너처럼 비로그인으로 뜨는 프로세스에만** 나타나고,
    그게 정확히 51건이 터진 조건이었다. "바이너리가 없다"로 적어 두면 다음 사람이 설치를
    확인하다 헛짚는다.

    API 엔트리는 여기서 봉인하지 않는다 — 키 유무는 .env·monkeypatch 로 테스트가 제어하는
    축이고, tests/test_api_keys.py 의 env_root 가 반대 방향 누수(테스트가 심은 가짜 키가
    가용성 테스트로 새는 것)를 이미 막고 있어 전역 봉인은 서로 싸운다. 대신 API 축에
    얹혀 있던 유일한 테스트를 자기 전제를 스스로 만들도록 고쳤다 →
    tests/test_orchestrator_block.py::test_unavailable_model_is_rejected_at_design_time.
    (2026-08-10 확인: 슬롯 7개 키를 전부 채우고 돌려도 1,703 통과.)
    """
    from backend import availability

    from backend import model_catalog

    sealed = _sealed_cli_entries()
    real_check_cli = availability._check_cli

    def _check(entry: dict, agent=None) -> tuple[bool, str]:
        # 어댑터 미구현은 머신 상태가 아니라 코드 사실이라 봉인하지 않는다.
        if _cli_key(entry) in sealed and availability._has_adapter(entry):
            if model_catalog.endpoint_of(entry) is not None:
                # 비-네이티브 끝점 행의 가용성은 설치가 아니라 **키 변수**다 — 키 유무는 시험이 제어하는 축이라 봉인하지 않는다
                if model_catalog.key_present(entry) is False:
                    return False, f"No API key (add {entry['endpoint'].get('api_key_env')} to your .env or in Settings › API keys)"
                return True, "CLI available (custom endpoint)"
            return True, "CLI available"
        return real_check_cli(entry, agent)

    _check.real = real_check_cli          # 봉인 밑의 제품 함수 - 끝점 행의 가용성처럼 **제품 코드**를 재야 하는 시험이 쓴다
    monkeypatch.setattr(availability, "_check_cli", _check)

    sealed_urls = _sealed_local_probe_urls()
    real_probe_port = availability._probe_port

    def _probe(base_url: str) -> bool:
        if isinstance(base_url, str) and base_url.strip() in sealed_urls:
            from backend import local_models

            local_models.parse_url(base_url)
            return False
        return real_probe_port(base_url)

    _probe.real = real_probe_port
    monkeypatch.setattr(availability, "_probe_port", _probe)
    # TTL 캐시(15s)가 테스트 간에 실머신 판정을 나르지 않게 앞뒤로 초기화
    availability.clear_cache()
    yield
    availability.clear_cache()


@pytest.fixture(autouse=True)
def _hermetic_claude_thinking_probe(monkeypatch):
    """Claude 어댑터의 생각 요약 프로브(D646) 밀폐 — 그대로 두면 argv 가 **이 기계의 PATH 에 claude 가 있는지**에 따라 갈린다(이 PC 는 붙고 CI 는 안 붙는다).
    기본은 "받지 않는다" 다. 플래그가 붙는 길을 재는 시험은 이 이름을 다시 바꾼다(`tests/model/test_claude_thinking_display.py`)."""
    from backend.executor.adapters import claude_cli

    monkeypatch.setattr(claude_cli, "accepts_thinking_display", lambda command: False)


@pytest.fixture(autouse=True)
def _hermetic_agy_own_server_probe(monkeypatch):
    """Antigravity 어댑터의 판 프로브(`agy --help`, D799) 밀폐 — 위와 같은 병이다. 그대로 두면 단계에 기억 다리가 붙는지가 이 기계에 agy 가 깔렸는가로 갈린다.
    기본은 "붙일 수 없는 판" 이다. 붙는 길을 재는 시험은 이 이름을 다시 바꾼다(`tests/model/test_antigravity_memory.py`)."""
    from backend.executor.adapters import antigravity_cli

    monkeypatch.setattr(antigravity_cli, "_own_server", lambda command, changed, size: False)


@pytest.fixture(autouse=True)
def _hermetic_model_endpoints(monkeypatch, request, _hermetic_session_root):
    """사용자가 등록한 모델 끝점 파일(`config/model-endpoints.json`) 봉인 — 이 기계에 등록된 끝점이 시험에 새지 않고, 등록을 시험하는 테스트가
    이 기계의 `config/` 에 쓰지 않게 한다. 시험마다 새 빈 경로이고, 카탈로그 캐시도 앞뒤로 비운다. 등록을 시험하는 테스트는
    `model_catalog._user_path()` 가 가리키는 그 경로를 읽는다."""
    from backend import model_catalog

    made: dict[str, Path] = {}

    def sealed_user_path() -> Path:
        if "p" not in made:
            folder = _test_root(request, _hermetic_session_root) / "model-endpoints"
            folder.mkdir(parents=True, exist_ok=True)
            made["p"] = folder / "model-endpoints.json"
        return made["p"]

    monkeypatch.setattr(model_catalog, "_user_path", sealed_user_path)
    model_catalog.clear_cache()
    yield
    model_catalog.clear_cache()


@pytest.fixture(autouse=True)
def _hermetic_model_refresh(monkeypatch):
    """모델 목록 명령 서브프로세스 봉인(S10, 2026-09-08) — `agy models` 를 테스트가 띄우지 않게 한다.

    `model_refresh.refresh_entry` 는 예외를 `reason` 으로 접으므로 봉인된 호출은 바깥 핸들러가 받아 `reason` 이
    "RuntimeError: hermetic tests must not run a vendor list command: …" 로 끝난다(`test_model_refresh` 가 그 문구를 단언) — 이 기계에
    agy 가 깔렸느냐로 테스트가 갈리지 않는다. 검사하는 테스트만 `run=` 인자나 `monkeypatch.setattr(model_refresh,
    "_run_list_command", fake)` 로 다시 연다.
    """
    from backend import model_refresh

    def _sealed(cmd, *, timeout=None):
        raise RuntimeError(f"hermetic tests must not run a vendor list command: {cmd!r}")

    monkeypatch.setattr(model_refresh, "_run_list_command", _sealed)


@pytest.fixture(autouse=True)
def _hermetic_harness_key(monkeypatch):
    """Nabla 가 키를 넘겨 띄우는 하네스(`harness_acp`, D880)의 자격 판정 봉인 - 그대로 두면 개발자의 사용자 환경 변수에 저장된 진짜 키가 시험 안으로 들어오고,
    `~/.dsh` 에 로그인한 기계와 아닌 기계의 답이 갈린다. 재는 시험만 이 두 이음매를 다시 바꾼다(`tests/model/test_harness_acp.py`)."""
    from backend import harness_acp

    monkeypatch.setattr(harness_acp, "_saved_environment", lambda name: None)
    monkeypatch.setattr(harness_acp, "own_home", lambda harness: None)


@pytest.fixture(autouse=True)
def _hermetic_hermes_env_file(monkeypatch, tmp_path_factory):
    """Hermes 프로필의 `.env` 에는 사람의 키가 있다. 어댑터는 거기서 스위치 하나만 보지만(D890), 시험은 시험 폴더 밖의 것을 열지 않는다."""
    from backend.hermes_import import wsl_run

    base, look = tmp_path_factory.getbasetemp(), wsl_run.plugins_on
    monkeypatch.setattr(wsl_run, "plugins_on", lambda home: Path(home).is_relative_to(base) and look(home))


@pytest.fixture(autouse=True)
def _hermetic_harness_inventory(monkeypatch):
    """하네스 인벤토리의 명령 이음매 봉인 — `claude mcp list` 처럼 사용자의 MCP 서버를 띄우는 명령을 시험이 돌리지 않게 한다.

    봉인된 호출은 수집기의 `InventoryError` 로 접혀 구역의 `error` 가 된다. 검사하는 시험만
    `monkeypatch.setattr(context, "run_command", fake)` 로 다시 연다(OpenCode 2 의 연결 확인이 띄우는 서버는 `opencode_cli.own_server`).
    연결 확인 결과 · 설정 캐시도 시험마다 비운다.
    """
    from backend import harness_inventory, opencode_cli
    from backend.harness_inventory import context

    def _sealed(argv, *, env=None, cwd=None, timeout=None):
        raise RuntimeError(f"hermetic tests must not run a harness inventory command: {argv!r}")

    def _sealed_server(command, **_kw):
        raise RuntimeError(f"hermetic tests must not start OpenCode's server: {command!r}")

    monkeypatch.setattr(context, "run_command", _sealed)
    monkeypatch.setattr(opencode_cli, "own_server", _sealed_server)
    harness_inventory._reset_for_tests()
    yield
    harness_inventory._reset_for_tests()


@pytest.fixture(autouse=True)
def _hermetic_auth_probe(monkeypatch):
    """`auth_probe` 서브프로세스 봉인(S7, 2026-09-07) — `agy models`·`grok models` 를 테스트가 띄우지 않게 한다.

    S7 부터 로그인 판정(`availability.login_state`)이 파일보다 프로브를 먼저 묻는다. 봉인이 없으면
    `_logged_in`·`scan`·`_check_cli` 를 지나는 모든 테스트가 "이 기계에 agy 가 깔렸고 로그인됐는가" 로
    갈린다 — 위 `_hermetic_cli_availability` 와 같은 병이다. 봉인된 프로브는 예외를 내고 `auth_probe_state`
    는 그것을 None("못 물어봤다")으로 접으므로 `login_state` 는 `auth_file` 로 떨어진다 — 기존 테스트가
    보는 값은 그대로다. 프로브를 검사하는 테스트만 `monkeypatch.setattr(availability, "_run_auth_probe", fake)`
    로 다시 연다.
    """
    from backend import availability

    def _sealed(cmd, *, timeout=None):
        raise RuntimeError("테스트 밀폐 — auth probe 서브프로세스 차단")

    monkeypatch.setattr(availability, "_run_auth_probe", _sealed)
    availability.clear_cache()
    yield
    availability.clear_cache()


@pytest.fixture(autouse=True)
def _hermetic_account_identity(monkeypatch):
    """공식 로그인 상태 명령(`claude auth status` · `codex login status`, D198) 봉인 — 이 기계의 CLI · 로그인으로 테스트가 갈리지 않게.

    봉인된 명령은 예외를 내고 `accounts.identity.status` 는 그것을 None("못 물어봤다")으로 접는다 — 로그인 판정은 옛 규칙
    (`auth_file` · `auth_probe`), 메일은 프로필 판독으로 떨어져 기존 테스트가 보는 값은 그대로다. 명령을 재는 테스트만
    `monkeypatch.setattr(identity, "_run_status", fake)` 로 다시 연다.
    """
    from backend.accounts import identity

    def _sealed(vendor, exe, folder):
        raise RuntimeError("테스트 밀폐 — 공식 로그인 상태 명령 차단")

    monkeypatch.setattr(identity, "_run_status", _sealed)
    identity.clear_cache()
    yield
    identity.clear_cache()


@pytest.fixture(autouse=True)
def _hermetic_cli_version(monkeypatch):
    """프로브의 `<command> --version` 서브프로세스 봉인(D130, 2026-09-28) — 이 기계에 깔린 CLI 의 판이 기록에 실리지 않게.

    프로브 테스트는 `run_cli` 를 갈아끼워 모델 호출을 흉내 내지만 판 조회는 다른 길(`harness_probe._version_text`)이다 —
    봉인이 없으면 `claude`·`codex` 가 깔린 기계에서만 `last_probe.version` 이 생겨 같은 테스트의 기록이 기계마다 갈린다.
    봉인된 조회는 예외를 내고 `cli_version` 은 그것을 None("못 읽었다")으로 접는다. 판을 검사하는 테스트만
    `monkeypatch.setattr(harness_probe, "_version_text", fake)` 로 다시 연다.
    """
    from backend import harness_probe

    def _sealed(command, env, cwd):
        raise RuntimeError(f"hermetic tests must not run a vendor version command: {command!r}")

    monkeypatch.setattr(harness_probe, "_version_text", _sealed)


@pytest.fixture(autouse=True)
def _hermetic_setup_help(monkeypatch):
    """설치 · 갱신 창이 갱신 전에 읽는 `<CLI> --help` 의 봉인(D519) — 이 기계에 깔린 CLI 의 도움말로 갱신 허락이 갈리지 않게.

    봉인된 읽기는 예외를 낸다. 갱신 길을 지나는 시험만 `monkeypatch.setattr(agent_setup, "_help_text", fake)` 로 다시 연다.
    """
    from backend import agent_setup

    def _sealed(path, env, args=()):
        raise RuntimeError(f"hermetic tests must not run a vendor help command: {path!r}")

    monkeypatch.setattr(agent_setup, "_help_text", _sealed)


@pytest.fixture(autouse=True)
def _hermetic_system_load(monkeypatch, tmp_path_factory):
    """이 PC 의 부하(D559) — 러너가 일꾼을 부르는 노드마다 재므로, 시험마다 CPU 표본을 기다리거나 `nvidia-smi` 를 띄우지 않게 한다. 재는 일을 보는 시험은 `test_system_load.py` 다."""
    from backend import system_load

    monkeypatch.setattr(system_load, "CPU_SAMPLE_S", 0.01)
    monkeypatch.setattr(system_load, "_query_gpus", lambda: None)
    monkeypatch.setattr(system_load, "_gpu_cache", (0.0, None))
    # 시작 문(D568)은 표본기의 값을 읽는다 — 시험이 도는 PC 가 바쁘다고 시험의 run · 터미널이 거절되지 않게 표본기를 끈다. 문을 재는 시험은 `sampler.latest` 를 다시 연다
    monkeypatch.setattr(system_load.Sampler, "start", lambda self: None)
    monkeypatch.setattr(system_load.sampler, "latest", lambda max_age=system_load.FRESH_S: None)
    try:
        room = importlib.import_module("backend.swarm_room")    # 이름 import - 공개판에는 스웜 엔진이 없다(D807)
    except ModuleNotFoundError as exc:
        if exc.name != "backend.swarm_room":
            raise
        return
    # 스웜이 함께 도는 수(D850)는 이 PC 의 메모리와 CPU, 그리고 사람이 계정마다 정한 천장을 따른다 — 시험에서는 언제나 한가한 PC 이고 정한 것이 없다. 사정을 정하는 시험은
    # `_swarm_helpers.Computer` 를 쓴다. 잰 무게도 정한 천장도 이 PC 에 남기지 않는다
    seats, calm = importlib.import_module("backend.executor.swarm_seats"), system_load.Pressure(total=64.0, free=48.0, cpu=5.0, cores=16)
    own = tmp_path_factory.getbasetemp() / "swarm" / uuid.uuid4().hex
    monkeypatch.setattr(room, "_shared", None)
    monkeypatch.setattr(room, "gauge", lambda room: (calm, {}))
    monkeypatch.setattr(room, "weights_file", lambda: own / "weights.json")
    monkeypatch.setattr(seats, "ceilings_file", lambda: own / "accounts.json")


@pytest.fixture(autouse=True)
def _whole_swarm_records(monkeypatch):
    """스웜의 장부는 바뀌었다고 적은 조각의 줄만 새로 짓는다(D851). 적는 것을 빠뜨린 자리가 있으면 파일과 화면에 옛 모습이 남으므로, 시험에서 도는 스웜은 장부를 뜰 때마다 처음부터 지은 것과 견준다."""
    try:
        pages = importlib.import_module("backend.executor.swarm_record").Pages      # 이름 import - 공개판에는 스웜 엔진이 없다(D807)
    except ModuleNotFoundError as exc:
        if exc.name != "backend.executor.swarm_record":
            raise
        yield
        return
    wrong: list[str] = []
    draw = pages.page

    def page(self, head):
        out = draw(self, head)
        kept, whole = [json.loads(row) for row in out.rows], json.loads(json.dumps([item.row() for item in self.ledger.items.values()]))
        wrong.extend(f"{new['id']}: {[k for k in new if new[k] != old.get(k)]}" for old, new in zip(kept, whole) if old != new)
        if len(kept) != len(whole):
            wrong.append(f"{len(kept)} rows for {len(whole)} pieces")
        return out

    monkeypatch.setattr(pages, "page", page)
    yield
    assert not wrong, f"these pieces changed without being marked: {wrong[:5]}"


@pytest.fixture(autouse=True)
def _hermetic_model_discovery(monkeypatch, _hermetic_session_root):
    # codex: 캐시 파일 후보를 비움 → discover_codex() = None (registry 폴백)
    monkeypatch.setattr(model_discovery, "_codex_cache_paths", lambda: [])
    # grok: 캐시 후보(실홈 ~/.grok + 격리홈 grok-home*)를 비움 → discover_grok() = None (registry 폴백)
    monkeypatch.setattr(model_discovery, "_grok_cache_paths", lambda: [])
    # 로그인 프로브가 적어 두는 이름(`note_grok_models`)이 다음 시험의 목록에 얹히지 않게 한다
    monkeypatch.setattr(model_discovery, "_grok_said", [])

    # claude: 네트워크 호출 자체를 차단 → discover_claude() = None (registry 폴백)
    def _no_network():
        raise RuntimeError("테스트 밀폐 — 실네트워크 차단")

    monkeypatch.setattr(model_discovery, "_fetch_claude_models", _no_network)
    # 받은 이름을 남기는 파일 - 저장소의 `runs/` 에 쓰지 않고, 앞 시험이 남긴 이름을 다음 시험이 읽지 않게 한다
    kept = _hermetic_session_root / "claude-models" / f"{uuid.uuid4().hex}.json"
    monkeypatch.setattr(model_discovery, "_claude_kept", lambda: kept)
    # TTL 캐시(monotonic)가 테스트 간 상태를 나르지 않게 앞뒤로 초기화
    model_discovery.clear_cache()
    yield
    model_discovery.clear_cache()


@pytest.fixture(autouse=True)
def _hermetic_usage_snapshot(monkeypatch):
    """사용량 원장 밀폐 — `usage.snapshot()` 이 이 머신의 실제 잔여 쿼터를 읽지 않게 한다.

    `TeamRunner._provider_over_threshold` 가 사전 쿼터 체크로 `usage.snapshot(refresh=False)` 를
    부른다. 봉인이 없으면 **오늘 이 기계의 구독 잔량**이 러너의 모델 선택을 바꾼다 — 실제로
    2026-09-04 Anthropic 쿼터가 마르자 `test_stop_cancels_inflight` 의
    `test_stop_does_not_retry_or_fall_back` 이 깨졌다(첫 시도부터 `proactive_quota` 로 codex 에
    사전 폴백해 `model_fallbacks` 가 비지 않았다). 쿼터가 남아 있는 동안에는 몇 달을 초록으로
    지나가고 사용량 원장이 없는 CI 러너도 초록이라, **크레딧이 마른 날에만** 드러나는 결함이다.

    `_hermetic_model_discovery`(발견)·`_hermetic_cli_availability`(설치·로그인)와 같은 이유의
    같은 층이다 — 셋 다 "이 머신이 어떤 상태냐"를 테스트 결과에서 지운다. 쿼터 임계 시나리오를
    검사하는 테스트는 자기 전제를 스스로 심는다(`tests/model/test_model_fallback.py`·`test_usage.py`).
    """
    from backend import usage

    # 봉인 자리는 원장을 읽는 다섯 함수가 아니라 **`snapshot` 합성**이다. 다섯을 막으면
    # 그 다섯의 판독 규칙을 검사하는 test_usage.py·test_usage_accuracy.py 가 통째로 죽는다
    # (그것들은 tmp 에 가짜 원장을 깔고 리더를 직접 부른다 — 이미 스스로 밀폐돼 있다).
    # 소비자가 보는 문(`snapshot`)만 닫으면 봉인이 필요한 곳만 정확히 닫힌다.
    monkeypatch.setattr(usage, "snapshot", _sealed_usage_snapshot)
    # 모듈 TTL 캐시가 봉인 전에 읽은 실측값을 테스트 사이로 나르지 않게 앞뒤로 비운다
    usage._cache.clear()
    monkeypatch.setattr(usage, "_codex_account_pushed", {})
    # 기본 계정의 어댑터 push 캐시(`_codex_pushed`)도 같은 층이다. `update_codex_rate_limits` 가 `global` 로 직접 대입해 되돌려 줄 곳이 없으니, 앞선
    # 시험이 어댑터를 거쳐 밀어 넣은 실측이 뒤의 `codex_usage()` 까지 남는다 - push 가 파일 스캔보다 새것이면 루트를 tmp 로 막아도 push 가 이긴다.
    # 2026-10-18 main CI 에서 `test_usage.py` 의 codex 시험 셋이 이 기계의 plan "pro" · 37% 를 받아 빨개졌다.
    monkeypatch.setattr(usage, "_codex_pushed", None)
    monkeypatch.setattr(usage, "_claude_feed", None)
    monkeypatch.setattr(usage, "_claude_oauth", None)
    monkeypatch.setattr(usage, "_claude_cache_stamp", None)
    monkeypatch.setattr(usage, "_engine_claude_usage", {})
    monkeypatch.setattr(usage, "_engine_claude_read_at", (None, 0.0))
    monkeypatch.setattr(usage, "_claude_sign_in_at", None)
    monkeypatch.setattr(usage, "_rate_limit_streaks", {})
    monkeypatch.setattr(usage, "_rate_limit_pacing", {})
    monkeypatch.setattr(usage, "_failure_backoff", {})
    from backend import chat_engine_supervisor, storage

    monkeypatch.delenv(chat_engine_supervisor.HOME_ENV, raising=False)
    sealed_roots = _sealed_repo_roots()
    orig_ce_store = usage._chat_engines_store_path

    def _sealed_engine_settings_paths() -> list[Path]:
        env_home = (os.environ.get(chat_engine_supervisor.HOME_ENV) or "").strip()
        if env_home:
            return [Path(env_home) / "userdata" / "settings.json"]
        cur = storage.root()
        if cur.resolve() not in sealed_roots and cur.name.lower() == "data":
            return [cur.parent / "engine" / "userdata" / "settings.json"]
        return []

    def _sealed_chat_engines_store_path():
        if storage.root().resolve() in sealed_roots:
            return None
        return orig_ce_store()

    monkeypatch.setattr(usage, "_engine_settings_paths", _sealed_engine_settings_paths)
    monkeypatch.setattr(usage, "_chat_engines_store_path", _sealed_chat_engines_store_path)
    yield
    usage._cache.clear()
    usage._failure_backoff.clear()


from backend import agent_catalog as _agent_catalog
_REAL_WSL_DISTROS = _agent_catalog.wsl_distros


@pytest.fixture(autouse=True)
def _hermetic_agent_catalog(monkeypatch):
    """카탈로그 읽기가 실 WSL을 깨우지 않게 봉인한다. 개별 테스트만 가짜 탐지를 심는다. 이 PC 에 WSL 이 깔렸는지(레지스트리)도 읽지 않는다 -
    배포판을 꾸미는 시험이 WSL 없는 PC 에서만 빈 목록을 받지 않게."""
    monkeypatch.setattr(_agent_catalog.hostpath, "no_wsl_distro", lambda: False)
    monkeypatch.setattr(_agent_catalog, "wsl_distros", list)
    monkeypatch.setattr(_agent_catalog, "_SCAN_CACHE", None)


@pytest.fixture(autouse=True)
def _hermetic_path_names(monkeypatch):
    """PATH 폴더의 이름 읽기(`hostpath.which` 의 지름길)를 끈다 - 이 기계의 PATH 에는 `~/.codex` 로 이어진 폴더도 있어 시험이 실제 홈을 열게 된다. 답은
    `shutil.which` 와 같으므로 그쪽으로 묻는다. 지름길 자체는 `tests/model/test_connection_read_cost.py` 가 제 폴더로 잰다."""
    monkeypatch.setattr(_agent_catalog.hostpath, "_WHICH", None)


@pytest.fixture
def unsealed_wsl_distros(monkeypatch, _hermetic_agent_catalog):
    monkeypatch.setattr(_agent_catalog, "wsl_distros", _REAL_WSL_DISTROS)


@pytest.fixture
def unsealed_usage_snapshot(monkeypatch, _hermetic_usage_snapshot):
    """`snapshot` 합성 자체(프로바이더 호출·TTL 캐시)를 검사하는 테스트만 봉인을 다시 연다.

    `_hermetic_usage_snapshot` 을 인자로 받아 **그 뒤에** 돌게 만든다 — 순서가 뒤집히면
    autouse 봉인이 이 복원을 덮는다. 부르는 쪽은 프로바이더 다섯을 자기가 심어야 한다.
    """
    from backend import usage

    monkeypatch.setattr(usage, "snapshot", _REAL_USAGE_SNAPSHOT)
    # `usage._provider` 는 NABLA_MOCK 이면 프로바이더 함수를 안 부른다(mock 인스턴스 봉인). 셸에 그 값이 남아 있어도 합성 자체를
    # 재는 테스트가 갈리지 않게 지운다 — 봉인을 시험하는 테스트는 자기가 다시 세운다.
    monkeypatch.delenv("NABLA_MOCK", raising=False)
    return usage


def _sealed_aa_refresh(max_age: float = 0.0, *, now=None) -> dict:
    """AA 를 부르지도 표식을 쓰지도 않는다 — 캐시 나이만 알려 준다(도구가 읽는 모양은 진짜와 같게 둔다)."""
    return {"status": "sealed", **_aa_bench.cache_status(now)}


@pytest.fixture(autouse=True)
def _hermetic_aa_refresh(monkeypatch):
    """설계 도구의 AA 동기 갱신 밀폐 — 개발자의 셸에 `AA_API_KEY` 가 있고 캐시가 낡았을 때 테스트가 실제 AA 를 부르거나
    실제 `runs/cache` 에 시도 표식을 쓰지 않게 한다. 키를 지우고 갱신 함수를 캐시 나이만 보는 것으로 바꾼다.
    키의 다른 이름(`ARTIFICIAL_ANALYSIS_API_KEY`)도 같이 지운다 — 읽는 쪽은 `aa_bench.KEY_NAMES` 를 다 본다.
    갱신 자체를 검사하는 테스트는 `unsealed_aa_refresh` 로 진짜를 되찾고 키와 전송을 스스로 심는다.
    """
    for key_name in _aa_bench.KEY_NAMES:
        monkeypatch.delenv(key_name, raising=False)
    monkeypatch.setattr(_aa_bench, "refresh_if_stale_sync", _sealed_aa_refresh)


@pytest.fixture(autouse=True)
def _hermetic_seed_dir(monkeypatch):
    """설치본 씨앗(D147) 밀폐 — 개발자의 셸에 `NABLA_SEED_DIR` 가 있으면 시험이 띄우는 앱의 lifespan 이 그 씨앗으로 뿌리를
    병합하려 든다. 씨앗을 시험하는 테스트는 스스로 심는다."""
    monkeypatch.delenv("NABLA_SEED_DIR", raising=False)


def _sealed_registry_read(*_args, **_kwargs):
    raise RuntimeError("hermetic tests must not read the Windows registry")


def _sealed_login_shell(*_args, **_kwargs):
    raise RuntimeError("hermetic tests must not run this computer's login shell")


@pytest.fixture(autouse=True)
def _hermetic_path_refresh(monkeypatch):
    """저장된 PATH 다시 읽기(S19) 밀폐 — 시험이 이 기계의 레지스트리(시스템 · 사용자 Environment 키)로 자기 PATH 를 바꾸지 않게 한다.

    다시 읽기는 셸이 `NABLA_PATH_REFRESH=1` 을 줄 때만 돈다. 개발자의 셸(설치본 터미널에서 연 셸 등)에 그 이름이 있으면 `scan` ·
    Setup 띠 · 셸 터미널 · lifespan 을 지나는 시험이 실레지스트리를 읽고 `os.environ["PATH"]` 를 고친다 — 그래서 스위치를 지우고
    리더와 그 밑의 레지스트리 I/O 를 부르면 던지는 함수로 바꾼다. 다시 읽기를 시험하는 테스트만 스위치와 가짜 리더를 스스로 심는다
    (`refresh_path(read=…)` 또는 `monkeypatch.setattr(hostpath, "read_persisted_path", fake)`). 아는 설치 폴더도 비운다 - 이 PC 에 깔린 CLI 가 시험의
    PATH 에 들어오지 않는다."""
    from backend import hostpath

    monkeypatch.delenv(hostpath.PATH_REFRESH_ENV, raising=False)
    monkeypatch.setattr(hostpath, "read_persisted_path", _sealed_registry_read)
    monkeypatch.setattr(hostpath, "_read_environment_keys", _sealed_registry_read)
    monkeypatch.setattr(hostpath, "_login_shell_output", _sealed_login_shell)      # macOS 의 저장된 PATH 는 로그인 셸이 답한다(D832)
    monkeypatch.setattr(hostpath, "_WINDOWS_FOLDERS", ())
    monkeypatch.setattr(hostpath, "_KNOWN_FOLDERS", ())


@pytest.fixture
def unsealed_aa_refresh(monkeypatch, _hermetic_aa_refresh):
    """`refresh_if_stale_sync` 자체를 검사하는 테스트만 봉인을 다시 연다 — 봉인 **뒤에** 돌게 `_hermetic_aa_refresh` 를 인자로 받는다."""
    monkeypatch.setattr(_aa_bench, "refresh_if_stale_sync", _REAL_AA_REFRESH)
    return _aa_bench


@pytest.fixture(autouse=True)
def _hermetic_kimi_isolated_creds(monkeypatch):
    """kimi 계정 쿼터 밀폐 — kimi_account() 는 실홈뿐 아니라 Nabla 격리홈
    (.cli-home/kimi-code-home*)의 크레덴셜도 후보로 본다(토큰 회전 대응, usage.py 주석).
    그대로 두면 `_kimi_creds_path` 만 patch 한 기존 테스트가 이 머신의 실제 격리홈
    크레덴셜을 집어 결과가 설치 상태에 좌우된다. 기본으로 막고, 필요한 테스트만 다시 연다."""
    from backend import usage

    monkeypatch.setattr(usage, "_kimi_extra_creds_paths", list)


@pytest.fixture(autouse=True)
def _hermetic_usage_accounts(monkeypatch, tmp_path_factory):
    """계정별 사용량 밀폐 — Settings 의 추가 계정 파일(`config/usage_accounts.json`)과 기본 계정의 메일을 읽는 프로필
    (`~/.claude.json` · `~/.codex/auth.json` · kimi 자격)을 이 기계에서 읽지 않는다. 봉인 없이 `unsealed_usage_snapshot` 을 여는
    테스트가 이 기계의 메일 · 추가 계정을 응답에 싣고, 추가 계정이 있으면 그 자격으로 Anthropic 을 부른다. 계정을 시험하는 테스트는
    두 함수를 자기 tmp 로 다시 심는다. 폴더는 처음 부를 때만 만든다(대부분의 테스트는 안 부른다)."""
    from backend import usage

    made: dict[str, Path] = {}

    def sealed_path() -> Path:
        if "p" not in made:
            made["p"] = tmp_path_factory.mktemp("usage-accounts") / "usage_accounts.json"
        return made["p"]

    monkeypatch.setattr(usage, "_accounts_config_path", sealed_path)
    monkeypatch.setattr(usage, "_identity_sources", dict)
    monkeypatch.setattr(usage, "_default_source_overrides", dict)
    monkeypatch.setattr(usage, "_fetch_kimi_profile_email", lambda token: None)
    from backend import agent_identity

    def no_identity_cli(*args, **kwargs):
        raise RuntimeError("hermetic tests must not run an account identity command")

    monkeypatch.setattr(agent_identity, "run_sync", no_identity_cli)
    from backend import usage_sources
    monkeypatch.setattr(usage_sources, "credential_paths", lambda vendor: [])


@pytest.fixture(autouse=True)
def _hermetic_ui_prefs(monkeypatch, tmp_path_factory):
    """화면 취향 밀폐 — 판 선택(`config/ui.json`)을 이 레포에서 읽지도 쓰지도 않는다. 설정 테스트는 흔히 `registry_dir` 만 tmp 로
    돌리는데 취향 파일은 `root()` 아래라, 봉인이 없으면 그런 테스트의 PUT 이 개발자의 실제 판 선택을 덮는다. `NABLA_ROOT` 를 tmp 로
    돌린 테스트는 그 뿌리의 파일을 그대로 쓴다. 폴더는 처음 부를 때만 만든다."""
    from backend import storage

    real_root, orig = storage.root(), storage._ui_prefs_path
    made: dict[str, Path] = {}

    def sealed_path() -> Path:
        if storage.root() != real_root:
            return orig()
        if "p" not in made:
            made["p"] = tmp_path_factory.mktemp("ui-prefs") / "ui.json"
        return made["p"]

    monkeypatch.setattr(storage, "_ui_prefs_path", sealed_path)


@pytest.fixture(autouse=True)
def _hermetic_memory_db(monkeypatch, tmp_path_factory):
    """기억 저장소 밀폐(D175 — 기본 저장소가 데이터 뿌리의 SQLite 파일 `memory/memory.db` 라 설정 없이 켜진다). **시험의 기본은 기억
    꺼짐이다** — 기억의 엔진(`database.engine`)이 `MemoryUnavailable` 을 던지므로 러너는 꾸러미 · 기억 다리 없이 돈다(DB 가 없으면 기억도 없던
    예전 스위트와 같다). 켜 두면 러너가 노드마다 다른 스레드에서 기억을 읽어 병렬 노드의 실행 순서가 흔들린다(엔진 시험이 순서를 잰다).
    기억을 시험하는 쪽은 `memory_on`(`tests/memory` 의 `memdb` 가 쓴다)으로 켠다. 켠 시험이 뿌리를 돌리지 않았으면 레포 체크아웃이 아니라
    자기만의 빈 파일(마이그레이션을 마친 견본의 사본)을 받고 Inbox 는 비었다고 본다. 셸의 임베딩 제공자 설정은 지운다 — 남으면 실제
    끝점(Ollama · OpenAI)을 부른다. `NABLA_ROOT` 를 tmp 로 돌린 테스트는 그 뿌리의 파일과 Inbox 를 그대로 쓴다."""
    import threading

    from backend import storage, tasks
    from backend.memory import database, embeddings
    from backend.memory import settings as memory_settings
    from backend.memory import store as memory_store
    from backend.memory.models import MemoryUnavailable

    for name in (embeddings.ENV_PROVIDER, embeddings.ENV_MODEL, embeddings.ENV_BASE_URL, embeddings.ENV_KEY_ENV,
                 embeddings.SETTINGS_KEY_ENV):
        monkeypatch.delenv(name, raising=False)
    from _memory_template import fresh_memory_db

    real_root, orig_path, orig_inbox = storage.root(), database.local_path, memory_store._closed_inbox_tasks
    orig_cfg = embeddings._config_path
    orig_settings = memory_settings._path
    real_tasks = tasks.tasks_dir()
    made: dict[str, Path] = {}
    lock = threading.Lock()

    def sealed_engine():
        raise MemoryUnavailable("Memory is off in tests; request the memory_on fixture")

    sealed_engine.original = database.engine                # `memory_on` 이 되돌린다

    def sealed_path() -> Path:
        if storage.root() != real_root:
            return orig_path()
        with lock:                           # 러너는 노드마다 다른 스레드에서 처음 부른다 — 파일은 시험마다 하나
            if "p" not in made:              # 처음 쓰일 때만 — 시험마다 따로인 빈 파일(시험끼리 기억이 새지 않는다)
                made["p"] = fresh_memory_db(tmp_path_factory, tmp_path_factory.mktemp("memory-db"))
            return made["p"]

    def sealed_cfg_path() -> Path:
        if storage.root() != real_root:
            return orig_cfg()
        with lock:
            if "cfg" not in made:
                made["cfg"] = tmp_path_factory.mktemp("memory-embeddings") / "config" / "memory-embeddings.json"
            return made["cfg"]

    def sealed_settings_path() -> Path:
        # 고급 계층 설정(D544)도 같다 — 체크아웃의 실제 설정이 시험의 계층을 켜지 못하게
        if storage.root() != real_root:
            return orig_settings()
        with lock:
            if "settings" not in made:
                made["settings"] = tmp_path_factory.mktemp("memory-settings") / "config" / "memory-settings.json"
            return made["settings"]

    def sealed_inbox():
        # 뿌리나 Inbox 폴더(`tasks.tasks_dir`)를 시험 폴더로 돌린 테스트는 그 Inbox 를 읽는다 — 실제 자리일 때만 비었다고 본다
        return orig_inbox() if (storage.root() != real_root or tasks.tasks_dir() != real_tasks) else ({}, set())

    monkeypatch.setattr(database, "engine", sealed_engine)
    monkeypatch.setattr(database, "local_path", sealed_path)
    monkeypatch.setattr(embeddings, "_config_path", sealed_cfg_path)
    monkeypatch.setattr(memory_settings, "_path", sealed_settings_path)
    monkeypatch.setattr(memory_store, "_closed_inbox_tasks", sealed_inbox)


@pytest.fixture
def memory_on(monkeypatch, _hermetic_memory_db):
    """기억을 켠다 — 봉인(`_hermetic_memory_db`)이 막은 기억의 엔진을 되돌린다. 파일 자리 · Inbox · 제공자 봉인은 그대로다.

    끝나면 연 파일을 닫는다. 통과한 시험의 `tmp_path` 는 바로 지워지고 이름 앞 30자가 같은 다음 시험이 그 폴더 이름을 다시 받는데, 리눅스에서는 지운 파일도
    열린 연결로 읽혀서 앞 시험의 기억이 다음 시험에 보인다."""
    from backend.memory import database
    from backend.memory import store as memory_store

    monkeypatch.setattr(database, "engine", getattr(database.engine, "original", database.engine))
    monkeypatch.setattr(memory_store, "_store", None)
    database.reset()
    yield
    database.reset()


@pytest.fixture(autouse=True)
def _hermetic_agent_accounts(monkeypatch, tmp_path_factory):
    """로컬 계정 등록을 실 config에서 읽거나 덮지 않는다. 명시적 tmp 뿌리는 그대로 쓴다."""
    from backend import storage
    from backend.accounts import store
    real_root, original = storage.root(), store.directory
    made = {}
    def directory():
        if storage.root() != real_root:
            return original()
        if "p" not in made:
            made["p"] = tmp_path_factory.mktemp("agent-accounts")
        return made["p"]
    monkeypatch.setattr(store, "directory", directory)


@pytest.fixture(autouse=True)
def _hermetic_spend(monkeypatch, tmp_path_factory):
    """종량 비용 장부 · 승인 · 정책(`config/spend*`)을 실 config 에 쓰지 않는다(Nebula N1 design §6.5). 명시적 tmp 뿌리를 둔 시험은 그 뿌리를 쓴다.
    장부는 줄을 증분으로 접어 캐시하므로 시험마다 캐시를 비운다."""
    from backend import spend_gate, spend_ledger, storage

    real_root, made = storage.root(), {}

    def root():
        if storage.root() != real_root:
            return storage.root()
        if "p" not in made:
            made["p"] = tmp_path_factory.mktemp("spend-root")
        return made["p"]

    monkeypatch.setattr(spend_ledger, "spend_dir", lambda: root() / "config" / "spend")
    monkeypatch.setattr(spend_ledger, "policy_path", lambda: root() / "config" / "spend_policy.json")
    spend_ledger.reset_caches()
    yield
    spend_ledger.reset_caches()
    spend_gate.bind_app(None)


@pytest.fixture(autouse=True)
def _hermetic_spend_gate(monkeypatch, request):
    """종량 비용 문(Nebula N1 design §6, HARD RULE)은 제품에서 늘 켜져 있지만 **시험의 기본은 가만히 있다**(`_hermetic_memory_db` 와 같은 모양 - 제품은 켜짐, 시험은 꺼짐, 재는 시험이 켠다).
    기존 시험은 `lambda entry: MockAdapter(entry)` 같은 지역 어댑터 공장을 앱에 꽂거나 벤더 CLI 행(`claude-code` · `codex` …)으로 run 을 시작하고 프로브를 돌린다 - 실제 앱에서 그 행은 "모르는 것은 종량이다" 라
    상한을 못 구해 거절되므로, 문이 깨어 있으면 문과 상관없는 백 건 넘는 시험이 빨개진다. 그래서 봉인은 넷이다: (1) `spend_gate.inert()` 를 참으로 바꾼다(Task 문 · 노드 대화 · 승인 목록이 이 판정을 읽는다).
    (2) `spend_gate.non_spending_factory` 도 참으로 바꾼다 - 시작 문은 환경 변수가 아니라 **그 호출이 쓰는 공장의 자기 선언**으로만 면제하므로(2회차 리뷰 P0) 시험의 지역 공장(선언이 없다)이 지나가려면
    시험의 공장은 전부 대역이라는 사실을 이 읽기가 말해야 한다. (3) 종량 임베딩 제공자의 소스 닫힘(`embeddings.CLOSE_PAID_PROVIDERS`)을 끈다. (4) 두 진단(모델 연결 시험 · Agents 의 Probe)은 환경 변수를
    읽지 않으므로(실제 어댑터를 직접 만들어 부르는 길이라 mock 이어도 문을 비킬 수 없다) 라우트의 이음매(`registry_api.COST_DOOR` · `harness_probe.COST_DOOR`)를 끈다.
    문을 재는 시험은 마커 `spend_gate`(파일은 `pytestmark`)로 진짜 문을 되돌린다 - 켠 시험은 mock 인스턴스에서도 Task 문 · 노드 대화를 켜려면 `NABLA_SPEND_GATE=on` 을 스스로 두고,
    시작 문은 시험이 꽂은 공장이 `spends_money = False` 를 밝히지 않는 한 늘 깨어 있다. `tests/governance/test_hermetic_seals.py` 가 이 봉인을 잰다."""
    from backend import harness_probe, registry_api, spend_gate
    from backend.memory import embeddings

    if request.node.get_closest_marker("spend_gate") is None:
        monkeypatch.setattr(spend_gate, "inert", lambda: True)
        monkeypatch.setattr(spend_gate, "non_spending_factory", lambda factory: True)
        monkeypatch.setattr(embeddings, "CLOSE_PAID_PROVIDERS", False)
        monkeypatch.setattr(registry_api, "COST_DOOR", None)
        monkeypatch.setattr(harness_probe, "COST_DOOR", None)


@pytest.fixture(autouse=True)
def _hermetic_start_approval(monkeypatch, request):
    """바깥(MCP) 연결이 맡긴 Task 의 시작 승인(D551)은 제품에서 늘 켜져 있지만 **시험의 기본은 꺼져 있다**(`_hermetic_spend_gate` 와 같은 모양 - 제품은 켜짐, 시험은 꺼짐,
    재는 시험이 켠다). 기존 시험 수백 곳이 위임하는 순간 run 이 시작되는 것을 전제로 승인 뒤의 시작 배관(범위 · 폴더 · 비용 · run 시작 · 결과 따라 적기)을 잰다 - 그 배관은
    사람의 승인 뒤에도 한 글자도 다르지 않다. 문 자체(대기 · 세션 전용 승인 · 거절 · 만료 · 상한 · MCP 의 `pending_approval`)는 마커 `start_approval` 을 단 시험이
    제품의 값으로 잰다(`tests/surface/test_task_start_approval.py`). `tests/governance/test_hermetic_seals.py` 가 이 봉인을 잰다."""
    from backend import tasks

    if request.node.get_closest_marker("start_approval") is None:
        monkeypatch.setattr(tasks, "START_APPROVAL", False)


@pytest.fixture(autouse=True)
def _hermetic_app_settings(monkeypatch):
    """실설치 registry/settings.json 쓰기 차단 — 그리고 **읽기도** 기본값으로(감사 T-5).

    CLI 헬퍼(_apply_agent·_apply_model)는 고른 모드를 **즉시 저장**한다(D77 채팅 기본값
    단일 출처). registry_dir 을 tmp 로 돌리지 않은 테스트가 그걸 부르면 사용자의 실제
    채팅 기본값이 테스트 값으로 덮인다 — 실제로 한 번 delta 로 덮였다(테스트가
    사용자 상태를 바꾸면 그건 테스트가 아니라 부작용이다).

    읽기도 같은 병이다. 러너(`_load_fallback_settings`)·플랫폼 어시스턴트(`pinned_executor`)·`GET /api/settings` 가
    실파일을 읽으면 사용자가 화면에서 고정한 실행체·폴백 설정이 테스트 결과를 가른다(추적되는 파일이 Del 을 Codex 구독의
    gpt-6-luna 로 고정한다). 실 registry 를 보는 동안은 기본값을 돌려준다.
    registry_dir 이 tmp 를 가리키는 동안(iso 픽스처)은 그대로 통과시켜 읽기·저장 로직 자체는
    계속 검증된다.

    사용량 폴링(S19)도 같은 층이다 — 예열 루프가 읽는 `usage_poll_choice` 는 실 registry 를 보는 동안 기본값(켬)이고, 개발자의
    셸에 있는 `NABLA_USAGE_POLL`(미리보기 인스턴스를 띄운 셸 등)은 지운다. 그 env 는 설정보다 세서 `GET /api/settings` 의
    `usage_poll_forced` 와 앱을 띄우는 시험의 폴링을 바꾼다. 폴링을 시험하는 테스트는 env 와 tmp 설정을 스스로 심는다."""
    from backend import storage

    real, orig_save, orig_read = storage.registry_dir(), storage.save_app_settings, storage.app_settings
    orig_choice = storage.usage_poll_choice
    orig_interval_choice = storage.usage_poll_interval_choice
    orig_sources_choice = storage.sources_refresh_choice

    def _read():
        if storage.registry_dir() == real:  # 실파일 — 사용자 설정 대신 기본값
            return storage._merge_settings(None)
        return orig_read()

    def _guard(cfg: dict):
        if storage.registry_dir() == real:  # 실파일 — 쓰지 않고 (봉인된) 현재 설정만 돌려준다
            return {**_read(), **storage.ui_prefs()}
        return orig_save(cfg)

    def _choice():
        if storage.registry_dir() == real:  # 실파일 — 사용자의 선택 대신 기본값
            return storage._merge_settings(None)["usage_poll"]
        return orig_choice()

    def _interval_choice():
        if storage.registry_dir() == real:  # 실파일 — 사용자의 선택 대신 기본값
            return storage._merge_settings(None)["usage_poll_interval_s"]
        return orig_interval_choice()

    def _sources_choice():
        if storage.registry_dir() == real:
            return storage._merge_settings(None)["refresh_sources_daily"]
        return orig_sources_choice()

    monkeypatch.setattr(storage, "app_settings", _read)
    monkeypatch.setattr(storage, "save_app_settings", _guard)
    monkeypatch.setattr(storage, "usage_poll_choice", _choice)
    monkeypatch.setattr(storage, "usage_poll_interval_choice", _interval_choice)
    monkeypatch.setattr(storage, "sources_refresh_choice", _sources_choice)
    monkeypatch.delenv(storage.USAGE_POLL_ENV, raising=False)
    monkeypatch.delenv(storage.USAGE_POLL_INTERVAL_ENV, raising=False)
    monkeypatch.delenv(storage.SOURCES_REFRESH_ENV, raising=False)


@pytest.fixture(scope="session")
def _cli_home_session_root():
    """세션 하나의 CLI 격리 홈 뿌리 — 끝나면 지운다."""
    d = Path(tempfile.mkdtemp(prefix="nabla-cli-home-"))
    yield d
    shutil.rmtree(d, ignore_errors=True)       # 링크(codex auth.json → 실홈)는 따라가지 않는다(isolation._share_file)


@pytest.fixture(autouse=True)
def _hermetic_cli_home(monkeypatch, _cli_home_session_root):
    """CLI 격리 홈(`NABLA_CLI_HOME`)을 세션 tmp 로 봉인한다.

    기본값은 **레포의** `.cli-home` 이다(`isolation.cli_home_root`). 어댑터를 만드는 테스트(`test_effort_axes`·
    `test_single_model` …)가 거기에 격리 설정을 만들면서 `isolated_claude_config` 가 **실제 Claude 자격증명을
    복사**했다 — worktree 마다 `.cli-home/claude/.credentials.json` 사본이 생겼다(어댑터 감사 인계). 세션이 끝나면
    지우는 tmp 로 돌린다. 자기 격리 홈을 검사하는 테스트는 여전히 `monkeypatch.setenv("NABLA_CLI_HOME", …)` 로 덮는다.
    """
    monkeypatch.setenv("NABLA_CLI_HOME", str(_cli_home_session_root))


@pytest.fixture(autouse=True)
def _hermetic_cli_profile_env(monkeypatch):
    """부모의 벤더 홈이 테스트의 Path.home 봉인을 우회하지 않게 한다. env 선택을 재는 시험은 자기 tmp로 다시 심는다."""
    for name in ("CLAUDE_CONFIG_DIR", "CODEX_HOME", "KIMI_CODE_HOME"):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture(autouse=True)
def _hermetic_installed_skills(monkeypatch):
    """시험이 진짜 사용자 홈의 CLI 스킬 폴더를 읽지 않게 한다. `Path.home` 을 임시 폴더로 바꾸거나 `home` 인자를 주면 그대로 읽는다."""
    from backend import optional_modules

    if not optional_modules.present("backend.installed_skills"):
        return
    from backend import installed_skills

    real_home = Path.home()
    orig_scan = installed_skills.scan

    def _sealed(home=None):
        target = Path.home() if home is None else Path(home)
        if target == real_home:
            return []
        return orig_scan(home=target)

    monkeypatch.setattr(installed_skills, "scan", _sealed)


@pytest.fixture(autouse=True)
def _hermetic_codex_home():
    """실제 Codex 홈을 연 시험은 끝날 때 실패한다(`tests/_real_codex_guard.py`).

    위 픽스처가 `CODEX_HOME` 을 지우면 Codex 홈의 기본값은 `Path.home()/".codex"` — 곧 이 기계의 실홈이다. `Path.home` 을 돌리지 않고 상속 모드 어댑터를
    부른 시험은 어댑터의 rollout 폴백(`_rollout_tokens`)으로 실 `sessions/` 를 훑었고, 그때 쓰이던 라이브 세션의 쿼터가 `usage._codex_pushed` 를 거쳐
    `test_usage.py` 의 codex 시험을 빨갛게 했다. 감사 훅은 열려는 시도를 그 자리에서 막지만(PermissionError) 제품 코드는 대개 OSError 를 삼켜
    "데이터 없음"으로 읽으므로, 삼킨 시도가 조용히 지나가지 않게 시험 끝에 기록을 본다. 자기 홈이 필요한 시험은 `monkeypatch.setattr(Path, "home", …)` 로 tmp 를
    쓴다. 감시 자체를 재는 시험은 이 픽스처를 인자로 받아 자기가 일으킨 시도를 `take()` 로 소비한다.
    """
    begin = _codex_guard.mark()
    yield SimpleNamespace(roots=_codex_guard.ROOTS, take=lambda: _codex_guard.take(begin), protecting=_codex_guard.protecting)
    left = _codex_guard.take(begin)
    if left:
        pytest.fail("hermetic tests: this test opened the real Codex home - point Path.home (or CODEX_HOME) at a tmp folder: "
                    + "; ".join(sorted(set(left))[:3]), pytrace=False)


@pytest.fixture
def sealed_home(tmp_path, monkeypatch):
    """이 시험의 사용자 홈을 tmp 로 - 프로세스 안(`Path.home` · `os.path.expanduser`)과 **자식 프로세스가 물려받는 환경**(`HOME` · `USERPROFILE` ·
    `HOMEDRIVE`/`HOMEPATH`)이 모두 같은 폴더를 가리킨다. `CODEX_HOME` 은 지운다 - 그러면 Codex 의 기본 홈은 이 폴더의 `.codex` 다.

    `monkeypatch.setattr(Path, "home", ...)` 만으로는 `os.path.expanduser("~")` 와 자식 프로세스가 여전히 실제 프로필을 본다. 감사 훅(`_hermetic_codex_home`)은
    자식 프로세스 안의 일을 못 보므로, 자식을 띄우는 시험이나 격리 홈을 만들어 실홈의 자격 파일에 링크를 거는 시험은 이 픽스처로 시작한다.
    """
    home = tmp_path / "home"
    home.mkdir()
    for name in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(name, str(home))
    if os.name == "nt":
        drive, rest = os.path.splitdrive(str(home))
        monkeypatch.setenv("HOMEDRIVE", drive)
        monkeypatch.setenv("HOMEPATH", rest)
    monkeypatch.setattr(Path, "home", staticmethod(lambda: home))
    monkeypatch.delenv("CODEX_HOME", raising=False)
    return home


@pytest.fixture(scope="session")
def _scratch_session_root():
    """세션 하나의 스크래치 뿌리 — **실제 스크래치 뿌리 안**(홈 트리 밖, D20)에 세션 폴더를 만들고 끝나면 지운다."""
    from backend import hostpath

    d = Path(hostpath.scratch_root()) / f"pytest-{os.getpid()}-{uuid.uuid4().hex[:6]}"
    d.mkdir(parents=True, exist_ok=True)
    yield d
    shutil.rmtree(d, ignore_errors=True)


@pytest.fixture(autouse=True)
def _hermetic_scratch_root(monkeypatch, _scratch_session_root):
    """`hostpath.scratch_root()` 를 세션 폴더로 봉인한다(감사 T-5).

    러너의 노드 스크래치·`scratch_workspace`·터미널 기본 cwd 가 전부 여기에 생긴다. 봉인이 없던 때는 멈춘 run·실패한
    테스트가 남긴 폴더가 `C:\\Users\\Public\\nabla-exec` 에 229개 쌓였다. 세션 폴더도 실제 뿌리 안이라 "홈 트리 밖" 은
    그대로다(`test_host_portability` 가 확인한다). ⚠️ 서브프로세스(`python -m backend.cli …`)는 봉인이 안 닿는다.
    """
    from backend import hostpath

    monkeypatch.setattr(hostpath, "scratch_root", lambda: _scratch_session_root)
    monkeypatch.setattr(hostpath, "_ROOT", [_scratch_session_root])      # 이 프로세스가 정한 뿌리 - 만들지 않고 이름만 쓰는 쪽(`known_scratch_roots`, D613)도 같은 폴더를 본다


_LOOPBACK = frozenset({"127.0.0.1", "localhost", "::1"})


def _resident_ports() -> frozenset[int]:
    """루프백에서도 막는 상주 서비스 포트 - 사본을 적지 않고 두 정본에서 읽는다(포트가 늘면 봉인도 저절로 는다).

    엔진 감독이 묶지도 찌르지도 않는 포트(`chat_engine_supervisor.FORBIDDEN_PORTS` - 라이브 T3 · 상주 · 개발 worktree 의 백엔드와 Vite · 엔진)에
    데스크톱 판마다의 백엔드 · 엔진 기준 포트와 Labs 의 포트(`desktop/flavors.json` 의 `port` · `enginePort` · `labsPort`)를 더한다."""
    from backend.chat_engine_supervisor import FORBIDDEN_PORTS

    flavors = json.loads((_REPO_ROOT / "desktop" / "flavors.json").read_text(encoding="utf-8"))
    desktop = {flavor[key] for flavor in flavors.values() if isinstance(flavor, dict) for key in ("port", "enginePort", "labsPort") if key in flavor}
    return frozenset(FORBIDDEN_PORTS | desktop)


# 막힌 호출은 닫힌 포트와 같은 `ConnectError` 라 "서버가 안 떠 있다" 를 재는 시험은 그대로다.
_RESIDENT_PORTS = _resident_ports()

# Linux 는 빈 포트를 이 포트들이 든 범위에서 내준다 - 시험이 띄운 서버가 막힌 번호를 받지 않게 한다. 설명과 한계는 `_free_ports.py`.
import _free_ports  # noqa: E402

_free_ports.install(_RESIDENT_PORTS)


@pytest.fixture(autouse=True)
def _no_network(monkeypatch):
    """httpx·urllib 로 나가는 실네트워크를 막는다(감사 T-5, 2차 감사 V2-S-11) — 상주 서비스가 없는 루프백 포트만 통과한다.

    `TestClient`·`ASGITransport` 는 이 두 전송을 안 거치므로 앱 테스트는 그대로다. 막힌 호출은 `httpx.ConnectError`·
    `urllib.error.URLError` 라 코드는 "오프라인" 과 같은 길을 탄다. urllib 은 사용량 조회(`usage`)·모델 발견
    (`model_discovery`)이 쓴다 — httpx 만 막던 때는 그쪽 하위 함수를 부르는 테스트가 실네트워크로 나갈 수 있었다.
    네트워크가 정말 필요한 테스트는 `allow_network` 픽스처를 받는다.
    """
    import urllib.error
    import urllib.parse
    import urllib.request

    import httpx

    real_sync = httpx.HTTPTransport.handle_request
    real_async = httpx.AsyncHTTPTransport.handle_async_request
    real_open = urllib.request.OpenerDirector.open

    def _check(request):
        host = (request.url.host or "").strip("[]").lower()
        if host not in _LOOPBACK:
            raise httpx.ConnectError(f"hermetic tests: network access to {host!r} is blocked", request=request)
        if request.url.port in _RESIDENT_PORTS:
            raise httpx.ConnectError(f"hermetic tests: resident service port {request.url.port} is blocked", request=request)

    def _sync(self, request):
        _check(request)
        return real_sync(self, request)

    async def _async(self, request):
        _check(request)
        return await real_async(self, request)

    def _open(self, fullurl, *args, **kwargs):
        url = fullurl.full_url if isinstance(fullurl, urllib.request.Request) else str(fullurl)
        parts = urllib.parse.urlsplit(url)
        host = (parts.hostname or "").lower()
        if parts.scheme.lower() not in ("file", "data") and host not in _LOOPBACK:
            raise urllib.error.URLError(f"hermetic tests: network access to {host!r} is blocked")
        if parts.scheme.lower() not in ("file", "data") and parts.port in _RESIDENT_PORTS:
            raise urllib.error.URLError(f"hermetic tests: resident service port {parts.port} is blocked")
        return real_open(self, fullurl, *args, **kwargs)

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", _sync)
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", _async)
    monkeypatch.setattr(urllib.request.OpenerDirector, "open", _open)
    yield (real_sync, real_async, real_open)


@pytest.fixture(autouse=True)
def _hermetic_mcp_http_port(monkeypatch):
    """loopback MCP 전송(D471)이 기본 포트(8790)를 묶는 시험은 없다 - 시험이 실제로 여는 포트는 OS 가 고른 임시 포트(`port=0`)나 `free_port()` 뿐이다.
    사용자가 `nabla mcp http` 를 띄워 둔 기계에서 시험이 같은 포트를 묶으면 Windows 에서 상주 서비스의 연결을 가로챌 수 있다.
    시험 본문에서 처음 import 해도 봉인을 받도록 먼저 전송 모듈을 읽는다. MCP 꾸러미가 빠진 공개판에서는 건너뛴다.

    원격 게이트웨이(`nabla mcp serve-remote`, D496)의 기본 포트(8443)도 같다. 게이트웨이는 소켓을 `http_transport.bind_loopback` 을 **모듈 속성으로** 불러 열므로 이 봉인이
    그 길을 그대로 막는다. 게이트웨이 모듈은 여기서 끌어오지 않는다 - 시험마다 봉인이 그 모듈을 읽으면 그것을 부르지 않는 시험의 import 순서까지 바뀐다. 묶는 순간
    `sys.modules` 에서 읽는다 - 아직 읽히지 않았으면 그 기본 포트를 묶을 코드도 없다."""
    try:
        module = importlib.import_module("backend.mcp.http_transport")
    except ModuleNotFoundError as exc:
        # core-alone 이 부모 모듈을 None 으로 막으면 importlib 는 하위 모듈 이름을 돌려준다.
        if exc.name not in {"backend.mcp", "backend.mcp.http_transport"}:
            raise
        return
    real = module.bind_loopback

    def guarded(host, port):
        if port == module.DEFAULT_PORT:
            raise AssertionError("hermetic tests: the MCP HTTP transport's default port is never bound")
        gateway_port = getattr(sys.modules.get("backend.mcp.remote_gateway"), "DEFAULT_PORT", None)
        if gateway_port is not None and port == gateway_port:
            raise AssertionError("hermetic tests: the remote MCP gateway's default port is never bound")
        return real(host, port)

    guarded.inner = real                          # 봉인 측정(test_hermetic_seals)이 이 자리를 엿본다
    monkeypatch.setattr(module, "bind_loopback", guarded)


@pytest.fixture
def allow_network(monkeypatch, _no_network):
    """`_no_network` 봉인을 푼다 — 실네트워크가 정말 필요한 테스트만."""
    import urllib.request

    import httpx

    real_sync, real_async, real_open = _no_network
    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", real_sync)
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", real_async)
    monkeypatch.setattr(urllib.request.OpenerDirector, "open", real_open)


@pytest.fixture(autouse=True)
def _hermetic_database(monkeypatch):
    """DB 봉인(D114) — 테스트가 이 기계의 `NABLA_DATABASE_URL`(레포 `.env`) 을 읽지 않게 한다.

    `backend.main` 이 임포트 시점에 `load_env()` 로 `.env` 를 `os.environ` 에 올리므로, 아무 픽스처도
    없으면 storage.list_runs() 를 부르는 모든 테스트가 개발 기계의 실제 Postgres 를 읽고 **쓴다**
    (S13 의 "이 기계 .env 를 읽던 프록시 테스트" 와 같은 병). 빈 문자열은 db.url() 이 미설정으로 읽는다.
    DB 경로를 검사하는 테스트만 자기 URL(tmp SQLite 또는 NABLA_TEST_DATABASE_URL)을 심는다.

    실 시험 DB 가 있을 때만 인덱스 엔진의 연결 시한을 넓힌다. 제품 값(`db.CONNECT_TIMEOUT_SECONDS`)은 DB 가 죽었을 때 파일 모드로 빨리
    넘어가려는 값이라, 부하 걸린 자체 호스팅 러너에서는 살아 있는 시험 DB 의 연결 수립도 넘길 수 있다(`ConnectionTimeout`). 연결 실패를
    재는 시험은 가짜 엔진이나 닫힌 포트를 써서 이 값에 기대지 않는다.
    """
    from backend import db

    monkeypatch.setenv(db.ENV_URL, "")
    if os.environ.get(_TEST_DB_ENV):
        monkeypatch.setattr(db, "CONNECT_TIMEOUT_SECONDS", _TEST_DB_CONNECT_TIMEOUT_SECONDS)
    db.reset()
    yield
    db.reset()


@pytest.fixture(autouse=True)
def _test_client_hosts(monkeypatch):
    """테스트 클라이언트의 Host 이름을 허용목록에 올린다(D117 `BrowserGuard`).

    `TestClient` 는 `testserver`, 이 레포의 httpx `AsyncClient` 는 `http://t`·`http://test` 를 base_url 로 쓴다.
    운영의 허용목록(루프백 이름 셋)은 그대로 두고 **테스트 이름만** 더한다 — Host 검사 자체를 검사하는
    테스트(`tests/surface/test_browser_guard.py`)는 이 값을 스스로 바꾼다.
    """
    from backend import http_guard

    monkeypatch.setenv(http_guard.HOSTS_ENV, "testserver,t,test")


@pytest.fixture(autouse=True)
def _no_job_object(monkeypatch):
    """테스트 프로세스를 kill-on-close Job 에 넣지 않는다(D117 `_winjob`) — `TestClient` 가 lifespan 을 돌리면 서버처럼
    자기 프로세스를 Job 에 넣는다. Job 자체는 `tests/surface/test_winjob.py` 가 **자식 프로세스로** 잰다."""
    from backend import _winjob

    monkeypatch.setenv(_winjob.DISABLE_ENV, "1")


@pytest.fixture(autouse=True)
def _no_recovery_in_real_runs(monkeypatch):
    """고아 run 복구(2차 감사 V2-S-3)가 **실제 runs/** 에 run.json 을 쓰지 않게 한다.

    `TestClient` 로 lifespan 을 돌리거나 `/api/runs/active` 를 부르는 테스트가 `storage.runs_dir` 를 tmp 로 돌리지 않으면,
    복구가 이 레포의 runs/ 를 훑고 죽은 소유자의 run 에 run.json 을 쓴다 — 테스트가 사용자 기록을 바꾸는 부작용이다.
    runs_dir 를 tmp 로 돌린 테스트는 그대로 복구를 잰다(`tests/surface/test_run_recovery.py`).
    """
    from pathlib import Path

    from backend import run_recovery

    real_dirs = _sealed_runs_dirs()

    def _guard(run_dir):
        target = Path(run_dir).resolve()
        if target in real_dirs or any(real in target.parents for real in real_dirs):
            return None
        return _guard.inner(run_dir)

    _guard.inner = run_recovery.recover          # 봉인 측정(test_hermetic_seals)이 이 자리를 엿본다
    monkeypatch.setattr(run_recovery, "recover", _guard)


def pytest_addoption(parser):
    """`--golden-update` — 라우트 골든을 현 상태로 다시 쓴다.

    골든이 깨졌을 때 **먼저 "의도한 변경인가"를 물어야** 하므로 자동 갱신은 하지 않는다.
    """
    parser.addoption("--golden-update", action="store_true", default=False,
                     help="골든 파일을 현 상태로 갱신한다(의도한 변경일 때만)")
@pytest.fixture(autouse=True)
def _hermetic_automation_inventory(monkeypatch, request, _hermetic_session_root):
    """AU1이 진짜 OS·Hermes 홈을 읽지 않는다. 소스 시험은 실행기를 직접 주입한다."""
    from backend import automation_sources
    from backend.automations.inventory.runner import CommandResult

    monkeypatch.setattr(automation_sources, 'run_readonly', lambda argv, **kwargs: CommandResult(argv, 0, '[]' if 'powershell' in argv[0] else '', ''))
    monkeypatch.setattr(automation_sources, 'detect_hermes', lambda **kwargs: {'profiles': [], 'errors': []})
    monkeypatch.setenv('APPDATA', str(_test_root(request, _hermetic_session_root) / 'empty-appdata'))


from backend import profile_sources as _profile_sources  # noqa: E402

_REAL_PROFILE_SOURCES_HTTP_GET = _profile_sources._default_http_get
_REAL_PROFILE_SOURCES_CACHE_DIR = _profile_sources.cache_dir


def _sealed_profile_sources_http_get(url: str, *, timeout: float = 15.0) -> str:
    raise RuntimeError(f"hermetic tests must not fetch external profile sources: {url!r}")


@pytest.fixture(autouse=True)
def _hermetic_profile_sources(monkeypatch, tmp_path_factory):
    """OR2 외부 출처 수신기 밀폐 — 테스트가 실제 OpenRouter·Epoch·Arena 를 부르거나 레포의 `runs/cache/sources` 를 읽고 쓰지 않게 한다."""
    from backend import profile_sources, storage

    sealed_runs = _sealed_runs_dirs()
    made: dict[str, Path] = {}

    def sealed_cache_dir() -> Path:
        cur_runs = storage.runs_dir().resolve()
        if cur_runs not in sealed_runs:
            return _REAL_PROFILE_SOURCES_CACHE_DIR()
        if "p" not in made:
            made["p"] = tmp_path_factory.mktemp("profile-sources")
        return made["p"]

    monkeypatch.setattr(profile_sources, "_default_http_get", _sealed_profile_sources_http_get)
    monkeypatch.setattr(profile_sources, "cache_dir", sealed_cache_dir)
    profile_sources._LAST_ERRORS.clear()
    yield
    profile_sources._LAST_ERRORS.clear()


@pytest.fixture
def unsealed_profile_sources(monkeypatch, _hermetic_profile_sources):
    """`profile_sources._default_http_get` 자체를 검사하는 테스트만 봉인을 다시 연다."""
    monkeypatch.setattr(_profile_sources, "_default_http_get", _REAL_PROFILE_SOURCES_HTTP_GET)
    return _profile_sources


from backend import assignment as _assignment  # noqa: E402

_REAL_ASSIGNMENT_POLICY_PATH = _assignment.policy_path
_REAL_ASSIGNMENT_ROUTES_CACHE_DIR = _assignment.routes_cache_dir


@pytest.fixture(autouse=True)
def _hermetic_assignment_policy(monkeypatch, request, _hermetic_session_root):
    """OR4 배정기 밀폐 — 테스트가 실제 `config/route_policy.json` 이나 `runs/cache/routes` 를 읽고 쓰지 않게 한다."""
    from backend import api_auth, assignment, storage

    sealed = _sealed_repo_roots()
    sealed_runs = _sealed_runs_dirs()

    def sealed_policy_path() -> Path:
        chosen = api_auth.root().resolve()
        if chosen not in sealed:
            return _REAL_ASSIGNMENT_POLICY_PATH()
        return _test_root(request, _hermetic_session_root) / "route_policy.json"

    def sealed_routes_cache_dir() -> Path:
        cur_runs = storage.runs_dir().resolve()
        if cur_runs not in sealed_runs:
            return _REAL_ASSIGNMENT_ROUTES_CACHE_DIR()
        out = _test_root(request, _hermetic_session_root) / "routes-cache"
        out.mkdir(parents=True, exist_ok=True)
        return out

    monkeypatch.setattr(assignment, "policy_path", sealed_policy_path)
    monkeypatch.setattr(assignment, "routes_cache_dir", sealed_routes_cache_dir)
    yield


# 시험이 띄울 수 있는 뒤 계산 스레드의 이름 앞 - 화면 상태 읽기(D642, `roster_api._refresh_status`)와 그 계산이 띄우는 선언 프로브 · Claude 모델 조회,
# 코딩 스레드의 메일을 엔진에 넣는 일꾼(D759, `thread_delivery` - 시험의 데이터 뿌리 · 가짜 엔진이 걷히기 전에 끝나야 한다)이다
_BACKGROUND_CHECKS = ("nabla-status:", "nabla-auth-probe:", "nabla-claude-models", "nabla-thread-mail:")
_BACKGROUND_CHECK_WAIT = 30.0          # 고장 때 멈추지 않게 하는 상한 - 봉인된 계산은 1초 안에 끝난다


@pytest.fixture(autouse=True)
def _background_checks_end_sealed(monkeypatch, _hermetic_model_discovery, _no_network, _hermetic_codex_home):
    """시험이 띄운 뒤 계산 스레드(`_BACKGROUND_CHECKS`)를 그 시험의 끝에서 기다린다 - 봉인이 풀리기 전에.

    화면 상태 읽기(`GET /api/registry/roster/{id}/status`)는 편마다 데몬 스레드(`nabla-status:<id>`)를 띄우고, 첫 답이 필요 없는 편(열쇠만 보는 dsh
    에이전트 따위)은 그 계산을 기다리지 않고 답한다. 그 스레드가 시험보다 오래 살면 봉인이 풀린 뒤에 `agent_status` → `agent_readiness` → `storage.list_models`
    → `model_discovery.apply_discovery` 를 돌아 실 `~/.codex` 를 열고(감사 훅이 그 뒤의 남의 시험을 빨갛게 했다 - 2026-11-18 전체 실행의
    `test_native_apps_api` · 앞선 실행의 `test_model_refresh`), 실 `~/.grok` 캐시를 읽고, 실 `_fetch_claude_models`(자격 파일 · api.anthropic.com)를 띄울 수
    있었다. 이 픽스처는 이 conftest 의 다른 자동 픽스처보다 늦게 서고(파일 끝 · 봉인 셋을 인자로 받는다) 먼저 걷히므로, 그 스레드는 봉인과 감사 훅이 그대로인
    채 끝나고 감사 훅의 기록도 그 스레드를 띄운 시험에 남는다. 상한 안에 끝나지 않으면 그 시험이 실패한다 - 붙잡은 계산은 시험 안에서 풀어 준다."""
    before = set(threading.enumerate())
    yield
    for thread in [t for t in threading.enumerate() if t not in before and t.name.startswith(_BACKGROUND_CHECKS)]:
        thread.join(_BACKGROUND_CHECK_WAIT)
        if thread.is_alive():
            pytest.fail(f"hermetic tests: the background check {thread.name} still runs {_BACKGROUND_CHECK_WAIT:.0f} s after its test ended - "
                        "release what holds it before the test ends", pytrace=False)



