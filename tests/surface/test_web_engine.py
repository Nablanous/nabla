"""웹 칸 엔진의 상태 기계(D554) — 가짜 브라우저로 CDP 의 차례와 칸 상태를 잰다. 실제 브라우저는 `test_web_engine_real.py` 와 Playwright 스펙이 잰다."""
from __future__ import annotations

import asyncio
import base64
import json
import os
import struct
import sys
import types

import pytest

from backend.web_engine import agent, chromium, stream
from backend.web_engine.engine import MAX_PER_CONNECTION, user_agent_override
from web_engine_fake import make_engine, settle

SITE = "https://site.example/"


def run(coro):
    return asyncio.run(coro)


async def live_tab(engine, browser, url=SITE):
    tab = engine.add_tab()
    assert await engine.navigate(tab, url) == {"ok": True}
    await settle()
    browser.cdp.emit("Page.frameNavigated", {"frame": {"id": tab.target, "url": url}}, tab.session)
    browser.cdp.emit("Page.frameStoppedLoading", {"frameId": tab.target}, tab.session)
    await settle()
    return tab


def test_no_browser_process_starts_until_a_page_is_opened(tmp_path, monkeypatch):
    async def go():
        engine, browser = make_engine(tmp_path, monkeypatch)
        engine.add_tab()
        await settle()
        assert browser.launches == 0
        await live_tab(engine, browser)
        assert browser.launches == 1
    run(go())


def test_a_new_page_stays_stopped_until_the_document_check_is_sent(tmp_path, monkeypatch):
    """깨우기 전에 `Fetch.enable` 이 파이프에 든다 — 페이지의 첫 이동이 검사를 지나는 근거다."""
    async def go():
        engine, browser = make_engine(tmp_path, monkeypatch)
        tab = await live_tab(engine, browser)
        order = browser.cdp.order(tab.session)
        assert order.index("Fetch.enable") < order.index("Runtime.runIfWaitingForDebugger") < order.index("Page.navigate")
    run(go())


def test_waking_does_not_wait_for_answers_a_stopped_page_cannot_give(tmp_path, monkeypatch):
    """팝업은 깨우기 전에 렌더러 명령에 답하지 않는다(2026-11-03 실측) — 답을 기다린 뒤에 깨우면 새 창이 영영 멈춘다."""
    async def go():
        engine, browser = make_engine(tmp_path, monkeypatch)
        opener = await live_tab(engine, browser)
        browser.cdp.silent = {"Page.enable"}
        browser.cdp.attach({"targetId": "pop", "type": "page", "url": "", "openerId": opener.target}, True)
        await settle()
        assert "Runtime.runIfWaitingForDebugger" in browser.cdp.order("Spop")
        browser.cdp.silent = set()
    run(go())


def test_a_window_the_page_opens_becomes_a_tab_beside_its_opener(tmp_path, monkeypatch):
    async def go():
        engine, browser = make_engine(tmp_path, monkeypatch)
        first = await live_tab(engine, browser)
        last = await live_tab(engine, browser, "https://other.example/")
        browser.cdp.attach({"targetId": "pop", "type": "page", "url": "", "openerId": first.target}, True)
        await settle()
        ids = [row["id"] for row in engine.snapshot()["tabs"]]
        assert ids[0] == first.id and ids[2] == last.id
        assert engine.snapshot()["tabs"][1]["opener"] == first.id
    run(go())


def test_a_cross_site_frame_is_checked_like_the_page(tmp_path, monkeypatch):
    async def go():
        engine, browser = make_engine(tmp_path, monkeypatch)
        tab = await live_tab(engine, browser)
        browser.cdp.attach({"targetId": "frame1", "type": "iframe", "url": ""}, True, tab.session)
        await settle()
        order = browser.cdp.order("Sframe1")
        assert order.index("Fetch.enable") < order.index("Runtime.runIfWaitingForDebugger")
        browser.cdp.emit("Fetch.requestPaused", {"requestId": "r1", "frameId": "frame1", "request": {"url": "http://localhost:5173/"}}, "Sframe1")
        assert browser.cdp.sent("Fetch.fulfillRequest", "Sframe1") == [{"requestId": "r1", "responseCode": 204}]
        assert tab.notice is None                       # 프레임 하나의 일로 칸을 흔들지 않는다
    run(go())


def test_a_page_prepared_in_the_background_is_checked_too(tmp_path, monkeypatch):
    """미리 그리는 대상(prerender)도 칸의 세션 밑에 `page` 로 붙는다 — 놓아 주면 검사 없이 앱 문서를 실을 수 있다."""
    async def go():
        engine, browser = make_engine(tmp_path, monkeypatch)
        tab = await live_tab(engine, browser)
        browser.cdp.attach({"targetId": "pre", "type": "page", "url": ""}, True, tab.session)
        await settle()
        order = browser.cdp.order("Spre")
        assert order.index("Fetch.enable") < order.index("Runtime.runIfWaitingForDebugger")
        assert engine.snapshot()["tabs"] == [tab.public()]
    run(go())


def test_a_target_that_attaches_while_the_browser_starts_is_woken(tmp_path, monkeypatch):
    """브라우저 자신의 화면(`browser_ui`)은 준비 도중에 멈춘 채 붙는다 — 그때도 깨워 보낸다."""
    async def go():
        engine, browser = make_engine(tmp_path, monkeypatch)

        def attach_during_start(_params):
            browser.cdp.loop.call_soon(browser.cdp.attach, {"targetId": "ui", "type": "browser_ui", "url": "chrome://x"}, True)
            return {}

        real = browser.launcher

        async def launcher(*args):
            process = await real(*args)
            browser.cdp.answers["Target.setDiscoverTargets"] = attach_during_start
            return process

        engine._launcher = launcher
        await live_tab(engine, browser)
        await settle()
        assert "Runtime.runIfWaitingForDebugger" in browser.cdp.order("Sui")
    run(go())


