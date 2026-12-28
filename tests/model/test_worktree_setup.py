"""신뢰한 argv·준비 증거·첫 준비의 재시도만 허용하는 경계를 검증한다."""
from __future__ import annotations

import hashlib
import json
import os
import signal
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from backend import _program_lookup, atomic_io, audit, env, procinfo, projects, worktree_setup, worktrees
from tests.model.test_worktree_create import (
    _change_row,
    _git,
    _link_directory,
    _register,
    isolated_worktrees,
    make_repo,
)


def _step(code="pass", *args, timeout=30):
    return {"argv": [sys.executable, "-c", code, *args], "timeout_s": timeout}


def _phases(row):
    return [(event["stage"], event["status"]) for event in row["progress"]]


@pytest.fixture
def failed_worktree(make_repo, monkeypatch):
    """실제 Git 생성 뒤 첫 준비 명령만 합성 실패시킨다."""
    def make(**settings):
        repo = make_repo()
        settings.setdefault("setup", [_step()])
        project = _register(repo, **settings)
        with monkeypatch.context() as patch:
            patch.setattr(worktree_setup, "_run_command", lambda argv, **kwargs: subprocess.CompletedProcess(argv, 7, "Artificial failure\n", ""))
            with pytest.raises(worktrees.WorktreeError) as caught:
                worktrees.create_worktree(project["project_id"], branch="topic/setup-failed")
        wid = caught.value.worktree_id
        assert wid
        row = worktrees.get_worktree(wid)
        assert row["state"] == "setup_failed" and row["setup"]["status"] == "failed"
        assert row.get("last_run_id") is None
        return repo, project, row
    return make


def test_trusted_argv_reaches_real_child_unchanged_without_a_shell(make_repo, monkeypatch, isolated_worktrees):
    repo = make_repo()
    args = ['two words', '"quotes" & | < > ^ ! %WP09_PUBLIC_SETTING%', "line one\nline two", "한글"]
    code = (
        "import json,os,sys; from pathlib import Path; "
        "Path('setup-result.json').write_text(json.dumps({'args':sys.argv[1:],'cwd':os.getcwd(),"
        "'private':[k for k in ['WP09_LOADED_SETTING','WP09_FAKE_API_KEY','NABLA_DATABASE_URL','NABLA_API_TOKEN',"
        "'NoDefaultCurrentDirectoryInExePath'] if k in os.environ],"
        "'public':os.environ.get('WP09_PUBLIC_SETTING'),'prompt':os.environ.get('GIT_TERMINAL_PROMPT')},ensure_ascii=False),encoding='utf-8');"
        "print('Authorization: Bearer wp09-artificial-token')"
    )
    monkeypatch.setenv("WP09_LOADED_SETTING", "artificial-loaded-value")
    monkeypatch.setenv("WP09_FAKE_API_KEY", "artificial-api-value")
    monkeypatch.setenv("NABLA_DATABASE_URL", "postgresql://fake:fake@invalid.example/fake")
    monkeypatch.setenv("NABLA_API_TOKEN", "artificial-api-token")
    monkeypatch.setenv("WP09_PUBLIC_SETTING", "artificial-public-value")
    monkeypatch.setenv(_program_lookup.NAME, _program_lookup.OURS)          # 사람이 적은 명령은 폴더의 `build.bat` 을 이름으로 부를 수 있다(D821)
    monkeypatch.setattr(env, "_NABLA_NAMES", set(env._NABLA_NAMES) | {"WP09_LOADED_SETTING"})
    project = _register(repo, setup=[_step(code, *args)])
    popen = subprocess.Popen
    launches = []

    def observed_popen(argv, *positional, **kwargs):
        if isinstance(argv, (list, tuple)) and "-c" in argv and code in argv:
            launches.append({"argv": list(argv), "shell": kwargs.get("shell", False), "cwd": kwargs.get("cwd")})
        return popen(argv, *positional, **kwargs)

    monkeypatch.setattr(subprocess, "Popen", observed_popen)
    row = worktrees.create_worktree(project["project_id"], branch="topic/trusted-argv")
    observed = json.loads((Path(row["path"]) / "setup-result.json").read_text(encoding="utf-8"))
    assert observed["args"] == args
    assert Path(observed["cwd"]) == Path(row["path"])
    assert observed["private"] == []
    assert observed["public"] == "artificial-public-value" and observed["prompt"] == "0"
    assert len(launches) == 1 and launches[0]["shell"] is False
    launched = launches[0]["argv"]
    if os.name != "nt":
        # POSIX 는 신원을 적은 뒤 같은 프로세스가 등록 argv 로 exec 하는 관문을 거친다. 셸은 없다.
        assert launched[:5] == [sys.executable, "-I", "-S", "-c", worktree_setup._GATE]
        launched = launched[7:]
    assert Path(launched[0]).name.lower() not in {"cmd.exe", "powershell.exe", "pwsh.exe", "sh", "bash"}
    assert launched[1:] == ["-c", code, *args]
    assert row["setup"]["status"] == "ok" and row["state"] == "idle"
    expected_hash = hashlib.sha256(json.dumps([[sys.executable, "-c", code, *args]], ensure_ascii=False, separators=(",", ":")).encode("utf-8")).hexdigest()
    assert row["setup"]["argv_sha256"] == expected_hash
    assert ("Setup", "started") in _phases(row) and ("Setup", "completed") in _phases(row)
    log = (isolated_worktrees / row["setup"]["log"]).read_text(encoding="utf-8")
    assert "wp09-artificial-token" not in log and "<redacted>" in log
    assert not (isolated_worktrees / "runs").exists()


@pytest.mark.skipif(os.name != "nt", reason="Windows의 알려진 .cmd shim 전개를 검증한다")
def test_known_cmd_wrapper_executes_python_directly(make_repo, tmp_path, monkeypatch):
    shim = tmp_path / "trusted-python.cmd"
    shim.write_text(f'@echo off\n"{sys.executable}" %*\n', encoding="utf-8")
    repo = make_repo()
    argument = 'first\nsecond "quoted" & %UNCHANGED% !'
    code = "import json,sys;from pathlib import Path;Path('setup-result.json').write_text(json.dumps(sys.argv[1:]),encoding='utf-8')"
    step = {"argv": [str(shim), "-c", code, argument], "timeout_s": 30}
    project = _register(repo, setup=[step])
    popen = subprocess.Popen
    heads = []

    def spy(argv, *args, **kwargs):
        if isinstance(argv, (list, tuple)) and code in argv:
            heads.append(str(argv[0]))
            assert kwargs.get("shell", False) is False
        return popen(argv, *args, **kwargs)

    monkeypatch.setattr(subprocess, "Popen", spy)
    row = worktrees.create_worktree(project["project_id"], branch="topic/cmd-unwrapped")
    assert heads == [sys.executable]
    assert json.loads((Path(row["path"]) / "setup-result.json").read_text(encoding="utf-8")) == [argument]


