"""웹 칸의 엔진(D554) — 칸 목록과 CDP 사건을 잇는 상태 기계. 사람의 화면과 에이전트가 같은 칸을 쥔다.

칸(`Tab`)은 데스크톱 셸의 칸과 같은 모양으로 화면에 나간다 — pane 배치 · 탭 줄 · 도구 줄은 두 판에서 한 벌이다. 엔진은 처음 주소를 실을 때 뜨고 아무도 쓰지 않으면 내려간다.
칸의 주소 · 제목은 메모리에만 있고 로그 · 감사에 싣지 않는다(D188 7 의 남는 뜻).

새 대상은 브라우저 수준의 자동 붙기로 **멈춘 채** 온다(`waitForDebuggerOnStart`). 문서 요청 검사(`Fetch`)를 건 뒤에야 깨우므로 페이지가 연 새 창의 첫 이동도 검사를 지난다.
다른 출처의 하위 프레임은 따로 된 대상이라 같은 방법으로 붙어 검사한다. 앱 주소는 204 로 답한다 — 이동이 없던 일이 되어 지금 페이지가 그대로 남는다(2026-11-03 실측).
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import logging
import os
import platform
import re
import secrets
import shutil
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterable, Optional

from backend.web_engine import chromium, policy, stream
from backend.web_engine.chromium import CdpError, EngineProcess, EngineUnavailable

_log = logging.getLogger("nabla.web_engine")

PROFILE_ENV = "NABLA_WEB_ENGINE_PROFILE"
TAB_ID = re.compile(r"^bt_[0-9a-f]{16}$")
DIALOG_ID = re.compile(r"^bg_[0-9a-f]{16}$")
DEFAULT_VIEW = (1280, 800, 1.0)
JPEG_QUALITY = 80
MAX_TABS = 48
MAX_PER_CONNECTION = 4
MAX_MESSAGE = 2000
PROFILE_REMOVE_TRIES = 6
IDLE_STOP_S = 600.0
IDLE_CHECK_S = 30.0
NAVIGATE_TIMEOUT_S = 60.0
SETTLE_POLL_S = 0.05
TITLE_READ_S = 1.0
HISTORY_SETTLE_S = 0.25
_LANGUAGES = re.compile(r"^[A-Za-z0-9,;=. -]{1,120}$")
_WEB = re.compile(r"^https?:", re.I)
_WEB_PREFIX = re.compile(r"^https?://", re.I)


def token(prefix: str) -> str:
    return f"{prefix}_{secrets.token_hex(8)}"


def profile_dir(root: Path) -> Path:
    """엔진 프로필의 자리 — 쿠키가 살므로 데이터 뿌리 밖의 사용자 전용 폴더다(D188 4 와 같은 뜻). 뿌리마다 따로라 시험판이 상주의 로그인을 보지 않는다."""
    named = os.environ.get(PROFILE_ENV)
    if named:
        return Path(named)
    base = Path(os.environ["LOCALAPPDATA"]) if os.environ.get("LOCALAPPDATA") else Path.home() / ".local" / "share"
    return base / "Nabla" / "web-engine" / hashlib.sha256(str(root).encode("utf-8")).hexdigest()[:16]


def _ready_profile(path: Path) -> Path:
    from backend import private_paths

    try:
        if path.exists():
            private_paths.check_private(path)              # 폴더 전체를 다시 좁히지 않는다 — 프로필은 파일이 수천 개다
            return path
        return private_paths.private_directory(path)
    except OSError:
        raise EngineUnavailable("profile") from None


def _remove_profile(path: Path) -> dict:
    """프로필 폴더를 지운다 — 링크 · 정션은 따라가지 않는다. 브라우저가 막 끝나면 Windows 가 파일을 잠깐 쥐므로 몇 번 다시 한다."""
    from backend import hostpath

    for attempt in range(PROFILE_REMOVE_TRIES):
        try:
            if hostpath._is_link(path):
                return {"error": "profile"}
            shutil.rmtree(path)
            return {"ok": True}
        except FileNotFoundError:
            return {"ok": True}                             # 이미 없다 — 한 번도 페이지를 열지 않았거나 방금 지웠다
        except OSError:
            if attempt + 1 < PROFILE_REMOVE_TRIES:
                time.sleep(0.5)
    return {"error": "profile"}


def user_agent_override(version: dict, languages: Optional[str]) -> dict:
    """헤드리스 표지만 걷은 UA — 엔진은 진짜 Chrome · Edge 이고 사람이 쓰는 칸이다. 표지가 남으면 많은 사이트가 봇으로 막는다(D214 와 같은 뜻)."""
    agent = str(version.get("userAgent") or "").replace("HeadlessChrome", "Chrome")
    product = str(version.get("product") or "Chrome/0")
    full = product.split("/")[-1]
    major = full.split(".")[0]
    brand = "Microsoft Edge" if product.startswith("Edg") else "Google Chrome"
    system = {"Windows": ("Windows", "Win32"), "Darwin": ("macOS", "MacIntel")}.get(platform.system(), ("Linux", "Linux x86_64"))
    override = {"userAgent": agent, "platform": system[1], "userAgentMetadata": {
        "brands": [{"brand": "Chromium", "version": major}, {"brand": brand, "version": major}, {"brand": "Not=A?Brand", "version": "24"}],
        "fullVersion": full, "platform": system[0], "platformVersion": "", "architecture": "x86", "model": "", "mobile": False}}
    if languages:
        override["acceptLanguage"] = languages
    return override


@dataclass
class Tab:
    """칸 하나. `state` 는 empty(주소 전) · live · failed · crashed · blocked(실을 페이지 없이 막힘) · outside(엔진이 없어 바깥으로) · restored(엔진이 내려가 다시 실을 칸)."""
    id: str
    url: str = ""
    title: str = ""
    state: str = "empty"
    loading: bool = False
    can_back: bool = False
    can_forward: bool = False
    blocked: Optional[str] = None
    error: Optional[dict] = None
    notice: Optional[dict] = None
    opener: Optional[str] = None
    owner: Optional[str] = None                # 이 칸을 연 연결 — 사람이 연 칸은 None
    target: Optional[str] = None
    session: Optional[str] = None
    committed: str = ""                        # 문서가 된 마지막 웹 주소 — 없으면 아직 페이지가 없다
    entries: list[dict] = field(default_factory=list)
    index: int = 0
    casting: bool = False
    opening: Optional[asyncio.Future] = None   # 대상을 만드는 중 — 한 칸에 대상은 하나다
    asked: int = 0                             # 주소 요청의 순번 — 대상을 기다리는 사이 더 새 주소가 왔는지 안다
    metrics: Optional[tuple[int, int, float]] = None
    title_read: float = 0.0
    refs: dict[str, int] = field(default_factory=dict)  # 에이전트의 마지막 읽기가 준 표지 → 노드
    ref_info: dict[str, tuple[str, str]] = field(default_factory=dict)  # 같은 읽기의 표지 → (역할, 이름) - 승인 문(D595)이 누르는 대상을 읽는다

    def public(self) -> dict:
        web = self.state not in ("empty", "blocked", "outside")
        return {"id": self.id, "url": self.url, "title": self.title, "state": self.state, "loading": self.loading,
                "canGoBack": self.can_back, "canGoForward": self.can_forward,
                "secure": (True if self.url.lower().startswith("https:") else False if self.url.lower().startswith("http:") else None) if web else None,
                "blocked": self.blocked, "error": self.error, "notice": self.notice, "opener": self.opener, "owner": self.owner}


class WebEngine:
    def __init__(self, root: Path, launcher: Optional[Callable] = None, idle_stop_s: float = IDLE_STOP_S) -> None:
        self._root = Path(root)
        self._launcher = launcher or chromium.launch
        self._idle_stop_s = idle_stop_s
        self._process: Optional[EngineProcess] = None
        self._starting: Optional[EngineProcess] = None
        self._start_lock = asyncio.Lock()
        self._tabs: list[Tab] = []
        self._by_session: dict[str, Tab] = {}          # 칸의 세션과 그 칸의 하위 프레임 세션
        self._by_target: dict[str, Tab] = {}
        self._floor: set[str] = set()                  # 브라우저가 처음 띄운 빈 페이지 — 마지막 칸을 닫아도 브라우저가 살게 남긴다
        self._parked: dict[str, tuple[dict, str, bool]] = {} # createTarget 의 답보다 먼저 붙은 대상
        self._discard: set[str] = set()                # 닫으라고 보낸 대상 — 뒤늦게 붙어도 새 칸이 아니다
        self._failed: set[str] = set()                 # 실패한 만들기가 준 주소 — 그 주소로 남은 페이지는 누구의 칸도 아니다
        self._awaiting: dict[str, asyncio.Future] = {}
        self._creating = 0
        self._dialogs: list[dict] = []
        self._viewers: list[stream.Viewer] = []
        self._agent_override: dict = {}
        self._languages: Optional[str] = None
        self._app_ports: set[int] = set()
        self._app_origins: set[tuple] = set()
        self._push_queued = False
        self._tasks: set[asyncio.Task] = set()
        self._last_used = time.monotonic()
        self._idle: Optional[asyncio.Task] = None
        self._generation = 0

    # ---- 판정의 재료

    def note_app(self, ports: Iterable[Optional[int]], origins: Iterable[str] = ()) -> None:
        self._app_ports.update(port for port in ports if isinstance(port, int))
        self._app_origins.update(key for key in map(policy.origin_key, origins) if key)

    def verdict(self, url: str, *, main: bool = True) -> str:
        return (policy.top_level_verdict if main else policy.subframe_verdict)(url, self._app_ports, self._app_origins)

    def set_languages(self, value: Any) -> None:
        if isinstance(value, str) and _LANGUAGES.fullmatch(value):
            self._languages = value

    def touch(self) -> None:
        self._last_used = time.monotonic()

    # ---- 상태

    def find(self, tab_id: Any) -> Optional[Tab]:
        if not isinstance(tab_id, str) or not TAB_ID.fullmatch(tab_id):
            return None
        return next((tab for tab in self._tabs if tab.id == tab_id), None)

    def tabs_of(self, owner: Optional[str]) -> list[Tab]:
        return [tab for tab in self._tabs if tab.owner == owner]

    def all_tabs(self) -> list[Tab]:
        return list(self._tabs)

    def snapshot(self) -> dict:
        return {"tabs": [tab.public() for tab in self._tabs], "focused": None, "prompts": [], "dialogs": list(self._dialogs),
                "downloads": [], "settings": None}

    def _push(self) -> None:
        if self._push_queued:
            return
        self._push_queued = True
        asyncio.get_running_loop().call_soon(self._flush)

    def _flush(self) -> None:
        self._push_queued = False
        state = self.snapshot()
        for viewer in self._viewers:
            viewer.say({"event": "state", "state": state})

    def _spawn(self, coro: Any) -> None:
        task = asyncio.ensure_future(coro)
        self._tasks.add(task)
        task.add_done_callback(self._reap)

    def _reap(self, task: asyncio.Task) -> None:
        self._tasks.discard(task)
        if not task.cancelled() and task.exception() is not None:
            exc = task.exception()
            if not isinstance(exc, (CdpError, EngineUnavailable)):
                _log.warning("web engine task failed (%s)", type(exc).__name__)

    # ---- 엔진 수명

    async def _ensure_started(self) -> EngineProcess:
        if self._process is not None and not self._process.cdp.closed:
            return self._process
        async with self._start_lock:
            if self._process is not None and not self._process.cdp.closed:
                return self._process
            profile = await asyncio.to_thread(_ready_profile, profile_dir(self._root))
            # 내린 프로세스의 뒤늦은 끝 알림 · 사건이 새 프로세스의 칸을 지우지 않게 세대를 건다
            self._generation += 1
            generation = self._generation

            def on_event(method: str, params: dict, session: Optional[str]) -> None:
                if generation == self._generation:
                    self._on_event(method, params, session)

            process = await self._launcher(asyncio.get_running_loop(), profile, on_event, lambda: self._on_lost(generation))
            # 준비하는 동안에도 대상이 멈춘 채 붙는다 — `_cdp()` 가 답해야 깨울 수 있다. 다른 호출은 잠금에서 기다린다
            self._starting = process
            try:
                await self._prepare_browser(process)
            except CdpError:
                await process.close()
                raise EngineUnavailable("start") from None
            finally:
                self._starting = None
            self._process = process
            self._last_used = time.monotonic()
            self._idle = asyncio.ensure_future(self._idle_watch(process))
            _log.info("web engine started")
            return process

    async def _prepare_browser(self, process: EngineProcess) -> None:
        cdp = process.cdp
        version = await cdp.call("Browser.getVersion", timeout=30.0)
        self._agent_override = user_agent_override(version, self._languages)
        targets = await cdp.call("Target.getTargets")
        self._floor = {row["targetId"] for row in targets.get("targetInfos", []) if row.get("type") == "page"}
        await cdp.call("Target.setDiscoverTargets", {"discover": True})
        await cdp.call("Target.setAutoAttach", {"autoAttach": True, "waitForDebuggerOnStart": True, "flatten": True})
        # 저장 창을 띄울 자리가 없다 — 받지 않고 칸에 알린다. 칸이 바깥으로 여는 길을 보인다
        await cdp.call("Browser.setDownloadBehavior", {"behavior": "deny", "eventsEnabled": True})

    def _cdp(self) -> Optional[chromium.Cdp]:
        process = self._process or self._starting
        return process.cdp if process is not None and not process.cdp.closed else None

    def _on_lost(self, generation: int) -> None:
        """브라우저가 스스로 끝났다 — 칸은 남기고 다시 실을 때 새 엔진을 띄운다. 우리가 내린 프로세스의 끝은 일이 아니다."""
        if generation != self._generation or self._process is None:
            return
        self._forget_process("crashed")
        self._push()

    def _forget_process(self, state: str) -> None:
        self._process = None
        self._by_session.clear()
        self._by_target.clear()
        self._parked.clear()
        self._discard.clear()
        self._failed.clear()
        for waiter in self._awaiting.values():
            if not waiter.done():
                waiter.set_exception(CdpError("The browser engine closed"))
        self._awaiting.clear()
        self._dialogs.clear()
        for tab in self._tabs:
            self._forget_page(tab)
            tab.metrics = None
            tab.loading = False
            if tab.state == "live":
                tab.state = state

    @staticmethod
    def _forget_page(tab: Tab) -> None:
        """대상이 사라졌다 — 그 대상의 문서 · 기록은 새 대상의 것이 아니다. 남겨 두면 새 대상의 빈 문서가 끝날 때 칸의 주소가 옛 문서로 되돌아간다."""
        tab.session = tab.target = None
        tab.casting = False
        tab.committed = ""
        tab.entries = []
        tab.index = 0
        tab.can_back = tab.can_forward = False
        tab.refs = {}

    async def _idle_watch(self, process: EngineProcess) -> None:
        while self._process is process and not process.cdp.closed:
            await asyncio.sleep(min(IDLE_CHECK_S, self._idle_stop_s))
            # 화면이 열려 있어도 칸이 없으면 쓰는 사람이 없다
            if (not self._viewers or not self._tabs) and time.monotonic() - self._last_used >= self._idle_stop_s:
                _log.info("web engine stopped after being idle")
                await self.stop()
                return

    async def stop(self) -> None:
        """엔진을 내린다. 칸은 줄로 남고 보일 때 다시 실린다. 뜨는 중이면 다 뜬 뒤에 내린다 — 시작과 같은 잠금을 지난다."""
        async with self._start_lock:
            await self._stop_process()

    async def _stop_process(self) -> None:
        process, self._process = self._process, None
        if process is None:
            return
        self._forget_process("restored")
        await process.close()
        self._push()

    async def shutdown(self) -> None:
        if self._idle is not None:
            self._idle.cancel()
        await self.stop()
        self._tabs.clear()

    # ---- 대상 만들기와 붙기

    async def _ensure_target(self, tab: Tab) -> None:
        """칸의 대상을 준비한다. 만드는 중에 온 다음 주소는 같은 만들기를 기다린다 — 대상이 둘 생기면 칸이 어느 쪽을 쥐는지 흐려진다."""
        if tab.session is not None:
            return
        if tab.opening is None:
            tab.opening = asyncio.ensure_future(self._create_target(tab))
            tab.opening.add_done_callback(lambda done: self._opened(tab, done))
        await asyncio.shield(tab.opening)

    @staticmethod
    def _opened(tab: Tab, done: asyncio.Future) -> None:
        tab.opening = None
        if not done.cancelled():
            done.exception()                                # 기다리던 호출이 먼저 끝났어도 경고로 남기지 않는다

    async def _create_target(self, tab: Tab) -> None:
        process = await self._ensure_started()
        cdp = process.cdp
        # 답이 실패여도 브라우저는 페이지를 만들었을 수 있다(#367). 만들 때마다 다른 주소를 주어, 그 페이지가 이미 붙었든 뒤늦게 붙든 알아보고 닫는다
        url = f"about:blank#{secrets.token_hex(8)}"
        self._creating += 1
        try:
            # 창마다 칸 하나 — 한 창의 뒤쪽 칸은 그려지지 않아 구획 둘이 나란히 보일 수 없다
            target = (await cdp.call("Target.createTarget", {"url": url, "newWindow": True}))["targetId"]
            parked = self._parked.pop(target, None)
        except (CdpError, asyncio.TimeoutError):
            self._failed.add(url)
            raise
        finally:
            self._creating -= 1
            self._sort_parked()
        if tab not in self._tabs:
            self._close_target(target, attached=False)      # 기다리는 사이 사람이 칸을 닫았다
            raise CdpError("The web tab closed")
        tab.target = target
        self._by_target[target] = tab
        waiter = asyncio.get_running_loop().create_future()
        self._awaiting[target] = waiter
        if parked is not None:
            self._spawn(self._bring_up(tab, *parked[1:]))
        try:
            await asyncio.wait_for(waiter, chromium.CALL_TIMEOUT_S)
        except (CdpError, asyncio.TimeoutError):
            self._awaiting.pop(target, None)
            if tab.target == target:
                self._drop_target(tab)
            raise

    def _sort_parked(self) -> None:
        """만들기 하나가 끝날 때마다 맡긴 대상을 다시 가른다 — 실패한 만들기의 페이지는 닫는다. 나머지는 답을 기다리는 만들기가 있으면 다시 맡기고, 없으면
        연 칸 표지가 없는 창(Ctrl 을 누르고 연 링크)이라 새 칸으로 받는다."""
        held, self._parked = self._parked, {}
        for info, session, waiting in held.values():
            self._spawn(self._attached({"sessionId": session, "targetInfo": info, "waitingForDebugger": waiting}, None))

    async def _left_over(self, cdp: chromium.Cdp, info: dict) -> bool:
        """실패한 만들기가 남긴 페이지인가 — 만들 때 준 주소로 안다. 연 칸 표지나 주소가 비었다는 것으로는 모른다: Ctrl 을 누르고 연 링크의 창도 그렇게
        붙는다(2026-12-29 실측, Chrome · Edge 159)."""
        url = info.get("url")
        if self._failed and not url:
            # 붙는 순간에는 주소를 비워 보내고 곧 채우는 브라우저가 있다(chrome-headless-shell 156 실측)
            try:
                url = ((await cdp.call("Target.getTargetInfo", {"targetId": info.get("targetId")})).get("targetInfo") or {}).get("url")
            except CdpError:
                return False
        if url not in self._failed:
            return False
        self._failed.discard(url)
        return True

    def _close_target(self, target: str, *, attached: bool) -> None:
        """우리가 닫는 대상. 아직 붙지 않았으면 뒤늦은 붙음이 새 칸이 되지 않게 적어 둔다 — 이미 붙은 대상은 다시 붙지 않는다."""
        cdp = self._cdp()
        if cdp is None:
            return
        if not attached:
            self._discard.add(target)
        cdp.post("Target.closeTarget", {"targetId": target})

    async def _attached(self, params: dict, parent: Optional[str]) -> None:
        session = params.get("sessionId")
        info = params.get("targetInfo") or {}
        kind, target = info.get("type"), info.get("targetId")
        waiting = params.get("waitingForDebugger") is True
        cdp = self._cdp()
        if cdp is None or not isinstance(session, str):
            return
        if kind == "iframe" or (kind == "page" and parent is not None):
            # 다른 출처의 하위 프레임과 페이지가 미리 그리는 대상(prerender)은 칸에 딸린 대상이다 — 칸과 같은 문서 검사를 건다
            tab = self._by_session.get(parent or "")
            if tab is not None:
                self._by_session[session] = tab
            await self._wake(cdp, session, waiting, self._guard_commands())
        elif kind == "page" and parent is None:
            if target in self._floor or target in self._discard:
                self._discard.discard(target)
                await self._wake(cdp, session, waiting, [])
                return
            if await self._left_over(cdp, info):
                self._close_target(target, attached=True)
                return
            tab = self._by_target.get(target)
            if tab is not None:
                await self._bring_up(tab, session, waiting)
            elif self._creating > 0 and not info.get("openerId"):
                self._parked[target] = (info, session, waiting)
            else:
                await self._adopt(info, session, waiting)
        else:
            # 일꾼 · 그 밖의 대상은 쥘 일이 없다 — 깨워 보내고 놓는다
            await self._wake(cdp, session, waiting, [])
            cdp.post("Target.detachFromTarget", {"sessionId": session})

    async def _wake(self, cdp: chromium.Cdp, session: str, waiting: bool, commands: list[tuple[str, Optional[dict]]]) -> None:
        """준비 명령을 **보내고** 깨운 뒤에 답을 모은다(`Cdp.request`). 문서 검사(`Fetch.enable`)가 깨우기보다 먼저 파이프에 든다."""
        replies = [cdp.request(method, params, session) for method, params in commands]
        if waiting:
            cdp.post("Runtime.runIfWaitingForDebugger", session=session)
        if replies:
            await asyncio.wait_for(asyncio.gather(*replies), chromium.CALL_TIMEOUT_S)

    @staticmethod
    def _guard_commands() -> list[tuple[str, Optional[dict]]]:
        return [("Fetch.enable", {"patterns": [{"resourceType": "Document", "requestStage": "Request"}]}),
                ("Target.setAutoAttach", {"autoAttach": True, "waitForDebuggerOnStart": True, "flatten": True})]

    async def _bring_up(self, tab: Tab, session: str, waiting: bool) -> bool:
        cdp = self._cdp()
        if cdp is None:
            return False
        tab.session = session
        self._by_session[session] = tab
        width, height, scale = tab.metrics or DEFAULT_VIEW
        agent = {**self._agent_override, **({"acceptLanguage": self._languages} if self._languages else {})}
        commands: list[tuple[str, Optional[dict]]] = [
            *self._guard_commands(), ("Page.enable", None), ("Inspector.enable", None),
            ("Page.setInterceptFileChooserDialog", {"enabled": True}), ("Emulation.setFocusEmulationEnabled", {"enabled": True}),
            ("Emulation.setUserAgentOverride", agent),
            ("Emulation.setDeviceMetricsOverride", {"width": width, "height": height, "deviceScaleFactor": scale, "mobile": False})]
        failed: Optional[BaseException] = None
        try:
            await self._wake(cdp, session, waiting, commands)
        except (CdpError, asyncio.TimeoutError) as exc:
            failed = exc
        waiter = self._awaiting.pop(tab.target or "", None)
        if waiter is not None and not waiter.done():
            if failed is not None:
                waiter.set_exception(failed)
            else:
                waiter.set_result(True)
        # 화면의 자리(`views`)는 엔진이 뜨는 동안에도 온다 — 세션이 생긴 지금 그 칸의 스트림을 건다
        tab.casting = False
        self._sync_casting(tab)
        return failed is None

    async def _adopt(self, info: dict, session: str, waiting: bool) -> None:
        """페이지가 연 새 창 · 새 칸 — 연 칸 곁의 웹 칸이 된다. 첫 이동은 깨우기 전에 건 검사를 지난다."""
        cdp = self._cdp()
        opener = self._by_target.get(info.get("openerId") or "")
        owner = opener.owner if opener else None
        url = info.get("url") or ""
        # 연결의 칸 상한은 도구로 연 칸만이 아니다 — 페이지가 연 새 창도 그 연결의 칸이다
        if cdp is not None and (len(self._tabs) >= MAX_TABS or (owner is not None and len(self.tabs_of(owner)) >= MAX_PER_CONNECTION)):
            cdp.post("Target.closeTarget", {"targetId": info.get("targetId")})
            if opener is not None:
                opener.notice = {"kind": "popup", "url": url}
                self._push()
            return
        tab = Tab(id=token("bt"), state="live", loading=True, opener=opener.id if opener else None, owner=owner)
        if _WEB.match(url):
            tab.url = url
        tab.target = info.get("targetId")
        self._by_target[tab.target] = tab
        at = self._tabs.index(opener) + 1 if opener in self._tabs else len(self._tabs)
        self._tabs.insert(at, tab)
        if not await self._bring_up(tab, session, waiting):
            self._remove(tab)                               # 붙는 사이 대상이 사라졌다(페이지가 곧바로 닫혔다) — 빈 칸을 남기지 않는다
            return
        self._push()
        if opener is not None and opener.owner is None:
            for viewer in self._viewers:
                viewer.say({"event": "reveal", "id": tab.id})

    # ---- 사건

    def _on_event(self, method: str, params: dict, session: Optional[str]) -> None:
        handler = _ROUTES.get(method)
        if handler is not None:
            handler(self, params, session)

    def _ev_attached(self, params: dict, session: Optional[str]) -> None:
        self._spawn(self._attached(params, session))

    def _ev_detached(self, params: dict, _session: Optional[str]) -> None:
        self._by_session.pop(params.get("sessionId") or "", None)

    def _ev_info(self, params: dict, _session: Optional[str]) -> None:
        info = params.get("targetInfo") or {}
        tab = self._by_target.get(info.get("targetId") or "")
        if tab is not None:
            self._apply_title(tab, info)

    def _apply_title(self, tab: Tab, info: dict) -> None:
        # 제목 없는 문서의 제목 자리에 Chromium 은 스킴을 뗀 주소를 넣는다 — 페이지가 단 제목이 아니므로 비운다(화면이 호스트를 보인다)
        title = info.get("title")
        url = str(info.get("url") or "")
        fresh = policy.cap_title(title) if isinstance(title, str) else ""
        if fresh.rstrip("/") in (url.rstrip("/"), _WEB_PREFIX.sub("", url).rstrip("/")):
            fresh = ""
        if fresh != tab.title:
            tab.title = fresh
            self._push()

    async def _refresh_title(self, tab: Tab) -> None:
        """`targetInfoChanged` 는 주소가 바뀔 때의 임시 제목만 알리고 페이지가 단 제목은 알리지 않는다(2026-11-03 실측) — 브라우저가 쥔 지금 값을 읽는다."""
        cdp, target = self._cdp(), tab.target
        if cdp is None or target is None:
            return
        try:
            result = await cdp.call("Target.getTargetInfo", {"targetId": target})
        except CdpError:
            return
        if tab.target == target:                        # 기다리는 사이 대상이 바뀌었으면 옛 문서의 제목이다
            self._apply_title(tab, result.get("targetInfo") or {})

    def _ev_destroyed(self, params: dict, _session: Optional[str]) -> None:
        tab = self._by_target.pop(params.get("targetId") or "", None)
        if tab is not None and tab in self._tabs:
            self._remove(tab)

    def _ev_crashed(self, params: dict, session: Optional[str]) -> None:
        tab = self._by_session.get(session or "") or self._by_target.get(params.get("targetId") or "")
        if tab is None:
            return
        tab.state = "crashed"
        tab.loading = False
        tab.casting = False
        self._drop_dialogs(tab)
        self._push()

    def _ev_navigated(self, params: dict, session: Optional[str]) -> None:
        tab = self._by_session.get(session or "")
        frame = params.get("frame") or {}
        if tab is None or frame.get("parentId") or session != tab.session:
            return
        self._drop_dialogs(tab)
        url = frame.get("url") or ""
        failed = frame.get("unreachableUrl")
        if failed:
            tab.url = failed
            tab.state = "failed"
            tab.error = tab.error or {"code": "net", "name": ""}
        elif _WEB.match(url):
            if url != tab.url:
                tab.title = ""
            tab.url = tab.committed = url
            tab.state = "live"
            tab.error = tab.notice = tab.blocked = None
        tab.refs = {}
        self._spawn(self._history_settles(tab))
        self._push()

    async def _history_settles(self, tab: Tab) -> None:
        """`frameNavigated` 는 렌더러가 알리고 기록은 브라우저 프로세스가 쥔다 — 곧바로 읽으면 절반쯤 옛 기록이 온다(2026-11-03 실측, 10번 중 5번). 조금 뒤에 다시 읽는다."""
        await self._refresh_history(tab)
        await asyncio.sleep(HISTORY_SETTLE_S)
        await self._refresh_history(tab)

    def _ev_same_document(self, params: dict, session: Optional[str]) -> None:
        tab = self._by_session.get(session or "")
        if tab is None or session != tab.session or params.get("frameId") != tab.target:
            return
        url = params.get("url")
        if isinstance(url, str) and _WEB.match(url):
            tab.url = tab.committed = url
            self._spawn(self._history_settles(tab))
            self._push()

    def _ev_loading(self, params: dict, session: Optional[str]) -> None:
        tab = self._by_session.get(session or "")
        if tab is not None and session == tab.session and params.get("frameId") == tab.target and not tab.loading:
            tab.loading = True
            self._push()

    def _ev_loaded(self, params: dict, session: Optional[str]) -> None:
        tab = self._by_session.get(session or "")
        if tab is None or session != tab.session or params.get("frameId") != tab.target:
            return
        tab.loading = False
        # 문서를 바꾸지 않고 끝난 이동(내려받기 · 204 · 멈춤)은 칸의 주소를 지금 문서의 것으로 되돌린다 — 친 주소가 남으면 새로고침이 그 주소를 다시 한다
        if tab.state == "live" and tab.committed and tab.committed != tab.url:
            tab.url = tab.committed
        self._spawn(self._refresh_title(tab))
        self._spawn(self._history_settles(tab))
        self._push()

    def _ev_dialog(self, params: dict, session: Optional[str]) -> None:
        tab = self._by_session.get(session or "")
        if tab is None:
            return
        kind = params.get("type")
        leaving = kind == "beforeunload"
        message = "Changes you made may not be saved. Leave this page?" if leaving else str(params.get("message") or "")[:MAX_MESSAGE]
        entry = {"id": token("bg"), "tab": tab.id, "session": session, "host": policy.host_of(params.get("url")),
                 "page": policy.host_of(tab.url), "type": "confirm" if leaving else kind, "message": message,
                 "defaultText": str(params.get("defaultPrompt") or "")[:MAX_MESSAGE] if kind == "prompt" else "", "blockable": False}
        self._dialogs.append(entry)
        self._push()

    def _ev_dialog_closed(self, _params: dict, session: Optional[str]) -> None:
        before = len(self._dialogs)
        self._dialogs = [row for row in self._dialogs if row["session"] != session]
        if len(self._dialogs) != before:
            self._push()

    def _ev_download(self, _params: dict, session: Optional[str]) -> None:
        tab = self._by_session.get(session or "")
        if tab is not None:
            tab.notice = {"kind": "engine-download"}
            self._push()

    def _ev_chooser(self, _params: dict, session: Optional[str]) -> None:
        tab = self._by_session.get(session or "")
        if tab is not None:
            tab.notice = {"kind": "engine-upload"}
            self._push()

    def _ev_paused(self, params: dict, session: Optional[str]) -> None:
        """문서 요청의 검사 — 한 곳이다. 칸을 모르면 막는다."""
        cdp = self._cdp()
        request = params.get("requestId")
        if cdp is None or not isinstance(request, str):
            return
        url = (params.get("request") or {}).get("url") or ""
        tab = self._by_session.get(session or "")
        main = tab is not None and session == tab.session and params.get("frameId") == tab.target
        verdict = self.verdict(url, main=main)
        if tab is None:
            cdp.post("Fetch.failRequest", {"requestId": request, "errorReason": "BlockedByClient"}, session)
        elif verdict == "allow":
            cdp.post("Fetch.continueRequest", {"requestId": request}, session)
        else:
            cdp.post("Fetch.fulfillRequest", {"requestId": request, "responseCode": 204}, session)
            _log.info("web tab %s blocked a document (%s)", tab.id, verdict)
            if main:
                self._refused(tab, url, verdict)

    def _refused(self, tab: Tab, url: str, verdict: str) -> None:
        opener = self.find(tab.opener)
        if not tab.committed and opener is not None:
            # 새 창이 처음부터 막힌 주소로 갔다 — 빈 칸을 남기지 않고 연 칸에 알린다
            opener.notice = {"kind": "external"} if verdict == "external" else {"kind": "blocked", "reason": verdict}
            self._spawn(self.close_tab(tab.id))
        elif verdict == "external":
            tab.notice = {"kind": "external"}
        elif tab.committed:
            tab.notice = {"kind": "blocked", "reason": verdict}
        else:
            tab.url = url
            tab.state = "blocked"
            tab.blocked = verdict
        tab.loading = False
        self._push()

    def _ev_frame(self, params: dict, session: Optional[str]) -> None:
        tab = self._by_session.get(session or "")
        ack = params.get("sessionId")
        data = params.get("data")
        cdp = self._cdp()
        if cdp is None or not isinstance(ack, int) or not isinstance(data, str):
            return
        watchers = [viewer for viewer in self._viewers if tab is not None and tab.id in viewer.views]
        if not watchers:
            cdp.post("Page.screencastFrameAck", {"sessionId": ack}, session)
            return
        packet = stream.frame_packet(tab.id, ack, params.get("metadata") or {}, base64.b64decode(data))
        for viewer in watchers:
            viewer.offer(tab.id, packet)
        # 페이지가 스크립트로 바꾼 제목에는 사건이 없다 — 화면이 움직이는 칸만 드문드문 읽는다
        now = time.monotonic()
        if now - tab.title_read >= TITLE_READ_S:
            tab.title_read = now
            self._spawn(self._refresh_title(tab))

    async def _refresh_history(self, tab: Tab) -> None:
        cdp, session = self._cdp(), tab.session
        if cdp is None or session is None:
            return
        try:
            result = await cdp.call("Page.getNavigationHistory", session=session)
        except CdpError:
            return
        if tab.session != session:                      # 기다리는 사이 대상이 바뀌었으면 옛 문서의 기록이다 — 새 대상의 값을 덮지 않는다
            return
        tab.entries = result.get("entries") or []
        tab.index = result.get("currentIndex") or 0
        back = self._step(tab, -1)
        forward = self._step(tab, 1)
        if (back is not None) != tab.can_back or (forward is not None) != tab.can_forward:
            tab.can_back, tab.can_forward = back is not None, forward is not None
            self._push()

    @staticmethod
    def _step(tab: Tab, delta: int) -> Optional[dict]:
        """기록의 다음 웹 칸 — 처음의 about:blank 는 칸이 아니다."""
        rows = tab.entries[:tab.index][::-1] if delta < 0 else tab.entries[tab.index + 1:]
        return next((row for row in rows if _WEB.match(str(row.get("url") or row.get("userTypedURL") or ""))), None)

    # ---- 칸 명령

    def add_tab(self, *, owner: Optional[str] = None) -> Tab:
        if len(self._tabs) >= MAX_TABS:
            raise ValueError("too many web tabs")
        tab = Tab(id=token("bt"), owner=owner)
        self._tabs.append(tab)
        self._push()
        return tab

    async def navigate(self, tab: Tab, url: str) -> dict:
        self.touch()
        verdict = self.verdict(url)
        if verdict == "app":
            return {"error": "app"}
        if verdict != "allow":
            return {"error": "scheme"}
        if tab.state == "crashed":
            self._drop_target(tab)                      # 무너진 대상은 이동을 받지 못한다 — 새 대상에 싣는다
        tab.url = url
        tab.state = "live"
        tab.loading = True
        tab.error = tab.notice = tab.blocked = None
        tab.asked += 1
        asked = tab.asked
        self._push()
        try:
            await self._ensure_target(tab)
        except EngineUnavailable as exc:
            return self._no_engine(tab, exc.code) if tab in self._tabs else {"error": "tab"}
        except (CdpError, asyncio.TimeoutError):
            return self._no_engine(tab, "start") if tab in self._tabs else {"error": "tab"}
        if tab not in self._tabs:
            return {"error": "tab"}
        # 기다리는 사이 더 새 주소를 쳤으면 그 호출이 이동한다
        if asked == tab.asked:
            self._spawn(self._go(tab, url))
        return {"ok": True}

    def _drop_target(self, tab: Tab) -> None:
        if tab.target:
            self._by_target.pop(tab.target, None)
            self._close_target(tab.target, attached=tab.session is not None)
        for session in [key for key, value in self._by_session.items() if value is tab]:
            del self._by_session[session]
        self._forget_page(tab)

    def _no_engine(self, tab: Tab, code: str) -> dict:
        tab.state = "outside"
        tab.loading = False
        tab.notice = {"kind": "engine", "code": code}
        self._push()
        return {"error": "engine", "code": code}

    async def _go(self, tab: Tab, url: str) -> None:
        cdp, session = self._cdp(), tab.session
        if cdp is None or session is None:
            return
        try:
            result = await cdp.call("Page.navigate", {"url": url}, session, timeout=NAVIGATE_TIMEOUT_S)
        except CdpError:
            result = {"errorText": "net::ERR_TIMED_OUT"}
        problem = result.get("errorText")
        if problem and problem != "net::ERR_ABORTED" and tab.url == url and tab.session == session:
            tab.state = "failed"
            tab.loading = False
            tab.error = {"code": str(problem)[:64], "name": str(problem)[:64]}
            self._push()

    async def back(self, tab: Tab) -> dict:
        return await self._walk(tab, -1)

    async def forward(self, tab: Tab) -> dict:
        return await self._walk(tab, 1)

    async def _walk(self, tab: Tab, delta: int) -> dict:
        self.touch()
        cdp = self._cdp()
        await self._refresh_history(tab)
        entry = self._step(tab, delta)
        if cdp is None or tab.session is None or entry is None:
            return {"ok": True}
        cdp.post("Page.navigateToHistoryEntry", {"entryId": entry["id"]}, tab.session)
        return {"ok": True}

    async def reload(self, tab: Tab) -> dict:
        self.touch()
        if tab.state in ("crashed", "restored", "failed", "outside") and tab.url:
            return await self.navigate(tab, tab.url)
        cdp = self._cdp()
        if cdp is not None and tab.session is not None:
            cdp.post("Page.reload", {}, tab.session)
        return {"ok": True}

    async def stop_loading(self, tab: Tab) -> dict:
        cdp = self._cdp()
        if cdp is not None and tab.session is not None:
            cdp.post("Page.stopLoading", session=tab.session)
        tab.loading = False
        self._push()
        return {"ok": True}

    def move(self, tab: Tab, index: Any) -> dict:
        if isinstance(index, bool) or not isinstance(index, int):
            return {"error": "tab"}
        self._tabs.remove(tab)
        self._tabs.insert(max(0, min(index, len(self._tabs))), tab)
        self._push()
        return {"ok": True}

    def _remove(self, tab: Tab) -> None:
        if tab in self._tabs:
            self._tabs.remove(tab)
        self._drop_dialogs(tab)
        for session in [key for key, value in self._by_session.items() if value is tab]:
            del self._by_session[session]
        if tab.target:
            self._by_target.pop(tab.target, None)
            waiter = self._awaiting.pop(tab.target, None)
            if waiter is not None and not waiter.done():
                waiter.set_exception(CdpError("The web tab closed"))
        tab.target = tab.session = None
        for viewer in self._viewers:
            viewer.views.pop(tab.id, None)
        self._push()

    async def close_tab(self, tab_id: str) -> dict:
        tab = self.find(tab_id)
        if tab is None:
            return {"error": "tab"}
        target, attached = tab.target, tab.session is not None
        self._remove(tab)
        if target:
            self._close_target(target, attached=attached)
        return {"ok": True}

    def _drop_dialogs(self, tab: Tab) -> None:
        self._dialogs = [row for row in self._dialogs if row["tab"] != tab.id]

    def answer_dialog(self, dialog_id: Any, answer: Any) -> dict:
        entry = next((row for row in self._dialogs if row["id"] == dialog_id), None) if isinstance(dialog_id, str) else None
        cdp = self._cdp()
        if entry is None or cdp is None:
            return {"error": "dialog"}
        answer = answer if isinstance(answer, dict) else {}
        accepted = entry["type"] == "alert" or answer.get("ok") is True
        text = answer.get("text")
        params: dict[str, Any] = {"accept": accepted}
        if entry["type"] == "prompt" and accepted and isinstance(text, str):
            params["promptText"] = text[:MAX_MESSAGE]
        cdp.post("Page.handleJavaScriptDialog", params, entry["session"])
        self._dialogs.remove(entry)
        self._push()
        return {"ok": True}

    # ---- 뷰어

    def join(self, viewer: stream.Viewer) -> None:
        self._viewers.append(viewer)
        self.touch()

    def leave(self, viewer: stream.Viewer) -> None:
        if viewer in self._viewers:
            self._viewers.remove(viewer)
        viewer.views = {}
        self.touch()
        for tab in self._tabs:
            self._sync_casting(tab)

    def _wanted(self, tab: Tab) -> bool:
        return any(tab.id in viewer.views for viewer in self._viewers)

    def _sync_casting(self, tab: Tab) -> None:
        cdp = self._cdp()
        if cdp is None or tab.session is None:
            return
        wanted = self._wanted(tab)
        if wanted and not tab.casting:
            tab.casting = True
            cdp.post("Page.startScreencast", {"format": "jpeg", "quality": JPEG_QUALITY, "everyNthFrame": 1}, tab.session)
        elif not wanted and tab.casting:
            tab.casting = False
            cdp.post("Page.stopScreencast", session=tab.session)

    async def set_views(self, viewer: stream.Viewer, rows: Any) -> dict:
        self.touch()
        known = {key: value for key, value in stream.view_rows(rows).items() if self.find(key) is not None}
        fresh = [key for key in known if key not in viewer.views]
        viewer.views = known
        cdp = self._cdp()
        for tab in list(self._tabs):
            view = known.get(tab.id)
            if view is not None and tab.state == "restored" and tab.url:
                self._spawn(self.navigate(tab, tab.url))
                tab.metrics = view
                continue
            if view is not None and view != tab.metrics:
                tab.metrics = view
                if cdp is not None and tab.session is not None:
                    width, height, scale = view
                    cdp.post("Emulation.setDeviceMetricsOverride", {"width": width, "height": height, "deviceScaleFactor": scale, "mobile": False}, tab.session)
            # 새로 보이게 된 뷰어는 도는 스트림의 다음 변화를 기다리지 않는다 — 다시 시작하면 첫 프레임이 곧 온다
            if tab.id in fresh and tab.casting and cdp is not None and tab.session is not None:
                cdp.post("Page.stopScreencast", session=tab.session)
                tab.casting = False
            self._sync_casting(tab)
        return {"ok": True}

    def repaint(self, tab: Tab) -> None:
        """그리는 쪽이 첫 프레임을 받지 못했다 — 움직이지 않는 페이지는 다음 프레임이 없으니 스트림을 다시 건다(시작하면 한 장이 온다)."""
        cdp = self._cdp()
        if cdp is not None and tab.session is not None and tab.casting:
            cdp.post("Page.stopScreencast", session=tab.session)
            tab.casting = False
            self._sync_casting(tab)

    def ack(self, tab: Tab, ack: Any) -> None:
        cdp = self._cdp()
        if cdp is not None and tab.session is not None and isinstance(ack, int) and not isinstance(ack, bool):
            cdp.post("Page.screencastFrameAck", {"sessionId": ack}, tab.session)

    def send_input(self, tab: Tab, event: Any, ask: bool = False) -> Optional[asyncio.Future]:
        """`ask` 면 Chrome 의 답을 돌려준다 - 페이지가 그 입력을 다 겪은 뒤에 온다. 화면의 입력은 답을 기다리지 않는다(`Cdp.post`)."""
        cdp = self._cdp()
        command = stream.input_command(event)
        if cdp is not None and tab.session is not None and command is not None:
            self.touch()
            return (cdp.request if ask else cdp.post)(command[0], command[1], tab.session)
        return None

    async def selection(self, tab: Tab) -> str:
        """사람이 그 칸에서 고른 복사 — 헤드리스의 클립보드는 사람의 것이 아니라 고른 글을 읽어 화면이 쓴다."""
        cdp = self._cdp()
        if cdp is None or tab.session is None:
            return ""
        try:
            result = await cdp.call("Runtime.evaluate", {"expression": "String(getSelection())", "returnByValue": True}, tab.session, timeout=3.0)
        except CdpError:
            return ""
        value = (result.get("result") or {}).get("value")
        return value[:1_000_000] if isinstance(value, str) else ""

    async def clear_data(self) -> dict:
        """사람이 고른 지우기 — 칸을 모두 닫고 엔진을 내린 뒤 프로필 폴더를 지운다. Nabla 의 데이터와 사람의 평소 브라우저는 건드리지 않는다.
        시작과 같은 잠금 안에서 내리고 지운다 — 뜨는 중인 브라우저는 다 뜬 뒤에 내려가고, 지우는 동안 새 브라우저가 같은 폴더를 열지 못한다."""
        for tab in list(self._tabs):
            await self.close_tab(tab.id)
        async with self._start_lock:
            await self._stop_process()
            return await asyncio.to_thread(_remove_profile, profile_dir(self._root))

    async def settled(self, tab: Tab, timeout: float) -> None:
        """에이전트가 다음 일을 고르기 전에 — 칸이 불러오기를 마칠 때까지 잠깐 기다린다. 대화상자가 뜨면 답할 때까지 아무것도 더 실리지 않는다."""
        end = time.monotonic() + timeout
        await asyncio.sleep(SETTLE_POLL_S)
        while tab.loading and not self.dialogs_of(tab) and time.monotonic() < end and tab in self._tabs:
            await asyncio.sleep(SETTLE_POLL_S)

    def session_call(self, tab: Tab) -> tuple[chromium.Cdp, str]:
        cdp = self._cdp()
        if cdp is None or tab.session is None:
            raise CdpError("This web tab has no page")
        return cdp, tab.session

    def dialogs_of(self, tab: Tab) -> list[dict]:
        return [row for row in self._dialogs if row["tab"] == tab.id]


_ROUTES: dict[str, Callable[[WebEngine, dict, Optional[str]], None]] = {
    "Target.attachedToTarget": WebEngine._ev_attached,
    "Target.detachedFromTarget": WebEngine._ev_detached,
    "Target.targetInfoChanged": WebEngine._ev_info,
    "Target.targetDestroyed": WebEngine._ev_destroyed,
    "Target.targetCrashed": WebEngine._ev_crashed,
    "Inspector.targetCrashed": WebEngine._ev_crashed,
    "Page.frameNavigated": WebEngine._ev_navigated,
    "Page.navigatedWithinDocument": WebEngine._ev_same_document,
    "Page.frameStartedLoading": WebEngine._ev_loading,
    "Page.frameStoppedLoading": WebEngine._ev_loaded,
    "Page.javascriptDialogOpening": WebEngine._ev_dialog,
    "Page.javascriptDialogClosed": WebEngine._ev_dialog_closed,
    "Page.downloadWillBegin": WebEngine._ev_download,
    "Page.fileChooserOpened": WebEngine._ev_chooser,
    "Page.screencastFrame": WebEngine._ev_frame,
    "Fetch.requestPaused": WebEngine._ev_paused,
}
