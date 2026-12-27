"""errors[] 항목을 만드는 한 곳.

errors[] 에는 환경에서 읽은 글을 하나도 싣지 않는다 — 예외 본문, 자식 프로세스의 stderr,
경로, 배포판 이름 모두. 항목 하나의 message 는 고정 설명(PHRASES) 하나에 익명
꼬리표(앞)와 예외 타입 이름 또는 종료 코드(괄호, 뒤)만 붙는다:

    distro-5e6f7a8b: crontab -l failed (rc=1)
"""

from __future__ import annotations

import re

PHRASES = frozenset({
    "wsl.exe not available on this host",
    "cannot list running distros",
    "distro is not running, skipped",
    "distro stopped mid-collect, skipped",
    "cannot re-check running distros, skipped",
    "crontab -l failed",
    "list-timers failed",
    "list-units failed",
    "systemctl show failed",
    "systemd collect failed",
})

SOURCES = frozenset({
    "wsl",
    "wsl_crontab",
    "wsl_systemd",
    "wsl_systemd_timer",
    "wsl_systemd_service",
})

SUPPRESSED = "error details suppressed"
UNKNOWN_SOURCE = "unknown"

_REF = re.compile(r"(?:profile|distro)-[0-9a-f]{8}")
_TYPE = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,63}")


def type_name(exc: BaseException) -> str:
    """예외의 타입 이름 — 식별자 꼴이 아니면 'Exception'. 예외 본문(str(exc))은 쓰지 않는다."""
    name = type(exc).__name__
    return name if _TYPE.fullmatch(name) else "Exception"


def error(
    source: str,
    phrase: str,
    *,
    ref: str | None = None,
    exc: BaseException | None = None,
    rc: int | None = None,
) -> dict[str, str]:
    """고정 설명 하나로 errors[] 항목을 만든다.

    ref 는 anon_tag 꼬리표(profile-… · distro-…)만 받는다. 예외는 타입 이름만, 종료 코드는 정수만
    싣는다 — 예외 본문(str(exc))과 stderr 는 경로 · 사람 이름이 들 수 있어 어떤 꼴로도 싣지 않는다.
    어휘 밖의 설명은 SUPPRESSED 로 바뀐다."""
    message = phrase if phrase in PHRASES else SUPPRESSED
    if message != SUPPRESSED:
        if ref is not None and _REF.fullmatch(ref):
            message = f"{ref}: {message}"
        if exc is not None:
            message += f" ({type_name(exc)})"
        elif isinstance(rc, int) and not isinstance(rc, bool):
            message += f" (rc={rc})"
    return {"source": source if source in SOURCES else UNKNOWN_SOURCE, "message": message}