def test_unknown_cmd_wrapper_is_refused_without_launching_a_shell(make_repo, tmp_path, monkeypatch):
    shim = tmp_path / "unknown.cmd"
    shim.write_text("@echo off\necho must never run\n", encoding="utf-8")
    project = _register(make_repo(), setup=[{"argv": [str(shim), "plain"], "timeout_s": 30}])
    popen = subprocess.Popen

    def guarded_popen(argv, *args, **kwargs):
        if isinstance(argv, (list, tuple)):
            assert Path(argv[0]).suffix.lower() not in {".cmd", ".bat"}
            assert Path(argv[0]).name.lower() != "cmd.exe"
        return popen(argv, *args, **kwargs)

    monkeypatch.setattr(subprocess, "Popen", guarded_popen)
    with pytest.raises(worktrees.WorktreeError) as caught:
        worktrees.create_worktree(project["project_id"], branch="topic/unsafe-shim")
    assert worktrees.get_worktree(caught.value.worktree_id)["setup"]["status"] == "failed"


def test_timeout_is_a_failed_setup_without_real_process_termination(make_repo, monkeypatch, isolated_worktrees):
    project = _register(make_repo(), setup=[_step(timeout=3)])
    seen = []

    def timed_out(argv, **kwargs):
        seen.append(kwargs["timeout"])
        raise subprocess.TimeoutExpired(argv, kwargs["timeout"], output=b"Artificial timeout\n")

    monkeypatch.setattr(worktree_setup, "_run_command", timed_out)
    with pytest.raises(worktrees.WorktreeError) as caught:
        worktrees.create_worktree(project["project_id"], branch="topic/timed-out")
    row = worktrees.get_worktree(caught.value.worktree_id)
    assert seen == [3]
    assert row["state"] == "setup_failed" and row["setup"]["status"] == "failed"
    assert row["setup"]["reason"] == "timeout"
    assert ("Setup", "failed") in _phases(row)
    assert row.get("last_run_id") is None and not (isolated_worktrees / "runs").exists()
    with pytest.raises(worktrees.WorktreeError):
        worktrees.assert_ready(row["worktree_id"])


def test_failed_setup_preserves_checkout_but_releases_lease(failed_worktree, isolated_worktrees):
    repo, _, row = failed_worktree()
    assert Path(row["path"]).is_dir()
    assert (repo / "tracked.txt").read_bytes() == b"base content\n"
    leases = json.loads((isolated_worktrees / "config" / "worktree-leases.json").read_text(encoding="utf-8"))
    assert leases["leases"] == {}
    assert not (isolated_worktrees / "runs").exists()


@pytest.mark.parametrize("detached,setup_on", [(True, "writable"), (True, "always"), (False, "never")])
def test_detached_or_disabled_setup_does_not_execute_commands(make_repo, monkeypatch, detached, setup_on):
    project = _register(make_repo(), setup=[_step()], setup_on=setup_on)

    def forbidden(*args, **kwargs):
        pytest.fail("Skipped setup must not execute any command")

    monkeypatch.setattr(worktree_setup, "_run_command", forbidden)
    row = worktrees.create_worktree(project["project_id"], detached=detached)
    assert row["setup"]["status"] == "not_needed"
    assert ("Setup", "skipped") in _phases(row)
    assert ("Setup", "started") not in _phases(row)


def test_repository_setup_file_is_never_treated_as_trusted_configuration(make_repo):
    repo = make_repo()
    folder = repo / ".nabla"
    folder.mkdir()
    (folder / "setup.json").write_text(json.dumps([_step("from pathlib import Path;Path('untrusted-executed').touch()")]), encoding="utf-8")
    _git(repo, "add", ".nabla/setup.json")
    _git(repo, "-c", "user.name=Worktree test", "-c", "user.email=worktree@example.test",
         "-c", "commit.gpgsign=false", "commit", "-m", "Untrusted setup")
    project = _register(repo)
    row = worktrees.create_worktree(project["project_id"], branch="topic/untrusted-config")
    assert row["setup"]["status"] == "not_needed"
    assert not (Path(row["path"]) / "untrusted-executed").exists()


def test_dependencies_are_created_locally_instead_of_borrowed_from_main(make_repo):
    repo = make_repo()
    for name in ("node_modules", ".venv"):
        folder = repo / name
        folder.mkdir()
        (folder / "main-only.txt").write_bytes(b"main dependency remains")
    code = "from pathlib import Path;Path('node_modules').mkdir();Path('node_modules/own.txt').write_text('own')"
    project = _register(repo, setup=[_step(code)])
    row = worktrees.create_worktree(project["project_id"], branch="topic/own-dependencies")
    modules = Path(row["path"]) / "node_modules"
    assert modules.is_dir() and not modules.is_symlink()
    assert not getattr(modules, "is_junction", lambda: False)()
    assert (modules / "own.txt").read_text() == "own"
    assert not (modules / "main-only.txt").exists()
    assert not (Path(row["path"]) / ".venv").exists()
    assert (repo / "node_modules" / "main-only.txt").read_bytes() == b"main dependency remains"


def test_setup_that_links_dependencies_back_to_main_cannot_be_ready(make_repo, monkeypatch):
    repo = make_repo()
    source = repo / "node_modules"
    source.mkdir()
    (source / "main-only.txt").write_bytes(b"preserve main")
    project = _register(repo, setup=[_step()])

    def linked(argv, *, cwd, **kwargs):
        _link_directory(source, cwd / "node_modules")
        return subprocess.CompletedProcess(argv, 0, "", "")

    monkeypatch.setattr(worktree_setup, "_run_command", linked)
    with pytest.raises(worktrees.WorktreeError) as caught:
        worktrees.create_worktree(project["project_id"], branch="topic/linked-dependencies")
    assert worktrees.get_worktree(caught.value.worktree_id)["setup"]["status"] == "failed"
    assert (source / "main-only.txt").read_bytes() == b"preserve main"


def test_real_setup_output_log_is_bounded(make_repo, isolated_worktrees):
    project = _register(make_repo(), setup=[_step("import sys;sys.stdout.write('ordinary output\\n'*100000)")])
    row = worktrees.create_worktree(project["project_id"], branch="topic/bounded-log")
    log = isolated_worktrees / row["setup"]["log"]
    assert log.is_file() and 0 < log.stat().st_size <= 1024 * 1024
    assert row["setup"]["status"] == "ok"


def test_retry_uses_current_registered_argv_and_records_its_hash(failed_worktree):
    _, project, failed = failed_worktree()
    current = _step("from pathlib import Path;Path('setup-result.json').write_text('current setup')")
    projects.update_project(project["project_id"], {"setup": [current]})
    row = worktrees.retry_setup(failed["worktree_id"])
    assert row["state"] == "idle" and row["setup"]["status"] == "ok"
    assert row.get("last_run_id") is None
    assert (Path(row["path"]) / "setup-result.json").read_text() == "current setup"
    expected_hash = hashlib.sha256(json.dumps([current["argv"]], ensure_ascii=False, separators=(",", ":")).encode("utf-8")).hexdigest()
    assert row["setup"]["argv_sha256"] == expected_hash
    assert row["setup"]["argv_sha256"] != failed["setup"]["argv_sha256"]
    assert worktrees.assert_ready(row["worktree_id"])["setup"]["status"] == "ok"
    worktrees.acquire(row["worktree_id"], "first-run")
    worktrees.release(row["worktree_id"], "first-run")


