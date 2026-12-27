"""프로젝트 CLI(WS1) — 서버 없이 자기 데이터 뿌리를 쓰고, 준비 명령은 등록만 한다."""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

from backend import cli, projects
from _paths import REPO_ROOT


@pytest.fixture
def root(tmp_path, monkeypatch):
    data_root = tmp_path / "data"
    (data_root / "registry").mkdir(parents=True)
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("NABLA_ROOT", str(data_root))
    monkeypatch.setenv("NABLA_CLI_HOME", str(tmp_path / "cli-home"))
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    return data_root


def _git(folder: Path, *args: str) -> str:
    env = {key: value for key, value in os.environ.items()
           if key.upper() in {"PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "COMSPEC", "PATHEXT", "HOME", "USERPROFILE"}}
    env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, GIT_TERMINAL_PROMPT="0")
    proc = subprocess.run(["git", "-c", "user.name=Nabla Test", "-c", "user.email=nabla@example.invalid",
                           "-c", "commit.gpgsign=false", *args], cwd=folder, env=env,
                          capture_output=True, text=True, encoding="utf-8", timeout=30)
    assert proc.returncode == 0, proc.stderr
    return proc.stdout.strip()


@pytest.fixture
def repo(root):
    folder = root.parent / "repository"
    folder.mkdir()
    _git(folder, "init", "-q", "-b", "main")
    _git(folder, "commit", "-q", "--allow-empty", "-m", "Initial commit")
    return folder


def _assert_refusal(output) -> None:
    assert output.out == ""
    assert output.err.startswith("✗ Could not ")
    # rocket-designer 가 노드 시작 · 끝 · 루프로 읽지 않는 새 거절 줄이다.
    patterns = (r"^▸\s+(\S+)\s+(?:시작|start)\b",
                r"^[✓✗]\s+(\S+)\s+(ok|failed|timeout|parse_error|stopped)(?:\s|$)",
                r"^↺\s+(?:루프\s+|loop\s+)?(\S+)")
    assert not any(re.match(pattern, line) for pattern in patterns for line in output.err.splitlines())


def test_projects_empty_list_and_json(root, capsys):
    assert cli.main(["projects", "list"]) == 0
    out = capsys.readouterr()
    assert "No projects" in out.out and "nabla projects add <path>" in out.out
    assert out.err == ""
    assert cli.main(["projects", "list", "--json"]) == 0
    out = capsys.readouterr()
    assert json.loads(out.out) == [] and out.err == ""
    assert not (root / "config" / "projects.json").exists()


def test_projects_add_list_and_show_round_trip(root, repo, capsys):
    head = _git(repo, "rev-parse", "HEAD")
    assert cli.main(["projects", "add", str(repo), "--name", "CLI demo"]) == 0
    out = capsys.readouterr()
    assert "Added project " in out.out and "CLI demo" in out.out and str(repo) in out.out
    assert out.err == ""
    assert cli.main(["projects", "list", "--json"]) == 0
    rows = json.loads(capsys.readouterr().out)
    assert len(rows) == 1
    doc = rows[0]
    assert doc["name"] == "CLI demo" and doc["clones"][0]["path"] == str(repo.resolve())
    assert cli.main(["projects", "list"]) == 0
    assert doc["project_id"] in capsys.readouterr().out
    for ref in (doc["project_id"], "CLI demo"):
        assert cli.main(["projects", "show", ref, "--json"]) == 0
        assert json.loads(capsys.readouterr().out) == doc
    assert cli.main(["projects", "show", doc["project_id"]]) == 0
    shown = capsys.readouterr()
    assert doc["project_key"] in shown.out and "Default branch:" in shown.out and "Setup steps: 0" in shown.out
    assert shown.err == ""
    assert _git(repo, "rev-parse", "HEAD") == head
    assert _git(repo, "branch", "--show-current") == "main"
    assert _git(repo, "status", "--porcelain") == ""


def test_projects_add_keeps_options_and_bom_setup_without_running_it(root, repo, capsys):
    marker = root.parent / "setup-was-run"
    setup = [{"argv": [sys.executable, "-c", f"from pathlib import Path; Path({str(marker)!r}).touch()"], "timeout_s": 30}]
    source = root.parent / "setup.json"
    source.write_text(json.dumps(setup), encoding="utf-8-sig")
    worktree_root = root.parent / "worktrees"
    assert cli.main(["projects", "add", str(repo), "--name", "설정 시험", "--default-branch", "main",
                     "--worktree-root", str(worktree_root), "--setup-json", str(source), "--json"]) == 0
    output = capsys.readouterr()
    doc = json.loads(output.out)
    assert output.err == ""
    assert doc["name"] == "설정 시험" and doc["default_branch"] == "main"
    assert doc["worktree_root"] == str(worktree_root.resolve()) and doc["setup"] == setup
    assert not marker.exists()
    assert cli.main(["projects", "show", doc["project_id"]]) == 0
    assert "Setup steps: 1" in capsys.readouterr().out


def test_projects_list_all_includes_hidden_records(root, repo, capsys):
    assert cli.main(["projects", "add", str(repo), "--name", "Hidden", "--json"]) == 0
    doc = json.loads(capsys.readouterr().out)
    registry = root / "config" / "projects.json"
    payload = json.loads(registry.read_text(encoding="utf-8"))
    payload["projects"][0]["hidden"] = True
    registry.write_text(json.dumps(payload), encoding="utf-8")
    assert cli.main(["projects", "list", "--json"]) == 0
    assert json.loads(capsys.readouterr().out) == []
    assert cli.main(["projects", "list", "--all", "--json"]) == 0
    rows = json.loads(capsys.readouterr().out)
    assert [row["project_id"] for row in rows] == [doc["project_id"]] and rows[0]["hidden"] is True
    assert cli.main(["projects", "list", "--all"]) == 0
    assert "Hidden (hidden)" in capsys.readouterr().out
    assert cli.main(["projects", "show", doc["project_id"], "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["hidden"] is True


def test_projects_refuse_unknown_and_non_repository_paths(root, capsys):
    assert cli.main(["projects", "show", "missing"]) == 2
    _assert_refusal(capsys.readouterr())
    folder = root.parent / "not-a-repository"
    folder.mkdir()
    assert cli.main(["projects", "add", str(folder)]) == 2
    _assert_refusal(capsys.readouterr())
    assert not (root / "config" / "projects.json").exists()


@pytest.mark.parametrize("command,method", [
    (["projects", "list"], "list_projects"),
    (["projects", "show", "missing"], "get_project"),
    (["projects", "add", "missing"], "add_project"),
])
def test_project_store_refusals_keep_exit_code_and_node_regex_contract(root, capsys, monkeypatch, command, method):
    def refuse(*args, **kwargs):
        raise projects.ProjectError("Setup failed before registration")

    monkeypatch.setattr(projects, method, refuse)
    assert cli.main(command) == 2
    _assert_refusal(capsys.readouterr())


@pytest.mark.parametrize("payload,word", [
    (b"classified setup body", "not valid UTF-8 JSON"),
    (b"\xff\xfe", "not valid UTF-8 JSON"),
    (b'{"classified": []}', "list of setup steps"),
    (b'"classified"', "list of setup steps"),
    (b'[{"argv": "classified"}]', "argv"),
])
def test_projects_add_refuses_bad_setup_without_echoing_or_saving_it(root, repo, capsys, payload, word):
    source = root.parent / "setup.json"
    source.write_bytes(payload)
    assert cli.main(["projects", "add", str(repo), "--setup-json", str(source), "--json"]) == 2
    out = capsys.readouterr()
    _assert_refusal(out)
    assert word in out.err and "classified" not in out.err
    assert not (root / "config" / "projects.json").exists()


def test_projects_add_refuses_missing_setup_before_registration(root, repo, capsys):
    assert cli.main(["projects", "add", str(repo), "--setup-json", str(root.parent / "missing.json")]) == 2
    output = capsys.readouterr()
    _assert_refusal(output)
    assert "setup file could not be read" in output.err
    assert not (root / "config" / "projects.json").exists()


@pytest.mark.parametrize("relative", [
    ".env", ".env.bak-example", ".claude-copy/setup.json", ".codex/setup.json", ".ssh/setup.json",
    ".aws/setup.json", ".azure/setup.json", ".config/gcloud/setup.json", "credentials.json", "auth.json", "token.json",
])
def test_project_setup_refuses_credential_paths_before_opening_any_file(tmp_path, monkeypatch, relative):
    def never_open(*args, **kwargs):
        raise AssertionError("credential location was opened")

    monkeypatch.setattr(Path, "open", never_open)
    with pytest.raises(ValueError, match="outside credential locations"):
        cli._read_project_setup(str(tmp_path / relative))


def test_project_setup_refuses_a_link_into_a_credential_location(tmp_path, monkeypatch):
    source = tmp_path / "setup.json"
    target = tmp_path / ".codex" / "auth.json"
    # OS 의 링크 권한과 무관하게 resolve 결과의 두 번째 검사를 잰다.
    monkeypatch.setattr(Path, "resolve", lambda self: target if self == source else self)
    monkeypatch.setattr(Path, "open", lambda *args, **kwargs: pytest.fail("resolved credential location was opened"))
    with pytest.raises(ValueError, match="outside credential locations"):
        cli._read_project_setup(str(source))


@pytest.mark.parametrize("raw", [r"\\server\share\setup.json", "//server/share/setup.json",
                                 r"\\?\UNC\server\share\setup.json", r"\\wsl$\Ubuntu\setup.json"])
def test_project_setup_refuses_network_paths_before_resolution(monkeypatch, raw):
    monkeypatch.setattr(Path, "resolve", lambda *args, **kwargs: pytest.fail("Network setup path was resolved"))
    monkeypatch.setattr(Path, "open", lambda *args, **kwargs: pytest.fail("Network setup file was opened"))
    with pytest.raises(ValueError, match="local JSON file"):
        cli._read_project_setup(raw)


def test_projects_parser_help_and_required_subcommands(root, capsys):
    for argv, words in ((["projects", "--help"], ("list", "add", "show")),
                        (["projects", "add", "--help"], ("--name", "--default-branch", "--worktree-root", "--setup-json", "--json")),
                        (["projects", "list", "--help"], ("--all", "--json")),
                        (["projects", "show", "--help"], ("id|name", "--json"))):
        with pytest.raises(SystemExit) as stop:
            cli.main(argv)
        assert stop.value.code == 0
        help_text = capsys.readouterr().out
        assert all(word in help_text for word in words)
    with pytest.raises(SystemExit) as stop:
        cli.main(["projects"])
    assert stop.value.code == 2


def test_building_the_parser_does_not_import_the_project_store(root, capsys):
    code = ("from backend import env\nenv._loaded = True\nfrom backend import cli\nimport sys\n"
            "try:\n    cli.main(['projects', '--help'])\nexcept SystemExit as stop:\n    print('exit', stop.code)\n"
            "print('backend.projects' in sys.modules)\n")
    env = {key: value for key, value in os.environ.items()
           if key.upper() in {"PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "COMSPEC", "PATHEXT", "HOME", "USERPROFILE"}}
    env.update(PYTHONPATH=os.pathsep.join((str(REPO_ROOT), str(Path(pytest.__file__).resolve().parents[1]))),
               PYTHONUTF8="1", NABLA_ROOT=str(root), NABLA_NO_JOB="1", NABLA_CLI_HOME=str(root.parent / "cli-home"))
    proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, encoding="utf-8",
                          timeout=60, env=env, cwd=REPO_ROOT)
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.strip().splitlines()[-2:] == ["exit 0", "False"]
