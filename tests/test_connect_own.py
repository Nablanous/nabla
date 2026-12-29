"""본인의 다른 컴퓨터가 이 앱에 직접 부탁하는 문(D883) - 진짜 릴레이 · 진짜 터널 · 진짜 두 앱. 여는 것보다 닫는 것을 먼저 잰다."""
from __future__ import annotations

import asyncio
import json
import time
from types import SimpleNamespace

import httpx
import pytest
from fastapi.routing import iter_route_contexts

from _guest_world import Person
from _optional import has
from _own_world import ONLY_ASKED, Screen, connect, make_app, token, two
from backend import connect_own, connect_protocol as cp, connection_keys, ingress, own_computers, route_capabilities
from backend.connect_client import _ClientRelayTunnel
from backend.connect_errors import ConnectError
from backend.connect_own import Answer, Question

pytestmark = pytest.mark.no_api_auth
LAPTOP = ingress.Device("j" * 43, "dev_" + "a" * 26, "Laptop", lambda: True)
#: 조직과 함께 쓰는 세션의 길(D885)은 사람 모듈이 붙인다 - 그 모듈이 없는 설치(공개판)의 앱에는 이 길이 없다(D663)
TEAM = ("/api/organizations", "/api/shared-sessions")


class Echo:
    """받은 부탁을 적어 두고 그대로 돌려주는 앱."""

    def __init__(self, *opens: str) -> None:
        self.names = list(opens or ("echo",))
        self.asked: list[tuple[str, Question, bytes]] = []
        self.hold: asyncio.Event | None = None
        self.finished = 0

    def opens(self) -> list[str]:
        return self.names

    async def call(self, device, question, body):
        self.asked.append((device.label, question, body))
        if self.hold is not None and len(self.asked) == 1:
            await self.hold.wait()
        self.finished += 1
        return Answer(200, json.dumps({"n": len(self.asked), "sent": len(body)}).encode(), {"content-type": "application/json"})


async def refused(awaitable) -> tuple[int, str]:
    with pytest.raises(ConnectError) as caught:
        await awaitable
    return caught.value.status, caught.value.code


# ── 누가 물을 수 있나 - 보는 쪽 ────────────────────────────────────────────────────────
async def test_resume_never_asks_for_approval_or_undoes_disconnect(tmp_path, monkeypatch):
    async with two(tmp_path, monkeypatch, connected=False) as pc:
        path = f"/api/connect/devices/{pc.device}/connect"

        async def resume():
            return (await pc.screen("POST", path, json={"requested_role": "resume"}))[0]

        assert await resume() == 403
        assert not pc.asked.list_approvals()["approvals"]
        await connect(pc.asking, pc.asked, role="peer")
        assert await resume() == 403
        assert not pc.asked.list_approvals()["approvals"]
        await connect(pc.asking, pc.asked)
        await pc.asking.stop()
        pc.asking.store.delete_saved_device(pc.device)
        await pc.asking.start()
        assert await resume() == 200
        assert (await pc.ask("GET", "/provider-accounts"))[0] == 200
        await pc.asking.disconnect_device(pc.device)
        assert await resume() == 409
        assert not pc.asking._proxies
        assert not pc.asked.list_approvals()["approvals"]


async def test_resume_stays_closed_when_approval_changes_after_hello(tmp_path, monkeypatch):
    async with two(tmp_path, monkeypatch) as pc:
        original = connect_own.Line.check_resume

        async def revoke(line):
            await original(line)
            await pc.asked.revoke_client(pc.jkt)

        monkeypatch.setattr(connect_own.Line, "check_resume", revoke)
        assert await refused(pc.asking.connect_or_wait(pc.device, requested_role="resume")) == (403, "approval_denied")
        assert not pc.asked.list_approvals()["approvals"]


async def test_resume_will_not_mint_on_an_older_host(tmp_path, monkeypatch):
    async with two(tmp_path, monkeypatch) as pc:
        async def old_hello(tunnel, question, body=b""):
            assert question.is_hello
            return Answer(200, b'{"opens":["organizations"]}')

        monkeypatch.setattr(connect_own.Line, "_exchange", staticmethod(old_hello))
        assert await refused(pc.asking.connect_or_wait(pc.device, requested_role="resume")) == (409, "update_needed")


