"""`.cmd` shim 을 cmd.exe 없이 펴는 `_winexec` — grok 프롬프트 잘림 사고의 회귀망 (M2, D108).

cmd.exe 는 인자 안의 줄바꿈에서 명령줄을 끊고 뒤를 버린다. 에러도 비정상 종료코드도 없이
**잘린 채로 성공**하므로 눈으로는 영영 안 잡힌다(`winport/cmd-shim` 실측). 여기서는 실제
cmd.exe 를 부르지 않는다 — shim 파일을 흉내 내고 `unwrap`/`resolve` 의 결정만 잰다.
POSIX 에서도 돈다(`unwrap` 은 파일만 읽고 `resolve` 의 항등은 별도 단언).
"""
from __future__ import annotations

import os
import hashlib
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest


from backend import _winexec


@pytest.fixture
def cursor_shim(tmp_path, monkeypatch):
    shim = tmp_path / "cursor-agent.cmd"
    shim.write_text(_winexec._CURSOR_CMD + "\n", encoding="utf-8")
    loader = tmp_path / "cursor-agent.ps1"
    loader.write_text("# fixture loader\n", encoding="utf-8")
    monkeypatch.setattr(_winexec, "_CURSOR_PS_SHA", hashlib.sha256(loader.read_text().encode()).hexdigest())
    for name in ("2026.9.30-aaaa", "2026.10.1-bbbb", "not-a-version"):
        directory = tmp_path / "versions" / name
        directory.mkdir(parents=True)
        (directory / "node.exe").write_text("", encoding="utf-8")
        (directory / "index.js").write_text("", encoding="utf-8")
    return shim


def test_cursor_wrapper_uses_the_latest_bundled_node_without_a_shell(cursor_shim):
    prompt = 'first line\nsecond line "quoted" & %SECRET% ! < > | ^'
    argv = _winexec.unwrap([str(cursor_shim), "--print", prompt])
    assert argv and Path(argv[0]).parent.name == "2026.10.1-bbbb"
    assert argv[1:4] == ["-e", _winexec._CURSOR_BOOTSTRAP, "cursor-agent.cmd"]
    assert Path(argv[4]).name == "index.js" and argv[5:] == ["--print", prompt]


@pytest.mark.parametrize("change", ["cmd", "ps1", "missing"])
def test_cursor_wrapper_changes_are_not_silently_ignored(cursor_shim, change):
    if change == "cmd":
        cursor_shim.write_text('set "CLAUDE_CONFIG_DIR=other-account"\n' + cursor_shim.read_text(), encoding="utf-8")
    elif change == "ps1":
        (cursor_shim.parent / "cursor-agent.ps1").write_text("# changed loader", encoding="utf-8")
    else:
        (cursor_shim.parent / "cursor-agent.ps1").unlink()
    assert _winexec.unwrap([str(cursor_shim), "--print", "safe"]) is None


def test_cursor_bootstrap_preserves_invocation_name_and_exact_prompt(tmp_path):
    node = shutil.which("node")
    if not node:
        stop = pytest.fail if os.environ.get("NABLA_REQUIRE_FRONTEND_TOOLS") else pytest.skip
        stop("Node is not installed")
    entry = tmp_path / "index.js"
    entry.write_text("process.stdout.write(JSON.stringify({name:process.env.CURSOR_INVOKED_AS,args:process.argv.slice(2)}));", encoding="utf-8")
    prompt = 'one\ntwo "three" & %FOUR% ! | < > ^'
    result = subprocess.run([node, "-e", _winexec._CURSOR_BOOTSTRAP, "cursor-agent.cmd", str(entry), "--print", prompt],
                            capture_output=True, text=True, check=True, creationflags=_winexec.NO_WINDOW)
    assert json.loads(result.stdout) == {"name": "cursor-agent.cmd", "args": ["--print", prompt]}