def test_a_link_to_the_app_is_answered_empty_and_the_page_stays(tmp_path, monkeypatch):
    async def go():
        engine, browser = make_engine(tmp_path, monkeypatch)
        tab = await live_tab(engine, browser)
        browser.cdp.emit("Fetch.requestPaused", {"requestId": "r1", "frameId": tab.target, "request": {"url": "http://127.0.0.1:5173/"}}, tab.session)
        await settle()
        assert browser.cdp.sent("Fetch.fulfillRequest", tab.session) == [{"requestId": "r1", "responseCode": 204}]
        assert tab.notice == {"kind": "blocked", "reason": "app"}
        assert tab.url == SITE and tab.state == "live"
    run(go())


def test_a_redirect_to_the_app_stops_too_and_the_address_returns_to_the_page(tmp_path, monkeypatch):
    async def go():
        engine, browser = make_engine(tmp_path, monkeypatch)
        tab = await live_tab(engine, browser)
        await engine.navigate(tab, "https://redirects.example/")
        await settle()
        browser.cdp.emit("Fetch.requestPaused", {"requestId": "r2", "frameId": tab.target, "request": {"url": "http://localhost:5173/x"}}, tab.session)
        browser.cdp.emit("Page.frameStoppedLoading", {"frameId": tab.target}, tab.session)
        await settle()
        assert tab.url == SITE
    run(go())


def test_a_request_from_a_session_the_engine_does_not_know_is_refused(tmp_path, monkeypatch):
    async def go():
        engine, browser = make_engine(tmp_path, monkeypatch)
        await live_tab(engine, browser)
        browser.cdp.emit("Fetch.requestPaused", {"requestId": "r9", "frameId": "x", "request": {"url": SITE}}, "unknown")
        assert browser.cdp.sent("Fetch.failRequest", "unknown") == [{"requestId": "r9", "errorReason": "BlockedByClient"}]
    run(go())


def test_a_new_window_that_goes_to_the_app_closes_and_tells_its_opener(tmp_path, monkeypatch):
    async def go():
        engine, browser = make_engine(tmp_path, monkeypatch)
        opener = await live_tab(engine, browser)
        browser.cdp.attach({"targetId": "pop", "type": "page", "url": "", "openerId": opener.target}, True)
        await settle()
        popup = engine.snapshot()["tabs"][1]
        browser.cdp.emit("Fetch.requestPaused", {"requestId": "r1", "frameId": "pop", "request": {"url": "http://127.0.0.1:5173/"}}, "Spop")
        await settle()
        assert [row["id"] for row in engine.snapshot()["tabs"]] == [opener.id]
        assert engine.find(popup["id"]) is None
        assert opener.notice == {"kind": "blocked", "reason": "app"}
        assert browser.cdp.sent("Target.closeTarget") == [{"targetId": "pop"}]
    run(go())


@pytest.mark.parametrize("url,answer", [("http://localhost:5173/", {"error": "app"}), ("https://my-pc.tailnet.ts.net/x", {"error": "app"}),
                                        ("file:///c:/x", {"error": "scheme"})])
def test_a_refused_address_does_not_start_the_browser(tmp_path, monkeypatch, url, answer):
    async def go():
        engine, browser = make_engine(tmp_path, monkeypatch)
        tab = engine.add_tab()
        assert await engine.navigate(tab, url) == answer
        assert browser.launches == 0 and tab.state == "empty"
    run(go())


def test_the_address_title_and_history_follow_the_real_page(tmp_path, monkeypatch):
    async def go():
        engine, browser = make_engine(tmp_path, monkeypatch)
        tab = await live_tab(engine, browser)
        cdp = browser.cdp
        cdp.answers["Page.getNavigationHistory"] = {"currentIndex": 2, "entries": [
            {"id": 1, "url": "about:blank"}, {"id": 2, "url": SITE}, {"id": 3, "url": SITE + "b"}, {"id": 4, "url": SITE + "c"}]}
        cdp.emit("Page.navigatedWithinDocument", {"frameId": tab.target, "url": SITE + "b"}, tab.session)
        await settle()
        assert tab.url == SITE + "b" and tab.can_back and tab.can_forward
        await engine.back(tab)
        assert cdp.sent("Page.navigateToHistoryEntry", tab.session) == [{"entryId": 2}]
        await engine.forward(tab)
        assert cdp.sent("Page.navigateToHistoryEntry", tab.session)[-1] == {"entryId": 4}
        cdp.answers["Page.getNavigationHistory"] = {"currentIndex": 1, "entries": [{"id": 1, "url": "about:blank"}, {"id": 2, "url": SITE}]}
        await engine._refresh_history(tab)
        assert not tab.can_back and not tab.can_forward     # 처음의 about:blank 로는 돌아가지 않는다
    run(go())


def test_the_history_is_read_again_after_the_load_ends(tmp_path, monkeypatch):
    """기록은 브라우저 프로세스가 쥐어 `frameNavigated` 직후에는 옛 기록이 온다 — 끝난 뒤의 읽기가 Back 을 켠다(실제 브라우저에서 10번 중 5번 꺼져 있었다)."""
    async def go():
        engine, browser = make_engine(tmp_path, monkeypatch)
        monkeypatch.setattr("backend.web_engine.engine.HISTORY_SETTLE_S", 0)
        tab = await live_tab(engine, browser)
        cdp = browser.cdp
        cdp.answers["Page.getNavigationHistory"] = {"currentIndex": 1, "entries": [{"id": 1, "url": "about:blank"}, {"id": 2, "url": SITE}]}
        cdp.emit("Page.frameNavigated", {"frame": {"id": tab.target, "url": SITE + "b"}}, tab.session)
        await settle()
        assert not tab.can_back
        cdp.answers["Page.getNavigationHistory"] = {"currentIndex": 2, "entries": [{"id": 1, "url": "about:blank"}, {"id": 2, "url": SITE}, {"id": 3, "url": SITE + "b"}]}
        cdp.emit("Page.frameStoppedLoading", {"frameId": tab.target}, tab.session)
        await settle()
        assert tab.can_back
    run(go())