async def test_the_screen_here_asks_the_app_there(tmp_path, monkeypatch):
    async with two(tmp_path, monkeypatch) as pc:
        assert await pc.ask("GET", "/provider-accounts") == (200, {"accounts": []})
        assert pc.screen.answer.headers["cache-control"] == "no-store" and "set-cookie" not in pc.screen.answer.headers
        # 창이 아닌 것은 이 컴퓨터를 거쳐 저 컴퓨터에 말하지 못한다
        assert (await Screen(pc.here, Authorization=f"Bearer {token()}")("GET", f"{pc.base}/provider-accounts"))[0] == 403
        # 저 컴퓨터를 거쳐 셋째 컴퓨터로 건너가지도 못한다
        assert await pc.ask("GET", f"/computers/{pc.device}/api/provider-accounts") == (409, {
            "code": "update_needed", "detail": "Update Nabla on that computer to do this from here"})


async def test_only_a_person_at_a_window_can_ask(tmp_path, monkeypatch):
    """기계 토큰 · 연결 열쇠 · 다른 페이지 · 전달된 요청은 여기서 끝난다. 초대받은 사람과 다른 기기의 주인은 `surface/test_people_computers.py` 가 잰다."""
    app, asked, url = make_app(tmp_path, monkeypatch), [], "/api/computers/dev_x/api/provider-accounts"

    async def ask_computer(device, question, body):
        asked.append((device, question, body))
        return Answer(200, b"{}")

    app.state.connect_manager = SimpleNamespace(ask_computer=ask_computer)
    window, process = await Screen.open(app), Screen(app)
    assert await window("GET", url + "?opened=true") == (200, {})
    assert await window("POST", url, json={"a": 1}) == (200, {})
    assert asked == [("dev_x", Question("GET", "/api/provider-accounts", "opened=true"), b""), ("dev_x", Question("POST", "/api/provider-accounts"), b'{"a":1}')]
    asked.clear()
    bearer, key = {"Authorization": f"Bearer {token()}"}, {"X-Nabla-Connection-Key": "nck_" + "k" * 40}
    monkeypatch.setattr(connection_keys, "verify", lambda raw: {"id": "helper", "can": ["*"]})
    monkeypatch.setattr(connection_keys, "stamp_for_verified", lambda conn, raw: None)
    resume = "/api/connect/devices/dev_x/connect"
    for headers, status in (({}, 401), (bearer, 403), (key, 403), ({"Authorization": "Bearer expired"}, 401)):
        assert (await process("POST", resume, headers=headers, json={"requested_role": "resume"}))[0] == status
    for method in ("GET", "POST", "PUT", "PATCH", "DELETE"):
        assert [(await process(method, url, headers=headers))[0] for headers in ({}, bearer, key)] == [401, 403, 403]
        assert (await process(method, url, headers={**bearer, "X-Nabla-Ingress": "lan", "X-Forwarded-For": "192.168.0.9"}))[0] in (401, 403)
        assert (await process(method, url, headers={**bearer, "Tailscale-User-Login": "pat@example.test"}))[0] == 403
        # 이 창의 쿠키를 들고 있어도 다른 페이지가 부른 것이면 아니다
        assert (await window(method, url, headers={"Origin": "https://evil.example.test"}))[0] == 403
        assert (await window(method, url, headers={"Sec-Fetch-Site": "cross-site"}))[0] == 403
        assert (await window(method, url, headers={"X-Forwarded-For": "203.0.113.9"}))[0] == 403
    assert (await Screen(app, Cookie=window.headers["Cookie"])("POST", url, json={}))[0] == 403
    for kind in ("agent", "personal"):
        monkeypatch.setattr(connection_keys, "verify", lambda raw: {"id": "helper", "kind": kind, "can": ["*"]})
        for path in ("/api/agent-hub", "/api/computers/dev_x/api/agent-hub"):
            assert (await process("GET", path, headers=key))[0] == 403
    assert not asked


