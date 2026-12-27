"""선택적 HTTP GZip 압축 미들웨어.

설치본의 빌드 정적 자산(`frontend/dist/assets/*.js`, `*.css`)과 큰 JSON API 응답을
전송 시 gzip 압축한다. 다음 경로와 응답은 건드리지 않는다:
- 비-HTTP 스코프(WebSocket · lifespan) 및 `HEAD` 요청
- `/api/runtime` 및 `/api/runtime/*`(단일 출처 런타임 역프록시가 원본 인코딩과 SSE 를 그대로 전달)
- SSE(`text/event-stream`) 및 이미 압축된 바이너리(이미지 · 글꼴 · 영상 · zip 등)
- 이미 `Content-Encoding` 이 붙은 응답, 1xx/204/206(`Content-Range` 포함)/304 응답, `minimum_size` 미만 응답
- 이 PC 의 창과 프로그램이 바로 부른 `/api/*`(D827): 망을 건너지 않아 얻는 것이 없는데, 620KB 를 줄이는 10ms 동안 이벤트 루프가 다른 요청을 받지 못한다

RFC 9110 §8.8.3.3 · §13.1.2 · §13.1.3 · §13.2.2 · §15.4.5 캐시 규약을 지킨다:
- 압축 가능한 표현(gzip·identity `200` 및 조건부 `304`)에 일관되게 `Vary: Accept-Encoding` 을 붙인다.
- gzip 표현은 identity 와 다른 `ETag`(`W/"<tag>-gzip"`)를 낸다.
- gzip 허용 `GET` 의 조건부 헤더(`If-None-Match` · `If-Modified-Since`)는 정적 파일 본문을 읽지 않는 `HEAD`
  메타데이터 프로브로 먼저 선택 표현(gzip vs identity)을 확정해 `Range`/`If-Range` 보다 앞서 판정하고(`304` 시
  디스크 읽기 0바이트), `HEAD` 를 받지 않는 동적 라우트는 `GET` 응답의 최종 표현을 기준으로 판정한다.
- `http.response.pathsend` 확장은 gzip 대상 요청에서 비활성화하고, 모의 앱이 직접 보내도 보류된 응답 머리를 먼저 내보낸다.

`ASIDE` 보다 큰 응답은 스레드에서 줄인다(D851). zlib 는 줄이는 동안 인터프리터를 놓으므로 그 사이 이벤트 루프가 다른 요청을 받는다 - 조각이 만 개인 스웜의 기록은 십몇 MB 다.
"""
from __future__ import annotations

import asyncio
import gzip
import re
import zlib
from datetime import datetime, timezone
from typing import Any, Awaitable, Callable

from backend import runtime_proxy

Scope = dict[str, Any]
Receive = Callable[[], Awaitable[dict[str, Any]]]
Send = Callable[[dict[str, Any]], Awaitable[None]]
ASGIApp = Callable[[Scope, Receive, Send], Awaitable[None]]

ASIDE = 256 * 1024              # 이보다 큰 응답은 이벤트 루프 밖에서 줄인다(바이트)

_COMPRESSIBLE_EXACT = frozenset({
    "application/json",
    "application/javascript",
    "application/x-javascript",
    "application/wasm",
    "application/xml",
    "image/svg+xml",
})
_ETAG_RE = re.compile(r'^(W/)?"([^"]*)"$')
_ETAG_TOKEN_RE = re.compile(r'(?:W/)?"([^"]*)"')
_GZIP_ETAG_SUFFIX = "-gzip"
_NOT_MODIFIED_HEADERS = frozenset({
    b"cache-control",
    b"content-location",
    b"date",
    b"etag",
    b"expires",
    b"last-modified",
    b"vary",
})
_MONTHS = {
    "Jan": 1, "Feb": 2, "Mar": 3, "Apr": 4, "May": 5, "Jun": 6,
    "Jul": 7, "Aug": 8, "Sep": 9, "Oct": 10, "Nov": 11, "Dec": 12,
}
_WEEKDAYS = {
    "Mon": 0, "Tue": 1, "Wed": 2, "Thu": 3, "Fri": 4, "Sat": 5, "Sun": 6,
    "Monday": 0, "Tuesday": 1, "Wednesday": 2, "Thursday": 3, "Friday": 4, "Saturday": 5, "Sunday": 6,
}
_IMF_FIXDATE_RE = re.compile(
    r"^(Mon|Tue|Wed|Thu|Fri|Sat|Sun), (\d{2}) (Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec) (\d{4}) (\d{2}):(\d{2}):(\d{2}) GMT$"
)
_RFC850_DATE_RE = re.compile(
    r"^(Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday), (\d{2})-(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)-(\d{2}) (\d{2}):(\d{2}):(\d{2}) GMT$"
)
_ASCTIME_DATE_RE = re.compile(
    r"^(Mon|Tue|Wed|Thu|Fri|Sat|Sun) (Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec) ( \d|\d{2}) (\d{2}):(\d{2}):(\d{2}) (\d{4})$"
)


