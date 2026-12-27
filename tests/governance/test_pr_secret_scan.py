"""PR 비밀 검사(`scripts/pr_secret_scan.py`)가 머지 커밋에서만 생긴 비밀까지 보는가 — 지어낸 레포로 잰다.

gitleaks 는 `git log -p -U0 <--log-opts>` 를 읽는데, 머지 옵션이 없으면 git 은 머지 커밋의 diff 를 내지 않아 충돌을 풀며 넣은 비밀이 검사를 비켜 갔다.
여기서는 gitleaks 가 읽을 바로 그 patch 를 git 으로 뽑아, 충돌 해결과 깨끗한 머지에 얹은 새 파일의 토큰이 그 머지 커밋의 더한 줄로 실리고 main 에
이미 있던 토큰은 실리지 않는지 본다(그래야 main 을 합쳐 온 PR 이 main 의 내용 때문에 빨개지지 않는다). 고정판 gitleaks 의 읽기 자체는 oss-guards.yml 이
PR 마다 같은 지어낸 레포로 먼저 재고(자체 시험), 이 기계에 gitleaks 가 있으면 여기서도 돈다. 토큰은 실행할 때 지어 이 파일에 토큰 꼴의 글자가 없다.
설정은 PR 트리가 아니라 base 가지의 `.gitleaks.toml` 이다. PR 이 그 파일을 넓히거나 `.gitleaksignore` 를 더해 자기 검사를 초록으로 만들지
못하는지, 새로 단 `gitleaks:allow` 줄이 `경로:줄` 로만 찍히는지도 지어낸 레포로 잰다.
"""
from __future__ import annotations

import shutil
import hashlib
import json
import subprocess

import pytest

from _paths import REPO_ROOT
from scripts import pr_secret_scan as scan

# PR 이 base 의 설정에 더하는 경로 허용 - 그 경로에 둔 토큰을 PR 자신의 설정으로는 못 보게 된다
WIDENING = '\n[[allowlists]]\ndescription = "widened by the pull request"\npaths = ["^leak[.]txt$"]\n'


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    root = tmp_path_factory.mktemp("secret-scan")
    env = scan.hermetic_env(root)
    return scan.build_sample(root, env), env


def _patch(sample, env, opts: str) -> str:
    """gitleaks 와 같은 꼴 — `git log -p -U0` 뒤에 --log-opts 를 빈칸으로 잘라 붙인다."""
    return subprocess.run(["git", "log", "-p", "-U0", *opts.split(" ")], cwd=sample.root, env=env, capture_output=True, text=True, check=True).stdout


def _commits_adding(patch: str, token: str) -> set[str]:
    commits, current = set(), None
    for line in patch.splitlines():
        if line.startswith("commit "):
            current = line.split()[1]
        elif line.startswith("+") and not line.startswith("+++") and token in line:
            commits.add(current)
    return commits


def _repo(tmp_path, name: str, base_files: dict[str, str]):
    """`main` 에 base_files 를 둔 지어낸 레포와 그 위의 `pr` 가지 - (repo, env, commit). commit(files) 는 pr 에 커밋하고 SHA 를 낸다."""
    env = scan.hermetic_env(tmp_path)
    repo = tmp_path / name
    subprocess.run(["git", "init", "-q", "--initial-branch=main", str(repo)], env=env, capture_output=True, check=True)

    def commit(files: dict[str, str]) -> str:
        for path, text in files.items():
            (repo / path).parent.mkdir(parents=True, exist_ok=True)
            (repo / path).write_bytes(text.encode("utf-8"))
        subprocess.run(["git", "add", *files], cwd=repo, env=env, capture_output=True, check=True)
        subprocess.run(["git", "commit", "-q", "-m", "change"], cwd=repo, env=env, capture_output=True, check=True)
        return subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo, env=env, capture_output=True, text=True, check=True).stdout.strip()

    commit({"README.md": "sample\n", **base_files})
    subprocess.run(["git", "checkout", "-q", "-b", "pr"], cwd=repo, env=env, capture_output=True, check=True)
    return repo, env, commit