# ── 무엇이 열리나 - 부탁받는 쪽 ────────────────────────────────────────────────────────
async def test_another_computer_opens_only_what_is_listed(tmp_path, monkeypatch):
    """앱의 모든 라우트를 승인된 다른 컴퓨터의 이름으로 부른다. 표에 없는 길은 어느 처리기에도 닿지 않는다."""
    app = make_app(tmp_path, monkeypatch)
    reached: list[str] = []

    async def record(scope, receive, send):
        reached.append(scope["path"])
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"{}"})

    gate = next(layer for layer in _layers(app) if type(layer).__name__ == "ApiAuth")
    monkeypatch.setattr(gate, "app", record)
    listed = {row for row in route_capabilities.DEVICE_ROUTES if has("backend.people_api") or not row[1].startswith(TEAM)}
    routes = sorted({("GET" if method == "HEAD" else method, context.path_format) for context in iter_route_contexts(app.router.routes)
                     if getattr(context, "path_format", "").startswith("/api") for method in getattr(context, "methods", None) or ()})
    assert listed < set(routes) and len(routes) > 400
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=own_computers._Asked(app, LAPTOP)), base_url="http://127.0.0.1") as computer:
        for method, template in routes:
            path = template.replace("{path:path}", "x").replace("{", "").replace("}", "")
            answer = await computer.request(method, path, json={})
            assert (answer.status_code == 200) == ((method, template) in listed), (method, template, answer.status_code)
            assert answer.status_code == 200 or (answer.status_code, answer.json()) == (403, {"detail": route_capabilities.NOT_FROM_COMPUTER})
        assert (await computer.get("/health")).status_code == 404
        assert (await computer.options("/api/provider-accounts")).status_code in (400, 403, 405)
        # 자격을 함께 실어도 넓어지지 않는다
        assert (await computer.get("/api/registry/roster", headers={"Authorization": f"Bearer {token()}"})).status_code == 403
    assert len(reached) == len(listed)


def _layers(app):
    layer = app.build_middleware_stack() if app.middleware_stack is None else app.middleware_stack
    app.middleware_stack = layer
    while layer is not None:
        yield layer
        layer = getattr(layer, "app", None)


async def test_the_routes_made_for_it_are_closed_to_this_computer_itself(tmp_path, monkeypatch):
    """로그인(D883)과 대화의 카드(D886)를 부탁하는 길은 이 PC 의 창도, 토큰도, 연결 열쇠도 열지 못한다(조직의 줄은 이 PC 의 화면도 쓰던 길이다)."""
    app = make_app(tmp_path, monkeypatch)
    window, process = await Screen.open(app), Screen(app)
    monkeypatch.setattr(connection_keys, "verify", lambda raw: {"id": "helper", "can": ["*"]})
    monkeypatch.setattr(connection_keys, "stamp_for_verified", lambda conn, raw: None)
    made = sorted(row for row in route_capabilities.DEVICE_ROUTES if row[1].startswith(ONLY_ASKED))
    reads = {("GET", "/api/organizations/" + suffix) for suffix in ("chat", "{org_id}/now", "{org_id}/activity")}
    assert reads <= route_capabilities.DEVICE_ROUTES and ("GET", "/api/agent-hub") in made
    assert (len(made), len(route_capabilities.DEVICE_ROUTES - reads)) == (30, 60)   # 줄을 더하면 어느 쪽의 길인지 여기서 다시 본다
    for method, template in made:
        path, body = template.replace("{attempt}", "a" * 20), {"json": {}} if method == "POST" else {}
        assert (await window(method, path, **body))[0] == 403
        assert [(await process(method, path, headers=headers, **body))[0]
                for headers in ({}, {"Authorization": f"Bearer {token()}"}, {"X-Nabla-Connection-Key": "nck_" + "k" * 40})] == [401, 403, 403]


def test_a_request_cannot_say_it_is_another_computer():
    for value in (None, "Laptop", {"jkt": "j", "device_id": "d", "label": "l"}, True):
        assert ingress.device({"nabla.device": value, "headers": [(b"nabla.device", b"1")]}) is None
    marked = ingress.mark_device({"type": "http", "headers": []}, LAPTOP)
    assert ingress.device(marked) is LAPTOP and ingress.is_lan(marked)


