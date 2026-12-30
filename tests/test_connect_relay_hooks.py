"""바깥 서비스의 요청(webhook)이 릴레이를 지나 PC 의 처리기에 닿는 길(D824) - 처리기는 흉내이고, 릴레이와 호스트 터널은 진짜다."""
from __future__ import annotations

import asyncio
import contextlib
import itertools
import json
import logging
import re
import socket
import time
from types import SimpleNamespace

import httpx
import pytest

from _guest_world import Person, Relay, manager, tunnel
from test_connect_e2e import _wait_until
from backend import connect_client, connect_hooks as wire, connect_protocol as cp
from backend.connect_relay import app as relay_app, hooks
from backend.connect_relay.broker import HOOK_WINDOW, RelayBroker

NOBODY = "dev_" + "a" * 26


def token(name: str = "triage.a1") -> str:
    return wire.token_of(b"k" * 32, name)


class Handler:
    """받은 요청을 적어 두고 `say` 로 답한다. `hold` 를 걸어 두면 그것이 열릴 때까지 답하지 않는다."""

    def __init__(self, say="accepted", *, known=None) -> None:
        self.say, self.known, self.got = say, known, []
        self.running = self.most = self.finished = 0
        self.hold = asyncio.Event()
        self.hold.set()

    async def deliver(self, request, key):
        self.got.append((request, key))
        self.running += 1
        self.most = max(self.most, self.running)
        try:
            await self.hold.wait()
            await asyncio.sleep(0.01)
            self.finished += 1
        finally:
            self.running -= 1
        if self.known is not None and request.token not in self.known:
            return "not_found"
        if isinstance(self.say, Exception):
            raise self.say
        return self.say


class Line:
    """연결의 한쪽 끝에 선 시험 - 다른 쪽이 보낸 말을 모은다."""

    def __init__(self) -> None:
        self.said = []

    async def send(self, text) -> None:                                           # PC 가
        self.said.append(json.loads(text))

    async def send_json(self, message) -> None:                                   # 릴레이가
        self.said.append(message)


class World:
    def __init__(self, relay, host, handler, web) -> None:
        self.relay, self.host, self.handler, self.web = relay, host, handler, web
        self.device = host.store.get_or_create_device_key()[2]
        self.runner = host.host_runner

    async def send(self, body=b"{}", *, to=None, device=None, method="POST", source="203.0.113.7", headers=(), query="") -> httpx.Response:
        url = f"{self.relay.url}/v1/devices/{device or self.device}/hooks/{to or token()}" + (f"?{query}" if query else "")
        return await self.web.request(method, url, content=body, headers=[("X-Forwarded-For", source), *headers])

    def left(self) -> tuple:
        """요청이 끝난 뒤 두 쪽에 남은 것. 아무것도 없으면 (0, 0, 0)."""
        conn = self.relay.app.state.relay.broker._hosts.get(self.device)
        return self.relay.app.state.hooks_held.total, len(conn.pending_hooks) if conn else 0, len(self.runner._hook_requests)


@contextlib.asynccontextmanager
async def world(tmp_path, monkeypatch, handler):
    with Relay(tmp_path) as relay:
        async with (tunnel(relay, tmp_path / "host", monkeypatch, Person("owner@example.test"), None, hooks=handler) as host,
                    httpx.AsyncClient(trust_env=False, timeout=30) as web):
            yield World(relay, host, handler, web)


def outcome(response: httpx.Response) -> tuple[int, str]:
    return response.status_code, response.json()["outcome"]


