"""기동의 바닥 — 채팅 엔진 · 복구 · 라우트가 딛기 전에 서 있어야 하는 것을, 정해진 차례로 한 번 한다(S19 · D659 · D782).

1. 이 프로세스의 Job(D117)과 새 파일의 소유자(D162) — 뒤에 뜨는 자식이 모두 물려받는다
2. 비밀 키 · 승인 정책 · 저장된 PATH(S19) — 서로 독립이라 겹쳐 읽는다. 엔진과 벤더 CLI 가 이 환경을 물려받는다
3. 데이터 뿌리의 씨앗(D147) — 복구 · 인덱스 sync 가 병합된 카탈로그를 본다
4. 테넌시(MP1)

두 길이 부른다. 데스크톱의 `backend/serve.py` 는 앱을 import 하기 **전에** 부르고 곧바로 엔진을 띄운다 — 엔진이 뜨는 1초가 앱의 import 와 겹친다. 그 밖의 판
(개발 · 상주 · 시험)은 앱의 lifespan 이 부른다. 같은 함수이고, `serve` 가 이미 한 뿌리는 lifespan 이 `claim` 으로 이어받는다.

실패는 그대로 올린다 — 반쯤 병합된 뿌리나 읽지 못한 승인 정책으로 뜨지 않는다. PATH 만 예외다(경고로 접는다).
"""
from __future__ import annotations

import importlib
import logging
import os
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

from backend import _winjob, approval_policy, bootstrap, env, hostpath, storage
from backend.version import app_version

_log = logging.getLogger("nabla.main")


@dataclass(frozen=True)
class Ground:
    root: Path
    bootstrap: Optional[dict[str, Any]] = None       # 씨앗을 깔거나 병합한 결과(`bootstrap.ensure_root`) — 씨앗이 없는 판은 None


_ready: Optional[Ground] = None


def tenancy() -> Any:
    """MP1 테넌시 모듈 - 공개판(OSS)에는 없다(그때 None: 기동이 만들 것이 없고 `/health` 의 `tenancy` 는 null 이다). 그 안의 다른 import 실패는 감추지 않는다."""
    try:
        return importlib.import_module("backend.tenancy")       # 이름 import - 코어는 비공개 모듈을 정적으로 부르지 않는다(C2-19)
    except ModuleNotFoundError as exc:
        if exc.name != "backend.tenancy":
            raise
        return None


def _refresh_path() -> None:
    # 설치 직후의 자동 실행 · `app.relaunch` · 업데이트 재기동은 옛 env 를 물려받는다. 셸이 `NABLA_PATH_REFRESH=1` 을 줄 때만 돈다(상주 · 시험은 무변경)
    try:
        hostpath.refresh_path()
    except Exception as exc:  # noqa: BLE001
        _log.warning("PATH refresh failed (%s: %s)", type(exc).__name__, exc)


def _seed(root: Path) -> Optional[dict[str, Any]]:
    """셸이 씨앗 폴더를 줄 때만 씨앗을 깔거나 판을 병합한다. 실패는 기동을 멈춘다 — 다음 기동이 옛 매니페스트로 다시 병합한다"""
    seed_dir = os.environ.get("NABLA_SEED_DIR")
    if not seed_dir:
        return None
    # 개발 셸에 새어 든 씨앗 폴더가 레포 체크아웃(추적 카탈로그)을 병합하지 않게 — 셸은 늘 따로 된 데이터 폴더를 준다
    problem = bootstrap.root_problem(root)
    if problem:
        _log.warning("bootstrap: NABLA_SEED_DIR ignored — %s", problem)
        return None
    done = bootstrap.ensure_root(root, seed_dir, app_version())
    for line in done["warnings"]:
        _log.warning("bootstrap: %s", line)
    return done


def prepare() -> Ground:
    root = storage.root()
    _winjob.install()
    hostpath.make_files_mine()
    # 실패한 읽기가 있어도 이미 시작한 형제가 끝난 뒤에(`with` 가 기다린다) 첫 실패를 올린다
    with ThreadPoolExecutor(max_workers=3, thread_name_prefix="nabla-ground") as pool:
        reads = [pool.submit(env.hydrate_secure_keys), pool.submit(approval_policy.load), pool.submit(_refresh_path)]
    for read in reads:
        read.result()
    done = Ground(root, _seed(root))
    module = tenancy()
    if module is not None:
        module.ensure()
    return done


def prepare_early() -> None:
    """`serve` 가 앱보다 먼저 하는 준비 — 결과를 lifespan 에 남긴다. 앱 공장이 처음에 하는 두 가지(`.env` 읽기 · 원격 Chat 의 문)도 엔진보다 먼저여야 해서 여기서 함께 한다"""
    global _ready
    from backend import chat_engine_remote

    env.load_dotenv()
    chat_engine_remote.refuse_open_tailnet_trust()
    _ready = prepare()


def claim(root: Path) -> Optional[Ground]:
    """`serve` 가 이 뿌리에 이미 해 둔 준비 — 한 번만 내준다(같은 프로세스의 다음 기동은 다시 한다)"""
    global _ready
    done, _ready = _ready, None
    return done if done is not None and done.root == root else None
