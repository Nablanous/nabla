"""본인의 다른 컴퓨터가 이 컴퓨터의 Nabla 앱에 직접 부탁하는 길의 틀과 양쪽 끝(D883).

    보는 앱 --(암호화된 터널)--> 릴레이 --(암호화된 터널)--> 부탁받는 컴퓨터의 `HostTunnelRunner` --> `Handler`

- **길은 이미 있는 터널이다.** 같은 계정이고 그 컴퓨터가 `Remote access` 로 승인한 기기만 터널을 연다. 기기 열쇠는 악수에서 확인되고, 프레임은 순번이 든 AES-256-GCM 이라
  릴레이는 읽지도 되풀이하지도 못한다. 이 모듈은 그 위에 "채팅 엔진이 아니라 앱에게 묻는다" 는 표시 하나를 더한다.
- **표시는 머리의 `nabla` 칸이다.** 루프백 프록시(`LocalDeviceProxy`)는 HTTP 요청에서 메서드 · 경로 · 머리글 셋만 옮겨 적으므로, 프록시에 닿기만 하는 프로세스나 에이전트는 이 칸을
  달 수 없다. 이 칸을 쓰는 것은 여기(`Line`)뿐이고, 그것을 부르는 것은 사람의 화면만 여는 `computers_api` 다.
- **옛 판은 기다리게 하지 않는다.** 머리의 메서드(`NABLA`)는 옛 판이 모르는 이름이라 채팅 엔진에 닿기 전에 곧바로 거절된다. 보는 쪽은 연결마다 한 번 먼저 묻고(`hello`), 그 답이
  온 뒤에만 내용을 보낸다. 그래서 옛 판에는 아무 내용도 가지 않는다.
- 무엇을 부를 수 있는지는 여기서 정하지 않는다. 부탁받는 앱이 요청마다 정한다(`route_capabilities.DEVICE_ROUTES`).
"""
from __future__ import annotations

import asyncio
import json
import re
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Protocol

from websockets.exceptions import WebSocketException

from backend import connect_protocol as cp
from backend.connect_errors import ConnectError
from backend.ingress import Device

if TYPE_CHECKING:
    from backend.connect_client import _ClientRelayTunnel

FIELD = "nabla"
METHOD = "NABLA"
VERSION = 1
REQUEST_MAX = 1024 * 1024
ANSWER_MAX = 8 * 1024 * 1024
HELLO_TIMEOUT_S = 15.0                   # 인사는 그 앱이 아는 것만 말한다
ANSWER_TIMEOUT_S = 90.0
METHODS = frozenset({"GET", "POST", "PUT", "PATCH", "DELETE"})
PATH = re.compile(r"/api(?:/[A-Za-z0-9_.:~%-]{1,200}){1,12}")
QUERY_MAX = 4096
_ANSWER_HEADERS = ("content-type", "retry-after")

REMOTE_ACCESS = "remote_access_needed"
UPDATE = "update_needed"


@dataclass(frozen=True)
class Question:
    """앱에게 하는 부탁 하나. `path` 가 없으면 무엇을 받는지 묻는 첫 인사다."""

    method: str = "GET"
    path: str = ""
    query: str = ""

    @property
    def is_hello(self) -> bool:
        return not self.path

    def head(self) -> dict[str, Any]:
        asked = {} if self.is_hello else {"method": self.method, "path": self.path, "query": self.query}
        return {"method": METHOD, "path": "/", "headers": [], FIELD: {"v": VERSION, **asked}}


@dataclass(frozen=True)
class Answer:
    status: int
    body: bytes = b""
    headers: Mapping[str, str] = field(default_factory=dict)


class Handler(Protocol):
    """부탁받는 앱 쪽(`own_computers.Door`)."""

    def opens(self) -> list[str]:
        """이 판이 받는 길들의 이름(`/api/<이름>/…`)."""

    async def call(self, device: Device, question: Question, body: bytes) -> Answer: ...


def valid_path(method: Any, path: Any, query: Any) -> bool:
    return (isinstance(method, str) and method in METHODS and isinstance(path, str) and PATH.fullmatch(path) is not None and ".." not in path
            and isinstance(query, str) and len(query) <= QUERY_MAX and all(" " < c <= "~" for c in query))


