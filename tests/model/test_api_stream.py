"""흐르는 답을 모아서 읽기(`backend/api_stream.py`, D851) - 줄을 푸는 것, HTTP 의 조각을 잇는 것, 진짜 소켓 위의 연결(평문 · TLS · 프록시), 여럿이 함께 부를 때의 풀.

외부 네트워크는 쓰지 않는다 - 서버는 이 시험이 루프백의 임시 포트에 띄운 것뿐이다.
"""
from __future__ import annotations

import asyncio
import contextlib
import gzip
import json
import random
import ssl
from types import SimpleNamespace

import h11
import httpx
import pytest

from backend import api_stream, loopback_peer

SSE = b"HTTP/1.1 200 OK\r\nContent-Type: text/event-stream; charset=utf-8\r\nTransfer-Encoding: chunked\r\n\r\n"


def chunk(data: bytes) -> bytes:
    return b"%x\r\n%b\r\n" % (len(data), data)


def event(n: int, text: str = "word") -> bytes:
    return b"data: " + json.dumps({"n": n, "text": text}, ensure_ascii=False).encode() + b"\n\n"


class Parts(httpx.AsyncByteStream):
    def __init__(self, parts):
        self._parts = parts

    async def __aiter__(self):
        for part in self._parts:
            yield part


async def read(parts, **kw):
    """`(온 것마다의 목록들, 진단에 남은 글)`."""
    async with api_stream.Frames(httpx.Response(200, stream=Parts(parts)), **kw) as frames:
        return [rows async for rows in frames], frames.raw


# ── 줄을 푼다 ─────────────────────────────────────────────────────────────────

BODY = (': a comment\n\nevent: message\ndata: {"n": 1, "text": "가나다"}\n\ndata: {"n": 2}\r\n\r\ndata: not json\n\ndata: [1, 2]\n\ndata: {"n": 3, "text": "a\u2028b"}\n\n'
        'data: {"n": 4},{"n": 5}\n\ndata:\n\nid: 7\ndata:{"n": 6}\n\ndata: [DONE]\n\ndata: {"n": 7}').encode()


async def test_every_cut_reads_the_same_rows():
    whole, raw = await read([BODY])
    assert whole == [[{"n": 1, "text": "가나다"}, {"n": 2}, {"n": 3, "text": "a\u2028b"}, {"n": 6}], [{"n": 7}]]      # 깨진 줄은 저만 빠지고, 줄바꿈 없이 끝난 줄도 줄이다
    for cut in range(1, len(BODY)):
        got, kept = await read([BODY[:cut], BODY[cut:]])
        assert [row for rows in got for row in rows] == [row for rows in whole for row in rows], cut
        assert kept == raw, cut


async def test_what_arrived_together_is_read_together():
    got, _ = await read([event(1) + event(2) + event(3), event(4)])
    assert [[row["n"] for row in rows] for rows in got] == [[1, 2, 3], [4]]


async def test_the_diagnostic_tail_is_the_end_of_all_rows():
    rng = random.Random(4)
    rows = [json.dumps({"n": n, "text": "가" * rng.randrange(0, 260)}, ensure_ascii=False) for n in range(120)]
    parts, at = [], 0
    while at < len(rows):
        size = rng.randrange(1, 30)
        parts.append("".join(f"data: {row}\n\n" for row in rows[at:at + size]).encode())
        at += size
    _, raw = await read(parts)
    assert raw == "\n".join(row[:200] for row in rows)[-api_stream.TAIL:]


def test_patient_text_is_told_once_and_other_text_as_it_comes():
    for patient, told in ((False, ["one", " two"]), (True, ["one two"])):
        seen = []
        spoken = api_stream.Spoken(seen.append, "n", patient=patient)
        spoken.add("one")
        spoken.add(" two")
        spoken.pour()
        spoken.pour()
        assert seen == [{"kind": "text", "text": text, "node": "n"} for text in told]


# ── 낱말만 다른 사건을 잇는다 ─────────────────────────────────────────────────