def _parse_qvalue(params: list[str]) -> float:
    q_val = 1.0
    for param in params:
        if param.startswith("q="):
            try:
                parsed = float(param[2:].strip())
            except ValueError:
                return 0.0
            q_val = parsed if 0.0 <= parsed <= 1.0 else 0.0
    return q_val


def _negotiate_gzip(headers: Any) -> tuple[bool, bool]:
    """`Accept-Encoding` 을 RFC 9110 §12.5.3 에 따라 해석해 `(use_gzip, force_gzip)` 을 돌려준다.

    - `use_gzip`: `gzip` 이 허용(q > 0)되고 명시적 `identity`(또는 `*`)의 q 값이 `gzip` 보다 크지 않을 때 참.
    - `force_gzip`: `use_gzip` 이면서 `identity` 가 명시적으로 제외(`identity;q=0` 또는 `identity` 없는 `*;q=0`)된 때 참 —
      이 경우 `minimum_size` 미만인 압축 가능 응답도 `identity` 대신 gzip 으로 인코딩한다.
    """
    gzip_q: float | None = None
    identity_q: float | None = None
    star_q: float | None = None
    for name, value in headers or ():
        if name.lower() != b"accept-encoding":
            continue
        text = value.decode("latin-1")
        for item in text.split(","):
            parts = [part.strip().lower() for part in item.split(";") if part.strip()]
            if not parts:
                continue
            coding = parts[0]
            if coding in ("gzip", "x-gzip"):
                q_val = _parse_qvalue(parts[1:])
                gzip_q = q_val if gzip_q is None else max(gzip_q, q_val)
            elif coding == "identity":
                q_val = _parse_qvalue(parts[1:])
                identity_q = q_val if identity_q is None else max(identity_q, q_val)
            elif coding == "*":
                q_val = _parse_qvalue(parts[1:])
                star_q = q_val if star_q is None else max(star_q, q_val)
    eff_gzip = gzip_q if gzip_q is not None else (star_q if star_q is not None else 0.0)
    if eff_gzip <= 0.0:
        return False, False
    explicit_identity = identity_q if identity_q is not None else star_q
    if explicit_identity is not None and explicit_identity > eff_gzip:
        return False, False
    identity_forbidden = explicit_identity is not None and explicit_identity <= 0.0
    return True, identity_forbidden


def _accepts_gzip(headers: Any) -> bool:
    """`Accept-Encoding` 이 `gzip` 표현 선택을 허용하는가(RFC 9110 §12.5.3)."""
    return _negotiate_gzip(headers)[0]


def _is_compressible_content_type(content_type: str) -> bool:
    media = content_type.split(";", 1)[0].strip().lower()
    if not media or media == "text/event-stream":
        return False
    if media.startswith("text/"):
        return True
    if media in _COMPRESSIBLE_EXACT:
        return True
    return media.endswith("+json") or media.endswith("+xml")