# ── 부탁받는 쪽 ───────────────────────────────────────────────────────────────────────
def question_in(head: Mapping[str, Any]) -> Question | None:
    """요청 머리가 앱에게 하는 부탁이면 그 부탁, 채팅 엔진의 요청이면 None. 꼴이 틀리면 `ProtocolError` 다."""
    if FIELD not in head:
        return None
    asked = head[FIELD]
    if head.get("method") != METHOD or not isinstance(asked, Mapping):
        raise cp.ProtocolError("unreadable question", code="invalid_question")
    if "path" not in asked:
        return Question()
    found = Question(*(asked.get(key) for key in ("method", "path", "query")))
    if not valid_path(found.method, found.path, found.query):
        raise cp.ProtocolError("unreadable question", code="invalid_question")
    return found


def problem(status: int, code: str, message: str) -> Answer:
    return Answer(status, json.dumps({"detail": message, "code": code}).encode(), {"content-type": "application/json"})


async def answer(handler: Handler, device: Device | None, question: Question, body: bytes) -> Answer:
    if device is None:                   # 맡기기만 승인한 기기이거나, 물은 뒤에 승인이 거두어졌다
        return problem(403, REMOTE_ACCESS, "Allow Remote access for this computer there first")
    if question.is_hello:
        return Answer(200, json.dumps({"opens": handler.opens(), "approved_only": True}).encode(), {"content-type": "application/json"})
    if question.path.split("/")[2] not in handler.opens():
        # 인사와 같은 왕복에 온 본문 없는 GET(D927)도 이 판이 열지 않는 길이면 처리기(`handler.call`)에 닿기 전에 거절한다
        return problem(409, UPDATE, "Update Nabla on that computer to do this from here")
    found = await handler.call(device, question, body)
    return found if len(found.body) <= ANSWER_MAX else problem(502, "answer_too_large", "That answer is too large to send")


def answer_frames(stream_id: int, found: Answer) -> Iterator[bytes]:
    headers = [[key, found.headers[key]] for key in _ANSWER_HEADERS if key in found.headers]
    yield cp.encode_json_frame(stream_id, cp.OP_HTTP_RES_HEAD, {"status": found.status, "headers": headers, FIELD: VERSION})
    for start in range(0, len(found.body), cp.STREAM_CHUNK_BYTES):
        yield cp.encode_inner_frame(stream_id, cp.OP_HTTP_RES_BODY, found.body[start:start + cp.STREAM_CHUNK_BYTES])
    yield cp.encode_inner_frame(stream_id, cp.OP_HTTP_RES_END, b"")


# ── 보는 쪽 ───────────────────────────────────────────────────────────────────────────
class _Refused(Exception):
    """그 컴퓨터가 물음을 통째로 돌려보냈다 - 이 문이나 이 길을 모르는 판이다."""


class _Lost(Exception):
    """답을 듣기 전에 끊겼다. `sent` 는 그 컴퓨터가 일을 시작했을 수 있는가다."""

    def __init__(self, sent: bool) -> None:
        super().__init__()
        self.sent = sent


