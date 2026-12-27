"""호스트 이식성 — WSL 과 Windows 양쪽에서 도는지 지키는 검사.

이 레포는 오래 WSL 만 전제했다(플랫폼 분기가 한 줄도 없었다). Windows 개발로 옮기면서
막던 것들을 걷어냈고, **그 수정이 POSIX 쪽을 안 바꿨다는 것**까지 여기서 잠근다 —
이식성 수정이 원래 환경을 조용히 바꾸는 것이 가장 흔한 사고다.
"""
from __future__ import annotations

import os
from pathlib import Path
import threading
import time

import pytest

from _paths import REPO_ROOT

from backend import filelock, hostpath

B = chr(92)  # backslash


# ── 경로 변환 ────────────────────────────────────────────────────────
def test_to_native_is_identity_for_this_host():
    """이 호스트가 이미 열 수 있는 표기는 안 건드린다(왕복 안정)."""
    native = hostpath.to_native("/mnt/c/Users/x/Vault")
    assert hostpath.to_native(native) == native


def test_to_native_converts_the_other_host_form():
    """설정 한 벌로 양쪽이 돌아야 한다 — settings.json 은 git 추적이라 표기가 하나뿐이다."""
    if hostpath.IS_WINDOWS:
        assert hostpath.to_native("/mnt/c/Users/x/Vault") == "C:" + B + "Users" + B + "x" + B + "Vault"
    else:
        assert hostpath.to_native("C:" + B + "Users" + B + "x" + B + "Vault") == "/mnt/c/Users/x/Vault"
        assert hostpath.to_native("C:/Users/x/Vault") == "/mnt/c/Users/x/Vault"


@pytest.mark.parametrize("p", ["~/rel", "relative/path", "", "//wsl.localhost/Ubuntu/home/x"])
def test_to_native_leaves_unknown_shapes_alone(p):
    """아는 두 표기만 바꾼다. 모르는 것을 추측해 바꾸면 조용히 엉뚱한 곳을 연다."""
    assert hostpath.to_native(p) == p


# ── 실행 파일 해석 ───────────────────────────────────────────────────
def test_resolve_exe_is_a_noop_on_posix():
    """POSIX 에서 argv[0] 을 바꾸면 그걸 단언하는 어댑터 테스트가 깨진다."""
    if hostpath.IS_WINDOWS:
        pytest.skip("Windows 에서는 해석이 목적이다")
    for name in ("codex", "claude", "grok", "kimi", "agy"):
        assert hostpath.resolve_exe(name) == name


def test_resolve_exe_keeps_paths_and_extensions_untouched():
    assert hostpath.resolve_exe("") == ""
    assert hostpath.resolve_exe("/usr/bin/git") == "/usr/bin/git"
    assert hostpath.resolve_exe("x.exe") == "x.exe"


@pytest.mark.skipif(os.name != "nt", reason="Windows 전용")
def test_resolve_exe_finds_cmd_shims_on_windows():
    """npm 계열은 확장자 없는 셸 스크립트라 CreateProcess 가 못 띄운다 → .cmd 를 골라야 한다."""
    import shutil

    if shutil.which("codex") is None:
        pytest.skip("codex 미설치")
    got = hostpath.resolve_exe("codex")
    assert got.lower().endswith((".cmd", ".exe", ".bat")), got


