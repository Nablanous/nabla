"""터미널을 **로스터 id** 로 연다 (검토 루프 2 #2).

카드의 `Terminal` 은 에이전트 단위인데 카탈로그 id 와 로스터 id 가 다르다(`agy` ↔ `antigravity`)
— 서버가 id → 명령 → detect 순으로 카탈로그 행을 찾는다. 행이 없는 런타임(dsh 의 `delp`)은
409 로 말하고, 상태 API 의 `terminal` 필드가 화면에 버튼을 숨길 근거를 준다. 실 터미널은 안 띄운다.
"""
from __future__ import annotations

import json
import shutil

import pytest
from httpx import ASGITransport, AsyncClient

from backend import storage
from backend.main import create_app

from _paths import REPO_ROOT
from _optional import needs_seed_roster


@pytest.fixture
def app(tmp_path, monkeypatch):
    shutil.copytree(REPO_ROOT / "registry", tmp_path / "registry")
    # 카탈로그 행이 없는 dsh 런타임 — 옛 출하 시드 `delp` 가 D198 로 빠져 시험이 제 것을 둔다
    (tmp_path / "registry" / "roster" / "dsh-fixture.json").write_text(json.dumps(
        {"id": "dsh-fixture", "name": "Dsh fixture", "runtime": "dsh",
         "engine": {"model_id": "dsh-fixture", "preset": "headless"}, "source": "user"}), encoding="utf-8")
    monkeypatch.setattr(storage, "registry_dir", lambda: tmp_path / "registry")
    monkeypatch.setattr(storage, "runs_dir", lambda: tmp_path / "runs")
    monkeypatch.setattr(storage, "structures_dir", lambda: tmp_path / "structures")
    (tmp_path / "structures").mkdir()
    monkeypatch.setenv("DSH_HOME", str(tmp_path / "dsh-home"))
    return create_app()


class _FakeSession:
    def __init__(self, argv, **kw):
        self.argv, self.kw, self.id = argv, kw, "t-1"

    def info(self):
        return {"id": self.id, "argv": self.argv, "label": self.kw.get("label"),
                "agent_id": self.kw.get("agent_id"), "alive": True}


@pytest.fixture
def fake_open(monkeypatch):
    from backend.terminal import session as term

    opened: list[_FakeSession] = []

    def _open(argv, **kw):
        s = _FakeSession(list(argv), **kw)
        opened.append(s)
        return s

    monkeypatch.setattr(term, "open_session", _open)
    return opened


def _c(app):
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://t")


async def test_catalog_installer_prefill_cannot_be_overridden_or_auto_submitted(app, fake_open, monkeypatch):
    from backend import agent_catalog
    from backend.terminal import inject
    monkeypatch.setattr(agent_catalog, "IS_WINDOWS", True)
    monkeypatch.setattr(agent_catalog, "wsl_distros", lambda: ["Ubuntu"])
    typed = []
    async def capture(session, text, *, submit=True):
        typed.append((text, submit))
        return True
    monkeypatch.setattr(inject, "type_prompt", capture)
    async with _c(app) as client:
        result = await client.post('/api/terminals', json={"shell": True, "installer_id": "grok",
            "wsl_distro": "Ubuntu", "type": "malicious command\n", "submit": True})
        assert result.status_code == 200
        assert fake_open[0].argv == ["wsl.exe", "-d", "Ubuntu", "--", "bash", "-l"]
        assert typed == [("curl -fsSL https://x.ai/cli/unified/install.sh | bash", False)]
        rejected = await client.post('/api/terminals', json={"shell": True, "installer_id": "unknown;anything"})
        assert rejected.status_code == 400 and len(fake_open) == 1


@needs_seed_roster
async def test_agent_id_resolves_the_catalog_row_by_command(app, fake_open):
    async with _c(app) as c:
        r = await c.post("/api/terminals", json={"agent_id": "agy"})
    assert r.status_code == 200, r.json()
    assert fake_open, "카탈로그 행(antigravity, detect agy)으로 터미널이 떠야 한다"
    assert fake_open[0].argv[0] == "agy"
    assert fake_open[0].kw.get("agent_id") == "agy"


async def test_opencode_2_opens_with_a_server_of_its_own(app, fake_open, monkeypatch):
    """2.x 의 대화 화면이 띄우는 배경 서버는 그 뒤로 사람의 셸에서 부른 OpenCode 도 함께 쓴다 - Nabla 의 환경으로 그것을 띄우지 않는다."""
    from backend import harness_capabilities

    monkeypatch.setattr(harness_capabilities, "current_version", lambda command: "2.6.7")
    async with _c(app) as c:
        r = await c.post("/api/terminals", json={"harness_id": "opencode", "prompt": "hello"})
    assert r.status_code == 200, r.json()
    assert fake_open[0].argv == ["opencode", "--standalone", "--auto", "--prompt", "hello"]


async def test_runtime_without_a_catalog_row_is_409(app, fake_open):
    async with _c(app) as c:
        r = await c.post("/api/terminals", json={"agent_id": "dsh-fixture"})
    assert r.status_code == 409, r.json()
    assert "runtime dsh" in r.json()["detail"]
    assert not fake_open


async def test_unknown_agent_is_404(app, fake_open):
    async with _c(app) as c:
        r = await c.post("/api/terminals", json={"agent_id": "nope"})
    assert r.status_code == 404
    assert not fake_open


@needs_seed_roster
async def test_status_reports_terminal_availability(app, monkeypatch):
    from backend import roster, roster_api

    monkeypatch.setattr(roster_api.harness_catalog, "installed_path", lambda c: None)
    roster.save_agent({"id": "httpish", "name": "H", "runtime": "openai_compat",
                       "engine": {"base_url": "http://x", "model": "m"}, "source": "user"})
    async with _c(app) as c:
        a = (await c.get("/api/registry/roster/agy/status")).json()
        d = (await c.get("/api/registry/roster/dsh-fixture/status")).json()
        h = (await c.get("/api/registry/roster/httpish/status")).json()
    assert a["terminal"] is True, a
    assert d["terminal"] is False, d
    assert h["terminal"] is False, h
