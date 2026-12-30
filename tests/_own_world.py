"""본인의 두 컴퓨터(D883)의 시험 토대 - 진짜 릴레이(루프백 포트, 가짜 로그인), 진짜 터널, 진짜 두 앱. 채팅 엔진만 흉내다.

`two(...)` 는 같은 계정의 두 앱을 띄우고 승인까지 진짜 길로 마친다: 보는 쪽(`here`)이 연결을 청하고, 부탁받는 쪽(`there`) 앞의 사람이 승인한다. 바깥 네트워크 · 진짜 계정 · 진짜
CLI 는 쓰지 않는다.
"""
from __future__ import annotations

import contextlib
import os
from dataclasses import dataclass
from typing import Any

import httpx

from _guest_world import SOLO, Person, Relay
from backend.connect_client import ConnectManager, LocalEngineBridge, VerifiedEngineTarget
from backend.main import create_app
from backend.own_computers import Door

#: 본인의 다른 컴퓨터가 부탁할 때만 열리는 길의 앞머리(D883 로그인 · D886 대화의 카드). `DEVICE_ROUTES` 의 나머지는 이 PC 의 화면도 쓰는 조직의 길이다(D885)
ONLY_ASKED = ("/api/agent-hub", "/api/provider-", "/api/new-agents", "/api/chat-cards")
SAME_ORIGIN = {"Origin": "http://localhost:5173", "Sec-Fetch-Site": "same-origin", "Sec-Fetch-Mode": "cors", "Sec-Fetch-Dest": "empty"}


def token() -> str:
    """시험의 기계 토큰(`conftest.py` 가 환경에 둔다)."""
    return os.environ["NABLA_API_TOKEN"]


def make_app(root: Any, monkeypatch: Any) -> Any:
    """데이터 뿌리 하나를 쓰는 앱. 설정은 하나도 고치지 않은 설치다."""
    root.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("NABLA_ROOT", str(root))
    for name in SOLO:
        if name != "switch":
            monkeypatch.delenv(name, raising=False)
    monkeypatch.delenv("NABLA_ACCOUNT_LOGIN", raising=False)
    return create_app()


def _manager(path: Any, name: str, monkeypatch: Any) -> ConnectManager:
    """그 앱의 Connect. 채팅 엔진은 승인된 기기에 넘길 자격만 지어내는 흉내이고 아무 요청도 받지 않는다."""

    async def info() -> dict[str, Any]:
        return {"environmentId": f"env-{name}", "connectProtocolVersion": 1, "label": name, "directEndpoints": [], "linkedEnvironmentsEnabled": True, "directMode": "off"}

    async def mint(label: str, role: str, ttl: int, **_: Any) -> dict[str, Any]:
        return {"credential": "synthetic-" + "c" * 24, "environmentId": f"env-{name}", "label": label, "expiresAt": "2099-01-01T00:00:00.000Z"}

    async def revoke(_client: str) -> bool:
        return True

    async def verified() -> VerifiedEngineTarget:
        return VerifiedEngineTarget("http://127.0.0.1:9", "x" * 40, None, None, f"env-{name}", None)

    found = ConnectManager(connect_dir=path, engine=LocalEngineBridge(
        engine_origin_provider=lambda: "http://127.0.0.1:9", tunnel_secret_provider=lambda: "x" * 40,
        connect_info_fn=info, mint_credential_fn=mint, revoke_client_fn=revoke))
    monkeypatch.setattr(found.host_runner, "_ensure_engine_connect_verified", verified)
    return found


class Screen:
    """이 앱을 이 PC 에서 부르는 것 하나. `open` 은 브라우저 세션을 든 창이고, 그냥 지으면 준 머리만 든 프로세스다."""

    def __init__(self, app: Any, **headers: str) -> None:
        self.headers = headers
        self.http = httpx.AsyncClient(transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 50000)), base_url="http://localhost:8000")

    @classmethod
    async def open(cls, app: Any) -> "Screen":
        screen = cls(app)
        answer = await screen.http.post("/api/auth/login", json={"token": token()}, headers=SAME_ORIGIN)
        assert answer.status_code == 200, answer.text
        screen.headers = {**SAME_ORIGIN, "Cookie": "; ".join(f"{name}={value}" for name, value in answer.cookies.items())}
        screen.http.cookies.clear()
        return screen

    async def __call__(self, method: str, path: str, **kwargs: Any) -> tuple[int, Any]:
        answer = await self.http.request(method, path, headers={**self.headers, **kwargs.pop("headers", {})}, **kwargs)
        self.answer = answer
        return answer.status_code, answer.json() if answer.content else None


@dataclass
class Two:
    relay: Relay
    who: Person
    here: Any                                     # 사람이 보고 있는 컴퓨터의 앱
    there: Any                                    # 부탁받는 컴퓨터의 앱
    asking: ConnectManager
    asked: ConnectManager
    screen: Screen
    device: str                                   # 부탁받는 컴퓨터의 id

    @property
    def base(self) -> str:
        return f"/api/computers/{self.device}/api"

    @property
    def jkt(self) -> str:
        """보는 컴퓨터의 열쇠 지문 - 부탁받는 쪽의 승인이 여기에 걸려 있다."""
        return self.asking.store.get_or_create_dpop_key()[2]

    async def ask(self, method: str, path: str, **kwargs: Any) -> tuple[int, Any]:
        return await self.screen(method, self.base + path, **kwargs)


async def connect(asking: ConnectManager, asked: ConnectManager, *, role: str = "client") -> str:
    """보는 쪽이 청하고 부탁받는 쪽 앞의 사람이 승인한다. `client` 는 `Remote access`, `peer` 는 `Agent delegation` 카드다."""
    device = asked.store.get_or_create_device_key()[2]
    status, waiting = await asking.connect_device(device, requested_role=role, manual_connect=True)
    assert (status, waiting["status"]) == (202, "approval_required"), waiting
    asked.approve_request(asked.list_approvals()["approvals"][0]["approval_id"])
    status, done = await asking.connect_device(device, requested_role=role, manual_connect=True)
    assert (status, done["status"]) == (200, "connected"), done
    return device


@contextlib.asynccontextmanager
async def two(tmp_path, monkeypatch, *, door: bool = True, connected: bool = True):
    """`door=False` 면 부탁받는 쪽이 이 문을 모르는 옛 판이다."""
    monkeypatch.setenv("NABLA_CONNECT_KEYRING", "off")
    here = make_app(tmp_path / "here", monkeypatch)
    there = make_app(tmp_path / "there", monkeypatch)                            # NABLA_ROOT 는 부탁받는 쪽의 것으로 남는다
    who = Person("pat@example.test", "Pat Kim")
    asking, asked = (_manager(tmp_path / f"{name}-connect", name, monkeypatch) for name in ("here", "there"))
    here.state.connect_manager, there.state.connect_manager = asking, asked
    asked.host_runner.own = Door(there) if door else None
    with Relay(tmp_path) as relay:
        try:
            for manager, name in ((asking, "Laptop"), (asked, "Desk PC")):
                relay.sign_in(manager, who)
                manager.store.update_settings({"device_name": name})
            await asked.update_settings({"host_enabled": True})
            assert await asked.host_runner.wait_connected(timeout=8.0) is True
            device = await connect(asking, asked) if connected else asked.store.get_or_create_device_key()[2]
            yield Two(relay, who, here, there, asking, asked, await Screen.open(here), device)
        finally:
            await asking.stop()
            await asked.stop()
            asking.close()
            asked.close()


def files_under(*roots: Any) -> bytes:
    return b"".join(path.read_bytes() for root in roots for path in root.rglob("*") if path.is_file())

