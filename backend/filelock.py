"""교차 프로세스 배타 파일 락 — POSIX 와 Windows 양쪽.

`fcntl` 은 Windows 에 없고 **모듈 임포트 시점에 죽는다.** 그래서 `global_memory` 와
`sessions` 가 각자 `import fcntl` 하던 것을 여기 한 곳으로 모은다.

두 구현이 지키는 계약은 같다 — **한 번에 한 프로세스**, 그리고 같은 프로세스의 다른
스레드끼리도 막힌다(둘 다 매번 새 파일 핸들을 열기 때문이다).

구현이 갈리는 지점:

- POSIX 는 `flock` 으로 파일 전체를 잠근다. 비차단(`LOCK_NB`)으로 상한까지 다시 시도한다 — 예전엔 `LOCK_EX` 로
  무한히 기다려 두 구현의 계약이 갈렸다(2026-09-25, 리눅스 CI 에서만 테스트가 영원히 섰다).
- Windows 는 `msvcrt.locking` 이 **바이트 범위** 락이고 파일 위치에서 시작한다. 그래서
  잠그기 전에 `seek(0)` 으로 자리를 맞춘다 — 안 맞추면 프로세스마다 다른 바이트를 잠가
  **락이 걸린 것처럼 보이는데 아무도 안 막히는** 상태가 된다. 그리고 `LK_LOCK` 은 약 10초
  뒤 `OSError` 로 포기하므로 여기서 다시 시도한다.

`chmod(0o600)` 처럼 Windows 에서 조용히 무력해지는 것과 달리, 이쪽은 **양쪽 다 실제로 막는다.**
"""
from __future__ import annotations

import os
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator, Optional

# 대기 상한 — 넘으면 예외를 낸다. 조용히 락 없이 진행하면 lost-update 가 나고,
# 그게 이 락이 애초에 막으려던 것이다(sessions.save_doc 의 read-merge-write).
_TIMEOUT_SEC = 60.0
_RETRY_SEC = 0.05

if os.name == "nt":
    import msvcrt

    def _acquire(f, timeout: Optional[float] = None) -> None:
        f.seek(0)
        limit = _TIMEOUT_SEC if timeout is None else timeout
        deadline = time.monotonic() + limit
        while True:
            try:
                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
                return
            except OSError:
                if time.monotonic() >= deadline:
                    raise TimeoutError(
                        f"파일 락을 {limit:g}초 안에 못 잡았다 — "
                        f"다른 프로세스가 들고 있다: {getattr(f, 'name', '?')}")
                time.sleep(_RETRY_SEC)

    def _release(f) -> None:
        f.seek(0)
        msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
else:
    import errno
    import fcntl

    def _acquire(f, timeout: Optional[float] = None) -> None:
        # Windows 갈래와 같은 계약 — 상한까지 비차단으로 다시 시도하고 넘으면 TimeoutError. 예전엔 `LOCK_EX` 로 무한히
        # 기다려서, 상한을 전제한 호출자가 리눅스에서만 영원히 섰다(2026-09-25 CI ubuntu 가 설계 상태 가드 테스트에서
        # 20분 제한에 걸려 취소 — 락을 쥔 스레드가 락을 기다리는 스레드를 join 했다).
        limit = _TIMEOUT_SEC if timeout is None else timeout
        deadline = time.monotonic() + limit
        while True:
            try:
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                return
            except OSError as e:
                if e.errno not in (errno.EWOULDBLOCK, errno.EAGAIN, errno.EACCES):
                    raise
                if time.monotonic() >= deadline:
                    raise TimeoutError(
                        f"파일 락을 {limit:g}초 안에 못 잡았다 — "
                        f"다른 프로세스가 들고 있다: {getattr(f, 'name', '?')}")
                time.sleep(_RETRY_SEC)

    def _release(f) -> None:
        fcntl.flock(f, fcntl.LOCK_UN)


@contextmanager
def exclusive(lock_path: Path, timeout: Optional[float] = None) -> Iterator[None]:
    """`lock_path` 를 잠금 파일로 쓰는 배타 구역.

    잠금 파일은 내용이 없어도 되고 지우지 않는다 — 지우면 두 프로세스가 서로 다른 inode 를
    잡는 창이 생긴다. `timeout`(초)을 주면 그 호출만 그만큼 기다리고 넘으면 `TimeoutError` 다 —
    생략하면 예전 그대로 `_TIMEOUT_SEC` 다(락을 못 잡고 이어 가면 lost-update 가 나는 호출자는 생략한다).
    """
    lock_path = Path(lock_path)
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with lock_path.open("a") as f:
        _acquire(f, timeout)
        try:
            yield
        finally:
            try:
                _release(f)
            except OSError:
                pass  # 핸들이 이미 닫히는 중이면 OS 가 알아서 푼다