def openai(field="content", *, noise=None, **more):
    """`OpenAI` 꼴의 사건 하나를 짓는 것. `noise` 는 사건마다 다른 아무 글자를 붙인다."""
    def row(text, delta=None, finish=None):
        body = {"id": "c-1", "object": "chat.completion.chunk", "choices": [{"index": 0, "delta": {field: text} if delta is None else delta, "logprobs": None, "finish_reason": finish}],
                "usage": None, **more, **({"obfuscation": noise()} if noise else {})}
        return b"data: " + json.dumps(body).encode() + b"\n\n"
    return row


def anthropic(kind, field):
    def row(text):
        return b"event: content_block_delta\ndata: " + json.dumps({"type": "content_block_delta", "index": 1, "delta": {"type": kind, field: text}}).encode() + b"\n\n"
    return row


def grown(rows):
    """`[어느 칸, 그 칸의 글]` - 이웃한 같은 칸은 잇는다. 이어서 온 것과 따로 온 것이 같은 뜻이면 이것이 같다."""
    out = []
    for row in rows:
        for delta in [choice["delta"] for choice in row.get("choices") or []] + [row[key] for key in ("delta",) if key in row]:
            for key, value in delta.items():
                if key == "type" or value is None:
                    continue
                if out and out[-1][0] == key and isinstance(value, str) and isinstance(out[-1][1], str):
                    out[-1][1] += value
                else:
                    out.append([key, value])
    return [[key, value.encode("utf-16", "surrogatepass").decode("utf-16", "replace") if isinstance(value, str) else value] for key, value in out]


PIECES = [" matters", "가", "나다", "\n", '"', "\\", "\u2028", "\ud83d", "\ude00", "{", "}", "]", ',"delta":{"content":"', "\t\u0001", "data: ", ""]


@pytest.mark.parametrize("row", [openai(), openai(noise=lambda: "aZ9x"[: random.randrange(5)]), openai("reasoning_content"), openai("reasoning"), openai(service_tier="default"),
                                 anthropic("text_delta", "text"), anthropic("thinking_delta", "thinking"), anthropic("input_json_delta", "partial_json")])
async def test_joined_rows_say_what_the_single_rows_say(row):
    rng = random.Random(11)
    for turn in range(30):
        parts = [b"".join(row(rng.choice(PIECES)) for _ in range(rng.randrange(1, 60))) for _ in range(5)]
        single, tail = await read(parts)
        joined, same = await read(parts, patient=True)
        single, joined = ([row for rows in got for row in rows] for got in (single, joined))
        assert grown(joined) == grown(single) and same == tail, turn
        assert len(joined) <= 5, turn                          # 함께 온 것은 사건 하나가 된다


async def test_what_is_not_only_a_word_passes_as_it_came():
    """다른 칸이 바뀐 줄 · 도구 호출 · 마지막 줄은 차례까지 그대로다."""
    say, think = openai(), openai("reasoning_content")
    tool = [{"index": 0, "id": "t1", "type": "function", "function": {"name": "look", "arguments": "{\"a\""}}]
    rows = [say("a"), say("b"), think("c"), think("d"), say("e"), say("", {"tool_calls": tool}), say("", {"tool_calls": tool}), say("f", {"content": "f", "refusal": "no"}), say("g"),
            openai(id="c-2")("h"), say("", {}, "stop"), b'data: {"choices": [], "usage": {"prompt_tokens": 3}}\n\n', b"data: [DONE]\n\n"]
    single, _ = await read([b"".join(rows)])
    joined, _ = await read([b"".join(rows)], patient=True)
    assert grown(joined[0]) == grown(single[0])
    assert [row["choices"][0]["delta"] if row["choices"] else row["usage"] for row in joined[0]] == [
        {"content": "ab"}, {"reasoning_content": "cd"}, {"content": "e"}, {"tool_calls": tool}, {"tool_calls": tool}, {"content": "f", "refusal": "no"}, {"content": "g"}, {"content": "h"}, {},
        {"prompt_tokens": 3}]
    assert joined[0][-2]["choices"][0]["finish_reason"] == "stop" and [row["id"] for row in joined[0][:-1]][-2:] == ["c-2", "c-1"]


async def test_a_broken_word_does_not_take_its_neighbours_along():
    say = openai()
    for bad in (b"\\x", b"\\u12", b"\x01", b'"'):
        broken = say("MARK").replace(b"MARK", bad)
        rows, _ = await read([say("a") + say("b") + broken + say("c") + say("d")], patient=True)
        assert grown(rows[0]) == [["content", "abcd"]], bad


