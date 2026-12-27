"""Apps 시험의 공용 환경(MK5) - 실제 MK1 · MK2 함수 + 봉인된 메모리 키링 + 가짜 로스터.

`tests/conftest.py` 의 `_hermetic_keyring` 가 키링을 막으므로(`fake_keyring`) 여기서는 로스터와 하네스 행렬만 세운다. MK1 의 시험이 하는 것과 같은
틀이다 - 에이전트 문서를 `monkeypatch` 로 갈아끼워 `roster` 가 이 PC 의 실제 에이전트를 읽지 않게 한다.

`watch_keyring` 은 "이 길은 키링을 부르지 않는다"(D661 1 - `surfaces` · 엔진이 쉬지 않고 묻는 목록)를 재는 자리다. 부르는 쪽이 예외를 삼켜도(`app_connections._has`
는 `except Exception` 으로 거짓을 돌려준다) 손이 닿은 이름이 남으므로 시험이 빨개진다.
"""
from __future__ import annotations

import sys
from types import SimpleNamespace
from typing import Any, Iterable

import backend
from backend import harness_capabilities as caps
from backend import roster


class KeyringWatch:
    """`backend.app_secrets` 자리에 서는 것 - 어떤 이름이든 손이 닿으면 `touched` 에 그 이름을 적고, 부르면 AssertionError 다. 값은 돌려주지 않는다."""

    def __init__(self) -> None:
        self.touched: list[str] = []

    def __getattr__(self, name: str) -> Any:
        if name.startswith("__"):                   # 파이썬 자신의 물음(`__spec__` · `__path__` …)은 키링에 닿는 것이 아니다
            raise AttributeError(name)
        self.touched.append(name)

        def refuse(*args: Any, **kwargs: Any) -> Any:
            raise AssertionError(f"the keyring was used ({name})")

        return refuse


def watch_keyring(monkeypatch) -> KeyringWatch:
    """`backend.app_secrets` 를 `KeyringWatch` 로 바꾼다 - `importlib.import_module` 로 찾는 길(`sys.modules`)과 `from backend import app_secrets` 로 찾는 길(꾸러미의
    속성)을 둘 다 막는다. 시험이 끝나면 `monkeypatch` 가 되돌린다."""
    watch = KeyringWatch()
    monkeypatch.setitem(sys.modules, "backend.app_secrets", watch)
    monkeypatch.setattr(backend, "app_secrets", watch, raising=False)
    return watch


def build(monkeypatch, root, agents: Iterable[str] = ("alpha", "beta"), *, command: str = "claude") -> SimpleNamespace:
    """데이터 뿌리를 `root` 로 돌리고 에이전트 문서를 세운다. 돌려주는 객체의 `docs` 를 고치면 그 에이전트의 문서가 바뀐다."""
    monkeypatch.setenv("NABLA_ROOT", str(root))
    docs = {name: {"id": name, "name": name, "runtime": "cli", "engine": {"model_id": "fake"}} for name in agents}
    monkeypatch.setattr(roster, "get_agent", docs.get)
    monkeypatch.setattr(roster, "list_agents", lambda: list(docs.values()))
    monkeypatch.setattr("backend.app_connections._model_row", lambda doc: {"command": command, "interface": "cli"})
    monkeypatch.setattr(roster, "harness_row", lambda *a: {"id": command})
    monkeypatch.setattr(caps, "judge", lambda *a: {"mcp": caps.Verdict(True)})
    return SimpleNamespace(root=root, docs=docs)
