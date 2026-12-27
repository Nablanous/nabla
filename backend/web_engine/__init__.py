"""브라우저로 연 Nabla 의 웹 칸 엔진(D554).

브라우저 탭 안의 앱은 다른 브라우저 창을 품을 수 없다. 그래서 이 PC 의 Chrome · Edge 를 헤드리스로 띄워 진짜 페이지를 싣고, CDP 의 화면 스트림(`Page.startScreencast`)을 WS 로
화면에 보내고, 화면의 입력을 `Input.*` 로 돌려준다. iframe 이 아니므로 틀에 넣기를 거절하는 사이트도 그대로 돈다. 에이전트(MCP `browser_*`)는 같은 CDP 세션으로 같은 칸을 몬다 —
사람은 에이전트가 하는 일을 칸에서 본다. 데스크톱 앱의 칸은 셸의 `WebContentsView` 이고 이 패키지를 쓰지 않는다.
"""
from __future__ import annotations

from pathlib import Path
from typing import Optional

from backend.web_engine.engine import WebEngine

_engine: Optional[WebEngine] = None


def get_engine() -> WebEngine:
    """프로세스에 하나 — 첫 호출은 객체만 만든다. 브라우저는 첫 주소를 실을 때 뜬다."""
    global _engine
    if _engine is None:
        from backend import api_auth

        _engine = WebEngine(Path(api_auth.root()))
    return _engine


async def shutdown_engine() -> None:
    global _engine
    engine, _engine = _engine, None
    if engine is not None:
        await engine.shutdown()
