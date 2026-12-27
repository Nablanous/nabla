"""API 의 흐르는 답(SSE)을 모아서 읽는다(D851).

답은 낱말마다 사건 하나로 온다. 하나씩 읽고 풀고 알리면 낱말 하나에 이벤트 루프가 0.05 ~ 0.16ms 를 쓴다 - 답 하나에는 아무 일도 아니지만 일꾼 수백이 함께 답하면 서버가 그 일만 하다
멈춘다. 그래서 온 것을 한꺼번에 꺼내 한 번에 푼다(`Frames`). 기다려도 되는 답이 여럿 함께 흐르면 다음에 읽기까지 쉬고, 그동안 온 것은 OS 가 들고 있는다.

모으는 것은 연결의 일이다. httpx 의 연결은 TLS 레코드마다, HTTP 의 조각마다 위로 한 번씩 올려 보내므로 모아 온 것이 도로 낱개가 된다. `fit` 은 쉬었다가 온 것을 한 번에 주고 조각들을
하나로 잇는 연결을 그 자리에 끼운다. 잇는 일(주소 · 프록시 · 인증서)은 라이브러리가 하던 그대로다. 끼우지 못하면 쉬지 않고 읽는다 - 답은 같고 느릴 뿐이다.
"""
from __future__ import annotations

import asyncio
import importlib.util
import json
import re
import ssl
import sys
from typing import Any, Callable, Optional

import httpcore
import httpx

EACH = 0.002                        # 함께 흐르는 답 하나마다 쉬는 시간 - 몇이 흐르든 모두 합쳐 1초에 오백 번쯤 깨어난다
LEAST, MOST = 0.05, 2.0             # 이보다 짧은 쉼에는 모이는 것이 없고, 이보다 오래 쉬면 답이 늦게 끝난다
TAIL = 2_000                        # 진단에 남기는 마지막 글자 수
_PATIENT: set["_Stream"] = set()    # 지금 흐르는, 기다려도 되는 답들의 연결


class Frames:
    """답 하나의 `data:` 줄들. 도는 한 번이 그사이 온 것 전부다 - 풀어 낸 JSON 객체의 목록이고, 못 푸는 줄은 건너뛴다. `raw` 에는 마지막 글만 남는다.

    `patient` 인 답은 함께 흐르는 것이 많을 때 쉬어 가며 읽는다. 화면 앞에서 사람이 기다리는 답에는 쓰지 않는다."""

    def __init__(self, resp: httpx.Response, *, patient: bool = False):
        self._bytes = resp.aiter_bytes()
        wire = resp.extensions.get("network_stream")
        self._wire = wire if patient and isinstance(wire, _Stream) else None
        self._alike = _Alike() if patient else None
        self._rest, self.raw, self._ended = b"", "", False

    async def __aenter__(self) -> "Frames":
        if self._wire is not None:
            self._wire.calm()
        return self

    async def __aexit__(self, *_exc: Any) -> None:
        self.hurry()

    def __aiter__(self) -> "Frames":
        return self

    async def __anext__(self) -> list[dict[str, Any]]:
        while not self._ended:
            try:
                data = await anext(self._bytes)
            except StopAsyncIteration:
                self._ended, data = True, b"\n"      # 줄바꿈 없이 끝난 마지막 줄도 줄이다
            if found := self._read(data):
                return found
        raise StopAsyncIteration

    def hurry(self) -> None:
        """답이 끝났다 - 남은 표지를 읽으려고 쉬지 않는다."""
        if self._wire is not None:
            self._wire.hurry()

    def _read(self, data: bytes) -> list[dict[str, Any]]:
        text = self._rest + data
        if b"\r" in text:
            text = text.replace(b"\r\n", b"\n").replace(b"\r", b"\n")
        whole, _, self._rest = text.rpartition(b"\n")
        found = [line[5:].strip() for line in whole.split(b"\n") if line.startswith(b"data:")]
        rows = [row for row in found if row and row != b"[DONE]"]
        if b"[DONE]" in found[-1:]:
            self.hurry()
        if not rows:
            return []
        self._remember(rows)
        if self._alike is not None:
            rows = self._alike.joined(rows)
        return [obj for obj in _parsed(rows) if isinstance(obj, dict)]

    def _remember(self, rows: list[bytes]) -> None:
        kept, size = [], 0
        for row in reversed(rows):
            kept.append(row[:800].decode("utf-8", "replace")[:200])
            size += len(kept[-1]) + 1
            if size > TAIL:
                break
        self.raw = "\n".join([*([self.raw] if self.raw else ()), *reversed(kept)])[-TAIL:]


