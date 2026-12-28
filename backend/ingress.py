"""사무실 LAN 리스너가 단 신호와 그 판정(LAN 파일럿 LP1).

LAN 의 브라우저는 `frontend/vite.lan.config.js` 의 HTTPS 리스너를 거쳐서만 백엔드에 닿는다(8000 은 루프백 바인드다). 리스너는 클라이언트가 보낸 신원 · 전달 머리가 든 요청을
**거절**하고(지우고 계속하지 않는다), 통과한 요청에만 자기 신호를 새로 단다.

**LAN 요청을 알아보는 입력은 둘이고, 어느 하나만 있어도 LAN 요청이다**(`is_lan`).

1. 표식 머리 `X-Nabla-Ingress` - 있으면 LAN 이다(값은 보지 않는다).
2. 리스너가 백엔드로 나올 때 쓰는 출발 주소 `127.0.0.2` - 머리와 무관한 TCP 신호다. Windows 에서 127.0.0.2 로 묶은 출발 주소가 서버에 그대로 보이는 것을 이 PC 에서 쟀다.

리스너는 이 둘에 더해 `X-Forwarded-For`(LAN 클라이언트 주소 하나)와 `X-Forwarded-Proto: https` 도 붙인다. **이 둘은 분류 입력이 아니다** - 기존 방어(`http_guard.local_ui_verdict` 의 자동 세션, `tailnet_login`)가 전달 흔적을
보고 막히도록 덧대는 제한된 보강이고, LAN 요청으로 알아본 뒤에는 `refusal` 이 모양(주소 하나 · `https`)을 잰다. 기계 토큰 Bearer 와 `/api/auth/login` 은 XFF 를 보지 않으므로 그 둘을 닫는 문은 1 · 2 뿐이다. 표식 · 출발 주소 없이 XFF
만 있는 요청은 LAN 이 아니라 D162 · D180 이 늘 다뤄 온 원격 요청이라, 유효한 토큰은 지금처럼 통한다(모든 XFF 를 LAN 으로 바꾸면 tailnet 경로가 깨진다 - 시험이 이 대조를 잰다).

표식은 권한을 **줄이기만** 한다. 표식을 지어 붙이는 쪽은 자기 권한을 낮출 뿐이고, 표식을 지우려면 리스너를 건너뛰어야 하는데 8000 은 루프백이라 LAN 에서 직접 닿지 못한다. 그래서
비밀 값이 필요 없다. 같은 PC 의 다른 프로세스가 표식을 **빼고** 보내는 것은 지금의 루프백 신뢰 모델(D162 의 잔여) 안이고 LAN 에 새로 열리는 길이 아니다.

판정은 uvicorn 의 proxy headers 모드와 무관하다 - 원시 머리 목록과 서버가 본 TCP 상대만 본다(`--no-proxy-headers` 일 때도 같다). 이 모듈의 문장은 영어 고정이고 요청의 값을 되비추지 않는다.

**tailnet 모드(LP2, D482).** 리스너가 tailnet 모드로 뜨면 붙는 길이 사무실 LAN 이 아니라 `tailscale serve` 지만 백엔드가 보는 신호는 같다 - 표식 값은 `tailnet` 이어도 판정에 쓰지 않는다. 달라지는 것은 셋이다.
(1) `NABLA_PUBLIC_ORIGIN`(`https://<pc>.<tailnet>.ts.net`)이 허용 출처에 더해진다. (2) 리스너가 `Tailscale-User-Login` 을 `X-Nabla-Tailnet-Login` 으로 옮겨 싣는데, 이것은 **로그인 때 Google 메일과 대조하는 보조 신호일 뿐**이다 -
인증에도 거절에도 쓰지 않는다(`advisory_login`). 많아야 하나이고 출력 가능한 ASCII 320자 이하여야 한다. (3) 원격 변경 메서드(POST · PUT · PATCH · DELETE)는 Origin 이 있어야 한다 - 브라우저는 같은 출처 POST 에도 Origin 을 싣는다.
"""
from __future__ import annotations

import ipaddress
import os
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from backend import http_guard

