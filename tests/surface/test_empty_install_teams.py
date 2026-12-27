"""빈 설치의 팀 표면 — 출하 팀(패턴 프리셋)과 패턴 빌더가 없어진 뒤(2026-10-11).

새 설치는 팀 0개로 시작하고(씨앗이 `structures/` 를 싣지 않는다 — tests/governance/test_release_seed.py), Build 는 거기서 노드와
엣지로 팀을 짓는다. 여기서는 서버가 그 빈 상태를 거짓 없이 보이는지 잰다 — 목록은 빈 배열이고 `source: 'preset'` 줄이 없으며,
옛 뿌리에 남은 `structures/presets/` 도 읽지 않고, 패턴 라우트(`/api/methods`)와 옛 기법 모드의 실행 요청 칸은 없다.
"""
from __future__ import annotations

import json
import shutil

import pytest
from httpx import ASGITransport, AsyncClient

from backend import storage
from backend.executor.adapters.mock import MockAdapter
from backend.main import create_app

from _paths import REPO_ROOT
from _teams import solo


@pytest.fixture
def root(tmp_path, monkeypatch):
    shutil.copytree(REPO_ROOT / "registry", tmp_path / "registry")
    monkeypatch.setattr(storage, "runs_dir", lambda: tmp_path / "runs")
    monkeypatch.setattr(storage, "structures_dir", lambda: tmp_path / "structures")
    monkeypatch.setattr(storage, "registry_dir", lambda: tmp_path / "registry")
    (tmp_path / "structures").mkdir()
    return tmp_path


@pytest.fixture
def app(root):
    a = create_app()
    a.state.adapter_factory = lambda entry: MockAdapter(entry)
    return a


async def _c(app):
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://t")


async def test_an_empty_root_lists_no_teams(app):
    async with await _c(app) as c:
        r = await c.get("/api/structures")
    assert r.status_code == 200 and r.json() == []


async def test_a_leftover_preset_folder_is_not_read(app, root):
    """옛 판이 깐 `structures/presets/` 가 남아 있어도(설치본에서는 판 병합이 걷는다) 목록 · 조회 · 실행 어디에도 나오지 않는다.
    같은 id 로 저장하면 그 저장본이 곧 그 팀이다(source `saved`) — 지우면 되살아나는 출하본도 없다."""
    left = root / "structures" / "presets"
    left.mkdir()
    (left / "solo.json").write_text(json.dumps(solo()), encoding="utf-8")
    async with await _c(app) as c:
        assert (await c.get("/api/structures")).json() == []
        assert (await c.get("/api/structures/solo")).status_code == 404
        run = await c.post("/api/runs", json={"query": "q", "structure_id": "solo"})
        assert run.status_code == 404 and run.json()["detail"] == "Structure not found"
        assert (await c.post("/api/structures", json=solo())).status_code == 200
        rows = (await c.get("/api/structures")).json()
        assert [(row["meta"]["id"], row["source"]) for row in rows] == [("solo", "saved")]
        assert (await c.delete("/api/structures/solo")).json() == {"deleted": True}
        assert (await c.get("/api/structures")).json() == []


async def test_the_pattern_routes_and_the_pattern_run_mode_are_gone(app):
    """`GET /api/methods`(패턴 카탈로그)와 `POST /api/methods/{id}/build`(빌드)는 없다. 옛 기법 모드의 실행 요청(`method_id` ·
    `method_params`)은 그 칸이 없어 빈 요청과 같은 400 이다."""
    async with await _c(app) as c:
        catalog = await c.get("/api/methods")
        build = await c.post("/api/methods/debate/build", json={})
        run = await c.post("/api/runs", json={"query": "q", "method_id": "debate", "method_params": {}})
    assert catalog.status_code == 404 and build.status_code == 404
    assert run.status_code == 400 and run.json()["detail"] == "structure, structure_id, model_id, agent or swarm required"