def _parsed(rows: list[bytes]) -> list[Any]:
    """줄마다의 JSON. 한 배열로 이어 한 번에 푼다 - 깨진 줄이 섞여 그럴 수 없으면 하나씩 풀고 깨진 것은 버린다."""
    texts = [row.decode("utf-8", "replace") for row in rows]
    if len(texts) > 1:
        try:
            whole = json.loads(f"[{','.join(texts)}]")
            if len(whole) == len(texts):
                return whole
        except ValueError:
            pass
    out = []
    for text in texts:
        try:
            out.append(json.loads(text))
        except ValueError:
            continue
    return out


# 자라는 글 하나 말고는 비어 있는 `delta` 만 안다 - 그래야 이은 사건 하나가 낱개 여럿과 같은 뜻이다
_GROWS = re.compile(rb'"delta":\s*\{\s*(?:"\w+":\s*(?:null|""|\[\]|"assistant"|"\w+_delta")\s*,\s*)*'
                    rb'"(?:content|reasoning_content|reasoning|text|thinking|partial_json)":\s*"')
_STRING = re.compile(rb'[^"\\\x00-\x1f]*(?:\\(?:["\\/bfnrt]|u[0-9A-Fa-f]{4})[^"\\\x00-\x1f]*)*')     # JSON 이 받는 글만 - 깨진 낱말이 이웃을 데려가지 않게
_CLOSES = re.compile(rb'"\s*(?:,\s*"\w+":\s*(?:null|""|\[\])\s*)*\}')
_NOISE = re.compile(rb'"obfuscation":\s*"[^"\\]*"\s*\}')       # 글의 길이를 가리려고 사건마다 붙는 아무 글자


class _Alike:
    """낱말만 다른 사건들을 하나로 잇는다. 낱말마다의 사건은 거의 다 같은 글이고 자라는 글 한 칸만 다르다. 한 번 본 꼴과 앞뒤가 똑같은 줄은 풀지 않고
    그 칸의 글만 잇는다 - 받는 쪽은 그 글이 한 번에 온 것과 똑같이 읽는다. 모르는 꼴과 다른 칸이 바뀐 줄은 온 그대로 둔다."""

    def __init__(self) -> None:
        self._before, self._after, self._noisy = b"", b"", False

    def joined(self, rows: list[bytes]) -> list[bytes]:
        out: list[bytes] = []
        words: list[bytes] = []
        rest = b""

        def pour() -> None:
            if words:
                out.append(b"%b%b%b%b" % (self._before, b"".join(words), self._after, rest))
                words.clear()

        for row in rows:
            at = self._word(row)
            if at is None:
                pour()
                if not self._learn(row):
                    out.append(row)
                    continue
                at = self._word(row)
            words.append(row[len(self._before):at])
            rest = row[at + len(self._after):]
        pour()
        return out

    def _word(self, row: bytes) -> Optional[int]:
        """아는 꼴이면 자라는 글이 끝나는 자리."""
        if not self._before or not row.startswith(self._before):
            return None
        end = _STRING.match(row, len(self._before)).end()
        after = end + len(self._after)
        if not row.startswith(self._after, end):
            return None
        return end if (_NOISE.fullmatch(row, after) if self._noisy else after == len(row)) else None

    def _learn(self, row: bytes) -> bool:
        grows = _GROWS.search(row)
        if grows is None:
            return False
        end = _STRING.match(row, grows.end()).end()
        if _CLOSES.match(row, end) is None or row.count(b'"delta"') != 1:
            return False
        noise = _NOISE.search(row, end)
        self._noisy = noise is not None and noise.end() == len(row)
        self._before, self._after = row[:grows.end()], row[end:noise.start() if self._noisy else len(row)]
        return True