def test_the_first_choice_only_is_not_taken_for_the_whole():
    """답을 여럿 청한 응답은 번호가 다르다 - 섞지 않는다."""
    alike = api_stream._Alike()
    rows = [b'{"choices":[{"index":%d,"delta":{"content":"%b"}}]}' % (n % 2, word) for n, word in enumerate((b"a", b"b", b"c", b"d"))]
    assert alike.joined(rows) == rows
    both = [b'{"choices":[{"index":0,"delta":{"content":"a"}},{"index":1,"delta":{"content":"b"}}]}'] * 2
    assert alike.joined(both) == both


# ── HTTP 의 조각을 잇는다 ─────────────────────────────────────────────────────

def through_h11(pieces, answer):
    """httpcore 처럼 h11 로 읽는다 - `(글, 위로 올라간 횟수, 끝까지 왔는가)`."""
    conn = h11.Connection(h11.CLIENT)
    conn.send(h11.Request(method="GET", target="/", headers=[("host", "x")]))
    conn.send(h11.EndOfMessage())
    body, times, ended = b"", 0, False
    for piece in pieces:
        out = answer.feed(piece) if answer is not None else piece
        if not out:
            continue
        conn.receive_data(out)
        while (got := conn.next_event()) not in (h11.NEED_DATA, h11.PAUSED):
            if isinstance(got, h11.Data):
                body, times = body + bytes(got.data), times + 1
            elif isinstance(got, h11.EndOfMessage):
                ended = True
    return body, times, ended


def cut_up(data, rng, most):
    pieces = []
    while data:
        size = rng.randrange(1, most)
        pieces.append(data[:size])
        data = data[size:]
    return pieces


def test_joined_chunks_carry_the_same_bytes_however_they_are_cut():
    rng = random.Random(7)
    for turn in range(300):
        words = [rng.randbytes(rng.randrange(1, 400)) for _ in range(rng.randrange(1, 60))]
        sizes = [b"%x%b\r\n" % (len(word), rng.choice((b"", b"", b";name=value", b"  "))) for word in words]
        wire = (b"HTTP/1.1 100 Continue\r\n\r\n" if turn % 7 == 0 else b"") + SSE + b"".join(size + word + b"\r\n" for size, word in zip(sizes, words))
        wire += b"0\r\n" + (b"x-after: 1\r\n" if turn % 5 == 0 else b"") + b"\r\n"
        pieces = cut_up(wire, rng, rng.choice((3, 40, 900, 20_000)))
        body, times, ended = through_h11(pieces, api_stream._Answer())
        assert (body, ended) == (b"".join(words), True), turn
        assert times <= len(pieces), turn                      # 한 번 읽은 것이 한 번 올라간다
        assert through_h11(pieces, None)[0] == body, turn


def test_a_long_chunk_does_not_wait_for_its_end():
    answer = api_stream._Answer()
    assert answer.feed(SSE + b"ff\r\nfirst") == SSE + chunk(b"first")
    assert answer.feed(b" second") == chunk(b" second")


@pytest.mark.parametrize("head", [
    b"HTTP/1.1 200 OK\r\ncontent-type: application/json\r\ntransfer-encoding: chunked\r\n\r\n",
    b"HTTP/1.1 200 OK\r\ncontent-type: text/event-stream\r\ncontent-length: 16\r\n\r\n",
    b"HTTP/1.1 200 OK\r\ncontent-type: text/event-stream\r\n\r\n"])
def test_other_answers_pass_untouched(head):
    answer = api_stream._Answer()
    pieces = [head[:20], head[20:] + b"4\r\nab", b"cd\r\n0\r\n\r\n"]
    assert [answer.feed(piece) for piece in pieces] == pieces


def test_a_broken_chunk_is_left_for_the_library_to_judge():
    for tail in (b"zz\r\nword\r\n", b"-5\r\nword\r\n", b"4\r\nwordXX"):
        with pytest.raises(h11.RemoteProtocolError):
            through_h11([SSE + chunk(b"good") + tail, b"\r\n\r\n"], api_stream._Answer())