def _to_gzip_etag(raw_etag: str) -> str:
    match = _ETAG_RE.match(raw_etag.strip())
    if not match:
        return raw_etag
    tag = match.group(2)
    if tag.endswith(_GZIP_ETAG_SUFFIX):
        return f'W/"{tag}"'
    return f'W/"{tag}{_GZIP_ETAG_SUFFIX}"'


def _extract_conditional_headers(
    raw_headers: list[tuple[bytes, bytes]],
) -> tuple[list[tuple[bytes, bytes]], list[str], list[str]]:
    """`If-None-Match` · `If-Modified-Since` 를 뽑아내고 안쪽 앱에 넘길 헤더 목록에서 제거한다."""
    stripped: list[tuple[bytes, bytes]] = []
    if_none_match: list[str] = []
    if_modified_since: list[str] = []
    for name, value in raw_headers:
        lower = name.lower()
        if lower == b"if-none-match":
            if_none_match.append(value.decode("latin-1"))
            continue
        if lower == b"if-modified-since":
            if_modified_since.append(value.decode("latin-1"))
            continue
        stripped.append((name, value))
    return stripped, if_none_match, if_modified_since


def _strip_range_headers(raw_headers: list[tuple[bytes, bytes]]) -> list[tuple[bytes, bytes]]:
    return [(k, v) for k, v in raw_headers if k.lower() not in (b"range", b"if-range")]


def _header_value(raw_headers: list[tuple[bytes, bytes]], target: bytes) -> str | None:
    for name, value in raw_headers:
        if name.lower() == target:
            return value.decode("latin-1")
    return None


def _opaque_etag(raw_etag: str) -> str | None:
    match = _ETAG_RE.match(raw_etag.strip())
    return match.group(2) if match else None