def test_the_history_is_read_again_after_a_commit_while_the_page_keeps_loading(tmp_path, monkeypatch):
    """문서가 붙은 뒤 그림 하나가 끝나지 않아도 Back 이 켜진다 — 다시 읽기가 불러오기의 끝을 기다리지 않는다."""
    async def go():
        engine, browser = make_engine(tmp_path, monkeypatch)
        monkeypatch.setattr("backend.web_engine.engine.HISTORY_SETTLE_S", 0)
        tab = await live_tab(engine, browser)
        await settle()                                  # 앞 이동의 다시 읽기가 끝난 뒤 - 뒤의 읽기는 이 commit 의 것만 남는다
        monkeypatch.setattr("backend.web_engine.engine.HISTORY_SETTLE_S", 0.05)
        cdp = browser.cdp
        cdp.answers["Page.getNavigationHistory"] = {"currentIndex": 1, "entries": [{"id": 1, "url": "about:blank"}, {"id": 2, "url": SITE}]}
        cdp.emit("Page.frameNavigated", {"frame": {"id": tab.target, "url": SITE + "b"}}, tab.session)
        await settle()
        assert not tab.can_back
        cdp.answers["Page.getNavigationHistory"] = {"currentIndex": 2, "entries": [{"id": 1, "url": "about:blank"}, {"id": 2, "url": SITE}, {"id": 3, "url": SITE + "b"}]}
        await asyncio.sleep(0.15)
        assert tab.can_back
    run(go())


def test_an_agent_tab_comes_back_on_its_next_tool_after_an_idle_stop(tmp_path, monkeypatch):
    """보는 사람이 없는 칸에는 `set_views` 가 오지 않는다 — 다시 싣지 않으면 주소를 다시 줄 때까지 모든 도구가 실패한다."""
    async def go():
        engine, browser = make_engine(tmp_path, monkeypatch)
        browser.navigates = True
        tab = await live_tab(engine, browser)
        await engine.stop()
        assert tab.state == "restored" and tab.session is None
        await agent.read_page(engine, tab)
        assert browser.launches == 2 and tab.state == "live"
        assert browser.cdp.sent("Page.navigate", tab.session) == [{"url": SITE}]
    run(go())


def test_a_key_from_an_agent_reaches_the_page_after_an_idle_stop(tmp_path, monkeypatch):
    async def go():
        engine, browser = make_engine(tmp_path, monkeypatch)
        browser.navigates = True
        tab = await live_tab(engine, browser)
        await engine.stop()
        await agent.act(engine, tab, {"action": "press", "key": "enter"})
        assert browser.cdp.sent("Input.dispatchKeyEvent", tab.session)
    run(go())


def test_a_new_address_after_an_idle_stop_does_not_load_the_old_one_first(tmp_path, monkeypatch):
    async def go():
        engine, browser = make_engine(tmp_path, monkeypatch)
        browser.navigates = True
        tab = await live_tab(engine, browser)
        await engine.stop()
        await agent.act(engine, tab, {"action": "navigate", "to": "https://other.example/"})
        assert browser.cdp.sent("Page.navigate", tab.session) == [{"url": "https://other.example/"}]
    run(go())


def lost_target(engine, tab):
    """칸의 대상이 무너지고 새 대상에 다시 실린다 — 옛 대상으로 보낸 명령의 답은 그 뒤에 온다."""
    engine._cdp().emit("Inspector.targetCrashed", {}, tab.session)
    return engine.reload(tab)


def test_a_late_history_answer_from_a_lost_target_leaves_the_new_target_alone(tmp_path, monkeypatch):
    """옛 대상의 답이 덮으면 뒤에 다시 읽을 일이 없어 Back 이 꺼진 채 남는다."""
    async def go():
        engine, browser = make_engine(tmp_path, monkeypatch)
        monkeypatch.setattr("backend.web_engine.engine.HISTORY_SETTLE_S", 30)
        tab = await live_tab(engine, browser)
        cdp = browser.cdp
        cdp.silent.add("Page.getNavigationHistory")
        cdp.emit("Page.frameNavigated", {"frame": {"id": tab.target, "url": SITE + "b"}}, tab.session)
        await settle()
        late = cdp.held[-1]
        cdp.silent.clear()
        await lost_target(engine, tab)
        await settle()
        cdp.answers["Page.getNavigationHistory"] = {"currentIndex": 1, "entries": [{"id": 10, "url": SITE}, {"id": 11, "url": SITE + "b"}]}
        cdp.emit("Page.frameNavigated", {"frame": {"id": tab.target, "url": SITE + "b"}}, tab.session)
        await settle()
        assert tab.can_back
        late.set_result({"currentIndex": 0, "entries": [{"id": 1, "url": SITE}]})
        await settle()
        assert tab.can_back and [row["id"] for row in tab.entries] == [10, 11]
    run(go())


def test_a_late_title_from_a_lost_target_leaves_the_new_target_alone(tmp_path, monkeypatch):
    async def go():
        engine, browser = make_engine(tmp_path, monkeypatch)
        tab = await live_tab(engine, browser)
        cdp = browser.cdp
        cdp.silent.add("Target.getTargetInfo")
        cdp.emit("Page.frameStoppedLoading", {"frameId": tab.target}, tab.session)
        await settle()
        late = cdp.held[-1]
        cdp.silent.clear()
        await lost_target(engine, tab)
        await settle()
        tab.title = "New"
        late.set_result({"targetInfo": {"title": "Old", "url": SITE}})
        await settle()
        assert tab.title == "New"
    run(go())


def test_a_navigate_that_fails_on_a_lost_target_leaves_the_new_target_alone(tmp_path, monkeypatch):
    async def go():
        engine, browser = make_engine(tmp_path, monkeypatch)
        tab = await live_tab(engine, browser)
        cdp = browser.cdp
        cdp.silent.add("Page.navigate")
        await engine.navigate(tab, SITE + "next")
        await settle()
        late = cdp.held[-1]
        cdp.silent.clear()
        await lost_target(engine, tab)
        await settle()
        late.set_exception(chromium.CdpError("gone"))
        await settle()
        assert tab.state == "live" and tab.error is None
    run(go())


def test_the_stand_in_title_chromium_writes_for_an_untitled_page_is_dropped(tmp_path, monkeypatch):
    async def go():
        engine, browser = make_engine(tmp_path, monkeypatch)
        tab = await live_tab(engine, browser)
        cdp = browser.cdp
        cdp.emit("Target.targetInfoChanged", {"targetInfo": {"targetId": tab.target, "title": "site.example", "url": SITE}})
        assert tab.title == ""
        cdp.answers["Target.getTargetInfo"] = {"targetInfo": {"title": "Real title", "url": SITE}}
        await engine._refresh_title(tab)
        assert tab.title == "Real title"
    run(go())