def _widening_pr(tmp_path):
    """base(main) 에는 레포의 `.gitleaks.toml`, PR 은 그 파일에 `leak.txt` 경로 허용을 더하고 그 파일에 토큰을 넣는다 - (repo, env, head)."""
    config = (REPO_ROOT / ".gitleaks.toml").read_bytes().decode("utf-8")
    repo, env, commit = _repo(tmp_path, "widen", {".gitleaks.toml": config})
    head = commit({".gitleaks.toml": config + WIDENING, "leak.txt": f'token = "{scan._token()}"\n'})
    return repo, env, head


def test_the_scan_reads_the_pull_requests_range_with_merge_diffs_and_redacts():
    assert scan.log_opts("origin/main", "abc123") == "--diff-merges=remerge origin/main..abc123"
    assert scan.gitleaks_command("gitleaks.exe", "origin/main", "abc123", "base.toml") == [
        "gitleaks.exe", "git", "--log-opts=--diff-merges=remerge origin/main..abc123", "--config", "base.toml",
        "--redact", "--no-banner", "--no-color", "--verbose", "."]


def _public_name_sample(tmp_path, monkeypatch):
    repo, env, commit = _repo(tmp_path, "public-name", {"app.txt": "sample\n"})
    public = "PUBLIC_ENVIRONMENT_VARIABLE_NAME"
    first = commit({"names.txt": public + "\n"})
    fixed = commit({"names.txt": "constructed at runtime\n"})
    finding = {"Commit": first, "File": "names.txt", "RuleID": "generic-api-key", "StartLine": 1, "EndLine": 1}
    monkeypatch.setattr(scan, "PUBLIC_NAME_FINDING", dict(finding))
    monkeypatch.setattr(scan, "PUBLIC_NAME_BLOB", hashlib.sha256((public + "\n").encode()).hexdigest())
    monkeypatch.setattr(scan, "PUBLIC_NAME_FIX", fixed)
    finding["Fingerprint"] = f"{first}:names.txt:generic-api-key:1"
    return repo, env, first, fixed, finding


def test_a_historical_public_name_requires_its_exact_source_and_a_landed_fix(tmp_path, monkeypatch):
    repo, env, first, fixed, finding = _public_name_sample(tmp_path, monkeypatch)
    assert scan.known_public_name(finding, repo, fixed, env)
    assert not scan.known_public_name(finding, repo, first, env)
    for key, value in {"Commit": "0" * 40, "File": "other.txt", "RuleID": "github-pat", "StartLine": 2,
                       "EndLine": 2, "Fingerprint": "another-finding"}.items():
        assert not scan.known_public_name({**finding, key: value}, repo, fixed, env)
    monkeypatch.setattr(scan, "PUBLIC_NAME_BLOB", "0" * 64)
    assert not scan.known_public_name(finding, repo, fixed, env)


def test_a_public_name_classification_keeps_other_findings_red(tmp_path, monkeypatch, capsys):
    repo, env, first, fixed, finding = _public_name_sample(tmp_path, monkeypatch)
    real_run = subprocess.run
    reported = [finding]

    def engine(command, **kwargs):
        if command[0] != "sample-gitleaks":
            return real_run(command, **kwargs)
        report = next(arg.split("=", 1)[1] for arg in command if arg.startswith("--report-path="))
        from pathlib import Path
        Path(report).write_text(json.dumps(reported), encoding="utf-8")
        assert "--redact" in command
        return subprocess.CompletedProcess(command, 1)

    monkeypatch.setattr(subprocess, "run", engine)
    assert scan.scan("sample-gitleaks", repo, "main", fixed, tmp_path / "unused.toml", env) == 0
    assert "verified historical public environment-variable name" in capsys.readouterr().out
    reported.append({**finding, "Fingerprint": "different-finding"})
    assert scan.scan("sample-gitleaks", repo, "main", fixed, tmp_path / "unused.toml", env) == 1
    reported.clear()
    assert scan.scan("sample-gitleaks", repo, "main", fixed, tmp_path / "unused.toml", env) == 1