@pytest.mark.parametrize("change", ["tracked", "untracked", "staged", "head", "prior_run", "merge", "cherry_pick", "revert", "rebase_merge", "rebase_apply"])
def test_retry_refuses_changed_or_previously_used_worktree(failed_worktree, monkeypatch, isolated_worktrees, change):
    _, _, row = failed_worktree()
    cwd = Path(row["path"])
    if change in {"tracked", "staged"}:
        (cwd / "tracked.txt").write_bytes(b"human changed same path\n")
        if change == "staged":
            _git(cwd, "add", "tracked.txt")
    elif change == "untracked":
        (cwd / "new-human-file.txt").write_bytes(b"human new file")
    elif change == "head":
        _git(cwd, "-c", "user.name=Worktree test", "-c", "user.email=worktree@example.test",
             "-c", "commit.gpgsign=false", "commit", "--allow-empty", "-m", "Human advanced HEAD")
    elif change == "prior_run":
        _change_row(isolated_worktrees, row["worktree_id"], last_run_id="a-run-already-started")
    else:
        names = {"merge": "MERGE_HEAD", "cherry_pick": "CHERRY_PICK_HEAD", "revert": "REVERT_HEAD",
                 "rebase_merge": "rebase-merge", "rebase_apply": "rebase-apply"}
        path = Path(_git(cwd, "rev-parse", "--git-path", names[change]))
        if not path.is_absolute():
            path = cwd / path
        if change.startswith("rebase"):
            path.mkdir()
        else:
            path.write_text(row["base"]["sha"] + "\n", encoding="utf-8")

    def forbidden(*args, **kwargs):
        pytest.fail("Changed worktree must be refused before setup is executed")

    monkeypatch.setattr(worktree_setup, "_run_command", forbidden)
    with pytest.raises(worktrees.WorktreeError) as caught:
        worktrees.retry_setup(row["worktree_id"])
    assert caught.value.status_code == 409 and caught.value.worktree_id == row["worktree_id"]


def test_successful_and_detached_worktrees_cannot_retry_setup(make_repo, isolated_worktrees):
    project = _register(make_repo())
    healthy = worktrees.create_worktree(project["project_id"], branch="topic/healthy")
    detached = worktrees.create_worktree(project["project_id"], detached=True)
    _change_row(isolated_worktrees, detached["worktree_id"], state="setup_failed", setup={"status": "failed"})
    for row in (healthy, detached):
        with pytest.raises(worktrees.WorktreeError):
            worktrees.retry_setup(row["worktree_id"])


def test_setup_retry_lease_excludes_another_retry_and_run(failed_worktree, monkeypatch):
    _, _, row = failed_worktree()
    entered = threading.Event()
    finish = threading.Event()

    def blocked_step(argv, **kwargs):
        entered.set()
        assert finish.wait(60), "Test did not release setup barrier"
        return subprocess.CompletedProcess(argv, 0, "", "")

    monkeypatch.setattr(worktree_setup, "_run_command", blocked_step)
    with ThreadPoolExecutor(max_workers=1) as pool:
        retry = pool.submit(worktrees.retry_setup, row["worktree_id"])
        try:
            assert entered.wait(60)
            with pytest.raises(worktrees.WorktreeError):
                worktrees.acquire(row["worktree_id"], "competing-run")
            with pytest.raises(worktrees.WorktreeError):
                worktrees.retry_setup(row["worktree_id"])
        finally:
            finish.set()
        assert retry.result(timeout=180)["setup"]["status"] == "ok"


@pytest.mark.parametrize("state", ["creating", "active", "idle", "setup_failed"])
def test_every_nonready_setup_status_stays_closed_in_every_state(make_repo, isolated_worktrees, state):
    project = _register(make_repo())
    row = worktrees.create_worktree(project["project_id"], branch="topic/not-ready")
    wid = row["worktree_id"]
    statuses = [{}, {"status": None}, {"status": "pending"}, {"status": "failed"},
                {"status": "interrupted"}, {"status": "future_status"}, {"status": False},
                {"status": []}, {"status": {"ok": True}}]
    for setup in statuses:
        _change_row(isolated_worktrees, wid, state=state, setup=setup)
        with pytest.raises(worktrees.WorktreeError):
            worktrees.assert_ready(wid)
        with pytest.raises(worktrees.WorktreeError):
            worktrees.acquire(wid, "must-not-start")
    assert worktrees.get_worktree(wid).get("last_run_id") is None


class _Interrupted(BaseException):
    """실제 프로세스 종료 없이 종료 시점의 미완료 장부를 남기는 시험 신호다."""


@pytest.mark.parametrize("moment", ["before_first", "during_step", "between_steps", "before_success_commit"])
def test_interrupted_initial_setup_remains_closed_until_clean_retry(make_repo, monkeypatch, isolated_worktrees, moment):
    project = _register(make_repo(), setup=[_step(), _step()])
    calls = []

    def step(argv, **kwargs):
        calls.append(list(argv))
        if moment == "during_step" or (moment == "between_steps" and len(calls) == 2):
            raise _Interrupted()
        return subprocess.CompletedProcess(argv, 0, "", "")

    def checkpoint(phase, record, *, step=None):
        if moment == "before_first" and phase == "pending":
            raise _Interrupted()
        if moment == "between_steps" and phase == "after_step" and step == 1:
            raise _Interrupted()
        if moment == "before_success_commit" and phase == "before_success":
            raise _Interrupted()

    with monkeypatch.context() as patch:
        patch.setattr(worktree_setup, "_run_command", step)
        patch.setattr(worktree_setup, "_checkpoint", checkpoint)
        # 죽은 프로세스는 예외 정리문을 실행하지 못한다는 조건만 모사한다.
        patch.setattr(worktrees, "_fail", lambda *args, **kwargs: None)
        with pytest.raises(_Interrupted):
            worktrees.create_worktree(project["project_id"], branch="topic/interrupted")

    row, = worktrees.list_worktrees()
    wid = row["worktree_id"]
    assert row["state"] == "creating" and row["setup"]["status"] == "pending"
    with pytest.raises(worktrees.WorktreeError):
        worktrees.assert_ready(wid)
    with pytest.raises(worktrees.WorktreeError):
        worktrees.acquire(wid, "premature-run")
    with monkeypatch.context() as patch:
        patch.setattr(procinfo, "alive", lambda *args, **kwargs: False)
        worktrees.recover()
    recovered = worktrees.get_worktree(wid)
    assert recovered["state"] == "setup_failed" and recovered["setup"]["status"] == "interrupted"
    assert recovered.get("last_run_id") is None and not (isolated_worktrees / "runs").exists()
    with pytest.raises(worktrees.WorktreeError):
        worktrees.acquire(wid, "premature-run")
    monkeypatch.setattr(worktree_setup, "_run_command", lambda argv, **kwargs: subprocess.CompletedProcess(argv, 0, "", ""))
    assert worktrees.retry_setup(wid)["setup"]["status"] == "ok"
    worktrees.acquire(wid, "first-run-after-setup")
    worktrees.release(wid, "first-run-after-setup")