class Spoken:
    """본문 조각을 화면에 알린다. 기다려도 되는 답은 함께 온 조각을 사건 하나로 잇는다(`pour` 가 내보낸다) - 아니면 온 대로 하나씩이다."""

    def __init__(self, on_progress: Callable[[dict], None], nid: Any, *, patient: bool = False):
        self._emit, self._nid, self._patient = on_progress, nid, patient
        self._parts: list[str] = []

    def add(self, piece: str) -> None:
        self._parts.append(piece)
        if not self._patient:
            self.pour()

    def pour(self) -> None:
        if not self._parts:
            return
        text, self._parts = "".join(self._parts), []
        try:
            self._emit({"kind": "text", "text": text, "node": self._nid})
        except Exception:  # noqa: BLE001 — 표시 콜백이 호출을 죽이면 안 된다
            pass


# ── 모아서 주는 연결 ──────────────────────────────────────────────────────────

def fit(client: httpx.AsyncClient) -> bool:
    """이 클라이언트의 연결이 온 것을 모아서 주게 한다. 라이브러리의 속이 달라져 끼울 자리가 없으면 그대로 두고 False - 답은 똑같이 읽히고 느릴 뿐이다."""
    if importlib.util.find_spec("sniffio") is None:
        sys.modules["sniffio"] = None               # 라이브러리가 잠금 하나마다 이 모듈을 찾는다 - 없는 모듈은 그때마다 모든 폴더를 뒤진다(요청 하나에 다섯 번)
    done = False
    for transport in (getattr(client, "_transport", None), *getattr(client, "_mounts", {}).values()):
        pool = getattr(transport, "_pool", None)
        inner = getattr(pool, "_network_backend", None)
        if isinstance(inner, httpcore.AsyncNetworkBackend):
            pool._network_backend = _Backend(inner)
            done = True
    return done


class _Backend(httpcore.AsyncNetworkBackend):
    """잇는 일은 라이브러리의 뒷단이 하고, 이은 소켓을 읽는 쪽만 바꾼다."""

    def __init__(self, inner: httpcore.AsyncNetworkBackend):
        self._inner = inner

    async def connect_tcp(self, *args: Any, **kw: Any) -> httpcore.AsyncNetworkStream:
        return _taken(await self._inner.connect_tcp(*args, **kw))

    async def connect_unix_socket(self, *args: Any, **kw: Any) -> httpcore.AsyncNetworkStream:
        return _taken(await self._inner.connect_unix_socket(*args, **kw))

    async def sleep(self, seconds: float) -> None:
        await self._inner.sleep(seconds)


def _taken(stream: httpcore.AsyncNetworkStream) -> httpcore.AsyncNetworkStream:
    """라이브러리가 이은 소켓의 전송로를 넘겨받는다. 모르는 꼴이면 그 연결을 그대로 쓴다."""
    held = getattr(stream, "_stream", None)
    transport, before = getattr(held, "_transport", None), getattr(held, "_protocol", None)
    if not callable(getattr(transport, "set_protocol", None)) or not hasattr(before, "read_queue"):
        return stream
    wire = _Wire(transport)
    transport.set_protocol(wire)
    wire.got.extend(before.read_queue)
    wire.ended = bool(before.is_at_eof) or transport.is_closing()
    transport.resume_reading()
    return _Stream(wire, transport)


