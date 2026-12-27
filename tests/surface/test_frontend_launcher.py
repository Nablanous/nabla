"""상주 화면의 띄우개(`scripts/windows/serve-frontend.ps1`)와 다시 띄우개의 주인 판정(`restart-services.ps1`)을 진짜 PowerShell 5.1 로 돌린다(D758).

띄우개는 임시 레포에 복사한 사본이고, Vite 와 짓기는 받은 인자만 적고 끝나는 가짜다 - 포트를 열지 않고 이 체크아웃의 `dist` · 상주 서버에 닿지 않는다.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys

import pytest

from _paths import REPO_ROOT

POWERSHELL = shutil.which("powershell.exe")
pytestmark = pytest.mark.skipif(sys.platform != "win32" or POWERSHELL is None or shutil.which("node.exe") is None,
                                reason="Windows PowerShell 5.1 and node only")

SCRIPTS = REPO_ROOT / "scripts" / "windows"
ADDRESS = ["--host", "127.0.0.1", "--port", "5173", "--strictPort"]
FAKE = "require('fs').appendFileSync({log}, JSON.stringify([{name}, ...process.argv.slice(1)]) + '\\n'); process.exit({code})\n"


def run_powershell(*args, env=None, exit_code=0):
    done = subprocess.run([POWERSHELL, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", *map(str, args)],
                          env=env, capture_output=True, timeout=120, encoding="utf-8", errors="replace")
    assert done.returncode == exit_code, done.stdout[-1500:] + done.stderr[-1500:]
    return done.stdout


def launch(tmp_path, *, build_exit=0, setting=None, dotenv=None, built=True, already_building=False):
    """띄우개를 한 번 돌리고 (부른 순서, `frontend.log`)를 낸다. 레포 이름의 빈칸은 경로를 따옴표로 싸는지 본다."""
    repo = tmp_path / "my repo"
    log = repo / "calls.jsonl"
    vite = repo / "frontend" / "node_modules" / "vite" / "dist" / "vite" / "bin" / "vite.js"
    files = {
        vite: FAKE.format(log=json.dumps(str(log)), name='"vite"', code=0),
        # .mjs 는 ESM 이라 require 를 만들어 쓴다
        repo / "frontend" / "scripts" / "build-if-changed.mjs": "import { createRequire } from 'node:module'; const require = createRequire(import.meta.url)\n"
        + FAKE.format(log=json.dumps(str(log)), name='"build"', code=build_exit),
        repo / "frontend" / "node_modules" / "oxc-transform-react" / "package.json": "{}",
        repo / "runtime" / "apps" / "web" / "node_modules" / "@tanstack" / "react-router" / "package.json": "{}",
        repo / "runtime" / "apps" / "web" / "node_modules" / "@tanstack" / "router-plugin" / "package.json": "{}",
    }
    if dotenv is not None:
        files[repo / ".env"] = dotenv
    if built:
        files[repo / "frontend" / "dist" / "index.html"] = "built"
    for path, text in files.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    (repo / "scripts" / "windows").mkdir(parents=True)
    for name in ("serve-frontend.ps1", "log-append.ps1"):
        shutil.copy(SCRIPTS / name, repo / "scripts" / "windows" / name)
    env = {key: value for key, value in os.environ.items() if not key.upper().startswith("NABLA_")}
    if setting is not None:
        env["NABLA_FRONTEND_PREVIEW"] = setting
    if already_building:
        import _winapi

        (repo / "logs").mkdir()
        held = _winapi.CreateFile(str(repo / "logs" / "frontend.build.lock"), _winapi.GENERIC_WRITE, 0, _winapi.NULL, 2, 0, _winapi.NULL)   # CREATE_ALWAYS
    try:
        run_powershell(repo / "scripts" / "windows" / "serve-frontend.ps1", env=env, exit_code=1 if already_building else 0)
    finally:
        if already_building:
            _winapi.CloseHandle(held)
    calls = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()] if log.exists() else []
    assert all(os.path.isabs(script) and os.path.samefile(script, vite) for name, script, *_ in calls if name == "vite")
    return [[name, *args] for name, _, *args in calls], (repo / "logs" / "frontend.log").read_text(encoding="utf-8-sig", errors="replace")


@pytest.mark.parametrize("setting, dotenv", [(None, None), ("1", None), (None, "NABLA_FRONTEND_PREVIEW=1\n")])
def test_the_resident_frontend_serves_the_built_bundle(tmp_path, setting, dotenv):
    calls, log = launch(tmp_path, setting=setting, dotenv=dotenv)
    assert calls == [["build"], ["vite", "preview", *ADDRESS]]
    assert "serving the built frontend" in log


@pytest.mark.parametrize("setting, dotenv", [("0", None), (None, "NABLA_FRONTEND_PREVIEW=0\n")])
def test_the_dev_server_stays_one_setting_away(tmp_path, setting, dotenv):
    calls, log = launch(tmp_path, setting=setting, dotenv=dotenv)
    assert calls == [["vite", *ADDRESS]]
    assert "build" not in log


def test_a_failed_build_falls_back_to_the_dev_server_and_says_why(tmp_path):
    calls, log = launch(tmp_path, build_exit=3)
    assert calls == [["build"], ["vite", *ADDRESS]]
    assert "frontend build failed (exit 3); serving the dev server instead" in log


def test_a_build_that_left_no_page_is_not_served(tmp_path):
    calls, log = launch(tmp_path, built=False)
    assert calls == [["build"], ["vite", *ADDRESS]]
    assert "serving the dev server instead" in log


def test_a_second_start_steps_back_while_the_first_one_builds(tmp_path):
    """둘이 같은 `dist` 에 함께 짓지 않고, 짓지 않은 쪽이 개발 서버로 먼저 떠 포트를 잡지도 않는다."""
    calls, log = launch(tmp_path, already_building=True)
    assert calls == []
    assert "another start of this frontend is building it" in log


OWNER_HARNESS = r"""
param([string]$ScriptPath, [string]$CasesPath)
$tokens = $null; $errors = $null
$ast = [System.Management.Automation.Language.Parser]::ParseFile($ScriptPath, [ref]$tokens, [ref]$errors)
foreach ($f in $ast.FindAll({ param($n) $n -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $n.Name -in @('Test-UnderRepo', 'Test-OurProcess') }, $true)) { Invoke-Expression $f.Extent.Text }
function Get-ProcessInfo([int]$ProcessId) { $script:table | Where-Object { $_.ProcessId -eq $ProcessId } }
$out = @()
foreach ($case in (Get-Content -LiteralPath $CasesPath -Raw -Encoding UTF8 | ConvertFrom-Json)) {
    $script:table = @($case)
    $out += [bool](Test-OurProcess $script:table[0] 'frontend' 'C:\home\nabla')
}
ConvertTo-Json -Compress -InputObject $out
"""


def test_restart_finds_this_repos_frontend_and_no_other(tmp_path):
    """자기 명령줄에 레포의 경로가 있거나(지금의 띄우개) 이 레포의 띄우개 아래에서 떴으면(`npm run` 을 거친 앞의 띄우개) 우리 것이다."""
    old = "node  node_modules/vite/dist/vite/bin/vite.js --host 127.0.0.1 --port 5173 --strictPort"

    def chain(*commands, times=None):
        """자식부터 - 부모일수록 먼저 떴다"""
        return [{"ProcessId": 100 - i, "ParentProcessId": 99 - i, "Name": "node.exe" if "vite" in command else "powershell.exe", "CommandLine": command,
                 "ExecutablePath": None, "CreationDate": (times or [50 - n for n in range(len(commands))])[i]} for i, command in enumerate(commands)]

    def launcher(repo):
        return ("cmd.exe /d /s /c node node_modules/vite/dist/vite/bin/vite.js", "node npm-cli.js run dev", "cmd.exe /c npm run dev",
                rf"powershell.exe -NoProfile -File C:\home\{repo}\scripts\windows\serve-frontend.ps1")

    cases = {
        "started by today's launcher": (chain(r'node "C:\home\nabla\frontend\node_modules\vite\dist\vite\bin\vite.js" preview'), True),
        "started through npm by the older launcher": (chain(old, *launcher("nabla")), True),
        "a worktree's own dev server": (chain(r"node C:\home\nabla-wt\x\frontend\node_modules\vite\dist\vite\bin\vite.js"), False),
        "another checkout's launcher": (chain(old, *launcher("nabla-two")), False),
        "started by hand in a shell": (chain(old, r"powershell.exe -NoExit -Command cd C:\home\nabla\frontend"), False),
        "its parent is gone": (chain(old), False),
        "a newer process took the parent's id": (chain(old, *launcher("nabla")[-1:], times=[50, 60]), False),
        "not node": ([{**chain(old, *launcher("nabla"))[0], "Name": "tailscaled.exe"}, *chain(old, *launcher("nabla"))[1:]], False),
    }
    harness, data = tmp_path / "owner.ps1", tmp_path / "cases.json"
    harness.write_text(OWNER_HARNESS, encoding="utf-8-sig")
    data.write_text(json.dumps([rows for rows, _ in cases.values()]), encoding="utf-8")
    found = json.loads(run_powershell(harness, "-ScriptPath", SCRIPTS / "restart-services.ps1", "-CasesPath", data).strip().splitlines()[-1])
    assert dict(zip(cases, found)) == {name: ours for name, (_, ours) in cases.items()}


DEAF_HARNESS = r"""
param([string]$ScriptPath, [int]$Port, [string]$Repo)
$tokens = $null; $errors = $null
$ast = [System.Management.Automation.Language.Parser]::ParseFile($ScriptPath, [ref]$tokens, [ref]$errors)
$names = @('Get-ProcessInfo', 'Test-UnderRepo', 'Test-OurProcess', 'Get-ListenOwners', 'Get-OurListeners', 'Get-DeafServers', 'Get-KillList')
foreach ($f in $ast.FindAll({ param($n) $n -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $n.Name -in $names }, $true)) { Invoke-Expression $f.Extent.Text }
$svc = @{ Key = 'backend'; Port = $Port; Repo = $Repo }
ConvertTo-Json -Compress -InputObject @((Get-KillList $svc) | ForEach-Object { [int]$_.ProcessId })
"""


def test_restart_finds_a_backend_that_runs_but_no_longer_listens(tmp_path):
    """듣는 소켓을 잃은 서버는 포트로 보이지 않는다(D791) - 명령줄의 `--port` 로 찾아야 다시 띄울 수 있다. 다른 포트 · 다른 레포의 것은 건드리지 않는다."""
    repo, other = tmp_path / "nabla", tmp_path / "nabla-two"
    harness = tmp_path / "deaf.ps1"
    harness.write_text(DEAF_HARNESS, encoding="utf-8-sig")

    def backend(folder, port):
        """듣지 않는 백엔드 - 명령줄은 상주 서버의 것과 같고 하는 일은 기다리기뿐이다"""
        return subprocess.Popen([sys.executable, "-c", "import sys; sys.stdin.read()", str(folder / ".venv"), "-m", "uvicorn", "backend.main:app", "--port",
                                 str(port)], stdin=subprocess.PIPE)

    started = [backend(repo, 59871), backend(repo, 59872), backend(other, 59871)]
    try:
        found = json.loads(run_powershell(harness, "-ScriptPath", SCRIPTS / "restart-services.ps1", "-Port", 59871, "-Repo", repo).strip().splitlines()[-1])
    finally:
        for one in started:
            one.stdin.close()
            one.wait(20)
    assert started[0].pid in found
    assert not {started[1].pid, started[2].pid} & set(found)