def test_interrupted_retry_records_pending_then_recovers_for_another_retry(failed_worktree, monkeypatch, isolated_worktrees):
    _, _, row = failed_worktree()
    wid = row["worktree_id"]

    def interrupt(argv, **kwargs):
        pending = worktrees.get_worktree(wid)
        assert pending["state"] == "setup_failed" and pending["setup"]["status"] == "pending"
        raise _Interrupted()

    with monkeypatch.context() as patch:
        patch.setattr(worktree_setup, "_run_command", interrupt)
        patch.setattr(worktrees, "_fail", lambda *args, **kwargs: None)
        with pytest.raises(_Interrupted):
            worktrees.retry_setup(wid)
    with pytest.raises(worktrees.WorktreeError):
        worktrees.acquire(wid, "premature-run")
    with monkeypatch.context() as patch:
        patch.setattr(procinfo, "alive", lambda *args, **kwargs: False)
        worktrees.recover()
    assert worktrees.get_worktree(wid)["setup"]["status"] == "interrupted"
    monkeypatch.setattr(worktree_setup, "_run_command", lambda argv, **kwargs: subprocess.CompletedProcess(argv, 0, "", ""))
    assert worktrees.retry_setup(wid)["setup"]["status"] == "ok"
    assert not (isolated_worktrees / "runs").exists()


def _leases(root):
    """임대 원장의 임대들. 다른 프로세스가 원자적으로 바꾸는 중이면 None 이고 다음 확인에서 다시 읽는다."""
    try:
        return json.loads((root / "config" / "worktree-leases.json").read_text(encoding="utf-8"))["leases"]
    except (OSError, ValueError):
        return None


def _setup_lease(root):
    """준비 명령을 기록한 임대 하나."""
    return next((lease for lease in (_leases(root) or {}).values() if "setup_process" in lease), None)


def _alive(process):
    return procinfo.alive(process["pid"], process["started_at"], process["platform"])


def _wait_until(check, what, timeout=60):
    deadline = time.monotonic() + timeout
    while not (value := check()):
        assert time.monotonic() < deadline, f"Timed out waiting for {what}"
        time.sleep(0.05)
    return value


def _end(process):
    """시험이 남긴 준비 프로세스만 신원을 확인한 뒤 끝낸다. POSIX 에서 그룹의 리더가 아니면 그 프로세스 하나만 끝낸다."""
    if _alive(process):
        if os.name == "nt":
            os.kill(process["pid"], signal.SIGTERM)
        else:
            try:
                os.killpg(process["pid"], signal.SIGKILL)
            except ProcessLookupError:
                os.kill(process["pid"], signal.SIGKILL)
        _wait_until(lambda: _alive(process) is False, "the leftover setup process to end", timeout=15)


def _spy_reclaims(monkeypatch):
    """회수 감사의 detail 목록. 실제 감사 기록도 그대로 남긴다."""
    reclaimed = []
    record = audit.record

    def observed(kind, summary, **kwargs):
        if kind == "worktree.lease_reclaimed":
            reclaimed.append(kwargs["detail"])
        return record(kind, summary, **kwargs)

    monkeypatch.setattr(audit, "record", observed)
    return reclaimed


def test_running_setup_command_is_recorded_in_its_lease(make_repo, tmp_path, isolated_worktrees):
    release = tmp_path / "release-setup"
    code = "import pathlib,sys,time\nwhile not pathlib.Path(sys.argv[1]).exists():\n    time.sleep(0.05)"
    project = _register(make_repo(), setup=[_step(code, str(release), timeout=120)])
    with ThreadPoolExecutor(max_workers=1) as pool:
        created = pool.submit(worktrees.create_worktree, project["project_id"], branch="topic/recorded-setup")
        try:
            lease = _wait_until(lambda: _setup_lease(isolated_worktrees), "the setup command record")
            process = lease["setup_process"]
            # 기록은 그 준비를 띄운 소유자의 임대에 있고, 신원이 지금 도는 자식과 맞는다.
            assert lease["owner"] == procinfo.self_identity("worktree") and lease["purpose"] == "setup"
            assert process["kind"] == "worktree_setup" and process["platform"] == sys.platform
            assert _alive(process) is True
            if os.name != "nt":
                assert os.getpgid(process["pid"]) == process["pid"]  # 새 세션의 리더라 그룹째 끝낼 수 있다
        finally:
            release.touch()
        row = created.result(timeout=180)
    assert row["setup"]["status"] == "ok" and row["state"] == "idle"
    assert _setup_lease(isolated_worktrees) is None


# 준비를 다시 시도하는 실제 소유자. `job` 은 전역 kill-on-close Job 에 들어가고, `unbound` 는 준비를 소유자에 묶지 않는다(Windows 에서
# POSIX 의 새 세션 리더처럼 소유자보다 오래 사는 준비를 만든다). 장벽 `<자리>:<n>` 은 그 자리의 n 번째 호출에서 신원을 표지 파일에 적고 멈춘다.
_OWNER = (
    "import json, sys, time\n"
    "from pathlib import Path\n"
    "from backend import _winexec, atomic_io, worktree_setup, worktrees\n"
    "wid, mode, hold, marker = sys.argv[1:5]\n"
    "if mode == 'job':\n"
    "    from backend import _winjob\n"
    "    assert _winjob.install(), 'Could not join a kill-on-close job'\n"
    "if mode == 'unbound':\n"
    "    worktree_setup._contain = lambda pid: _winexec.ProcessTree.attach(pid)\n"
    "if hold != 'none':\n"
    "    seam, wanted = hold.split(':')\n"
    "    original, identity, calls = getattr(worktree_setup, seam), worktree_setup._identity, []\n"
    "    def held(pid):\n"
    "        calls.append(pid)\n"
    "        if len(calls) == int(wanted):\n"
    "            atomic_io.write_text(Path(marker), json.dumps(identity(pid)))\n"
    "            time.sleep(600)\n"
    "        return original(pid)\n"
    "    setattr(worktree_setup, seam, held)\n"
    "worktrees.retry_setup(wid)\n"
)
_WINDOWS_ONLY = pytest.mark.skipif(os.name != "nt", reason="Windows 의 Job Object 경로다")


def _owner(wid, mode="plain", hold="none", marker="-"):
    child_env = {key: value for key, value in os.environ.items() if key != "NABLA_NO_JOB"}
    return subprocess.Popen([sys.executable, "-c", _OWNER, wid, mode, hold, str(marker)],
                            cwd=Path(worktrees.__file__).resolve().parents[1], env=child_env,
                            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)


def _stop_owner(owner):
    if owner.poll() is None:
        owner.kill()
    owner.wait(timeout=30)
    owner.stderr.close()


