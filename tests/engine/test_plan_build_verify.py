"""계획 → 승인 → 격리 구현 → 수용 기준 검증 → 교정 루프 → 검토(재계획 1회) 팀이 실제로 그렇게 도는가.

Traycer 의 계획-승인-구현-검증 흐름을 정적 그래프로 옮긴 모양이다(`tests/_teams.py` 의 `plan_build_verify`). 여기서 잠그는 것:
  - mock 실행: 교정 한 번·재계획 한 번 뒤 completed. 판정자는 planner 의 명세와 인계의 done_criteria(수용 기준)를 받는다.
  - 작업 폴더를 주면 builder 는 레포 루트가 아니라 자기 worktree 에서 돌고, verifier 는 그 구현(파일 · diff)을 받는다.
  - 사람 대기 정책 stop(CLI 기본)이면 builder 앞에서 멈춘다.
"""
from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from backend.composite import resolve_agents
from backend.executor.adapters.mock import MockAdapter

from _m2_helpers import events_of, run
from _teams import plan_build_verify


def _pbv() -> dict:
    return resolve_agents(plan_build_verify())


class Spy(MockAdapter):
    def __init__(self, entry, seen):
        super().__init__(entry)
        self._seen = seen

    async def call(self, prompt, node_spec, ws, **kw):
        self._seen.append((node_spec["id"], prompt, str(ws)))
        return await super().call(prompt, node_spec, ws, **kw)


def test_a_mock_run_corrects_once_replans_once_and_completes(tmp_path):
    seen: list = []
    out, _ = run(_pbv(), tmp_path, factory=lambda e: Spy(e, seen), human_policy="auto_approve")
    assert out["status"] == "completed", out["status"]
    assert [e["node"] for e in out["node_executions"]] == [
        "planner", "builder", "verifier", "builder", "verifier", "reviewer",
        "planner", "builder", "verifier", "reviewer"]
    assert out["loop_counts"] == {"verifier->builder": 1, "reviewer->planner": 1}
    assert not out["outcome"]["unresolved"]
    verifier_prompt = next(p for nid, p, _ in seen if nid == "verifier")
    assert "[수용 기준]" in verifier_prompt and "Every acceptance criterion" in verifier_prompt
    assert "acceptance_criteria" in verifier_prompt, "판정자가 planner 의 명세를 못 받았다"
    correction = [p for nid, p, _ in seen if nid == "builder"][1]
    assert "[검증 피드백]" in correction
    assert out["final_output"].strip()


def test_the_cli_default_stops_at_the_spec_approval(tmp_path):
    out, r = run(_pbv(), tmp_path, human_policy="stop")
    assert out["status"] == "stopped"
    assert [e["node"] for e in out["node_executions"]] == ["planner"]
    ask = next(e for e in events_of(r) if e["event"] == "approval_required")
    assert ask["node"] == "builder" and ask["edge"] == "planner->builder"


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


def test_with_a_workspace_the_builder_works_in_its_own_worktree(tmp_path, repo):
    seen: list = []
    out, _ = run(_pbv(), tmp_path / "runs", factory=lambda e: Spy(e, seen), human_policy="auto_approve",
                 workspace=repo)
    assert out["status"] == "completed", out["status"]
    builder_cwds = {ws for nid, _, ws in seen if nid == "builder"}
    others = {ws for nid, _, ws in seen if nid != "builder"}
    assert len(builder_cwds) == 1 and builder_cwds.isdisjoint(others), (builder_cwds, others)
    (cwd,) = builder_cwds
    assert Path(cwd) != repo and (Path(cwd) / ".git").exists(), "builder 가 worktree 가 아닌 곳에서 돌았다"


class Builds(Spy):
    """builder 가 자기 worktree 에 구현 파일을 쓰고(회차마다 내용이 바뀐다), 기존 파일 하나도 고친다."""

    async def call(self, prompt, node_spec, ws, **kw):
        if node_spec["id"] == "builder":
            n = sum(1 for nid, _, _ in self._seen if nid == "builder") + 1
            (Path(ws) / "impl.py").write_text(f"def answer():\n    return {40 + n}  # IMPL-MARKER-{n}\n",
                                              encoding="utf-8")
            (Path(ws) / "f.txt").write_text(f"base\nedited by builder round {n}\n", encoding="utf-8")
        return await super().call(prompt, node_spec, ws, **kw)


def test_the_verifier_receives_the_builders_implementation(tmp_path, repo):
    """verifier 는 공유 레포에서 돈다 — builder worktree 의 변경(새 파일 내용·diff·경로)을 입력으로 받아야 수용 기준을 실물에
    대고 잴 수 있다(2차 감사 V2-E-3). 예전엔 builder 의 자기보고만 받았다."""
    seen: list = []
    out, _ = run(_pbv(), tmp_path / "runs", factory=lambda e: Builds(e, seen), human_policy="auto_approve",
                 workspace=repo)
    assert out["status"] == "completed", out["status"]
    builder_ws = next(ws for nid, _, ws in seen if nid == "builder")
    verifier_prompts = [p for nid, p, _ in seen if nid == "verifier"]
    first, second = verifier_prompts[0], verifier_prompts[1]
    assert "impl.py (new)" in first and "IMPL-MARKER-1" in first, "verifier 가 구현 파일 내용을 못 받았다"
    assert "edited by builder round 1" in first, "verifier 가 기존 파일의 diff 를 못 받았다"
    assert builder_ws in first
    # 교정 회차 뒤의 재검증은 새 구현을 본다(회차마다 다시 잰다)
    assert "IMPL-MARKER-2" in second and "IMPL-MARKER-1" not in second
    assert not (repo / "impl.py").exists(), "builder 의 변경이 공유 레포로 새었다"
