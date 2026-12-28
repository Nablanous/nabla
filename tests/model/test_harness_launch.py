"""채팅 엔진이 하네스를 띄우는 문(`backend/harness_launch.py`, D880) - 무엇을 띄우고, 무엇을 넘기고, 못 띄울 때 무엇을 말하는가.

- 진짜 프로세스 하나를 엔진처럼 작업 폴더에서 띄운다. 하네스는 임시 폴더의 가짜 npm 패키지이고 Node 자리에는 이 파이썬이 선다 - dsh · Node · 네트워크는 없다.
- 키는 지어낸 글이고, 하네스 프로세스의 환경 밖(명령줄 · stdout · stderr)에 나오지 않는다.
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import subprocess
import sys
import tempfile
from dataclasses import replace
from pathlib import Path

import httpx
import pytest

from _fake_harness import PROOF, base, install, on_path
from _optional import needs
from _paths import REPO_ROOT
from backend import harness_acp, harness_launch, hostpath, procinfo, provider_keys, storage
from backend.executor.adapters import isolation
from backend.harness_acp import LaunchProblem
from backend.spend_gate import COST_BOUND_UNAVAILABLE
from backend.spend_guard import Denied

DSH = harness_acp.HARNESSES["dsh"]
#: 띄우개가 늘 맨 뒤에 붙이는 권한 설정
ACCESS = ["--patch", str(harness_acp.LAUNCHER.parent / "harness_patches" / "dsh-access.yml")]
KEY = "sk-test-NOT-A-REAL-KEY-" + "9d02"
#: 가짜 하네스 - 받은 인자와 관심 있는 환경 이름과 제 폴더를 한 줄로 말하고, stdin 의 한 줄을 되돌린다
SCRIPT = ("import json, os, sys\n"
          "names = ['DEEPSEEK_API_KEY', 'DEEPSEEK_BASE_URL', 'NODE_OPTIONS', 'DSH_PERMISSION_MODE', 'NABLA_DSH_AGENT', 'KEEP_ME']\n"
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
                    "env": {"DEEPSEEK_API_KEY": KEY, "DEEPSEEK_BASE_URL": None, "NODE_OPTIONS": None, "DSH_PERMISSION_MODE": "read-only", "NABLA_DSH_AGENT": "none",
                            "KEEP_ME": "yes"}}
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


def test_an_agent_is_passed_on_as_the_path_of_its_file(tmp_path):
    """지침은 명령줄에도 환경에도 없다. 물려받은 값은 쓰지 않는다 - 에이전트가 없는 채팅은 없다고 말한다."""
    path = tmp_path / "agent.json"
    path.write_text('{"instructions": "MY-SECRET-PLAN", "readOnly": false}', encoding="utf-8")
    done = start(tmp_path, "dsh", "--agent", str(path), env={"NABLA_DSH_AGENT": "C:/someone/else.json"})
    said = json.loads(done.stdout)
    assert said["args"] == ["--profile", "acp", *ACCESS] and said["env"]["NABLA_DSH_AGENT"] == str(path) and "MY-SECRET-PLAN" not in done.stdout + done.stderr
    assert harness_launch.agent_environment(DSH, None) == {"NABLA_DSH_AGENT": "none"}


def test_an_agent_never_starts_without_its_instructions():
    """작업 폴더에서 찾게 될 상대 경로와, 지침을 걸 줄 모르는 하네스는 지침 없이 뜨지 않고 멈춘다."""
    for harness, path in ((DSH, Path("agent.json")), (replace(DSH, agent_env=""), Path(__file__).resolve())):
        with pytest.raises(LaunchProblem, match="^Nabla could not give DeepSeek this agent's instructions.$"):
            harness_launch.agent_environment(harness, path)
    assert harness_launch.agent_environment(replace(DSH, agent_env=""), None) == {}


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


# ── 팀의 한 걸음(`HarnessAcpAdapter`) - 프로그램은 돈도 키도 쥐지 않는다 ────────────────────────
MODEL = "deepseek-official/deepseek-flash"
#: 팀의 한 걸음이 고쳐 적는 항목까지 든 판
TEAM_PROOF = PROOF + "".join(f"    - id: {row}\n" for package, _file, row in DSH.team_rows if package.endswith("/dsh-base"))
#: 가짜 하네스의 팀 한 걸음 - ACP 로 말하고, 제가 받은 것을 모두 적고, 받은 주소로 모델을 한 번 부른 답을 그대로 말한다
STEP = """import json, os, sys, urllib.error, urllib.request
settings = json.load(open(sys.argv[-1], encoding='utf-8'))
address = next(row for row in settings if row['id'] == 'llm-deepseek')['config']['baseURL']
options = [{'id': 'model', 'category': 'model', 'type': 'select', 'currentValue': 'x', 'options': [{'value': '["deepseek-official","deepseek-flash"]', 'name': 'Flash'}]},
           {'id': 'reasoning_effort', 'category': 'thought_level', 'type': 'select', 'currentValue': 'high', 'options': [{'value': 'max', 'name': 'Max'}]}]