def _windows_group(process):
    """Windows 에는 프로세스 그룹이 없다. 기록된 리더 하나를 그 그룹으로 보고 실제 프로세스에 신호를 보낸다."""
    def signal_group(group, *, kill):
        assert group == process["pid"]
        if _alive(process) is not True:
            raise ProcessLookupError(group)
        if kill:
            os.kill(group, signal.SIGTERM)
    return signal_group


@pytest.mark.parametrize("model", [
    "posix",
    "unbound_alive",
    pytest.param("windows_job", marks=_WINDOWS_ONLY),
    pytest.param("windows_setup_job", marks=_WINDOWS_ONLY),
])
def test_setup_command_that_outlives_its_owner_never_overlaps_a_new_setup_or_run(failed_worktree, monkeypatch, isolated_worktrees, tmp_path, model):
    """정리문 없이 죽은 소유자(SIGKILL · TerminateProcess)의 준비 명령이 살아 있는 동안 임대를 넘기지 않는다.

    `posix` 는 신원이 맞는 고아 그룹을 끝내고 회수한다(Windows 에서는 소유자에 묶이지 않은 준비와 프로세스 그룹만 흉내 낸다).
    `unbound_alive` 는 그룹째 끝낼 수 없는 고아(Windows 기록의 판정)가 끝날 때까지 임대를 보존한다. `windows_job` 은 소유자의 전역
    kill-on-close Job 이, `windows_setup_job` 은 전역 Job 이 없을 때 준비마다의 kill-on-close 잡이 준비 트리를 소유자와 함께 끝낸 경우다.
    """
    ran = tmp_path / "setup-command-ran.txt"
    _, _, row = failed_worktree(setup=[_step(_WRITES_THEN_SLEEPS, str(ran), timeout=600)])
    wid = row["worktree_id"]
    owner = _owner(wid, {"windows_job": "job", "windows_setup_job": "plain"}.get(model, "unbound"))
    process = None
    try:
        deadline = time.monotonic() + 90
        while (lease := _setup_lease(isolated_worktrees)) is None:
            assert owner.poll() is None, owner.stderr.read().decode("utf-8", "replace")
            assert time.monotonic() < deadline, "The owner did not start its setup command"
            time.sleep(0.05)
        process = lease["setup_process"]
        # 기록은 명령이 돌기 전에 적힌다. 그 사이에 소유자를 끝내면 명령은 시작하지 않고 끝나므로(아래 시험) 돌기 시작한 것을 보고 끝낸다.
        _wait_until(ran.exists, "the setup command to run", timeout=30)
        assert _alive(process) is True
        owner.kill()
        owner.wait(timeout=30)
        if model.startswith("windows"):
            _wait_until(lambda: _alive(process) is False, "the setup command to end with its owner", timeout=30)
        else:
            time.sleep(0.5)
            assert _alive(process) is True, "The setup command should outlive an owner killed without cleanup"
        assert worktrees.get_worktree(wid)["setup"]["status"] == "pending"
        reclaimed = _spy_reclaims(monkeypatch)
        if model == "unbound_alive":
            monkeypatch.setattr(worktree_setup, "_POSIX_GROUPS", False)
            leases = (isolated_worktrees / "config" / "worktree-leases.json").read_bytes()
            worktrees.recover()
            with pytest.raises(worktrees.WorktreeError, match="already in use"):
                worktrees.retry_setup(wid)
            with pytest.raises(worktrees.WorktreeError, match="already in use"):
                worktrees.acquire(wid, "run-on-a-half-prepared-checkout")
            assert _alive(process) is True and reclaimed == []
            assert (isolated_worktrees / "config" / "worktree-leases.json").read_bytes() == leases
            _end(process)
        elif model == "posix":
            monkeypatch.setattr(worktree_setup, "_POSIX_GROUPS", True)
            if os.name == "nt":
                monkeypatch.setattr(worktree_setup, "_signal_group", _windows_group(process))
        worktrees.recover()
        assert _alive(process) is False
        assert reclaimed == [{"worktree_id": wid, "setup_process": "stopped" if model == "posix" else "exited"}]
        recovered = worktrees.get_worktree(wid)
        assert recovered["state"] == "setup_failed" and recovered["setup"]["status"] == "interrupted"
        assert _setup_lease(isolated_worktrees) is None
        with pytest.raises(worktrees.WorktreeError):
            worktrees.acquire(wid, "run-on-a-half-prepared-checkout")
        monkeypatch.setattr(worktree_setup, "_run_command", lambda argv, **kwargs: subprocess.CompletedProcess(argv, 0, "", ""))
        assert worktrees.retry_setup(wid)["setup"]["status"] == "ok"
    finally:
        _stop_owner(owner)
        if process is not None:
            _end(process)


_WRITES_THEN_SLEEPS = "import pathlib,sys,time\npathlib.Path(sys.argv[1]).write_text('ran')\ntime.sleep(300)"


@pytest.mark.parametrize("hold", ["_identity:1", "_identity:2", pytest.param("_contain:1", marks=_WINDOWS_ONLY)])
def test_owner_killed_before_recording_its_setup_command_never_lets_that_command_run(failed_worktree, monkeypatch, isolated_worktrees, tmp_path, hold):
    """준비를 띄운 뒤 그 신원을 임대에 적기 전에 정리문 없이 죽은 소유자. 그 준비는 등록 argv 를 한 번도 실행하지 않는다.

    장벽은 실제 소유자 프로세스 안에서 그 단계의 신원을 적기 직전(`_identity`)에 멈춘다. 첫 단계면 임대에 기록이 없고, 둘째
    단계면 앞 단계의 끝난 기록만 남는다. 어느 쪽이든 복구는 임대를 회수하고 다음 준비 · run 이 그 준비와 겹치지 않는다.
    Windows 의 `_contain` 은 kill-on-close 잡에 넣기도 전에 멈춘 경우다. 그 준비는 소유자보다 오래 남을 수 있지만 일시정지한 채다.
    """
    ran = tmp_path / "setup-command-ran.txt"
    command = _step(_WRITES_THEN_SLEEPS, str(ran), timeout=600)
    _, _, row = failed_worktree(setup=[_step(), command] if hold == "_identity:2" else [command])
    wid = row["worktree_id"]
    marker = tmp_path / "held-setup.json"
    owner = _owner(wid, "plain", hold, marker)
    child = None
    try:
        _wait_until(lambda: marker.exists() or owner.poll() is not None, "the owner to reach the barrier", timeout=90)
        assert owner.poll() is None, owner.stderr.read().decode("utf-8", "replace")
        child = json.loads(marker.read_text(encoding="utf-8"))
        assert _alive(child) is True
        lease, = _leases(isolated_worktrees).values()
        if hold == "_identity:2":
            # 앞 단계의 끝난 기록만 남았다. Windows 는 그 pid 를 곧바로 다시 줄 수 있어 신원 전체로 가른다.
            assert lease["setup_process"] != child and _alive(lease["setup_process"]) is False
        else:
            assert "setup_process" not in lease
        time.sleep(1.5)  # 기록 전에 argv 를 풀어 주는 구현이면 그 명령이 이 사이에 표지를 남긴다
        assert not ran.exists()
        owner.kill()
        owner.wait(timeout=30)
        if hold == "_contain:1":
            time.sleep(1.0)
            assert not ran.exists()
            _end(child)
        else:
            # POSIX 관문은 환경을 받지 못해 실행하지 않고 끝나고, Windows 는 소유자만 쥔 잡이 함께 끝낸다.
            _wait_until(lambda: _alive(child) is False, "the unrecorded setup process to end", timeout=30)
        reclaimed = _spy_reclaims(monkeypatch)
        worktrees.recover()
        assert reclaimed == [{"worktree_id": wid, **({"setup_process": "exited"} if hold == "_identity:2" else {})}]
        recovered = worktrees.get_worktree(wid)
        assert recovered["state"] == "setup_failed" and recovered["setup"]["status"] == "interrupted"
        assert _leases(isolated_worktrees) == {}
        with pytest.raises(worktrees.WorktreeError):
            worktrees.acquire(wid, "run-on-a-half-prepared-checkout")
        monkeypatch.setattr(worktree_setup, "_run_command", lambda argv, **kwargs: subprocess.CompletedProcess(argv, 0, "", ""))
        assert worktrees.retry_setup(wid)["setup"]["status"] == "ok"
        worktrees.acquire(wid, "first-run")
        worktrees.release(wid, "first-run")
        assert not ran.exists()
    finally:
        _stop_owner(owner)
        if child is not None:
            _end(child)