class Line:
    """컴퓨터 하나의 앱에게 묻는 쪽. 그 컴퓨터가 무엇을 받는지는 연결마다 한 번 묻는다 - 다시 이어졌으면 그 사이에 업데이트했을 수 있다."""

    def __init__(self, tunnel: "Callable[[], _ClientRelayTunnel]") -> None:
        self._tunnel = tunnel                    # 그 컴퓨터와 끊기로 했으면 `ConnectError` 를 낸다. 다시 잇기 전에도 부른다
        self._hello: tuple[object, asyncio.Task[frozenset[str]]] | None = None

    def _ensure_hello(self, tunnel: "_ClientRelayTunnel") -> asyncio.Task[frozenset[str]]:
        if self._hello is None or self._hello[0] is not tunnel.connection or _failed(self._hello[1]):
            task = asyncio.create_task(self._greet(tunnel))
            task.add_done_callback(_failed)
            self._hello = tunnel.connection, task
        return self._hello[1]

    async def ask(self, question: Question, body: bytes = b"") -> Answer:
        """한 번 묻고 답을 받는다. 일을 맡기기 전에 끊긴 것은 한 번 다시 잇는다. 맡긴 뒤에 끊긴 쓰기는 다시 보내지 않는다 - 이미 했을 수 있다."""
        again = True
        while True:
            try:
                tunnel = await self._connected()
                if question.method == "GET" and not body:
                    return await self._ask_get(tunnel, question)
                await self._check(tunnel, question)
                return await self._exchange(tunnel, question, body)
            except _Refused:
                raise ConnectError(409, UPDATE, "Update Nabla on that computer to do this from here") from None
            except _Lost as exc:
                if exc.sent and question.method != "GET":
                    raise ConnectError(502, "connection_lost", "The connection was lost, so check that computer before you try again") from None
                if not again:
                    raise ConnectError(502, "unreachable", "Could not reach that computer") from None
                again = False

    async def _ask_get(self, tunnel: "_ClientRelayTunnel", question: Question) -> Answer:
        """본문 없는 GET 은 첫 인사와 같은 왕복에 함께 보낸다(D927). 인사가 이미 끝났으면 아는 길인지 먼저 잰다."""
        hello = self._ensure_hello(tunnel)
        if hello.done():
            if question.path.split("/")[2] not in await asyncio.shield(hello):
                raise _Refused
            return await self._exchange(tunnel, question, b"")
        asked = asyncio.create_task(self._exchange(tunnel, question, b""))
        try:
            opens = await asyncio.shield(hello)
        except BaseException:
            await _abandon(asked)
            raise
        if question.path.split("/")[2] not in opens:
            await _abandon(asked)
            raise _Refused
        return await asked

    async def _connected(self) -> "_ClientRelayTunnel":
        try:
            tunnel = self._tunnel()
            await tunnel.ensure_connected()
            return tunnel
        except ConnectError as exc:
            if exc.code == "tunnel_handshake_closed":
                raise ConnectError(503, "computer_offline", "That computer is off or not connected") from exc
            raise
        except (OSError, WebSocketException, cp.ProtocolError) as exc:
            raise ConnectError(502, "unreachable", "Could not reach that computer") from exc

    async def _check(self, tunnel: "_ClientRelayTunnel", question: Question) -> None:
        """이 연결의 그 컴퓨터가 이 길을 받는 판인가. 본문이 있는 물음은 이 답을 들은 뒤에만 보낸다(D883). 함께 온 부탁들은 인사 하나의 답을 같이 듣는다 - 말이 없는 컴퓨터를 차례로 기다리지 않는다."""
        hello = self._ensure_hello(tunnel)
        if question.path.split("/")[2] not in await asyncio.shield(hello):
            raise _Refused

    async def check_resume(self) -> None:
        """옛 앱은 서명한 '기존 승인만'을 모른다. 이미 승인된 터널에서 이 표시를 듣기 전에는 자격을 청하지 않는다."""
        try:
            found = await self._exchange(await self._connected(), Question())
        except _Lost:
            raise ConnectError(502, "unreachable", "Could not reach that computer") from None
        except _Refused:
            raise ConnectError(409, UPDATE, "Update Nabla on that computer to reconnect automatically") from None
        if found.status != 200:
            error = _error_in(found)
            # 인사에서 거절해도 자동 연결에는 자격을 청할 때와 같은 답을 준다.
            if found.status == 403 and error.code == REMOTE_ACCESS:
                raise ConnectError(403, "approval_denied", "Connect to that computer first")
            raise error
        if _json(found.body).get("approved_only") is not True:
            raise ConnectError(409, UPDATE, "Update Nabla on that computer to reconnect automatically")

    async def _greet(self, tunnel: "_ClientRelayTunnel") -> frozenset[str]:
        try:
            found = await self._exchange(tunnel, Question())
        except _Lost:
            raise _Lost(sent=False) from None                  # 인사만 갔다 - 맡긴 일은 아직 없다
        if found.status != 200:
            raise _error_in(found)
        opens = _json(found.body).get("opens")
        return frozenset(name for name in opens if isinstance(name, str)) if isinstance(opens, list) else frozenset()

    @staticmethod
    async def _exchange(tunnel: "_ClientRelayTunnel", question: Question, body: bytes = b"") -> Answer:
        stream_id, queue = tunnel.allocate_stream()
        sent = ended = False
        try:
            async with asyncio.timeout(HELLO_TIMEOUT_S if question.is_hello else ANSWER_TIMEOUT_S):
                await tunnel.send_frame(cp.encode_json_frame(stream_id, cp.OP_HTTP_REQ_HEAD, question.head()))
                for start in range(0, len(body), cp.STREAM_CHUNK_BYTES):
                    await tunnel.send_frame(cp.encode_inner_frame(stream_id, cp.OP_HTTP_REQ_BODY, body[start:start + cp.STREAM_CHUNK_BYTES]))
                sent = True                      # 그 컴퓨터는 이 마지막 프레임을 받아야 일을 시작한다
                await tunnel.send_frame(cp.encode_inner_frame(stream_id, cp.OP_HTTP_REQ_END, b""))
                status, headers, pieces, size = 0, {}, [], 0
                while (item := await queue.get()) is not None:
                    opcode, payload = item
                    if opcode == cp.OP_HTTP_RES_HEAD:
                        meta = cp.decode_json_payload(payload)
                        if meta.get(FIELD) != VERSION or type(meta.get("status")) is not int or not 200 <= meta["status"] < 600:
                            raise _Refused
                        status, headers = meta["status"], _known(meta.get("headers"))
                    elif opcode == cp.OP_HTTP_RES_BODY:
                        size += len(payload)
                        if size > ANSWER_MAX:
                            raise ConnectError(502, "answer_too_large", "That computer sent too much to show")
                        pieces.append(payload)
                    elif opcode == cp.OP_HTTP_RES_END and status:
                        ended = True
                        return Answer(status, b"".join(pieces), headers)
                    elif opcode == cp.OP_STREAM_RST:
                        ended = True
                        if cp.decode_json_payload(payload).get("code") == "invalid_method":
                            raise _Refused
                        raise ConnectError(502, "computer_failed", "That computer could not do this")
                ended = True
                raise _Lost(sent)
        except TimeoutError as exc:
            raise ConnectError(504, "computer_slow", "That computer took too long to answer") from exc
        except cp.ProtocolError as exc:
            raise ConnectError(502, "computer_failed", "That computer sent an answer Nabla could not read") from exc
        except (OSError, WebSocketException) as exc:
            raise _Lost(sent) from exc
        finally:
            tunnel.release_stream(stream_id, expected_q=queue)
            if not ended:
                tunnel.give_up_stream(stream_id)


