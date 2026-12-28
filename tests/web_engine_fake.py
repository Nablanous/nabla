"""웹 칸 시험의 가짜 브라우저 — 엔진이 보내는 CDP 를 적어 두고, 시험이 사건을 민다. 실제 프로세스를 띄우지 않는다."""
from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any, Callable, Optional

from backend.web_engine.chromium import CdpError, EngineProcess
from backend.web_engine.engine import WebEngine

VERSION = {"product": "Chrome/156.0.1.2", "userAgent": "Mozilla/5.0 HeadlessChrome/156.0.0.0 Safari/537.36"}
FLOOR = "T-floor"


class FakeCdp:
    def __init__(self, loop: asyncio.AbstractEventLoop, on_event: Callable, on_closed: Callable) -> None:
        self.loop = loop
        self.on_event = on_event
        self.on_closed = on_closed
        self.closed = False
        self.log: list[tuple[str, Optional[dict], Optional[str]]] = []
        self.next_target = 0
        self.answers: dict[str, Any] = {}
        self.silent: set[str] = set()                   # 답하지 않는 명령 — 깨우기 전의 렌더러 명령을 흉내 낸다
        self.held: list[asyncio.Future] = []            # 답이 묶인 명령 — 시험이 늦게 답한다
        self.navigates = False

    def _answer(self, method: str, params: Optional[dict]) -> Any:
        if method in self.answers:
            value = self.answers[method]
            if isinstance(value, Exception):
                raise value
            return value(params) if callable(value) else value
        if method == "Browser.getVersion":
            return VERSION
        if method == "Target.getTargets":
            return {"targetInfos": [{"targetId": FLOOR, "type": "page"}]}
        if method == "Target.createTarget":
            self.next_target += 1
            target = f"T{self.next_target}"
            self.loop.call_soon(self.attach, {"targetId": target, "type": "page", "url": (params or {})["url"]}, True)
            return {"targetId": target}
        if method == "Page.getNavigationHistory":
            return {"entries": [], "currentIndex": 0}
        if method == "Target.getTargetInfo":
            return {"targetInfo": {}}
        return {}

    def attach(self, info: dict, waiting: bool, parent: Optional[str] = None) -> str:
        session = "S" + str(info["targetId"])
        self.emit("Target.attachedToTarget", {"sessionId": session, "targetInfo": info, "waitingForDebugger": waiting}, parent)
        return session

    def emit(self, method: str, params: dict, session: Optional[str] = None) -> None:
        self.on_event(method, params, session)

    def commit(self, session: Optional[str], url: str) -> None:
        """이동 하나가 끝난 모양 — 문서가 되고 불러오기가 멈춘다. `navigates` 가 켜져 있으면 `Page.navigate` 가 스스로 부른다."""
        target = (session or "")[1:]
        self.emit("Page.frameNavigated", {"frame": {"id": target, "url": url}}, session)
        self.emit("Page.frameStoppedLoading", {"frameId": target}, session)

    def request(self, method: str, params: Optional[dict] = None, session: Optional[str] = None) -> asyncio.Future:
        self.log.append((method, params, session))
        future: asyncio.Future = self.loop.create_future()
        if method in self.silent:
            self.held.append(future)
            return future
        if method == "Page.navigate" and self.navigates:
            self.loop.call_soon(self.commit, session, (params or {}).get("url") or "")
        try:
            future.set_result(self._answer(method, params))
        except CdpError as exc:
            future.set_exception(exc)
        return future

    async def call(self, method: str, params: Optional[dict] = None, session: Optional[str] = None, timeout: float = 20.0) -> dict:
        return await asyncio.wait_for(self.request(method, params, session), timeout)

    def post(self, method: str, params: Optional[dict] = None, session: Optional[str] = None) -> None:
        self.log.append((method, params, session))

    def sent(self, method: str, session: Optional[str] = None) -> list[Optional[dict]]:
        return [row[1] for row in self.log if row[0] == method and (session is None or row[2] == session)]

    def order(self, session: str) -> list[str]:
        return [row[0] for row in self.log if row[2] == session]


class Browser:
    """`launcher` 자리에 끼운다. `missing` 이면 띄우기가 실패한다."""

    def __init__(self) -> None:
        self.cdp: Optional[FakeCdp] = None
        self.launches = 0
        self.navigates = False                          # 새 브라우저의 `FakeCdp.navigates` — 엔진을 다시 띄우는 시험이 쓴다
        self.closed = 0
        self.fails: Optional[Exception] = None

    async def launcher(self, loop: asyncio.AbstractEventLoop, _profile: Path, on_event: Callable, on_closed: Callable) -> EngineProcess:
        if self.fails is not None:
            raise self.fails
        self.launches += 1
        self.cdp = FakeCdp(loop, on_event, on_closed)
        self.cdp.navigates = self.navigates

        async def close() -> None:
            self.closed += 1
            self.cdp.closed = True

        return EngineProcess(cdp=self.cdp, close=close)


def make_engine(tmp_path: Path, monkeypatch: Any, **kwargs: Any) -> tuple[WebEngine, Browser]:
    monkeypatch.setenv("NABLA_WEB_ENGINE_PROFILE", str(tmp_path / "web-profile"))
    browser = Browser()
    engine = WebEngine(tmp_path, launcher=browser.launcher, **kwargs)
    engine.note_app([5173], ["https://my-pc.tailnet.ts.net"])
    return engine, browser


async def settle() -> None:
    for _ in range(12):
        await asyncio.sleep(0)