def test_a_failed_address_is_kept_on_the_tab_and_reload_tries_it_again(tmp_path, monkeypatch):
    async def go():
        engine, browser = make_engine(tmp_path, monkeypatch)
        tab = engine.add_tab()
        await engine.navigate(tab, "https://nowhere.invalid/")
        await settle()
        browser.cdp.answers["Page.navigate"] = {"errorText": "net::ERR_NAME_NOT_RESOLVED"}
        await engine.navigate(tab, "https://nowhere.invalid/")
        await settle()
        assert tab.state == "failed" and tab.error["code"] == "net::ERR_NAME_NOT_RESOLVED" and tab.url == "https://nowhere.invalid/"
        browser.cdp.answers["Page.navigate"] = {}
        await engine.reload(tab)
        await settle()
        assert tab.state == "live" and tab.error is None
    run(go())


def test_an_aborted_navigation_is_not_a_failure(tmp_path, monkeypatch):
    async def go():
        engine, browser = make_engine(tmp_path, monkeypatch)
        tab = await live_tab(engine, browser)
        browser.cdp.answers["Page.navigate"] = {"errorText": "net::ERR_ABORTED"}
        await engine.navigate(tab, SITE + "download")
        await settle()
        assert tab.state == "live"
    run(go())


def test_a_crashed_page_comes_back_with_reload_on_a_new_target(tmp_path, monkeypatch):
    async def go():
        engine, browser = make_engine(tmp_path, monkeypatch)
        tab = await live_tab(engine, browser)
        old = tab.target
        browser.cdp.emit("Inspector.targetCrashed", {}, tab.session)
        assert tab.state == "crashed"
        await engine.reload(tab)
        await settle()
        assert browser.cdp.sent("Target.closeTarget") == [{"targetId": old}]
        assert tab.target != old and tab.state == "live"
    run(go())


def test_a_second_address_while_the_first_starts_shares_one_target_and_the_last_wins(tmp_path, monkeypatch):
    """브라우저가 뜨는 동안 주소를 다시 쳐도 칸의 대상은 하나다 — 예전에는 둘이 생겨 한쪽이 대장에 남고 다른 쪽의 기다림이 풀리지 않았다."""
    async def go():
        engine, browser = make_engine(tmp_path, monkeypatch)
        tab = engine.add_tab()
        first = asyncio.ensure_future(engine.navigate(tab, SITE))
        await asyncio.sleep(0)
        second = asyncio.ensure_future(engine.navigate(tab, "https://other.example/"))
        assert await asyncio.gather(first, second) == [{"ok": True}, {"ok": True}]
        await settle()
        assert len(browser.cdp.sent("Target.createTarget")) == 1
        assert browser.cdp.sent("Page.navigate", tab.session) == [{"url": "https://other.example/"}]
        assert engine._awaiting == {} and list(engine._by_target) == [tab.target] and tab.opening is None
    run(go())


def test_clearing_data_waits_for_a_browser_that_is_still_starting(tmp_path, monkeypatch):
    """뜨는 중인 브라우저를 놓치면 프로필을 지우는 동안 그 브라우저가 산다 — 다 뜨기를 기다려 내린 뒤에 지운다."""
    async def go():
        engine, browser = make_engine(tmp_path, monkeypatch)
        real = engine._prepare_browser
        gate = asyncio.Event()

        async def slow(process):
            await gate.wait()
            await real(process)

        engine._prepare_browser = slow
        tab = engine.add_tab()
        opening = asyncio.ensure_future(engine.navigate(tab, SITE))
        for _ in range(100):
            if engine._starting is not None:
                break
            await asyncio.sleep(0.01)
        clearing = asyncio.ensure_future(engine.clear_data())
        await settle()
        assert not clearing.done() and engine._starting is not None
        gate.set()
        assert await clearing == {"ok": True}
        assert await opening == {"error": "tab"}
        await settle()
        assert browser.launches == browser.closed == 1
        assert engine.all_tabs() == [] and engine._process is None and not (tmp_path / "web-profile").exists()
    run(go())


def test_a_tab_closed_while_it_waits_for_its_page_clears_the_wait(tmp_path, monkeypatch):
    async def go():
        engine, browser = make_engine(tmp_path, monkeypatch)
        await live_tab(engine, browser)
        tab = engine.add_tab()
        browser.cdp.answers["Target.createTarget"] = {"targetId": "slow"}
        opening = asyncio.ensure_future(engine.navigate(tab, SITE))
        await settle()
        assert list(engine._awaiting) == ["slow"]
        await engine.close_tab(tab.id)
        assert await opening == {"error": "tab"}
        assert engine._awaiting == {} and tab.opening is None
        assert browser.cdp.sent("Target.closeTarget") == [{"targetId": "slow"}]
        # 닫은 뒤에 붙음이 와도 새 칸이 되지 않는다
        browser.cdp.attach({"targetId": "slow", "type": "page", "url": "about:blank"}, True)
        browser.cdp.emit("Target.targetDestroyed", {"targetId": "slow"})
        await settle()
        assert len(engine.all_tabs()) == 1 and "Sslow" not in engine._by_session
    run(go())


def test_a_page_that_closes_as_it_opens_leaves_no_tab(tmp_path, monkeypatch):
    async def go():
        engine, browser = make_engine(tmp_path, monkeypatch)
        opener = await live_tab(engine, browser)
        browser.cdp.answers["Fetch.enable"] = chromium.CdpError("Session with given id not found")
        browser.cdp.attach({"targetId": "gone", "type": "page", "url": "", "openerId": opener.target}, True)
        await settle()
        assert [row["id"] for row in engine.snapshot()["tabs"]] == [opener.id]
    run(go())


def test_clearing_data_with_no_profile_is_done_and_can_be_repeated(tmp_path, monkeypatch):
    async def go():
        engine, _browser = make_engine(tmp_path, monkeypatch)
        assert not (tmp_path / "web-profile").exists()
        assert await engine.clear_data() == {"ok": True}
        assert await engine.clear_data() == {"ok": True}
    run(go())