def test_the_historical_test_fixture_requires_its_exact_source_and_a_landed_fix(tmp_path, monkeypatch, capsys):
    repo, env, commit = _repo(tmp_path, "handed-fixture", {"app.txt": "sample\n"})
    first_text = "made_up_test_value\n"
    first = commit({"progress.py": first_text})
    fixed = commit({"progress.py": "made_up_fixture_value\n"})
    finding = {"Commit": first, "File": "progress.py", "RuleID": "generic-api-key", "StartLine": 1, "EndLine": 1}
    monkeypatch.setattr(scan, "TEST_FIXTURE_FINDING", dict(finding))
    monkeypatch.setattr(scan, "TEST_FIXTURE_BLOB", hashlib.sha256(first_text.encode()).hexdigest())
    monkeypatch.setattr(scan, "TEST_FIXTURE_FIX", fixed)
    finding["Fingerprint"] = f"{first}:progress.py:generic-api-key:1"
    assert scan.known_test_fixture(finding, repo, fixed, env)
    assert not scan.known_test_fixture(finding, repo, first, env)
    for key, value in {"Commit": "0" * 40, "File": "other.py", "RuleID": "github-pat", "StartLine": 2,
                       "EndLine": 2, "Fingerprint": "another-finding"}.items():
        assert not scan.known_test_fixture({**finding, key: value}, repo, fixed, env)
    real_run = subprocess.run

    def engine(command, **kwargs):
        if command[0] != "sample-gitleaks":
            return real_run(command, **kwargs)
        report = next(arg.split("=", 1)[1] for arg in command if arg.startswith("--report-path="))
        from pathlib import Path
        Path(report).write_text(json.dumps([finding]), encoding="utf-8")
        return subprocess.CompletedProcess(command, 1)

    monkeypatch.setattr(subprocess, "run", engine)
    assert scan.scan("sample-gitleaks", repo, "main", fixed, tmp_path / "unused.toml", env) == 0
    assert "verified historical made-up test value" in capsys.readouterr().out
    monkeypatch.setattr(scan, "TEST_FIXTURE_BLOB", "0" * 64)
    assert not scan.known_test_fixture(finding, repo, fixed, env)
    assert scan.scan("sample-gitleaks", repo, "main", fixed, tmp_path / "unused.toml", env) == 1


def test_the_config_comes_from_the_base_branch_not_the_pull_request(tmp_path):
    """PR 이 `.gitleaks.toml` 을 넓혀도 검사가 넘기는 설정은 base 의 것이다. base 에 설정이 없으면 기본 규칙만 쓰는 설정이다(PR 이 그 자리에
    새로 둔 파일을 gitleaks 가 스스로 찾아 읽지 않게)."""
    repo, env, head = _widening_pr(tmp_path)
    assert scan.base_config(repo, "main", env) == (REPO_ROOT / ".gitleaks.toml").read_bytes()
    assert WIDENING.encode() not in scan.base_config(repo, "main", env)
    assert WIDENING.encode() in subprocess.run(["git", "show", f"{head}:.gitleaks.toml"], cwd=repo, env=env, capture_output=True, check=True).stdout
    bare, bare_env, bare_commit = _repo(tmp_path, "bare", {})
    bare_commit({".gitleaks.toml": "[extend]\nuseDefault = true\n" + WIDENING})
    assert scan.base_config(bare, "main", bare_env) == scan.DEFAULT_CONFIG == b"[extend]\nuseDefault = true\n"
    with pytest.raises(RuntimeError):
        scan.base_config(repo, "no-such-branch", env)


def test_secrets_added_only_by_merge_commits_reach_the_patch_gitleaks_reads(built):
    """충돌 해결의 토큰과 머지에 얹은 새 파일의 토큰이 각자 자기 머지 커밋의 더한 줄로 실린다. main 에 이미 있던 토큰은 어디에도 없다."""
    sample, env = built
    patch = _patch(sample, env, scan.log_opts(sample.base, sample.head))
    resolution, added = _commits_adding(patch, sample.tokens["resolution"]), _commits_adding(patch, sample.tokens["added"])
    assert len(resolution) == 1 and len(added) == 1 and resolution | added == set(sample.merges)
    assert sample.tokens["on_base"] not in patch
    assert scan.octopus_merges(sample.root, sample.base, sample.head, env) == []