def test_the_next_request_reads_a_new_head():
    answer = api_stream._Answer()
    answer.feed(SSE + chunk(b"one") + b"0\r\n\r\n")
    answer.again()
    plain = b"HTTP/1.1 200 OK\r\ncontent-length: 2\r\n\r\nok"
    assert answer.feed(plain) == plain


# ── 진짜 소켓 ─────────────────────────────────────────────────────────────────

class Site:
    """작은 HTTP 서버 하나 - 한 연결에 요청을 여러 번 받는다. 무엇을 어떻게 답할지는 `answer(writer, body)` 가 정한다."""

    def __init__(self, answer, *, tls=None):
        self.answer, self.tls, self.connections, self.now, self.peak, self.requests = answer, tls, 0, 0, 0, 0
        self.open = set()

    async def __aenter__(self):
        self.server = await asyncio.start_server(self._client, "127.0.0.1", 0, ssl=self.tls, backlog=512)
        self.port = self.server.sockets[0].getsockname()[1]
        self.url = f"{'https' if self.tls else 'http'}://127.0.0.1:{self.port}/v1"
        return self

    async def __aexit__(self, *exc):
        self.server.close()
        for writer in list(self.open):
            writer.transport.abort()
        await asyncio.sleep(0)

    async def _client(self, reader, writer):
        self.connections += 1
        self.open.add(writer)
        with contextlib.suppress(ConnectionError, asyncio.IncompleteReadError):
            while True:
                head = await reader.readuntil(b"\r\n\r\n")
                size = next((int(line.split(b":")[1]) for line in head.lower().split(b"\r\n") if line.startswith(b"content-length")), 0)
                body = await reader.readexactly(size)
                self.now, self.requests = self.now + 1, self.requests + 1
                self.peak = max(self.peak, self.now)
                try:
                    await self.answer(writer, body)
                finally:
                    self.now -= 1
        self.open.discard(writer)
        writer.close()


def words(count, *, together=1, pause=0.0):
    """`count` 낱말을 흘리는 답."""
    async def answer(writer, body):
        writer.write(SSE)
        for n in range(0, count, together):
            writer.write(b"".join(chunk(event(k)) for k in range(n, min(count, n + together))))
            if pause:
                await asyncio.sleep(pause)
        writer.write(chunk(b"data: [DONE]\n\n") + b"0\r\n\r\n")
        await writer.drain()
    return answer


async def stream(client, url, **kw):
    """`(읽을 때마다 온 줄의 수, 온 번호들)`."""
    async with client.stream("POST", url, json={"ask": "x"}, timeout=20) as resp:
        assert resp.status_code == 200
        async with api_stream.Frames(resp, **kw) as frames:
            rows = [rows async for rows in frames]
    return [len(row) for row in rows], [obj["n"] for row in rows for obj in row]


def lumpy(**kw):
    client = httpx.AsyncClient(**kw)
    assert api_stream.fit(client), "httpx or httpcore changed inside: the connections no longer hand over what arrived together"
    return client


@pytest.fixture(scope="module")
def pair(tmp_path_factory):
    """이 PC 안에서만 쓰는 인증서 - `(서버의 문맥, 그것을 믿는 손님의 문맥)`."""
    x509 = pytest.importorskip("cryptography.x509")
    import datetime
    import ipaddress

    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec

    key, now = ec.generate_private_key(ec.SECP256R1()), datetime.datetime.now(datetime.timezone.utc)
    name = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "api-stream-test")])
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(now - datetime.timedelta(minutes=5)).not_valid_after(now + datetime.timedelta(days=1))
            .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]), critical=False).sign(key, hashes.SHA256()))
    folder = tmp_path_factory.mktemp("tls")
    (folder / "cert.pem").write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    (folder / "key.pem").write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    server = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
    server.load_cert_chain(folder / "cert.pem", folder / "key.pem")
    return server, ssl.create_default_context(cafile=str(folder / "cert.pem"))


@pytest.fixture(params=["plain", "tls"])
def door(request):
    """평문과 TLS - `(서버의 문맥, 손님의 인자)`."""
    if request.param == "plain":
        return None, {"trust_env": False}
    server, guest = request.getfixturevalue("pair")
    return server, {"trust_env": False, "verify": guest}