async def test_what_is_running_has_a_limit_and_finishes_when_the_asker_leaves():
    release, finished = asyncio.Event(), []

    async def slow(scope, receive, send):
        await release.wait()
        finished.append(scope["path"])
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"{}"})

    door = own_computers.Door(slow)
    asking = [asyncio.create_task(door.call(LAPTOP, Question("POST", f"/api/x/{n}"), b"{}")) for n in range(own_computers.AT_ONCE)]
    await asyncio.sleep(0)
    assert (await door.call(LAPTOP, Question("GET", "/api/x"), b"")).status == 429
    asking[0].cancel()
    await asyncio.sleep(0)
    release.set()
    assert {answer.status for answer in await asyncio.gather(*asking[1:])} == {200}
    for _ in range(100):
        if len(finished) == own_computers.AT_ONCE:
            break
        await asyncio.sleep(0.01)
    assert "/api/x/0" in finished and not door._running


async def test_a_read_nobody_waits_for_ends():
    """새 말을 기다리는 읽기는 창이 닫히면 함께 끝난다 - 자리를 비우고, 쓰는 일은 끝까지 간다."""
    ended: list[str] = []

    async def waits(scope, receive, send):
        try:
            await asyncio.sleep(0.05 if scope["method"] == "POST" else 60)
            ended.append("done " + scope["path"])
        except asyncio.CancelledError:
            ended.append("left " + scope["path"])
            raise

    door = own_computers.Door(waits)
    asking = [asyncio.create_task(door.call(LAPTOP, Question(method, f"/api/{method}"), b"{}")) for method in ("GET", "POST")]
    await asyncio.sleep(0.01)
    assert len(door._running) == 2
    for task in asking:
        task.cancel()
    await asyncio.wait(asking)
    for _ in range(100):
        if not door._running:
            break
        await asyncio.sleep(0.01)
    assert sorted(ended) == ["done /api/POST", "left /api/GET"] and not door._running


# ── 어느 컴퓨터가 물을 수 있나 - 승인 · 계정 · 로그인 ───────────────────────────────────────
async def test_only_a_computer_with_remote_access_is_answered(tmp_path, monkeypatch):
    async with two(tmp_path, monkeypatch, connected=False) as pc:
        echo = pc.asked.host_runner.own = Echo()
        assert await pc.ask("GET", "/echo") == (409, {"code": "not_connected", "detail": "Connect to that computer first"})

        # 에이전트에게 맡기기만 승인했다 - 터널은 열리지만 앱은 답하지 않는다
        await connect(pc.asking, pc.asked, role="peer")
        assert pc.asked.store.may_only_delegate(pc.jkt)
        status, said = await pc.ask("GET", "/echo")
        assert (status, said["code"], echo.asked) == (403, "remote_access_needed", [])

        # 원격 접속까지 승인하면 그 자리에서 열린다
        await connect(pc.asking, pc.asked)
        assert (await pc.ask("GET", "/echo"))[0] == 200 and echo.asked[0][0] == "Laptop"

        # 세션이 열린 채로 승인이 거두어져도 다음 부탁부터 닫힌다
        pc.asked.store.revoke_client_atomic(pc.jkt)
        assert pc.asked.host_runner._sessions
        assert (await pc.ask("GET", "/echo"))[1]["code"] == "remote_access_needed" and len(echo.asked) == 1

        # 거두는 단추는 세션까지 끊는다
        await pc.asked.revoke_client(pc.jkt)
        status, said = await pc.ask("GET", "/echo")
        assert (status, said["code"], len(echo.asked)) == (403, "client_not_approved", 1)


async def test_another_account_and_a_signed_out_computer_are_not_answered(tmp_path, monkeypatch):
    async with two(tmp_path, monkeypatch) as pc:
        echo = pc.asked.host_runner.own = Echo()
        assert (await pc.ask("GET", "/echo"))[0] == 200
        proxy = pc.asking._proxies[pc.device]

        # 다른 계정은 같은 기기 열쇠를 들고 와도 릴레이가 문 앞에서 돌려보낸다
        stranger = pc.relay.token(Person("ana@example.test", "Ana Lee"))
        tunnel = _ClientRelayTunnel(relay_url=pc.relay.url, host_device_id=pc.device, host_public_key_ed25519=proxy.host_public_key_ed25519,
                                    store=pc.asking.store, get_access_token=lambda: asyncio.sleep(0, stranger))
        assert await refused(connect_own.Line(lambda: tunnel).ask(Question("GET", "/api/echo"))) == (502, "unreachable")

        # 부탁받는 컴퓨터가 꺼지면 한 줄로 말하고, 다시 켜지면 다시 된다
        await pc.asked.host_runner.stop()
        status, said = await pc.ask("GET", "/echo")
        assert (status, said) == (503, {"code": "computer_offline", "detail": "That computer is off or not connected"})
        await pc.asked.host_runner.start()
        assert await pc.asked.host_runner.wait_connected(timeout=8.0) is True
        assert (await pc.ask("GET", "/echo"))[0] == 200

        # 여기서 로그아웃하면 이어 둔 것이 모두 끊긴다
        asked = len(echo.asked)
        await pc.asking.logout()
        assert (await pc.ask("GET", "/echo"))[1]["code"] == "not_connected" and len(echo.asked) == asked
        with pytest.raises(ConnectError):
            await proxy.line.ask(Question("GET", "/api/echo"))               # 들고 있던 것으로도 다시 이을 수 없다
        assert len(echo.asked) == asked