def _parse_http_date(raw: str) -> datetime | None:
    """RFC 9110 §5.6.7 · RFC 5322 §3.3 의 세 HTTP-date 형식을 달력 범위와 요일까지 엄격히 파싱한다."""
    text = raw.strip()
    m = _IMF_FIXDATE_RE.match(text)
    if m:
        day_name, day, mon, year, hh, mm, ss = (
            m.group(1), int(m.group(2)), _MONTHS[m.group(3)], int(m.group(4)), int(m.group(5)), int(m.group(6)), int(m.group(7))
        )
    else:
        m = _RFC850_DATE_RE.match(text)
        if m:
            day_name = m.group(1)
            yy = int(m.group(4))
            now_year = datetime.now(timezone.utc).year
            century = (now_year // 100) * 100
            year = century + yy
            if year > now_year + 50:
                year -= 100
            day, mon, hh, mm, ss = int(m.group(2)), _MONTHS[m.group(3)], int(m.group(5)), int(m.group(6)), int(m.group(7))
        else:
            m = _ASCTIME_DATE_RE.match(text)
            if not m:
                return None
            day_name, mon, day, hh, mm, ss, year = (
                m.group(1), _MONTHS[m.group(2)], int(m.group(3)), int(m.group(4)), int(m.group(5)), int(m.group(6)), int(m.group(7))
            )
    try:
        dt = datetime(year, mon, day, hh, mm, ss, tzinfo=timezone.utc)
    except ValueError:
        return None
    if dt.weekday() != _WEEKDAYS[day_name]:
        return None
    return dt


def _is_not_modified(
    final_headers: list[tuple[bytes, bytes]],
    if_none_match: list[str],
    if_modified_since: list[str],
) -> bool:
    """RFC 9110 §13.1.2(`If-None-Match` 약비교 · `*`) · §13.1.3(`If-Modified-Since`)을 최종 선택 표현 기준으로 판정한다."""
    if if_none_match:
        # RFC 9110 §13.1.2: `*` 는 ETag 유무와 무관하게 현재 표현이 존재하면 참이다.
        for header in if_none_match:
            if header.strip() == "*":
                return True
        resp_etag = _header_value(final_headers, b"etag")
        if resp_etag is None:
            return False
        resp_opaque = _opaque_etag(resp_etag)
        if resp_opaque is None:
            return False
        for header in if_none_match:
            for match in _ETAG_TOKEN_RE.finditer(header):
                if match.group(1) == resp_opaque:
                    return True
        return False

    # RFC 9110 §13.1.3: `If-Modified-Since` 는 단일 HTTP-date 여야 하며 중복 · 유효하지 않은 날짜는 무시한다.
    if len(if_modified_since) == 1:
        ims_dt = _parse_http_date(if_modified_since[0])
        last_modified = _header_value(final_headers, b"last-modified")
        lm_dt = _parse_http_date(last_modified) if last_modified else None
        if ims_dt is not None and lm_dt is not None:
            return ims_dt >= lm_dt
    return False


def _filter_304_headers(final_headers: list[tuple[bytes, bytes]]) -> list[tuple[bytes, bytes]]:
    return [(k, v) for k, v in final_headers if k.lower() in _NOT_MODIFIED_HEADERS]


def _inspect_response_headers(raw_headers: list[tuple[bytes, bytes]]) -> tuple[str, bool, bool, int | None]:
    content_type = ""
    has_encoding = False
    has_content_range = False
    declared_length: int | None = None
    for k, v in raw_headers:
        lk = k.lower()
        if lk == b"content-encoding":
            has_encoding = True
        elif lk == b"content-range":
            has_content_range = True
        elif lk == b"content-type":
            content_type = v.decode("latin-1")
        elif lk == b"content-length":
            try:
                declared_length = int(v.decode("ascii").strip())
            except ValueError:
                declared_length = None
    return content_type, has_encoding, has_content_range, declared_length


async def _empty_receive() -> dict[str, Any]:
    return {"type": "http.request", "body": b"", "more_body": False}


def _merge_vary_accept_encoding(raw_headers: list[tuple[bytes, bytes]]) -> list[tuple[bytes, bytes]]:
    headers: list[tuple[bytes, bytes]] = []
    vary_tokens: list[str] = []
    vary_seen: set[str] = set()
    for name, value in raw_headers:
        if name.lower() == b"vary":
            for token in value.decode("latin-1").split(","):
                cleaned = token.strip()
                if cleaned and cleaned.lower() not in vary_seen:
                    vary_seen.add(cleaned.lower())
                    vary_tokens.append(cleaned)
            continue
        headers.append((name, value))
    if "*" not in vary_seen and "accept-encoding" not in vary_seen:
        vary_tokens.append("Accept-Encoding")
    headers.append((b"vary", ", ".join(vary_tokens).encode("latin-1")))
    return headers


def _with_gzip_headers(
    raw_headers: list[tuple[bytes, bytes]],
    *,
    content_length: int | None,
) -> list[tuple[bytes, bytes]]:
    base = _merge_vary_accept_encoding(raw_headers)
    headers: list[tuple[bytes, bytes]] = []
    for name, value in base:
        lower = name.lower()
        if lower in (b"content-length", b"accept-ranges"):
            continue
        if lower == b"etag":
            headers.append((name, _to_gzip_etag(value.decode("latin-1")).encode("latin-1")))
            continue
        headers.append((name, value))
    headers.append((b"content-encoding", b"gzip"))
    if content_length is not None:
        headers.append((b"content-length", str(content_length).encode("ascii")))
    return headers


def _vary_eligible_for_206(content_type: str, has_encoding: bool) -> bool:
    if has_encoding:
        return False
    media = content_type.split(";", 1)[0].strip().lower()
    return _is_compressible_content_type(media) or media == "multipart/byteranges"


class SelectiveGZipMiddleware:
    """SSE · 역프록시 · 범위 응답 · 바이너리를 건너뛰는 경량 ASGI GZip 미들웨어."""

    def __init__(self, app: ASGIApp, *, minimum_size: int = 1024, compresslevel: int = 5) -> None:
        self.app = app
        self.minimum_size = minimum_size
        self.compresslevel = compresslevel

    def _select_probe_headers(
        self,
        probe_status: int | None,
        probe_headers: list[tuple[bytes, bytes]],
        *,
        allow_unknown_length: bool = False,
        use_gzip: bool = True,
        force_gzip: bool = False,
    ) -> tuple[list[tuple[bytes, bytes]] | None, bool]:
        """`HEAD` 응답 머리에서 최종 선택 표현의 `(헤더, will_gzip)` 을 계산한다."""
        if probe_status != 200:
            return None, False
        p_type, p_has_enc, p_has_range, p_len = _inspect_response_headers(probe_headers)
        if p_has_enc or p_has_range or not _is_compressible_content_type(p_type):
            return probe_headers, False
        if not use_gzip or (not force_gzip and p_len is not None and p_len < self.minimum_size):
            return _merge_vary_accept_encoding(probe_headers), False
        if force_gzip or p_len is not None or allow_unknown_length:
            return _with_gzip_headers(probe_headers, content_length=None), True
        return None, False

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return
        path = str(scope.get("path") or "")
        if path == "/api/runtime" or path.startswith("/api/runtime/"):
            await self.app(scope, receive, send)
            return

        method = str(scope.get("method") or "GET").upper()
        raw_req_headers = list(scope.get("headers") or ())
        client_accepts_gzip, force_gzip = _negotiate_gzip(raw_req_headers)
        if client_accepts_gzip and not force_gzip and path.startswith("/api/") and not runtime_proxy.is_remote_caller(scope):
            client_accepts_gzip = False
        is_get = method == "GET"
        is_head = method == "HEAD"
        if_none_match: list[str] = []
        if_modified_since: list[str] = []
        stripped_headers = raw_req_headers
        if is_get or is_head:
            stripped_headers, if_none_match, if_modified_since = _extract_conditional_headers(raw_req_headers)
        has_conditional = bool(if_none_match or if_modified_since)
        inner_scope = scope
        extensions = scope.get("extensions")
        has_pathsend = isinstance(extensions, dict) and "http.response.pathsend" in extensions
        strip_pathsend = has_pathsend and (client_accepts_gzip or has_conditional)
        if has_conditional or strip_pathsend:
            inner_scope = dict(scope)
            if has_conditional:
                inner_scope["headers"] = stripped_headers
            if strip_pathsend:
                inner_scope["extensions"] = {k: v for k, v in extensions.items() if k != "http.response.pathsend"}

        # `HEAD` 요청도 `GET` 과 동일한 표현 메타데이터(`ETag` · `Content-Encoding` · `Vary`)와 조건부 `304` 를 낸다(RFC 9110 §8.6 · §9.3.2).
        # RFC 9110 §14.2: `Range` 는 `GET` 에만 정의되므로 `HEAD` 에서는 인코딩 선택과 무관하게 `Range` · `If-Range` 를 무시한다.
        if is_head:
            head_scope = inner_scope
            if any(k.lower() in (b"range", b"if-range") for k, _ in (inner_scope.get("headers") or ())):
                head_scope = dict(inner_scope)
                head_scope["headers"] = _strip_range_headers(list(inner_scope.get("headers") or ()))
            head_discard = False

            async def send_head(message: dict[str, Any]) -> None:
                nonlocal head_discard
                if head_discard:
                    return
                if message.get("type") != "http.response.start":
                    await send(message)
                    return
                status = int(message.get("status") or 200)
                raw_headers = list(message.get("headers") or ())
                if status == 304:
                    has_etag = any(k.lower() == b"etag" for k, _ in raw_headers)
                    await send({**message, "headers": _merge_vary_accept_encoding(raw_headers)} if has_etag else message)
                    return
                if status == 206:
                    c_type, h_enc, _, _ = _inspect_response_headers(raw_headers)
                    final_headers = _merge_vary_accept_encoding(raw_headers) if _vary_eligible_for_206(c_type, h_enc) else raw_headers
                    if has_conditional and _is_not_modified(final_headers, if_none_match, if_modified_since):
                        head_discard = True
                        await send({"type": "http.response.start", "status": 304, "headers": _filter_304_headers(final_headers)})
                        await send({"type": "http.response.body", "body": b"", "more_body": False})
                        return
                    await send({**message, "headers": final_headers})
                    return
                if status == 200:
                    final_headers, _ = self._select_probe_headers(
                        200,
                        raw_headers,
                        allow_unknown_length=True,
                        use_gzip=client_accepts_gzip,
                        force_gzip=force_gzip,
                    )
                    assert final_headers is not None
                    if has_conditional and _is_not_modified(final_headers, if_none_match, if_modified_since):
                        head_discard = True
                        await send({"type": "http.response.start", "status": 304, "headers": _filter_304_headers(final_headers)})
                        await send({"type": "http.response.body", "body": b"", "more_body": False})
                        return
                    await send({**message, "headers": final_headers})
                    return
                await send(message)

            await self.app(head_scope, receive, send_head)
            return

        # RFC 9110 §12.5.3 · §13.2.2 · §14.2: 콘텐츠 협상(`Accept-Encoding`)이 먼저 선택 표현을 정한다.
        # 조건부 요청은 인코딩과 무관하게 선택 표현 기준으로 검증(`304`, 0바이트 읽기)하고,
        # gzip 표현이 선택되면 `Range` 를 무시(`200 gzip`), identity 표현이면 `Range` 를 통과(`206`)시킨다.
        has_range = is_get and any(k.lower() == b"range" for k, _ in raw_req_headers)
        evaluate_on_get = has_conditional
        if has_conditional or (client_accepts_gzip and has_range):
            probe_scope = dict(inner_scope)
            if "path_params" in probe_scope and isinstance(probe_scope["path_params"], dict):
                probe_scope["path_params"] = dict(probe_scope["path_params"])
            probe_scope["method"] = "HEAD"
            probe_scope["headers"] = _strip_range_headers(list(inner_scope.get("headers") or ()))
            probe_status: int | None = None
            probe_headers: list[tuple[bytes, bytes]] = []

            async def probe_send(message: dict[str, Any]) -> None:
                nonlocal probe_status, probe_headers
                if message.get("type") == "http.response.start":
                    probe_status = int(message.get("status") or 200)
                    probe_headers = list(message.get("headers") or ())

            await self.app(probe_scope, _empty_receive, probe_send)
            p_final, p_will_gzip = self._select_probe_headers(
                probe_status,
                probe_headers,
                use_gzip=client_accepts_gzip,
                force_gzip=force_gzip,
            )
            if p_final is not None:
                if has_conditional and _is_not_modified(p_final, if_none_match, if_modified_since):
                    await send({
                        "type": "http.response.start",
                        "status": 304,
                        "headers": _filter_304_headers(p_final),
                    })
                    await send({"type": "http.response.body", "body": b"", "more_body": False})
                    return
                if p_will_gzip and has_range:
                    inner_scope = dict(inner_scope)
                    inner_scope["headers"] = _strip_range_headers(list(inner_scope.get("headers") or ()))
                evaluate_on_get = False

        bypass = False
        discard_body = False
        started = False
        initial_message: dict[str, Any] | None = None
        compressor: Any = None

        async def _send_304(final_headers: list[tuple[bytes, bytes]]) -> None:
            nonlocal discard_body, started
            started = True
            discard_body = True
            await send({
                "type": "http.response.start",
                "status": 304,
                "headers": _filter_304_headers(final_headers),
            })
            await send({"type": "http.response.body", "body": b"", "more_body": False})

        async def send_compressed(message: dict[str, Any]) -> None:
            nonlocal bypass, discard_body, started, initial_message, compressor
            msg_type = message.get("type")
            if discard_body:
                return
            if msg_type == "http.response.start":
                status = int(message.get("status") or 200)
                raw_headers = list(message.get("headers") or ())
                if status == 304:
                    bypass = True
                    has_etag = any(k.lower() == b"etag" for k, _ in raw_headers)
                    if has_etag:
                        await send({**message, "headers": _merge_vary_accept_encoding(raw_headers)})
                    else:
                        await send(message)
                    return
                if status == 206:
                    bypass = True
                    c_type, h_enc, _, _ = _inspect_response_headers(raw_headers)
                    if _vary_eligible_for_206(c_type, h_enc):
                        await send({**message, "headers": _merge_vary_accept_encoding(raw_headers)})
                    else:
                        await send(message)
                    return
                if status < 200 or status == 204:
                    bypass = True
                    await send(message)
                    return
                content_type, has_encoding, has_content_range, declared_length = _inspect_response_headers(raw_headers)
                if has_encoding or has_content_range or not _is_compressible_content_type(content_type):
                    if evaluate_on_get and status == 200 and _is_not_modified(raw_headers, if_none_match, if_modified_since):
                        await _send_304(raw_headers)
                        return
                    bypass = True
                    await send(message)
                    return
                # 압축 가능한 표현이면 identity 응답에도 Vary: Accept-Encoding 을 일관되게 실어 캐시가 두 표현을 섞지 않게 한다.
                if not client_accepts_gzip or (not force_gzip and declared_length is not None and declared_length < self.minimum_size):
                    final_headers = _merge_vary_accept_encoding(raw_headers)
                    if evaluate_on_get and status == 200 and _is_not_modified(final_headers, if_none_match, if_modified_since):
                        await _send_304(final_headers)
                        return
                    bypass = True
                    await send({**message, "headers": final_headers})
                    return
                initial_message = message
                return

            if bypass:
                await send(message)
                return

            if msg_type != "http.response.body":
                # 모의 앱 등이 http.response.pathsend 같은 비-body 이벤트를 보내면 보류한 응답 머리를 먼저 전송한다.
                if not started and initial_message is not None:
                    raw_headers = list(initial_message.get("headers") or ())
                    final_headers = _merge_vary_accept_encoding(raw_headers)
                    if (
                        evaluate_on_get
                        and int(initial_message.get("status") or 200) == 200
                        and _is_not_modified(final_headers, if_none_match, if_modified_since)
                    ):
                        await _send_304(final_headers)
                        return
                    started = True
                    bypass = True
                    await send({**initial_message, "headers": final_headers})
                await send(message)
                return

            body = bytes(message.get("body") or b"")
            more_body = bool(message.get("more_body", False))

            if not started:
                started = True
                assert initial_message is not None
                status = int(initial_message.get("status") or 200)
                raw_headers = list(initial_message.get("headers") or ())
                if not more_body:
                    if not force_gzip and len(body) < self.minimum_size:
                        final_headers = _merge_vary_accept_encoding(raw_headers)
                        if evaluate_on_get and status == 200 and _is_not_modified(final_headers, if_none_match, if_modified_since):
                            await _send_304(final_headers)
                            return
                        await send({**initial_message, "headers": final_headers})
                        await send(message)
                        return
                    if len(body) > ASIDE:
                        compressed = await asyncio.to_thread(gzip.compress, body, compresslevel=self.compresslevel)
                    else:
                        compressed = gzip.compress(body, compresslevel=self.compresslevel)
                    final_headers = _with_gzip_headers(raw_headers, content_length=len(compressed))
                    if evaluate_on_get and status == 200 and _is_not_modified(final_headers, if_none_match, if_modified_since):
                        await _send_304(final_headers)
                        return
                    await send({**initial_message, "headers": final_headers})
                    await send({**message, "body": compressed, "more_body": False})
                    return

                final_headers = _with_gzip_headers(raw_headers, content_length=None)
                if evaluate_on_get and status == 200 and _is_not_modified(final_headers, if_none_match, if_modified_since):
                    await _send_304(final_headers)
                    return
                compressor = zlib.compressobj(self.compresslevel, zlib.DEFLATED, 16 + zlib.MAX_WBITS)
                await send({**initial_message, "headers": final_headers})
                chunk = compressor.compress(body) if body else b""
                if chunk:
                    await send({**message, "body": chunk, "more_body": True})
                return

            assert compressor is not None
            chunk = compressor.compress(body) if body else b""
            if not more_body:
                chunk += compressor.flush()
                await send({**message, "body": chunk, "more_body": False})
            elif chunk:
                await send({**message, "body": chunk, "more_body": True})

        await self.app(inner_scope, receive, send_compressed)