MARKER = "x-nabla-ingress"
_MARKER_BYTES = MARKER.encode("ascii")
LISTENER_SOURCE = "127.0.0.2"          # 리스너가 백엔드로 나올 때 묶는 출발 주소. `frontend/lan/settings.js` 의 `LISTENER_SOURCE` 와 같은 값(시험이 잰다)
ORIGINS_ENV = "NABLA_LAN_ORIGINS"
PUBLIC_ORIGIN_ENV = "NABLA_PUBLIC_ORIGIN"
MODE_ENV = "NABLA_LAN_MODE"            # 리스너 모드 - 없거나 `lan` 이면 사무실 LAN(LP1), 정확히 `tailnet` 이면 tailnet 모드(LP2). `frontend/lan/settings.js` 와 같다
TAILNET_MODE = "tailnet"               # 그 모드의 이름이자 tailnet 리스너가 찍는 표식의 값(`frontend/lan/ingressHeaders.js` 의 `stampTailnet`)
TAILNET_LOGIN = "x-nabla-tailnet-login"           # 리스너가 `Tailscale-User-Login` 을 옮겨 싣는 머리(있을 때만). 보조 신호다
TAILNET_LOGIN_MAX = 320

SIGN_IN = "Sign in with your Nabla account on this network"
ORIGIN_REFUSED = "Origin not allowed on this network"
FORWARD_REFUSED = "Forwarded headers are not allowed"
NOT_FOUND = "Not Found"
SHARED_ADDRESS = "Use the shared address"

# 리스너가 붙이는 머리 셋. 표식 요청에 이 셋은 (각각 정확히 한 번) 있어도 된다 - 나머지 전달 · 신원 머리는 리스너가 거절하므로 백엔드까지 올 수 없다.
_STAMPED = frozenset({MARKER, "x-forwarded-for", "x-forwarded-proto"})
_WRITE_FREE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
# `https://<label>(.<label>)*` - 포트 · 경로 · 질의 · 사용자 정보가 없는 출처 하나. 소문자로 접은 뒤 잰다.
_PUBLIC_ORIGIN = re.compile(r"https://[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)*")
# 자동 세션(`http_guard.local_ui_verdict`)과 loopback MCP 전송이 보는 흔적 목록 그대로 + 리스너가 더 막는 접두. 새 목록을 짓지 않는다.
_FORBIDDEN = http_guard.FORWARD_HEADERS
_FORBIDDEN_PREFIXES = http_guard.FORWARD_PREFIXES + ("cf-",)


def _heads(scope: dict[str, Any]) -> dict[str, list[str]]:
    """원시 머리 목록 → {소문자 이름: [값…]}. 같은 이름이 둘이면 둘 다 남는다 - 중복은 위조의 흔적이다."""
    out: dict[str, list[str]] = {}
    for name, value in scope.get("headers") or []:
        out.setdefault(name.decode("latin-1").lower(), []).append(value.decode("latin-1"))
    return out


def peer(scope: dict[str, Any]) -> str:
    """서버가 본 TCP 상대 주소(IPv4-mapped 는 풀어서). 없거나 주소가 아니면 빈 문자열이다."""
    try:
        address = ipaddress.ip_address((scope.get("client") or ("",))[0])
    except ValueError:
        return ""
    return str(getattr(address, "ipv4_mapped", None) or address)


_RELAY_KEY = "nabla.relay"
_RELAY = object()                      # 이 프로세스 안에서만 있는 값이라 네트워크로 들어온 요청은 흉내 낼 수 없다


def mark_relay(scope: dict[str, Any]) -> dict[str, Any]:
    """Nabla Connect 릴레이로 온 초대받은 사람의 요청(D780)이라고 적는다 - 봉투를 연 처리기(`people_guests`)만 부른다."""
    return {**scope, _RELAY_KEY: _RELAY}


def is_relay(scope: dict[str, Any]) -> bool:
    return scope.get(_RELAY_KEY) is _RELAY


_DEVICE_KEY = "nabla.device"


@dataclass(frozen=True)
class Device:
    """이 컴퓨터 앞의 사람이 `Remote access` 로 승인한 본인의 다른 컴퓨터(D883). 누구인지는 `jkt`(터널의 악수가 확인한 기기 열쇠의 지문)로만 가린다 - id 와 이름은 그 컴퓨터가 스스로 말한
    것이다. `let_in` 은 그 승인이 지금도 그대로인지 다시 본다. 답을 보낸 뒤에도 이어지는 일(로그인)이 부른다."""

    jkt: str
    device_id: str
    label: str
    let_in: Callable[[], bool] = field(compare=False, repr=False)


def mark_device(scope: dict[str, Any], device: Device) -> dict[str, Any]:
    """본인의 다른 컴퓨터가 터널로 한 부탁이라고 적는다 - 승인을 방금 확인한 처리기(`own_computers`)만 부른다. 값이 이 프로세스의 객체라 네트워크로 들어온 요청은 흉내 낼 수 없다."""
    return {**scope, _DEVICE_KEY: device}


