"""앱보다 먼저 여는 문(D795) — 앱이 뜨는 동안 창이 읽을 첫 문서를 먼저 내준다.

`backend/serve.py` 는 포트를 묶고 약 1초 뒤에야 앱으로 답한다. 창이 화면 코드를 읽고 그리는 일은 그 1초와 겹칠 수 있는데, 문서 하나를 받지 못해 다 뜰 때까지 비어 있었다.
이 문은 그 사이에 두 가지에만 답한다.

- `GET /` — 화면 묶음의 `index.html`. 이름에 내용 해시가 붙은 나머지 파일은 브라우저가 이미 들고 있다(업데이트 뒤 첫 창처럼 없으면 전과 같이 앱을 기다린다).
- `GET /health?starting=1` — 이 서버가 이 포트를 쥐었다(`{"starting": true, "instance": …, "version": …}`). 셸은 자기가 준 인스턴스 표지가 돌아올 때만 창에 주소를 준다.

**그 밖의 연결은 읽지 않는다.** 첫 바이트를 엿보기만 하고(`MSG_PEEK`) 쥐고 있다가 앱이 뜨면 통째로 넘긴다. API · 로그인 · WebSocket 은 인증과 브라우저의 문이 모두 선
뒤에만 답을 받는다. 조금이라도 확실하지 않은 요청(다른 Host · 교차 출처 · 덜 온 머리 · 본문)도 여기서 거절하지 않고 넘긴다 — 거절은 앱의 문 한 곳에만 있다.

앱의 import 와 겹쳐 돌므로 표준 라이브러리만 쓴다.
"""
from __future__ import annotations

import json
import os
import selectors
import socket
import stat
import threading
import time
from email.utils import formatdate
from pathlib import Path
from typing import Optional

STARTING = "/health?starting=1"
_HEAD_LIMIT = 16 * 1024
_SEND_TIMEOUT = 2.0
#: 한꺼번에 쥐는 연결의 상한 - 넘으면 더 받지 않고 듣는 줄에 둔다(Windows 의 `select` 는 512개까지다)
_HOLD_LIMIT = 200
#: 앱의 문서는 어떤 틀에도 들지 않는다. 이 PC 의 다른 포트에서 연 페이지는 앱과 같은 사이트라 요청 검사(`http_guard`)와 SameSite 쿠키를 지나고, 그 틀 안의 앱은 스스로
#: 로그인한다 - 투명한 틀로 사람의 클릭을 승인 단추에 떨어뜨릴 수 있었다. 화면을 내는 다른 서버도 같은 값을 단다(`frontend/vite.config.js` · `frontend/lan/previewGuard.js`).
NO_FRAMES = {"content-security-policy": "frame-ancestors 'none'", "x-frame-options": "DENY"}