def test_cursor_bootstrap_does_not_reapply_eval_to_forked_children(tmp_path):
    node = shutil.which("node")
    if not node:
        stop = pytest.fail if os.environ.get("NABLA_REQUIRE_FRONTEND_TOOLS") else pytest.skip
        stop("Node is not installed")
    child = tmp_path / "child.js"
    child.write_text("process.send({args:process.argv.slice(2),exec:process.execArgv});", encoding="utf-8")
    entry = tmp_path / "index.js"
    entry.write_text("const c=require('child_process').fork(require('path').join(__dirname,'child.js'),['hello']);c.on('message',x=>process.stdout.write(JSON.stringify(x)));", encoding="utf-8")
    result = subprocess.run([node, "-e", _winexec._CURSOR_BOOTSTRAP, "cursor-agent.cmd", str(entry)],
                            capture_output=True, text=True, check=True, timeout=10, creationflags=_winexec.NO_WINDOW)
    assert json.loads(result.stdout) == {"args": ["hello"], "exec": []}


_NPM_SHIM = """@ECHO off
GOTO start
:find_dp0
SET dp0=%~dp0
EXIT /b
:start
SETLOCAL
CALL :find_dp0

IF EXIST "%dp0%\\node.exe" (
  SET "_prog=%dp0%\\node.exe"
) ELSE (
  SET _prog=node
  SET PATHEXT=%PATHEXT:;.JS;=;%
)

endLocal & goto #_undefined_# 2>NUL || title %COMSPEC% & "%_prog%"  "%dp0%\\node_modules\\@xai-official\\grok\\bin\\grok" %*
"""


@pytest.fixture
def shim(tmp_path: Path, monkeypatch) -> Path:
    script = tmp_path / "node_modules" / "@xai-official" / "grok" / "bin" / "grok"
    script.parent.mkdir(parents=True)
    script.write_text("// fake grok entry", encoding="utf-8")
    p = tmp_path / "grok.cmd"
    p.write_text(_NPM_SHIM, encoding="utf-8")
    fake_node = tmp_path / "node.exe"
    fake_node.write_text("", encoding="utf-8")
    # 인터프리터 해석은 shutil.which 를 지난다 — 실기계의 node 에 기대지 않는다
    monkeypatch.setattr(_winexec.shutil, "which", lambda name, *a, **k: str(fake_node))
    return p


@pytest.mark.skipif(os.name != "nt", reason="npm .cmd shim 은 Windows 에서만 펴진다 — unwrap 이 nt 밖에선 None")
def test_unwrap_expands_shim_to_interpreter_plus_script(shim: Path):
    prompt = "You are Nabla.\n\nAnswer in one line."
    out = _winexec.unwrap([str(shim), "-p", prompt, "--reasoning-effort", "high"])
    assert out is not None
    assert Path(out[0]).name == "node.exe"
    assert Path(out[1]).name == "grok"
    # 줄바꿈 인자가 **그대로** 산다 — 이것이 이 모듈이 존재하는 이유다
    assert out[2:] == ["-p", prompt, "--reasoning-effort", "high"]


def test_unwrap_returns_none_for_non_shim(tmp_path: Path):
    exe = tmp_path / "claude.exe"
    exe.write_text("", encoding="utf-8")
    assert _winexec.unwrap([str(exe), "-p", "hi"]) is None


def test_resolve_refuses_unwrappable_shim_with_newline_args(tmp_path: Path, monkeypatch):
    """못 펴는 shim + 줄바꿈 인자 = 조용히 잘리느니 실패한다."""
    monkeypatch.setattr(_winexec, "WINDOWS", True)
    p = tmp_path / "weird.cmd"
    p.write_text("@echo off\r\necho nothing here\r\n", encoding="utf-8")
    with pytest.raises(_winexec.UnsafeShimError):
        _winexec.resolve([str(p), "-p", "line one\nline two"])
    # 줄바꿈이 없으면 cmd.exe 경유가 위험하지 않다 — 그대로 통과
    assert _winexec.resolve([str(p), "-p", "one line"]) == [str(p), "-p", "one line"]


_SINGLE_TARGET_SHIM = """@ECHO off
GOTO start
:find_dp0
SET dp0=%~dp0
EXIT /b
:start
SETLOCAL
CALL :find_dp0
"%dp0%\\node_modules\\opencode-ai\\bin\\opencode.exe"   %*
"""