class SignsIn(httpx.AsyncBaseTransport):
    """브라우저에서 로그인을 마친 사람을 흉내 낸다 - 로그인 답 둘만 짓고 나머지는 진짜 릴레이로 보낸다."""

    def __init__(self, relay, who) -> None:
        self.real = httpx.AsyncHTTPTransport()
        self.answers = {"/v1/auth/start": {"login_id": "login", "poll_token": "poll", "authorize_url": "https://accounts.example.test/authorize", "expires_in": 300},
                        "/v1/auth/poll": {"access_token": relay.token(who), "refresh_token": who.user_id, "expires_at": int(time.time()) + 3600,
                                          "account": {"user_id": who.user_id, "email": who.email, "tier": "free"}}}

    async def handle_async_request(self, request):
        answer = self.answers.get(request.url.path)
        return httpx.Response(200, json=answer) if answer else await self.real.handle_async_request(request)


async def test_what_one_account_opened_is_closed_when_another_signs_in(tmp_path, monkeypatch):
    """로그아웃하지 않고 다른 계정으로 로그인한 사람이 앞 사람의 컴퓨터에 닿지 않는다."""
    async with two(tmp_path, monkeypatch) as pc:
        echo, proxy = Echo(), pc.asking._proxies[pc.device]
        pc.asked.host_runner.own = echo

        async def sign_in(who):
            monkeypatch.setattr(pc.asking, "_relay_http_transport", SignsIn(pc.relay, who))
            status, done = await pc.asking.poll_auth((await pc.asking.start_auth())["login_id"])
            assert (status, done["status"], pc.asking.store.load_auth(pc.relay.url)["account"]["email"]) == (200, "authenticated", who.email)

        assert (await pc.ask("GET", "/echo"))[0] == 200
        await sign_in(pc.who)                                                 # 같은 사람이 다시 로그인하면 이어 둔 것이 그대로다
        assert pc.asking._proxies == {pc.device: proxy} and (await pc.ask("GET", "/echo"))[0] == 200

        await sign_in(Person("ana@example.test", "Ana Lee"))
        assert (await pc.ask("POST", "/echo", json={"a": 1}))[1]["code"] == "not_connected" and not pc.asking._proxies
        with pytest.raises(ConnectError):
            await proxy.line.ask(Question("GET", "/api/echo"))
        assert len(echo.asked) == 2


# ── 되풀이한 요청 ─────────────────────────────────────────────────────────────────────
async def test_a_repeated_frame_is_not_a_second_question(tmp_path, monkeypatch):
    async with two(tmp_path, monkeypatch) as pc:
        echo = pc.asked.host_runner.own = Echo()
        assert (await pc.ask("GET", "/echo"))[0] == 200
        tunnel = pc.asking._proxies[pc.device]._relay_tunnel
        wire, send = [], tunnel._ws.send

        async def tapped(data):
            wire.append(data)
            await send(data)

        monkeypatch.setattr(tunnel._ws, "send", tapped)
        assert (await pc.ask("POST", "/echo", json={"a": 1}))[0] == 200
        assert len(echo.asked) == 2 and len(wire) >= 3

        # 릴레이가 그 조각들을 그대로 다시 보낸다 - 순번이 지난 조각이라 세션이 끝나고, 새 세션에서는 열쇠가 다르다
        session = next(iter(pc.asked.host_runner._sessions.values()))
        for data in wire:
            await send(data)
        for _ in range(200):
            if session.session_uuid not in pc.asked.host_runner._sessions:
                break
            await asyncio.sleep(0.01)
        assert session.session_uuid not in pc.asked.host_runner._sessions and len(echo.asked) == 2
        assert (await pc.ask("GET", "/echo"))[0] == 200
        tunnel = pc.asking._proxies[pc.device]._relay_tunnel
        for data in wire:
            await tunnel._ws.send(data)
        await asyncio.sleep(0.2)
        assert len(echo.asked) == 3


