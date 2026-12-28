"""본인의 다른 컴퓨터가 한 부탁을 이 앱 안에서 대신 돌린다(D883).

- **길.** 본인의 다른 컴퓨터 → Nabla Connect 릴레이 → 이 PC 의 터널(`connect_client.HostTunnelRunner`) → 여기. 승인(`Remote access`)은 터널 쪽이 부탁마다 다시 보고
  넘긴다. 이 모듈은 이 앱의 문(`ApiAuth`)을 처음부터 다시 지나게 할 뿐 권한을 주지 않는다.
- **자격은 새 이름이다.** 요청에는 쿠키도 토큰도 없고, 이 프로세스 안의 표시(`ingress.mark_device`)만 있다. `ApiAuth` 는 그것을 `kind: "device"` 로 읽는다. 기존 문
  (`require_session` · `require_human` · `login_denied` …)은 이 이름을 모르므로 하나도 저절로 열리지 않는다. 열리는 길은 `route_capabilities.DEVICE_ROUTES` 에 적힌 것뿐이고,
  그런 문을 가진 처리기는 `api_auth.own_device` 로 그 컴퓨터를 따로 받아야 한다. 아무것도 묻지 않는 처리기에는 그 표가 하나뿐인 문이다.
- **시작한 일은 끝까지 한다.** 부탁한 쪽이 떠나거나 끊겨도 쓰는 처리기를 중간에 끊지 않는다 - 이 앱의 화면이 부른 요청과 같다. 읽기는 함께 그친다 - 바뀔 때까지 기다리는
  읽기(방, D885)가 받을 이 없이 남아 자리(`AT_ONCE`)를 채우지 않는다.
"""
from __future__ import annotations

import asyncio
from typing import Any

from backend import connect_own, ingress, route_capabilities

AT_ONCE = 32


class _Asked:
    """이 앱을 부르되 승인된 그 컴퓨터가 부탁했다고 적는다."""

    def __init__(self, app: Any, device: ingress.Device):
        self.app = app
        self.device = device

    async def __call__(self, scope, receive, send) -> None:
        await self.app(ingress.mark_device(scope, self.device), receive, send)


class Door:
    """`connect_own.Handler` 의 구현."""

    def __init__(self, app: Any):
        self.app = app
        self._running: set[asyncio.Task[connect_own.Answer]] = set()

    def opens(self) -> list[str]:
        return route_capabilities.device_opens()

    async def call(self, device: ingress.Device, question: connect_own.Question, body: bytes) -> connect_own.Answer:
        if len(self._running) >= AT_ONCE:
            return connect_own.problem(429, "busy", "That computer is busy right now")
        task = asyncio.create_task(self._run(device, question, body))
        self._running.add(task)
        task.add_done_callback(self._running.discard)
        task.add_done_callback(lambda done: done.cancelled() or done.exception())
        return await (task if question.method == "GET" else asyncio.shield(task))

    async def _run(self, device: ingress.Device, question: connect_own.Question, body: bytes) -> connect_own.Answer:
        import httpx

        # 상대 주소도 리스너의 것으로 둔다 - 표시를 보지 않는 문에서도 이 PC 앞의 요청으로 읽히지 않는다
        transport = httpx.ASGITransport(app=_Asked(self.app, device), client=(ingress.LISTENER_SOURCE, 0), raise_app_exceptions=False)
        headers = {"accept": "application/json", "accept-encoding": "identity", **({"content-type": "application/json"} if body else {})}
        async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1", timeout=None) as client:
            found = await client.request(question.method, f"{question.path}?{question.query}" if question.query else question.path, content=body or None, headers=headers)
        return connect_own.Answer(found.status_code, found.content, dict(found.headers))
