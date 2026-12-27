"""웹 칸 엔진을 실제 Chrome · Edge 로 띄운다(D554) — 파이프 전송 · 멈춘 새 대상 · 화면 스트림은 가짜로 잴 수 없다.

이 PC 에 브라우저가 없으면 건너뛴다. 사이트는 시험이 띄운 로컬 서버이고 바깥 네트워크로 나가지 않는다. 시험마다 프로필과 포트가 따로라 병렬로 돌아도 된다.
"""
from __future__ import annotations

import asyncio
import http.server
import json
import socketserver
import struct
import threading
import time

import pytest

from backend.web_engine import agent, chromium, stream
from backend.web_engine.engine import WebEngine

if chromium.find_browser() is None:
    pytest.skip("needs Chrome or Edge on this PC", allow_module_level=True)

PAGE = ("<!doctype html><meta charset=utf-8><title>Home</title><body style='margin:0'>"
        "<a id=go style='position:fixed;left:10px;top:10px;width:200px;height:40px;display:block;background:#def' href='/two'>two</a>"
        "<input id=box aria-label=Box style='position:fixed;left:10px;top:60px;width:200px;height:30px' oninput=\"document.title='typed:'+this.value\">"
        "<a id=pop style='position:fixed;left:10px;top:100px;width:200px;height:40px;display:block;background:#fed' href='/two' target=_blank>pop</a>"
        "<a id=app style='position:fixed;left:10px;top:150px;width:200px;height:40px;display:block;background:#efe' href='http://127.0.0.1:{app}/x'>app</a>")


class Site(http.server.BaseHTTPRequestHandler):
    page = PAGE

    def do_GET(self):
        body = (Site.page if self.path == "/" else "<!doctype html><title>Two</title>two").encode("utf-8")
        if self.path == "/who":
            body = f"<!doctype html><title>who:{self.headers.get('Cookie') or 'nobody'}</title>".encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("X-Frame-Options", "DENY")
        if self.path == "/signin":
            self.send_header("Set-Cookie", "person=signed-in; Max-Age=3600; Path=/")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass

    def handle(self):
        try:
            super().handle()
        except OSError:
            pass


class App(Site):
    hits: list[str] = []

    def do_GET(self):
        App.hits.append(self.path)
        super().do_GET()


@pytest.fixture
def servers():
    site = socketserver.ThreadingTCPServer(("127.0.0.1", 0), Site)
    app = socketserver.ThreadingTCPServer(("127.0.0.1", 0), App)
    for server in (site, app):
        threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
    App.hits = []
    Site.page = PAGE.replace("{app}", str(app.server_address[1]))
    yield f"http://127.0.0.1:{site.server_address[1]}", app.server_address[1]
    site.shutdown()
    app.shutdown()