async def test_a_lost_answer_is_asked_again_only_when_nothing_could_have_been_done(tmp_path, monkeypatch):
    async with two(tmp_path, monkeypatch) as pc:
        for method, code, times in (("POST", "connection_lost", 1), ("GET", None, 2)):
            echo = pc.asked.host_runner.own = Echo()
            assert (await pc.ask("GET", "/echo"))[0] == 200
            echo.asked.clear()
            echo.hold = asyncio.Event()
            asking = asyncio.create_task(pc.ask(method, "/echo", json={"a": 1}))
            while not echo.asked:
                await asyncio.sleep(0.01)
            await pc.asked.host_runner.revoke_client_sessions(pc.jkt)
            status, said = await asking
            assert (status, said.get("code"), len(echo.asked)) == (502 if code else 200, code, times)
            echo.hold.set()


async def test_nothing_that_only_reaches_the_loopback_proxy_can_ask(tmp_path, monkeypatch):
    """이 PC 의 프로세스와 에이전트는 저 컴퓨터의 채팅 엔진으로 가는 프록시까지만 닿는다. 거기서는 머리의 표시를 달 수 없다."""
    async with two(tmp_path, monkeypatch) as pc:
        echo, forwarded = Echo(), []
        pc.asked.host_runner.own = echo

        async def engine(sess, stream_id, hs):
            forwarded.append((hs.method, hs.path))
            await pc.asked.host_runner._send_stream_rst(sess, stream_id, "no_engine", "no engine here")

        monkeypatch.setattr(pc.asked.host_runner, "_forward_http_stream", engine)
        port = pc.asking._proxies[pc.device].port
        for method in ("NABLA", "GET", "POST"):
            reader, writer = await asyncio.open_connection("127.0.0.1", port)
            body = json.dumps({"nabla": {"v": 1, "method": "GET", "path": "/api/echo", "query": ""}})
            writer.write((f"{method} /api/echo?nabla=1 HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nnabla: {body}\r\nX-Nabla: 1\r\n"
                          f"Content-Type: application/json\r\nContent-Length: {len(body)}\r\nConnection: close\r\n\r\n{body}").encode())
            await writer.drain()
            assert int((await asyncio.wait_for(reader.read(), 10)).split(b" ")[1]) >= 400
            writer.close()
        assert not echo.asked and all(method != "NABLA" for method, _ in forwarded)


# ── 판이 섞였을 때 ────────────────────────────────────────────────────────────────────
async def test_an_older_app_is_told_apart_at_once_and_hears_nothing(tmp_path, monkeypatch):
    async with two(tmp_path, monkeypatch, door=False) as pc:
        forwarded = []
        monkeypatch.setattr(pc.asked.host_runner, "_forward_http_stream", lambda *a: forwarded.append(a) or asyncio.sleep(0))
        wire, real = [], cp.encode_inner_frame
        monkeypatch.setattr(cp, "encode_inner_frame", lambda stream, op, data: wire.append(bytes(data)) or real(stream, op, data))
        began = time.monotonic()
        for _ in range(2):
            assert await pc.ask("POST", "/echo", json={"secret": "do not send this"}) == (409, {
                "code": "update_needed", "detail": "Update Nabla on that computer to do this from here"})
        assert time.monotonic() - began < 3 and not forwarded
        assert not any(b"do not send this" in data or b"/api/echo" in data for data in wire)

        # 그 컴퓨터가 업데이트하면(다시 이어지면) 바로 된다. 이 판이 받지 않는 길은 내용을 보내기 전에 안다
        echo = pc.asked.host_runner.own = Echo("echo")
        await pc.asked.host_runner.stop()
        await pc.asked.host_runner.start()
        assert await pc.asked.host_runner.wait_connected(timeout=8.0) is True
        assert (await pc.ask("POST", "/echo", json={}))[0] == 200
        assert (await pc.ask("POST", "/newer", json={}))[1]["code"] == "update_needed"
        assert [question.path for _, question, _ in echo.asked] == ["/api/echo"]