class _Wire(asyncio.Protocol):
    """소켓이 준 것을 쌓아 두고 읽는 쪽을 깨운다."""

    HIGH = 4 * 2**20                # 읽는 쪽이 이만큼 밀리면 소켓을 멈춘다

    def __init__(self, transport: Any):
        self.transport = transport      # 소켓의 전송로 - TLS 를 씌운 뒤에도 쉬고 깨는 것은 이쪽이다
        self.loop = asyncio.get_running_loop()
        self.got: list[bytes] = []
        self.size, self.resting, self.ended = 0, False, False
        self.error: Optional[BaseException] = None
        self.waiter: Optional[asyncio.Future] = None
        self.writable = asyncio.Event()
        self.writable.set()

    def data_received(self, data: bytes) -> None:
        self.got.append(bytes(data))
        self.size += len(data)
        if self.size > self.HIGH:
            self.rest()
        self._tell()

    def eof_received(self) -> bool:
        self.ended = True
        self._tell()
        return False

    def connection_lost(self, exc: Optional[BaseException]) -> None:
        self.ended, self.error = True, exc
        self._tell()
        self.writable.set()

    def pause_writing(self) -> None:
        self.writable.clear()

    def resume_writing(self) -> None:
        self.writable.set()

    def rest(self) -> None:
        if not self.resting and not self.transport.is_closing():
            self.transport.pause_reading()
            self.resting = True

    def wake(self) -> None:
        if self.resting:
            self.resting = False
            if not self.transport.is_closing():
                self.transport.resume_reading()

    def take(self) -> bytes:
        data = self.got[0] if len(self.got) == 1 else b"".join(self.got)
        self.got.clear()
        self.size = 0
        return data

    def _tell(self) -> None:
        if self.waiter is not None and not self.waiter.done():
            self.waiter.set_result(None)


class _Stream(httpcore.AsyncNetworkStream):
    """httpcore 가 읽고 쓰는 연결 하나. 읽을 때마다 온 것을 모두 준다."""

    def __init__(self, wire: _Wire, transport: Any):
        self._wire, self._transport = wire, transport      # 글은 이 전송로로 나간다(TLS 면 그것)
        self._answer = _Answer()
        self._begun = False             # 쉬어도 되는 답의 첫 글이 왔다 - 첫 글까지는 기다리지 않는다

    def calm(self) -> None:
        """이제부터 읽는 답은 기다려도 된다."""
        self._begun = False
        _PATIENT.add(self)

    def hurry(self) -> None:
        _PATIENT.discard(self)
        self._wire.wake()                            # 쉬던 채로 돌아간 연결은 상대가 끊은 것을 모른다

    async def read(self, max_bytes: int, timeout: Optional[float] = None) -> bytes:
        wire = self._wire
        if self._begun and self in _PATIENT and not wire.ended:
            nap = min(MOST, EACH * len(_PATIENT))
            if nap >= LEAST:
                wire.rest()
                await asyncio.sleep(nap)
        while True:
            rested = wire.resting
            wire.wake()
            if not wire.got and not wire.ended:
                await self._more(timeout)
            if rested:
                await asyncio.sleep(0)               # 쉬는 동안 모인 것은 깬 뒤 두 바퀴에 걸쳐 온다. Windows 는 쉬기 전에 걸어 둔 작은 읽기가 먼저 온다
                await asyncio.sleep(0)
            self._begun = True
            if not wire.got and wire.ended:
                if wire.error is not None:
                    raise httpcore.ReadError(str(wire.error) or type(wire.error).__name__) from wire.error
                return self._answer.last()
            if out := self._answer.feed(wire.take()):
                return out

    async def _more(self, timeout: Optional[float]) -> None:
        wire = self._wire
        wire.waiter = wire.loop.create_future()
        try:
            async with asyncio.timeout(timeout):
                await wire.waiter
        except TimeoutError as exc:
            raise httpcore.ReadTimeout() from exc
        finally:
            wire.waiter = None

    async def write(self, buffer: bytes, timeout: Optional[float] = None) -> None:
        if not buffer:
            return
        wire = self._wire
        self._answer.again()                         # 새 요청이다 - 다음에 오는 것은 새 답의 머리다
        if wire.ended or self._transport.is_closing():
            raise httpcore.WriteError("the connection is closed")
        self._transport.write(buffer)
        try:
            async with asyncio.timeout(timeout):
                await wire.writable.wait()
        except TimeoutError as exc:
            raise httpcore.WriteTimeout() from exc

    async def aclose(self) -> None:
        self._transport.abort()

    async def start_tls(self, ssl_context: ssl.SSLContext, server_hostname: Optional[str] = None, timeout: Optional[float] = None) -> "_Stream":
        wire = self._wire
        wire.wake()
        try:
            async with asyncio.timeout(timeout):
                secure = await wire.loop.start_tls(self._transport, wire, ssl_context, server_hostname=server_hostname)
        except TimeoutError as exc:
            self._transport.abort()
            raise httpcore.ConnectTimeout() from exc
        except OSError as exc:                       # 인증서가 틀린 것(`ssl.SSLError`)도 OSError 다
            self._transport.abort()
            raise httpcore.ConnectError(str(exc) or type(exc).__name__) from exc
        return _Stream(wire, secure)

    def get_extra_info(self, info: str) -> Any:
        if info == "is_readable":                    # 쉬는 연결에 무엇이 와 있으면 상대가 끊은 것이다. 이미 여기 와 있으므로 OS 에 묻지 않는다
            self._wire.wake()
            return bool(self._wire.got) or self._wire.ended or self._transport.is_closing()
        return self._transport.get_extra_info({"client_addr": "sockname", "server_addr": "peername"}.get(info, info))


