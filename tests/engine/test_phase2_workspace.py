"""Phase 2 검증: 공유 워크스페이스(D16) · cwd/artifacts 분리 · git 안전장치 · CLI."""
from __future__ import annotations

import asyncio
import json
import subprocess
from pathlib import Path
from typing import Any, Optional

import pytest

from backend import storage
from backend.executor.adapters.base import Adapter, AdapterResult
from backend.executor.adapters.mock import MockAdapter
from backend.executor.team_runner import TeamRunner
from backend.schema.validator import validate_structure
from backend.workspace import (

    WorkspaceError,
    prepare_workspace,
    validate_workspace_path,
    workspace_diff,
)

from _paths import REPO_ROOT
from _teams import pipeline, solo


ROOT = REPO_ROOT
REGISTRY = ROOT / "registry"


def _mini(policy=None):
    return {
        "meta": {"id": "mini", "name": "mini", "status": "draft"},
        "graph": {
            "nodes": [{"id": "solver", "model": {"id": "claude-code"}, "role_prompt": "풀어라"}],
            "edges": [],
            "final_output": "solver",
        },
        "policy": policy or {},
    }


class SpyAdapter(Adapter):
    """call 인자를 기록하는 어댑터 — 계약(workspace/artifacts/context_md) 검증용."""

    def __init__(self, model_entry):
        super().__init__(model_entry)
        self.calls: list[dict[str, Any]] = []

    async def call(self, prompt, node_spec, workspace_dir, *, resume_token=None, timeout=None,
                   artifacts_dir=None, shared_workspace=False, context_md=None,
                   permission="full", system_prompt=None, **_kw) -> AdapterResult:
        self.calls.append({
            "cwd": Path(workspace_dir), "artifacts": Path(artifacts_dir) if artifacts_dir else None,
            "shared": shared_workspace, "context_md": context_md, "permission": permission,
        })
        return AdapterResult(text="답", duration=0.0, ok=True)


# ── 워크스페이스 모드의 runner 계약 ──────────────────────────────────
def test_workspace_mode_cwd_and_artifacts_split(tmp_path):
    ws = tmp_path / "repo"
    ws.mkdir()
    runs = tmp_path / "runs"
    spy = SpyAdapter({"id": "claude-code"})
    runner = TeamRunner(
        _mini({"workspace": "optional"}), "테스트 스크립트를 만들어라",
        registry_dir=REGISTRY, runs_root=runs,
        adapter_factory=lambda e: spy, models=[{"id": "claude-code"}],
        workspace=ws,
    )
    run = asyncio.run(runner.run())
    assert run["status"] == "completed"
    assert run["workspace"] == str(ws)
    c = spy.calls[0]
    assert c["cwd"] == ws                                # cwd = 공유 워크스페이스
    assert c["artifacts"] and c["artifacts"] != ws       # 로그는 격리 폴더
    assert (c["artifacts"] / "prompt.txt").exists()      # 사용자 repo 에 prompt.txt 없음
    assert not (ws / "prompt.txt").exists()
    assert c["shared"] is True
    assert c["context_md"] and "역할 (Role)" in c["context_md"]  # 네이티브 role 컨텍스트
    # 프롬프트에 작업 폴더 안내 주입
    prompt = (c["artifacts"] / "prompt.txt").read_text(encoding="utf-8")
    assert "[작업 폴더]" in prompt


def test_isolated_mode_scratch_cwd_outside_home(tmp_path):
    """격리 모드(D20): cwd 는 홈 트리 밖 /tmp 스크래치(개인 CLAUDE.md 조상 주입 차단),
    CLI 산출 파일은 artifacts 로 회수, 실행 후 스크래치 정리."""
    import tempfile

    class WritingSpy(SpyAdapter):
        async def call(self, prompt, node_spec, workspace_dir, **kw):
            Path(workspace_dir, "made_by_cli.txt").write_text("산출물")
            return await super().call(prompt, node_spec, workspace_dir, **kw)

    spy = WritingSpy({"id": "claude-code"})
    runner = TeamRunner(
        _mini(), "질문", registry_dir=REGISTRY, runs_root=tmp_path,
        adapter_factory=lambda e: spy, models=[{"id": "claude-code"}],
    )
    run = asyncio.run(runner.run())
    c = spy.calls[0]
    assert c["cwd"] != c["artifacts"]
    # 뿌리가 어디냐가 아니라 **홈 밖이냐**가 D20 이 요구하는 것이다(호스트마다 뿌리가 다르다).
    assert Path.home().resolve() not in c["cwd"].resolve().parents   # 홈 트리 밖
    assert (c["artifacts"] / "prompt.txt").exists()
    assert (c["artifacts"] / "made_by_cli.txt").exists()   # 산출물 회수
    assert not c["cwd"].exists()                            # 스크래치 정리됨
    assert c["shared"] is False and c["context_md"] is None
    assert run["workspace"] is None


