"""웹 칸의 주소 판정(D554) — 데스크톱 셸 `desktop/src/browser/policy.js` 의 `topLevelVerdict` · `subframeVerdict` 와 같은 표다.

엔진은 사람의 PC 에서 돌지만 앱과 남남이다. 앱 문서를 칸에 실으면 그 칸이 로컬 자동 세션을 받아 앱을 조종하는 문이 된다 — 그래서 앱 출처는 어느 프레임에서도
열지 않는다(D189 1). 값은 넷이다: `allow` · `app` · `scheme`(http(s) 밖의 웹 · 브라우저 내부 스킴) · `external`(다른 앱을 부르는 스킴).
같은 표가 두 곳에 있으니 `tests/surface/test_web_engine_policy.py` 가 node 로 `policy.js` 를 돌려 답을 대조한다.
"""
from __future__ import annotations

import ipaddress
import re
from typing import Collection, Optional
from urllib.parse import SplitResult, urlsplit

MAX_URL = 2048
MAX_TITLE = 200

_INTERNAL_SCHEMES = frozenset({"file", "javascript", "data", "blob", "about", "chrome", "chrome-untrusted", "chrome-extension",
                               "devtools", "view-source", "filesystem", "ws", "wss", "ftp"})
_SUBFRAME_DOCUMENTS = frozenset({"about", "data", "blob", "javascript"})
_V4 = re.compile(r"^127\.\d{1,3}\.\d{1,3}\.\d{1,3}$")


def _split(url: str) -> Optional[SplitResult]:
    if not isinstance(url, str) or not url or len(url) > 8192:
        return None
    try:
        parts = urlsplit(url)
        parts.port                                          # 잘못된 포트는 여기서 ValueError 다
    except ValueError:
        return None
    return parts if parts.scheme else None


def bare_host(hostname: Optional[str]) -> str:
    return (hostname or "").lower().rstrip(".")


def is_loopback_host(hostname: Optional[str]) -> bool:
    """이 PC 로 돌아오는 이름인가. 이상한 IPv4 꼴(127.1 · 0x7f.0.0.1)은 Chromium 이 점 넷으로 바꾼 뒤에 요청 가로채기에 온다 — 여기서 따로 풀지 않는다."""
    host = bare_host(hostname)
    if host == "localhost" or host.endswith(".localhost") or host == "0.0.0.0" or _V4.match(host):
        return True
    try:
        addr = ipaddress.ip_address(host.strip("[]"))
    except ValueError:
        return False
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
        addr = addr.ipv4_mapped
    return addr.is_loopback or addr.is_unspecified


def effective_port(parts: SplitResult) -> Optional[int]:
    if parts.port is not None:
        return parts.port
    return {"https": 443, "wss": 443, "http": 80, "ws": 80}.get(parts.scheme.lower())


def origin_key(url: str) -> Optional[tuple[str, str, Optional[int]]]:
    parts = _split(url)
    return (parts.scheme.lower(), bare_host(parts.hostname), effective_port(parts)) if parts else None


def is_app_url(url: str, app_ports: Collection[int], origins: Collection[tuple] = ()) -> bool:
    """앱의 포트로 가는 루프백이면 이름의 꼴 · 스킴 · 경로와 상관없이 앱이다(셸의 `isAppUrl`). 허용 출처에 적힌 이름(tailnet · LAN 의 앱 주소)도 앱이다 —
    그 이름으로 이 PC 에서 나가는 요청은 사람의 신원을 달 수 있다."""
    parts = _split(url)
    if not parts:
        return False
    return (is_loopback_host(parts.hostname) and effective_port(parts) in app_ports) or origin_key(url) in origins


def _scheme_verdict(scheme: str) -> str:
    return "scheme" if scheme in _INTERNAL_SCHEMES else "external"


def top_level_verdict(url: str, app_ports: Collection[int], origins: Collection[tuple] = ()) -> str:
    """최상위 이동(사람이 친 주소 · 링크 · 리디렉트 · 새 칸)의 판정. 최상위는 https · http 만이다(D189 5)."""
    parts = _split(url)
    if parts is None:
        return "scheme"
    scheme = parts.scheme.lower()
    if scheme not in ("http", "https"):
        return _scheme_verdict(scheme)
    if not parts.hostname:
        return "scheme"
    return "app" if is_app_url(url, app_ports, origins) else "allow"


def subframe_verdict(url: str, app_ports: Collection[int], origins: Collection[tuple] = ()) -> str:
    """하위 프레임의 판정 — 앱 출처는 어느 프레임에서도 열지 않는다. about: · data: · blob: · javascript: 프레임은 페이지 안의 일이라 둔다."""
    parts = _split(url)
    if parts is None:
        return "scheme"
    scheme = parts.scheme.lower()
    if scheme in ("http", "https"):
        return "app" if is_app_url(url, app_ports, origins) else "allow"
    return "allow" if scheme in _SUBFRAME_DOCUMENTS else _scheme_verdict(scheme)


def typed_url(url: object) -> Optional[str]:
    """사람 · 에이전트가 준 주소가 칸에 실을 수 있는 꼴인가 — 화면의 `parseAddress` 가 이미 고친 절대 주소만 받는다. 아니면 None."""
    if not isinstance(url, str) or not url or len(url) > MAX_URL:
        return None
    parts = _split(url)
    if parts is None or parts.scheme.lower() not in ("http", "https") or not parts.hostname or parts.username or parts.password:
        return None
    return url


def host_of(url: Optional[str]) -> str:
    parts = _split(url or "")
    return bare_host(parts.hostname) if parts else ""


def cap_title(title: object) -> str:
    return title[:MAX_TITLE] if isinstance(title, str) else ""
