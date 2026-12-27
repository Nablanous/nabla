"""이 PR 이 더한 내용만 gitleaks 로 본다 — `.github/workflows/oss-guards.yml` 이 판과 SHA-256 을 맞춘 gitleaks 를 받은 뒤 부른다.

    python scripts/pr_secret_scan.py --gitleaks <gitleaks.exe> --base origin/main --head <PR 끝 SHA>   # 자체 시험 뒤 PR 검사
    python scripts/pr_secret_scan.py --gitleaks <gitleaks.exe> --self-test                            # 자체 시험만(판을 올릴 때)

범위는 `<base>..<head>` 다 — base 브랜치에 이미 있는 커밋은 보지 않는다(공개 레포는 새 이력으로 시작한다). 머지 커밋은 **remerge diff** 로 본다
(`git log --diff-merges=remerge`): 두 부모를 git 이 다시 자동으로 합친 결과와 실제 머지의 차이, 곧 충돌 해결과 머지에 얹은 손질만 나온다.
  - gitleaks 는 `git log -p -U0 <--log-opts>` 를 읽는데, 머지 옵션이 없으면 git 은 머지 커밋의 diff 를 내지 않는다 — 충돌을 풀며 넣은 비밀이 검사를 비켜 갔다.
  - `--diff-merges=first-parent` 는 그것을 보지만, main 을 합쳐 오는 머지마다 그 사이 main 의 변경 전부가 첫 부모와의 diff 에 실려 이미 main 에 있던
    내용 때문에 PR 이 빨개진다(2026-10-28 고정판으로 지어낸 레포에서 확인). remerge 에서는 깨끗하게 합쳐진 머지의 diff 가 비어 있다.
  - remerge 는 문어발 머지(부모 셋 이상)를 건너뛴다(git 이 경고만 낸다). 그래서 범위에 그런 머지가 있으면 검사하지 않고 거절한다.

자체 시험은 지어낸 레포 하나에 같은 판 · 옵션 · 레포의 `.gitleaks.toml` 로 gitleaks 를 돌려 머지에서만 생긴 비밀 둘(충돌 해결 · 깨끗한 머지에 얹은
새 파일)을 정확히 잡고 main 에 이미 있던 것은 세지 않는지 본다. gitleaks 는 remerge 의 `remerge CONFLICT` 줄을 git 머리로 읽지 못하고 그 아래를
옛 patch 꼴로 다시 읽어 잡는다 — 판을 올리면 이 읽기가 바뀔 수 있어 매번 먼저 잰다. 토큰은 실행할 때 지어서 소스에는 토큰 꼴의 글자가 없다.
표준 라이브러리만 쓴다(의존성을 깔지 않은 러너에서 돈다).

설정은 검사받는 트리가 아니라 base 가지에서 온다. gitleaks 는 스스로 찾게 두면 체크아웃 뿌리의 `.gitleaks.toml` 을 읽어, PR 이 그 파일에 경로
허용을 더하고 토큰을 넣으면 같은 PR 의 검사가 그 설정으로 돌아 초록이 됐다. 그래서 `git show <base>:.gitleaks.toml` 을 임시 파일로 꺼내 `--config`
로 넘기고(base 에 없으면 기본 규칙만), 자체 시험도 같은 설정으로 돈다. 설정을 바꾸는 PR 은 병합된 뒤에야 새 설정이 효력을 낸다.
설정 밖의 우회 둘도 다룬다. PR 이 더하거나 고친 `.gitleaksignore`(gitleaks 가 체크아웃의 이 파일에 적힌 발견을 조용히 뺀다)는 그것만으로 빨갛고,
PR 이 새로 단 `gitleaks:allow` 줄은 검사에서 빠지므로 `경로:줄` 만 찍어 리뷰에 보이게 한다(줄의 글은 찍지 않는다).
PR 의 워크플로 · 이 스크립트도 PR 의 사본으로 돈다. 이 장치는 실수로 넓히는 것을 막을 뿐 보안 경계가 아니다.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import secrets
import string
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

REPO = Path(__file__).resolve().parents[1]
# 머지 커밋을 어떻게 보는가 — 위 설명
MERGE_DIFFS = "--diff-merges=remerge"
# 찾은 값은 로그에 남기지 않는다(--redact)
GITLEAKS_FLAGS = ("--redact", "--no-banner", "--no-color", "--verbose")
CONFIG_NAME = ".gitleaks.toml"
# base 가지에 설정이 없을 때 넘기는 설정. gitleaks 기본 규칙 그대로다(아무것도 넘기지 않으면 gitleaks 가 PR 트리의 설정을 찾아 읽는다)
DEFAULT_CONFIG = b"[extend]\nuseDefault = true\n"
IGNORE_NAME = ".gitleaksignore"
ALLOW_MARK = "gitleaks:allow"    # 표지 이름을 담는 상수일 뿐 값이 없는 줄이다
# PR 이 바꾼 것을 읽는 git diff 의 꼴. 이 기계의 diff 설정(접두 없애기 · 색 · 외부 diff · 이름 바꾸기)이 읽기를 흔들지 않게 적어 둔다
DIFF_FLAGS = ("--no-color", "--no-ext-diff", "--no-renames", "--src-prefix=a/", "--dst-prefix=b/")

# A2-07의 이미 공개된 환경변수 이름 오탐 한 건. 값·경로·낱말을 일반 허용하지 않는다.
# 커밋·규칙·줄·원본 blob 해시와 뒤의 수정 커밋까지 모두 맞아야 그 발견만 분류한다.
PUBLIC_NAME_FINDING = {
    "Commit": "30622c15f49a1603f34335dc21f82c9637392ce4",
    "File": "frontend/tests/settings-wake.spec.js",
    "RuleID": "generic-api-key", "StartLine": 56, "EndLine": 56,
}
PUBLIC_NAME_BLOB = "d6f3f790fce1101d2c6d8e3d345cc087104dd89d0e36383dd5f52df8ee860062"
PUBLIC_NAME_FIX = "20f7b20c25b37e78894aaba890cd5ccc5401e86a"

# C2-01(#582)의 지어낸 시험 값 오탐 한 건(`tests/model/test_openai_compat_progress.py:297`).
# 값·경로·낱말을 일반 허용하지 않고 커밋·규칙·줄·원본 blob 해시와 수정 커밋(#582) 조상 여부까지 모두 대조한다.
TEST_FIXTURE_FINDING = {
    "Commit": "1d18c1da14cb3e028ddcb97996d04ef4e2e782be",
    "File": "tests/model/test_openai_compat_progress.py",
    "RuleID": "generic-api-key", "StartLine": 297, "EndLine": 297,
}
TEST_FIXTURE_BLOB = "658b4fcd328e8da159cd4b3c02bd1631610563d8b5171f1b90eb5a3753f99d2e"
TEST_FIXTURE_FIX = "add08eeba652e67fadb3317c027fed65817670b2"


def _verified_historical(finding: dict, expected: dict, blob_sha256: str, fix_commit: str,
                         repo: Path, head: str, env: Optional[dict] = None) -> bool:
    if any(finding.get(key) != value for key, value in expected.items()):
        return False
    fingerprint = "{Commit}:{File}:{RuleID}:{StartLine}".format(**expected)
    if finding.get("Fingerprint") != fingerprint:
        return False
    try:
        _git(repo, ["merge-base", "--is-ancestor", fix_commit, head], env)
        blob = _git(repo, ["cat-file", "blob", f"{expected['Commit']}:{expected['File']}"], env)
    except RuntimeError:
        return False
    return hashlib.sha256(blob).hexdigest() == blob_sha256


def known_public_name(finding: dict, repo: Path, head: str, env: Optional[dict] = None) -> bool:
    """과거의 공개 변수명 한 건만 받는다. 수정 전 head · 다른 줄 · 같은 파일의 다른 값은 허용하지 않는다."""
    return _verified_historical(finding, PUBLIC_NAME_FINDING, PUBLIC_NAME_BLOB, PUBLIC_NAME_FIX, repo, head, env)


def known_test_fixture(finding: dict, repo: Path, head: str, env: Optional[dict] = None) -> bool:
    """과거 C2-01(#582) 지어낸 시험 값 한 건만 받는다. 수정 전 head · 다른 줄 · 같은 파일의 다른 값은 허용하지 않는다."""
    return _verified_historical(finding, TEST_FIXTURE_FINDING, TEST_FIXTURE_BLOB, TEST_FIXTURE_FIX, repo, head, env)


def log_opts(base: str, head: str) -> str:
    """gitleaks 의 `--log-opts` 값. gitleaks 는 이것을 빈칸으로 잘라 `git log -p -U0` 뒤에 붙인다."""
    return f"{MERGE_DIFFS} {base}..{head}"


def gitleaks_command(gitleaks: str, base: str, head: str, config: Path, source: str = ".") -> list[str]:
    """`config` 는 늘 넘긴다. 빠지면 gitleaks 가 검사받는 트리의 `.gitleaks.toml` 을 스스로 읽는다."""
    return [gitleaks, "git", f"--log-opts={log_opts(base, head)}", "--config", str(config), *GITLEAKS_FLAGS, source]


def _git(repo: Path, args: list[str], env: Optional[dict] = None) -> bytes:
    done = subprocess.run(["git", "-c", "core.quotePath=false", *args], cwd=repo, env=env, capture_output=True)
    if done.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed: {done.stderr.decode('utf-8', 'replace').strip()}")
    return done.stdout


def base_config(repo: Path, base: str, env: Optional[dict] = None) -> bytes:
    """base 가지의 `.gitleaks.toml` 내용. base 에 그 파일이 없으면 기본 규칙만 쓰는 설정이다."""
    if not _git(repo, ["ls-tree", base, "--", CONFIG_NAME], env).strip():
        return DEFAULT_CONFIG
    return _git(repo, ["cat-file", "blob", f"{base}:{CONFIG_NAME}"], env)


def write_config(folder: Path, data: bytes) -> Path:
    config = folder / CONFIG_NAME
    config.write_bytes(data)
    return config


def added_ignore_files(repo: Path, base: str, head: str, env: Optional[dict] = None) -> list[str]:
    """PR 이 더하거나 고친 `.gitleaksignore`(어느 깊이든). 레포에 정당한 쓰임이 없어 있으면 그것만으로 거절한다."""
    names = _git(repo, ["diff", "--name-only", "-z", "--no-renames", "--diff-filter=AM", f"{base}...{head}"], env)
    return [name for name in names.decode("utf-8", "replace").split("\0") if name.rsplit("/", 1)[-1] == IGNORE_NAME]


def new_allow_lines(repo: Path, base: str, head: str, env: Optional[dict] = None) -> list[str]:
    """PR 이 새로 단 `gitleaks:allow` 줄의 `경로:줄`(PR 끝 트리의 줄 번호). 줄의 글은 돌려주지 않는다."""
    patch = _git(repo, ["diff", "-U0", *DIFF_FLAGS, f"{base}...{head}"], env).decode("utf-8", "replace")
    found, path, line, in_header = [], None, 0, False
    for text in patch.split("\n"):                  # splitlines 는 줄 안의 \f · \x1c 같은 글자에서도 잘라 줄 번호가 밀린다
        if text.startswith("diff --git "):
            path, in_header = None, True
        elif in_header and text.startswith("+++ "):
            # 빈칸이 든 이름 뒤에는 git 이 탭 하나를 붙인다
            path = text[len("+++ b/"):].removesuffix("\t") if text.startswith("+++ b/") else None
        elif text.startswith("@@"):
            in_header = False
            start = re.match(r"@@ -\d+(?:,\d+)? \+(\d+)", text)
            line = int(start.group(1)) if start else 0
        elif not in_header and text.startswith("+"):
            if path and ALLOW_MARK in text:
                found.append(f"{path}:{line}")
            line += 1
    return found


def octopus_merges(repo: Path, base: str, head: str, env: Optional[dict] = None) -> list[str]:
    """범위 안에서 부모가 셋 이상인 머지 — remerge diff 가 그 머지의 diff 를 내지 않는다."""
    done = subprocess.run(["git", "rev-list", "--min-parents=3", f"{base}..{head}"], cwd=repo, env=env, capture_output=True, text=True)
    if done.returncode != 0:
        raise RuntimeError(f"git rev-list {base}..{head} failed: {done.stderr.strip()}")
    return done.stdout.split()


def scan(gitleaks: str, repo: Path, base: str, head: str, config: Path, env: Optional[dict] = None) -> int:
    """PR 의 범위를 `config`(base 가지의 설정)로 본다. gitleaks 의 종료 코드(0 없음 · 1 찾음)이고, 문어발 머지나 PR 이 더한 `.gitleaksignore`
    가 있으면 gitleaks 를 부르지 않고 1."""
    octopus = octopus_merges(repo, base, head, env)
    for sha in octopus:
        print(f"error: {sha} merges three or more parents; the secret scan cannot see what such a merge adds", flush=True)
    if octopus:
        print("Redo it as ordinary two-parent merges (merge one branch at a time), then push again.", flush=True)
    ignores = added_ignore_files(repo, base, head, env)
    for name in ignores:
        print(f"error: {name}: this pull request adds or changes a gitleaks ignore file, which would hide findings from this scan", flush=True)
    if ignores:
        print(f"Remove {IGNORE_NAME} from the pull request. A made-up test value that the scan reports gets the word 'fixture' in the value"
              f" or a '{ALLOW_MARK}' comment with the reason on its line.", flush=True)
    if octopus or ignores:
        return 1
    for place in new_allow_lines(repo, base, head, env):
        print(f"note: {place}: a line this pull request adds carries {ALLOW_MARK}, so the scan skips it; check it in review", flush=True)
    with tempfile.TemporaryDirectory(prefix="nabla-secret-report-") as folder:
        report = Path(folder) / "redacted.json"
        command = [*gitleaks_command(gitleaks, base, head, config), "--report-format=json", f"--report-path={report}"]
        result = subprocess.run(command, cwd=repo, env=env)
        if result.returncode != 1:
            return result.returncode
        try:
            findings = json.loads(report.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return 1
        if not isinstance(findings, list) or not findings or any(not isinstance(item, dict) for item in findings):
            return 1
        unresolved = []
        for finding in findings:
            if known_public_name(finding, repo, head, env):
                print(f"note: {finding['Fingerprint']}: verified historical public environment-variable name; fixed by {PUBLIC_NAME_FIX}", flush=True)
            elif known_test_fixture(finding, repo, head, env):
                print(f"note: {finding['Fingerprint']}: verified historical made-up test value; fixed by {TEST_FIXTURE_FIX}", flush=True)
            else:
                unresolved.append(finding)
        return 1 if unresolved else 0


# ── 자체 시험 ─────────────────────────────────────────────────────────
@dataclass(frozen=True)
class Sample:
    """지어낸 레포 — `pr` 브랜치가 `main` 을 세 번 합친다: 깨끗하게, 충돌을 풀며, 깨끗하게 합친 뒤 새 파일을 얹어."""
    root: Path
    base: str                     # base 브랜치 이름
    head: str                     # PR 끝 SHA
    merges: frozenset[str]        # 비밀을 넣은 머지 둘 — 충돌 해결 · 머지에 얹은 새 파일
    on_base: str                  # main 에 이미 있던 비밀의 커밋(첫 머지가 PR 로 데려온다 — 세면 안 된다)
    tokens: dict[str, str]        # on_base · resolution · added — patch 를 대조하는 시험만 읽는다


def _token() -> str:
    """GitHub 개인 토큰 꼴(gitleaks 기본 규칙 `github-pat`)의 지어낸 값 — 실행할 때 짓는다."""
    return "ghp_" + "".join(secrets.choice(string.ascii_letters + string.digits) for _ in range(36))


def hermetic_env(home: Path) -> dict:
    """지어낸 레포의 git 은 이 기계의 설정을 읽지 않는다 — 서명 · 훅 · 줄 끝 변환 · 기본 브랜치 같은 개인 설정이 시험을 흔들지 않게."""
    config = home / "gitconfig"
    config.write_bytes(b"")
    env = {key: value for key, value in os.environ.items() if not key.upper().startswith("GIT_")}
    env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=str(config), GIT_TERMINAL_PROMPT="0",
               GIT_AUTHOR_NAME="sample", GIT_AUTHOR_EMAIL="sample@example.test", GIT_COMMITTER_NAME="sample", GIT_COMMITTER_EMAIL="sample@example.test")
    return env


def build_sample(root: Path, env: dict) -> Sample:
    repo = root / "sample"
    subprocess.run(["git", "init", "-q", "--initial-branch=main", str(repo)], env=env, capture_output=True, check=True)

    def git(*args: str, check: bool = True) -> subprocess.CompletedProcess:
        return subprocess.run(["git", *args], cwd=repo, env=env, capture_output=True, text=True, check=check)

    def commit(message: str, files: dict[str, str]) -> str:
        for name, text in files.items():
            (repo / name).write_bytes(text.encode("utf-8"))
        git("add", *files)
        git("commit", "-q", "-m", message)
        return git("rev-parse", "HEAD").stdout.strip()

    tokens = {"on_base": _token(), "resolution": _token(), "added": _token()}
    commit("start", {"config.txt": "one\ntwo\nthree\n"})
    git("checkout", "-q", "-b", "pr")
    commit("pr: work", {"app.txt": "pr work\n"})
    git("checkout", "-q", "main")
    on_base = commit("main: a token that is already on main", {"base.txt": f'token = "{tokens["on_base"]}"\n'})
    git("checkout", "-q", "pr")
    git("merge", "-q", "--no-edit", "main")                                    # 깨끗한 머지 — main 의 토큰을 데려온다
    git("checkout", "-q", "main")
    commit("main: edit the middle line", {"config.txt": "one\nmain side\nthree\n"})
    git("checkout", "-q", "pr")
    commit("pr: edit the middle line", {"config.txt": "one\npr side\nthree\n"})
    if git("merge", "-q", "--no-edit", "main", check=False).returncode == 0:
        raise RuntimeError("the sample merge was expected to conflict")
    resolution = commit("merge main: resolve the conflict with a token", {"config.txt": f'one\ntoken = "{tokens["resolution"]}"\nthree\n'})
    git("checkout", "-q", "main")
    commit("main: one more file", {"more.txt": "more\n"})
    git("checkout", "-q", "pr")
    git("merge", "-q", "--no-commit", "main")
    added = commit("merge main: add a file with a token", {"added.txt": f'token = "{tokens["added"]}"\n'})
    return Sample(repo, "main", added, frozenset({resolution, added}), on_base, tokens)


def self_test(gitleaks: str, config: Path = REPO / CONFIG_NAME) -> list[str]:
    """이 판의 gitleaks 가 이 옵션 · 설정(PR 검사에서는 base 가지의 설정)으로 머지에서만 생긴 비밀 둘을 잡고 main 에 이미 있던 것은 세지
    않는가. 문제의 목록이다(비면 통과)."""
    with tempfile.TemporaryDirectory(prefix="nabla-secret-scan-", ignore_cleanup_errors=True) as tmp:
        root = Path(tmp)
        env = hermetic_env(root)
        sample = build_sample(root, env)
        report = root / "report.json"
        done = subprocess.run([*gitleaks_command(gitleaks, sample.base, sample.head, config, str(sample.root)),
                               "--report-format", "json", "--report-path", str(report)], env=env, capture_output=True, text=True)
        try:
            found = sorted({item["Commit"] for item in json.loads(report.read_text(encoding="utf-8"))})
        except (OSError, ValueError, KeyError, TypeError) as exc:
            return [f"gitleaks left no readable report (exit {done.returncode}, {type(exc).__name__}): {done.stderr.strip()[-600:]}"]
        problems = []
        if done.returncode != 1:
            problems.append(f"gitleaks exited {done.returncode}, expected 1 (leaks found)")
        if found != sorted(sample.merges):
            problems.append(f"gitleaks reported commits {found}, expected exactly the two merge commits {sorted(sample.merges)}"
                            f" and not {sample.on_base} (already on the base branch)")
        return problems


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Scan what a pull request adds, merge commits included, for secrets with gitleaks.")
    parser.add_argument("--gitleaks", required=True, help="the gitleaks executable (the workflow downloads a pinned, hash-checked release)")
    parser.add_argument("--base", help="what the pull request merges into, e.g. origin/main")
    parser.add_argument("--head", help="the pull request's head commit")
    parser.add_argument("--repo", type=Path, default=REPO, help="repository to scan (default: this checkout)")
    parser.add_argument("--self-test", action="store_true", help="only check that gitleaks still reports secrets added by merge commits")
    args = parser.parse_args(argv)
    if not args.self_test and not (args.base and args.head):
        parser.error("--base and --head are required unless --self-test is given")
    repo = args.repo.resolve()
    with tempfile.TemporaryDirectory(prefix="nabla-secret-config-", ignore_cleanup_errors=True) as tmp:
        # --base 가 있으면 base 가지의 설정, 자체 시험만이면 이 체크아웃의 설정(없으면 기본 규칙). 자체 시험과 검사가 같은 파일을 쓴다
        try:
            if args.base:
                data = base_config(repo, args.base)
            else:
                data = (repo / CONFIG_NAME).read_bytes() if (repo / CONFIG_NAME).is_file() else DEFAULT_CONFIG
        except RuntimeError as exc:
            print(f"error: {exc}", flush=True)
            return 2
        config = write_config(Path(tmp), data)
        if args.base:
            print(f"gitleaks config: {CONFIG_NAME} from {args.base}" if data != DEFAULT_CONFIG
                  else f"gitleaks config: the default rules ({args.base} has no {CONFIG_NAME})", flush=True)
        problems = self_test(args.gitleaks, config)
        for problem in problems:
            print(f"error: self-test: {problem}", flush=True)
        if problems:
            print("This gitleaks does not report secrets that only a merge commit adds, so its scan cannot be trusted.", flush=True)
            return 2
        print("self-test OK: gitleaks reports secrets that only a merge commit adds, and not ones already on the base branch", flush=True)
        if args.self_test:
            return 0
        try:
            return scan(args.gitleaks, repo, args.base, args.head, config)
        except RuntimeError as exc:
            print(f"error: {exc}", flush=True)
            return 2


if __name__ == "__main__":
    sys.exit(main())