async def check_naps(tls, kw):
    """기다려도 되는 답은 몇 번만 깨어나고, 다른 답은 온 대로 받는다. 받는 글은 같다."""
    async with Site(words(200, pause=0.002), tls=tls) as site, lumpy(**kw) as client:
        eager, all_of_it = await stream(client, site.url)
        patient, same = await stream(client, site.url, patient=True)
        assert all_of_it == same == list(range(200))
        assert len(patient) < len(eager) / 3 and patient[0] <= 5            # 첫 글은 기다리지 않는다
        assert site.connections == 1 and not api_stream._PATIENT
        return patient


async def test_a_patient_answer_wakes_the_loop_a_few_times(door, monkeypatch):
    monkeypatch.setattr(api_stream, "EACH", 0.1)
    await check_naps(*door)


def test_the_same_on_the_event_loop_of_a_linux_server(pair, monkeypatch):
    uvloop = pytest.importorskip("uvloop")          # Windows 에는 없다
    monkeypatch.setattr(api_stream, "EACH", 0.1)
    uvloop.run(check_naps(None, {"trust_env": False}))
    uvloop.run(check_naps(pair[0], {"trust_env": False, "verify": pair[1]}))


async def test_few_answers_never_wait(monkeypatch):
    """함께 흐르는 답이 적으면 쉬지 않는다 - 기다려도 된다고 했어도 그렇다."""
    naps, sleep = [], asyncio.sleep

    async def watched(seconds, *args):
        naps.append(seconds)
        await sleep(seconds, *args)

    async with Site(words(20, pause=0.002)) as site, lumpy(trust_env=False) as client:
        monkeypatch.setattr(api_stream.asyncio, "sleep", watched)
        await asyncio.gather(*(stream(client, site.url, patient=True) for _ in range(8)))
    assert not [nap for nap in naps if nap >= api_stream.LEAST]


async def test_what_arrived_during_a_nap_comes_at_once(door, monkeypatch):
    """TLS 의 레코드마다, HTTP 의 조각마다 따로 올라오면 모은 보람이 없다."""
    monkeypatch.setattr(api_stream, "EACH", 0.3)
    tls, kw = door

    async def answer(writer, body):
        writer.write(SSE + chunk(event(0)))
        await writer.drain()
        await asyncio.sleep(0.1)
        for n in range(1, 101):                     # 쉬는 동안 하나씩 백 번 보낸다
            writer.write(chunk(event(n)))
            await writer.drain()
            await asyncio.sleep(0)
        await asyncio.sleep(1.0)
        writer.write(b"0\r\n\r\n")

    async with Site(answer, tls=tls) as site, lumpy(**kw) as client:
        sizes, numbers = await stream(client, site.url, patient=True)
    assert numbers == list(range(101)) and len(sizes) <= 4, sizes


async def test_answers_are_the_same_as_the_librarys_own(door):
    tls, kw = door
    big, zipped = json.dumps({"rows": list(range(60_000))}).encode(), gzip.compress(b"data: " + b"x" * 5000 + b"\n\n")
    answers = [
        b"HTTP/1.1 200 OK\r\ncontent-type: application/json\r\ncontent-length: %d\r\n\r\n%b" % (len(big), big),
        b"HTTP/1.1 200 OK\r\ncontent-type: application/json\r\ntransfer-encoding: chunked\r\n\r\n" + b"".join(chunk(big[n:n + 7000]) for n in range(0, len(big), 7000)) + b"0\r\n\r\n",
        SSE.replace(b"\r\n\r\n", b"\r\ncontent-encoding: gzip\r\n\r\n") + chunk(zipped[:9]) + chunk(zipped[9:]) + b"0\r\n\r\n",
        b"HTTP/1.1 429 Too Many Requests\r\nretry-after: 3\r\ncontent-length: 4\r\n\r\nwait", b"HTTP/1.1 204 No Content\r\n\r\n"]
    turn = iter(answers + answers)

    async def answer(writer, body):
        writer.write(next(turn))
        await writer.drain()

    async with Site(answer, tls=tls) as site, lumpy(**kw) as ours, httpx.AsyncClient(**kw) as stock:
        got = [[((r := await client.get(site.url)).status_code, r.content, dict(r.headers)) for _ in answers] for client in (stock, ours)]
        assert got[0] == got[1] and site.connections == 2      # 저마다 연결 하나를 이어 썼다