@pytest.mark.parametrize(("merge_diffs", "sees_merges", "rereads_base"), [
    ("", False, False),                                   # 예전 옵션 — 머지 커밋의 diff 가 없다(리뷰 P1)
    ("--diff-merges=first-parent", True, True),           # 머지는 보지만, main 을 합쳐 온 머지가 main 에 이미 있던 토큰을 PR 의 것으로 다시 싣는다
    (scan.MERGE_DIFFS, True, False),
])
def test_only_remerge_sees_merge_secrets_without_rereading_the_base_branch(built, merge_diffs, sees_merges, rereads_base):
    sample, env = built
    patch = _patch(sample, env, f"{merge_diffs} {sample.base}..{sample.head}".strip())
    assert (sample.tokens["resolution"] in patch and sample.tokens["added"] in patch) is sees_merges
    assert (sample.tokens["on_base"] in patch) is rereads_base


def test_an_octopus_merge_is_refused_before_gitleaks_runs(tmp_path, capsys):
    """remerge diff 는 부모 셋 이상인 머지를 건너뛴다 — 그런 머지가 범위에 있으면 검사 없이 빨갛다(없는 gitleaks 경로를 부르면 시험이 깨진다)."""
    env = scan.hermetic_env(tmp_path)
    repo = tmp_path / "octopus"
    subprocess.run(["git", "init", "-q", "--initial-branch=main", str(repo)], env=env, capture_output=True, check=True)

    def git(*args: str) -> str:
        return subprocess.run(["git", *args], cwd=repo, env=env, capture_output=True, text=True, check=True).stdout.strip()

    def commit(name: str) -> None:
        (repo / f"{name}.txt").write_bytes(f"{name}\n".encode())
        git("add", f"{name}.txt")
        git("commit", "-q", "-m", name)

    commit("start")
    for branch in ("x", "y", "pr"):
        git("checkout", "-q", "-b", branch, "main")
        commit(branch)
    git("merge", "-q", "--no-edit", "x", "y")
    head = git("rev-parse", "HEAD")
    assert scan.scan(str(tmp_path / "gitleaks-is-never-called.exe"), repo, "main", head, tmp_path / "unused.toml", env) == 1
    assert f"error: {head} merges three or more parents" in capsys.readouterr().out


def test_a_gitleaks_ignore_file_the_pull_request_adds_is_refused_before_gitleaks_runs(tmp_path, capsys):
    """gitleaks 는 체크아웃의 `.gitleaksignore` 에 적힌 발견을 `--config` 와 상관없이 뺀다 - PR 이 더하거나 고친 그 파일은 어느 깊이든
    그것만으로 빨갛다(없는 gitleaks 경로를 부르면 시험이 깨진다)."""
    repo, env, commit = _repo(tmp_path, "ignore", {"app.txt": "app\n"})
    head = commit({".gitleaksignore": "0123456789abcdef:leak.txt:generic-api-key:1\n", "sub/.gitleaksignore": "x\n"})
    assert scan.added_ignore_files(repo, "main", head, env) == [".gitleaksignore", "sub/.gitleaksignore"]
    assert scan.scan(str(tmp_path / "gitleaks-is-never-called.exe"), repo, "main", head, tmp_path / "unused.toml", env) == 1
    out = capsys.readouterr().out
    assert "error: .gitleaksignore: this pull request adds or changes a gitleaks ignore file" in out
    assert "error: sub/.gitleaksignore:" in out
    changed = commit({".gitleaksignore": "0123456789abcdef:leak.txt:generic-api-key:2\n"})
    assert scan.added_ignore_files(repo, "main", changed, env) == [".gitleaksignore", "sub/.gitleaksignore"]   # 고쳐도 그대로 빨갛다
    assert scan.added_ignore_files(repo, changed, changed, env) == []