def test_clearing_data_refuses_a_link_in_the_profile_place(tmp_path, monkeypatch):
    async def go():
        engine, _browser = make_engine(tmp_path, monkeypatch)
        monkeypatch.setattr("backend.hostpath._is_link", lambda path: True)
        (tmp_path / "web-profile").mkdir()
        assert await engine.clear_data() == {"error": "profile"}
        assert (tmp_path / "web-profile").is_dir()
    run(go())


def test_a_page_of_a_connection_cannot_pass_its_tab_cap_with_new_windows(tmp_path, monkeypatch):
    async def go():
        engine, browser = make_engine(tmp_path, monkeypatch)
        opener = engine.add_tab(owner="conn-a")
        await engine.navigate(opener, SITE)
        await settle()
        for _ in range(MAX_PER_CONNECTION - 1):
            engine.add_tab(owner="conn-a")
        browser.cdp.attach({"targetId": "pop", "type": "page", "url": "", "openerId": opener.target}, True)
        await settle()
        assert len(engine.tabs_of("conn-a")) == MAX_PER_CONNECTION
        assert browser.cdp.sent("Target.closeTarget") == [{"targetId": "pop"}]
        assert opener.notice == {"kind": "popup", "url": ""}
    run(go())


def test_the_blank_start_of_a_new_target_does_not_undo_the_address(tmp_path, monkeypatch):
    """다시 뜬 엔진의 새 대상은 빈 문서부터 싣는다. 그 끝이 옛 문서의 주소로 칸을 되돌려 이동이 건너뛰어졌다(실제 브라우저에서만 드러났다)."""
    async def go():
        engine, browser = make_engine(tmp_path, monkeypatch)
        tab = await live_tab(engine, browser)
        await engine.stop()
        assert tab.committed == "" and not tab.can_back
        real = browser.launcher

        async def launcher(*args):
            process = await real(*args)
            cdp = browser.cdp

            def blank_ends(_params):
                cdp.loop.call_soon(cdp.emit, "Page.frameStoppedLoading", {"frameId": tab.target}, tab.session)
                return {}

            cdp.answers["Page.enable"] = blank_ends
            return process

        engine._launcher = launcher
        assert await engine.navigate(tab, SITE + "next") == {"ok": True}
        await settle()
        assert browser.cdp.sent("Page.navigate", tab.session) == [{"url": SITE + "next"}]
        assert tab.url == SITE + "next"
    run(go())


def test_a_new_address_in_a_crashed_tab_goes_to_a_new_target(tmp_path, monkeypatch):
    async def go():
        engine, browser = make_engine(tmp_path, monkeypatch)
        tab = await live_tab(engine, browser)
        old = tab.target
        browser.cdp.emit("Target.targetCrashed", {"targetId": old})
        await engine.navigate(tab, "https://other.example/")
        await settle()
        assert tab.target != old and tab.state == "live"
        assert browser.cdp.sent("Page.navigate", tab.session) == [{"url": "https://other.example/"}]
    run(go())


def test_when_the_browser_dies_tabs_stay_and_reload_starts_a_new_one(tmp_path, monkeypatch):
    async def go():
        engine, browser = make_engine(tmp_path, monkeypatch)
        tab = await live_tab(engine, browser)
        browser.cdp.closed = True
        browser.cdp.on_closed()
        assert tab.state == "crashed" and tab.session is None
        await engine.reload(tab)
        await settle()
        assert browser.launches == 2 and tab.session is not None
    run(go())


def test_the_late_end_of_a_browser_we_stopped_leaves_the_next_one_alone(tmp_path, monkeypatch):
    """내린 프로세스의 파이프는 조금 뒤에 끊긴다 — 그 알림이 이미 새로 뜬 엔진의 칸을 지우면 안 된다."""
    async def go():
        engine, browser = make_engine(tmp_path, monkeypatch)
        tab = await live_tab(engine, browser)
        old = browser.cdp
        await engine.stop()
        await engine.navigate(tab, SITE)
        await settle()
        session = tab.session
        old.on_closed()
        old.emit("Page.frameNavigated", {"frame": {"id": "x", "url": "https://stale.example/"}}, session)
        assert tab.session == session and tab.state == "live" and tab.url == SITE
    run(go())


def test_a_page_cannot_open_more_tabs_than_the_cap(tmp_path, monkeypatch):
    async def go():
        engine, browser = make_engine(tmp_path, monkeypatch)
        opener = await live_tab(engine, browser)
        monkeypatch.setattr("backend.web_engine.engine.MAX_TABS", 1)
        browser.cdp.attach({"targetId": "pop", "type": "page", "url": "", "openerId": opener.target}, True)
        await settle()
        assert browser.cdp.sent("Target.closeTarget") == [{"targetId": "pop"}]
        assert len(engine.all_tabs()) == 1
    run(go())


def test_without_chrome_or_edge_the_tab_keeps_its_address_and_says_why(tmp_path, monkeypatch):
    async def go():
        engine, browser = make_engine(tmp_path, monkeypatch)
        browser.fails = chromium.EngineUnavailable("missing")
        tab = engine.add_tab()
        assert await engine.navigate(tab, SITE) == {"error": "engine", "code": "missing"}
        assert tab.state == "outside" and tab.url == SITE and tab.notice == {"kind": "engine", "code": "missing"}
    run(go())


def test_a_named_browser_file_is_the_only_one_the_engine_looks_for(tmp_path, monkeypatch):
    """`NABLA_WEB_ENGINE_BINARY` 로 준 파일이 있으면 그것만 쓰고, 없는 경로면 다른 브라우저로 넘어가지 않고 None 이다 — 틀린 지정이 조용히 다른 브라우저를 띄우지 않는다."""
    other = tmp_path / "other-browser.exe"
    other.write_bytes(b"")
    monkeypatch.setattr(chromium, "sys", types.SimpleNamespace(platform="win32"))     # 어느 OS 에서든 후보 목록을 시험이 준다
    monkeypatch.setattr(chromium, "_windows_candidates", lambda: [str(other)])
    monkeypatch.delenv(chromium.BINARY_ENV, raising=False)
    assert chromium.find_browser() == str(other)        # 지정이 없으면 이 후보를 찾는다 - 아래 두 단언이 헛되지 않은 까닭
    named = tmp_path / "named-browser.exe"
    named.write_bytes(b"")
    monkeypatch.setenv(chromium.BINARY_ENV, str(named))
    assert chromium.find_browser() == str(named)
    monkeypatch.setenv(chromium.BINARY_ENV, str(tmp_path / "missing-browser.exe"))
    assert chromium.find_browser() is None


