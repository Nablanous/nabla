"""MCP 처리 코드(`backend/mcp`)가 없는 설치에서도 코어가 import 되고 앱이 서는가(owner 2026-11-14 19:02 결정 — 공개판에는 그 꾸러미가 없다).

새 프로세스에서 `backend.mcp` 를 import 할 수 없게 막고(그 꾸러미를 지운 공개판과 같은 `ModuleNotFoundError`), 앱을 띄워 `/health` · 인증 문 ·
코어 읽기 몇을 친다. 공개판에서는 막을 것이 애초에 없어 같은 시험이 그대로 돈다. 코어 모듈이 모듈 맨 위에서 `backend.mcp` 를 다시 부르면 여기서 빨갛다 —
그 자리는 `backend.optional_modules.lazy` 로 처음 쓸 때 읽는다.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys

from _paths import REPO_ROOT
from backend import optional_modules
from _optional import needs

PROBE = r'''
import json, sys
class NoMcp:
    def find_spec(self, name, path=None, target=None):
        if name == "backend.mcp" or name.startswith("backend.mcp."):
            raise ModuleNotFoundError(f"No module named {name!r}", name=name)
sys.meta_path.insert(0, NoMcp())
from fastapi.testclient import TestClient
from backend import main
import backend.cli  # noqa: F401 - CLI 진입점도 MCP 없이 import 된다
app = main.create_app(remote_oauth=True)
out = {"remote_oauth": app.state.remote_oauth, "mcp_loaded": any(n.startswith("backend.mcp") for n in sys.modules)}
with TestClient(app, base_url="http://127.0.0.1:8000") as client:
    out["health"] = client.get("/health").status_code
    out["no_auth"] = client.get("/api/settings").status_code
    head = {"Authorization": "Bearer " + sys.argv[1]}
    out["reads"] = {p: client.get(p, headers=head).status_code for p in ("/api/settings", "/api/structures", "/api/runs", "/api/connections", "/api/tasks")}
    # MCP 로 도는 화면의 라우트는 없고(Apps · 개인 에이전트 깨우기) 화면에 그것을 숨기라는 표지가 간다(D663)
    out["features"] = client.get("/api/settings", headers=head).json().get("features")
    out["absent"] = {p: client.get(p, headers=head).status_code for p in ("/api/apps/catalog", "/api/apps/requests", "/api/pa-wake")}
print(json.dumps(out))
'''


def test_the_core_imports_and_serves_without_mcp(tmp_path):
    token = "fixture-token-for-the-no-mcp-probe-0123456789"
    env = {**os.environ, "NABLA_MOCK": "1", "NABLA_ROOT": str(tmp_path), "NABLA_API_TOKEN": token, "NABLA_DISABLE_SCHEDULER": "1"}
    done = subprocess.run([sys.executable, "-c", PROBE, token], cwd=REPO_ROOT, env=env, capture_output=True, text=True, timeout=240)
    assert done.returncode == 0, done.stderr[-3000:]
    out = json.loads(done.stdout.strip().splitlines()[-1])
    assert out == {"remote_oauth": False, "mcp_loaded": False, "health": 200, "no_auth": 401,
                   "reads": {"/api/settings": 200, "/api/structures": 200, "/api/runs": 200, "/api/connections": 200, "/api/tasks": 200},
                   "features": {"mcp": False, "del": False}, "absent": {"/api/apps/catalog": 404, "/api/apps/requests": 404, "/api/pa-wake": 404}}


ENTRIES_PROBE = r'''
import contextlib, io, json, sys
class NoMcp:
    def find_spec(self, name, path=None, target=None):
        if name == "backend.mcp" or name.startswith("backend.mcp."):
            raise ModuleNotFoundError(f"No module named {name!r}", name=name)
sys.meta_path.insert(0, NoMcp())
from fastapi.testclient import TestClient
from backend import cli, main
out = {"http": {}, "cli": {}}
server = {"id": "synthetic-server", "transport": "stdio", "command": "synthetic-mcp"}
with TestClient(main.create_app(), base_url="http://127.0.0.1:8000", raise_server_exceptions=False) as client:
    head = {"Authorization": "Bearer " + sys.argv[1]}
    for method, path, body in (("GET", "/api/mcp/servers", None), ("POST", "/api/mcp/servers/probe", server),
                               ("POST", "/api/mcp/servers?create=1", server), ("DELETE", "/api/mcp/servers/synthetic-server", None),
                               # 틀린 본문 · 질의도 검사(422)보다 이 판에 없다는 답(404)이 먼저다(k2 의 census 64 (3))
                               ("POST", "/api/mcp/servers/probe#empty", {}), ("POST", "/api/mcp/servers#empty", {}),
                               ("POST", "/api/mcp/servers/probe#wrong", {"id": 7, "transport": ["stdio"]}),
                               ("POST", "/api/mcp/servers?create=synthetic-not-a-bool", server)):
        answer = client.request(method, path.split("#")[0], headers=head, json=body)
        out["http"][f"{method} {path}"] = [answer.status_code, answer.json().get("detail") if answer.headers.get("content-type", "").startswith("application/json") else answer.text[:80]]
for argv in (["mcp", "--connection", "ops-bot"], ["mcp", "call", "get_duties", "--connection", "ops-bot"], ["mcp", "http", "--connection", "ops-bot"],
             ["mcp", "serve-remote", "--public-host", "mcp.synthetic.example", "--connection", "ops-bot"], ["mcp", "guide", "--stub"]):
    err, std = io.StringIO(), io.StringIO()
    try:
        with contextlib.redirect_stderr(err), contextlib.redirect_stdout(std):
            code = cli.main(argv)
    except BaseException as exc:
        code = type(exc).__name__
    out["cli"][" ".join(argv[:2])] = [code, err.getvalue().strip(), bool(std.getvalue().strip())]
print(json.dumps(out))
'''


def test_without_mcp_the_mcp_settings_routes_and_the_mcp_commands_say_they_are_not_in_this_build(tmp_path):
    """R4: 공개판은 섞인 설정 라우터(`settings_api`)와 `nabla mcp` 를 싣는다. 그 입구가 MCP 처리 코드를 부르다 `ModuleNotFoundError`(HTTP 500 · 트레이스)로
    끝나지 않고, 이 판에는 없다는 한 문장으로 답한다. 안내서(`nabla mcp guide`)는 MCP 없이도 그대로 돈다."""
    token = "synthetic-token-for-the-no-mcp-entries-0123456789"
    (tmp_path / "registry").mkdir()                                                  # CLI 는 뿌리의 registry 가 없으면 명령보다 먼저 멈춘다
    env ={**os.environ, "NABLA_MOCK": "1", "NABLA_ROOT": str(tmp_path), "NABLA_API_TOKEN": token, "NABLA_DISABLE_SCHEDULER": "1"}
    done = subprocess.run([sys.executable, "-c", ENTRIES_PROBE, token], cwd=REPO_ROOT, env=env, capture_output=True, text=True, timeout=240)
    assert done.returncode == 0, done.stderr[-3000:]
    out = json.loads(done.stdout.strip().splitlines()[-1])
    servers = [404, "MCP servers are not available in this build of Nabla"]
    assert out["http"] == {"GET /api/mcp/servers": servers, "POST /api/mcp/servers/probe": servers, "POST /api/mcp/servers?create=1": servers,
                           "DELETE /api/mcp/servers/synthetic-server": servers, "POST /api/mcp/servers/probe#empty": servers,
                           "POST /api/mcp/servers#empty": servers, "POST /api/mcp/servers/probe#wrong": servers,
                           "POST /api/mcp/servers?create=synthetic-not-a-bool": servers}
    line = "✗ `nabla {}` is not available in this build of Nabla: it needs the MCP server code, which this build does not include"
    assert out["cli"] == {"mcp --connection": [2, line.format("mcp"), False], "mcp call": [2, line.format("mcp call"), False],
                          "mcp http": [2, line.format("mcp http"), False], "mcp serve-remote": [2, line.format("mcp serve-remote"), False],
                          "mcp guide": [0, "", True]}


SWEEP_PROBE = r'''
import argparse, asyncio, concurrent.futures, contextlib, io, json, os, re, socket, subprocess, sys
import tests._core_alone as core_alone                      # 공개판 흉내 - 빠지는 모듈을 core-alone 잡과 같은 목록으로 막는다
BLOCKED = core_alone.BLOCKED

# 모래상자 - 라우트 · 명령을 가리지 않고 부르므로 이 프로세스 밖으로 나가는 길을 다 막는다(네트워크 · 하위 프로세스 · 브라우저 · 레지스트리).
# 자료는 시험의 임시 폴더(NABLA_ROOT · 홈)에만 쓴다. 이 프로세스가 스스로 연 루프백 포트(이벤트 루프의 socketpair)만 잇는다
own_ports = set()
real_listen, real_connect, real_connect_ex = socket.socket.listen, socket.socket.connect, socket.socket.connect_ex
def listen(self, *a):
    real_listen(self, *a)
    own_ports.add(self.getsockname()[1])
def allowed(address):
    return isinstance(address, tuple) and address[0] in ("127.0.0.1", "::1", "localhost") and address[1] in own_ports
def connect(self, address):
    if not allowed(address):
        raise ConnectionRefusedError("synthetic sandbox: no network")
    return real_connect(self, address)
def connect_ex(self, address):
    return real_connect_ex(self, address) if allowed(address) else 10061
socket.socket.listen, socket.socket.connect, socket.socket.connect_ex = listen, connect, connect_ex
real_gai = socket.getaddrinfo
def gai(host, *a, **k):
    if host not in ("127.0.0.1", "::1", "localhost", None):
        raise socket.gaierror("synthetic sandbox: no network")
    return real_gai(host, *a, **k)
socket.getaddrinfo = gai
async def no_connection(*a, **k):
    raise ConnectionRefusedError("synthetic sandbox: no network")
import asyncio.base_events, asyncio.proactor_events
asyncio.base_events.BaseEventLoop.create_connection = no_connection
asyncio.base_events.BaseEventLoop.sock_connect = no_connection
asyncio.proactor_events.BaseProactorEventLoop.sock_connect = no_connection
def no_process(*a, **k):
    raise PermissionError("synthetic sandbox: no processes")
subprocess.Popen.__init__ = no_process
os.system = no_process
if hasattr(os, "startfile"):
    os.startfile = no_process
import webbrowser
webbrowser.open = webbrowser.open_new = webbrowser.open_new_tab = lambda *a, **k: False
try:
    import winreg
    for name in ("CreateKey", "CreateKeyEx", "SetValue", "SetValueEx", "DeleteKey", "DeleteKeyEx", "DeleteValue"):
        setattr(winreg, name, no_process)
except ImportError:
    pass
import httpx, urllib.request
def no_http(*a, **k):
    raise httpx.ConnectError("synthetic sandbox: no network")
async def no_async_http(*a, **k):
    raise httpx.ConnectError("synthetic sandbox: no network")
httpx.HTTPTransport.handle_request = no_http
httpx.AsyncHTTPTransport.handle_async_request = no_async_http
urllib.request.urlopen = no_http

# 빠진 모듈 탓의 실패 - 예외(원인 사슬까지)이거나, 그것을 받아 글로 낸 500 · 오류 줄
NAMES = "(?:" + "|".join(re.escape(n) for n in BLOCKED) + r")(?:\.[\w.]+)?"
WITHHELD = re.compile(r"No module named '" + NAMES + "'|import of " + NAMES + " halted")
def withheld_exception(exc):
    while exc is not None:
        if isinstance(exc, ModuleNotFoundError) and any((exc.name or "") == n or (exc.name or "").startswith(n + ".") for n in BLOCKED):
            return True
        exc = exc.__cause__ or exc.__context__
    return False

if sys.argv[2] == "drop-guards":                             # 대조 - 입구의 물음을 걷으면 이 쓸기가 R4 의 입구를 잡는다
    from backend import cli as cli_module, settings_api
    settings_api.mcp_missing = lambda: None
    cli_module.mcp_missing = lambda command: False

pool = concurrent.futures.ThreadPoolExecutor(max_workers=4)
def timed(fn):
    try:
        return pool.submit(fn).result(timeout=30)
    except concurrent.futures.TimeoutError:
        return "timeout"
out = {"routes": 0, "commands": 0, "withheld": [], "timeouts": []}

# 라우트 - 등록된 모든 (메서드, 경로). 경로 칸은 synthetic, 본문은 스키마의 필수 칸만 채운 가장 작은 값(검증의 422 에서 멈추지 않고 처리기까지 간다)
from fastapi.routing import iter_route_contexts
from fastapi.testclient import TestClient
from backend import main
app = main.create_app()
schema = app.openapi()
def resolve(node):
    while isinstance(node, dict) and "$ref" in node:
        node = schema["components"]["schemas"][node["$ref"].rsplit("/", 1)[-1]]
    return node
def minimal(node, depth=0):
    node = resolve(node)
    if not isinstance(node, dict) or depth > 6:
        return None
    for key in ("anyOf", "oneOf", "allOf"):
        if node.get(key):
            return minimal(next((n for n in node[key] if resolve(n).get("type") != "null"), node[key][0]), depth + 1)
    if "enum" in node:
        return node["enum"][0]
    if "const" in node:
        return node["const"]
    if node.get("type") == "object" or "properties" in node:
        return {name: minimal(node.get("properties", {}).get(name, {}), depth + 1) for name in node.get("required", [])}
    return {"string": "synthetic", "integer": 1, "number": 1, "boolean": False, "array": []}.get(node.get("type"), {})
def body_for(method, path):
    content = ((schema.get("paths", {}).get(path, {}).get(method.lower(), {}).get("requestBody") or {}).get("content") or {})
    if "application/json" in content:
        return minimal(content["application/json"].get("schema", {}))
    return {} if method in ("POST", "PUT", "PATCH") else None
operations = sorted({(method, c.path_format) for c in iter_route_contexts(app.router.routes) for method in (c.methods or ()) if method != "HEAD"})
head = {"Authorization": "Bearer " + sys.argv[1]}
def person():                                                # 화면 앞의 사람 - 세션만 여는 문(`require_session`)이 토큰에 403 으로 답한 라우트는 사람으로 다시 불러 처리기까지 간다
    _, raw = app.state.api_auth.login(sys.argv[1], "synthetic person")
    return {"Cookie": f"{app.state.api_auth.cookie_name}={raw}"}
with TestClient(app, base_url="http://127.0.0.1:8000", client=("127.0.0.1", 50000)) as client:
    for method, path in operations:
        def call():
            body = body_for(method, path)
            try:
                for who in (lambda: head, person):
                    answer = client.request(method, re.sub(r"\{[^}]+\}", "synthetic", path), headers=who(), **({"json": body} if body is not None else {}))
                    if answer.status_code != 403:
                        break
            except BaseException as exc:
                return "withheld" if withheld_exception(exc) else "raised"
            return "withheld" if answer.status_code >= 500 and WITHHELD.search(answer.text) else answer.status_code
        result = timed(call)
        out["routes"] += 1
        if result in ("withheld", "timeout"):
            out["withheld" if result == "withheld" else "timeouts"].append(f"{method} {path}")

# 명령 - `nabla` 의 파서를 붙잡아 `fn` 이 걸린(물려받은 것 포함) 하위 명령을 모두 부른다. 위치 인자 · 필수 선택지 · `--connection` 은 synthetic
from backend import cli
class Caught(Exception):
    pass
real_parse = argparse.ArgumentParser.parse_args
def grab(self, *a, **k):
    out["parser"] = self
    raise Caught()
argparse.ArgumentParser.parse_args = grab
with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
    try:
        cli.main([])
    except Caught:
        pass
argparse.ArgumentParser.parse_args = real_parse
root = out.pop("parser")
def leaves(parser, prefix, inherited=None):
    fn = parser._defaults.get("fn", inherited)
    if fn is not None:
        yield prefix, parser
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            seen = set()
            for name, child in action.choices.items():
                if id(child) not in seen:
                    seen.add(id(child))
                    yield from leaves(child, prefix + [name], fn)
def argv_for(prefix, parser):
    argv = list(prefix)
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction) or action.dest in ("help", argparse.SUPPRESS):
            continue
        value = str(action.choices[0]) if action.choices else "synthetic"
        if not action.option_strings:
            if action.nargs not in ("?", "*", argparse.REMAINDER):
                argv.append(value)
        elif action.required or action.dest == "connection":
            argv += [action.option_strings[0], value]
    return argv
for prefix, parser in leaves(root, []):
    argv = argv_for(prefix, parser)
    def run():
        err = io.StringIO()
        try:
            with contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()):
                cli.main(argv)
        except BaseException as exc:
            if withheld_exception(exc):
                return "withheld"
        return "withheld" if WITHHELD.search(err.getvalue()) else "ok"
    result = timed(run)
    out["commands"] += 1
    if result in ("withheld", "timeout"):
        out["withheld" if result == "withheld" else "timeouts"].append("nabla " + " ".join(prefix))
sys.__stdout__.write(json.dumps(out) + chr(10))
sys.__stdout__.flush()
os._exit(0)                                                  # 멈춘 부름이 있어도 끝난다(그것은 timeouts 에 적혔다)
'''


def _sweep(tmp_path, mode: str) -> dict:
    token = "synthetic-token-for-the-open-build-sweep-0123456789"
    home = tmp_path / "home"
    for folder in (tmp_path / "root" / "registry", home / "AppData" / "Roaming", home / "AppData" / "Local", tmp_path / "cwd"):
        folder.mkdir(parents=True)
    env = {**os.environ, "NABLA_MOCK": "1", "NABLA_ROOT": str(tmp_path / "root"), "NABLA_API_TOKEN": token, "NABLA_DISABLE_SCHEDULER": "1",
           "HOME": str(home), "USERPROFILE": str(home), "APPDATA": str(home / "AppData" / "Roaming"), "LOCALAPPDATA": str(home / "AppData" / "Local"),
           "PYTHON_KEYRING_BACKEND": "keyring.backends.fail.Keyring",
           "PYTHONPATH": os.pathsep.join(filter(None, (str(REPO_ROOT), os.environ.get("PYTHONPATH"))))}
    done = subprocess.run([sys.executable, "-c", SWEEP_PROBE, token, mode], cwd=tmp_path / "cwd", env=env, stdin=subprocess.DEVNULL,
                          capture_output=True, text=True, timeout=900)
    assert done.returncode == 0, done.stderr[-3000:]
    return json.loads(done.stdout.strip().splitlines()[-1])


def test_without_the_withheld_modules_no_route_and_no_command_dies_of_a_missing_module(tmp_path):
    """R4 재검: 입구를 손으로 적은 목록(위 시험)만 재면 새 라우트 · 새 명령 · 입구가 부르는 도우미의 늦은 import 는 아무도 재지 않는다. 공개판에서 빠지는
    모듈을 다 막고(core-alone 과 같은 목록) 등록된 라우트 전부와 `fn` 이 걸린 `nabla` 하위 명령 전부를 부른다 - 어느 것도 빠진 모듈의
    `ModuleNotFoundError`(예외 · 그것을 글로 낸 500 · 오류 줄)로 끝나지 않는다. 본문은 스키마의 필수 칸만 채운 값이라 깊은 길까지 다 닿지는 않는다 -
    여기 닿지 않는 길은 `scripts/check_import_boundaries.py` 의 입구 규칙이 글자로 잰다."""
    out = _sweep(tmp_path, "sweep")
    assert out["routes"] >= 300 and out["commands"] >= 50, out       # 쓸기가 실제로 돌았다(지금 365 · 63)
    assert out["withheld"] == [] and out["timeouts"] == []


def test_the_sweep_catches_the_r4_entries_when_their_question_is_removed(tmp_path):
    """대조 - 설정 라우트 넷과 `nabla mcp` 의 물음(`mcp_missing`)을 걷으면 같은 쓸기가 그 입구를 하나하나 짚는다(R4 의 원래 모습)."""
    out = _sweep(tmp_path, "drop-guards")
    assert sorted(out["withheld"]) == ["DELETE /api/mcp/servers/{server_id}", "GET /api/mcp/servers", "POST /api/mcp/servers",
                                       "POST /api/mcp/servers/probe", "nabla mcp", "nabla mcp call", "nabla mcp http", "nabla mcp serve-remote"]
    assert out["timeouts"] == []


API_AGENT_PROBE = r'''
import asyncio, json, sys
from pathlib import Path
class NoMcp:
    def find_spec(self, name, path=None, target=None):
        if name == "backend.mcp" or name.startswith("backend.mcp."):
            raise ModuleNotFoundError(f"No module named {name!r}", name=name)
sys.meta_path.insert(0, NoMcp())
import httpx
from backend import roster
from backend.executor.adapters.openai_compat import OpenAICompatAdapter
entry = {"id": "synthetic-api", "interface": "api", "provider": "deepseek", "agentic": False,
         "api": {"format": "openai_compat", "base_url": "https://api.synthetic.test/v1", "api_key_env": "SYNTHETIC_API_KEY", "model": "synthetic-chat"},
         "submodels": ["synthetic-chat"]}
seen = []
def handler(request):
    seen.append(json.loads(request.content))
    return httpx.Response(200, json={"choices": [{"message": {"content": "answered"}, "finish_reason": "stop"}]})
# full 판에서 저장한 에이전트 - 하네스가 MCP 서버를 고른 채 공개판으로 넘어왔다. 실행 노드는 그 고름을 그대로 싣는다(`roster.node_overlay`)
node = {"id": "n", **roster.node_overlay({"id": "synthetic-api", "engine": {"model_id": "synthetic-api"}, "harness": {"mcp": ["synthetic-server"]}})}
try:
    res = asyncio.run(OpenAICompatAdapter(entry, transport=httpx.MockTransport(handler)).call("q", node, Path(sys.argv[1])))
    out = {"node_mcp": node.get("mcp"), "ok": res.ok, "text": res.text, "error": res.error, "tools_sent": [bool(body.get("tools")) for body in seen]}
except BaseException as exc:
    out = {"node_mcp": node.get("mcp"), "raised": type(exc).__name__, "message": str(exc)[:200]}
out["mcp_loaded"] = any(n.startswith("backend.mcp") for n in sys.modules)
print(json.dumps(out))
'''


def test_without_mcp_an_api_agent_saved_with_mcp_servers_answers_without_tools(tmp_path):
    """R4 재검: OpenAI 호환 API 어댑터는 노드에 MCP 고름이 있으면 묻지 않고 `backend.mcp.registry` 를 불렀다 - full 판에서 MCP 서버를 고른 채 저장한 에이전트를
    공개판에서 API 모델로 돌리면 `ModuleNotFoundError` 였다. claude_cli · acp_cli 와 같이 MCP 0개로(도구 없이) 답한다."""
    env = {**os.environ, "NABLA_MOCK": "1", "NABLA_ROOT": str(tmp_path), "NABLA_DISABLE_SCHEDULER": "1", "SYNTHETIC_API_KEY": "synthetic-key-not-real"}
    done = subprocess.run([sys.executable, "-c", API_AGENT_PROBE, str(tmp_path)], cwd=REPO_ROOT, env=env, capture_output=True, text=True, timeout=240)
    assert done.returncode == 0, done.stderr[-3000:]
    out = json.loads(done.stdout.strip().splitlines()[-1])
    assert out == {"node_mcp": ["synthetic-server"], "ok": True, "text": "answered", "error": None, "tools_sent": [False], "mcp_loaded": False}


@needs("backend.mcp")                    # 대조는 MCP 가 있는 설치에서만 선다 - 공개판에서는 위 시험이 그 설치다
def test_with_mcp_the_same_routes_stand_and_the_screen_is_told_so(tmp_path, monkeypatch):
    """대조 - MCP 처리 코드가 있는 설치(dev · 공식 앱)에서는 그 라우트가 서고 표지가 참이다."""
    from fastapi.routing import iter_route_contexts

    from backend.main import create_app

    monkeypatch.setenv("NABLA_ROOT", str(tmp_path))
    app = create_app()
    paths = {getattr(context, "path_format", "") for context in iter_route_contexts(app.router.routes)}
    assert {"/api/apps/catalog", "/api/apps/requests", "/api/pa-wake"} <= paths
    token = "synthetic-token-for-the-mcp-control-0123456789"
    env = {**os.environ, "NABLA_MOCK": "1", "NABLA_ROOT": str(tmp_path), "NABLA_API_TOKEN": token, "NABLA_DISABLE_SCHEDULER": "1"}
    probe = PROBE.replace("sys.meta_path.insert(0, NoMcp())", "pass")            # 막지 않은 같은 프로세스
    done = subprocess.run([sys.executable, "-c", probe, token], cwd=REPO_ROOT, env=env, capture_output=True, text=True, timeout=240)
    assert done.returncode == 0, done.stderr[-3000:]
    out = json.loads(done.stdout.strip().splitlines()[-1])
    assert out["features"] == {"mcp": True, "del": False} and out["mcp_loaded"] is True
    assert out["absent"] == {"/api/apps/catalog": 200, "/api/apps/requests": 200, "/api/pa-wake": 200}


def test_a_lazy_module_loads_on_first_use_and_forwards_patches(monkeypatch):
    target = optional_modules.lazy("json")
    assert optional_modules.present("json") and not optional_modules.present("nabla_missing_package_for_this_test.x")
    monkeypatch.setattr(target, "dumps", lambda value: "patched")
    assert json.dumps(1) == "patched"            # 바꿔 끼우기는 진짜 모듈에 닿는다
    monkeypatch.undo()
    assert json.dumps(1) == "1" and target.dumps(2) == "2"


def test_without_the_mcp_bridge_nabla_chat_and_network_say_they_are_not_in_this_build(monkeypatch, capsys):
    """`nabla chat <하위 명령>` · `nabla network` 는 MCP 다리(`backend/task_delegation.py`)로 서버에 닿는다 - 공개판에는 그 모듈이 없어(D663) 트레이스 대신
    이 판에 없다는 한 줄과 종료 코드 2 다. 다리가 있는 설치(dev)에서는 이 길을 지나지 않는다."""
    import argparse

    from backend import chat_cli, network_cli

    real = optional_modules.present
    monkeypatch.setattr(optional_modules, "present", lambda name: False if name == chat_cli.BRIDGE else real(name))
    for run, args, command in ((chat_cli.run, argparse.Namespace(chat_cmd="agents", connection=None), "chat agents"),
                               (network_cli.run, argparse.Namespace(network_cmd="team", connection="ops-bot"), "network team")):
        assert run(args) == 2, command
        captured = capsys.readouterr()
        assert captured.out == ""
        assert captured.err.strip() == (f"✗ `nabla {command}` is not available in this build of Nabla: "
                                        "it needs the MCP bridge, which this build does not include")
    assert not optional_modules.present(chat_cli.BRIDGE)
    monkeypatch.undo()
    assert chat_cli.BRIDGE == "backend.task_delegation"