def test_new_gitleaks_allow_lines_are_listed_by_path_and_line_only(tmp_path):
    """PR 이 새로 단 `gitleaks:allow` 줄은 검사에서 빠진다 - 그 줄을 PR 끝 트리의 `경로:줄` 로만 내고 줄의 글은 내지 않는다. base 에 이미
    있던 줄은 세지 않는다."""
    repo, env, commit = _repo(tmp_path, "allow", {"keep.py": "a = 1  # gitleaks:allow already on the base branch\nb = 2\nc = 3\n"})
    head = commit({"keep.py": "a = 1  # gitleaks:allow already on the base branch\nb = 2\nnew = 'made up'  # gitleaks:allow spec vector\nc = 3\n",
                   "dir/new file.py": "x = 1\ny = 'made up'  # gitleaks:allow reason\n"})
    listed = scan.new_allow_lines(repo, "main", head, env)
    assert listed == ["dir/new file.py:2", "keep.py:3"]
    assert not any("made up" in place or "reason" in place for place in listed)


def test_the_self_test_and_the_scan_use_the_same_base_config(monkeypatch, capsys):
    """`main` 은 base 가지의 설정을 한 번 꺼내 자체 시험과 검사에 같은 파일로 넘긴다."""
    seen = []
    base_bytes = scan.DEFAULT_CONFIG + b"# the base branch's config\n"
    monkeypatch.setattr(scan, "base_config", lambda repo, base, env=None: base_bytes if base == "origin/dev" else pytest.fail(base))
    monkeypatch.setattr(scan, "self_test", lambda gitleaks, config: seen.append(("self-test", config, config.read_bytes())) or [])
    monkeypatch.setattr(scan, "scan", lambda gitleaks, repo, base, head, config, env=None: seen.append(("scan", config, config.read_bytes())) or 0)
    assert scan.main(["--gitleaks", "gitleaks.exe", "--base", "origin/dev", "--head", "abc123"]) == 0
    assert [(step, data) for step, _, data in seen] == [("self-test", base_bytes), ("scan", base_bytes)] and seen[0][1] == seen[1][1]
    assert "gitleaks config: .gitleaks.toml from origin/dev" in capsys.readouterr().out


def test_a_failed_self_test_stops_before_the_scan(monkeypatch, capsys):
    monkeypatch.setattr(scan, "base_config", lambda repo, base, env=None: scan.DEFAULT_CONFIG)
    monkeypatch.setattr(scan, "self_test", lambda gitleaks, config: ["gitleaks reported commits [], expected exactly the two merge commits"])
    monkeypatch.setattr(scan, "scan", lambda *args, **kwargs: pytest.fail("the scan ran after a failed self-test"))
    assert scan.main(["--gitleaks", "gitleaks.exe", "--base", "origin/main", "--head", "abc123"]) == 2
    assert "error: self-test: gitleaks reported commits []" in capsys.readouterr().out
    with pytest.raises(SystemExit):
        scan.main(["--gitleaks", "gitleaks.exe"])                          # 범위 없이는 --self-test 만


def test_the_installed_gitleaks_reports_exactly_the_merge_only_secrets():
    gitleaks = shutil.which("gitleaks")
    if not gitleaks:
        pytest.skip("gitleaks is not installed here; oss-guards.yml runs this self-test with the pinned release on every pull request")
    assert scan.self_test(gitleaks) == []


def test_a_pull_request_that_widens_the_config_and_adds_a_token_stays_red(tmp_path):
    """실제 gitleaks 로: PR 자신의 설정으로 돌리면 넓힌 허용이 토큰을 가려 0 이고(우회가 실제로 된다는 대조), 검사는 base 의 설정으로 1 이다."""
    gitleaks = shutil.which("gitleaks")
    if not gitleaks:
        pytest.skip("gitleaks is not installed here; put the pinned release on PATH to run the bypass check")
    repo, env, head = _widening_pr(tmp_path)
    own = subprocess.run([gitleaks, "git", f"--log-opts={scan.log_opts('main', head)}", *scan.GITLEAKS_FLAGS, "."], cwd=repo, env=env,
                         capture_output=True, text=True)
    assert own.returncode == 0, "the pull request's own config should hide the token, or this sample does not test the bypass"
    assert scan.main(["--gitleaks", gitleaks, "--base", "main", "--head", head, "--repo", str(repo)]) == 1
