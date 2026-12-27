"""공개판에서 빠지는 꾸러미를 처음 쓸 때 import 한다 — 그 꾸러미가 없는 설치에서도 부르는 코어 모듈이 import 되고 앱이 선다.

MCP 처리 코드(`backend/mcp/**`)는 공개판에 싣지 않는다(owner 2026-11-14 19:02 결정). 코어 모듈이 모듈 맨 위에서 `backend.mcp` 를 부르면 그 꾸러미가
없는 트리에서 앱이 기동부터 넘어지므로, 그 자리는 `lazy("backend.mcp.groups")` 처럼 이름만 쥐고 속성을 처음 읽을 때 import 한다. MCP 를 쓰는 길은
그때 `ModuleNotFoundError` 로 끝나고(그 기능이 없는 설치다), 쓰지 않는 길은 영향이 없다. 실행마다 지나는 길(Claude 어댑터의 MCP 설정 쓰기 등)은
`present(...)` 로 먼저 물어 MCP 없이 돈다.

바꿔 끼우기(monkeypatch)는 진짜 모듈에 닿는다 — 속성 쓰기 · 지우기도 그 모듈로 넘긴다. 표준 라이브러리만 쓴다.
"""
from __future__ import annotations

import importlib
import importlib.util
from types import ModuleType


class Lazy:
    """모듈 이름 하나 — 속성을 처음 읽을 때 그 모듈을 import 해 그대로 넘긴다."""
    __slots__ = ("_name", "_module")

    def __init__(self, name: str):
        object.__setattr__(self, "_name", name)
        object.__setattr__(self, "_module", None)

    def _load(self) -> ModuleType:
        module = object.__getattribute__(self, "_module")
        if module is None:
            module = importlib.import_module(object.__getattribute__(self, "_name"))
            object.__setattr__(self, "_module", module)
        return module

    def __getattr__(self, attr: str):
        return getattr(self._load(), attr)

    def __setattr__(self, attr: str, value) -> None:
        setattr(self._load(), attr, value)

    def __delattr__(self, attr: str) -> None:
        delattr(self._load(), attr)

    def __repr__(self) -> str:
        return f"<lazy module {object.__getattribute__(self, '_name')}>"


def lazy(name: str) -> Lazy:
    return Lazy(name)


def present(name: str) -> bool:
    """그 모듈이 이 설치에 있는가 — import 하지 않고 찾기만 한다. 부모 꾸러미가 없어도 거짓이다."""
    try:
        return importlib.util.find_spec(name) is not None
    except (ModuleNotFoundError, ValueError):
        return False