_SIZE = re.compile(rb"([0-9A-Fa-f]{1,16})[ \t]*(?:;[^\r\n]*)?\r\n")
_CHUNKED = re.compile(rb"\r\ntransfer-encoding:[ \t]*chunked[ \t]*(?:\r\n|$)")
_EVENTS = re.compile(rb"\r\ncontent-type:[ \t]*text/event-stream")
_LONGEST_HEAD, _LONGEST_SIZE = 64 * 1024, 1024


class _Answer:
    """HTTP 답 하나의 꼴. 조각(chunked)으로 오는 SSE 면 함께 온 조각들을 한 조각으로 잇는다 - 글은 한 글자도 바뀌지 않는다. 그 밖의 답은 온 그대로 준다."""

    def __init__(self) -> None:
        self.again()

    def again(self) -> None:
        self._part = "head"             # 지금 어디를 읽는가 - 머리(head), 이어 줄 조각들(chunks), 손대지 않을 것(plain)
        self._held = b""                # 머리에서는 이미 지나간 머리, 조각에서는 아직 덜 온 크기 줄
        self._left, self._shut = 0, False       # 지금 조각에서 아직 안 온 글자 수, 그 글 뒤의 줄바꿈을 기다리는가

    def feed(self, data: bytes) -> bytes:
        return data if self._part == "plain" else self._head(data) if self._part == "head" else self._chunks(data)

    def last(self) -> bytes:
        """연결이 끝났다 - 아직 주지 않은 것이 있으면 그것부터 준다."""
        held, self._held = (self._held if self._part == "chunks" else b""), b""
        return held

    def _head(self, data: bytes) -> bytes:
        self._held += data
        end = self._held.find(b"\r\n\r\n")
        if end < 0:
            if len(self._held) > _LONGEST_HEAD:
                self._part, self._held = "plain", b""
            return data
        top, body = self._held[:end].lower(), self._held[end + 4:]
        self._held = b""
        seen = data[:len(data) - len(body)]
        if not re.match(rb"http/1\.[01] 1\d\d", top):          # 100 Continue 따위면 진짜 머리는 이다음이다
            self._part = "chunks" if _CHUNKED.search(top) and _EVENTS.search(top) else "plain"
        return seen + self.feed(body) if body else seen

    def _chunks(self, data: bytes) -> bytes:
        text = self._held + data
        at, parts, after = 0, [], None
        while True:
            if self._left:                           # 글이 덜 왔으면 온 만큼만 준다
                parts.append(text[at:at + self._left])
                at += len(parts[-1])
                self._left -= len(parts[-1])
                if self._left:
                    break
                self._shut = True
            if self._shut:
                if len(text) - at < 2:
                    break
                if text[at:at + 2] != b"\r\n":
                    after = text[at:]
                    break
                at, self._shut = at + 2, False
            size = _SIZE.match(text, at)
            if size is None:
                if text.find(b"\r\n", at) >= 0 or len(text) - at > _LONGEST_SIZE:
                    after = text[at:]                # 모르는 꼴 - 온 그대로 넘겨 라이브러리가 판정하게 한다
                break
            if not int(size[1], 16):
                after = text[at:]                    # 마지막 조각과 꼬리
                break
            at, self._left = size.end(), int(size[1], 16)
        if after is None:
            self._held = text[at:]
        else:
            self._part, self._held = "plain", b""
        whole = b"".join(parts)
        return (b"%x\r\n%b\r\n" % (len(whole), whole) if whole else b"") + (after or b"")
