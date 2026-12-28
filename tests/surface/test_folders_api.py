"""작업 폴더 API(`/api/folders*`) — Chat 폴더 버튼의 뒷면(backend/folders.py).

전부 tmp_path 안에서 논다 — `storage.root` 를 `tmp_path` 로 격리해 등록 프로젝트는 `tmp_path / "config" / "projects.json"` 에서만 읽고 실기계의 홈이나 Orca 를 읽지 않는다.
git init 은 진짜 git 을 부른다(CI 러너에도 있다).
"""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from backend import folders, projects, storage
from backend.main import create_app

from _paths import REPO_ROOT


@pytest.fixture
def client(tmp_path, monkeypatch):
    shutil.copytree(REPO_ROOT / "registry", tmp_path / "registry")
    monkeypatch.setattr(storage, "root", lambda: tmp_path)
    monkeypatch.setattr(storage, "runs_dir", lambda: tmp_path / "runs")
    monkeypatch.setattr(storage, "structures_dir", lambda: tmp_path / "structures")
    monkeypatch.setattr(storage, "registry_dir", lambda: tmp_path / "registry")
    (tmp_path / "structures").mkdir(parents=True, exist_ok=True)
    with TestClient(create_app()) as c:
        yield c


def test_list_shows_subfolders_only_and_marks_git(client, tmp_path):
    base = tmp_path / "ws"
    (base / "alpha").mkdir(parents=True)
    (base / "beta" / ".git").mkdir(parents=True)     # .git 디렉터리 = 저장소
    (base / ".hidden").mkdir()
    (base / "note.txt").write_text("x", encoding="utf-8")
    r = client.get("/api/folders", params={"path": str(base)})
    assert r.status_code == 200
    d = r.json()
    assert [e["name"] for e in d["entries"]] == ["alpha", "beta"]   # 파일·숨김 제외, 이름순
    assert {e["name"]: e["is_git"] for e in d["entries"]} == {"alpha": False, "beta": True}
    assert d["is_git"] is False and d["selectable"] is True
    assert Path(d["parent"]) == tmp_path.resolve()
    r = client.get("/api/folders", params={"path": str(base), "show_hidden": "true"})
    assert ".hidden" in [e["name"] for e in r.json()["entries"]]