@pytest.mark.skipif(os.name != "nt", reason="%dp0% 전개는 Windows 경로 규칙이다")
def test_unwrap_single_target_shim_calls_the_exe_directly(tmp_path: Path):
    """opencode 의 npm 설치본 모양(2026-09-25 이 기계의 opencode.CMD) — 따옴표 토큰이 하나라 예전엔 못 폈고,
    팀 프롬프트(늘 여러 줄)가 전부 거부됐다. 실행 파일을 바로 부르면 cmd.exe 도, 거부도 없다."""
    exe = tmp_path / "node_modules" / "opencode-ai" / "bin" / "opencode.exe"
    exe.parent.mkdir(parents=True)
    exe.write_text("", encoding="utf-8")
    shim = tmp_path / "opencode.cmd"
    shim.write_text(_SINGLE_TARGET_SHIM, encoding="utf-8")
    prompt = 'Review this.\n\n"quoted" & 100% done'
    out = _winexec.unwrap([str(shim), "run", prompt])
    assert out == [str(exe), "run", prompt]


@pytest.mark.skipif(os.name != "nt", reason="절대 경로 대상은 Windows 경로다")
def test_unwrap_single_absolute_target_like_the_hermes_shim(tmp_path: Path):
    """hermes 의 수제 shim(`"C:\\...\\hermes.exe" %*`) — PATH 순서가 바뀌어 이것이 잡혀도 cmd.exe 를 안 거친다."""
    exe = tmp_path / "venv" / "Scripts" / "hermes.exe"
    exe.parent.mkdir(parents=True)
    exe.write_text("", encoding="utf-8")
    shim = tmp_path / "hermes.cmd"
    shim.write_text(f'@echo off\r\nrem shim\r\n"{exe}" %*\r\n', encoding="utf-8")
    assert _winexec.unwrap([str(shim), "-z", "a\nb"]) == [str(exe), "-z", "a\nb"]


def test_unwrap_single_target_that_is_not_an_existing_exe_is_not_unwrapped(tmp_path: Path):
    """대상이 없거나 `.cmd` 면(shim 사슬) 펴지 않는다 — 다시 cmd.exe 이거나 부를 것이 없다."""
    chained = tmp_path / "chain.cmd"
    chained.write_text('@echo off\r\n"%~dp0\\other.cmd" %*\r\n', encoding="utf-8")
    (tmp_path / "other.cmd").write_text("@echo off\r\n", encoding="utf-8")
    missing = tmp_path / "missing.cmd"
    missing.write_text('@echo off\r\n"%~dp0\\gone.exe" %*\r\n', encoding="utf-8")
    assert _winexec.unwrap([str(chained), "x"]) is None
    assert _winexec.unwrap([str(missing), "x"]) is None


@pytest.mark.parametrize("arg", [
    'summarize this" & echo INJECTED & "',   # 따옴표를 닫고 & 로 명령 실행(2026-09-25 동형 shim 재현)
    "cost went up 5% at %TEMP% today",       # %NAME% 이 값으로 확장된다
    "a | b", "a < b", "a > b", "caret ^ here", "bang !PATH!", "line one\nline two", "cr\rhere",
])
def test_resolve_refuses_cmd_metacharacters_for_unwrappable_shims(tmp_path: Path, monkeypatch, arg):
    """못 펴는 shim 은 cmd.exe 를 거친다 — 그것이 다시 해석할 문자가 든 인자는 보내지 않는다(fail closed)."""
    monkeypatch.setattr(_winexec, "WINDOWS", True)
    p = tmp_path / "weird.cmd"
    p.write_text("@echo off\r\necho nothing here\r\n", encoding="utf-8")
    with pytest.raises(_winexec.UnsafeShimError) as exc:
        _winexec.resolve([str(p), "-p", arg])
    assert "refused" in str(exc.value)