async def test_a_large_request_waits_for_a_slow_server(door):
    tls, kw = door
    got = []

    async def answer(writer, body):
        got.append(len(body))
        writer.write(b"HTTP/1.1 200 OK\r\ncontent-length: 2\r\n\r\nok")

    async with Site(answer, tls=tls) as site, lumpy(**kw) as client:
        assert (await client.post(site.url, content=b"z" * 6_000_000, timeout=20)).text == "ok"
    assert got == [6_000_000]


async def test_a_connection_the_server_closed_is_not_used_again(door):
    tls, kw = door

    async def answer(writer, body):
        writer.write(SSE + chunk(event(1)) + b"0\r\n\r\n")
        await writer.drain()
        writer.close()

    async with Site(answer, tls=tls) as site, lumpy(**kw) as client:
        for _ in range(3):
            assert (await stream(client, site.url))[1] == [1]
            await asyncio.sleep(0.05)
        assert site.connections == 3


async def test_a_cut_answer_is_an_error_not_a_short_answer(door):
    tls, kw = door

    async def answer(writer, body):
        writer.write(SSE + chunk(event(1)) + b"40\r\nhalf")
        await writer.drain()
        await asyncio.sleep(0.05)
        writer.transport.abort()

    async with Site(answer, tls=tls) as site, lumpy(**kw) as client:
        with pytest.raises(httpx.HTTPError):
            await stream(client, site.url)


async def test_a_silent_server_runs_into_the_timeout(door):
    tls, kw = door

    async def answer(writer, body):
        writer.write(SSE + chunk(event(1)))
        await writer.drain()
        await asyncio.sleep(30)

    async with Site(answer, tls=tls) as site, lumpy(**kw) as client:
        with pytest.raises(httpx.ReadTimeout):
            async with client.stream("POST", site.url, timeout=0.3) as resp:
                async with api_stream.Frames(resp, patient=True) as frames:
                    async for _ in frames:
                        pass
    assert not api_stream._PATIENT


async def test_nobody_listens_and_a_strange_certificate(pair):
    async with Site(words(1)) as gone:
        url = gone.url
    async with Site(words(1), tls=pair[0]) as site, lumpy(trust_env=False) as client:
        with pytest.raises(httpx.ConnectError):
            await client.get(url)
        with pytest.raises(httpx.ConnectError, match="(?i)certificate"):
            await client.get(site.url)


async def test_a_proxy_in_between(pair, monkeypatch):
    """`HTTPS_PROXY` 로 나가는 길 - 프록시에 이은 연결 위에 TLS 를 씌운다."""
    monkeypatch.setattr(api_stream, "EACH", 0.1)
    asked = []

    async def tunnel(reader, writer):
        asked.append((await reader.readuntil(b"\r\n\r\n")).split(b"\r\n")[0])
        there, back = await asyncio.open_connection("127.0.0.1", int(asked[-1].split()[1].split(b":")[1]))
        writer.write(b"HTTP/1.1 200 Connection established\r\n\r\n")

        async def pump(source, sink):
            with contextlib.suppress(ConnectionError):
                while data := await source.read(65536):
                    sink.write(data)
            sink.close()
        await asyncio.gather(pump(reader, back), pump(there, writer))

    proxy = await asyncio.start_server(tunnel, "127.0.0.1", 0)
    async with Site(words(100, pause=0.002), tls=pair[0]) as site:
        async with lumpy(trust_env=False, verify=pair[1], proxy=f"http://127.0.0.1:{proxy.sockets[0].getsockname()[1]}") as client:
            sizes, numbers = await stream(client, site.url, patient=True)
            assert numbers == list(range(100)) and len(sizes) < 40
    proxy.close()
    assert asked == [b"CONNECT 127.0.0.1:%d HTTP/1.1" % site.port]