@pytest.mark.skipif(sys.platform == "win32", reason="Windows hands the pipes over by their handles")
def test_the_browser_hears_a_server_that_holds_many_open_files(tmp_path):
    """Ubuntu 의 `/bin/sh` 는 두 자리 파일 번호를 옮기지 못한다. 도는 서버의 파이프는 늘 두 자리다."""
    browser = tmp_path / "browser"
    browser.write_text("#!/bin/sh\nread -r line <&3\necho \"$line, heard\" >&4\n", encoding="utf-8")
    browser.chmod(0o755)
    held = [os.open(os.devnull, os.O_RDONLY) for _ in range(12)]
    try:
        pipes = chromium._open_pipes()
        assert min(pipes.child_read, pipes.child_write) > 9
        proc = chromium._spawn_posix(str(browser), tmp_path / "profile", pipes, dict(os.environ))
        os.close(pipes.child_read)
        os.close(pipes.child_write)
        with open(pipes.read, "rb") as answer, open(pipes.write, "wb", buffering=0) as ask:
            ask.write(b"hello\n")
            assert answer.read() == b"hello, heard\n"
        assert proc.wait(20) == 0
    finally:
        for fd in held:
            os.close(fd)


def test_a_page_dialog_waits_on_a_bar_and_its_answer_goes_to_that_page(tmp_path, monkeypatch):
    async def go():
        engine, browser = make_engine(tmp_path, monkeypatch)
        tab = await live_tab(engine, browser)
        browser.cdp.emit("Page.javascriptDialogOpening", {"url": SITE, "message": "sure?", "type": "prompt", "defaultPrompt": "d"}, tab.session)
        row = engine.snapshot()["dialogs"][0]
        assert (row["tab"], row["host"], row["page"], row["type"], row["message"], row["defaultText"]) == (tab.id, "site.example", "site.example", "prompt", "sure?", "d")
        assert engine.answer_dialog(row["id"], {"ok": True, "text": "yes"}) == {"ok": True}
        assert browser.cdp.sent("Page.handleJavaScriptDialog", tab.session) == [{"accept": True, "promptText": "yes"}]
        assert engine.snapshot()["dialogs"] == []
        assert engine.answer_dialog(row["id"], {"ok": True}) == {"error": "dialog"}
    run(go())


def test_a_beforeunload_question_reads_as_a_confirm(tmp_path, monkeypatch):
    async def go():
        engine, browser = make_engine(tmp_path, monkeypatch)
        tab = await live_tab(engine, browser)
        browser.cdp.emit("Page.javascriptDialogOpening", {"url": SITE, "message": "", "type": "beforeunload"}, tab.session)
        assert engine.snapshot()["dialogs"][0]["type"] == "confirm"
    run(go())


def test_a_download_and_a_file_picker_turn_into_a_notice(tmp_path, monkeypatch):
    async def go():
        engine, browser = make_engine(tmp_path, monkeypatch)
        tab = await live_tab(engine, browser)
        assert {"behavior": "deny", "eventsEnabled": True} in browser.cdp.sent("Browser.setDownloadBehavior")
        browser.cdp.emit("Page.downloadWillBegin", {"url": SITE + "f"}, tab.session)
        assert tab.notice == {"kind": "engine-download"}
        browser.cdp.emit("Page.fileChooserOpened", {}, tab.session)
        assert tab.notice == {"kind": "engine-upload"}
    run(go())


def _viewer():
    sent = {"texts": [], "frames": []}

    async def text(value):
        sent["texts"].append(json.loads(value))

    async def binary(value):
        sent["frames"].append(value)

    return stream.Viewer(text, binary), sent


def test_only_visible_tabs_stream_and_the_viewport_follows_the_pane(tmp_path, monkeypatch):
    async def go():
        engine, browser = make_engine(tmp_path, monkeypatch)
        tab = await live_tab(engine, browser)
        hidden = await live_tab(engine, browser, "https://other.example/")
        viewer, _ = _viewer()
        engine.join(viewer)
        await engine.set_views(viewer, [{"id": tab.id, "width": 640, "height": 480, "scale": 2}])
        assert browser.cdp.sent("Page.startScreencast", tab.session)
        assert not browser.cdp.sent("Page.startScreencast", hidden.session)
        assert browser.cdp.sent("Emulation.setDeviceMetricsOverride", tab.session)[-1] == {"width": 640, "height": 480, "deviceScaleFactor": 2.0, "mobile": False}
        await engine.set_views(viewer, [])
        assert browser.cdp.sent("Page.stopScreencast", tab.session)
    run(go())


def test_a_view_that_arrives_while_the_browser_starts_still_gets_its_stream(tmp_path, monkeypatch):
    """화면은 칸 줄을 받자마자 자리를 보낸다 — 첫 주소를 여는 동안이면 세션이 아직 없다. 세션이 생길 때 스트림이 걸려야 한다."""
    async def go():
        engine, browser = make_engine(tmp_path, monkeypatch)
        viewer, _ = _viewer()
        engine.join(viewer)
        tab = engine.add_tab()
        await engine.set_views(viewer, [{"id": tab.id, "width": 640, "height": 480}])
        await engine.navigate(tab, SITE)
        await settle()
        assert browser.cdp.sent("Page.startScreencast", tab.session)
        assert browser.cdp.sent("Emulation.setDeviceMetricsOverride", tab.session)[0]["width"] == 640
    run(go())


