"""데스크톱 시험판의 Hermes 채팅 400 (2026-10-05, D153) — 모델 행이 없는 pty 에이전트로 채팅을 시작한다.

공개 씨앗의 `models.json` 에는 `hermes`·`opencode` 행이 없다(사용자가 직접 등록한 행은 씨앗에서 빠진다). 자동 등록(adopt-all)은 그 CLI 를
`launch` 선언만으로 pty 에이전트로 들이고(D110), Probe 는 로스터 manifest 에 argv 를 적는다 — 모델 행은 어느 쪽도 만들지 않는다.
그 에이전트로 Chat 을 보내면 그때의 채팅 턴이 `Flattened structure invalid: Node 'agent': model id 'hermes' is not in
models.json` 으로 거절했다. 상주 웹은 사용자의 예전 `hermes` 행이 있어서 멀쩡했고, 그래서 화면에서만 보였다. 채팅 턴이 걷힌 뒤(D651 3단계) 같은 즉석 solo
구조는 노드 하나 run(`POST /api/runs` 의 `agent`)이 짓는다 - 같은 판정을 그 길에서 잰다.

실 registry 사본 위에서 그 모양을 만들고(행 제거 + 로스터 교체), 실행은 시작하지 않은 채 러너에 넘어가는 구조만 잡는다.
"""
from __future__ import annotations

import json
import shutil

import pytest
from httpx import ASGITransport, AsyncClient

from backend import storage
from backend.main import RunManager, create_app
from _paths import REPO_ROOT

# 시험판 GUI 의 hermes — adopt-all 이 pty 로 들이고 Probe 가 headless · 재개 · 답 저장소를 잰 뒤의 로스터 문서(2026-10-05 실측 모양)
GUI_HERMES = {
    "id": "hermes", "name": "Hermes", "runtime": "cli", "surface": "pty",
    "engine": {
        "command": "hermes",
        "headless": {"args": ["-z", "{prompt}"], "measured_with": ["-z", "{prompt}"], "measured_on": "2026-10-05"},
        "stream": {"format": "hermes-text", "args": []},
        "resume": {"args": ["--in", "{cwd}", "--resume", "latest", "-z", "{prompt}"], "token_path": "cwd"},
    },
    "harness": {},
    "capabilities": {"agentic": True, "supports_session": True, "workspace": "optional", "permission": "unenforced"},
    "auth": {},
    "provenance": {"source": "harness-catalog", "imported_at": "2026-10-05T16:51:00", "origin": "hermes", "checksum": None},
    "source": "user",
}


@pytest.fixture
def seeded_like(tmp_path, monkeypatch):
    """공개 씨앗 모양의 registry 사본 — `hermes`·`opencode` 모델 행이 없고 로스터의 hermes 는 pty 로 들어온 것."""
    shutil.copytree(REPO_ROOT / "registry", tmp_path / "registry")
    reg = tmp_path / "registry"
    models = json.loads((reg / "models.json").read_text(encoding="utf-8"))
    kept = [m for m in models if m.get("id") not in ("hermes", "opencode")]
    assert len(kept) == len(models) - 2, "시험 전제 — 추적 models.json 에 hermes·opencode 행이 있다"
    (reg / "models.json").write_text(json.dumps(kept), encoding="utf-8")
    (reg / "roster" / "hermes.json").write_text(json.dumps(GUI_HERMES), encoding="utf-8")
    monkeypatch.setattr(storage, "root", lambda: tmp_path)
    monkeypatch.setattr(storage, "registry_dir", lambda: reg)
    monkeypatch.setattr(storage, "structures_dir", lambda: tmp_path / "structures")
    monkeypatch.setattr(storage, "runs_dir", lambda: tmp_path / "runs")
    monkeypatch.setenv("NABLA_MOCK", "1")
    seen: list[dict] = []

    def start(self, struct, query, mode, **kwargs):
        seen.append({"struct": struct, "kwargs": kwargs})
        return kwargs["run_id"]

    monkeypatch.setattr(RunManager, "start", start)
    return seen


async def _agent_run(agent):
    async with AsyncClient(transport=ASGITransport(app=create_app()), base_url="http://test") as client:
        return await client.post("/api/runs", json={"query": "hello", "agent": agent})


async def test_an_agent_run_with_a_model_less_pty_agent_starts(seeded_like):
    response = await _agent_run({"id": "hermes"})
    assert response.status_code == 200, response.text            # 수정 전: 400 "model id 'hermes' is not in models.json"
    node = seeded_like[-1]["struct"]["graph"]["nodes"][0]
    assert node["agent_ref"] == "hermes" and node["model"] == {"id": "hermes"}
    assert node["harness_mode"] == "inherit"                       # 스캔해 들인 데스크탑 에이전트는 자기 하네스 그대로(D111)


async def test_the_same_run_still_refuses_an_agent_the_catalog_does_not_vouch_for(seeded_like):
    """면제의 근거는 하네스 카탈로그 파일이다 — 카탈로그에 띄울 행이 없는 이름의 pty 에이전트는 종전대로 거절된다."""
    reg = storage.registry_dir()
    # headless argv 는 측정된 것으로 둔다 — 안 그러면 더 앞의 "측정 전 pty 에이전트" 검사가 먼저 거절해 이 판정까지 못 온다
    engine = {"command": "unlisted-cli", "headless": {"args": ["-z", "{prompt}"], "measured_on": "2026-10-05"}}
    ghost = {**GUI_HERMES, "id": "unlisted", "name": "Unlisted", "engine": engine}
    (reg / "roster" / "unlisted.json").write_text(json.dumps(ghost), encoding="utf-8")
    response = await _agent_run({"id": "unlisted", "harness_mode": "inherit"})
    assert response.status_code == 400 and "is not in models.json" in response.json()["detail"], response.text
    assert seeded_like == []