# 후손을 남기고 끝나는(또는 시간을 넘기는) 준비 단계. 후손은 자기 신원을 적고 기다렸다가 checkout 의 파일을 바꾼다.
_LEFTOVER = (
    "import os,pathlib,sys,time\n"
    "pid_file = pathlib.Path(sys.argv[1])\n"
    "pid_file.with_suffix('.tmp').write_text(str(os.getpid()))\n"
    "os.replace(pid_file.with_suffix('.tmp'), pid_file)\n"
    "time.sleep(float(sys.argv[2]))\n"
    "pathlib.Path('tracked.txt').write_text('changed by a leftover setup process\\n')\n"
)
_LEAVES_A_DESCENDANT = (
    "import pathlib,subprocess,sys,time\n"
    "subprocess.Popen([sys.executable, '-c', sys.argv[1], sys.argv[2], sys.argv[3]],\n"
    "                 stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)\n"
    "if sys.argv[4] == 'exit':\n"
    "    while not pathlib.Path(sys.argv[5]).exists():\n"
    "        time.sleep(0.05)\n"
    "else:\n"
    "    time.sleep(300)\n"
)


@pytest.mark.parametrize("ending", ["exit", "timeout"])
def test_setup_step_that_leaves_a_descendant_ends_it_before_the_worktree_is_released(make_repo, tmp_path, isolated_worktrees, ending):
    """준비 단계가 남긴 후손(입출력을 닫고 남는 자식)은 그 단계가 끝날 때(정상 종료 · 시간 초과) 함께 끝난다.

    성공 증거와 임대 해제는 그 뒤에 온다. 그래서 다음 run 임대를 받은 checkout 을 남은 준비 프로세스가 바꾸지 못한다.
    """
    pid_file, release = tmp_path / "leftover.pid", tmp_path / "release-setup"
    timeout = 8 if ending == "timeout" else 120
    delay = timeout + 2 if ending == "timeout" else 6
    project = _register(make_repo(), setup=[_step(_LEAVES_A_DESCENDANT, _LEFTOVER, str(pid_file), str(delay), ending,
                                                  str(release), timeout=timeout)])
    leftover = run = None
    try:
        with ThreadPoolExecutor(max_workers=1) as pool:
            created = pool.submit(worktrees.create_worktree, project["project_id"], branch="topic/leftover-" + ending)
            try:
                pid = int(_wait_until(lambda: pid_file.exists() and pid_file.read_text(), "the descendant to start"))
                leftover = {"pid": pid, "started_at": procinfo.started_at(pid), "platform": sys.platform}
                seen = time.monotonic()
                assert _alive(leftover) is True
            finally:
                release.touch()
            if ending == "exit":
                row = created.result(timeout=180)
            else:
                with pytest.raises(worktrees.WorktreeError, match="timed out") as caught:
                    created.result(timeout=180)
                row = worktrees.get_worktree(caught.value.worktree_id)
        # 단계가 끝났다고 적기 전에 후손이 이미 끝나 있다.
        assert _alive(leftover) is False
        assert _leases(isolated_worktrees) == {}
        if ending == "exit":
            assert row["setup"]["status"] == "ok" and row["state"] == "idle"
            run = worktrees.acquire(row["worktree_id"], "run-after-setup")
        else:
            assert row["state"] == "setup_failed" and row["setup"]["reason"] == "timeout"
        time.sleep(max(0.0, seen + delay + 1 - time.monotonic()))
        assert (Path(row["path"]) / "tracked.txt").read_bytes() == b"base content\n"
    finally:
        if run is not None:
            worktrees.release(run["worktree_id"], "run-after-setup")
        if leftover is not None:
            _end(leftover)


def _setup_reader(thread):
    """준비 명령의 출력을 읽는 스레드인가. 등록 argv 를 풀어 준 뒤에 띄운다."""
    target = getattr(thread, "_target", None)
    return getattr(target, "__module__", None) == worktree_setup.__name__ and "drain" in getattr(target, "__qualname__", "")


def _refusal(call):
    """거절 문구. 허용되면 None 이다."""
    try:
        call()
    except worktrees.WorktreeError as exc:
        return str(exc)
    return None


def _wait_quietly(check, timeout=60):
    """준비 안에서 기다린다. 단언을 올리면 준비 실패로 바뀌어 원인이 가려지므로 결과만 돌려준다."""
    deadline = time.monotonic() + timeout
    while not check() and time.monotonic() < deadline:
        time.sleep(0.05)
    return check()


_IN_USE = "Worktree is already in use by a run or setup operation"