seen = {'args': sys.argv[1:], 'env': dict(os.environ), 'settings': settings, 'folder': os.getcwd(), 'sent': [], 'beside': os.listdir(os.path.dirname(sys.argv[-1]))}

def answer(message, result):
    print(json.dumps({'jsonrpc': '2.0', 'id': message['id'], 'result': result}), flush=True)

def model(text):
    body = {'model': 'deepseek-flash', 'max_tokens': 16384, 'stream': True, 'messages': [{'role': 'user', 'content': text}]}
    request = urllib.request.Request(address + '/v1/messages', json.dumps(body).encode(), {'content-type': 'application/json', 'x-api-key': os.environ['DEEPSEEK_API_KEY']})
    try:
        events = [json.loads(row[5:]) for row in urllib.request.urlopen(request, timeout=20).read().decode().splitlines() if row.startswith('data:')]
        return ''.join(event['delta'].get('text', '') for event in events if event['type'] == 'content_block_delta')
    except urllib.error.HTTPError as refused:
        return 'refused ' + str(refused.code)

for line in sys.stdin:
    message = json.loads(line)
    method, params = message.get('method'), message.get('params') or {}
    if method == 'initialize':
        answer(message, {'protocolVersion': 1, 'agentCapabilities': {'sessionCapabilities': {'resume': {}}}, 'agentInfo': {'name': 'dsh', 'version': '0.3.0'}})
    elif method == 'session/new' and 'STEP_SERVER_FAILS' in os.environ:
        details = {'details': 'mcp-client(' + os.environ['STEP_SERVER_FAILS'] + '): initial connection or tool synchronization failed'}
        print(json.dumps({'jsonrpc': '2.0', 'id': message['id'], 'error': {'code': -32603, 'message': 'Internal error', 'data': details}}), flush=True)
    elif method == 'session/new':
        seen['servers'] = [server['name'] for server in params['mcpServers']]
        seen['programs'] = [[server['command'], *server['args']] for server in params['mcpServers']]
        answer(message, {'sessionId': 's-1', 'configOptions': options})
    elif method == 'session/set_config_option':
        seen['sent'].append([params['configId'], params['value']])
        answer(message, {'configOptions': options})
    elif method == 'session/prompt':
        said = model(params['prompt'][0]['text'])
        for number, (name, given) in enumerate(json.loads(os.environ.get('STEP_CALLS', '[]'))):
            for update in ({'sessionUpdate': 'tool_call', 'title': name, 'kind': 'other', 'status': 'in_progress', 'rawInput': given},
                           {'sessionUpdate': 'tool_call_update', 'status': 'completed', 'content': [{'type': 'content', 'content': {'type': 'text', 'text': 'done'}}]}):
                print(json.dumps({'jsonrpc': '2.0', 'method': 'session/update', 'params': {'sessionId': 's-1', 'update': {**update, 'toolCallId': str(number)}}}), flush=True)
        with open(os.environ['STEP_LOG'], 'w', encoding='utf-8') as log:
            json.dump(seen, log)
        if 'STEP_FAILS' in os.environ:
            print(json.dumps({'jsonrpc': '2.0', 'id': message['id'], 'error': {'code': -32603, 'message': os.environ['STEP_FAILS']}}), flush=True)
            continue
        update = {'sessionUpdate': 'agent_message_chunk', 'content': {'type': 'text', 'text': said}}
        print(json.dumps({'jsonrpc': '2.0', 'method': 'session/update', 'params': {'sessionId': 's-1', 'update': update}}), flush=True)
        answer(message, {'stopReason': 'refusal' if said.startswith('refused') else 'end_turn'})