async def until(check, label, timeout=20.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        value = check()
        if value:
            return value
        await asyncio.sleep(0.02)
    raise AssertionError(f"timed out: {label}")


def test_a_real_browser_opens_streams_takes_input_and_refuses_the_app(tmp_path, monkeypatch, servers):
    base, app_port = servers
    monkeypatch.setenv("NABLA_WEB_ENGINE_PROFILE", str(tmp_path / "profile"))

    async def go():
        engine = WebEngine(tmp_path)
        engine.note_app([app_port])
        frames = []

        async def text(_value):
            pass

        async def binary(value):
            size = struct.unpack("<I", value[:4])[0]
            head = json.loads(value[4:4 + size])
            frames.append(head)
            engine.ack(engine.find(head["tab"]), head["ack"])

        viewer = stream.Viewer(text, binary)
        pump = asyncio.ensure_future(viewer.pump())
        engine.join(viewer)
        try:
            tab = engine.add_tab()
            assert await engine.navigate(tab, base + "/") == {"ok": True}
            await until(lambda: tab.title == "Home", "the title of the page")
            await engine.set_views(viewer, [{"id": tab.id, "width": 800, "height": 600, "scale": 1}])
            await until(lambda: frames, "a first frame of a page that does not move")
            assert (frames[0]["w"], frames[0]["h"]) == (800, 600)

            read = await agent.read_page(engine, tab)
            refs = {row["name"]: row["ref"] for row in read["rows"] if "ref" in row}
            await agent.act(engine, tab, {"action": "type", "ref": refs["Box"], "text": "한글"})
            await until(lambda: tab.title == "typed:한글", "Korean text in the field")

            await agent.act(engine, tab, {"action": "click", "ref": refs["app"]})
            await until(lambda: tab.notice, "the blocked link")
            assert tab.notice == {"kind": "blocked", "reason": "app"} and tab.url == base + "/" and App.hits == []

            await agent.act(engine, tab, {"action": "click", "ref": refs["pop"]})
            await until(lambda: len(engine.all_tabs()) == 2, "the new window")
            popup = engine.all_tabs()[1]
            await until(lambda: popup.committed == base + "/two", "the first load of the new window")
            assert popup.opener == tab.id

            await agent.act(engine, tab, {"action": "click", "ref": refs["two"]})
            await until(lambda: tab.url == base + "/two" and tab.can_back, "the link")
            await engine.back(tab)
            await until(lambda: tab.url == base + "/" and tab.can_forward, "back")
        finally:
            pump.cancel()
            await engine.shutdown()

    asyncio.run(go())


def test_an_agent_reads_a_real_page_as_a_person_does(tmp_path, monkeypatch, servers):
    """Chrome 이 주는 나무의 차례와 상태는 가짜로 잴 수 없다."""
    base, _ = servers
    monkeypatch.setenv("NABLA_WEB_ENGINE_PROFILE", str(tmp_path / "profile"))
    long = " ".join(f"Sentence {number} of a long paragraph." for number in range(40))
    monkeypatch.setattr(Site, "page", "<!doctype html><meta charset=utf-8><title>Coffee</title><header><nav><ul><li><a href=/two>News</a></ul></nav></header>"
                        f"<main><section><h2>One</h2><p>It began in <a href=/two>Ethiopia</a>.</p></section><div><div><h2>Two</h2></div><p>{long}</p></div></main>"
                        "<label><input type=checkbox>Agree</label><button disabled>Send</button><footer>The end</footer>")

    async def go():
        engine = WebEngine(tmp_path)
        try:
            tab = engine.find((await agent.open_tab(engine, base + "/", None))["id"])
            read = await agent.read_page(engine, tab)
            assert [row["name"].strip() for row in read["rows"]] == ["News", "One", "It began in", "Ethiopia", ".", "Two", long, "Agree", "Send", "The end"]
            box = next(row for row in read["rows"] if row["role"] == "checkbox")
            assert box["checked"] is False and next(row for row in read["rows"] if row["role"] == "button")["disabled"] is True and not read["truncated"]
            await agent.act(engine, tab, {"action": "click", "ref": box["ref"]})
            assert next(row for row in (await agent.read_page(engine, tab))["rows"] if row["role"] == "checkbox")["checked"] is True
        finally:
            await engine.shutdown()

    asyncio.run(go())


def test_a_sign_in_survives_the_browser_stopping_and_starting_again(tmp_path, monkeypatch, servers):
    """로그인은 칸 프로필에 남는다 — 유휴로 내려간 엔진이 다시 떠도 쿠키가 있다."""
    base, app_port = servers
    monkeypatch.setenv("NABLA_WEB_ENGINE_PROFILE", str(tmp_path / "profile"))

    async def go():
        engine = WebEngine(tmp_path)
        engine.note_app([app_port])
        try:
            tab = engine.add_tab()
            await engine.navigate(tab, base + "/signin")
            await until(lambda: tab.committed == base + "/signin" and not tab.loading, "the sign-in page")
            await engine.stop()
            assert tab.state == "restored"
            await engine.navigate(tab, base + "/who")
            await until(lambda: tab.title.startswith("who:"), "the second visit")
            assert tab.title == "who:person=signed-in"
        finally:
            await engine.shutdown()

    asyncio.run(go())


def test_a_click_on_a_real_page_says_what_came_of_it(tmp_path, monkeypatch, servers):
    """Chrome 이 입력에 언제 답하는지는 가짜로 잴 수 없다 - 0.2초 일한 뒤에 새 창 · 물음 창 · 이동을 부르는 단추 셋과, 열자마자 물음 창을 띄우는 페이지."""
    base, _ = servers
    monkeypatch.setenv("NABLA_WEB_ENGINE_PROFILE", str(tmp_path / "profile"))
    monkeypatch.setattr(Site, "page", "<!doctype html><title>Busy</title><script>function after(then){const end=Date.now()+200;while(Date.now()<end);then()}</script>"
                        "<button onclick=\"after(()=>window.open('/two'))\">opens</button><button onclick=\"after(()=>alert('done'))\">asks</button>"
                        "<button onclick=\"after(()=>location.href='/two')\">goes</button>")

    async def go():
        engine = WebEngine(tmp_path)
        try:
            tab = engine.find((await agent.open_tab(engine, base + "/", None))["id"])
            refs = {row["name"]: row["ref"] for row in (await agent.read_page(engine, tab))["rows"] if "ref" in row}
            opened = (await agent.act(engine, tab, {"action": "click", "ref": refs["opens"]}))["opened"]
            assert [engine.find(one).opener for one in opened] == [tab.id]
            assert (await agent.act(engine, tab, {"action": "click", "ref": refs["asks"]}))["dialog"] == {"type": "alert", "message": "done"}
            with pytest.raises(agent.ActError, match="browser_dialog"):
                await agent.read_page(engine, tab)
            await agent.act(engine, tab, {"action": "dialog", "accept": True})
            assert (await agent.act(engine, tab, {"action": "click", "ref": refs["goes"]}))["url"] == base + "/two"
            monkeypatch.setattr(Site, "page", "<!doctype html><title>Shop</title><script>alert('Welcome')</script>")
            began = time.monotonic()
            assert (await agent.open_tab(engine, base + "/", None))["dialog"]["message"] == "Welcome" and time.monotonic() - began < 10
        finally:
            await engine.shutdown()

    asyncio.run(go())