# ── 크기와 꼴 ─────────────────────────────────────────────────────────────────────────
async def test_sizes_answers_and_the_other_computers_401(tmp_path, monkeypatch):
    async with two(tmp_path, monkeypatch) as pc:
        echo = pc.asked.host_runner.own = Echo()
        full = b"x" * connect_own.REQUEST_MAX
        assert await pc.ask("POST", "/echo", content=full) == (200, {"n": 1, "sent": len(full)})
        assert (await pc.ask("POST", "/echo", content=full + b"x"))[0] == 413 and len(echo.asked) == 1
        # 이 앱의 문을 거치지 않고 보내도 저쪽에서 끊긴다
        line = pc.asking._proxies[pc.device].line
        assert await refused(line.ask(Question("POST", "/api/echo"), full + b"x")) == (502, "computer_failed")

        answers = {"big": Answer(200, b"y" * (connect_own.ANSWER_MAX + 1)), "login": Answer(401, b'{"detail":"no"}'), "page": Answer(200, b"<b>hi</b>", {"content-type": "text/html"}),
                   "wait": Answer(429, b"{}", {"retry-after": "3", "set-cookie": "a=b", "location": "https://evil.example.test"})}

        async def call(device, question, body):
            return answers[question.path.rsplit("/", 1)[1]]

        monkeypatch.setattr(echo, "call", call)
        assert (await pc.ask("GET", "/echo/big"))[1]["code"] == "answer_too_large"
        assert await pc.ask("GET", "/echo/login") == (409, {"detail": "no"})      # 401 은 이 앱의 로그인이 끝났다는 말이다
        found = await pc.screen.http.get(f"{pc.base}/echo/page", headers=pc.screen.headers)
        assert (found.headers["content-type"], found.headers["x-content-type-options"]) == ("application/json", "nosniff")
        assert (await pc.ask("GET", "/echo/wait"))[0] == 429
        assert pc.screen.answer.headers["retry-after"] == "3" and not {"set-cookie", "location"} & set(pc.screen.answer.headers)


async def test_a_computer_that_says_nothing_is_waited_for_once(tmp_path, monkeypatch):
    """인사에 대답이 없으면 그것을 기다리던 부탁이 함께 끝난다 - 차례로 기다리지 않는다."""
    async with two(tmp_path, monkeypatch) as pc:
        hellos, answer = [], pc.asked.host_runner._answer_own_computer

        async def silent(sess, stream_id, hs):
            hellos.append(hs.question)
            await asyncio.Event().wait()

        monkeypatch.setattr(connect_own, "HELLO_TIMEOUT_S", 0.6)
        monkeypatch.setattr(pc.asked.host_runner, "_answer_own_computer", silent)
        began = time.monotonic()
        said = await asyncio.gather(*(pc.ask("GET", "/provider-accounts") for _ in range(6)))
        assert {(status, body["code"]) for status, body in said} == {(504, "computer_slow")}
        assert time.monotonic() - began < 3 and len(hellos) == 1 and hellos[0].is_hello
        # 그 앱이 돌아오면 다음 부탁이 다시 묻는다
        monkeypatch.setattr(pc.asked.host_runner, "_answer_own_computer", answer)
        assert (await pc.ask("GET", "/provider-accounts"))[0] == 200