def test_a_library_that_is_not_installed_is_looked_for_once(monkeypatch):
    """httpcore 는 잠금 하나마다 `sniffio` 를 찾는다 - 없는 모듈은 그때마다 모든 폴더를 뒤진다."""
    import httpcore._synchronization as locks

    found = {"sniffio": None}
    monkeypatch.setattr(api_stream.importlib.util, "find_spec", found.__getitem__)
    monkeypatch.setitem(api_stream.sys.modules, "sniffio", None)
    del api_stream.sys.modules["sniffio"]
    api_stream.fit(SimpleNamespace(_transport=None))
    assert api_stream.sys.modules["sniffio"] is None and locks.current_async_library() == "asyncio"
    del api_stream.sys.modules["sniffio"]
    found["sniffio"] = object()                      # 깔려 있으면 건드리지 않는다
    api_stream.fit(SimpleNamespace(_transport=None))
    assert "sniffio" not in api_stream.sys.modules


async def test_an_unknown_connection_is_used_as_it_is():
    """라이브러리의 속이 달라져 전송로를 못 찾으면 그 연결을 그대로 쓴다."""
    strange = SimpleNamespace(_stream=SimpleNamespace())
    assert api_stream._taken(strange) is strange
    assert api_stream.fit(SimpleNamespace(_transport=SimpleNamespace(), _mounts={"all://": None})) is False


# ── 여럿이 함께 부른다 ────────────────────────────────────────────────────────

@pytest.fixture
async def server_loop():
    """서버의 루프처럼 공용 풀을 켠다."""
    loopback_peer.enable_shared_async_pool()
    yield asyncio.get_running_loop()
    await loopback_peer.aclose_shared_async_clients()


async def test_a_hundred_callers_wait_for_no_connection(server_loop, monkeypatch):
    together, gate = 100, asyncio.Event()

    async def answer(writer, body):
        if site.now == together:
            gate.set()
        await gate.wait()                           # 모두 함께 닿아야 아무나 답을 받는다
        await words(3)(writer, body)

    async def one():
        async with loopback_peer.pooled_async_client(site.url, trust_env=False) as client:
            return (await stream(client, site.url))[1]

    async with Site(answer) as site:
        assert await asyncio.wait_for(asyncio.gather(*(one() for _ in range(together))), 20) == [[0, 1, 2]] * together
        assert (site.peak, site.connections) == (together, together)
        await asyncio.gather(*(one() for _ in range(together)))
        assert site.connections == together          # 둘째 번은 이어 쓴다

        def held():
            return [held for group in loopback_peer._ASYNC_POOLS[server_loop].values() for held in group]
        assert len(held()) == 4 and not any(row.used for row in held())
        clients = [row.client for row in held()]
        monkeypatch.setattr(loopback_peer, "SPARE_S", 0.0)
        loopback_peer._sweep(server_loop)
        await asyncio.sleep(0.05)
        assert [client.is_closed for client in clients] == [False, True, True, True] and len(held()) == 1
        assert await one() == [0, 1, 2]


async def test_a_pool_in_use_is_not_closed_under_its_caller(server_loop, monkeypatch):
    """환경이 바뀌어 옛 풀을 버릴 때도 지금 답을 받는 연결은 끝까지 간다."""
    async with Site(words(40, pause=0.01)) as site:
        async with loopback_peer.pooled_async_client(site.url, trust_env=True) as client:
            job = asyncio.create_task(stream(client, site.url))
            await asyncio.sleep(0.05)
            for n in range(20):                      # 열쇠가 열여섯을 넘으면 옛것을 정리한다
                monkeypatch.setenv("NO_PROXY", f"host-{n}.invalid,127.0.0.1")
                async with loopback_peer.pooled_async_client(site.url, trust_env=True):
                    pass
            assert (await job)[1] == list(range(40)) and not client.is_closed
        await asyncio.sleep(0.05)
        assert client.is_closed                      # 놓으면 그때 닫는다


async def test_shutdown_closes_every_pool(server_loop):
    async with Site(words(1)) as site:
        async with loopback_peer.pooled_async_client(site.url, trust_env=False) as client:
            await stream(client, site.url)
        await loopback_peer.aclose_shared_async_clients()
        assert client.is_closed and server_loop not in loopback_peer._SWEEPS
        async with loopback_peer.pooled_async_client(site.url, trust_env=False) as after:
            assert (await stream(after, site.url))[1] == [0]      # 서버가 내려간 뒤의 호출은 일회용이다
        assert after.is_closed