@pytest.mark.parametrize("fault,reader", [("interrupt", 1), ("thread_start", 1), ("interrupt", 2)])
def test_interruption_after_the_setup_command_starts_ends_it_before_the_lease_is_released(failed_worktree, monkeypatch, isolated_worktrees, tmp_path, fault, reader):
    """등록 argv 를 풀어 준 뒤 출력 읽기 스레드를 띄우는 자리의 중단(SIGINT 의 KeyboardInterrupt)과 스레드 시작 실패.

    그 자리에서 다른 준비와 run 은 임대에 막힌다. 호출이 돌아올 때 그 명령은 이미 끝나 있고 임대는 그 뒤에야 놓인다. 그래서 다음
    준비와 run 이 그 명령과 겹치지 않는다(남았다면 지연 뒤 checkout 의 파일을 바꾼다). `reader=2` 는 첫 읽기 스레드가 이미 돈 경우다.
    """
    pid_file, delay = tmp_path / "setup-command.pid", 6
    _, project, row = failed_worktree(setup=[_step(_LEFTOVER, str(pid_file), str(delay), timeout=120)])
    wid = row["worktree_id"]
    start, readers, observed = threading.Thread.start, [], {}

    def faulty_start(thread):
        if _setup_reader(thread):
            readers.append(thread)
            if len(readers) == reader:
                # 등록 argv 는 이미 돈다. 기록된 신원(Windows venv 의 python 은 명령을 자식으로 띄우는 실행기다)과 명령 자신이 살아
                # 있고, 이 순간의 다른 준비 · run 은 막혀야 한다.
                pid = int(_wait_quietly(lambda: pid_file.exists() and pid_file.read_text()) or 0)
                observed["seen"] = time.monotonic()
                observed["command"] = {"pid": pid, "started_at": procinfo.started_at(pid), "platform": sys.platform}
                observed["process"] = (_setup_lease(isolated_worktrees) or {}).get("setup_process")
                observed["alive"] = [_alive(observed["command"]), observed["process"] and _alive(observed["process"])]
                observed["refusals"] = [_refusal(lambda: worktrees.retry_setup(wid)),
                                        _refusal(lambda: worktrees.acquire(wid, "run-during-setup"))]
                if fault == "interrupt":
                    raise KeyboardInterrupt
                raise RuntimeError("can't start new thread")
        return start(thread)

    try:
        with monkeypatch.context() as patch:
            patch.setattr(threading.Thread, "start", faulty_start)
            if fault == "interrupt":
                with pytest.raises(KeyboardInterrupt):
                    worktrees.retry_setup(wid)
            else:
                with pytest.raises(worktrees.WorktreeError, match="Could not run setup"):
                    worktrees.retry_setup(wid)
        process = observed["process"]
        assert observed["alive"] == [True, True]
        assert observed["refusals"] == [_IN_USE, _IN_USE]
        # 호출이 돌아왔을 때 그 명령과 그룹은 이미 끝났고, 그 뒤에야 임대가 놓였다.
        assert _alive(observed["command"]) is False and _alive(process) is False and worktree_setup.ended(process)
        assert _leases(isolated_worktrees) == {}
        failed = worktrees.get_worktree(wid)
        assert failed["state"] == "setup_failed"
        assert (failed["setup"]["status"], failed["setup"]["reason"]) == (
            ("interrupted", "setup_interrupted") if fault == "interrupt" else ("failed", "command_unavailable"))
        with pytest.raises(worktrees.WorktreeError):
            worktrees.acquire(wid, "run-on-a-half-prepared-checkout")
        projects.update_project(project["project_id"], {"setup": [_step()]})
        assert worktrees.retry_setup(wid)["setup"]["status"] == "ok"
        worktrees.acquire(wid, "run-after-setup")
        try:
            time.sleep(max(0.0, observed["seen"] + delay + 1 - time.monotonic()))
            assert (Path(row["path"]) / "tracked.txt").read_bytes() == b"base content\n"
        finally:
            worktrees.release(wid, "run-after-setup")
    finally:
        for key in ("command", "process"):
            if observed.get(key) and observed[key]["pid"]:
                _end(observed[key])


def test_setup_whose_cleanup_is_interrupted_keeps_its_lease_until_its_command_has_ended(failed_worktree, monkeypatch, isolated_worktrees, tmp_path):
    """중단을 정리하는 동안 다시 중단돼(두 번째 Ctrl+C) 준비 명령이 살아 남은 경우. 그 명령의 기록이 든 임대를 놓지 않는다.

    소유자가 살아 있는 동안에는 다른 준비 · run · 복구가 그 임대를 넘기지 않는다. 소유자가 끝나면 OS 가 그 잡을 닫고, POSIX 에서는 복구가
    신원을 확인해 그룹을 끝낸다. 시험은 남은 정리를 돌리고 소유자를 끝난 것으로 보아 흉내 낸다. 그 뒤 복구가 명령이 끝났다고 확인하고서
    회수하고 다음 준비와 run 이 이어진다.
    """
    ran = tmp_path / "setup-command-ran.txt"
    _, project, row = failed_worktree(setup=[_step(_WRITES_THEN_SLEEPS, str(ran), timeout=600)])
    wid = row["worktree_id"]
    start, finish = threading.Thread.start, worktree_setup._Launch.finish
    held, process = [], None

    def interrupted_start(thread):
        if _setup_reader(thread):
            _wait_quietly(ran.exists)
            raise KeyboardInterrupt
        return start(thread)

    def interrupted_cleanup(launch):
        held.append(launch)
        raise KeyboardInterrupt  # 정리를 시작하자마자 온 두 번째 중단

    try:
        with monkeypatch.context() as patch:
            patch.setattr(threading.Thread, "start", interrupted_start)
            patch.setattr(worktree_setup._Launch, "finish", interrupted_cleanup)
            with pytest.raises(KeyboardInterrupt):
                worktrees.retry_setup(wid)
        launch, = held
        lease, = _leases(isolated_worktrees).values()
        process = lease["setup_process"]
        assert process["pid"] == launch.proc.pid and _alive(process) is True and ran.exists()
        failed = worktrees.get_worktree(wid)
        assert failed["state"] == "setup_failed" and failed["setup"]["status"] == "interrupted"
        leases = (isolated_worktrees / "config" / "worktree-leases.json").read_bytes()
        reclaimed = _spy_reclaims(monkeypatch)
        worktrees.recover()
        assert _refusal(lambda: worktrees.retry_setup(wid)) == _IN_USE
        assert _refusal(lambda: worktrees.acquire(wid, "run-on-a-half-prepared-checkout")) == _IN_USE
        with pytest.raises(worktrees.WorktreeError):
            worktrees.assert_ready(wid)
        assert reclaimed == [] and _alive(process) is True
        assert (isolated_worktrees / "config" / "worktree-leases.json").read_bytes() == leases
        # 정리는 한 번만 돈다. 거둔 리더의 번호는 다른 프로세스에 다시 주어질 수 있다.
        assert finish(held.pop()) is True and _alive(process) is False
        alive = procinfo.alive
        with monkeypatch.context() as patch:
            patch.setattr(procinfo, "alive", lambda pid, started, platform=None: False if pid == os.getpid() else alive(pid, started, platform))
            worktrees.recover()
        assert reclaimed == [{"worktree_id": wid, "setup_process": "exited"}]
        recovered = worktrees.get_worktree(wid)
        assert recovered["state"] == "setup_failed" and recovered["setup"]["status"] == "interrupted"
        assert _leases(isolated_worktrees) == {}
        projects.update_project(project["project_id"], {"setup": [_step()]})
        assert worktrees.retry_setup(wid)["setup"]["status"] == "ok"
        worktrees.acquire(wid, "first-run")
        worktrees.release(wid, "first-run")
    finally:
        for launch in held:
            finish(launch)
        if process is not None:
            _end(process)


