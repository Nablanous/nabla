"""git 이 없는 기계에서 작업 폴더를 쓰는 run(팀 · 모델 · 노드 하나 run)은 거절 한 줄로 끝난다(S19) — traceback · 500 이 아니라 400 이고, 잡았던
슬롯 · 작업 공간을 돌려준다.

**진짜 git 을 띄우지 않는다.** `workspace.subprocess.run` 을 argv[0] 이 `git` 일 때만 실행 파일 없음(FileNotFoundError)으로 바꾸는
가짜를 심는다 — 이 기계에 git 이 깔렸느냐로 결과가 갈리지 않는다. 다른 명령은 진짜로 넘긴다. 서버 쪽 거절 갈래(`runs_api._launch`
의 `WorkspaceError` → 400 · 예약 해제)는 이미 있던 것이고, 여기서 잠그는 것은 git 부재가 그 갈래로 들어간다는 것과, 앱을 켠 채 git 을
깐 뒤의 다음 턴은 저장된 PATH 를 다시 읽어 지난다는 것이다.
"""
from __future__ import annotations

import asyncio
import json
import os
import subprocess

import pytest
from httpx import ASGITransport, AsyncClient
from starlette.testclient import TestClient

from _git_template import git_args
from backend import hostpath, storage, workspace
from backend import main as main_mod

FAKE = {"id": "fake", "name": "fake", "interface": "cli", "adapter": "external", "command": "nonexistent-cmd-xyz",
        "cli": {"args": ["{prompt}"]}, "cli_model": "m", "submodels": ["m"], "agentic": True,
        "provider": "external", "tier": "mid", "strengths": [], "supports_session": False, "pricing": None,
        "notes": "", "source": "user"}
# 그 모델에 묶인 로스터 에이전트 — 노드 하나 run(`POST /api/runs` 의 `agent`, D651 3단계)이 돌린다
FAKE_AGENT = {"id": "fake-agent", "name": "Fake agent", "runtime": "cli", "engine": {"model_id": "fake"}}


@pytest.fixture
def setup(tmp_path, monkeypatch):
    reg = tmp_path / "registry"
    (reg / "roster").mkdir(parents=True)
    (reg / "models.json").write_text(json.dumps([FAKE]), encoding="utf-8")
    (reg / "roster" / "fake-agent.json").write_text(json.dumps(FAKE_AGENT), encoding="utf-8")
    monkeypatch.setattr(storage, "registry_dir", lambda: reg)
    monkeypatch.setattr(storage, "runs_dir", lambda: tmp_path / "runs")
    monkeypatch.setattr(storage, "structures_dir", lambda: tmp_path / "structures")
    (tmp_path / "structures").mkdir()
    folder = tmp_path / "work"                    # git 저장소일 필요가 없다 — git 자체가 없는 기계다
    folder.mkdir()
    app = main_mod.create_app()
    from backend.executor.adapters.mock import MockAdapter
    app.state.adapter_factory = lambda e: MockAdapter(e)
    return app, folder


def _no_git(monkeypatch, *, answered: int = 0) -> list[list[str]]:
    """argv[0] 이 `git` 인 호출을 실행 파일 없음으로 바꾼다. 앞의 `answered` 번은 작업 트리 확인의 답(`true`)을 흉내 낸다 —
    확인은 지났는데 그 뒤에 git 이 사라진 틈새를 만든다. 부른 git argv 를 돌려준다."""
    real = subprocess.run
    calls: list[list[str]] = []

    def fake(argv, *args, **kwargs):
        if list(argv)[:1] != ["git"]:
            return real(argv, *args, **kwargs)
        calls.append(list(argv))
        if len(calls) <= answered:
            return subprocess.CompletedProcess(argv, 0, "true\n", "")
        raise FileNotFoundError(2, "The system cannot find the file specified")

    monkeypatch.setattr(workspace.subprocess, "run", fake)
    return calls


def _slot_is_free(app) -> bool:
    m = app.state.manager
    return m._reserved == 0 and not m._active_ws and m.active_count() == 0


def test_starting_a_run_with_a_workspace_but_no_git_answers_400_with_a_message(setup, monkeypatch):
    app, folder = setup
    calls = _no_git(monkeypatch)
    r = TestClient(app).post("/api/runs", json={"query": "q", "model_id": "fake", "workspace": str(folder)})
    assert r.status_code == 400, r.text
    assert r.json()["detail"] == workspace.GIT_MISSING_REFUSAL
    assert calls and all(c[0] == "git" for c in calls)                     # 맨 이름 그대로 찾았다
    assert _slot_is_free(app)


def test_an_agent_run_with_a_folder_but_no_git_answers_400_with_a_message(setup, monkeypatch):
    """노드 하나 run(`POST /api/runs` 의 `agent` - 채팅 턴의 후신)도 같은 길이다 — 폴더를 고른 run 은 팀 run 과 같은 거절 한 줄을 받는다."""
    app, folder = setup
    _no_git(monkeypatch)
    r = TestClient(app).post("/api/runs", json={"query": "q", "agent": {"id": "fake-agent"}, "workspace": str(folder)})
    assert r.status_code == 400, r.text
    assert r.json()["detail"] == workspace.GIT_MISSING_REFUSAL
    assert _slot_is_free(app)


