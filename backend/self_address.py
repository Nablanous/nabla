"""이 서버가 자기 자식 프로세스에게 알려 주는 자기 주소 한 곳(D645) — 승인 훅(claude PreToolUse) · 기억 MCP 다리 · 터미널 턴 훅이 이 주소로 돌아온다.

정본은 환경변수 `NABLA_API_BASE` 하나다. 서버를 띄우는 길이 묶은 포트로 넣는다 — `python -m backend.serve`(`backend/serve.py`, 데스크톱 셸이 쓴다) ·
`scripts/windows/serve-backend.ps1`(상주) · `scripts/windows/preview.ps1` · 서버를 띄우는 시험(`tests/_serve_env.py` 등).

**값이 없거나 루프백 HTTP 주소가 아니면 None 이고, 부르는 쪽은 그 기능을 닫는다(fail closed).** 승인 훅이 필요한 호출은 시작하지 않고, 기억 다리와
터미널 턴 훅은 붙이지 않는다. 예전에는 없으면 `http://127.0.0.1:8000` 을 썼다 — 8000 이 아닌 포트에 띄운 격리 · 시험 인스턴스의 승인 훅이 그
기본값으로 같은 PC 의 상주 서버에 그 인스턴스의 승인 열쇠를 보냈다(PR #570 의 실측 E2E, 상주가 401 로 거절한 요청 13건). 주소는 짐작하지 않는다.

`nabla run` CLI 는 서버가 아니라 사람이 띄운 서버의 클라이언트라 이 규칙 밖이다 — 그쪽 기본값(`approval_client` · `memory.keys.MemoryKeyClient` ·
`cli_api`)은 그대로다.
"""
from __future__ import annotations

import os
from typing import Any, Optional
from urllib.parse import urlsplit

ENV = "NABLA_API_BASE"
LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
# 화면 · run 경고에 그대로 뜨는 문장이라 영어다
MISSING = ("This Nabla server doesn't know its own address (NABLA_API_BASE), so it won't send approval or memory "
           "requests anywhere. Set NABLA_API_BASE to the loopback URL it listens on, such as http://127.0.0.1:8000.")


def loopback_origin(raw: Any) -> Optional[str]:
    """`http(s)://<루프백>:<포트>` 하나 - 경로 · 질의 · 조각 · 사용자 정보가 없을 때만(끝의 `/` 는 걷는다). 아니면 None."""
    if not isinstance(raw, str) or not raw.strip() or len(raw) > 200:
        return None
    try:
        parts = urlsplit(raw.strip())
        port = parts.port
    except ValueError:
        return None
    if parts.scheme not in ("http", "https") or parts.username or parts.password or parts.query or parts.fragment:
        return None
    if parts.path not in ("", "/") or (parts.hostname or "").lower() not in LOOPBACK_HOSTS:
        return None
    host = parts.hostname.lower()
    netloc = (f"[{host}]" if ":" in host else host) + (f":{port}" if port else "")
    return f"{parts.scheme}://{netloc}"


def own_base() -> Optional[str]:
    """`NABLA_API_BASE` 가 이 PC 의 루프백 HTTP 주소(포트까지)면 끝 `/` 를 뗀 그 값, 아니면 None. 승인 훅(`approval_hook.py`)이 받는 꼴과 같다."""
    raw = (os.environ.get(ENV) or "").strip()
    if not raw:
        return None
    try:
        address = urlsplit(raw)
        port = address.port
    except ValueError:
        return None
    if (address.scheme != "http" or address.hostname not in LOOPBACK_HOSTS or port is None
            or address.username is not None or address.password is not None
            or address.path not in ("", "/") or address.query or address.fragment):
        return None
    return raw.rstrip("/")