@pytest.mark.parametrize("case,leader,outcome,signals", [
    ("unknown_identity", None, "running", []),
    ("group_without_leader", False, "running", ["probe"]),
    ("number_reused", False, "exited", ["probe"]),
    ("group_gone", False, "exited", ["probe"]),
    ("kill_refused", True, "running", ["kill"]),
    ("killed_group_vanishes", True, "stopped", ["kill", "probe"]),
    ("killed_group_lingers", True, "running", ["kill", "probe"]),
    ("windows_running", True, "running", []),
    ("windows_exited", False, "exited", []),
])
def test_stop_orphan_ends_only_a_confirmed_setup_group(monkeypatch, case, leader, outcome, signals):
    process = {"pid": 4242, "started_at": 12.5, "kind": "worktree_setup", "platform": sys.platform}
    sent = []

    def signal_group(group, *, kill):
        assert group == 4242
        sent.append("kill" if kill else "probe")
        if kill and case == "kill_refused":
            raise PermissionError(group)
        if not kill and case in {"group_gone", "killed_group_vanishes"}:
            raise ProcessLookupError(group)

    monkeypatch.setattr(procinfo, "alive", lambda pid, started, platform: leader)
    # 리더가 끝난 번호를 지금 다른 프로세스가 쓰는지(재사용)만 가른다.
    monkeypatch.setattr(procinfo, "started_at", lambda pid: 99.0 if case == "number_reused" else None)
    monkeypatch.setattr(worktree_setup, "_signal_group", signal_group)
    monkeypatch.setattr(worktree_setup, "_POSIX_GROUPS", not case.startswith("windows"))
    monkeypatch.setattr(worktree_setup, "_ORPHAN_GRACE_S", 0.2)
    # `ended` 는 신호 없이 같은 판정을 한다(`_fail` 이 임대를 놓는 조건). 끝내야 하는 리더는 끝난 것이 아니다.
    assert worktree_setup.ended(None) is True
    assert worktree_setup.ended(process) is (outcome == "exited") and "kill" not in sent
    sent.clear()
    assert worktree_setup.stop_orphan(None) == "exited"
    assert worktree_setup.stop_orphan(process) == outcome
    assert sorted(set(sent), key=sent.index) == signals
    if case == "killed_group_lingers":
        assert sent.count("probe") > 1


def test_setup_command_whose_record_cannot_be_written_is_stopped(make_repo, monkeypatch, isolated_worktrees, tmp_path):
    ran = tmp_path / "setup-command-ran.txt"
    project = _register(make_repo(), setup=[_step(_WRITES_THEN_SLEEPS, str(ran), timeout=120)])
    write_json = atomic_io.write_json
    refused = []

    def refuse_setup_record(path, doc, *args, **kwargs):
        recorded = ([lease["setup_process"] for lease in doc["leases"].values() if "setup_process" in lease]
                    if Path(path).name == "worktree-leases.json" else [])
        if recorded:
            refused.extend(recorded)
            raise OSError("Artificial lease write failure")
        return write_json(path, doc, *args, **kwargs)

    monkeypatch.setattr(atomic_io, "write_json", refuse_setup_record)
    with pytest.raises(worktrees.WorktreeError) as caught:
        worktrees.create_worktree(project["project_id"], branch="topic/unrecorded-setup")
    process, = refused
    # 복구가 알아볼 기록이 없는 자식은 등록 argv 를 시작하지 못한 채 띄운 자리에서 끝난다.
    assert _alive(process) is False and not ran.exists()
    row = worktrees.get_worktree(caught.value.worktree_id)
    assert row["state"] == "setup_failed" and row["setup"]["reason"] == "command_unavailable"
    assert _setup_lease(isolated_worktrees) is None


def test_setup_command_that_cannot_start_is_unavailable(make_repo, tmp_path, isolated_worktrees):
    """POSIX 에서는 관문의 exec 실패가, Windows 에서는 띄우기 실패가 같은 `command_unavailable` 로 끝난다."""
    missing = tmp_path / "missing-tool" / ("tool.exe" if os.name == "nt" else "tool")
    project = _register(make_repo(), setup=[{"argv": [str(missing), "--version"], "timeout_s": 30}])
    with pytest.raises(worktrees.WorktreeError, match="Could not run setup") as caught:
        worktrees.create_worktree(project["project_id"], branch="topic/missing-tool")
    row = worktrees.get_worktree(caught.value.worktree_id)
    assert row["state"] == "setup_failed" and row["setup"]["reason"] == "command_unavailable"
    assert _leases(isolated_worktrees) == {}


@pytest.mark.parametrize("confirmed", [True, False])
def test_setup_whose_leftovers_cannot_be_confirmed_ended_is_never_prepared_again(make_repo, monkeypatch, isolated_worktrees, confirmed):
    """남은 준비 프로세스를 끝냈다고 확인하지 못한 checkout 은 실패로 닫고, 같은 자리의 재준비와 run 을 모두 거절한다.

    기록된 신원으로도 끝났다고 확인하지 못하면(`confirmed=False`) 임대까지 남는다. 소유자가 끝난 뒤 복구가 그 임대를 거둬도 실패
    사유는 그대로라 다시 준비하지 않는다.
    """
    project = _register(make_repo(), setup=[_step()])
    stop = worktree_setup._Launch.stop
    # 트리는 실제로 끝내되 확인만 얻지 못한 경우(끝나지 않는 커널 대기 · 거둘 수 없는 구성원)를 만든다.
    monkeypatch.setattr(worktree_setup._Launch, "stop", lambda self: stop(self) and False)
    if not confirmed:
        monkeypatch.setattr(worktree_setup, "ended", lambda process: False)
    with pytest.raises(worktrees.WorktreeError, match="did not stop cleanly") as caught:
        worktrees.create_worktree(project["project_id"], branch="topic/unconfirmed-leftovers")
    wid = caught.value.worktree_id
    row = worktrees.get_worktree(wid)
    assert row["state"] == "setup_failed"
    assert row["setup"]["status"] == "failed" and row["setup"]["reason"] == "leftover_processes" and row["setup"]["step"] == 1
    if not confirmed:
        lease, = _leases(isolated_worktrees).values()
        assert lease["purpose"] == "setup" and "setup_process" in lease
        assert _refusal(lambda: worktrees.acquire(wid, "run-on-a-half-prepared-checkout")) == _IN_USE
        with monkeypatch.context() as patch:
            patch.setattr(procinfo, "alive", lambda *args, **kwargs: False)
            worktrees.recover()
        assert worktrees.get_worktree(wid)["setup"]["reason"] == "leftover_processes"
    assert _leases(isolated_worktrees) == {}

    def forbidden(*args, **kwargs):
        pytest.fail("A checkout with unconfirmed setup processes must not be prepared again")

    monkeypatch.setattr(worktree_setup, "_run_command", forbidden)
    with pytest.raises(worktrees.WorktreeError, match="create a new worktree"):
        worktrees.retry_setup(wid)
    with pytest.raises(worktrees.WorktreeError):
        worktrees.acquire(wid, "run-on-a-half-prepared-checkout")
    assert _leases(isolated_worktrees) == {}