def test_run_cli_turns_a_refused_shim_into_a_failed_result_without_spawning(tmp_path: Path, monkeypatch):
    """거부는 예외가 아니라 실패한 호출이다 — 어댑터가 stderr 문구를 노드 오류로 싣는다. 프로세스는 안 뜬다."""
    import asyncio

    from backend.executor.adapters import cli_common

    monkeypatch.setattr(_winexec, "WINDOWS", True)
    p = tmp_path / "weird.cmd"
    p.write_text("@echo off\r\necho nothing here\r\n", encoding="utf-8")

    async def _no_spawn(*_a, **_k):
        raise AssertionError("must not spawn")

    monkeypatch.setattr(cli_common.asyncio, "create_subprocess_exec", _no_spawn)
    res = asyncio.run(cli_common.run_cli([str(p), "run", 'x" & calc & "'], cwd=tmp_path, env={}))
    assert res.returncode == 1 and not res.timed_out
    assert "cmd shim" in res.stderr and "&" in res.stderr


def test_resolve_is_identity_on_posix(monkeypatch):
    monkeypatch.setattr(_winexec, "WINDOWS", False)
    argv = ["grok.cmd", "-p", "a\nb"]
    assert _winexec.resolve(argv) == argv


# ── 행동으로 잰다: 가짜 shim 을 실제로 띄운다(대상은 기반 파이썬 — 벤더 CLI 는 안 띄운다) ─────────────────────
import sys  # noqa: E402

_PY = getattr(sys, "_base_executable", None) or sys.executable
_ECHO_ARGS = "import sys; print(repr(sys.argv[1:]))"


def _run(argv: list[str], tmp_path: Path):
    import asyncio

    from backend.executor.adapters import cli_common

    return asyncio.run(cli_common.run_cli(argv, cwd=tmp_path, env=cli_common.clean_env(), timeout=30))


@pytest.mark.skipif(os.name != "nt", reason=".cmd shim 은 Windows 에서만")
def test_run_cli_routes_through_winexec(tmp_path: Path):
    """`run_cli` 가 실행 직전에 `_winexec.resolve` 를 지난다 — 글자 검사가 아니라 행동으로(2차 감사 테스트 품질).
    펴지는 shim 에 줄바꿈·`&`·따옴표가 든 인자를 넘기면 그대로 도착한다. 배선이 빠지면 cmd.exe 가 줄바꿈에서 자르고
    `&` 뒤를 명령으로 돌린다."""
    shim = tmp_path / "tool.cmd"
    shim.write_text(f'@echo off\r\nrem hand-made shim\r\n"{_PY}" %*\r\n', encoding="ascii")
    tricky = 'line one\nline "two" & echo INJECTED'
    res = _run([str(shim), "-c", _ECHO_ARGS, tricky], tmp_path)
    assert res.returncode == 0, res.stderr
    assert repr([tricky]) in res.stdout and "INJECTED\r\n" not in res.stdout.replace(repr([tricky]), "")


# 2차 감사 V2-A-1 의 두 모양 — 펴면 뜻이 바뀌는 shim 은 펴지 않는다(cmd.exe 로 돌거나, 위험 문자면 거부)
_SETENV_SHIM = '@echo off\r\nsetlocal\r\nset "AUDIT2_PROFILE=acct2"\r\n"{py}" %*\r\n'
_FIXEDARG_SHIM = '@echo off\r\n"{py}" -B %*\r\n'


def test_a_shim_that_sets_other_variables_or_fixed_args_is_not_unwrapped(tmp_path: Path):
    """`set "CLAUDE_CONFIG_DIR=…"` 로 계정을 고르는 shim(이 기계의 claude2.cmd 모양)을 펴면 다른 계정으로 돈다."""
    setenv = tmp_path / "a1_setenv.cmd"
    setenv.write_text(_SETENV_SHIM.format(py=_PY), encoding="ascii")
    fixed = tmp_path / "a1_fixedarg.cmd"
    fixed.write_text(_FIXEDARG_SHIM.format(py=_PY), encoding="ascii")
    assert _winexec.unwrap([str(setenv), "x"]) is None
    assert _winexec.unwrap([str(fixed), "x"]) is None