def test_workspace_forces_sequential(tmp_path):
    ws = tmp_path / "repo"
    ws.mkdir()
    runner = TeamRunner(
        _mini({"workspace": "optional", "max_parallel": 8}), "q",
        registry_dir=REGISTRY, runs_root=tmp_path / "runs",
        adapter_factory=lambda e: MockAdapter(e), models=[{"id": "claude-code"}],
        workspace=ws,
    )
    assert runner.sem._value == 1  # 파일 경합 방지 — 순차화(D16)


# ── git 안전장치 ─────────────────────────────────────────────────────
def _git_repo(tmp_path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir(parents=True)
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.email", "t@t"], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.name", "t"], check=True)
    (repo / "a.txt").write_text("hi")
    subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-qm", "init"], check=True)
    return repo


def test_validate_workspace_path(tmp_path):
    with pytest.raises(WorkspaceError):
        validate_workspace_path(str(tmp_path / "없는폴더"))
    plain = tmp_path / "plain"
    plain.mkdir()
    with pytest.raises(WorkspaceError):  # git repo 아님
        validate_workspace_path(str(plain))
    with pytest.raises(WorkspaceError):  # 홈 루트 거부
        validate_workspace_path(str(Path.home()))
    repo = _git_repo(tmp_path)
    assert validate_workspace_path(str(repo)) == repo.resolve()


def test_validate_workspace_path_says_git_is_missing(tmp_path, monkeypatch):
    """S19 — git 실행 파일이 없으면 `git init` 하라는 엉뚱한 안내(저장소가 아니다)가 아니라 git 을 깔라는 거절이다. 거절이면서
    OSError 이고(`GitMissing`), 원인 예외는 싣지 않는다(`from None`). 진짜 git 은 띄우지 않는다."""
    from backend import workspace

    real = subprocess.run

    def no_git(argv, *args, **kwargs):
        if list(argv)[:1] == ["git"]:
            raise FileNotFoundError(2, "The system cannot find the file specified")
        return real(argv, *args, **kwargs)

    monkeypatch.setattr(workspace.subprocess, "run", no_git)
    folder = tmp_path / "work"
    folder.mkdir()
    with pytest.raises(workspace.GitMissing) as info:
        validate_workspace_path(str(folder))
    assert str(info.value) == workspace.GIT_MISSING_REFUSAL
    assert "git init" not in str(info.value)
    assert isinstance(info.value, WorkspaceError) and isinstance(info.value, OSError)
    assert info.value.__cause__ is None and info.value.__suppress_context__


def test_prepare_and_diff(tmp_path):
    repo = _git_repo(tmp_path)
    expected_branch = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "--abbrev-ref", "HEAD"],
        capture_output=True, text=True, check=True,
    ).stdout.strip()
    expected_sha = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "--short", "HEAD"],
        capture_output=True, text=True, check=True,
    ).stdout.strip()
    meta = prepare_workspace(repo, "abc123", branch=True)
    assert meta["run_branch"] == "nabla/run_abc123"
    assert meta["branch_before"] == expected_branch
    assert meta["head_before"] == expected_sha
    assert meta["head_before"] != meta["branch_before"]
    # 깨끗한 상태의 diff 는 빈 요약
    clean = workspace_diff(repo)
    assert clean == {"changed_files": [], "diff_stat": ""}
    # 변경 발생 → diff 요약
    (repo / "b.txt").write_text("new")
    (repo / "a.txt").write_text("changed")
    d = workspace_diff(repo)
    assert "b.txt" in d["changed_files"] and "a.txt" in d["changed_files"]
    assert "a.txt" in d["diff_stat"]


def test_prepare_no_branch(tmp_path):
    repo = _git_repo(tmp_path)
    meta = prepare_workspace(repo, "abc", branch=False)
    assert meta["run_branch"] is None
    r = subprocess.run(["git", "-C", str(repo), "rev-parse", "--abbrev-ref", "HEAD"],
                       capture_output=True, text=True)
    assert "nabla" not in r.stdout


