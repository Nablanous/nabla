"""`POST /api/registry/harness/verify` — 저장된 dsh 패치를 부팅해 보는 표면 (D96 후속).

프리셋을 내던 `GET /api/registry/harness/presets` · `/presets/{preset_id}` 는 화면 · CLI · MCP 어디서도 부르지 않아 걷었다
(화면은 `GET /api/registry/harness/catalog` 의 `presets` 를 읽는다). 프리셋을 읽고 번역하는 계약(표시명 · 실측 상태 · 번역 ·
경로 경계 D117)은 `tests/model/test_dsh_presets.py` 가 모듈 수준에서 잰다. 여기 남은 것은 verify 라우트의 시험이다.
"""
from __future__ import annotations

import pytest
from httpx import ASGITransport, AsyncClient

from backend.main import create_app


@pytest.fixture
async def client():
    app = create_app()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as c:
        yield c


async def test_verify_on_an_agent_with_no_patch_is_404(client):
    assert (await client.post("/api/registry/harness/verify",
                              json={"id": "nope"})).status_code == 404