"""


class Door:
    """비용 문 노릇을 하는 훅 - 짝 하나에 서고, 무엇을 묻고 무엇으로 정산했는지 적는다. `deny` 면 보내지 않는다."""

    def __init__(self, model: str = MODEL, deny: str | None = None):
        self.pair, self.deny, self.asked, self.settled = {"model": model}, deny, [], []

    def reserve(self, body: dict) -> object:
        self.asked.append(body)
        return Denied("approval_exhausted", self.deny) if self.deny else self

    def settle(self, usage: dict | None = None, finish: str | None = None) -> None:
        self.settled.append((dict(usage) if usage else None, finish))


@pytest.fixture
def step(tmp_path, monkeypatch):
    """팀의 한 걸음을 가짜 하네스로 돌린다 -> (답, 프로그램이 받은 것(뜨지 않았으면 None), 벤더에게 나간 요청들). 키는 지어낸 글이다."""
    from backend.executor.adapters import build_adapter
    from backend.executor.adapters.acp_cli import HarnessAcpAdapter

    command = install(tmp_path / "npm", script=STEP, proof=TEAM_PROOF)
    on_path(monkeypatch, dsh=command, node=sys.executable)
    monkeypatch.setattr(harness_acp, "pick_node", lambda harness, given, environ: sys.executable)
    monkeypatch.setattr(harness_acp, "read_key", lambda harness, root: KEY)
    monkeypatch.setenv("STEP_LOG", str(tmp_path / "step.log"))
    monkeypatch.setenv("DEEPSEEK_API_KEY", KEY + "-of-the-server")
    monkeypatch.setenv("DEEPSEEK_BASE_URL", "https://elsewhere.invalid")
    for name in ("DSH_NABLA_ATTACHMENTS", "DSH_WEB_FETCH_PROVIDER", "DSH_TELEMETRY_DISABLED"):
        monkeypatch.setenv(name, "of-the-server")
    monkeypatch.setenv("NABLA_CLI_HOME", str(tmp_path / "cli-home"))
    entry = next(row for row in json.loads((REPO_ROOT / "registry" / "models.json").read_text(encoding="utf-8")) if row["id"] == "dsh-acp")
    assert type(build_adapter(entry)) is HarnessAcpAdapter
    left, told = [], []

    def vendor(request: httpx.Request) -> httpx.Response:
        left.append(request)
        events = [{"type": "message_start", "message": {"usage": {"input_tokens": 9, "output_tokens": 1}}},
                  {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "The model's words"}},
                  {"type": "message_delta", "delta": {"stop_reason": "end_turn"}, "usage": {"output_tokens": 4}}, {"type": "message_stop"}]
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, content="".join(f"event: {event['type']}\ndata: {json.dumps(event)}\n\n" for event in events).encode())

    def run(door: object, **node: object):
        work = tmp_path / "project"
        work.mkdir(exist_ok=True)
        spec = {"id": "n", "model": {"submodel": MODEL}, **({"_spend_guard": door} if door is not None else {}), **node}
        got = asyncio.run(HarnessAcpAdapter(entry, transport=httpx.MockTransport(vendor)).call(
            "Say it", spec, work, timeout=40, permission=str(node.get("permission", "plan")), on_progress=told.append))
        log = tmp_path / "step.log"
        return got, json.loads(log.read_text(encoding="utf-8")) if log.is_file() else None, left
    run.told = told
    return run


@pytest.mark.parametrize("mode", ["isolated", "inherit"])
def test_a_step_of_a_team_pays_through_nabla_and_its_program_never_holds_the_key(step, mode):
    door = Door()
    got, seen, left = step(door, harness_mode=mode, effort="max")
    assert (got.ok, got.text, got.error) == (True, "The model's words", None)
    assert KEY not in json.dumps(seen) and "DEEPSEEK_BASE_URL" not in seen["env"]                     # 받은 열쇠는 중계의 것이고, 다른 주소로 가게 하는 이름도 없다
    (request,), (asked,) = left, door.asked
    assert str(request.url) == "https://api.deepseek.com/anthropic/v1/messages" and request.headers["x-api-key"] == KEY
    assert json.loads(request.content) == asked and asked["model"] == "deepseek-flash"
    assert [finish for _usage, finish in door.settled] == ["end_turn"] and (got.tokens["input"], got.tokens["output"]) == (9, 4)
    assert seen["sent"] == [["model", '["deepseek-official","deepseek-flash"]'], ["reasoning_effort", "max"]]
    assert seen["env"]["DSH_PERMISSION_MODE"] == "read-only" and seen["env"]["NABLA_DSH_AGENT"] == "team"
    assert Path(seen["folder"]).name == "run" and not Path(seen["args"][-1]).parent.exists()          # 프로젝트 안에서 뜨지 않고, 걸음의 폴더는 남지 않는다
    # 서버의 환경에 있던 하네스의 설정은 물려받지 않는다 - 읽어도 되는 폴더를 더하는 이름도 있다. 사람이 끈 것은 꺼진 채다
    assert {name for name in seen["env"] if name.upper().startswith("DSH_")} == {"DSH_HOME", "DSH_PERMISSION_MODE", "DSH_TELEMETRY_DISABLED",
                                                                                 *(["DSH_AGENTS_HOME"] if mode == "isolated" else [])}


def test_what_a_step_reads_stays_in_a_folder_that_goes_with_it(step, tmp_path):
    """`dsh` 는 도구의 긴 답을 임시 폴더의 제 폴더에 두고 지우지 않는다. 대화를 이어 갈 걸음의 것만 그 노드의 폴더에 남는다."""
    def kept(seen):
        return {row["id"]: Path(row["config"]["root"]) for row in seen["settings"] if "root" in row.get("config", {})}

    _got, alone, _left = step(Door())
    folder = Path(alone["args"][-1]).parent
    assert kept(alone) == {"session-persistence-jsonl": folder / "sessions", "spill-local": folder / "spill"} and "owner.json" in alone["beside"]
    _got, goes_on, _left = step(Door(), memory="session")
    node = kept(goes_on)["spill-local"].parent
    assert kept(goes_on) == {"session-persistence-jsonl": node / "sessions", "spill-local": node / "spill"}
    assert node.is_dir() and node.is_relative_to((tmp_path / "cli-home").resolve()) and not Path(goes_on["args"][-1]).parent.exists()


def test_the_folder_of_a_step_whose_nabla_died_is_removed_at_the_next_start(tmp_path, monkeypatch):
    """걸음의 폴더에는 읽은 것이 있다. 임자가 죽은 것이 분명할 때만 지운다 - 살아 있거나, 다른 컴퓨터의 것이거나, 임자를 모르면 그대로 둔다."""
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    said = subprocess.run([sys.executable, "-c", "import json; from backend import procinfo; print(json.dumps(procinfo.self_identity('step')))"], cwd=REPO_ROOT, capture_output=True,
                          text=True, timeout=30, check=True).stdout
    owners = {"nabla-harness-dead": said, "nabla-harness-other": json.dumps({**json.loads(said), "platform": "elsewhere"}), "nabla-harness-list": "[]", "nabla-harness-broken": "{",
              "nabla-harness-odd": json.dumps({"pid": "1", "started_at": None, "platform": sys.platform}), "nabla-harness-none": None, "another-dead": said}
    for name, owner in owners.items():
        (tmp_path / name / "home").mkdir(parents=True)
        if owner is not None:
            (tmp_path / name / "owner.json").write_text(owner, encoding="utf-8")
    (tmp_path / "nabla-harness-file").write_text(said, encoding="utf-8")
    mine = harness_launch.step_folder()
    assert mine.parent == tmp_path and json.loads((mine / "owner.json").read_text(encoding="utf-8")) == procinfo.self_identity("step")
    harness_launch.sweep_left()
    assert {path.name for path in tmp_path.iterdir()} == {mine.name, "nabla-harness-file", *owners} - {"nabla-harness-dead"}


def test_a_long_path_in_the_folder_of_a_step_is_removed_too(tmp_path, monkeypatch):
    """하네스는 대화의 폴더를 작업 폴더의 이름으로 짓고 한글 한 자를 다섯 자로 적는다 - 그 안의 경로는 Windows 의 259자를 넘기도 한다."""
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    folder = harness_launch.step_folder()
    deep = isolation._long(folder / "sessions" / ("~d55c" * 40) / "session-0123456789ab")
    deep.mkdir(parents=True)
    (deep / "session.v4.jsonl.zstd").write_bytes(b"what the step read")
    assert len(str(deep)) > 260
    harness_launch.drop_step(folder)
    assert list(tmp_path.iterdir()) == []
    harness_launch.drop_step(folder)                                            # 이미 없는 것은 지운 것이다


def test_a_folder_that_could_not_be_removed_says_whose_it_is_until_the_next_start(tmp_path, monkeypatch):
    """아직 도는 프로그램이 쥔 파일은 지워지지 않는다. 임자를 적은 파일까지 지우면 그 폴더는 누구의 것인지 모르는 것이 되어 영영 남는다."""
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    folder = harness_launch.step_folder()
    (folder / "home").mkdir()
    (folder / "home" / "held").write_text("x", encoding="utf-8")
    (folder / "read.txt").write_text("what the step read", encoding="utf-8")
    erase = isolation.erase
    monkeypatch.setattr(isolation, "erase", lambda path: path.name != "home" and erase(path))
    harness_launch.drop_step(folder)
    assert {path.name for path in folder.iterdir()} == {"home", "owner.json"}
    monkeypatch.setattr(isolation, "erase", erase)
    harness_launch.sweep_left()
    assert folder.is_dir()                                                      # 임자가 살아 있다
    monkeypatch.setattr(procinfo, "alive", lambda *_owner: False)
    harness_launch.sweep_left()
    assert not folder.exists()


@needs("backend.mcp")
def test_a_server_the_person_chose_starts_only_where_its_tools_may_run(step, tmp_path, monkeypatch):
    """전체 권한이 아니면 그 서버의 도구는 모두 거절된다. 띄우면 사람의 프로그램만 돌고 모델은 쓰지 못할 도구를 본다. 빠진 것은 걸음의 줄과 기록에 말한다. Nabla 자신의 다리는 어느 권한에나
    붙는다."""
    from backend import repository_runtime
    from backend.mcp import registry

    monkeypatch.setattr(storage, "registry_dir", lambda: tmp_path)
    registry.save_server({"id": "files", "name": "My files", "transport": "stdio", "command": sys.executable})
    registry.save_server({"id": "off", "transport": "stdio", "command": sys.executable, "enabled": False})
    memory = {"name": "nabla-memory", "command": sys.executable, "args": [], "env": {}}
    for permission, servers in (("plan", ["nabla-memory"]), ("edits", ["nabla-memory"]), ("full", ["nabla-memory", "files"])):
        step.told.clear()
        got, seen, _left = step(Door(), permission=permission, mcp=["files", "off", "gone"], _memory_mcp=memory)
        assert got.ok and seen["servers"] == servers, permission
        left_out = [] if permission == "full" else ["My files"]
        assert got.native["acp"].get("servers_not_started", []) == left_out
        assert [event["text"] for event in step.told if event["kind"] == "status"] == ["MCP servers not started, because this step doesn't have full access: My files"] * len(left_out)
    monkeypatch.setattr(repository_runtime, "mcp_allowed", lambda _server: True)                   # 묶음이 데려온 서버의 id 는 해시다 - 사람이 아는 이름으로 말한다
    carried = {"id": "rb_" + "0" * 29, "source": "repository_bundle", "bundle": "writing", "server_name": "search"}
    got, seen, _left = step(Door(), permission="edits", mcp=["files", carried["id"]], repository_context={"mcp_servers": [carried]})
    assert seen["servers"] == [] and got.native["acp"]["servers_not_started"] == ["My files", "search"]


@needs("backend.mcp")
def test_a_server_whose_program_is_named_without_a_path_starts_too(step, tmp_path, monkeypatch):
    """하네스는 절대 경로가 아닌 명령을 받으면 세션을 열지 않는다. 사람은 보통 `npx` 처럼 이름만 적는다. 이 PC 에 없는 프로그램은 모델을 부르기 전에 그 도구의 이름과 함께 말한다."""
    from backend.mcp import registry

    monkeypatch.setattr(storage, "registry_dir", lambda: tmp_path)
    registry.save_server({"id": "files", "name": "My files", "transport": "stdio", "command": "npx", "args": ["-y", "files-server"]})
    found = {"npx": sys.executable}
    which = hostpath.which
    monkeypatch.setattr(hostpath, "which", lambda name: found.get(name) or which(name))
    got, seen, _left = step(Door(), permission="full", mcp=["files"])
    assert got.ok and seen["programs"] == [[sys.executable, "-y", "files-server"]]
    (tmp_path / "step.log").unlink()
    for elsewhere in ({}, {"npx": "npx"}):                                      # PATH 의 상대 경로에서 찾은 것은 작업 폴더의 파일일 수 있다
        found = elsewhere
        door = Door()
        got, seen, _left = step(door, permission="full", mcp=["files"])
        assert (got.ok, got.error) == (False, "acp: My files needs npx, which Nabla can't start here. Install it or remove the tool.")
        assert seen is None and door.asked == []


@needs("backend.mcp")
@pytest.mark.parametrize("server, why", [("files", "My files did not start. Check this tool or remove it from the agent."), ("nabla-memory", "Nabla's own tools did not start. Run this again.")])
def test_a_server_that_does_not_start_is_named(step, tmp_path, monkeypatch, server, why):
    """하네스는 도구 서버가 하나라도 못 뜨면 세션을 열지 않고 `Internal error` 라고만 한다. 어느 것인지는 오류의 자료에 있다."""
    from backend.mcp import registry

    monkeypatch.setattr(storage, "registry_dir", lambda: tmp_path)
    registry.save_server({"id": "files", "name": "My files", "transport": "stdio", "command": sys.executable})
    monkeypatch.setenv("STEP_SERVER_FAILS", server)
    got, _seen, left = step(Door(), permission="full", mcp=["files"])
    assert (got.ok, got.error, left) == (False, f"acp: {why}", [])


def test_an_error_of_the_program_never_shows_the_key(step, monkeypatch):
    monkeypatch.setenv("STEP_FAILS", f"401 for {KEY}: no such key")
    got, _seen, _left = step(Door())
    assert not got.ok and "no such key" in got.error and KEY not in got.error


def test_a_person_watching_a_step_sees_what_each_tool_works_on(step, monkeypatch):
    """dsh 는 모든 도구를 `other` 라 하고 이름만 말한다. 화면과 기록에는 고친 파일과 줄 수, 명령, 주소, 찾는 글이 선다."""
    patch = "*** Begin Patch\n*** Update File: src/b.py\n@@\n-old\n+new\n*** Add File: src/c.py\n+x\n*** End Patch"
    calls = [("write", {"file_path": "a.txt", "content": "one\ntwo\n"}, ("write", "write", "a.txt", 2, 0)),
             ("edit", {"file_path": "a.txt", "old_string": "one", "new_string": "1\n1b"}, ("write", "edit", "a.txt", 2, 1)),
             ("apply_patch", {"input": patch}, ("write", "apply_patch", "src/b.py", None, None)),
             ("read", {"file_path": "a.txt"}, ("tool", "read", "a.txt", None, None)),
             ("pwsh", {"command": "Get-ChildItem", "description": "List the files"}, ("tool", "shell", "Get-ChildItem", None, None)),
             ("web_fetch", {"url": "https://example.com/a?token=synthetic1234value"}, ("tool", "web_fetch", "https://example.com/a?token=<redacted>", None, None)),
             ("grep", {"pattern": "class .*Door"}, ("tool", "grep", "class .*Door", None, None)),
             ("subagent", {"description": "Check the file", "prompt": "Read a.txt"}, ("tool", "subagent", "Check the file", None, None)),
             ("mcp__nabla-memory__memory_search", {"query": "greeting"}, ("tool", "mcp__nabla-memory__memory_search", "greeting", None, None))]
    monkeypatch.setenv("STEP_CALLS", json.dumps([call[:2] for call in calls]))
    got, _seen, _left = step(Door())
    assert got.ok and got.native["acp"]["tool_calls"] == {"edit": 3, "read": 1, "execute": 1, "fetch": 1, "search": 1, "other": 2}
    shown = [event for event in step.told if event["kind"] in ("tool", "write")]
    assert [(e["kind"], e["tool"], e["target"], e.get("added"), e.get("removed")) for e in shown] == [call[2] for call in calls]
    assert shown[2]["action"]["paths"] == ["src/b.py", "src/c.py"]
    long = harness_acp._dsh_tool_call({"title": "apply_patch", "rawInput": {"input": "\n" * 200_000 + patch}})           # 빈 줄이 아주 많은 글도 바로 읽는다
    assert [one["path"] for one in long["locations"]] == ["src/b.py", "src/c.py"]


def test_chat_and_teams_name_the_tools_of_dsh_alike():
    source = (REPO_ROOT / "runtime" / "packages" / "provider-acp-registry" / "src" / "server" / "deepseekAcp.ts").read_text(encoding="utf-8")
    table = source.split("const TOOL_KINDS")[1].split("= {")[1].split("};")[0]
    assert dict(re.findall(r'(\w+): "(\w+)"', table)) == harness_acp.DSH_TOOLS


def test_a_step_nobody_approved_the_cost_of_starts_no_program(step):
    """문이 없거나, 문이 선 짝과 다른 모델이거나, 이 하네스가 부르지 못하는 이름이면 띄우지도 보내지도 않는다."""
    other = Door("deepseek-official/deepseek-v4-pro")
    for door in (None, other, object()):
        got, seen, left = step(door)
        assert (got.ok, got.error, seen, left) == (False, COST_BOUND_UNAVAILABLE, None, [])
    assert other.asked == []


def test_a_version_whose_limits_nabla_cannot_set_chats_but_takes_no_step(step, tmp_path, monkeypatch):
    """이름이 바뀐 항목의 덧댐은 조용히 무시된다 - 걸리지 않은 상한으로 돌리지 않는다."""
    command = install(tmp_path / "newer", script=STEP, proof=TEAM_PROOF.replace("- id: subagent\n", "- id: subagents\n"))
    on_path(monkeypatch, dsh=command, node=sys.executable)
    assert harness_launch.program(DSH, command, sys.executable)[0] == sys.executable
    got, seen, left = step(Door())
    assert (got.ok, got.error, seen, left) == (False, "Nabla can't set a team's limits in this version of DeepSeek. Update both, then try again.", None, [])


def test_a_request_past_the_approved_budget_is_not_sent_and_says_so(step):
    why = "api: spend limit reached (the approved budget is used up)"
    got, seen, left = step(Door(deny=why))
    assert (got.ok, got.text, got.error, left) == (False, "", why, []) and KEY not in json.dumps(seen)      # 프로그램이 한 말이 아니라 비용 문의 말이다


@pytest.mark.parametrize("trouble, says", [
    (None, "Your DeepSeek API key is missing in Nabla. Add it in Agent Hub › Providers."),
    (LaunchProblem("Nabla cannot read your DeepSeek API key now.", again=True), "Nabla cannot read your DeepSeek API key now."),
])
def test_a_step_without_a_key_says_where_to_add_it_and_starts_nothing(step, monkeypatch, trouble, says):
    """dsh 자신의 로그인으로는 팀에서 돌지 않는다 - 그 요청은 Nabla 가 셀 수 없다."""
    def key(harness, root):
        if trouble is not None:
            raise trouble
        return None

    monkeypatch.setattr(harness_acp, "read_key", key)
    door = Door()
    got, seen, left = step(door)
    assert (got.ok, got.error, seen, left, door.asked) == (False, says, None, [], [])