def test_a_frame_reaches_the_viewer_as_a_packet_and_the_next_waits_for_its_ack(tmp_path, monkeypatch):
    async def go():
        engine, browser = make_engine(tmp_path, monkeypatch)
        tab = await live_tab(engine, browser)
        viewer, sent = _viewer()
        engine.join(viewer)
        pump = asyncio.ensure_future(viewer.pump())
        await engine.set_views(viewer, [{"id": tab.id, "width": 640, "height": 480}])
        browser.cdp.emit("Page.screencastFrame", {"data": base64.b64encode(b"JPEG").decode(), "sessionId": 7,
                                                  "metadata": {"deviceWidth": 640, "deviceHeight": 480}}, tab.session)
        await settle()
        packet = sent["frames"][0]
        size = struct.unpack("<I", packet[:4])[0]
        assert json.loads(packet[4:4 + size]) == {"tab": tab.id, "ack": 7, "w": 640, "h": 480}
        assert packet[4 + size:] == b"JPEG"
        assert not browser.cdp.sent("Page.screencastFrameAck", tab.session)
        engine.ack(tab, 7)
        assert browser.cdp.sent("Page.screencastFrameAck", tab.session) == [{"sessionId": 7}]
        pump.cancel()
    run(go())


def test_a_stopped_viewer_holds_one_state_and_every_answer(tmp_path):
    async def go():
        viewer, sent = _viewer()
        viewer.say({"event": "state", "state": {"n": 1}})
        viewer.say({"event": "reply", "id": 1, "result": {}})
        viewer.say({"event": "state", "state": {"n": 2}})
        pump = asyncio.ensure_future(viewer.pump())
        await settle()
        assert [row.get("state", {}).get("n") for row in sent["texts"]] == [2, None]
        pump.cancel()
    run(go())


def test_a_slow_viewer_gets_only_the_latest_frame(tmp_path):
    async def go():
        viewer, sent = _viewer()
        viewer.offer("bt_a", b"old")
        viewer.offer("bt_a", b"new")
        pump = asyncio.ensure_future(viewer.pump())
        await settle()
        assert sent["frames"] == [b"new"]
        pump.cancel()
    run(go())


def test_a_frame_nobody_watches_is_acknowledged_so_the_stream_does_not_stall(tmp_path, monkeypatch):
    async def go():
        engine, browser = make_engine(tmp_path, monkeypatch)
        tab = await live_tab(engine, browser)
        browser.cdp.emit("Page.screencastFrame", {"data": "", "sessionId": 3}, tab.session)
        assert browser.cdp.sent("Page.screencastFrameAck", tab.session) == [{"sessionId": 3}]
    run(go())


def test_the_last_viewer_leaving_stops_the_stream(tmp_path, monkeypatch):
    async def go():
        engine, browser = make_engine(tmp_path, monkeypatch)
        tab = await live_tab(engine, browser)
        viewer, _ = _viewer()
        engine.join(viewer)
        await engine.set_views(viewer, [{"id": tab.id, "width": 640, "height": 480}])
        engine.leave(viewer)
        assert browser.cdp.sent("Page.stopScreencast", tab.session)
    run(go())


def test_an_idle_engine_stops_and_a_visible_tab_loads_again(tmp_path, monkeypatch):
    async def go():
        engine, browser = make_engine(tmp_path, monkeypatch, idle_stop_s=0.02)
        tab = await live_tab(engine, browser)
        await asyncio.sleep(0.08)
        assert browser.closed == 1 and tab.state == "restored" and tab.session is None
        viewer, _ = _viewer()
        engine.join(viewer)
        await engine.set_views(viewer, [{"id": tab.id, "width": 640, "height": 480}])
        for _ in range(100):
            if tab.session:
                break
            await asyncio.sleep(0.01)                   # 프로필 준비는 스레드에서 돈다
        assert browser.launches == 2 and tab.state == "live"
        await engine.shutdown()
    run(go())


def test_a_viewer_with_no_tabs_does_not_keep_the_engine_up(tmp_path, monkeypatch):
    async def go():
        engine, browser = make_engine(tmp_path, monkeypatch, idle_stop_s=0.02)
        tab = await live_tab(engine, browser)
        viewer, _ = _viewer()
        engine.join(viewer)
        await engine.close_tab(tab.id)
        await asyncio.sleep(0.08)
        assert browser.closed == 1
    run(go())


def test_a_tab_closed_while_its_target_is_made_leaves_nothing_behind(tmp_path, monkeypatch):
    async def go():
        engine, browser = make_engine(tmp_path, monkeypatch)
        await live_tab(engine, browser)
        tab = engine.add_tab()

        def closing(_params):
            engine._remove(tab)                         # 사람이 닫았다 — 대상을 만드는 답을 기다리는 사이다
            return {"targetId": "late"}

        browser.cdp.answers["Target.createTarget"] = closing
        await engine.navigate(tab, SITE)
        await settle()
        assert engine.find(tab.id) is None
        assert browser.cdp.sent("Target.closeTarget") == [{"targetId": "late"}]
    run(go())


def test_a_page_opened_without_an_opener_during_a_create_becomes_a_tab(tmp_path, monkeypatch):
    async def go():
        engine, browser = make_engine(tmp_path, monkeypatch)
        browser.fails = None
        await live_tab(engine, browser)
        cdp = browser.cdp
        real = cdp._answer

        def create(params):
            cdp.answers.pop("Target.createTarget")
            answer = real("Target.createTarget", params)
            cdp.answers["Target.createTarget"] = create
            cdp.loop.call_soon(cdp.attach, {"targetId": "stray", "type": "page", "url": ""}, True)
            return answer

        cdp.answers["Target.createTarget"] = create
        await live_tab(engine, browser, "https://other.example/")
        await settle()
        assert "Sstray" in engine._by_session
        assert "Runtime.runIfWaitingForDebugger" in cdp.order("Sstray")
    run(go())


async def failing_creation(engine, browser, attach=()):
    """답을 기다리던 만들기 하나가 실패로 끝난다. `attach` 의 대상은 그 답보다 먼저 붙는다. (칸, 만들 때 준 주소)"""
    cdp = browser.cdp
    cdp.silent.add("Target.createTarget")
    tab = engine.add_tab()
    opening = asyncio.ensure_future(engine.navigate(tab, SITE))
    await settle()
    url = cdp.sent("Target.createTarget")[-1]["url"]
    for info in attach:
        cdp.attach({"type": "page", "url": "", **info(url)}, True)
    await settle()
    cdp.held.pop().set_exception(chromium.CdpError("Target.createTarget did not answer"))
    assert await opening == {"error": "engine", "code": "start"}
    cdp.silent.clear()
    await settle()
    return tab, url


