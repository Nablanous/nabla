"""화면에 나가도 되는 대상 · 이유 문자열만 만든다.

MCP 설정의 인자 · URL 은 비밀을 싣는 일이 흔하다(`--api-key …`, `?token=…`, 경로에 키를 박는 원격 MCP 주소). 그래서
인자는 통째로 버리고 실행 파일 이름만 남긴다. 예외는 `npx` · `uvx` 같은 실행기의 패키지 이름 하나다 — 그것이 없으면
`npx` 줄이 전부 똑같아 무슨 서버인지 알 수 없다. URL 은 scheme · host · port 만 남긴다(경로 · 쿼리 · 사용자 정보는 버린다).

벤더가 낸 오류 문장은 `automations.inventory.redact.sanitize_field` 를 지나고, 그 안의 URL 도 같은 규칙으로 줄인다.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path
from typing import Iterable, Optional
from urllib.parse import urlsplit

from backend.automations.inventory.redact import sanitize_field
from backend.executor.adapters.cli_common import strip_ansi
from backend.private_text import clip_outside_emails

_LAUNCHERS = frozenset({"npx", "uvx", "bunx", "pnpx", "pnpm", "yarn", "bun"})
_LAUNCHER_VERBS = frozenset({"dlx", "exec", "x"})
_NO_VALUE_FLAGS = frozenset({"-y", "--yes", "-q", "--quiet", "--silent", "--offline", "--no-install"})
_PACKAGE = re.compile(r"^@?[a-z0-9][\w.-]*(?:/[\w.-]+)?(?:@[\w.^~-]+)?$", re.IGNORECASE)
_SHELLS = frozenset({"cmd", "powershell", "pwsh"})
_URL = re.compile(r"\b[a-z][a-z0-9+.-]*://[^\s'\"<>]+", re.IGNORECASE)


_DRIVE_EXE = re.compile(r"^[A-Za-z]:[\\/].*\.(?:exe|cmd|bat|ps1|com)$", re.IGNORECASE)
_SHELL_RUN = frozenset({"/c", "/k", "-c", "-command"})


def exe_name(command: object) -> Optional[str]:
    """`C:\\…\\npx.cmd` → `npx`. 이름이 아니면 None.

    실행 줄 전체가 한 문자열로 오면(`server --token a/b`) 첫 낱말만 본다 — 마지막 슬래시 뒤를 이름으로 읽으면 인자 조각이 샌다.
    빈칸이 든 드라이브 경로는 실행 파일 확장자로 끝날 때만 한 덩어리로 읽는다.
    """
    text = str(command or "").strip()
    if text.startswith('"'):
        text = text[1:].split('"', 1)[0]
    elif any(c.isspace() for c in text) and not _DRIVE_EXE.match(text):
        text = text.split()[0]
    if not text:
        return None
    base = re.split(r"[\\/]", text)[-1]
    for suf in (".exe", ".cmd", ".bat", ".ps1"):
        if base.lower().endswith(suf):
            base = base[: -len(suf)]
            break
    return base or None


def command_target(command: object, args: Iterable[object] = ()) -> Optional[str]:
    name = exe_name(command)
    if name is None:
        return None
    rest = [str(a) for a in (args or ()) if a is not None]
    if name.lower() in _SHELLS:
        for i, arg in enumerate(rest):
            if arg.lower() in _SHELL_RUN:
                if i + 1 >= len(rest):
                    return name
                head, *tail = rest[i + 1].split() if not rest[i + 1].startswith('"') else [rest[i + 1]]
                return command_target(head, [*tail, *rest[i + 2:]])
            if not arg.startswith(("/", "-")):
                break
        return name
    if name.lower() in _LAUNCHERS:
        for i, arg in enumerate(rest):
            if arg.lower() in _NO_VALUE_FLAGS or (i == 0 and arg.lower() in _LAUNCHER_VERBS):
                continue
            if arg.startswith("-"):
                return name       # 값을 받는 플래그일 수 있다 — 그 뒤 낱말이 패키지인지 비밀인지 가릴 수 없다
            return f"{name} {arg}" if len(arg) <= 80 and _PACKAGE.match(arg) else name
    return name


def url_target(url: object) -> Optional[str]:
    try:
        parts = urlsplit(str(url or "").strip())
        host, port = parts.hostname, parts.port
    except ValueError:
        return None
    if not parts.scheme or not host:
        return None
    return f"{parts.scheme.lower()}://{host}{f':{port}' if port else ''}"


def target(*, command: object = None, args: Iterable[object] = (), url: object = None) -> Optional[str]:
    return url_target(url) if url else command_target(command, args)


def reason(text: object, limit: int = 160) -> Optional[str]:
    """벤더 오류 · 상태 설명을 한 줄로. 비면 None. `limit` 자를 넘으면 `…` 로 자르되 주소 가운데서는 자르지 않는다(D703) - `@example.test` 를
    잘라 낸 주소(`"review-owner·w…`)는 화면의 메일 판정을 빠져나가 MCP 줄의 글과 title 에 날 글로 남는다."""
    raw = strip_ansi(str(text or ""))
    raw = _URL.sub(lambda m: url_target(m.group(0)) or "<url>", raw)
    out = sanitize_field(raw, sys.maxsize)
    if len(out) > limit:
        cut = clip_outside_emails(out, limit - 1)
        out = cut if cut == out else cut + "…"
    return out or None


def home_label(path: Path, home: Path) -> str:
    """사용자 프로필 아래 경로는 `~` 로 — 화면 글을 짧게 하려는 것이지 가리려는 것이 아니다."""
    try:
        rel = Path(path).resolve().relative_to(Path(home).resolve())
    except (ValueError, OSError):
        return str(path)
    return "~/" + rel.as_posix() if str(rel) != "." else "~"