# ── validator: policy.workspace ─────────────────────────────────────
def test_validator_workspace_policy():
    s = _mini({"workspace": "required"})
    res = validate_structure(s, registry_dir=REGISTRY)
    assert res.valid
    s2 = _mini({"workspace": "그런거없음"})
    assert not validate_structure(s2, registry_dir=REGISTRY).valid  # enum 위반


def test_validator_warns_api_model_in_workspace():
    s = _mini({"workspace": "optional"})
    s["graph"]["nodes"][0]["model"] = {"id": "deepseek-api"}
    res = validate_structure(s, registry_dir=REGISTRY)
    assert res.valid
    assert any("agentic" in w or "파일 조작 불가" in w for w in res.warnings)


def test_validator_warns_parallel_in_workspace():
    """순차화는 작업 폴더를 주고 실행할 때만 일어난다 — 경고는 `required` 일 때만(R-5). `optional` 은 작업 폴더
    없이 돌면 그룹이 그대로 병렬이라, 거기 경고를 내면 연구 팀을 병렬 그룹으로 묶을 수 없었다(당시 출하 프리셋의 WARNING 0
    규칙)."""
    s = {
        "meta": {"id": "m", "name": "m", "status": "draft"},
        "graph": {
            "nodes": [
                {"id": "a", "model": {"id": "claude-code"}, "role_prompt": "x"},
                {"id": "b", "model": {"id": "codex"}, "role_prompt": "y"},
            ],
            "edges": [],
            "parallel_groups": [{"id": "g", "nodes": ["a", "b"]}],
            "final_output": "a",
        },
        "policy": {"workspace": "required"},
    }
    res = validate_structure(s, registry_dir=REGISTRY)
    assert any("one at a time" in w for w in res.warnings)
    s["policy"]["workspace"] = "optional"
    assert not any("one at a time" in w for w in validate_structure(s, registry_dir=REGISTRY).warnings)


# ── CLI ──────────────────────────────────────────────────────────────
@pytest.fixture
def cli_env(tmp_path, monkeypatch):
    import shutil

    shutil.copytree(REGISTRY, tmp_path / "registry")
    monkeypatch.setattr(storage, "runs_dir", lambda: tmp_path / "runs")
    monkeypatch.setattr(storage, "structures_dir", lambda: tmp_path / "structures")
    monkeypatch.setattr(storage, "registry_dir", lambda: tmp_path / "registry")
    (tmp_path / "structures").mkdir()
    # 저장한 팀 둘 — 출하 팀이 없으니 CLI 가 보는 팀은 이 tmp 의 것뿐이다. solo(노드 solver)는 작업 폴더 정책이 없다(기본 none).
    for doc in (solo(), pipeline()):
        (tmp_path / "structures" / f"{doc['meta']['id']}.json").write_text(
            json.dumps(doc, ensure_ascii=False), encoding="utf-8")
    return tmp_path


def test_cli_list_and_run_mock(cli_env, capsys):
    from backend import cli

    assert cli.main(["list"]) == 0
    listed = capsys.readouterr().out
    assert "pipeline" in listed and "solo" in listed

    code = cli.main(["run", "solo", "1+1은?", "--mock"])
    out = capsys.readouterr()
    assert code == 0
    assert "prose answer" in out.out         # 최종 답 = stdout
    assert "solver" in out.err               # 진행 이벤트 = stderr

    assert cli.main(["runs"]) == 0
    run_id = storage.list_runs()[0]["run_id"]
    assert cli.main(["rate", run_id, "4", "좋음"]) == 0
    assert storage.get_run(run_id)["rating"] == 4


def test_cli_run_workspace_mock(cli_env, tmp_path, capsys):
    from backend import cli

    repo = _git_repo(tmp_path / "wsroot")
    # 저장한 solo 팀은 workspace=none(정책 없음) → 거부 확인
    assert cli.main(["run", "solo", "x", "--mock", "--workspace", str(repo)]) == 2
    # workspace optional 구조 파일로 실행
    sfile = tmp_path / "ws_struct.json"
    sfile.write_text(json.dumps(_mini({"workspace": "optional"})), encoding="utf-8")
    code = cli.main(["run", str(sfile), "작업하라", "--mock", "--workspace", str(repo), "--json"])
    out = capsys.readouterr()
    assert code == 0
    run = json.loads(out.out)
    assert run["workspace"]["path"] == str(repo.resolve())
    assert run["workspace"]["run_branch"].startswith("nabla/run_")


def test_cli_unknown_structure(cli_env):
    from backend import cli

    assert cli.main(["run", "없는구조", "q", "--mock"]) == 2