@pytest.mark.parametrize("late", [False, True])
@pytest.mark.parametrize("told", [True, False])
def test_a_page_left_by_a_failed_creation_is_closed_and_the_next_one_gets_its_own(tmp_path, monkeypatch, late, told):
    """답이 실패여도 브라우저는 페이지를 만들었을 수 있다(#367). 답보다 먼저 붙었든 뒤늦게 붙든 닫고 칸으로 들이지 않는다. 붙는 순간에 주소를 비워 보내는
    브라우저(`told` 가 거짓)에게는 물어본다."""
    async def go():
        engine, browser = make_engine(tmp_path, monkeypatch)
        first = await live_tab(engine, browser)
        cdp, made = browser.cdp, []
        cdp.answers["Target.getTargetInfo"] = lambda params: {"targetInfo": {"url": made[0]} if params["targetId"] == "left" else {}}

        def left(url):
            made[:] = [url]
            return {"targetId": "left", "url": url if told else ""}

        tab, url = await failing_creation(engine, browser, () if late else (left,))
        if late:
            assert cdp.sent("Target.closeTarget") == []
            cdp.attach({"type": "page", **left(url)}, True)
            await settle()
        assert cdp.sent("Target.closeTarget") == [{"targetId": "left"}]
        assert engine.all_tabs() == [first, tab] and "Sleft" not in engine._by_session
        assert await engine.reload(tab) == {"ok": True}
        await settle()
        assert engine.all_tabs() == [first, tab] and tab.target == "T2" and tab.session == "ST2"
        assert cdp.sent("Target.createTarget")[-1]["url"] != url and len(cdp.sent("Target.closeTarget")) == 1
    run(go())


def test_a_page_left_while_another_creation_still_waits_is_closed_at_once(tmp_path, monkeypatch):
    """기다리는 만들기의 페이지는 그대로 맡아 두고, 실패한 만들기의 페이지만 닫는다."""
    async def go():
        engine, browser = make_engine(tmp_path, monkeypatch)
        first = await live_tab(engine, browser)
        cdp = browser.cdp
        cdp.silent.add("Target.createTarget")
        failing, waiting = engine.add_tab(), engine.add_tab()
        openings = []
        for tab in (failing, waiting):
            openings.append(asyncio.ensure_future(engine.navigate(tab, SITE)))
            await settle()
        cdp.attach({"targetId": "left", "type": "page", "url": cdp.sent("Target.createTarget")[-2]["url"]}, True)
        cdp.attach({"targetId": "mine", "type": "page", "url": cdp.sent("Target.createTarget")[-1]["url"]}, True)
        await settle()
        cdp.held[0].set_exception(chromium.CdpError("Target.createTarget did not answer"))
        assert await openings[0] == {"error": "engine", "code": "start"}
        await settle()
        assert cdp.sent("Target.closeTarget") == [{"targetId": "left"}] and engine.all_tabs() == [first, failing, waiting]
        cdp.held[1].set_result({"targetId": "mine"})
        assert await openings[1] == {"ok": True}
        await settle()
        assert engine.all_tabs() == [first, failing, waiting] and (waiting.target, waiting.session) == ("mine", "Smine")
        assert len(cdp.sent("Target.closeTarget")) == 1
    run(go())


def test_a_window_a_person_opens_around_a_failed_creation_is_not_thrown_away(tmp_path, monkeypatch):
    """Ctrl 을 누르고 연 링크의 창은 연 칸 표지도 주소도 없이 붙는다(2026-12-29 실측). 만들기가 실패해도 답을 기다리는 사이에 온 창과 그 뒤에 온 창이 모두 깨어나 칸이 된다."""
    async def go():
        engine, browser = make_engine(tmp_path, monkeypatch)
        first = await live_tab(engine, browser)
        tab, _url = await failing_creation(engine, browser, (lambda url: {"targetId": "during"},))
        browser.cdp.attach({"targetId": "after", "type": "page", "url": ""}, True)
        await settle()
        assert [row.target for row in engine.all_tabs()] == [first.target, None, "during", "after"]
        assert browser.cdp.sent("Target.closeTarget") == []
        assert all("Runtime.runIfWaitingForDebugger" in browser.cdp.order(session) for session in ("Sduring", "Safter"))
    run(go())


def test_a_surface_that_missed_the_first_frame_can_ask_again(tmp_path, monkeypatch):
    async def go():
        engine, browser = make_engine(tmp_path, monkeypatch)
        tab = await live_tab(engine, browser)
        viewer, _ = _viewer()
        engine.join(viewer)
        await engine.set_views(viewer, [{"id": tab.id, "width": 640, "height": 480}])
        engine.repaint(tab)
        assert browser.cdp.sent("Page.stopScreencast", tab.session)
        assert len(browser.cdp.sent("Page.startScreencast", tab.session)) == 2
    run(go())


def test_a_viewer_keeps_the_engine_from_stopping(tmp_path, monkeypatch):
    async def go():
        engine, browser = make_engine(tmp_path, monkeypatch, idle_stop_s=0.02)
        await live_tab(engine, browser)
        viewer, _ = _viewer()
        engine.join(viewer)
        await asyncio.sleep(0.08)
        assert browser.closed == 0
        await engine.shutdown()
    run(go())


def test_clear_data_closes_the_tabs_and_removes_the_profile(tmp_path, monkeypatch):
    async def go():
        engine, browser = make_engine(tmp_path, monkeypatch)
        await live_tab(engine, browser)
        profile = tmp_path / "web-profile"
        assert profile.is_dir()
        (profile / "Cookies").write_text("x")
        assert await engine.clear_data() == {"ok": True}
        assert not profile.exists() and engine.snapshot()["tabs"] == []
    run(go())


def test_the_user_agent_loses_only_the_headless_mark():
    override = user_agent_override({"product": "Edg/156.0.1.2", "userAgent": "Mozilla HeadlessChrome/156.0.0.0 Safari Edg/156"}, "ko-KR,ko")
    assert override["userAgent"] == "Mozilla Chrome/156.0.0.0 Safari Edg/156"
    assert override["acceptLanguage"] == "ko-KR,ko"
    assert {"brand": "Microsoft Edge", "version": "156"} in override["userAgentMetadata"]["brands"]