async def test_an_unreadable_frame_costs_only_the_computer_that_sent_it(tmp_path, monkeypatch):
    """릴레이와의 줄은 하나라 끊기면 모든 컴퓨터가 끊긴다. 승인된 컴퓨터가 보낸 이상한 조각 하나로는 끊기지 않는다."""
    async with two(tmp_path, monkeypatch) as pc:
        host, proxy, deep = pc.asked.host_runner, pc.asking._proxies[pc.device], b"[" * 60_000
        assert (await pc.ask("GET", "/provider-accounts"))[0] == 200
        link, tunnel = host._ws, proxy._relay_tunnel

        async def answered(opcode, payload) -> dict:
            stream_id, queue = tunnel.allocate_stream()
            await tunnel.send_frame(cp.encode_inner_frame(stream_id, opcode, payload))
            return json.loads((await asyncio.wait_for(queue.get(), 5))[1])

        for method in ([], {}, 7, None, True):
            said = await answered(cp.OP_HTTP_REQ_HEAD, json.dumps({"method": "NABLA", "nabla": {"v": 1, "method": method, "path": "/api/x", "query": ""}}).encode())
            assert said["code"] == "invalid_question"
        for payload in (deep, b'{"nabla":' + b"9" * 5_000 + b"}"):
            assert (await answered(cp.OP_HTTP_REQ_HEAD, payload))["code"] == "invalid_frame"
        assert (await pc.ask("GET", "/provider-accounts"))[0] == 200 and proxy._relay_tunnel is tunnel

        # 이 앱이 미처 모르는 꼴이면 그 컴퓨터의 세션만 끝난다
        await tunnel.send_frame(cp.encode_inner_frame(tunnel.allocate_stream()[0], cp.OP_WS_OPEN, json.dumps({"path": "/ws", "headers": [], "subprotocols": 5}).encode()))
        for _ in range(200):
            if not host._sessions:
                break
            await asyncio.sleep(0.01)
        assert not host._sessions and host._ws is link
        assert (await pc.ask("GET", "/provider-accounts"))[0] == 200 and host._ws is link


@pytest.mark.parametrize("odd", ["head", "hello", "reset", "status"])
async def test_nonsense_from_that_computer_is_one_line_here(tmp_path, monkeypatch, odd):
    async with two(tmp_path, monkeypatch) as pc:
        deep = b"[" * 60_000

        def frames(stream_id, found):
            if odd == "reset":
                yield cp.encode_inner_frame(stream_id, cp.OP_STREAM_RST, deep)
            elif odd in ("head", "status"):
                yield cp.encode_inner_frame(stream_id, cp.OP_HTTP_RES_HEAD, deep if odd == "head" else b'{"nabla":1,"status":' + b"9" * 5_000 + b"}")
            else:
                yield cp.encode_json_frame(stream_id, cp.OP_HTTP_RES_HEAD, {"status": 200, "headers": [], "nabla": 1})
                yield cp.encode_inner_frame(stream_id, cp.OP_HTTP_RES_BODY, deep)
                yield cp.encode_inner_frame(stream_id, cp.OP_HTTP_RES_END, b"")

        monkeypatch.setattr(connect_own, "answer_frames", frames)
        status, said = await pc.ask("GET", "/provider-accounts")
        assert (status, said["code"]) == ((409, "update_needed") if odd == "hello" else (502, "computer_failed"))


@pytest.mark.parametrize("path", ["/api/x/../y", "/api//x", "/api/x y", "/api/x#y", "/api/" + "x/" * 13 + "x", "/engine/x", "/api", "/api/x\\y", "/api/%00"[:4]])
def test_odd_paths_are_not_questions(path):
    assert not connect_own.valid_path("GET", path, "")
    with pytest.raises(cp.ProtocolError):
        connect_own.question_in({"method": "NABLA", "nabla": {"v": 1, "method": "GET", "path": path, "query": ""}})


def test_a_question_is_read_only_in_its_own_shape():
    ok = {"v": 1, "method": "POST", "path": "/api/x", "query": "a=1"}
    assert connect_own.question_in({"method": "NABLA", "nabla": ok}) == Question("POST", "/api/x", "a=1")
    assert connect_own.question_in({"method": "NABLA", "nabla": {"v": 1}}).is_hello
    assert connect_own.question_in({"method": "GET", "path": "/api/x"}) is None
    for head in ({"method": "GET", "nabla": ok}, {"method": "NABLA", "nabla": "x"}, {"method": "NABLA", "nabla": {**ok, "method": "TRACE"}},
                 {"method": "NABLA", "nabla": {**ok, "query": "a\nb"}}, {"method": "NABLA", "nabla": {**ok, "query": None}}):
        with pytest.raises(cp.ProtocolError):
            connect_own.question_in(head)
    assert Question("GET", "/api/x").head()["method"] not in cp.ALLOWED_TUNNEL_HTTP_METHODS
