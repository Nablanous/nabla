"""채팅 엔진이 하네스를 띄우는 문(`backend/harness_launch.py`, D880) - 무엇을 띄우고, 무엇을 넘기고, 못 띄울 때 무엇을 말하는가.

- 진짜 프로세스 하나를 엔진처럼 작업 폴더에서 띄운다. 하네스는 임시 폴더의 가짜 npm 패키지이고 Node 자리에는 이 파이썬이 선다 - dsh · Node · 네트워크는 없다.
- 키는 지어낸 글이고, 하네스 프로세스의 환경 밖(명령줄 · stdout · stderr)에 나오지 않는다.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from _fake_harness import PROOF, base, install, on_path
from _paths import REPO_ROOT
from backend import harness_acp, harness_launch, provider_keys
from backend.harness_acp import LaunchProblem

DSH = harness_acp.HARNESSES["dsh"]
#: 띄우개가 늘 맨 뒤에 붙이는 권한 설정
ACCESS = ["--patch", str(harness_acp.LAUNCHER.parent / "harness_patches" / "dsh-access.yml")]
KEY = "sk-test-NOT-A-REAL-KEY-" + "9d02"
#: 가짜 하네스 - 받은 인자와 관심 있는 환경 이름과 제 폴더를 한 줄로 말하고, stdin 의 한 줄을 되돌린다
SCRIPT = ("import json, os, sys\n"
          "names = ['DEEPSEEK_API_KEY', 'DEEPSEEK_BASE_URL', 'NODE_OPTIONS', 'DSH_PERMISSION_MODE', 'KEEP_ME']\n"
          "print(json.dumps({'args': sys.argv[1:], 'env': {n: os.environ.get(n) for n in names}, 'echo': sys.stdin.readline().strip(),\n"
          "                  'folder': os.getcwd(), 'beside': os.listdir()}), flush=True)\n"
          "raise SystemExit(7)\n")
#: 엔진이 띄우는 것과 같은 `main` 을 부르되, Node 고르기 · PATH · 이 PC 의 저장된 환경만 갈아 끼운다
DRIVER = ("import os, sys\n"
          "sys.path.insert(0, sys.argv[1])\n"
          "from backend import harness_acp, harness_launch, hostpath, provider_keys\n"
          "command = sys.argv[2]\n"
          "hostpath.which = lambda name: {'dsh': command, 'node': sys.executable}.get(name)\n"
          "harness_acp.pick_node = lambda harness, given, environ: sys.executable\n"
          "harness_acp._saved_environment = lambda name: None\n"
          "provider_keys.secret = lambda *args, **kwargs: None\n"
          "raise SystemExit(harness_launch.main(sys.argv[3:]))\n")


def clean(**extra: str) -> dict[str, str]:
    env = {name: value for name, value in os.environ.items() if not name.upper().startswith(("DEEPSEEK_", "DSH_", "NODE_"))}
    return {**env, "PYTHONUTF8": "1", **extra}


def start(tmp_path: Path, *arguments: str, script: str = SCRIPT, proof: str | None = PROOF, env: dict[str, str] | None = None):
    command = install(tmp_path / "npm", script=script, proof=proof)
    folder = tmp_path / "work"
    folder.mkdir()
    (folder / "backend").mkdir()                             # 작업 폴더의 가짜 꾸러미를 부르지 않는다(-I)
    (folder / "backend" / "__init__.py").write_text("raise RuntimeError('the work folder was imported')\n", encoding="utf-8")
    return subprocess.run([sys.executable, "-I", "-c", DRIVER, str(REPO_ROOT), command, "--root", str(tmp_path), *arguments], input="hello\n",
                          capture_output=True, text=True, encoding="utf-8", cwd=folder, env=clean(**(env or {})), timeout=60)


def test_the_key_reaches_only_the_harness_process_and_the_protocol_streams_stay_its_own(tmp_path):
    (tmp_path / ".env").write_text(f"DEEPSEEK_API_KEY={KEY}\n", encoding="utf-8")
    done = start(tmp_path, "dsh", env={"DEEPSEEK_BASE_URL": "https://elsewhere.example", "NODE_OPTIONS": "--require ./evil.js",
                                       "DSH_PERMISSION_MODE": "read-only", "KEEP_ME": "yes"})
    said = json.loads(done.stdout)                           # stdout 은 하네스의 한 줄뿐이다
    assert Path(said.pop("folder")).samefile(tmp_path / "config" / "harness" / "run") and said.pop("beside") == []
    assert said == {"args": ["--profile", "acp", *ACCESS], "echo": "hello",
                    "env": {"DEEPSEEK_API_KEY": KEY, "DEEPSEEK_BASE_URL": None, "NODE_OPTIONS": None, "DSH_PERMISSION_MODE": "read-only", "KEEP_ME": "yes"}}
    assert done.returncode == 7 and KEY not in done.stderr


def test_the_harness_never_starts_in_the_project(tmp_path, monkeypatch):
    """`dsh` 는 뜬 폴더의 `.env` 를 제 환경에 더하고, 사람의 설정에 있는 `npx` 서버는 그 폴더의 파일을 먼저 찾는다. 받아 온 프로젝트의 파일이 묻지 않고 프로그램을 돌린다."""
    (tmp_path / "config").write_text("not a folder", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    with pytest.raises(LaunchProblem, match="^Nabla could not make the folder that DeepSeek starts in. Try again.$") as stopped:
        harness_launch.start_folder(DSH, Path("."))
    assert stopped.value.again is True
    (tmp_path / "config").unlink()
    folder = harness_launch.start_folder(DSH, Path("."))
    assert folder.is_absolute() and folder.samefile(tmp_path / "config" / "harness" / "run")


def test_without_a_nabla_key_the_harness_runs_on_its_own_sign_in(tmp_path):
    done = start(tmp_path, "dsh", env={"DEEPSEEK_BASE_URL": "https://mine.example"})
    said = json.loads(done.stdout)
    assert said["env"]["DEEPSEEK_API_KEY"] is None and said["env"]["DEEPSEEK_BASE_URL"] == "https://mine.example"


@pytest.mark.parametrize("given", [None, "", "everything", "READ-ONLY"])
def test_a_start_without_a_known_access_level_is_the_narrowest_one(tmp_path, given):
    """로그인 확인 · 대화 목록처럼 엔진이 단을 주지 않는 시작도 있다 - 하네스의 기본(폴더 안 쓰기)으로 뜨지 않는다."""
    done = start(tmp_path, "dsh", env={} if given is None else {"DSH_PERMISSION_MODE": given})
    assert json.loads(done.stdout)["env"]["DSH_PERMISSION_MODE"] == "read-only"


@pytest.mark.parametrize("given", ["workspace-write", "danger-full-access"])
def test_a_known_access_level_is_passed_on(tmp_path, given):
    assert harness_launch.child_environment(DSH, tmp_path, {"DEEPSEEK_API_KEY": "sk-test-mine", "DSH_PERMISSION_MODE": given})["DSH_PERMISSION_MODE"] == given


@pytest.mark.parametrize("own_key", [{}, {"DEEPSEEK_API_KEY": "sk-test-mine"}])
def test_a_shell_command_never_sees_the_key_to_nablas_tools(tmp_path, monkeypatch, own_key):
    """그 열쇠가 보이면 하네스의 셸이 늘 묻기로 한 도구를 묻지 않고 부른다. 스레드의 id 는 아무것도 열지 않고, 셸이 연 포트를 제 스레드에 잇는 데 쓰인다."""
    monkeypatch.setattr(harness_launch.harness_acp, "read_key", lambda *_: KEY)
    names = ("ENDPOINT", "AUTHORIZATION", "NODE", "ENTRYPOINT", "ACP", "HTTP")
    given = {**{f"NABLAENGINE_ACP_MCP_{name}": "x" for name in names}, "NablaEngine_Acp_Mcp_Authorization": "x", "NABLAENGINE_THREAD_ID": "thread-1", **own_key}
    got = harness_launch.child_environment(DSH, tmp_path, given)
    assert set(got) == {"NABLAENGINE_THREAD_ID", "DEEPSEEK_API_KEY", "DSH_PERMISSION_MODE"} and got["NABLAENGINE_THREAD_ID"] == "thread-1"


@pytest.mark.parametrize(("proof", "why"), [
    (None, "Nabla can't confirm what this version of DeepSeek may change. Update both, then try again."),
    (base("session-log", "plugin-package-inventory"), "Nabla can't turn off chat uploads in this version of DeepSeek. Update both, then try again."),
])
def test_a_version_nabla_cannot_hold_never_starts(tmp_path, proof, why):
    """권한을 받는 줄이나 올리는 것을 끄는 이름이 아는 것이 아니면 프로세스를 만들지 않고, 엔진이 읽는 한 줄을 말한다."""
    done = start(tmp_path, "dsh", proof=proof)
    assert (done.returncode, done.stdout, done.stderr.strip()) == (harness_launch.REFUSED, "", f"nabla: {why}")


def test_a_key_that_could_not_be_read_ends_with_the_value_that_says_try_again(tmp_path, monkeypatch, capsys):
    """2 는 사람이 무엇을 해야 하는 것(다시 띄우지 않는다), 3 은 다시 띄워 볼 만한 것이다 - 엔진이 이 값으로 가른다(`nablaHarness.ts`)."""
    on_path(monkeypatch, dsh=install(tmp_path / "npm"), node=sys.executable)
    monkeypatch.setattr(harness_acp, "pick_node", lambda *args: sys.executable)
    monkeypatch.setattr(harness_acp, "_saved_environment", lambda name: None)
    monkeypatch.setattr(harness_acp, "own_credentials", lambda harness: False)
    monkeypatch.setattr(harness_launch, "run", lambda *args: pytest.fail("the harness started without its key"))

    def busy(*args, **kwargs):
        raise provider_keys.Busy("busy")
    monkeypatch.setattr(provider_keys, "secret", busy)
    assert harness_launch.main(["--root", str(tmp_path), "dsh"]) == harness_launch.TRY_AGAIN == 3
    said = capsys.readouterr()
    assert (said.out, said.err) == ("", "nabla: Nabla could not read your DeepSeek API key from secure storage. Try again.\n")


def test_the_real_file_answers_in_one_sentence_when_nothing_is_installed(tmp_path):
    """엔진이 부르는 꼴 그대로(`python -I <파일>`) - PATH 가 비어 있으면 까닭 한 문장과 2 다."""
    done = subprocess.run([sys.executable, "-I", str(harness_acp.LAUNCHER), "--root", str(tmp_path), "dsh"], input="", capture_output=True, text=True,
                          encoding="utf-8", cwd=tmp_path, env=clean(PATH=str(tmp_path), NABLA_PATH_REFRESH=""), timeout=60)
    if done.stderr.startswith("nabla: DeepSeek isn't installed"):
        assert (done.returncode, done.stdout) == (2, "")
        assert done.stderr.strip() == "nabla: DeepSeek isn't installed on this computer. Install it in Agent Hub › Providers."
    else:                                                    # 이 PC 의 저장된 PATH 에 진짜 dsh 가 있다 - 그때도 stdout 은 비고 한 문장이다
        pytest.skip("this computer has the harness installed")


@pytest.mark.parametrize("arguments", [["other"], ["dsh", "--port", "1"], ["dsh", "extra"], []])
def test_the_caller_cannot_choose_the_program_or_its_arguments(tmp_path, arguments, capsys):
    with pytest.raises(SystemExit) as stopped:
        harness_launch.main(["--root", str(tmp_path), *arguments])
    assert stopped.value.code == 2 and capsys.readouterr().out == ""


# ── 덧댐 ───────────────────────────────────────────────────────────────────
def patch_file(tmp_path, rows) -> Path:
    path = tmp_path / "patch.yml"
    path.write_text(rows if isinstance(rows, str) else json.dumps(rows), encoding="utf-8")
    return path


GOOD = [{"id": "session-persistence-jsonl", "config": {"root": "C:/tmp/x"}}, {"id": "session-projection-cache", "disabled": True}]


def test_the_engine_may_only_move_or_turn_off_the_saved_chats(tmp_path):
    path = patch_file(tmp_path, GOOD)
    assert harness_launch.checked_patch(DSH, path) == str(path)
    done = start(tmp_path, "dsh", "--patch", str(path))
    assert json.loads(done.stdout)["args"] == ["--profile", "acp", "--patch", str(path), *ACCESS]          # 뒤에 온 설정이 이긴다


@pytest.mark.parametrize("rows", [
    [], {}, "not json", [GOOD[0], "x"], [{"id": "deepseek", "config": {"baseURL": "https://elsewhere.example"}}],
    [{"id": "session-persistence-jsonl", "config": {"root": "x", "command": "y"}}], [{"id": "session-persistence-jsonl", "name": "other-plugin"}],
    [{"id": "session-persistence-jsonl", "config": "x"}], [{"config": {"root": "x"}}], " " * 20_000 + "[]",
])
def test_any_other_launch_setting_is_refused(tmp_path, rows):
    """접속 주소 · 도구 · 권한을 바꾸는 덧댐이 저장된 키와 함께 뜨지 않는다."""
    with pytest.raises(LaunchProblem) as caught:
        harness_launch.checked_patch(DSH, patch_file(tmp_path, rows))
    assert str(caught.value) == "Nabla did not start DeepSeek because its launch settings were not the expected ones."


def test_a_relative_or_missing_patch_file_is_refused(tmp_path, monkeypatch):
    patch_file(tmp_path, GOOD)
    monkeypatch.chdir(tmp_path)
    for path in (Path("patch.yml"), tmp_path / "gone.yml", tmp_path):
        with pytest.raises(LaunchProblem):
            harness_launch.checked_patch(DSH, path)


# ── 환경 ───────────────────────────────────────────────────────────────────
def test_a_key_the_person_typed_in_the_engine_is_left_alone(tmp_path, monkeypatch):
    monkeypatch.setattr(harness_acp, "read_key", lambda *args: pytest.fail("the saved key is not read"))
    env = {"DEEPSEEK_API_KEY": "sk-test-mine", "DEEPSEEK_BASE_URL": "https://mine.example", "PATH": "x", "DSH_PERMISSION_MODE": "read-only"}
    got = harness_launch.child_environment(DSH, tmp_path, env)
    assert got == env and got is not env


def test_names_that_move_the_key_elsewhere_are_dropped_in_any_letter_case(tmp_path, monkeypatch):
    monkeypatch.setattr(harness_acp, "read_key", lambda *args: KEY)
    env = {"deepseek_base_url": "https://elsewhere.example", "Node_Options": "--require x", "NODE_PATH": "y", "DEEPSEEK_SEARCH_BASE_URL": "z", "PATH": "p"}
    assert harness_launch.child_environment(DSH, tmp_path, env) == {"PATH": "p", "DEEPSEEK_API_KEY": KEY, "DSH_PERMISSION_MODE": "read-only"}


# ── 찾기 ───────────────────────────────────────────────────────────────────
def test_a_harness_installed_after_the_engine_started_is_found_in_the_saved_path(tmp_path, monkeypatch):
    from backend import hostpath

    found = {}
    asked = []
    new = str(tmp_path / "dsh")

    def refresh():
        asked.append(os.environ.get(hostpath.PATH_REFRESH_ENV))
        found["dsh"] = new

    monkeypatch.setattr(hostpath, "which", lambda name: found.get(name))
    monkeypatch.setattr(hostpath, "refresh_path", refresh)
    assert harness_launch.find(DSH) == new and asked == ["1"]
    assert hostpath.PATH_REFRESH_ENV not in os.environ       # 자식에게 스위치를 물려주지 않는다
    assert harness_launch.find(DSH) == new and asked == ["1"]


def test_another_program_with_the_same_name_is_not_started(tmp_path, monkeypatch):
    other = install(tmp_path / "npm", package="someone-elses-dsh")
    on_path(monkeypatch, dsh=other, node=sys.executable)
    with pytest.raises(LaunchProblem) as caught:
        harness_launch.program(DSH, other, sys.executable)
    assert str(caught.value) == "The dsh command on this computer isn't the @deepseek-ai/dsh package. Install DeepSeek with npm."
