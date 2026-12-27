"""`/health` 의 신원(D145) — 판 · 인스턴스 표지 · pid · 기동 시각 · 데이터 뿌리.

200 만으로는 누가 답했는지 모른다. 나흘 전 상주 프로세스가 새 커밋을 모른 채 200 을 냈고(AGENTS.md 「실행」), 데스크톱 셸은
같은 포트의 남의 서버를 자기 백엔드로 오인하면 안 된다. 셸은 자기가 준 `NABLA_INSTANCE_ID` 가 되돌아올 때만 준비로 본다.
"""
from __future__ import annotations

import importlib.metadata
import os
import tomllib

import pytest
from starlette.testclient import TestClient

from backend import procinfo, storage, version
from backend.main import create_app
from backend import main

from _paths import REPO_ROOT


def _pyproject_version() -> str:
    return tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]


@pytest.fixture
def fresh_version():
    version.app_version.cache_clear()
    yield
    version.app_version.cache_clear()


@pytest.fixture(autouse=True)
def fresh_commit():
    version.git_commit.cache_clear()
    yield
    version.git_commit.cache_clear()


def test_health_reports_the_app_version(fresh_version):
    app = create_app()
    body = TestClient(app).get("/health").json()
    assert body["ok"] is True and "db" in body
    assert body["version"] == _pyproject_version()
    assert app.version == _pyproject_version()


def test_app_version_ignores_stale_install_metadata(fresh_version, monkeypatch):
    """editable 설치의 메타데이터는 설치한 순간의 판이다 — pyproject 를 먼저 읽어야 판을 올린 뒤에도 맞다."""
    monkeypatch.setattr(importlib.metadata, "version", lambda name: "9.9.9")
    assert version.app_version() == _pyproject_version()


def test_app_version_falls_back_to_metadata_then_to_a_marker(fresh_version, monkeypatch, tmp_path):
    monkeypatch.setattr(version, "PYPROJECT", tmp_path / "missing.toml")
    monkeypatch.setattr(importlib.metadata, "version", lambda name: "1.2.3")
    assert version.app_version() == "1.2.3"
    version.app_version.cache_clear()

    def _missing(name):
        raise importlib.metadata.PackageNotFoundError(name)

    monkeypatch.setattr(importlib.metadata, "version", _missing)
    assert version.app_version() == version.FALLBACK


def test_a_foreign_pyproject_is_not_ours(fresh_version, monkeypatch, tmp_path):
    other = tmp_path / "pyproject.toml"
    other.write_text('[project]\nname = "someone-else"\nversion = "7.0.0"\n', encoding="utf-8")
    monkeypatch.setattr(version, "PYPROJECT", other)
    monkeypatch.setattr(importlib.metadata, "version", lambda name: "1.2.3")
    assert version.app_version() == "1.2.3"


def test_health_echoes_the_instance_marker(monkeypatch):
    monkeypatch.setenv("NABLA_INSTANCE_ID", "shell-made-1234")
    assert TestClient(create_app()).get("/health").json()["instance"] == "shell-made-1234"
    monkeypatch.delenv("NABLA_INSTANCE_ID")
    assert TestClient(create_app()).get("/health").json()["instance"] is None


def test_health_pid_and_start_match_self_identity():
    """마스터 플랜 S14 acceptance 의 이름 — pid · 기동 시각이 이 프로세스의 신원이고, root 는 이 프로세스가 쓰는 데이터 뿌리다."""
    body = TestClient(create_app()).get("/health").json()
    assert body["pid"] == os.getpid()
    assert body["started"] == procinfo.self_started_at()
    assert body["root"] == str(storage.root())


def test_health_commit_is_captured_when_app_is_created(monkeypatch):
    monkeypatch.setattr(main, "git_commit", lambda: "abcdef12")
    client = TestClient(create_app())
    monkeypatch.setattr(main, "git_commit", lambda: "12345678")
    assert client.get("/health").json()["commit"] == "abcdef12"


@pytest.mark.parametrize("failure", [FileNotFoundError(), version.subprocess.TimeoutExpired("git", 2)])
def test_git_commit_is_unknown_without_a_working_git(monkeypatch, tmp_path, failure):
    (tmp_path / ".git").mkdir()
    monkeypatch.setattr(version, "PYPROJECT", tmp_path / "pyproject.toml")
    def run(*a, **kw):
        raise failure
    monkeypatch.setattr(version.subprocess, "run", run)
    assert version.git_commit() is None


@pytest.mark.parametrize("code,stdout,expected", [(0, "abcdef12\n", "abcdef12"), (128, "", None),
    (0, "unexpected stdout", None)])
def test_git_commit_uses_code_checkout_and_sanitizes_output(monkeypatch, tmp_path, code, stdout, expected):
    (tmp_path / ".git").write_text("gitdir: fabricated", encoding="utf-8")
    monkeypatch.setattr(version, "PYPROJECT", tmp_path / "pyproject.toml")
    def run(argv, **kwargs):
        assert argv == ["git", "rev-parse", "--short=8", "HEAD"]
        assert kwargs["cwd"] == version.PYPROJECT.parent and kwargs["timeout"] == 2
        return version.subprocess.CompletedProcess(argv, code, stdout, "private-stderr")
    monkeypatch.setattr(version.subprocess, "run", run)
    assert version.git_commit() == expected


def test_packaged_app_cannot_claim_its_parent_checkout_commit(monkeypatch, tmp_path):
    (tmp_path / ".git").mkdir()
    packaged = tmp_path / "resources" / "app"
    packaged.mkdir(parents=True)
    monkeypatch.setattr(version, "PYPROJECT", packaged / "pyproject.toml")
    monkeypatch.setattr(version.subprocess, "run", lambda *a, **kw: pytest.fail("parent checkout git invoked"))
    assert version.git_commit() is None


def test_git_commit_is_read_once_per_process(monkeypatch, tmp_path):
    (tmp_path / ".git").mkdir()
    monkeypatch.setattr(version, "PYPROJECT", tmp_path / "pyproject.toml")
    calls = []
    def run(argv, **kw):
        calls.append(argv)
        return version.subprocess.CompletedProcess(argv, 0, "abcdef12\n", "")
    monkeypatch.setattr(version.subprocess, "run", run)
    assert version.git_commit() == version.git_commit() == "abcdef12"
    assert len(calls) == 1