@pytest.mark.skipif(os.name != "nt", reason="cmd.exe 로 실제로 돌려 SET·고정 인자가 사는지 본다")
def test_the_set_line_and_the_fixed_argument_still_take_effect(tmp_path: Path):
    setenv = tmp_path / "a1_setenv.cmd"
    setenv.write_text(_SETENV_SHIM.format(py=_PY), encoding="ascii")
    fixed = tmp_path / "a1_fixedarg.cmd"
    fixed.write_text(_FIXEDARG_SHIM.format(py=_PY), encoding="ascii")
    r1 = _run([str(setenv), "-c", "import os; print('PROFILE=' + str(os.environ.get('AUDIT2_PROFILE')))"], tmp_path)
    assert r1.returncode == 0 and "PROFILE=acct2" in r1.stdout, (r1.stdout, r1.stderr)
    r2 = _run([str(fixed), "-c", "import sys; print('B=' + str(sys.flags.dont_write_bytecode))"], tmp_path)
    assert r2.returncode == 0 and "B=1" in r2.stdout, (r2.stdout, r2.stderr)
    # 펴지 못하니 cmd.exe 경로다 — 여러 줄 프롬프트는 잘리느니 거부된다(fail closed 유지)
    r3 = _run([str(setenv), "-c", "print(1)", "a\nb"], tmp_path)
    assert r3.returncode == 1 and "cmd shim" in r3.stderr


def test_the_real_npm_and_hand_made_shapes_still_unwrap(tmp_path: Path, monkeypatch):
    """허용 목록이 이 기계의 실제 모양(npm node 스크립트형·exe 형·rem 주석의 수제 shim)을 막지 않는다."""
    monkeypatch.setattr(_winexec.shutil, "which", lambda name, *a, **k: str(tmp_path / "node.exe"))
    (tmp_path / "node.exe").write_text("", encoding="utf-8")
    script = tmp_path / "node_modules" / "@xai-official" / "grok" / "bin" / "grok"
    script.parent.mkdir(parents=True)
    script.write_text("//", encoding="utf-8")
    npm = tmp_path / "grok.cmd"
    npm.write_text(_NPM_SHIM, encoding="utf-8")
    exe = tmp_path / "node_modules" / "opencode-ai" / "bin" / "opencode.exe"
    exe.parent.mkdir(parents=True)
    exe.write_text("", encoding="utf-8")
    oc = tmp_path / "opencode.cmd"
    oc.write_text(_SINGLE_TARGET_SHIM, encoding="utf-8")
    if os.name == "nt":
        assert _winexec.unwrap([str(npm), "x"]) is not None
        assert _winexec.unwrap([str(oc), "x"]) == [str(exe), "x"]


@pytest.mark.skipif(os.name != "nt", reason="suspended starts are a Windows launch")
@pytest.mark.parametrize("whole", [True, False], ids=["the whole process", "thread by thread"])
def test_a_suspended_child_runs_only_after_resume(monkeypatch, whole):
    """일시정지로 띄운 자식은 깨울 때까지 한 줄도 돌지 않는다. 프로세스째 깨우는 호출이 거절되면 스레드를 훑어 깨운다."""
    if not whole:
        monkeypatch.setattr(_winexec, "_resume_process", lambda pid: False)
    child = subprocess.Popen([sys.executable, "-c", "print('awake')"], stdout=subprocess.PIPE, text=True,
                             creationflags=_winexec.NO_WINDOW | _winexec.CREATE_SUSPENDED)
    try:
        with pytest.raises(subprocess.TimeoutExpired):
            child.wait(timeout=0.5)
        assert _winexec.resume(child.pid)
        assert child.communicate(timeout=60)[0].strip() == "awake"
    finally:
        child.kill()


@pytest.mark.skipif(os.name != "nt", reason="suspended starts are a Windows launch")
def test_a_process_that_is_gone_cannot_be_resumed():
    child = subprocess.Popen([sys.executable, "-c", ""], creationflags=_winexec.NO_WINDOW)
    child.wait(timeout=60)
    pid = child.pid
    del child                                                     # 마지막 핸들을 닫아야 그 번호의 프로세스가 사라진다
    assert not _winexec.resume(pid) and not _winexec.resume(None)