# ── 되는 길 ───────────────────────────────────────────────────────────────────────────
async def test_a_request_arrives_as_it_was_sent(tmp_path, monkeypatch):
    async with world(tmp_path, monkeypatch, Handler()) as w:
        body = bytes(range(256)) * 3
        answer = await w.send(body, method="PUT", query="a=1&b=%EA%B0%80&a=2", headers=[
            (b"X-GitHub-Event", b"issues"), (b"X-Title", "열린 이슈".encode()), (b"X-Old", b"caf\xe9"), (b"X-Tag", b"one"), (b"X-Tag", b"two"),
            (b"Cookie", b"session=private"), (b"Forwarded", b"for=1.2.3.4"), (b"Via", b"1.1 Caddy")])

        assert outcome(answer) == (202, "accepted") and answer.headers["cache-control"] == "no-store"
        [(request, key)] = w.handler.got
        assert key == w.host.hook_key()
        assert (request.token, request.method, request.query, request.body) == (token(), "PUT", "a=1&b=%EA%B0%80&a=2", body)
        assert abs(request.received_at - time.time()) < 30
        named = {name: request.headers[name] for name in ("x-github-event", "x-title", "x-old", "x-tag")}
        assert named == {"x-github-event": "issues", "x-title": "열린 이슈", "x-old": "café", "x-tag": "one, two"}
        assert not {"cookie", "host", "forwarded", "via", "x-forwarded-for", "content-length", "transfer-encoding", "connection"} & set(request.headers)
        assert w.host.hook_reach() == {"state": "ready", "relay_url": w.relay.url, "device_id": w.device}
        assert w.left() == (0, 0, 0)


