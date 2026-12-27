"""작업 공간·동시 실행 자리는 git 브랜치를 만들기 **전에** 잡는다(감사 S-7).

감사 때 재현: 이미 run 이 도는 레포에 두 번째 `POST /api/runs` 가 오면 `prepare_workspace` 의 `git checkout -b` 가
먼저 돌아 레포 브랜치가 `nabla/run_<새id>` 로 바뀐 **뒤에** 409 가 났다(429 도 같은 순서). 첫 run 의 에이전트는
바뀐 브랜치 위에서 계속 일한다 — 이 가드가 막으려던 D16 사고 그대로다.
"""
from __future__ import annotations

import json
import subprocess

import pytest
from starlette.testclient import TestClient

from backend import main as main_mod
from backend import run_manager, storage

FAKE = {"id": "fake", "name": "fake", "interface": "cli", "adapter": "external", "command": "nonexistent-cmd-xyz",
        "cli": {"args": ["{prompt}"]}, "cli_model": "m", "submodels": ["m"], "agentic": True,
        "provider": "external", "tier": "mid", "strengths": [], "supports_session": False, "pricing": None,
        "notes": "", "source": "user"}


def _head(repo) -> str:
    return subprocess.run(["git", "-C", str(repo), "rev-parse", "--abbrev-ref", "HEAD"],
                          capture_output=True, text=True).stdout.strip()


@pytest.fixture
def setup(tmp_path, monkeypatch):
    reg = tmp_path / "registry"
    (reg / "roster").mkdir(parents=True)
    (reg / "models.json").write_text(json.dumps([FAKE]), encoding="utf-8")
    monkeypatch.setattr(storage, "registry_dir", lambda: reg)
    monkeypatch.setattr(storage, "runs_dir", lambda: tmp_path / "runs")
    monkeypatch.setattr(storage, "structures_dir", lambda: tmp_path / "structures")
    (tmp_path / "structures").mkdir()
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty", "-m", "i"],
                   cwd=repo, check=True)
    app = main_mod.create_app()
    from backend.executor.adapters.mock import MockAdapter
    app.state.adapter_factory = lambda e: MockAdapter(e)
    return app, repo


def test_a_busy_workspace_is_refused_before_the_branch_moves(setup):
    app, repo = setup
    before = _head(repo)
    held = app.state.manager.reserve(repo.resolve())            # 다른 run 이 이 레포에서 도는 중
    try:
        r = TestClient(app).post("/api/runs", json={"query": "q", "model_id": "fake", "workspace": str(repo)})
        assert r.status_code == 409
        assert _head(repo) == before, "409 를 내기 전에 이미 브랜치를 바꿨다"
    finally:
        held.release()


def test_a_busy_computer_is_refused_before_the_branch_moves(setup, monkeypatch):
    from backend import system_load

    app, repo = setup
    monkeypatch.setattr(system_load.sampler, "latest", lambda max_age=system_load.FRESH_S: {"state": "critical", "can_start": 0, "limited_by": ["memory"], "gpus": None, "memory": {"total_gb": 62.0, "available_gb": 2.1, "used_percent": 96.6}, "cpu": {"logical": 16, "used_percent": 30.0}})
    before = _head(repo)
    r = TestClient(app).post("/api/runs", json={"query": "q", "model_id": "fake", "workspace": str(repo)})
    assert r.status_code == 429 and "an agent needs" in r.json()["detail"]
    assert _head(repo) == before, "429 를 내기 전에 이미 브랜치를 바꿨다"


def test_a_failed_start_gives_the_slot_and_workspace_back(setup, monkeypatch):
    app, repo = setup
    m = app.state.manager

    def boom(*a, **k):
        raise RuntimeError("runner could not be built")

    monkeypatch.setattr(run_manager, "TeamRunner", boom)          # RunManager.start 가 이름을 찾는 모듈
    with pytest.raises(RuntimeError):
        TestClient(app).post("/api/runs", json={"query": "q", "model_id": "fake", "workspace": str(repo)})
    assert m._reserved == 0 and not m._active_ws and m.active_count() == 0


def test_reservations_have_no_fixed_cap_and_release_once(setup, monkeypatch):
    from backend import system_load

    app, _ = setup
    m = app.state.manager
    held = [m.reserve(None) for _ in range(10)]                 # 옛 상한(8)을 넘는다(D568)
    held[0].release()
    held[0].release()                                            # 두 번 불러도 한 번만 돌려준다
    assert m._reserved == 9
    monkeypatch.setattr(system_load.sampler, "latest", lambda max_age=system_load.FRESH_S: {"state": "critical", "can_start": 0, "limited_by": ["memory"], "gpus": None, "memory": {"total_gb": 62.0, "available_gb": 2.1, "used_percent": 96.6}, "cpu": {"logical": 16, "used_percent": 30.0}})
    with pytest.raises(main_mod.TooManyRuns):
        m.reserve(None)
    for r in held[1:]:
        r.release()
    assert m._reserved == 0


def test_a_subfolder_of_a_busy_repo_is_refused_too(setup):
    r"""예약 키는 레포의 뿌리다(2차 감사 V2-S-4) — 예전엔 경로 문자열이라 `repo\sub` 가 통과했고, 그 run 의
    `git checkout -b` 가 `repo` 에서 도는 run 의 브랜치를 바꿨다(D16 사고)."""
    from backend.workspace import reservation_key

    app, repo = setup
    (repo / "sub").mkdir()
    before = _head(repo)
    held = app.state.manager.reserve(repo, key=reservation_key(repo))
    try:
        r = TestClient(app).post("/api/runs", json={"query": "q", "model_id": "fake", "workspace": str(repo / "sub")})
        assert r.status_code == 409, r.text
        assert _head(repo) == before
    finally:
        held.release()


def test_a_separate_worktree_of_the_same_repo_is_its_own_workspace(setup, tmp_path):
    """worktree 는 자기 HEAD 를 가진 작업 트리라 서로의 checkout 이 섞이지 않는다 — 다른 키다."""
    from backend.workspace import reservation_key

    _, repo = setup
    wt = tmp_path / "wt"
    subprocess.run(["git", "-C", str(repo), "worktree", "add", "-q", "--detach", str(wt)], check=True)
    assert reservation_key(repo) == reservation_key(repo / ".")
    assert reservation_key(wt) != reservation_key(repo)
