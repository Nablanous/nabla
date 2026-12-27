"""worktree 모드 템플릿의 스폰 인스턴스는 **각자** worktree 를 갖고, 못 만들면 공유 폴더로 **순차** 떨어진다 (E-9).

예전엔 worktree 키가 템플릿 id 라 인스턴스가 한 worktree 를 나눠 썼고, 첫 생성이 동시에 여럿 들어와 경합에 진
인스턴스는 공유 레포로 떨어진 채 병렬 세마포어 아래서 동시에 돌았다(D16 순차화가 깨짐).
"""
from __future__ import annotations

import asyncio
import json
import subprocess
from pathlib import Path

import pytest

from backend.executor.adapters.mock import MockAdapter

from _m2_helpers import edge, node, run, team


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    r = tmp_path / "repo"
    r.mkdir()
    for args in (["init", "-q"], ["config", "user.email", "t@t"], ["config", "user.name", "t"]):
        subprocess.run(["git", *args], cwd=r, check=True)
    (r / "f.txt").write_text("base\n", encoding="utf-8")
    subprocess.run(["git", "add", "-A"], cwd=r, check=True)
    subprocess.run(["git", "commit", "-qm", "init"], cwd=r, check=True)
    return r


def _team():
    return team([node("leader", output_contract="structured_json",
                      output_schema={"subtasks": "list", "final_answer": "str"}),
                 node("worker", output_contract="structured_json", output_schema={"result": "str"},
                      is_template=True, workspace={"mode": "worktree"})],
                [edge("leader", "worker", spawn={"from_field": "subtasks", "max_instances": 3}),
                 edge("worker", "leader", max_iterations=1)],
                "leader", policy={"workspace": "optional", "max_parallel": 3})


class Tracking(MockAdapter):
    """인스턴스 cwd 와 동시 실행 수를 잰다."""

    def __init__(self, entry, live, cwds):
        super().__init__(entry, scripted={"leader": [
            json.dumps({"subtasks": ["a", "b", "c"], "final_answer": ""}),
            json.dumps({"subtasks": [], "final_answer": "merged"})]})
        self._live, self._cwds = live, cwds

    async def call(self, prompt, node_spec, ws, **kw):
        nid = node_spec["id"]
        if nid.startswith("worker"):
            self._cwds[nid] = str(ws)
            self._live["now"] += 1
            self._live["peak"] = max(self._live["peak"], self._live["now"])
            await asyncio.sleep(0.05)
            self._live["now"] -= 1
        return await super().call(prompt, node_spec, ws, **kw)


class Barrier(Tracking):
    """세 인스턴스가 **동시에 안에** 있어야 풀리는 장벽 — 시간 가정 없이 병렬을 잰다(worktree 생성이 느려도 된다)."""

    async def call(self, prompt, node_spec, ws, **kw):
        nid = node_spec["id"]
        if nid.startswith("worker"):
            self._cwds[nid] = str(ws)
            self._live["now"] += 1
            self._live["peak"] = max(self._live["peak"], self._live["now"])
            if self._live["peak"] >= 3:
                self._live["all_in"].set()
            await asyncio.wait_for(self._live["all_in"].wait(), timeout=20)
            self._live["now"] -= 1
        return await MockAdapter.call(self, prompt, node_spec, ws, **kw)


def test_each_instance_gets_its_own_worktree_and_they_run_in_parallel(repo, tmp_path):
    async def go():
        live, cwds = {"now": 0, "peak": 0, "all_in": asyncio.Event()}, {}
        from _m2_helpers import make_runner

        r = make_runner(_team(), tmp_path / "runs", factory=lambda e: Barrier(e, live, cwds), workspace=repo)
        return await r.run(), live, cwds

    out, live, cwds = asyncio.run(go())
    assert out["status"] == "completed"
    assert not out["worktree_errors"]
    assert set(out["worktrees"]) == {"worker#0", "worker#1", "worker#2"}
    assert len(set(cwds.values())) == 3 and all(Path(c) != repo for c in cwds.values())
    assert live["peak"] == 3, "자기 worktree 를 가진 인스턴스가 병렬로 돌지 않았다"


def test_a_failed_worktree_falls_back_to_the_shared_folder_one_at_a_time(repo, tmp_path, monkeypatch):
    from backend import workspace

    def broken(*a, **k):
        raise workspace.WorkspaceError("simulated: git worktree add failed")

    monkeypatch.setattr(workspace, "add_worktree", broken)
    live, cwds = {"now": 0, "peak": 0}, {}
    out, _ = run(_team(), tmp_path / "runs", factory=lambda e: Tracking(e, live, cwds), workspace=repo)
    assert out["status"] == "completed"
    assert set(out["worktree_errors"]) == {"worker#0", "worker#1", "worker#2"}
    assert all(Path(c) == repo for c in cwds.values())
    assert live["peak"] == 1, "공유 폴더로 떨어진 인스턴스가 병렬로 돌았다(D16 순차화 위반)"