def test_git_vanishing_between_check_and_branch_answers_400_and_frees_the_slot(setup, monkeypatch):
    """확인(`rev-parse --is-inside-work-tree`)은 지났는데 그 뒤에 git 이 사라졌다 — 예약 키(`--show-toplevel`)는 OSError 갈래로
    경로 그대로 떨어지고, 브랜치 단계의 거절은 400 이며 잡았던 슬롯 · 작업 공간을 돌려준다."""
    app, folder = setup
    calls = _no_git(monkeypatch, answered=1)
    r = TestClient(app).post("/api/runs", json={"query": "q", "model_id": "fake", "workspace": str(folder)})
    assert r.status_code == 400, r.text
    assert r.json()["detail"] == workspace.GIT_MISSING_REFUSAL
    tails = [git_args(c) for c in calls]
    assert tails[0] == ["rev-parse", "--is-inside-work-tree"] and ["rev-parse", "--show-toplevel"] in tails
    assert len(calls) >= 3, "the branch step never ran"
    assert _slot_is_free(app)
    assert workspace.reservation_key(folder) == os.path.normcase(str(folder.resolve()))


async def _finished(c: AsyncClient, run_id: str) -> dict:
    for _ in range(200):
        run = (await c.get(f"/api/runs/{run_id}")).json()
        if run.get("status") not in (None, "running"):
            return run
        await asyncio.sleep(0.05)
    raise AssertionError("the run never finished")


async def test_installing_git_while_the_app_runs_lets_the_next_agent_run_through(setup, monkeypatch, tmp_path):
    """S19 검토 B1 — 거절 문구는 "install git, then try again" 인데 이 길(run · 노드 하나 run)은 저장된 PATH 를 다시 읽지 않아, 앱을 켠 채
    git 을 깔고 다시 보내도 같은 400 이었다. `workspace._git` 이 거절하기 전에 한 번 다시 읽는다(셸 스위치 — 시험이 스스로 켠다).

    레지스트리는 가짜 리더(두 번째 읽기부터 사용자 PATH 에 git 폴더가 있다), git 은 이 프로세스의 PATH 에 그 폴더가 없을 때만 실행 파일
    없음인 가짜다 — 진짜 git 도 실레지스트리도 읽지 않는다. 다른 명령은 진짜로 넘긴다."""
    app, folder = setup
    monkeypatch.setenv(hostpath.PATH_REFRESH_ENV, "1")
    base, git_dir = str(tmp_path / "bin"), str(tmp_path / "Git" / "cmd")
    monkeypatch.setenv("PATH", base)                                      # 끝에 되돌린다
    reads: list[int] = []

    def read():
        reads.append(1)
        return [base], ([git_dir] if len(reads) > 1 else [])

    monkeypatch.setattr(hostpath, "read_persisted_path", read)
    real = subprocess.run
    calls: list[list[str]] = []

    def fake(argv, *args, **kwargs):
        if list(argv)[:1] != ["git"]:
            return real(argv, *args, **kwargs)
        calls.append(list(argv))
        if git_dir not in os.environ.get("PATH", "").split(";"):
            raise FileNotFoundError(2, "The system cannot find the file specified")
        out = "true\n" if "--is-inside-work-tree" in argv else ""
        if not kwargs.get("text"):                                          # 바이트로 읽는 git(러너의 worktree diff)
            return subprocess.CompletedProcess(argv, 0, out.encode(), b"")
        return subprocess.CompletedProcess(argv, 0, out, "")

    monkeypatch.setattr(workspace.subprocess, "run", fake)
    turn = {"query": "q", "agent": {"id": "fake-agent"}, "workspace": str(folder)}
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as c:
        first = await c.post("/api/runs", json=turn)
        assert first.status_code == 400 and first.json()["detail"] == workspace.GIT_MISSING_REFUSAL
        assert len(reads) == 1 and len(calls) == 1                         # 거절 전에 다시 읽었다 — 아직 없다
        # 사용자가 앱을 켠 채 git 을 깔았다(설치기가 사용자 PATH 에 폴더를 더했다) — 같은 run 을 다시 보낸다
        second = await c.post("/api/runs", json=turn)
        assert second.status_code == 200, second.text
        assert second.json()["workspace"]["path"] == str(folder.resolve())
        run = await _finished(c, second.json()["run_id"])
    assert run["status"] == "completed", run
    assert len(reads) == 2 and calls[1] == calls[2]                         # 한 번 다시 읽고 같은 argv 로 한 번 더 불렀다
    assert all(c[0] == "git" for c in calls)                                # 맨 이름 그대로 찾았다
    assert os.environ["PATH"].split(";") == [base, git_dir]
    assert _slot_is_free(app)