async def _abandon(task: "asyncio.Task[Any]") -> None:
    """인사가 거절·실패했을 때 함께 보낸 본문 없는 GET 작업을 취소하고 끝까지 거둔다(D927)."""
    if not task.done():
        task.cancel()
    try:
        await task
    except BaseException:
        pass


def _failed(asked: "asyncio.Task[Any]") -> bool:
    return asked.done() and (asked.cancelled() or asked.exception() is not None)


def _known(raw: Any) -> dict[str, str]:
    pairs = raw if isinstance(raw, list) else []
    return {pair[0]: pair[1] for pair in pairs
            if isinstance(pair, list) and len(pair) == 2 and pair[0] in _ANSWER_HEADERS and isinstance(pair[1], str) and re.fullmatch(r"[ -~]{1,200}", pair[1])}


def _json(body: bytes) -> dict[str, Any]:
    try:
        found = json.loads(body)
    except (ValueError, RecursionError):
        return {}
    return found if isinstance(found, dict) else {}


def _error_in(found: Answer) -> ConnectError:
    if found.status == 403 and _json(found.body).get("code") == REMOTE_ACCESS:
        return ConnectError(403, REMOTE_ACCESS, "Allow Remote access for this computer on that one first")
    return ConnectError(502, "computer_failed", "That computer could not do this")
