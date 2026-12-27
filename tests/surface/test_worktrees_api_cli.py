"""워크트리 준비 · 지우기의 CLI/HTTP 소비자와 기존 사람 확인 경계를 실제 임시 레포로 검증한다."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend import approval_policy, atomic_io, cli, filelock, projects, storage, worktrees
from backend.main import create_app

from _git_template import copy_repo
from _paths import REPO_ROOT


def git(repo, *args):
    env = {key: value for key, value in os.environ.items()
           if key.upper() in {"PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "COMSPEC", "PATHEXT"}}
    env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, GIT_TERMINAL_PROMPT="0")
    result = subprocess.run(["git", "-c", "user.name=Nabla Test", "-c", "user.email=test@example.invalid",
                             "-c", "commit.gpgsign=false", *args], cwd=repo, env=env,
                            capture_output=True, text=True, encoding="utf-8", timeout=30)
    assert result.returncode == 0, result.stderr
    return result.stdout.strip()


@pytest.fixture
def project(tmp_path, monkeypatch):
    data = tmp_path / "data"
    (data / "registry").mkdir(parents=True)
    monkeypatch.setenv("NABLA_ROOT", str(data))
    repo = copy_repo(
        tmp_path / "source",
        branch="main",
        files={"source.txt": "original\n"},
        message="Initial commit",
        author=("Nabla Test", "test@example.invalid"),
    )
    return projects.add_project(repo, name="Example", fetch="never", limits={"min_free_gb": 0})


@pytest.fixture
def client(project):
    with TestClient(create_app()) as active:
        yield active


def test_cli_create_list_and_progress_are_machine_readable(project, capsys):
    assert cli.main(["worktrees", "create", project["project_id"], "--branch", "feat/cli-demo", "--json"]) == 0
    output = capsys.readouterr()
    record = json.loads(output.out)
    assert record["branch"] == "feat/cli-demo"
    assert record["state"] == "idle" and record["setup"]["status"] == "not_needed"
    assert [e["stage"] for e in record["progress"]] == ["Worktree", "Worktree", "Setup", "Files", "Session"]
    assert record["progress"][-1]["status"] == "deferred"
    assert cli.main(["worktrees", "list", "--project", project["project_id"], "--json"]) == 0
    listed = json.loads(capsys.readouterr().out)
    assert [row["worktree_id"] for row in listed] == [record["worktree_id"]]
    assert cli.main(["worktrees", "list"]) == 0
    output = capsys.readouterr()
    assert record["worktree_id"] in output.out and "setup=not_needed" in output.out


def test_cli_errors_keep_stdout_empty_and_do_not_match_node_events(project, capsys):
    assert cli.main(["worktrees", "create", project["project_id"], "--branch", "main", "--json"]) == 2
    output = capsys.readouterr()
    assert output.out == "" and output.err.startswith("✗ Could not create worktrees:")
    patterns = (r"^▸\s+(\S+)\s+(?:시작|start)\b",
                r"^[✓✗]\s+(\S+)\s+(ok|failed|timeout|parse_error|stopped)(?:\s|$)",
                r"^↺\s+(?:루프\s+|loop\s+)?(\S+)")
    assert not any(re.match(pattern, line) for pattern in patterns for line in output.err.splitlines())
    assert worktrees.list_worktrees() == []


def test_http_create_and_list_use_the_same_ledger(client, project):
    response = client.post("/api/worktrees", json={"project": project["project_id"], "branch": "fix/http-demo"})
    assert response.status_code == 200, response.text
    record = response.json()
    rows = client.get(f"/api/projects/{project['project_id']}/worktrees").json()["worktrees"]
    assert [r["worktree_id"] for r in rows] == [record["worktree_id"]]
    assert worktrees.get_worktree(record["worktree_id"])["path"] == record["path"]
    assert not (Path(os.environ["NABLA_ROOT"]) / "runs").exists()


@pytest.mark.parametrize("changes", [{"detached": "false"}, {"branch": ["feat/bad"]}, {"unexpected": True}])
def test_http_rejects_ambiguous_inputs_without_side_effects(client, project, changes):
    response = client.post("/api/worktrees", json={"project": project["project_id"], **changes})
    assert response.status_code == 400
    assert worktrees.list_worktrees() == []


def test_http_failed_setup_returns_retained_id_and_safe_retry(client, project):
    projects.update_project(project["project_id"], {"setup": [{"argv": [sys.executable, "-c", "raise SystemExit(7)"]}]})
    response = client.post("/api/worktrees", json={"project": project["project_id"], "branch": "fix/initial-setup"})
    assert response.status_code == 409, response.text
    worktree_id = response.json()["detail"]["worktree_id"]
    assert worktrees.get_worktree(worktree_id)["setup"]["status"] == "failed"
    projects.update_project(project["project_id"], {"setup": [{"argv": [sys.executable, "-c", "pass"]}]})
    retry = client.post(f"/api/worktrees/{worktree_id}/setup")
    assert retry.status_code == 200, retry.text
    assert retry.json()["setup"]["status"] == "ok"
    assert retry.json()["state"] == "idle"
    assert not (Path(os.environ["NABLA_ROOT"]) / "runs").exists()


@pytest.mark.no_api_auth
def test_existing_policy_blocks_token_before_worktree_effects(client, project):
    from conftest import TEST_API_TOKEN

    atomic_io.write_json(approval_policy.path(), {**approval_policy.DEFAULT, "mode": "all"})
    response = client.post("/api/worktrees", headers={"Authorization": "Bearer " + TEST_API_TOKEN},
                           json={"project": project["project_id"], "branch": "feat/blocked"})
    assert response.status_code == 403 and response.json()["needs"] == "session"
    assert worktrees.list_worktrees() == []


def test_cli_remove_refuses_with_the_reason_then_removes_the_worktree_and_branch(project, capsys):
    """`nabla worktrees remove` 는 REST 와 같은 서비스 함수(WP21)다. 거절은 stdout 을 비우고 종료 코드 2 · 까닭 · 남은 id 를 stderr 에 낸다."""
    assert cli.main(["worktrees", "create", project["project_id"], "--branch", "feat/cli-remove", "--json"]) == 0
    record = json.loads(capsys.readouterr().out)
    (Path(record["path"]) / "draft.txt").write_text("unsaved\n", encoding="utf-8")
    assert cli.main(["worktrees", "remove", record["worktree_id"], "--json"]) == 2
    output = capsys.readouterr()
    assert output.out == ""
    assert output.err.splitlines() == ["✗ Could not remove worktrees: Worktree has uncommitted changes or untracked files; "
                                       "commit, move or delete them first", f"Worktree retained: {record['worktree_id']}"]
    patterns = (r"^▸\s+(\S+)\s+(?:시작|start)\b",
                r"^[✓✗]\s+(\S+)\s+(ok|failed|timeout|parse_error|stopped)(?:\s|$)",
                r"^↺\s+(?:루프\s+|loop\s+)?(\S+)")
    assert not any(re.match(pattern, line) for pattern in patterns for line in output.err.splitlines())
    assert Path(record["path"]).is_dir()
    (Path(record["path"]) / "draft.txt").unlink()
    assert cli.main(["worktrees", "remove", record["worktree_id"]]) == 0
    output = capsys.readouterr()
    assert output.out == f"Removed {record['worktree_id']} and its branch feat/cli-remove\n  {record['path']}\n"
    assert output.err == ""
    assert not Path(record["path"]).exists() and worktrees.list_worktrees() == []
    assert git(Path(project["clones"][0]["path"]), "branch", "--list", "feat/cli-remove") == ""
    assert cli.main(["worktrees", "remove", record["worktree_id"], "--json"]) == 2
    assert capsys.readouterr().err.startswith("✗ Could not remove worktrees: Worktree not found")


def test_http_remove_uses_the_same_service_and_reports_refusals(client, project):
    created = client.post("/api/worktrees", json={"project": project["project_id"], "branch": "fix/http-remove"}).json()
    path = Path(created["path"])
    (path / "draft.txt").write_text("unsaved\n", encoding="utf-8")
    refused = client.delete(f"/api/worktrees/{created['worktree_id']}")
    assert refused.status_code == 409
    assert refused.json()["detail"] == {"message": "Worktree has uncommitted changes or untracked files; commit, move or "
                                                   "delete them first", "worktree_id": created["worktree_id"]}
    assert path.is_dir() and worktrees.get_worktree(created["worktree_id"])["state"] == "idle"
    (path / "draft.txt").unlink()
    removed = client.delete(f"/api/worktrees/{created['worktree_id']}")
    assert removed.status_code == 200, removed.text
    assert removed.json()["removed"] is True and removed.json()["branch_deleted"] is True
    assert client.get(f"/api/projects/{project['project_id']}/worktrees").json()["worktrees"] == []
    assert client.delete(f"/api/worktrees/{created['worktree_id']}").status_code == 404
    assert client.delete("/api/worktrees/external_0000000000000000").status_code == 409
    assert not (Path(os.environ["NABLA_ROOT"]) / "runs").exists()


@pytest.mark.no_api_auth
def test_existing_policy_blocks_token_before_removal(client, project):
    from conftest import TEST_API_TOKEN

    record = worktrees.create_worktree(project["project_id"], branch="feat/kept")
    atomic_io.write_json(approval_policy.path(), {**approval_policy.DEFAULT, "mode": "all"})
    response = client.delete(f"/api/worktrees/{record['worktree_id']}", headers={"Authorization": "Bearer " + TEST_API_TOKEN})
    assert response.status_code == 403 and response.json()["needs"] == "session"
    assert Path(record["path"]).is_dir() and [r["worktree_id"] for r in worktrees.list_worktrees()] == [record["worktree_id"]]


def test_remove_route_is_host_only_for_every_account_role():
    from backend import route_capabilities as capabilities

    key = ("DELETE", "/api/worktrees/{worktree_id}")
    assert capabilities.ROUTE_CAPABILITIES[key] == capabilities.HOST
    for role in ("owner", "editor", "viewer"):
        assert not capabilities.account_route_allowed((*key, {}), role), role


def test_startup_recovers_worktrees_off_the_event_loop(project, monkeypatch):
    import asyncio

    called = []

    def recover_probe():
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            called.append(False)
        else:
            called.append(True)

    monkeypatch.setattr(worktrees, "recover", recover_probe)
    with TestClient(create_app()):
        assert called == [False]

    # TestClient 자체의 별도 스레드를 worker로 오인하지 않도록 루프 안의 대조도 확인한다.
    async def on_loop():
        recover_probe()

    asyncio.run(on_loop())
    assert called == [False, True]


def test_startup_recovery_without_its_own_data_root_stays_out_of_the_checkout(tmp_path, monkeypatch, _hermetic_worktrees):
    """`test_ws_origin` 처럼 데이터 뿌리를 체크아웃에 둔 lifespan 시험도 체크아웃의 worktree 원장을 잠그거나 쓰지 않는다."""
    monkeypatch.delenv("NABLA_ROOT", raising=False)
    assert storage.root().resolve() == Path(storage.__file__).resolve().parents[1]
    shutil.copytree(REPO_ROOT / "registry", tmp_path / "registry")
    monkeypatch.setattr(storage, "runs_dir", lambda: tmp_path / "runs")
    monkeypatch.setattr(storage, "structures_dir", lambda: tmp_path / "structures")
    monkeypatch.setattr(storage, "registry_dir", lambda: tmp_path / "registry")
    (tmp_path / "structures").mkdir()
    touched = []
    exclusive, write_json = filelock.exclusive, atomic_io.write_json

    def observed_lock(path, *args, **kwargs):
        touched.append(Path(path))
        return exclusive(path, *args, **kwargs)

    def observed_write(path, *args, **kwargs):
        touched.append(Path(path))
        return write_json(path, *args, **kwargs)

    monkeypatch.setattr(filelock, "exclusive", observed_lock)
    monkeypatch.setattr(atomic_io, "write_json", observed_write)
    with TestClient(create_app()):
        pass
    names = {"worktrees.json", "worktree-leases.json", "worktrees.lock"}
    ledger = [path for path in touched if path.name in names]
    # 기동 복구는 실제로 돌았고, 잠금과 두 원장은 모두 시험 폴더의 것이다.
    assert {path.name for path in ledger} == names
    assert all(path.parent == _hermetic_worktrees for path in ledger)
    assert json.loads((_hermetic_worktrees / "worktrees.json").read_text(encoding="utf-8")) == {"schema": 1, "worktrees": {}}