def device(scope: dict[str, Any]) -> Device | None:
    found = scope.get(_DEVICE_KEY)
    return found if isinstance(found, Device) else None


def is_lan(scope: dict[str, Any]) -> bool:
    """다른 기기에서 온 요청인가 - LAN 리스너의 표식 머리가 있거나(값은 안 본다) TCP 상대가 리스너의 출발 주소거나, 릴레이로 왔다(D780 · D883)."""
    if is_relay(scope) or device(scope) is not None or any(name.lower() == _MARKER_BYTES for name, _ in scope.get("headers") or []):
        return True
    return peer(scope) == LISTENER_SOURCE


def tailnet_mode() -> bool:
    """이 백엔드가 tailnet 모드 리스너(LP2 - `tailscale serve` 뒤의 `127.0.0.1:5443`)를 쓰도록 설정됐는가 - `NABLA_LAN_MODE` 가 정확히 `tailnet` 이고 공개 출처(`NABLA_PUBLIC_ORIGIN`)가
    있다. 리스너의 설정 검사(`frontend/lan/settings.js`)와 같은 이름 · 같은 값이고, 리스너는 한 번에 한 모드만 뜬다. 요청마다 읽는다."""
    return os.environ.get(MODE_ENV) == TAILNET_MODE and bool(public_origin())


def via_tailnet_listener(scope: dict[str, Any]) -> bool:
    """원격 요청이 tailnet 모드 리스너를 지났는가 - 다른 기기의 owner 가 이 PC 와 같은 세션을 받는 유일한 길이다(D510, 자기 호스팅 설정). 다 맞아야 한다:
    (1) 원격 요청(`is_lan`), (2) 백엔드 설정이 tailnet 모드(`tailnet_mode`), (3) 리스너의 표식이 정확히 하나이고 값이 `tailnet` - 사무실 LAN 리스너(LP1)는 `lan` 을 찍고, 두 모드의 리스너 모두
    클라이언트가 보낸 `X-Nabla-*` 를 거절한다(LAN 의 기기가 표식을 지어 보내지 못한다), (4) Origin 이 있다면 공개 출처와 같다. 원격인가의 분류(`is_lan`)는 지금처럼 표식의 값을 보지 않는다.
    보조 신호인 tailnet 로그인(`X-Nabla-Tailnet-Login`)은 보지 않는다 - 인증 · 역할에 쓰지 않는 값이다(D486)."""
    if not is_lan(scope) or not tailnet_mode():
        return False
    heads = _heads(scope)
    marker = heads.get(MARKER, ())
    if len(marker) != 1 or marker[0] != TAILNET_MODE:
        return False
    origin = heads.get("origin", ())
    return not origin or (len(origin) == 1 and origin[0] == public_origin())


def public_origin() -> str:
    """`NABLA_PUBLIC_ORIGIN` 을 소문자로 접은 `https://<호스트>` 하나. 포트 · 경로 · 질의 · 사용자 정보가 있거나 https 가 아니거나 비어 있으면 빈 문자열이다 -
    동료가 브라우저 주소창에 치는 이름 그대로여야 하므로 모양을 느슨하게 받지 않는다. 요청마다 읽는다(기동 뒤에 바뀐 값을 따른다)."""
    value = os.environ.get(PUBLIC_ORIGIN_ENV, "").strip().rstrip("/").lower()
    return value if len(value) <= 260 and _PUBLIC_ORIGIN.fullmatch(value) else ""


def lan_origins() -> frozenset[str]:
    """`NABLA_LAN_ORIGINS`(쉼표 구분)의 `https://` 출처 + 공개 출처(`NABLA_PUBLIC_ORIGIN`, tailnet 모드 - LP2). 요청마다 읽는다 - 기동 뒤에 바뀐 값을 따른다.
    설정의 대소문자는 접는다(브라우저는 소문자로 보낸다)."""
    found = set()
    for raw in os.environ.get(ORIGINS_ENV, "").split(","):
        value = raw.strip().rstrip("/").lower()
        if value.startswith("https://") and len(value) > len("https://"):
            found.add(value)
    public = public_origin()
    if public:
        found.add(public)
    return frozenset(found)


def advisory_login(scope: dict[str, Any]) -> str | None:
    """리스너가 옮겨 실은 tailnet 로그인(`X-Nabla-Tailnet-Login`) - 정확히 하나이고 출력 가능한 ASCII 1 ~ 320자일 때만, 아니면 None. **보조 신호다**: 로그인 때 Google 메일과 대조한
    결과(`match` · `differs` · `absent`)만 기록하고 인증 · 거절 · 역할에는 쓰지 않는다. LAN 으로 분류된 요청에서만 부른다(루프백 요청의 이 머리는 아무 뜻이 없다)."""
    values = _heads(scope).get(TAILNET_LOGIN, ())
    return values[0] if len(values) == 1 and _login_shape(values[0]) else None