class FrontDoor:
    """`open` 부터 `close` 까지 듣는 소켓을 맡는다. `close` 는 답하지 않은 연결을 온 차례대로 돌려준다 — 받은 쪽이 앱에 잇는다."""

    def __init__(self, listener: socket.socket, dist: str | Path, instance: Optional[str], version: str) -> None:
        self._listener = listener
        self._index = Path(dist) / "index.html"
        self._mine = json.dumps({"starting": True, "instance": instance, "version": version}).encode()
        self._held: dict[socket.socket, None] = {}
        self._bell, self._ring = socket.socketpair()
        self._thread: Optional[threading.Thread] = None

    def open(self) -> None:
        self._listener.setblocking(False)
        self._thread = threading.Thread(target=self._run, name="nabla-front-door", daemon=True)
        self._thread.start()

    def close(self) -> list[socket.socket]:
        """문을 닫고 쥐고 있던 연결을 넘긴다. 두 번째부터는 빈 목록이다."""
        thread, self._thread = self._thread, None
        if thread is not None:
            self._ring.close()                    # 끊긴 종이 울려 스레드가 끝난다
            thread.join()
            self._bell.close()
        held, self._held = list(self._held), {}
        return held

    def shut(self) -> None:
        """기동이 멈췄다 — 넘길 앱이 없으니 쥔 연결을 끊는다."""
        for conn in self.close():
            conn.close()

    def _run(self) -> None:
        with selectors.DefaultSelector() as waiting:
            waiting.register(self._bell, selectors.EVENT_READ)
            waiting.register(self._listener, selectors.EVENT_READ)
            while True:
                for key, _ in waiting.select():
                    if key.fileobj is self._bell:
                        return
                    if key.fileobj is self._listener:
                        self._accept(waiting)
                    else:
                        waiting.unregister(key.fileobj)
                        self._look(key.fileobj)          # type: ignore[arg-type]

    def _accept(self, waiting: selectors.BaseSelector) -> None:
        try:
            conn, _ = self._listener.accept()
        except OSError:                                  # 그 사이 떠난 연결 하나 - 듣기는 이어진다
            return
        conn.setblocking(False)
        self._held[conn] = None
        waiting.register(conn, selectors.EVENT_READ)
        if len(self._held) >= _HOLD_LIMIT:
            waiting.unregister(self._listener)

    def _look(self, conn: socket.socket) -> None:
        """첫 요청을 엿본다. 이 문의 것이면 답하고 끊고, 아니면 그대로 쥐고 있는다."""
        try:
            head = conn.recv(_HEAD_LIMIT, socket.MSG_PEEK)
            answer = self._answer(head) if head else b""
            if answer is None:
                return
            if answer:
                conn.recv(len(head))                     # 읽지 않은 바이트를 두고 끊으면 답이 닿기 전에 연결이 리셋된다
                conn.settimeout(_SEND_TIMEOUT)
                conn.sendall(answer)
        except OSError:
            pass
        del self._held[conn]
        conn.close()

    def _answer(self, head: bytes) -> Optional[bytes]:
        """이 문이 줄 답. 앱의 몫이면 None."""
        text, end, rest = head.partition(b"\r\n\r\n")
        if not end or rest:
            return None
        first, *lines = text.decode("latin-1").split("\r\n")
        path = {"GET / HTTP/1.1": "/", f"GET {STARTING} HTTP/1.1": "/health"}.get(first)
        if path is None:
            return None
        headers: dict[str, str] = {}
        for line in lines:
            name, colon, value = line.partition(":")
            name = name.lower()
            if not colon or not name or name != name.strip() or name in headers:
                return None
            headers[name] = value.strip()
        if "content-length" in headers or "transfer-encoding" in headers:
            return None
        from backend import http_guard                   # 출처 env 가 선 뒤에 처음 부른다 - 목록은 import 때 한 번 지어진다

        refused = http_guard.verdict(method="GET", host=headers.get("host"), origin=headers.get("origin"), fetch_site=headers.get("sec-fetch-site"),
                                     allowed_origins=http_guard.ALLOWED_ORIGINS, path=path, fetch_mode=headers.get("sec-fetch-mode"),
                                     fetch_dest=headers.get("sec-fetch-dest"))
        if refused:
            return None
        return self._page() if path == "/" else _response(self._mine, "application/json", {"cache-control": "no-store"})

    def _page(self) -> Optional[bytes]:
        """앱이 내는 것과 같은 문서 · 같은 머리(`static_ui`). 보통 파일이 아니면 앱에 맡긴다."""
        try:
            info = os.lstat(self._index)
            if not stat.S_ISREG(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                return None
            body = self._index.read_bytes()
        except OSError:
            return None
        if len(body) != info.st_size:
            return None
        return _response(body, "text/html; charset=utf-8", {
            "accept-ranges": "none", "x-content-type-options": "nosniff", "last-modified": formatdate(info.st_mtime, usegmt=True),
            "etag": f'W/"{info.st_size:x}-{info.st_mtime_ns:x}"', "cache-control": "no-cache", "vary": "Accept-Encoding, Origin", **NO_FRAMES})


def _response(body: bytes, media: str, headers: dict[str, str]) -> bytes:
    lines = {"date": formatdate(time.time(), usegmt=True), "content-type": media, "content-length": str(len(body)), **headers, "connection": "close"}
    return ("HTTP/1.1 200 OK\r\n" + "".join(f"{name}: {value}\r\n" for name, value in lines.items()) + "\r\n").encode("latin-1") + body