async def test_bodies_up_to_a_megabyte_arrive_whole(tmp_path, monkeypatch):
    async def in_pieces(body):
        for start in range(0, len(body), 100_000):
            yield body[start:start + 100_000]

    async with world(tmp_path, monkeypatch, Handler()) as w:
        for size in (0, 1, wire.CHUNK, wire.CHUNK + 1, wire.MAX_BODY):
            body = (b"0123456789abcde\xff" * (size // 16 + 1))[:size]
            for content in (body, in_pieces(body)):                              # 길이를 밝힌 것과 밝히지 않은 것
                assert outcome(await w.send(content)) == (202, "accepted")
                assert w.handler.got.pop()[0].body == body
        for content in (b"x" * (wire.MAX_BODY + 1), in_pieces(b"x" * (wire.MAX_BODY + 1))):
            assert outcome(await w.send(content)) == (413, "too_large")
        assert w.handler.got == [] and w.left() == (0, 0, 0)


async def test_each_word_of_the_computer_has_its_status(tmp_path, monkeypatch):
    async with world(tmp_path, monkeypatch, Handler()) as w:
        for word, status in wire.OUTCOMES.items():
            w.handler.say = word
            answer = await w.send(to=token(word))
            assert outcome(answer) == (status, word) and answer.headers.get("retry-after") == ("60" if word == "busy" else None)


async def test_a_burst_waits_for_its_turn(tmp_path, monkeypatch):
    """GitHub 는 한 번의 push 로 수십 개를 한꺼번에 보내고, 거절당한 것을 다시 보내지 않는다."""
    async with world(tmp_path, monkeypatch, Handler()) as w:
        answers = await asyncio.gather(*(w.send(b"%d" % number, source=f"203.0.113.{number}") for number in range(40)))
        assert {outcome(answer) for answer in answers} == {(202, "accepted")}
        assert {request.body for request, _ in w.handler.got} == {b"%d" % number for number in range(40)}
        assert 1 < w.handler.most <= wire.HOST_CONCURRENCY and w.left() == (0, 0, 0)


# ── 닿지 않을 때 ─────────────────────────────────────────────────────────────────────────
async def test_the_answer_says_why_a_computer_cannot_take_it(tmp_path, monkeypatch):
    async with world(tmp_path, monkeypatch, None) as w:                          # 이 문을 모르는 옛 앱
        assert outcome(await w.send()) == (503, "outdated")
        assert w.host.hook_reach()["state"] == "unavailable"
        assert outcome(await w.send(device=NOBODY)) == (404, "not_found")
        await w.host.host_runner.stop()
        await _wait_until(lambda: not w.relay.app.state.relay.broker.is_online(w.device))
        answer = await w.send()
        assert outcome(answer) == (503, "offline") and answer.headers["retry-after"] == "60"


async def test_an_old_relay_leaves_the_door_closed(tmp_path, monkeypatch):
    monkeypatch.setattr(relay_app, "HOOK_VERSION", None)
    async with world(tmp_path, monkeypatch, Handler()) as w:
        assert w.host.hook_reach()["state"] == "unavailable" and outcome(await w.send()) == (503, "outdated")


async def test_odd_addresses_and_methods_are_turned_away_without_a_look(tmp_path, monkeypatch):
    async with world(tmp_path, monkeypatch, Handler()) as w:
        monkeypatch.setattr(w.relay.app.state.relay.store, "get_device", lambda _device: pytest.fail("nothing to look up"))
        for device, to in ((w.device, "nhk_short"), (w.device, token() + "x"), ("dev_nope", token()), (w.device.upper(), token())):
            assert outcome(await w.send(device=device, to=to)) == (404, "not_found")
        for method in ("GET", "HEAD", "DELETE"):                                  # 메신저의 미리보기가 주소를 열어도 돌지 않는다
            answer = await w.send(b"", method=method)
            assert answer.status_code == 405 and set(answer.headers["allow"].split(", ")) == set(wire.METHODS)
        assert w.handler.got == []


async def test_a_header_or_query_that_would_not_fit_is_refused_and_the_tunnel_stays(tmp_path, monkeypatch):
    async with world(tmp_path, monkeypatch, Handler()) as w:
        connected = w.runner._connected_at
        for headers, query in (([(f"X-{number}", "v") for number in range(wire.MAX_HEADERS + 1)], ""), ([("X-Big", "v" * wire.MAX_HEADER_BYTES)], ""),
                               ([], "q=" + "v" * wire.MAX_HEADER_BYTES), ([], "q=" + "v" * 60_000)):
            assert outcome(await w.send(headers=headers, query=query)) == (431, "headers_too_large")
        assert outcome(await w.send(headers=[("X-Quotes", '"\\' * 4000)])) == (202, "accepted")
        assert w.runner._connected_at == connected and len(w.handler.got) == 1


def test_a_flood_of_headers_is_not_read_to_the_end():
    """같은 이름의 머리글은 하나로 이어 붙인다. 그것을 다 읽고 나서 크기를 보면 요청 하나가 모두를 멈춘다."""
    lines = itertools.repeat((b"x", b""), 100_000)
    assert hooks._message(SimpleNamespace(method="POST", scope={"query_string": b"", "headers": lines})) is None
    assert sum(1 for _ in lines) > 90_000


# ── 늦거나 끊길 때 ────────────────────────────────────────────────────────────────────────
async def test_a_slow_computer_is_not_waited_for_and_nothing_stays_behind(tmp_path, monkeypatch):
    usual = wire.RELAY_TIMEOUT
    monkeypatch.setattr(wire, "RELAY_TIMEOUT", 3)                                 # 바쁜 PC 에서도 여덟이 모두 닿을 만큼
    async with world(tmp_path, monkeypatch, Handler()) as w:
        w.handler.hold.clear()
        held = [asyncio.create_task(w.send()) for _ in range(wire.HOST_CONCURRENCY)]
        await _wait_until(lambda: w.handler.running == wire.HOST_CONCURRENCY)
        monkeypatch.setattr(wire, "RELAY_TIMEOUT", 0.2)                           # 앞선 여덟의 시간은 이미 정해졌다
        answer = await w.send(b"late")                                            # 여덟이 비켜 주지 않는다
        assert outcome(answer) == (429, "busy") and answer.headers["retry-after"] == "60"
        assert {outcome(answer) for answer in await asyncio.gather(*held)} == {(504, "timeout")}
        monkeypatch.setattr(wire, "RELAY_TIMEOUT", usual)
        w.handler.hold.set()
        await _wait_until(lambda: w.left() == (0, 0, 0))
        assert w.handler.finished == wire.HOST_CONCURRENCY                        # 넘긴 것은 끝까지 받는다
        assert outcome(await w.send()) == (202, "accepted")


async def test_a_handler_gets_so_long_and_its_error_stays_out_of_the_log(tmp_path, monkeypatch, caplog):
    async with world(tmp_path, monkeypatch, Handler()) as w:
        with caplog.at_level(logging.DEBUG):
            for say in (ValueError("private words"), "private word", ["private"]):
                w.handler.say = say
                assert outcome(await w.send(b"private body", headers=[("Authorization", "private header")], query="private=query")) == (500, "failed")
            w.handler.hold.clear()
            monkeypatch.setattr(wire, "HOST_TIMEOUT", 0.2)
            assert outcome(await w.send(b"private body")) == (500, "failed")
        told = "\n".join(caplog.handler.format(record) for record in caplog.records if not record.name.startswith("http"))      # 보내는 쪽의 기록은 뺀다
        assert re.findall(r"a webhook failed \((\w+)\)", told) == ["ValueError", "ValueError", "TypeError", "TimeoutError"]
        assert "private" not in told and token() not in told and w.left() == (0, 0, 0)
        kept = b"".join(path.read_bytes() for path in tmp_path.rglob("*") if path.is_file())
        assert b"private" not in kept and token().encode() not in kept


async def test_a_computer_that_drops_off_is_reported_at_once(tmp_path, monkeypatch):
    async with world(tmp_path, monkeypatch, Handler()) as w:
        w.handler.hold.clear()
        asked = asyncio.create_task(w.send())
        await _wait_until(lambda: w.handler.running == 1)
        started = time.monotonic()
        w.runner._ws.transport.abort()
        assert outcome(await asked) == (503, "offline") and time.monotonic() - started < 3
        w.handler.hold.set()
        await _wait_until(lambda: w.handler.finished == 1)                        # 이미 넘긴 것은 연결이 끊겨도 끝까지 받는다
        assert await w.runner.wait_connected(timeout=8)
        await _wait_until(lambda: w.relay.app.state.relay.broker.is_online(w.device))
        assert outcome(await w.send()) == (202, "accepted") and w.left() == (0, 0, 0)


def _half_a_request(w, *, size: int, sent: bytes, source: str = "203.0.113.7") -> socket.socket:
    line = socket.create_connection(("127.0.0.1", int(w.relay.url.rsplit(":", 1)[1])))
    line.sendall(f"POST /v1/devices/{w.device}/hooks/{token()} HTTP/1.1\r\nHost: x\r\nX-Forwarded-For: {source}\r\nContent-Length: {size}\r\n\r\n".encode() + sent)
    return line


async def test_a_sender_that_leaves(tmp_path, monkeypatch):
    async with world(tmp_path, monkeypatch, Handler()) as w:
        with _half_a_request(w, size=1000, sent=b"ten bytes."):                   # 본문을 다 보내지 않고
            await _wait_until(lambda: w.left()[0] > 0)
        await _wait_until(lambda: w.left() == (0, 0, 0))
        assert w.handler.got == []

        w.handler.hold.clear()
        with _half_a_request(w, size=4, sent=b"body"):                            # 답을 기다리지 않고
            await _wait_until(lambda: w.handler.running == 1)
        await _wait_until(lambda: w.left()[:2] == (0, 0))
        w.handler.hold.set()
        await _wait_until(lambda: w.handler.finished == 1 and w.left() == (0, 0, 0))


async def test_a_body_that_trickles_in(tmp_path, monkeypatch):
    monkeypatch.setattr(hooks, "BODY_TIMEOUT", 0.3)
    async with world(tmp_path, monkeypatch, Handler()) as w:
        with _half_a_request(w, size=1000, sent=b"ten bytes.") as line:
            line.settimeout(5)
            answer = await asyncio.to_thread(line.recv, 4096)
        assert b" 408 " in answer.split(b"\r\n")[0] and w.handler.got == []
        await _wait_until(lambda: w.left() == (0, 0, 0))


async def test_only_a_few_pieces_are_on_the_way_until_the_computer_has_them():
    """느린 회선에 본문을 한꺼번에 밀어 넣으면 채팅이 그 뒤에서 기다린다."""
    broker, line, body = RelayBroker(), Line(), bytes(range(256)) * 4096
    conn = await broker.register_host(device_id=NOBODY, owner_user_id="owner", websocket=line, hooks=True)

    def pieces():
        return [said for said in line.said if said["type"] == "hook_body"]

    async def got(times=1):
        for _ in range(times):
            await broker.handle_host_json(conn, {"type": "hook_got"})
            await asyncio.sleep(0.005)

    async def says(asking, word):
        await broker.handle_host_json(conn, {"type": "hook_reply", "req_id": asking["req_id"], "outcome": word})

    await got(9)                                                                 # 온 것보다 많이 말해도 한꺼번에 더 오지 않는다
    asked = asyncio.create_task(broker.request_hook(NOBODY, {"token": token()}, body))
    await _wait_until(lambda: len(pieces()) == HOOK_WINDOW)
    await got()
    assert len(pieces()) == HOOK_WINDOW + 1
    await got(len(body) // wire.CHUNK)
    assert b"".join(cp.b64url_decode(said["chunk"]) for said in pieces()) == body
    await says(line.said[0], "accepted")
    assert await asked == "accepted"

    # 큰 것은 하나씩 간다 - 나란히 가면 느린 회선에서 모두 늦고, 작은 것이 들어갈 자리도 없다
    line.said.clear()
    asked = [asyncio.create_task(broker.request_hook(NOBODY, {"token": token()}, size * b"x")) for size in [len(body)] * wire.HOST_CONCURRENCY + [7]]
    await _wait_until(lambda: len(pieces()) == HOOK_WINDOW)
    await got(2)
    big, small = (said for said in line.said if said["type"] == "hook")
    assert (big["size"], small["size"]) == (len(body), 7) and small["req_id"] in [said["req_id"] for said in pieces()]
    await says(small, "accepted")
    assert await asked.pop() == "accepted"
    await got(len(body) // wire.CHUNK)
    assert {said["req_id"] for said in pieces()} == {big["req_id"], small["req_id"]}
    await says(big, "accepted")
    assert await asked.pop(0) == "accepted"
    await _wait_until(lambda: len({said["req_id"] for said in pieces()}) == 3)
    for one in asked:
        one.cancel()
    await got(HOOK_WINDOW)

    # 떠난 부른 쪽의 조각도 받았다고 하면 자리가 다시 빈다
    line.said.clear()
    asked = asyncio.create_task(broker.request_hook(NOBODY, {"token": token()}, body))
    await _wait_until(lambda: len(pieces()) == HOOK_WINDOW)
    asked.cancel()
    await got(HOOK_WINDOW)
    assert line.said[-1]["type"] == "hook_cancel" and len(pieces()) == HOOK_WINDOW and conn.hook_window._value == HOOK_WINDOW

    # 기다리던 것은 PC 가 떨어지는 대로 끝난다
    asked = [asyncio.create_task(broker.request_hook(NOBODY, {"token": token()}, size * b"x")) for size in [len(body)] * 3 + [HOOK_WINDOW * wire.CHUNK] * 9]
    await _wait_until(lambda: len(conn.pending_hooks) == wire.HOST_CONCURRENCY and conn.hook_window.locked())
    await broker.unregister_host(NOBODY, conn)
    assert await asyncio.wait_for(asyncio.gather(*asked), 2) == ["offline"] * len(asked)


# ── 퍼붓는 곳 ────────────────────────────────────────────────────────────────────────────
async def test_wrong_addresses_block_the_place_they_come_from_and_nobody_else(tmp_path, monkeypatch):
    async with world(tmp_path, monkeypatch, Handler(known={token()})) as w:
        tries = [outcome(await w.send(to=token(f"guess.{number}"), source="198.51.100.1")) for number in range(hooks.WRONG_TOKENS + 5)]
        assert tries == [(404, "not_found")] * hooks.WRONG_TOKENS + [(429, "rate_limited")] * 5
        assert len(w.handler.got) == hooks.WRONG_TOKENS                           # 막힌 것은 PC 에 가지 않는다
        assert outcome(await w.send(source="198.51.100.2")) == (202, "accepted")

        # 지운 Routine 을 계속 부르는 서비스는 PC 를 몇 번만 깨우고, 같은 곳에서 오는 맞는 주소는 막히지 않는다
        before = len(w.handler.got)
        assert {outcome(await w.send(to=token("deleted"), source="198.51.100.3")) for _ in range(hooks.WRONG_TOKENS + 5)} == {(404, "not_found")}
        assert len(w.handler.got) - before == hooks.GONE_AFTER
        assert outcome(await w.send(source="198.51.100.3")) == (202, "accepted")


async def test_one_address_and_one_place_have_a_limit_each(tmp_path, monkeypatch):
    monkeypatch.setattr(hooks, "WITH_ONE_TOKEN", 3)
    monkeypatch.setattr(hooks, "FROM_ONE_PLACE", 5)
    async with world(tmp_path, monkeypatch, Handler()) as w:
        sent = [outcome(await w.send(source=f"198.51.100.{number}")) for number in range(4)]
        assert sent == [(202, "accepted")] * 3 + [(429, "rate_limited")]
        sent = [outcome(await w.send(to=token(f"r.{number}"), source=f"2001:db8:1:2::{number}")) for number in range(6)]      # 한 사람의 /64
        assert sent == [(202, "accepted")] * 5 + [(429, "rate_limited")]
        assert outcome(await w.send(to=token("r.9"), source="2001:db8:1:3::1")) == (202, "accepted")


async def test_one_place_cannot_fill_the_relay(tmp_path, monkeypatch):
    monkeypatch.setattr(hooks, "MAX_HELD_FROM_ONE_PLACE", hooks.REQUEST_COST * 2)
    monkeypatch.setattr(hooks, "MAX_HELD", hooks.REQUEST_COST * 3)
    async with world(tmp_path, monkeypatch, Handler()) as w:
        with _half_a_request(w, size=9, sent=b""), _half_a_request(w, size=9, sent=b""):
            await _wait_until(lambda: w.left()[0] == hooks.REQUEST_COST * 2)
            answer = await w.send(b"")
            assert outcome(answer) == (503, "overloaded") and answer.headers["retry-after"] == "30"
            assert outcome(await w.send(b"", source="198.51.100.9")) == (202, "accepted")
            with _half_a_request(w, size=9, sent=b"", source="198.51.100.9"):
                await _wait_until(lambda: w.left()[0] == hooks.REQUEST_COST * 3)
                assert outcome(await w.send(b"", source="198.51.100.10")) == (503, "overloaded")
        await _wait_until(lambda: w.left() == (0, 0, 0))
        assert not w.relay.app.state.hooks_held.by_source


# ── PC 가 스스로 지키는 것 ────────────────────────────────────────────────────────────────
async def test_the_computer_keeps_the_agreement_even_if_the_relay_does_not(tmp_path, monkeypatch):
    monkeypatch.setattr(connect_client, "_HOOK_BODY_TIMEOUT_S", 0.05)
    runner, line, handler = manager(tmp_path / "pc", monkeypatch).host_runner, Line(), Handler()
    runner.hooks, runner.hooks_open, runner._ws = handler, True, line

    async def tell(kind, number, **fields):
        await runner._handle_control_json({"type": kind, "req_id": f"{number:024d}", **fields}, relay_url="", owner_user_id="")

    def begin(number, size=8, **change):
        return tell("hook", number, **{"token": token(), "method": "POST", "query": "", "headers": {}, "size": size, **change})

    def piece(number, body):
        return tell("hook_body", number, chunk=cp.b64url_encode(body))

    def said(kind):
        return [message for message in line.said if message["type"] == kind]

    # 꼴이 다른 것, 말해 준 것보다 많은 것, 읽을 수 없는 것
    for number, change in enumerate(({"token": "x"}, {"method": "GET"}, {"query": None}, {"headers": {"a": 1}}, {"size": -1}, {"size": wire.MAX_BODY + 1}, {"size": True})):
        await begin(number, **change)
    await begin(20)
    await piece(20, b"nine byte")
    await begin(21)
    await tell("hook_body", 21, chunk="***")
    assert [message["outcome"] for message in said("hook_reply")] == ["failed"] * 9 and not runner._hook_requests

    # 나머지가 오지 않는 것과 그만두라고 한 것은 처리기에 가지 않는다. 뒤늦은 조각도 그렇다
    await begin(30)
    await piece(30, b"half")
    await begin(31)
    await tell("hook_cancel", 31)
    await _wait_until(lambda: not runner._hook_requests)
    await piece(30, b"half")
    await piece(31, b"all of it")
    assert handler.got == [] and len(said("hook_reply")) == 9
    await _wait_until(lambda: len(said("hook_got")) == 5)                         # 조각마다 받았다고 한다 - 버린 것도, 읽을 수 없는 것도

    # 넘긴 것은 그만두라고 해도 끝까지 받고, 아홉째는 받지 않는다
    handler.hold.clear()
    for number in range(40, 49):
        await begin(number, size=0)
    await _wait_until(lambda: handler.running == wire.HOST_CONCURRENCY)
    assert said("hook_reply")[-1] == {"type": "hook_reply", "req_id": f"{48:024d}", "outcome": "busy"}
    await tell("hook_cancel", 40)
    handler.hold.set()
    await _wait_until(lambda: len(said("hook_reply")) == 18)
    assert handler.finished == wire.HOST_CONCURRENCY and not runner._hook_requests