def _login_shape(value: str) -> bool:
    return 0 < len(value) <= TAILNET_LOGIN_MAX and all(0x20 <= ord(ch) <= 0x7E for ch in value)


def forwarded_trace(scope: dict[str, Any]) -> bool:
    """표식 없는 요청에 프록시 · 터널이 앞에 붙었다는 흔적(`http_guard.FORWARD_HEADERS` · `FORWARD_PREFIXES` - 자동 세션 · loopback MCP 전송이 보는 같은 목록)이 있는가.
    사람 여럿 모드(team_mode)에서는 이런 요청이 403 이다 - 옛 `tailscale serve → 5173 dev 서버` 길과 그 밖의 알아볼 수 있는 프록시가 닫힌다(LP2, D482)."""
    return any(name in http_guard.FORWARD_HEADERS or name.startswith(http_guard.FORWARD_PREFIXES) for name in _heads(scope))


def _is_address(value: str) -> bool:
    try:
        ipaddress.ip_address(value.strip())
    except ValueError:
        return False
    return True


def refusal(scope: dict[str, Any]) -> str | None:
    """LAN 요청이 리스너가 만든 모양이 아니면 거절 문장, 괜찮으면 None. 위조는 지우고 계속하지 않고 **거절**한다.

    - 표식은 정확히 한 번 있어야 한다(피어 신호만 있고 표식이 없으면 리스너가 표시하다 만 요청이다).
    - `X-Forwarded-For` 는 LAN 클라이언트 주소 하나, `X-Forwarded-Proto` 는 있다면 `https` 하나다.
    - 리스너가 붙이지 않는 전달 · 신원 머리(`Forwarded` · `X-Real-IP` · `Via` · `Tailscale-*` · `CF-*` · 그 밖의 `X-Forwarded-*` …)는 하나도 없어야 한다.
    - `X-Nabla-Tailnet-Login`(tailnet 모드의 보조 신호)은 많아야 하나이고 출력 가능한 ASCII 320자 이하다. 값은 어디에도 쓰지 않는다(`advisory_login`).
    - Origin 이 있다면 `NABLA_LAN_ORIGINS` · `NABLA_PUBLIC_ORIGIN` 의 출처와 정확히 같아야 한다(루프백 dev 출처 포함, `null` 도 거절). 비어 있는 설정은 어떤 Origin 도 받지 않는다.
      HTTP 변경 메서드(GET · HEAD · OPTIONS 가 아닌 것)는 Origin 이 **있어야** 한다(LP2).
    승인 키 · 기억 키 · 연결 열쇠 머리는 여기서 거절하지 않는다 - 자격이 아니라서 `ApiAuth` 가 그냥 건너뛰고 401 로 끝낸다.
    """
    heads = _heads(scope)
    if len(heads.get(MARKER, ())) != 1:
        return FORWARD_REFUSED
    forwarded = heads.get("x-forwarded-for", ())
    if len(forwarded) != 1 or not _is_address(forwarded[0]):
        return FORWARD_REFUSED
    proto = heads.get("x-forwarded-proto", ())
    if proto and (len(proto) != 1 or proto[0].strip().lower() != "https"):
        return FORWARD_REFUSED
    for name in heads:
        if name not in _STAMPED and (name in _FORBIDDEN or name.startswith(_FORBIDDEN_PREFIXES)):
            return FORWARD_REFUSED
    login = heads.get(TAILNET_LOGIN, ())
    if login and (len(login) != 1 or not _login_shape(login[0])):
        return FORWARD_REFUSED
    origin = heads.get("origin", ())
    if origin and (len(origin) != 1 or origin[0] not in lan_origins()):
        return ORIGIN_REFUSED
    if not origin and scope.get("type") == "http" and str(scope.get("method") or "GET").upper() not in _WRITE_FREE_METHODS:
        return ORIGIN_REFUSED
    return None


def cookie_secure(scope: dict[str, Any]) -> bool:
    """세션 쿠키에 `Secure` 를 붙이는가. 백엔드가 보는 scheme 은 리스너 뒤라 루프백 http 이므로, LAN 요청은 scheme 과 무관하게 언제나 참이다(D205).
    LAN 세션을 처음 만드는 LP2 의 라우트도 이 함수 하나를 쓴다."""
    return scope.get("scheme") in {"https", "wss"} or is_lan(scope)