# ── 파일 락 ──────────────────────────────────────────────────────────
def test_exclusive_lock_actually_excludes(tmp_path):
    """`fcntl` 을 걷어내면서 **막는 성질**까지 잃으면 안 된다.

    sessions.save_doc 의 read-merge-write 가 이 락 위에 서 있다 — 안 막히면 lost-update 다.
    구현이 갈려도(POSIX flock / Windows msvcrt) 계약은 같아야 하므로 동작으로 검사한다.
    """
    lock = tmp_path / "sub" / ".lock"      # 부모 폴더가 없어도 만들어져야 한다
    seq: list[tuple[int, str]] = []

    def worker(n: int) -> None:
        with filelock.exclusive(lock):
            seq.append((n, "in"))
            time.sleep(0.12)
            seq.append((n, "out"))

    ts = [threading.Thread(target=worker, args=(i,)) for i in range(3)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()

    assert len(seq) == 6
    kinds = [k for _, k in seq]
    assert all(kinds[i] == "in" and kinds[i + 1] == "out" for i in range(0, 6, 2)), seq
    # 같은 스레드가 in/out 짝을 이룬다 — 구역이 겹쳤으면 여기서 깨진다
    assert all(seq[i][0] == seq[i + 1][0] for i in range(0, 6, 2)), seq


def test_lock_file_survives_the_context(tmp_path):
    """잠금 파일을 지우면 두 프로세스가 서로 다른 inode 를 잡는 창이 생긴다."""
    lock = tmp_path / ".lock"
    with filelock.exclusive(lock):
        pass
    assert lock.is_file()


def test_no_module_imports_fcntl_at_top_level():
    """`import fcntl` 이 하나라도 남으면 Windows 에서 **임포트 시점에** 죽는다.

    호출부가 아니라 임포트가 문제라 실행해 보기 전에는 안 드러난다 — 그래서 소스로 잠근다.
    `backend/filelock.py` 만 예외다(거기가 분기하는 자리다).
    """
    offenders = []
    for py in (REPO_ROOT / "backend").rglob("*.py"):
        if py.name == "filelock.py" or "__pycache__" in py.parts:
            continue
        for i, line in enumerate(py.read_text(encoding="utf-8").splitlines(), 1):
            # ⚠️ **들여쓰기 없는 줄만** 본다 — 이 검사의 이름과 이유가 그것이다.
            #    함수 안의 `import fcntl` 은 임포트 시점에 안 돈다. 그런 자리가 실제로
            #    생겼다(`backend/terminal/session.py::_PosixPty.setwinsize` — POSIX 에서만
            #    만들어지는 클래스의 메서드다). 문자열로만 재던 옛 판은 그것을 못 갈랐고,
            #    갈라야 할 이유는 **막으려는 사고가 임포트 시점 죽음**이기 때문이다.
            if line.startswith(("import fcntl", "from fcntl import")):
                offenders.append("%s:%d" % (py.relative_to(REPO_ROOT), i))
    assert not offenders, (
        "모듈 최상위 fcntl 임포트가 남아 있다 — backend/filelock.py 를 쓰거나 "
        "함수 안으로 옮겨라: %s" % offenders)


# ── D20: 스크래치는 홈 트리 **밖** ───────────────────────────────────
def test_scratch_root_is_outside_the_home_tree():
    """D20 의 1차 방어 — cwd 가 홈 안이면 CLI 가 조상 `CLAUDE.md` 를 자동 로드한다.

    POSIX 에서는 `/tmp` 라 저절로 밖이었다. **Windows 는 기본 임시 폴더가
    `C:\\Users\\<나>\\AppData\\Local\\Temp` 로 홈 안**이라, 그대로 뒀으면 D20 이 되살아난다
    (2026-08-20 실측). 그래서 이 검사는 Windows 에서 특히 값어치가 있다.

    D52 의 CLI 플래그가 2차 방어로 남아 있긴 하지만, **불변식은 AGENTS.md 7번이 1차 방어를
    요구한다.** 여기가 그것을 지킨다.
    """
    assert hostpath.scratch_root_is_outside_home(), (
        "스크래치 뿌리가 홈 안이다 — 조상 CLAUDE.md 주입이 다시 열린다: %s (home=%s)"
        % (hostpath.scratch_root(), Path.home()))


def test_scratch_workspace_lands_outside_home():
    """헬퍼가 아니라 **실제로 만들어지는 폴더**가 밖인지 본다."""
    from backend.executor.adapters.isolation import scratch_workspace

    home = Path.home().resolve()
    with scratch_workspace("porttest") as d:
        real = Path(d).resolve()
        assert real.is_dir()
        assert home != real and home not in real.parents, (
            "스크래치가 홈 안에 생겼다: %s" % real)


def test_graph_runner_scratch_shares_the_same_root():
    """엔진과 엔진 밖 경로가 **같은 뿌리**를 써야 한다 — 한쪽만 고치면 반만 막힌다."""
    import inspect

    from backend.executor import team_runner

    src = inspect.getsource(team_runner)
    assert "hostpath.scratch_root()" in src, (
        "graph_runner 가 tempfile.gettempdir() 로 돌아갔다 — 노드 스크래치가 홈 안에 생긴다")


# ── 대화형 REPL 키 입력 ──────────────────────────────────────────────