def test_list_defaults_to_home_and_home_is_not_selectable(client, tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    r = client.get("/api/folders")
    assert r.status_code == 200
    assert Path(r.json()["path"]) == tmp_path.resolve()
    assert r.json()["selectable"] is False


def test_list_404_on_missing_or_file(client, tmp_path):
    assert client.get("/api/folders", params={"path": str(tmp_path / "nope")}).status_code == 404
    f = tmp_path / "f.txt"
    f.write_text("x", encoding="utf-8")
    assert client.get("/api/folders", params={"path": str(f)}).status_code == 404


def test_create_makes_folder_with_git(client, tmp_path):
    r = client.post("/api/folders", json={"parent": str(tmp_path), "name": "my-app"})
    assert r.status_code == 201, r.text
    d = r.json()
    assert d["name"] == "my-app" and d["is_git"] is True and "warning" not in d
    assert (tmp_path / "my-app" / ".git").exists()
    # 같은 이름 다시 → 409
    assert client.post("/api/folders", json={"parent": str(tmp_path), "name": "my-app"}).status_code == 409


def test_create_without_git(client, tmp_path):
    r = client.post("/api/folders", json={"parent": str(tmp_path), "name": "plain", "git_init": False})
    assert r.status_code == 201 and r.json()["is_git"] is False


def test_an_init_failure_keeps_the_new_folder_and_hides_process_diagnostics(tmp_path, monkeypatch, caplog):
    def failing_git(*args, **kwargs):
        raise OSError("private process diagnostic")

    monkeypatch.setattr(folders, "find_git", lambda: "git")
    monkeypatch.setattr(subprocess, "run", failing_git)
    with caplog.at_level("WARNING", logger="nabla.folders"):
        result = folders.create_dir(str(tmp_path), "my-app")
    assert (tmp_path / "my-app").is_dir() and not result["is_git"]
    assert "Git" in result["warning"] and "private" not in result["warning"]
    assert "private process diagnostic" in caplog.text


@pytest.mark.parametrize("bad", ["", " ", ".", "..", "a/b", "a\\b", "x:y", "name.", "n" * 101, "tab\tname"])
def test_create_rejects_bad_names(client, tmp_path, bad):
    r = client.post("/api/folders", json={"parent": str(tmp_path), "name": bad})
    assert r.status_code == 400, bad


def test_create_404_when_parent_missing(client, tmp_path):
    r = client.post("/api/folders", json={"parent": str(tmp_path / "gone"), "name": "x"})
    assert r.status_code == 404


def test_git_init_here(client, tmp_path):
    d = tmp_path / "existing"
    d.mkdir()
    r = client.post("/api/folders/git-init", json={"path": str(d)})
    assert r.status_code == 200 and r.json()["is_git"] is True
    assert (d / ".git").exists()
    # 두 번째는 그대로 True
    assert client.post("/api/folders/git-init", json={"path": str(d)}).json()["is_git"] is True


def test_git_init_refuses_home(client, tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    assert client.post("/api/folders/git-init", json={"path": str(tmp_path)}).status_code == 400


def _write_run(runs_dir: Path, rid: str, ts: str, workspace) -> None:
    d = runs_dir / "2026-09-04" / f"run_{rid}"
    d.mkdir(parents=True)
    doc = {"run_id": rid, "timestamp": ts, "status": "completed", "query": "q"}
    if workspace is not None:
        doc["workspace"] = workspace
    (d / "run.json").write_text(json.dumps(doc), encoding="utf-8")


def test_recent_lists_existing_workspaces_newest_first_deduped(client, tmp_path):
    a = tmp_path / "a"
    a.mkdir()
    (a / ".git").mkdir()
    b = tmp_path / "b"
    b.mkdir()
    runs = tmp_path / "runs"
    _write_run(runs, "r1", "2026-09-01T10:00:00", {"path": str(a)})
    _write_run(runs, "r2", "2026-09-02T10:00:00", {"path": str(b)})
    _write_run(runs, "r3", "2026-09-03T10:00:00", {"path": str(a)})               # a 를 다시 — 중복 제거
    _write_run(runs, "r4", "2026-09-04T10:00:00", {"path": str(tmp_path / "gone")})  # 사라진 폴더
    _write_run(runs, "r5", "2026-09-04T11:00:00", None)                            # 폴더 없는 run
    r = client.get("/api/folders/recent")
    assert r.status_code == 200
    rows = r.json()["recent"]
    assert [x["name"] for x in rows] == ["a", "b"]
    assert rows[0]["is_git"] is True and rows[0]["last_used"] == "2026-09-03T10:00:00"


def _git_repo(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    assert folders.git_init(path) is None
    return path


def test_projects_empty_when_none_registered(client):
    assert client.get("/api/folders/projects").json() == {"projects": []}


def test_registered_projects_listed_and_hidden_skipped(client, tmp_path):
    repo_a = _git_repo(tmp_path / "repo-a")
    repo_b = _git_repo(tmp_path / "repo-b")
    projects.add_project(str(repo_a), name="Alpha")
    projects.add_project(str(repo_b), name="Hidden", hidden=True)
    r = client.get("/api/folders/projects")
    assert r.status_code == 200
    assert r.json() == {"projects": [
        {"name": "Alpha", "path": str(repo_a.resolve()), "is_git": True, "wsl": False, "exists": True},
    ]}


def test_registered_projects_flag_missing_clone_and_never_call_orca(client, monkeypatch, tmp_path):
    repo = _git_repo(tmp_path / "gone-repo")
    projects.add_project(str(repo), name="Gone")
    shutil.rmtree(repo)
    real_run = folders.subprocess.run
    calls = []

    def spy_run(argv, *a, **kw):
        calls.append(argv)
        assert not any("orca" in str(x).lower() for x in (argv if isinstance(argv, (list, tuple)) else [argv]))
        return real_run(argv, *a, **kw)

    monkeypatch.setattr(folders.subprocess, "run", spy_run)
    r = client.get("/api/folders/projects")
    assert r.status_code == 200
    assert r.json() == {"projects": [
        {"name": "Gone", "path": str(repo.resolve()), "is_git": False, "wsl": False, "exists": False},
    ]}
    assert calls == []


def test_registered_projects_show_the_best_clone_left(client, tmp_path):
    """한 프로젝트에 클론이 둘이면 git 저장소로 남은 쪽 > 폴더만 남은 쪽 > 첫 클론(죽은 항목) 순으로 보인다.

    첫 클론의 `.git` 만 사라졌을 때(폴더는 남았다) 폴더만 보고 고르면 `is_git` 이 False 인 줄이 되어 TUI 후보에서 쓸 수 있는 둘째 클론까지 빠진다.
    """
    first = _git_repo(tmp_path / "clone-a")
    second = _git_repo(tmp_path / "clone-b")
    for repo in (first, second):
        subprocess.run(["git", "-C", str(repo), "remote", "add", "origin", "https://github.com/octo/demo.git"],
                       check=True, capture_output=True)
    projects.add_project(str(first), name="Demo")
    projects.add_project(str(second))
    assert len(projects.get_project("Demo")["clones"]) == 2

    def row():
        rows = client.get("/api/folders/projects").json()["projects"]
        assert len(rows) == 1 and rows[0]["name"] == "Demo" and rows[0]["wsl"] is False
        return rows[0]

    assert row() == {"name": "Demo", "path": str(first.resolve()), "is_git": True, "wsl": False, "exists": True}
    shutil.rmtree(first / ".git")                           # 폴더는 남고 저장소만 사라졌다 - 정상인 둘째가 이긴다
    assert row() == {"name": "Demo", "path": str(second.resolve()), "is_git": True, "wsl": False, "exists": True}
    shutil.rmtree(first)                                    # 첫 클론 폴더가 통째로 없다
    assert row() == {"name": "Demo", "path": str(second.resolve()), "is_git": True, "wsl": False, "exists": True}
    shutil.rmtree(second / ".git")                          # 남은 것이 git 이 아닌 폴더 하나뿐이다
    assert row() == {"name": "Demo", "path": str(second.resolve()), "is_git": False, "wsl": False, "exists": True}
    shutil.rmtree(second)                                   # 모두 없다 - 첫 클론이 죽은 항목으로 남는다
    assert row() == {"name": "Demo", "path": str(first.resolve()), "is_git": False, "wsl": False, "exists": False}


def test_registered_projects_survive_corrupt_registry(client, tmp_path):
    cfg = tmp_path / "config" / "projects.json"
    cfg.parent.mkdir(parents=True, exist_ok=True)
    cfg.write_text("{not json", encoding="utf-8")
    r = client.get("/api/folders/projects")
    assert r.status_code == 200 and r.json() == {"projects": []}
    assert folders.registered_projects() == []
